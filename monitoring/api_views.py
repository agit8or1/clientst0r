"""
Monitoring API Views - REST endpoints for rack device management
"""
import json
import logging
from functools import wraps

from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from django.contrib.auth.decorators import login_required
from core.middleware import get_request_organization
from .models import Rack, RackDevice, RackResource, RackConnection
from .access import monitoring_perm, owner, visible_rows

logger = logging.getLogger('monitoring')

# Resource types whose ports the patch-panel endpoints manage.
_PANEL_TYPES = ['patch_panel', 'fiber_panel', 'switch']


def _fail(message, status=400):
    """The endpoints' error shape: {"success": false, "error": message}."""
    return JsonResponse({'success': False, 'error': message}, status=status)


def _json_required(request):
    """A 400 response unless the request body is declared JSON, else None."""
    if request.content_type != 'application/json':
        return JsonResponse({'error': 'JSON required'}, status=400)
    return None


def _in_selected_customer(request, model, pk):
    """A RackDevice/RackResource by pk; within the selected customer's racks
    when one is selected. Write endpoints only: their monitoring_perm(...,
    owner(...)) decorator has checked the flag at the row's own customer."""
    org = get_request_organization(request)
    if org:
        return get_object_or_404(model, pk=pk, rack__organization=org)
    return get_object_or_404(model, pk=pk)


def _patch_panel(request, pk):
    return get_object_or_404(RackResource, pk=pk, rack__organization=get_request_organization(request),
                             resource_type__in=_PANEL_TYPES)


def _panel_port(number):
    """A patch-panel port that has never been configured."""
    return {
        'port_number': number,
        'label': f'Port {number}',
        'status': 'available',
        'connected_to': None,
        'cable_color': '#0d6efd',
        'notes': '',
    }


def _api_errors(invalid_value=False, invalid_json='Invalid JSON in request body'):
    """The JSON endpoints' shared error handling.

    Unreadable JSON is a 400 with `invalid_json`; a ValueError a 400 "Invalid
    value" when `invalid_value`, otherwise (like any other error) a logged 500
    "An error occurred". A scoped lookup refusing another tenant's row stays a
    404, never a 500 with a traceback.
    """
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                return view(request, *args, **kwargs)
            except json.JSONDecodeError:
                return _fail(invalid_json)
            except Http404:
                raise
            except ValueError:
                if invalid_value:
                    return _fail('Invalid value')
                logger.exception('API view error')
                return _fail('An error occurred', status=500)
            except Exception:  # noqa: BLE001 — the endpoints' contract: JSON 500, never an HTML page
                logger.exception('API view error')
                return _fail('An error occurred', status=500)
        return wrapped
    return decorator


def _set_board_position(obj, data):
    """Apply {"x", "y", "width", "height"} to a device or resource; False when invalid.

    Missing values keep the current ones (0/0/100/100 when unset); int() of a
    bad value raises ValueError.
    """
    x = int(data.get('x', obj.board_position_x or 0))
    y = int(data.get('y', obj.board_position_y or 0))
    width = int(data.get('width', obj.board_width or 100))
    height = int(data.get('height', obj.board_height or 100))
    if x < 0 or y < 0 or width < 1 or height < 1:
        return False
    with transaction.atomic():
        obj.board_position_x = x
        obj.board_position_y = y
        obj.board_width = width
        obj.board_height = height
        obj.save()
    return True


def _api_get_rack(pk, org):
    """get_object_or_404 for Rack, skipping org filter in global view. Write
    endpoints only: their monitoring_perm(..., owner(...)) decorator has
    checked the flag at the rack's own customer."""
    if org:
        return get_object_or_404(Rack, pk=pk, organization=org)
    return get_object_or_404(Rack, pk=pk)


def _visible_rack(request, pk):
    """117.4: a rack the rack list shows this request (monitoring_view at its
    customer in global view; the selected customer's otherwise), else 404."""
    return get_object_or_404(visible_rows(request, Rack.objects.all()), pk=pk)


