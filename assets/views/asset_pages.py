"""Asset list, detail, create, edit, delete, the asset JSON detail and equipment model lookups.

assets.views.asset_pages: moved verbatim from assets/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from ..models import Asset, Relationship
from ..forms import AssetForm
from monitoring.access import org_flag_required, owner
from core.tenancy import is_cross_tenant_user


def _field_filters(assets, asset_type, manufacturer, status, location, needs_reorder):
    """The asset list's column filters (status and location (site) live in
    custom_fields)."""
    if asset_type:
        assets = assets.filter(asset_type=asset_type)
    if manufacturer:
        assets = assets.filter(manufacturer__icontains=manufacturer)
    if status:
        assets = assets.filter(custom_fields__status=status)
    if location:
        assets = assets.filter(custom_fields__location__icontains=location)
    if needs_reorder:
        assets = assets.filter(needs_reorder=True)
    return assets


def _custom_field_choices(assets):
    """The distinct statuses and locations kept in the assets' custom_fields,
    for the filter dropdowns (one query, custom_fields only)."""
    statuses, locations = set(), set()
    for cf in assets.values_list('custom_fields', flat=True):
        if not cf:
            continue
        if cf.get('status'):
            statuses.add(cf['status'])
        if cf.get('location'):
            locations.add(cf['location'])
    return statuses, locations


@login_required
def asset_list(request):
    """
    List assets in the current organization (and its sites) with filters,
    a stable sort and server-side paging. In Global View, MSP staff see every
    customer's assets. Filters, sort and page size are query parameters
    (assets/list_filters.py), so saved views and bookmarks keep working.
    """
    from django.core.paginator import Paginator
    from psa.visibility import is_msp_staff
    from .. import list_filters as lf

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)
    staff_filters = bool(is_msp_staff(request.user))

    if in_global_view:
        # Global view: show all assets across all organizations
        all_assets = Asset.objects.all()
    else:
        # Organization view: show only assets for current org
        all_assets = Asset.objects.for_organization(org)
    # The rows the user's grants reach, with their record scope (117.4).
    all_assets = filter_by_org_perm(all_assets, request.user, 'assets_view')
    assets = all_assets.select_related(
        'organization', 'primary_contact', 'equipment_model__vendor', 'artwork_model', 'hardware',
    ).prefetch_related('tags')

    # Apply filters
    get = request.GET
    filter_type = get.get('type', '')
    filter_manufacturer = get.get('manufacturer', '')
    filter_status = get.get('status', '')
    filter_location = get.get('location', '')
    filter_needs_reorder = get.get('needs_reorder', '')
    filter_q = (get.get('q') or get.get('search') or '').strip()[:100]
    filter_client = get.get('client', '')
    filter_rmm = get.get('rmm', '') if staff_filters else ''
    filter_alerts = get.get('alerts', '') if staff_filters else ''

    # Customers present in the scoped list; any other id is ignored.
    customer_ids = set(all_assets.values_list('organization_id', flat=True).distinct())
    customers = []
    if len(customer_ids) > 1:
        from core.models import Organization
        customers = list(Organization.objects.filter(pk__in=customer_ids).order_by('name')
                         .values('pk', 'name'))
    if filter_client.isdigit() and int(filter_client) in customer_ids:
        assets = assets.filter(organization_id=int(filter_client))
    else:
        filter_client = ''

    assets = _field_filters(assets, filter_type, filter_manufacturer, filter_status, filter_location,
                            filter_needs_reorder)
    assets = lf.text_filter(assets, filter_q)

    has_rmm = False
    if staff_filters:
        from integrations.models import RMMConnection
        has_rmm = RMMConnection.objects.exists()
        if filter_rmm in dict(lf.RMM_STATES):
            assets = lf.rmm_filter(assets, filter_rmm, request.user)
        else:
            filter_rmm = ''
        if filter_alerts == 'active':
            assets = lf.alerts_filter(assets, request.user)
        else:
            filter_alerts = ''

    sort = get.get('sort', '')
    if sort not in lf.SORTS:
        sort = lf.DEFAULT_SORT
    assets = assets.order_by(*lf.SORTS[sort][1])
    per_page = lf.page_size(get.get('per_page'))
    page = Paginator(assets, per_page).get_page(get.get('page'))
    rows = list(page.object_list)

    # Get unique values for filter dropdowns
    manufacturers = all_assets.exclude(manufacturer='').values_list('manufacturer', flat=True).distinct().order_by('manufacturer')
    from assets.custom_types import asset_type_choices
    asset_types = asset_type_choices()

    statuses, locations = _custom_field_choices(all_assets)

    # Asset health feature flags
    from core.models import SystemSetting
    from assets.health import AssetAgeService
    sys_settings = SystemSetting.get_settings_for_request()  # read once per request
    health_enabled = (
        sys_settings.asset_age_warnings_enabled or
        sys_settings.firmware_checks_enabled or
        sys_settings.warranty_checks_enabled
    )
    asset_age_statuses = {}
    if sys_settings.asset_age_warnings_enabled:
        svc = AssetAgeService(sys_settings)
        statuses_by_pk = ((a.pk, svc.get_age_status(a)) for a in rows)  # only the rows on this page
        asset_age_statuses = {pk: status for pk, status in statuses_by_pk if status}

    keep = request.GET.copy()
    keep.pop('page', None)
    filters_active = any([filter_type, filter_manufacturer, filter_status, filter_location,
                          filter_needs_reorder, filter_q, filter_client, filter_rmm, filter_alerts])

    return render(request, 'assets/asset_list.html', {
        'assets': rows,
        'page_obj': page,
        'page_query': keep.urlencode(),
        'total_count': page.paginator.count,
        'any_assets': bool(customer_ids),
        'filters_active': filters_active,
        'manufacturers': manufacturers,
        'asset_types': asset_types,
        'statuses': sorted(statuses),
        'locations': sorted(locations),
        'customers': customers,
        'filter_type': filter_type,
        'filter_manufacturer': filter_manufacturer,
        'filter_status': filter_status,
        'filter_location': filter_location,
        'filter_needs_reorder': filter_needs_reorder,
        'filter_q': filter_q,
        'filter_client': filter_client,
        'filter_rmm': filter_rmm,
        'filter_alerts': filter_alerts,
        'sort': sort,
        'sorts': [(k, v[0]) for k, v in lf.SORTS.items()],
        'per_page': per_page,
        'page_sizes': lf.PAGE_SIZES,
        'rmm_states': lf.RMM_STATES,
        'staff_filters': staff_filters,
        'has_rmm': has_rmm,
        'rmm_rows': lf.rmm_rows(rows, request.user) if staff_filters and has_rmm else {},
        'in_global_view': in_global_view,
        'can_bulk_edit': bool(staff_filters and org and rows),
        'health_enabled': health_enabled,
        'asset_age_enabled': sys_settings.asset_age_warnings_enabled,
        'firmware_enabled': sys_settings.firmware_checks_enabled,
        'warranty_enabled': sys_settings.warranty_checks_enabled,
        'asset_age_statuses': asset_age_statuses,
    })


@login_required
def asset_detail(request, pk):
    """
    View asset details with relationships.
    Supports global view mode for superusers/staff users.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: access asset from any organization
        asset = get_object_or_404(Asset, pk=pk)
        asset_org = asset.organization
    else:
        # Organization view: filter by current org
        asset = get_org_object_or_404(Asset, org, pk=pk)
        asset_org = org
    if not can_view_row(request.user, asset, 'assets_view'):   # same rule as the list (117.4)
        raise Http404

    # Get relationships for this asset's organization
    relationships = list(Relationship.objects.filter(
        organization=asset_org,
        source_type='asset',
        source_id=asset.id
    ))
    # Name and link each related record; one the viewer may not open (or that
    # no longer exists) keeps its type and number.
    from ..relationship_views import get_node_data
    for rel in relationships:
        rel.target_node = get_node_data(asset_org, rel.target_type, rel.target_id, user=request.user)

    # Get asset images
    from files.models import Attachment
    asset_images = Attachment.objects.filter(
        organization=asset_org,
        entity_type='asset',
        entity_id=asset.id,
        content_type__startswith='image/'
    ).order_by('-created_at')[:50]
    from accounts.permission_utils import can_act_on_record
    from files.access import record_files_perm

    def _files_cap(perm):
        # 117.41: the files capability on this asset (org-wide, or own / assigned records).
        return record_files_perm(request.user, asset_org.pk, 'asset', asset.pk, perm)
    if not _files_cap('files_view'):
        # Attachments follow files_view (their downloads already do).
        asset_images = Attachment.objects.none()

    from docs.services.llm_providers import is_llm_configured
    has_ai, _ = is_llm_configured()

    # RMM device data for the RMM tab: only devices of this asset's own
    # customer whose ownership is settled, so a stale cross-customer link
    # never shows another customer's machine here.
    # Technicians only, like the ticket page: RMM status, software, alerts
    # and the console links are MSP working data, never shown to customers.
    # The integrations_view flag (or RMM device access) for this customer
    # decides it, as it does for the same devices under /integrations/.
    from integrations.rmm_association import exposed_devices, summaries_for_asset
    from integrations.rmm_visibility import can_see_rmm_data
    from psa.visibility import is_msp_staff
    if can_see_rmm_data(request.user, asset_org):
        from integrations.rmm_visibility import scope_devices
        rmm_devices = scope_devices(exposed_devices(asset), request.user).prefetch_related('software', 'alerts')
        rmm_summaries = summaries_for_asset(asset)
    else:
        rmm_devices, rmm_summaries = exposed_devices(asset).none(), []

    # Asset health context
    from core.models import SystemSetting
    from assets.health import AssetAgeService
    sys_settings = SystemSetting.get_settings_for_request()  # read once per request
    asset_age_status = None
    if sys_settings.asset_age_warnings_enabled:
        asset_age_status = AssetAgeService(sys_settings).get_age_status(asset)

    # Generated illustration: the documented device (with its fitted modules)
    # when the asset is in the hardware inventory, else the matching catalog model.
    art, device_url = None, None
    try:
        from hardware.matching import artwork_context
        from hardware.rack_art import resolve
        hw, hm = resolve(asset)
        if hw is not None:
            from hardware.device_art import device_faces, device_face_svg
            layout, faces = device_faces(hw)
            art = {'hm': hw.hardware_model, 'generic': hw.hardware_model.is_generic, 'layout': layout,
                   'faces': [{'name': f, 'svg': device_face_svg(hw, f), 'accuracy': layout.face_accuracy(f)}
                             for f in faces]}
            device_url = reverse('hardware:device_detail', args=[hw.pk])
        else:
            # A model picked for the asset's picture also illustrates it
            # when nothing in the catalog matches the recorded model.
            hm = hm or asset.artwork_model
            art = artwork_context(hm) if hm else None
    except Exception:  # noqa: BLE001 — the illustration must never break the asset page
        import logging
        logging.getLogger('assets.views').exception('Asset illustration failed for asset %s', asset.pk)

    from assets.custom_types import display_rows
    from assets.models import SerialEvent
    from assets.serial_lifecycle import history_for_asset
    return render(request, 'assets/asset_detail.html', {
        'serial_history': list(history_for_asset(asset)),
        'serial_manual_events': [c for c in SerialEvent.EVENT_CHOICES if c[0] in SerialEvent.MANUAL_EVENTS],
        'art': art,
        'device_url': device_url,
        'search_q': f'{asset.manufacturer} {asset.model}'.strip(),
        'asset': asset,
        'replaces': list(asset.replaces.filter(organization=asset.organization).order_by('-replaced_on', 'name')[:20]),
        'custom_field_rows': display_rows(asset),
        'relationships': relationships,
        'asset_images': asset_images,
        'can_upload_files': _files_cap('files_upload'),
        'can_delete_files': _files_cap('files_delete'),
        'in_global_view': in_global_view,
        'has_ai': has_ai,
        'rmm_devices': rmm_devices,
        'rmm_summaries': rmm_summaries,
        'can_workspace': is_msp_staff(request.user),
        'asset_age_enabled': sys_settings.asset_age_warnings_enabled,
        'firmware_enabled': sys_settings.firmware_checks_enabled,
        'warranty_enabled': sys_settings.warranty_checks_enabled,
        # 73.5: the one warranty lookup path, started from the asset.
        'can_check_warranty': can_act_on_record(request.user, asset, 'assets_edit'),
        'asset_age_status': asset_age_status,
        # 79.77: what connected applications report for this asset (confirmed links only).
        'connect_subjects': _connect_subjects(request.user, asset),
    })


