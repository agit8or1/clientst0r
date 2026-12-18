"""RMM association review, device decisions and the device map data.

integrations.views.rmm_review: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.urls import reverse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import JsonResponse
from core.middleware import get_request_organization
from django.core.exceptions import PermissionDenied
from ..models import RMMConnection, RMMDevice
from ..providers.rmm import get_rmm_provider
from ..ownership import can_sync_platform, get_connection_or_404, integration_access
from .common import logger, rmm_staff_only


def _refuse_blocked_device(request, device):
    """The device pages and the console link follow rmm_permissions, as the
    asset device workspace does: a technician under containment, an explicit
    deny or a customer restriction at the device's customer gets 403. (Being
    merely ungranted keeps working, as before Phase 8.)"""
    from rmm_permissions.decision import audit_denial, can
    decision = can(request.user, device.organization, 'device.view', device=device)
    # rmm_permissions' tenant step accepts a multi-customer connection
    # owned by the MSP's organization (the device's customer decides).
    if decision.blocked:
        try:
            audit_denial(request.user, device.organization, 'device.view', decision.reason,
                         device=device, request=request)
        except Exception:
            pass
        raise PermissionDenied(decision.reason or 'Device access is blocked.')


# ---------------------------------------------------------------------------
# RMM association review: customers that couldn't be resolved, devices the RMM
# moved to another customer, and asset matches that need a technician.
# ---------------------------------------------------------------------------

def _can_decide(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return False
    if get_request_organization(request) is None:
        # Global view: placing a platform connection's devices with
        # customers is for platform staff who may sync platform integrations.
        return can_sync_platform(request.user)
    # Inside a customer: require_write's rule (117.44: no Django
    # admin-site flag shortcut).
    from core.decorators import passes_require_write
    return passes_require_write(request)


def _candidate_assets(device):
    from assets.models import Asset
    if not device.is_exposed:
        return []
    ids = [i for i in (device.link_candidates or []) if isinstance(i, int)]
    picked = list(Asset.objects.filter(organization_id=device.organization_id, pk__in=ids))
    return picked


def _customer_assets(device):
    from assets.models import Asset
    if not device.is_exposed:
        return []
    skip = [i for i in (device.link_candidates or []) if isinstance(i, int)]
    return list(Asset.objects.filter(organization_id=device.organization_id).exclude(pk__in=skip)
                .order_by('name')[:500])


def _review_queryset(connection, request):
    """Devices of `connection` that need a decision, as this request may see
    them: asset-match reviews of devices whose customer the technician may
    see (integrations.rmm_visibility), and unresolved / moved devices — which
    belong to no customer yet — only for technicians who reach every customer
    with nothing blocked, or who may decide for this connection (_can_decide:
    its owner's administrators; platform staff in global view)."""
    from django.db.models import Q
    from ..rmm_visibility import rmm_scope
    scope = rmm_scope(request.user)
    need = scope.q() & Q(link_status=RMMDevice.LINK_REVIEW)
    if scope.is_global or (not scope.nothing and _can_decide(request)):
        need |= ~Q(ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
    return (RMMDevice.objects.filter(connection=connection)
            .filter(need)
            .select_related('organization', 'pending_organization', 'linked_asset')
            .order_by('ownership_status', 'client_name', 'device_name'))


@login_required
@rmm_staff_only
@integration_access('read')
def rmm_review(request, pk):
    """Staff-only queue for one connection: unresolved customers, upstream
    moves and asset matches that need a decision."""
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied
    connection = get_connection_or_404(request, RMMConnection, pk, 'read')
    from assets.models import Asset
    from core.models import Organization
    items = []
    for device in _review_queryset(connection, request):
        candidates = []
        if device.is_exposed and device.link_status == RMMDevice.LINK_REVIEW:
            candidates = list(Asset.objects.filter(organization_id=device.organization_id,
                                                   pk__in=[i for i in device.link_candidates or []
                                                           if isinstance(i, int)]))
        items.append({'device': device, 'candidates': candidates})
    return render(request, 'integrations/rmm_review.html', {
        'connection': connection,
        'items': items,
        'organizations': Organization.objects.filter(is_active=True).order_by('name'),
        'can_decide': _can_decide(request),
    })


@login_required
@rmm_staff_only
@require_POST
def rmm_device_decide(request, pk):
    """Apply a technician's decision about one device."""
    from assets.models import Asset
    from core.models import Organization
    from .. import rmm_association as ra
    if not _can_decide(request):
        raise PermissionDenied
    device = get_object_or_404(RMMDevice.objects.select_related('connection', 'organization'), pk=pk)
    # A device already placed with a customer is decided only by technicians
    # who may see that customer's devices (integrations.rmm_visibility).
    from ..rmm_visibility import can_see_device, rmm_scope
    if rmm_scope(request.user).nothing or (device.is_exposed and not can_see_device(request.user, device)):
        raise PermissionDenied
    # The connection's owner decides: the device is reached through its
    # connection, never through the (possibly unset) device customer. A
    # platform connection's devices are decided in global view only.
    get_connection_or_404(request, RMMConnection, device.connection_id, 'write')
    action = request.POST.get('action', '')
    from core.safe_redirect import safe_post_next
    back = safe_post_next(request, reverse('integrations:rmm_review', args=[device.connection_id]))
    try:
        if action in ('assign_customer', 'map_customer'):
            target = get_object_or_404(Organization, pk=request.POST.get('organization'), is_active=True)
            # A single-customer connection places devices within that
            # customer (and its sub-customers) only; a multi-customer
            # connection's devices go to customers where the decider may sync
            # integrations. Before this any active organization id was
            # accepted, so devices (and their auto-created assets) could be
            # moved into an unrelated customer.
            from core.utils import descendant_org_ids
            from accounts.permission_utils import has_perm_for_org
            conn = device.connection
            if conn.is_single_customer:
                if target.pk not in descendant_org_ids(conn.organization_id):
                    raise PermissionDenied
            elif not (request.user.is_superuser
                      or has_perm_for_org(request.user, target, 'integrations_sync')):
                raise PermissionDenied
            done = ra.assign_customer(device, target, request.user, map_all=(action == 'map_customer'))
            messages.success(request, f'{len(done)} device(s) assigned to {target.name}.')
        elif action == 'link_asset':
            asset = get_object_or_404(Asset, pk=request.POST.get('asset'))
            ra.link_asset(device, asset, request.user)
            messages.success(request, f'Linked {device.device_name} to {asset.name}.')
        elif action == 'create_asset':
            asset = ra.create_linked_asset(device, request.user)
            messages.success(request, f'Created asset {asset.name} and linked it.')
        elif action == 'leave_unlinked':
            ra.leave_unlinked(device, request.user)
            messages.success(request, f'{device.device_name} stays unlinked; syncs will not link it again.')
        elif action == 'match_automatically':
            ra.match_automatically(device, request.user)
            messages.success(request, f'{device.device_name} will be matched automatically on the next sync.')
        else:
            messages.error(request, 'Unknown action.')
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect(back)


@login_required
@rmm_staff_only
def rmm_device_open(request, pk):
    """Open a device in its RMM console via a short-lived vendor link,
    fetched on the server so no API credential reaches the browser."""
    from psa.visibility import is_msp_staff
    from ..providers.rmm.console import validated_console_url
    if not is_msp_staff(request.user):
        raise PermissionDenied
    org = get_request_organization(request)
    from core.utils import descendant_org_ids
    from ..rmm_visibility import scope_devices
    device = get_object_or_404(
        scope_devices(RMMDevice.objects.all(), request.user, within=descendant_org_ids(org))
        .select_related('connection'), pk=pk)
    _refuse_blocked_device(request, device)
    provider = get_rmm_provider(device.connection)
    url = ''
    if getattr(provider, 'console_link_mode', 'none') == 'on_demand':
        try:
            url = validated_console_url(provider.fetch_console_url(device),
                                        provider.console_hosts(device.connection))
        except Exception as exc:
            logger.warning(f'RMM console link for device {device.pk} unavailable: {exc}')
    if not url:
        messages.error(request, f'{device.connection.get_provider_type_display()} did not return a link for '
                                f'{device.device_name} (ID {device.external_id}). Search for it in the console.')
        return redirect('integrations:rmm_device_detail', pk=device.pk)
    return redirect(url)


@login_required
@rmm_staff_only
@integration_access('admin')
def rmm_device_delete(request, pk):
    """Delete an RMM device (orphaned or synced).

    The device is looked up inside the selected organization (and its
    descendants): its own customer, or the owner of its connection for a
    device whose customer isn't settled. Anything else, and everything when
    no organization is selected, is a 404 so the device's existence isn't
    confirmed. Until v3.17.661 the organization was compared only when one
    was selected, so with none selected any signed-in user could delete any
    customer's device."""
    from django.db.models import Q
    from core.utils import descendant_org_ids
    org = get_request_organization(request)
    if org is None:
        # Global view (platform administrators, checked by the decorator):
        # devices of platform-owned connections only.
        scope = Q(connection__organization__isnull=True)
    else:
        ids = descendant_org_ids(org)
        scope = Q(organization_id__in=ids) | Q(connection__organization_id__in=ids)
    device = get_object_or_404(
        RMMDevice.objects.select_related('connection', 'organization').filter(scope), pk=pk)

    if request.method == 'POST':
        device_name = device.device_name
        connection_name = device.connection.name if device.connection else 'Unknown'

        try:
            device_pk, external_id = device.pk, device.external_id
            device_org, device_org_id, connection_id = device.organization, device.organization_id, device.connection_id
            device.delete()
            from audit.models import AuditLog
            AuditLog.log(user=request.user, action='delete', organization=device_org or org,
                         object_type='rmm_device', object_id=device_pk,
                         object_repr=f'{device_name} ({connection_name})'[:255],
                         description=f'Deleted RMM device {device_name} (external ID {external_id}) '
                                     f'from {connection_name}',
                         path=request.path,
                         extra_data={'connection_id': connection_id,
                                     'organization_id': device_org_id,
                                     'external_id': external_id})

            messages.success(request, f"✓ RMM device '{device_name}' from {connection_name} deleted successfully.")
            logger.info(f"RMM device '{device_name}' (pk={pk}) deleted successfully")
        except Exception as e:
            logger.error(f"Error deleting RMM device '{device_name}': {e}")
            messages.error(request, f"❌ Error deleting device: {str(e)[:100]}")

        return redirect('integrations:rmm_devices')

    return render(request, 'integrations/rmm_device_confirm_delete.html', {
        'device': device,
    })


@login_required
@rmm_staff_only
def rmm_device_map_data(request):
    """Return GeoJSON for RMM devices with location data (organization-specific)."""
    organization = request.current_organization

    if not organization:
        return JsonResponse({'error': 'No organization selected'}, status=400)

    # Get all devices for this organization with coordinates
    from ..rmm_visibility import scope_devices
    devices = scope_devices(RMMDevice.objects.all(), request.user, within=[organization.pk]).filter(
        latitude__isnull=False,
        longitude__isnull=False
    ).select_related('connection').values(
        'id', 'device_name', 'device_type', 'manufacturer', 'model',
        'latitude', 'longitude', 'is_online', 'last_seen',
        'connection__id', 'connection__name'
    )

    # Build GeoJSON feature collection
    features = []
    for device in devices:
        # Determine marker color based on status
        color = 'green' if device['is_online'] else 'red'

        features.append({
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [float(device['longitude']), float(device['latitude'])]
            },
            'properties': {
                'id': device['id'],
                'name': device['device_name'],
                'type': device['device_type'],
                'manufacturer': device['manufacturer'],
                'model': device['model'],
                'is_online': device['is_online'],
                'last_seen': device['last_seen'].isoformat() if device['last_seen'] else None,
                'connection_id': device['connection__id'],
                'connection_name': device['connection__name'],
                'url': f"/integrations/rmm/devices/{device['id']}/",
                'marker_type': 'device',
                'marker_color': color
            }
        })

    return JsonResponse({
        'type': 'FeatureCollection',
        'features': features
    })


@login_required
@rmm_staff_only
def global_rmm_device_map_data(request):
    """Return GeoJSON for RMM devices with location data (all organizations, superusers and staff only)."""
    # Check if user is staff (MSP tech) or superuser
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False

    if not (request.user.is_superuser or is_staff):
        return JsonResponse({'error': 'Permission denied'}, status=403)


    # Get all devices with coordinates across all organizations
    # Every customer this technician may see, and only those: until this
    # release any MSP staff member got every customer's device locations.
    from ..rmm_visibility import scope_devices
    devices = scope_devices(RMMDevice.objects.all(), request.user).filter(
        latitude__isnull=False,
        longitude__isnull=False
    ).select_related('connection', 'organization').values(
        'id', 'device_name', 'device_type', 'manufacturer', 'model',
        'latitude', 'longitude', 'is_online', 'last_seen',
        'connection__id', 'connection__name',
        'organization__id', 'organization__name'
    )

    # Build GeoJSON feature collection
    features = []
    for device in devices:
        # Determine marker color based on status
        color = 'green' if device['is_online'] else 'red'

        features.append({
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [float(device['longitude']), float(device['latitude'])]
            },
            'properties': {
                'id': device['id'],
                'name': device['device_name'],
                'type': device['device_type'],
                'manufacturer': device['manufacturer'],
                'model': device['model'],
                'is_online': device['is_online'],
                'last_seen': device['last_seen'].isoformat() if device['last_seen'] else None,
                'connection_id': device['connection__id'],
                'connection_name': device['connection__name'],
                'organization_id': device['organization__id'],
                'organization_name': device['organization__name'],
                'url': f"/integrations/rmm/devices/{device['id']}/",
                'marker_type': 'device',
                'marker_color': color
            }
        })

    return JsonResponse({
        'type': 'FeatureCollection',
        'features': features
    })