def _visible_device(request, pk):
    """117.4: a rack device on a rack the rack list shows this request."""
    return get_object_or_404(
        visible_rows(request, RackDevice.objects.select_related('rack'), field='rack__organization'), pk=pk)


def _rack_asset_or_404(request, organization_id, asset_id):
    """The asset to place in a rack of customer `organization_id`: one of that
    customer's assets, or a sub-customer's (the rack's list includes
    descendants, core.tenancy), that the user may view (assets_view, the rack
    page's picker); never an unrelated customer's, global view included (117.4)."""
    from accounts.permission_utils import filter_by_org_perm
    from core.utils import descendant_org_ids
    return get_object_or_404(
        filter_by_org_perm(Asset.objects.filter(organization_id__in=descendant_org_ids(organization_id)),
                           request.user, 'assets_view'),
        pk=asset_id)
from assets.models import Asset  # noqa: E402


def _claimed_faces(device):
    return {'front', 'rear'} if device.is_full_depth else {device.face}


def _overlapping(rack, start_unit, end_unit, faces, exclude_pk=None):
    """The first placement in `rack` sharing a unit and a face with the range, or None."""
    for other in RackDevice.objects.filter(rack=rack, start_unit__lte=end_unit).exclude(pk=exclude_pk):
        if other.end_unit >= start_unit and _claimed_faces(other) & faces:
            return other
    return None


def _device_payload(device):
    """One RackDevice as the rack, closet and board layouts consume it."""
    from hardware.rack_art import placement_art
    asset = device.asset
    # Kept for API consumers: the procurement catalog's product photo, if any.
    equipment_image_url = None
    if asset and asset.equipment_model:
        image = asset.equipment_model.get_primary_image()
        if image:
            equipment_image_url = f'/files/attachments/{image.id}/'
    return {
        'id': device.id,
        'name': device.name,
        'start_unit': device.start_unit,
        'units': device.units,
        'end_unit': device.end_unit,
        'face': device.face,
        'is_full_depth': device.is_full_depth,
        'color': device.color,
        'power_draw_watts': device.power_draw_watts,
        'asset_id': device.asset_id,
        'asset_name': asset.name if asset else None,
        'asset_type': asset.asset_type if asset else 'other',
        'asset_type_display': asset.get_asset_type_display() if asset else None,
        'ip_address': str(asset.ip_address) if asset and asset.ip_address else None,
        'hostname': asset.hostname if asset else None,
        'serial_number': asset.serial_number if asset else None,
        'mac_address': asset.mac_address if asset else None,
        'port_count': asset.port_count if asset else None,
        'equipment_image_url': equipment_image_url,
        'art': placement_art(device),
        'board_position_x': device.board_position_x,
        'board_position_y': device.board_position_y,
        'board_width': device.board_width,
        'board_height': device.board_height,
        'notes': device.notes,
    }


@login_required
@require_http_methods(["GET"])
def rack_devices_list(request, pk):
    """
    GET /api/racks/<id>/devices/
    Return JSON list of all devices in rack.
    """
    rack = _visible_rack(request, pk)

    devices = rack.rack_devices.select_related(
        'asset__hardware__hardware_model__manufacturer', 'asset__equipment_model__vendor',
        'equipment_model__vendor').all()
    devices_data = [_device_payload(device) for device in devices]

    return JsonResponse({
        'success': True,
        'devices': devices_data,
        'rack': {
            'id': rack.id,
            'name': rack.name,
            'units': rack.units,
        }
    })