def _connect_subjects(user, asset):
    try:
        from connect.sync_review import asset_panel
    except ImportError:  # pragma: no cover - the app is always installed
        return []
    return asset_panel(user, asset)


@login_required
@require_write
@require_organization_context
@org_flag_required('assets_create')
def asset_create(request):
    """
    Create new asset.
    """
    org = get_request_organization(request)

    # Check for redirect parameter (e.g., from rack page)
    redirect_to = request.GET.get('redirect') or request.POST.get('redirect')

    if request.method == 'POST':
        form = AssetForm(request.POST, request.FILES, organization=org)
        if form.is_valid():
            asset = form.save(commit=False)
            asset.organization = org
            asset.created_by = request.user

            # Initialize ports if port_count is specified
            port_count = form.cleaned_data.get('port_count')
            if port_count and asset.has_ports():
                # Determine port type based on asset type
                port_type = 'patch_panel' if asset.asset_type in ['patch_panel', 'fiber_panel'] else 'switch'
                asset.initialize_ports(port_count, port_type)

            asset.save()
            form.save_m2m()

            # asset.created / asset.updated webhooks fire from the model
            # signal (core.webhook_signals), so API/mobile/sync paths fire too.

            if port_count and asset.has_ports():
                messages.success(request, f"Asset '{asset.name}' created successfully with {port_count} ports.")
            else:
                messages.success(request, f"Asset '{asset.name}' created successfully.")

            # Handle redirect
            if redirect_to and redirect_to.startswith('rack_'):
                # Extract rack ID from "rack_123" format
                try:
                    rack_id = redirect_to.split('_')[1]
                    return redirect('monitoring:rack_device_create', rack_id=rack_id)
                except (IndexError, ValueError):
                    pass

            return redirect('assets:asset_detail', pk=asset.pk)
    else:
        form = AssetForm(organization=org)

    return render(request, 'assets/asset_form.html', {
        'form': form,
        'action': 'Create',
        'redirect_to': redirect_to,  # Pass to template for hidden field
    })