@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_edit', owner(RackDevice, 'rack__organization_id'), json=True)
@_api_errors(invalid_value=True)
def update_rack_device_position(request, pk):
    """
    POST /api/rack-devices/<id>/update-position/
    Update device position and/or size.
    Request body: {"start_unit": 15, "units": 2}
    """
    refused = _json_required(request)
    if refused:
        return refused
    device = _in_selected_customer(request, RackDevice, pk)

    data = json.loads(request.body)
    start_unit = int(data.get('start_unit', device.start_unit))
    units = int(data.get('units', device.units))
    if units < 1:
        return _fail('Device must be at least 1U in height')
    end_unit = start_unit + units - 1
    if start_unit < 1:
        return _fail('Start unit must be at least 1')
    if end_unit > device.rack.units:
        return _fail(f'Device extends beyond rack capacity (U{device.rack.units})')

    # A half-depth device only claims its own face, so it can share units
    # with one on the other face.
    other = _overlapping(device.rack, start_unit, end_unit, _claimed_faces(device), exclude_pk=device.id)
    if other is not None:
        return _fail(f'Device overlaps with "{other.name}" at U{other.start_unit}-U{other.end_unit}')

    with transaction.atomic():
        device.start_unit = start_unit
        device.units = units
        device.save()

    return JsonResponse({
        'success': True,
        'device': {
            'id': device.id,
            'name': device.name,
            'start_unit': device.start_unit,
            'units': device.units,
            'end_unit': device.end_unit,
            'color': device.color,
        }
    })


@login_required
@require_http_methods(["PATCH", "DELETE"])
@monitoring_perm({'PATCH': 'monitoring_edit', 'DELETE': 'monitoring_delete'}, owner(RackDevice, 'rack__organization_id'), json=True)
@_api_errors()
def rack_device_detail(request, pk):
    """
    PATCH  /api/rack-devices/<id>/  — partial update
    DELETE /api/rack-devices/<id>/  — remove device from rack/board
    """
    device = _in_selected_customer(request, RackDevice, pk)

    if request.method == 'DELETE':
        name = device.name
        device.delete()
        return JsonResponse({'success': True, 'deleted': name})

    data = json.loads(request.body)
    allowed_fields = ['name', 'color', 'power_draw_watts', 'notes', 'start_unit', 'units']

    with transaction.atomic():
        for field in allowed_fields:
            if field in data:
                setattr(device, field, data[field])

        # asset_id: the rack's own customer's asset (or a sub-customer's), 117.4.
        if 'asset_id' in data:
            asset_id = data['asset_id']
            device.asset = _rack_asset_or_404(request, device.rack.organization_id, asset_id) if asset_id else None

        device.save()

    return JsonResponse({
        'success': True,
        'device': {
            'id': device.id,
            'name': device.name,
            'color': device.color,
            'power_draw_watts': device.power_draw_watts,
            'notes': device.notes,
            'start_unit': device.start_unit,
            'units': device.units,
            'asset_id': device.asset_id,
            'asset_name': device.asset.name if device.asset else None,
        }
    })


@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_create', owner(Rack), json=True)
@_api_errors(invalid_value=True)
def create_rack_device(request, pk):
    """
    POST /api/racks/<id>/devices/create/
    Create device from drag-and-drop.
    Request body: {"asset_id": 123, "start_unit": 10, "units": 1}
    """
    refused = _json_required(request)
    if refused:
        return refused
    rack = _api_get_rack(pk, get_request_organization(request))

    data = json.loads(request.body)
    asset_id = data.get('asset_id')
    start_unit = data.get('start_unit')
    units = int(data.get('units', 1))
    board_only = start_unit is None  # board-only drop — no rack unit needed

    if not asset_id:
        return _fail('asset_id is required')

    # The rack's own customer's asset, in global view too (117.4).
    asset = _rack_asset_or_404(request, rack.organization_id, asset_id)

    if asset.rack_units:
        units = asset.rack_units

    if board_only:
        # Find first unused start_unit (board devices still need a unique slot)
        used = set(RackDevice.objects.filter(rack=rack).values_list('start_unit', flat=True))
        start_unit = 1
        while start_unit in used:
            start_unit += 1
    else:
        start_unit = int(start_unit)
        end_unit = start_unit + units - 1
        if start_unit < 1 or end_unit > rack.units:
            return _fail(f'Device position (U{start_unit}-U{end_unit}) is outside rack bounds (U1-U{rack.units})')
        # Check for overlaps (a new placement is front-mounted, full depth)
        other = _overlapping(rack, start_unit, end_unit, {'front', 'rear'})
        if other is not None:
            return _fail(f'Position overlaps with "{other.name}" at U{other.start_unit}-U{other.end_unit}')

    with transaction.atomic():
        device = RackDevice.objects.create(
            rack=rack,
            asset=asset,
            name=asset.name,
            start_unit=start_unit,
            units=units,
            power_draw_watts=getattr(asset, 'power_draw_watts', None),
            color=data.get('color', '#0d6efd'),
            # Only a board drop is a board placement; a rack drop has no
            # board coordinates (it used to get 0,0 and show on the board).
            board_position_x=(data.get('board_position_x') or 0) if board_only else None,
            board_position_y=(data.get('board_position_y') or 0) if board_only else None,
            board_width=(data.get('board_width') or 150) if board_only else None,
            board_height=(data.get('board_height') or 100) if board_only else None,
        )

    return JsonResponse({'success': True, 'device': _device_payload(device)})

# ============================================================================
# Patch Panel Port Management API
# ============================================================================

@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_edit', owner(RackResource, 'rack__organization_id'), json=True)
@_api_errors()
def patch_panel_port_connect(request, pk, port_num):
    """
    POST /api/patch-panels/<id>/ports/<port_num>/connect/
    Connect a port to another location.
    Request body: {"connected_to": "Room 101", "cable_color": "#ff0000", "label": "Server A"}
    """
    refused = _json_required(request)
    if refused:
        return refused
    patch_panel = _patch_panel(request, pk)

    data = json.loads(request.body)
    port_num = int(port_num)
    if port_num < 1 or port_num > (patch_panel.port_count or 24):
        return _fail(f'Invalid port number. Must be between 1 and {patch_panel.port_count or 24}')

    if not patch_panel.port_configuration:
        patch_panel.port_configuration = {'ports': []}
    ports = patch_panel.port_configuration.get('ports', [])
    while len(ports) < port_num:
        ports.append(_panel_port(len(ports) + 1))

    port_index = port_num - 1
    ports[port_index].update({
        'status': 'in-use',
        'connected_to': data.get('connected_to', ''),
        'cable_color': data.get('cable_color', '#0d6efd'),
        'label': data.get('label', ports[port_index].get('label', f'Port {port_num}')),
        'notes': data.get('notes', '')
    })
    patch_panel.port_configuration['ports'] = ports
    with transaction.atomic():
        patch_panel.save()

    return JsonResponse({'success': True, 'port': ports[port_index]})


@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_edit', owner(RackResource, 'rack__organization_id'), json=True)
@_api_errors()
def patch_panel_port_disconnect(request, pk, port_num):
    """
    POST /api/patch-panels/<id>/ports/<port_num>/disconnect/
    Disconnect a port.
    """
    refused = _json_required(request)
    if refused:
        return refused
    patch_panel = _patch_panel(request, pk)

    port_num = int(port_num)
    if not patch_panel.port_configuration:
        return _fail('Patch panel has no port configuration')
    ports = patch_panel.port_configuration.get('ports', [])
    if port_num < 1 or port_num > len(ports):
        return _fail('Invalid port number')

    port_index = port_num - 1
    ports[port_index].update({'status': 'available', 'connected_to': None, 'notes': ''})
    patch_panel.port_configuration['ports'] = ports
    with transaction.atomic():
        patch_panel.save()

    return JsonResponse({'success': True, 'port': ports[port_index]})


@login_required
@require_http_methods(["PATCH"])
@monitoring_perm('monitoring_edit', owner(RackResource, 'rack__organization_id'), json=True)
@_api_errors()
def patch_panel_port_update(request, pk, port_num):
    """
    PATCH /api/patch-panels/<id>/ports/<port_num>/
    Update port label, color, or notes.
    """
    patch_panel = _patch_panel(request, pk)

    data = json.loads(request.body)
    port_num = int(port_num)
    if not patch_panel.port_configuration:
        patch_panel.port_configuration = {'ports': []}
    ports = patch_panel.port_configuration.get('ports', [])
    if port_num < 1 or port_num > len(ports):
        return _fail('Invalid port number')

    port_index = port_num - 1
    for field in ('label', 'cable_color', 'notes'):
        if field in data:
            ports[port_index][field] = data[field]
    patch_panel.port_configuration['ports'] = ports
    with transaction.atomic():
        patch_panel.save()

    return JsonResponse({'success': True, 'port': ports[port_index]})