@login_required
@org_handoff
@require_write
@org_flag_required('assets_edit', owner(Asset))
def asset_edit(request, pk):
    """
    Edit asset.
    """
    org = get_request_organization(request)

    # In global view mode, get asset without org filter and use asset's org
    if org is None:
        asset = get_object_or_404(Asset, pk=pk)
        org = asset.organization
    else:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    if not can_view_row(request.user, asset, 'assets_view'):   # same rule as the list (117.4)
        raise Http404

    if request.method == 'POST':
        form = AssetForm(request.POST, request.FILES, instance=asset, organization=org)
        if form.is_valid():
            # Track if port count changed
            old_port_count = asset.get_port_count()
            new_port_count = form.cleaned_data.get('port_count')

            asset = form.save(commit=False)
            asset._serial_actor = request.user  # serial history (assets.serial_lifecycle)

            # Re-initialize ports if count changed
            if new_port_count and asset.has_ports() and new_port_count != old_port_count:
                port_type = 'patch_panel' if asset.asset_type in ['patch_panel', 'fiber_panel'] else 'switch'
                asset.initialize_ports(new_port_count, port_type)
                messages.info(request, f"Port configuration updated to {new_port_count} ports.")

            asset.save()
            form.save_m2m()

            # asset.created / asset.updated webhooks fire from the model
            # signal (core.webhook_signals), so API/mobile/sync paths fire too.

            messages.success(request, f"Asset '{asset.name}' updated successfully.")
            return redirect('assets:asset_detail', pk=asset.pk)
    else:
        form = AssetForm(instance=asset, organization=org)

    return render(request, 'assets/asset_form.html', {
        'form': form,
        'asset': asset,
        'action': 'Edit',
    })