# ============================================================================
# Rack Device Port Management API
# ============================================================================

@login_required
@require_http_methods(["GET"])
def rack_device_ports_list(request, pk):
    """
    GET /api/rack-devices/<id>/ports/
    Return JSON list of all ports for the linked asset.
    """
    device = _visible_device(request, pk)

    if not device.asset:
        return JsonResponse({'success': False, 'error': 'This device has no linked asset'}, status=404)

    asset = device.asset
    # The ports are the asset's record: the asset page's answer (117.4).
    from accounts.permission_utils import can_view_row
    if not can_view_row(request.user, asset, 'assets_view'):
        return JsonResponse({'success': False, 'error': 'This device has no linked asset'}, status=404)

    # Initialize ports if asset has port_count but no ports configured yet
    if not asset.ports and asset.port_count:
        asset.initialize_ports(asset.port_count, asset.asset_type)
        asset.save(update_fields=['ports', 'port_count'])

    return JsonResponse({
        'success': True,
        'device': {
            'id': device.id,
            'name': device.name,
            'asset_id': asset.id,
            'asset_name': asset.name,
            'asset_type': asset.asset_type,
            'port_count': asset.port_count or len(asset.ports or []),
        },
        'ports': asset.ports or [],
    })


@login_required
@require_http_methods(["PATCH"])
@monitoring_perm(('monitoring_edit', 'assets_edit'), owner(RackDevice, 'rack__organization_id'), json=True)
@_api_errors(invalid_json='Invalid JSON')
def rack_device_port_update(request, pk, port_num):
    """
    PATCH /api/rack-devices/<id>/ports/<port_num>/
    Update a single port's configuration on the linked asset.
    """
    device = _in_selected_customer(request, RackDevice, pk)
    if not device.asset:
        return _fail('No linked asset', status=404)

    data = json.loads(request.body)
    port_num = int(port_num)
    asset = device.asset
    ports = list(asset.ports or [])

    # Auto-grow ports list if needed
    while len(ports) < port_num:
        i = len(ports) + 1
        ports.append({
            'port_number': i,
            'description': f'Port {i}',
            'type': 'access',
            'vlan': '',
            'speed': '',
            'status': 'inactive',
            'connected_to': '',
            'notes': '',
        })

    if port_num < 1:
        return _fail('Invalid port number')

    port_index = port_num - 1
    for field in ('description', 'type', 'vlan', 'speed', 'status', 'connected_to', 'notes'):
        if field in data:
            ports[port_index][field] = data[field]

    asset.ports = ports
    with transaction.atomic():
        asset.save(update_fields=['ports'])

    return JsonResponse({'success': True, 'port': ports[port_index]})


@login_required
@require_http_methods(["GET"])
def rack_resources_list(request, pk):
    """
    GET /api/racks/<id>/resources/
    Return JSON list of all rack resources (patch panels, switches, etc.) with positions.
    """
    from hardware.rack_art import placement_art
    rack = _visible_rack(request, pk)

    resources = rack.resources.filter(rack_position__isnull=False).select_related(
        'asset__hardware__hardware_model__manufacturer', 'asset__equipment_model__vendor')

    resources_data = []
    for resource in resources:
        resources_data.append({
            'id': resource.id,
            'name': resource.name,
            'resource_type': resource.resource_type,
            'resource_type_display': resource.get_resource_type_display(),
            'asset_type': resource.resource_type,  # Use resource_type as asset_type for consistency
            'rack_position': resource.rack_position,
            'port_count': resource.port_count,
            'color': '#9b59b6',  # Purple for resources
            'board_position_x': resource.board_position_x,
            'board_position_y': resource.board_position_y,
            'board_width': resource.board_width,
            'board_height': resource.board_height,
            'equipment_image_url': None,  # Resources don't have equipment models
            'asset_id': resource.asset_id,
            'art': placement_art(resource),
        })

    return JsonResponse({
        'success': True,
        'resources': resources_data
    })


@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_edit', owner(RackDevice, 'rack__organization_id'), json=True)
@_api_errors(invalid_value=True)
def update_device_board_position(request, pk):
    """
    POST /api/rack-devices/<id>/update-board-position/
    Update device position on wall-mounted board.
    Request body: {"x": 100, "y": 200, "width": 300, "height": 150}
    """
    refused = _json_required(request)
    if refused:
        return refused
    device = _in_selected_customer(request, RackDevice, pk)
    if not _set_board_position(device, json.loads(request.body)):
        return _fail('Invalid position or dimensions')
    return JsonResponse({
        'success': True,
        'device': {
            'id': device.id,
            'name': device.name,
            'x': device.board_position_x,
            'y': device.board_position_y,
            'width': device.board_width,
            'height': device.board_height,
        }
    })


@login_required
@require_http_methods(["POST"])
@monitoring_perm('monitoring_edit', owner(RackResource, 'rack__organization_id'), json=True)
@_api_errors(invalid_value=True)
def update_resource_board_position(request, pk):
    """
    POST /api/rack-resources/<id>/update-board-position/
    Update resource position on wall-mounted board.
    Request body: {"x": 100, "y": 200, "width": 300, "height": 150}
    """
    refused = _json_required(request)
    if refused:
        return refused
    resource = _in_selected_customer(request, RackResource, pk)
    if not _set_board_position(resource, json.loads(request.body)):
        return _fail('Invalid position or dimensions')
    return JsonResponse({
        'success': True,
        'resource': {
            'id': resource.id,
            'name': resource.name,
            'resource_type': resource.resource_type,
            'x': resource.board_position_x,
            'y': resource.board_position_y,
            'width': resource.board_width,
            'height': resource.board_height,
        }
    })


@login_required
def rack_connections_list(request, pk):
    """
    GET /api/racks/<id>/connections/
    Return JSON list of all connections in a rack.
    """
    rack = _visible_rack(request, pk)
    
    # Get all connections where either from_device or to_device is in this rack
    connections = RackConnection.objects.filter(
        Q(from_device__rack=rack) | Q(to_device__rack=rack)
    ).select_related('from_device', 'to_device')
    
    connections_data = []
    for conn in connections:
        connections_data.append({
            'id': conn.id,
            'from_device_id': conn.from_device.id,
            'from_device_name': conn.from_device.name,
            'from_device_unit': conn.from_device.start_unit,
            'to_device_id': conn.to_device.id,
            'to_device_name': conn.to_device.name,
            'to_device_unit': conn.to_device.start_unit,
            'connection_type': conn.connection_type,
            'from_port': conn.from_port,
            'to_port': conn.to_port,
            'cable_color': conn.cable_color,
            'speed': conn.speed,
        })
    
    return JsonResponse({'connections': connections_data})


@login_required
def device_connections_list(request, pk):
    """
    GET /api/rack-devices/<id>/connections/
    Return JSON list of all connections for a specific device.
    """
    device = _visible_device(request, pk)
    
    # Get all connections where this device is either from or to
    connections = RackConnection.objects.filter(
        Q(from_device=device) | Q(to_device=device)
    ).select_related('from_device', 'to_device')
    
    connections_data = []
    for conn in connections:
        connections_data.append({
            'id': conn.id,
            'from_device_id': conn.from_device.id,
            'from_device_name': conn.from_device.name,
            'to_device_id': conn.to_device.id,
            'to_device_name': conn.to_device.name,
            'connection_type': conn.connection_type,
            'connection_type_display': conn.get_connection_type_display(),
            'from_port': conn.from_port,
            'to_port': conn.to_port,
            'cable_color': conn.cable_color,
            'speed': conn.speed,
            'is_from': conn.from_device.id == device.id,
        })
    
    return JsonResponse({'connections': connections_data})