@login_required
@require_write
@org_flag_required('assets_delete', owner(Asset))
def asset_delete(request, pk):
    """
    Delete asset.
    """
    org = get_request_organization(request)
    asset = get_org_object_or_404(Asset, org, pk=pk)

    if request.method == 'POST':
        name = asset.name
        asset.delete()
        messages.success(request, f"Asset '{name}' deleted successfully.")
        return redirect('assets:asset_list')

    return render(request, 'assets/asset_confirm_delete.html', {
        'asset': asset,
    })


# SR-13: no CSRF exemption; the rack and closet pages send X-CSRFToken.
@login_required
@org_flag_required({'GET': 'assets_view', 'PATCH': 'assets_edit'}, owner(Asset), json=True)
def asset_api_detail(request, pk):  # Write permission for PATCH is enforced by org_flag_required above.
    """
    GET  /assets/api/assets/<pk>/  — return asset info as JSON
    PATCH /assets/api/assets/<pk>/ — update editable fields
    """
    import json

    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        # SR-15: no customer selected - only assets of customers the user
        # holds the permission at, within their reach (besides the decorator).
        from accounts.permission_utils import filter_by_org_perm
        from core.tenancy import accessible_org_ids
        flag = 'assets_edit' if request.method == 'PATCH' else 'assets_view'
        qs = filter_by_org_perm(Asset.objects.all(), request.user, flag)
        reach = accessible_org_ids(request)
        if reach is not None:
            qs = qs.filter(organization_id__in=reach)
        asset = get_object_or_404(qs, pk=pk)

    if request.method == 'GET':
        return JsonResponse({
            'id': asset.id,
            'name': asset.name,
            'asset_type': asset.asset_type,
            'asset_type_display': asset.get_asset_type_display(),
            'hostname': asset.hostname,
            'ip_address': str(asset.ip_address) if asset.ip_address else '',
            'mac_address': asset.mac_address,
            'os_name': asset.os_name,
            'os_version': asset.os_version,
            'cpu': asset.cpu,
            'ram_gb': asset.ram_gb,
            'storage': asset.storage,
            'manufacturer': asset.manufacturer,
            'model': asset.model,
            'serial_number': asset.serial_number,
            'port_count': asset.port_count,
        })

    if request.method == 'PATCH':
        # Require write permission: require_write's rule (117.44: no Django
        # admin-site flag shortcut).
        from core.decorators import passes_require_write
        if not passes_require_write(request):
            return JsonResponse({'success': False, 'error': 'Write permission required'}, status=403)

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

        allowed = ['hostname', 'ip_address', 'mac_address', 'os_name', 'os_version',
                   'cpu', 'ram_gb', 'storage']
        for field in allowed:
            if field in data:
                val = data[field]
                if field == 'ip_address' and val == '':
                    val = None
                if field == 'ram_gb':
                    try:
                        val = int(val) if val else None
                    except (ValueError, TypeError):
                        return JsonResponse({'success': False, 'error': 'ram_gb must be a number'}, status=400)
                setattr(asset, field, val)
        try:
            asset.save()
        except Exception:
            import logging
            logging.getLogger('assets').exception('asset_api_detail save failed pk=%s', pk)
            return JsonResponse({'success': False, 'error': 'Save failed'}, status=500)

        return JsonResponse({'success': True})

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
def equipment_model_api(request, pk):
    """
    API endpoint to return equipment model data as JSON.
    Used for auto-populating asset forms.
    """
    from django.http import JsonResponse
    from ..models import EquipmentModel

    try:
        equipment = EquipmentModel.objects.select_related('vendor').get(pk=pk)

        data = {
            'vendor_name': equipment.vendor.name,
            'model_name': equipment.model_name,
            'is_rackmount': equipment.is_rackmount,
            'rack_units': equipment.rack_units,
            'equipment_type': equipment.equipment_type,
        }

        return JsonResponse(data)
    except EquipmentModel.DoesNotExist:
        return JsonResponse({'error': 'Equipment model not found'}, status=404)


@login_required
def equipment_models_by_vendor_api(request, vendor_id):
    """
    API endpoint to return equipment models for a specific vendor.
    Used for cascading dropdown functionality.
    """
    from django.http import JsonResponse
    from ..models import EquipmentModel

    models = EquipmentModel.objects.filter(
        vendor_id=vendor_id,
        is_active=True
    ).values('id', 'model_name', 'equipment_type').order_by('model_name')

    return JsonResponse(list(models), safe=False)
