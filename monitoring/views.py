"""
Monitoring views - Website monitoring, Racks, IPAM
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.db.models import Q
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from .models import WebsiteMonitor, Expiration, Rack, RackDevice, RackConnection, Subnet, IPAddress
from .access import monitoring_perm, owner
from .forms import (
    WebsiteMonitorForm, ExpirationForm, RackForm, RackDeviceForm,
    SubnetForm, IPAddressForm
)
from assets.models import Asset
from core.tenancy import is_cross_tenant_user


def _global_rows(request, qs, field='organization'):
    """Global view (no client selected): the rows of every client this user
    holds monitoring_view in, within their reach — the rule every other
    cross-client list applies (accounts.permission_utils.filter_by_org_perm,
    core.tenancy.accessible_org_ids). Before v3.17.681 global view returned
    every client's rows to anyone allowed into /monitoring/."""
    from accounts.permission_utils import filter_by_org_perm
    from core.tenancy import accessible_org_ids
    qs = filter_by_org_perm(qs, request.user, 'monitoring_view', field=field)
    reach = accessible_org_ids(request)
    if reach is not None:
        qs = qs.filter(**{f'{field}_id__in': reach})
    return qs


def _org_get_or_404(model, org, **kwargs):
    """get_object_or_404 scoped to org. Skips org filter in global view (org=None)."""
    if org:
        kwargs['organization'] = org
    return get_object_or_404(model, **kwargs)


# ============================================================================
# Website Monitoring
# ============================================================================

@login_required
def website_monitor_list(request):
    """List all website monitors in current organization or all monitors in global view."""
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: show all monitors across all organizations
        monitors = _global_rows(request, WebsiteMonitor.objects.all()).select_related('organization')
    else:
        # Organization view: show only monitors for current org
        monitors = WebsiteMonitor.objects.filter(organization=org).select_related('organization')

    # Filter by status
    status_filter = request.GET.get('status')
    if status_filter:
        monitors = monitors.filter(status=status_filter)

    # Search
    query = request.GET.get('q')
    if query:
        monitors = monitors.filter(
            Q(url__icontains=query) |
            Q(name__icontains=query) |
            Q(organization__name__icontains=query)
        )
    monitors = monitors.order_by('organization__name', 'name')

    return render(request, 'monitoring/website_monitor_list.html', {
        'monitors': monitors,
        'status_filter': status_filter,
        'query': query,
        'in_global_view': in_global_view,
    })


@login_required
@require_write
@require_organization_context
@monitoring_perm('monitoring_create')
def website_monitor_create(request):
    """Create website monitor."""
    org = get_request_organization(request)

    if request.method == 'POST':
        form = WebsiteMonitorForm(request.POST, organization=org)
        if form.is_valid():
            monitor = form.save(commit=False)
            monitor.organization = org
            monitor.save()
            messages.success(request, f'Website monitor "{monitor.url}" created.')
            return redirect('monitoring:website_monitor_detail', pk=monitor.pk)
    else:
        form = WebsiteMonitorForm(organization=org)

    return render(request, 'monitoring/website_monitor_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@monitoring_perm(None)
def website_monitor_detail(request, pk):
    """
    View website monitor details.
    Supports global view mode for superusers/staff users.
    Redirects to list (with message) if monitor not found in current org context.
    """
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    is_privileged = request.user.is_superuser or is_staff

    # Privileged users can open a monitor of any customer they hold
    # monitoring_view at (same scope as the global list); others are scoped
    # to the current customer.
    if is_privileged:
        monitor = (_global_rows(request, WebsiteMonitor.objects.all())
                   .select_related('organization').filter(pk=pk).first())
    else:
        monitor = WebsiteMonitor.objects.select_related('organization').filter(pk=pk, organization=org).first()
    if monitor is None:
        messages.warning(request, 'That monitor is not available to you here.')
        return redirect('monitoring:website_monitor_list')

    return render(request, 'monitoring/website_monitor_detail.html', {
        'monitor': monitor,
        'in_global_view': not org and is_privileged,
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(WebsiteMonitor))
def website_monitor_edit(request, pk):
    """Edit website monitor."""
    org = get_request_organization(request)
    monitor = _org_get_or_404(WebsiteMonitor, org, pk=pk)

    if request.method == 'POST':
        form = WebsiteMonitorForm(request.POST, instance=monitor, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'Website monitor "{monitor.url}" updated.')
            return redirect('monitoring:website_monitor_detail', pk=monitor.pk)
    else:
        form = WebsiteMonitorForm(instance=monitor, organization=org)

    return render(request, 'monitoring/website_monitor_form.html', {
        'form': form,
        'monitor': monitor,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(WebsiteMonitor))
def website_monitor_delete(request, pk):
    """Delete website monitor.

    v3.17.316: privileged users (superuser / staff) can delete monitors
    in global view too. Previously the view forced
    `organization=org` even when `org` was None — every monitor has
    an organization, so the lookup always 404'd in global view.
    """
    org = get_request_organization(request)
    is_staff = getattr(request, 'is_staff_user', False)
    is_privileged = request.user.is_superuser or is_staff

    if is_privileged:
        monitor = get_object_or_404(WebsiteMonitor, pk=pk)
    else:
        monitor = _org_get_or_404(WebsiteMonitor, org, pk=pk)

    if request.method == 'POST':
        url = monitor.url
        monitor.delete()
        messages.success(request, f'Website monitor "{url}" deleted.')
        return redirect('monitoring:website_monitor_list')

    return render(request, 'monitoring/website_monitor_confirm_delete.html', {
        'monitor': monitor,
    })


@login_required
@require_write
@monitoring_perm('monitoring_trigger', owner(WebsiteMonitor))
def website_monitor_check(request, pk):
    """Manually trigger website check.

    Privileged users (superuser/staff) can check any monitor regardless of
    current org context.  Returns JSON when called with XMLHttpRequest so the
    list page can stay in place and show an inline result.
    """
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    is_privileged = request.user.is_superuser or is_staff
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if is_privileged:
        try:
            monitor = WebsiteMonitor.objects.get(pk=pk)
        except WebsiteMonitor.DoesNotExist:
            if is_ajax:
                return JsonResponse({'success': False, 'error': 'Monitor not found.'}, status=404)
            messages.error(request, 'Monitor not found.')
            return redirect('monitoring:website_monitor_list')
    else:
        try:
            monitor = WebsiteMonitor.objects.get(pk=pk, organization=org)
        except WebsiteMonitor.DoesNotExist:
            if is_ajax:
                return JsonResponse({'success': False, 'error': 'Monitor not found in current organisation.'}, status=404)
            messages.warning(request, 'That monitor is not available in the current organisation.')
            return redirect('monitoring:website_monitor_list')

    try:
        monitor.check_status()
        if is_ajax:
            return JsonResponse({
                'success': True,
                'status': monitor.status,
                'status_display': monitor.get_status_display() if hasattr(monitor, 'get_status_display') else monitor.status,
                'response_time': monitor.last_response_time_ms,
                'last_checked': monitor.last_checked_at.strftime('%Y-%m-%d %H:%M') if monitor.last_checked_at else '',
            })
        messages.success(request, f'Website "{monitor.url}" checked successfully.')
    except Exception as e:
        if is_ajax:
            return JsonResponse({'success': False, 'error': public_error(e, 'Error checking website')}, status=500)
        messages.error(request, public_error(e, 'Error checking website'))

    return redirect('monitoring:website_monitor_detail', pk=monitor.pk)


# ============================================================================
# Expirations
# ============================================================================

@login_required
def expiration_list(request):
    """List all expirations."""
    org = get_request_organization(request)
    # MSP staff (User Type Staff); 117.44: not the Django admin-site flag.
    is_staff = getattr(request, 'is_staff_user', False)
    if not org and (request.user.is_superuser or is_staff):
        expirations = _global_rows(request, Expiration.objects.all()).select_related('organization').order_by('expires_at')
    else:
        expirations = Expiration.objects.filter(organization=org).order_by('expires_at')

    return render(request, 'monitoring/expiration_list.html', {
        'expirations': expirations,
    })


@login_required
@require_write
@monitoring_perm('monitoring_create')
def expiration_create(request):
    """Create expiration."""
    org = get_request_organization(request)

    # Require organization context for creating expirations
    if not org:
        messages.error(request, 'Organization context required to create expirations.')
        return redirect('accounts:organization_list')

    if request.method == 'POST':
        form = ExpirationForm(request.POST, organization=org)
        if form.is_valid():
            expiration = form.save(commit=False)
            expiration.organization = org
            expiration.save()
            messages.success(request, f'Expiration "{expiration.title}" created.')
            return redirect('monitoring:expiration_list')
    else:
        form = ExpirationForm(organization=org)

    return render(request, 'monitoring/expiration_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(Expiration))
def expiration_edit(request, pk):
    """Edit expiration."""
    org = get_request_organization(request)
    expiration = _org_get_or_404(Expiration, org, pk=pk)

    if request.method == 'POST':
        form = ExpirationForm(request.POST, instance=expiration, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'Expiration "{expiration.title}" updated.')
            return redirect('monitoring:expiration_list')
    else:
        form = ExpirationForm(instance=expiration, organization=org)

    return render(request, 'monitoring/expiration_form.html', {
        'form': form,
        'expiration': expiration,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(Expiration))
def expiration_delete(request, pk):
    """Delete expiration."""
    org = get_request_organization(request)
    expiration = _org_get_or_404(Expiration, org, pk=pk)

    if request.method == 'POST':
        title = expiration.title
        expiration.delete()
        messages.success(request, f'Expiration "{title}" deleted.')
        return redirect('monitoring:expiration_list')

    return render(request, 'monitoring/expiration_confirm_delete.html', {
        'expiration': expiration,
    })


# ============================================================================
# Rack Management
# ============================================================================

@login_required
def rack_list(request):
    """List all racks."""
    org = get_request_organization(request)
    # MSP staff (User Type Staff); 117.44: not the Django admin-site flag.
    is_staff = getattr(request, 'is_staff_user', False)
    if not org and (request.user.is_superuser or is_staff):
        racks = _global_rows(request, Rack.objects.all()).select_related('organization')
    else:
        racks = Rack.objects.filter(organization=org)

    return render(request, 'monitoring/rack_list.html', {
        'racks': racks,
        'in_global_view': not org,
    })


@login_required
@require_write
@require_organization_context
@monitoring_perm('monitoring_create')
def rack_create(request):
    """Create rack."""
    org = get_request_organization(request)

    if request.method == 'POST':
        form = RackForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            rack = form.save()
            messages.success(request, f'Rack "{rack.name}" created.')
            return redirect('monitoring:rack_detail', pk=rack.pk)
        else:
            # Log form errors for debugging
            import logging
            logger = logging.getLogger('monitoring')
            logger.error(f"Rack form validation failed: {form.errors}")
            messages.error(request, 'Please correct the errors below.')
    else:
        form = RackForm(organization=org, user=request.user)

    return render(request, 'monitoring/rack_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@monitoring_perm(None)
def rack_detail(request, pk):
    """View rack details with visual layout."""
    org = get_request_organization(request)
    rack = _org_get_or_404(Rack, org, pk=pk)

    # Get devices ordered by position
    devices = rack.rack_devices.select_related('asset', 'equipment_model').order_by('start_unit')

    # Get rack resources (patch panels, switches, etc.) with positions
    rack_resources = rack.resources.filter(rack_position__isnull=False).order_by('rack_position')

    # Create rack layout (list of units)
    rack_units = []
    for unit_num in range(rack.units, 0, -1):  # Top to bottom
        # Find device that occupies this unit (can't use database filter on property)
        device = None
        for d in devices:
            if d.start_unit <= unit_num <= d.end_unit:
                device = d
                break

        rack_units.append({
            'number': unit_num,
            'device': device,
            'is_start': device and device.start_unit == unit_num if device else False,
        })

    # Get available rack-mountable assets not yet in this rack
    existing_asset_ids = devices.filter(asset__isnull=False).values_list('asset_id', flat=True)
    from accounts.permission_utils import filter_by_org_perm
    available_rack_assets = filter_by_org_perm(Asset.objects.filter(
        organization=org,
        is_rackmount=True
    ), request.user, 'assets_view').exclude(
        id__in=existing_asset_ids
    ).order_by('name')

    # All org assets for the inline edit modal asset selector
    all_org_assets = filter_by_org_perm(
        Asset.objects.filter(organization=org), request.user, 'assets_view',
    ).order_by('name').values('id', 'name') if org else Asset.objects.none()

    # Query rack images
    from files.models import Attachment
    rack_images = Attachment.objects.filter(
        organization=org,
        entity_type='rack',
        entity_id=rack.id,
        content_type__startswith='image/'
    ).order_by('-created_at')
    from files.access import record_files_perm

    def _files_cap(perm):
        # 117.41: the files capability on this rack (org-wide, or own / assigned records).
        return record_files_perm(request.user, org.pk, 'rack', rack.pk, perm)
    if not _files_cap('files_view'):
        # Attachments follow files_view (their downloads already do).
        rack_images = Attachment.objects.none()

    return render(request, 'monitoring/rack_detail.html', {
        'rack': rack,
        'devices': devices,
        'rack_resources': rack_resources,
        'rack_units': rack_units,
        'available_rack_assets': available_rack_assets,
        'all_org_assets': list(all_org_assets),
        'rack_images': rack_images,
        'can_upload_files': _files_cap('files_upload'),
        'can_delete_files': _files_cap('files_delete'),
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(Rack))
def rack_edit(request, pk):
    """Edit rack."""
    org = get_request_organization(request)
    rack = _org_get_or_404(Rack, org, pk=pk)

    if request.method == 'POST':
        form = RackForm(request.POST, instance=rack, organization=org, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, f'Rack "{rack.name}" updated.')
            return redirect('monitoring:rack_detail', pk=rack.pk)
    else:
        form = RackForm(instance=rack, organization=org, user=request.user)

    return render(request, 'monitoring/rack_form.html', {
        'form': form,
        'rack': rack,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(Rack))
def rack_delete(request, pk):
    """Delete rack."""
    org = get_request_organization(request)
    rack = _org_get_or_404(Rack, org, pk=pk)

    if request.method == 'POST':
        name = rack.name
        rack.delete()
        messages.success(request, f'Rack "{name}" deleted.')
        return redirect('monitoring:rack_list')

    return render(request, 'monitoring/rack_confirm_delete.html', {
        'rack': rack,
    })


@login_required
@require_write
@monitoring_perm('monitoring_create', owner(Rack, kwarg='rack_id'))
def rack_device_create(request, rack_id):
    """Add asset to rack."""
    org = get_request_organization(request)
    rack = _org_get_or_404(Rack, org, pk=rack_id)

    if request.method == 'POST':
        form = RackDeviceForm(request.POST, request.FILES, rack=rack, organization=org)
        if form.is_valid():
            device = form.save(commit=False)
            device.rack = rack
            device.save()
            messages.success(request, f'Asset "{device.name}" added to rack.')
            return redirect('monitoring:rack_detail', pk=rack.pk)
    else:
        # Pre-populate start_unit if passed via query parameter
        initial_data = {}
        start_unit = request.GET.get('start_unit')
        if start_unit:
            try:
                initial_data['start_unit'] = int(start_unit)
            except (ValueError, TypeError):
                pass

        form = RackDeviceForm(rack=rack, organization=org, initial=initial_data)

    return render(request, 'monitoring/rack_device_form.html', {
        'form': form,
        'rack': rack,
        'action': 'Add',
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(RackDevice, 'rack__organization_id'))
def rack_device_edit(request, pk):
    """Edit rack asset."""
    device = get_object_or_404(RackDevice, pk=pk)
    org = get_request_organization(request)

    if device.rack.organization != org:
        messages.error(request, 'Asset not found.')
        return redirect('monitoring:rack_list')

    if request.method == 'POST':
        form = RackDeviceForm(request.POST, request.FILES, instance=device, rack=device.rack, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'Asset "{device.name}" updated.')
            if device.rack.rack_type in ('network_closet', 'data_closet'):
                return redirect('monitoring:network_closet_detail', pk=device.rack.pk)
            return redirect('monitoring:rack_detail', pk=device.rack.pk)
    else:
        form = RackDeviceForm(instance=device, rack=device.rack, organization=org)

    return render(request, 'monitoring/rack_device_form.html', {
        'form': form,
        'device': device,
        'rack': device.rack,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(RackDevice, 'rack__organization_id'))
def rack_device_delete(request, pk):
    """Delete rack device."""
    device = get_object_or_404(RackDevice, pk=pk)
    org = get_request_organization(request)

    if device.rack.organization != org:
        messages.error(request, 'Device not found.')
        return redirect('monitoring:rack_list')

    rack = device.rack

    if request.method == 'POST':
        name = device.name
        device.delete()
        messages.success(request, f'Device "{name}" removed from rack.')
        return redirect('monitoring:rack_detail', pk=rack.pk)

    return render(request, 'monitoring/rack_device_confirm_delete.html', {
        'device': device,
        'rack': rack,
    })


# ============================================================================
# IPAM - IP Address Management
# ============================================================================

@login_required
def subnet_list(request):
    """List all subnets."""
    org = get_request_organization(request)
    # MSP staff (User Type Staff); 117.44: not the Django admin-site flag.
    is_staff = getattr(request, 'is_staff_user', False)
    if not org and (request.user.is_superuser or is_staff):
        subnets = _global_rows(request, Subnet.objects.all()).select_related('organization', 'vlan')
    else:
        subnets = Subnet.objects.filter(organization=org).select_related('vlan')

    return render(request, 'monitoring/subnet_list.html', {
        'subnets': subnets,
    })


@login_required
@require_write
@monitoring_perm('monitoring_create')
def subnet_create(request):
    """Create subnet."""
    org = get_request_organization(request)

    # Require organization context for creating subnets
    if not org:
        messages.error(request, 'Organization context required to create subnets.')
        return redirect('accounts:organization_list')

    if request.method == 'POST':
        form = SubnetForm(request.POST, organization=org)
        if form.is_valid():
            subnet = form.save(commit=False)
            subnet.organization = org
            subnet.save()
            messages.success(request, f'Subnet "{subnet.network}" created.')
            return redirect('monitoring:subnet_detail', pk=subnet.pk)
    else:
        form = SubnetForm(organization=org)

    return render(request, 'monitoring/subnet_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@monitoring_perm(None)
def subnet_detail(request, pk):
    """View subnet details with IP addresses."""
    org = get_request_organization(request)
    subnet = _org_get_or_404(Subnet, org, pk=pk)

    # Get IP addresses
    ip_addresses = subnet.ip_addresses.all().order_by('ip_address')

    # Calculate IP statistics
    all_ips = subnet.ip_addresses.all()
    ip_stats = {
        'total': all_ips.count(),
        'available': all_ips.filter(status='available').count(),
        'assigned': all_ips.filter(status='assigned').count(),
        'reserved': all_ips.filter(status='reserved').count(),
        'dhcp': all_ips.filter(status='dhcp').count(),
    }

    # Filter by status
    status_filter = request.GET.get('status')
    if status_filter:
        ip_addresses = ip_addresses.filter(status=status_filter)

    return render(request, 'monitoring/subnet_detail.html', {
        'subnet': subnet,
        'ip_addresses': ip_addresses,
        'ip_stats': ip_stats,
        'status_filter': status_filter,
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(Subnet))
def subnet_edit(request, pk):
    """Edit subnet."""
    org = get_request_organization(request)
    subnet = _org_get_or_404(Subnet, org, pk=pk)

    if request.method == 'POST':
        form = SubnetForm(request.POST, instance=subnet, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'Subnet "{subnet.network}" updated.')
            return redirect('monitoring:subnet_detail', pk=subnet.pk)
    else:
        form = SubnetForm(instance=subnet, organization=org)

    return render(request, 'monitoring/subnet_form.html', {
        'form': form,
        'subnet': subnet,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(Subnet))
def subnet_delete(request, pk):
    """Delete subnet."""
    org = get_request_organization(request)
    subnet = _org_get_or_404(Subnet, org, pk=pk)

    if request.method == 'POST':
        network = subnet.network
        subnet.delete()
        messages.success(request, f'Subnet "{network}" deleted.')
        return redirect('monitoring:subnet_list')

    return render(request, 'monitoring/subnet_confirm_delete.html', {
        'subnet': subnet,
    })


@login_required
@require_write
@monitoring_perm('monitoring_create', owner(Subnet, kwarg='subnet_id'))
def ip_address_create(request, subnet_id):
    """Add IP address to subnet."""
    org = get_request_organization(request)
    subnet = _org_get_or_404(Subnet, org, pk=subnet_id)

    if request.method == 'POST':
        form = IPAddressForm(request.POST, subnet=subnet, organization=org)
        if form.is_valid():
            ip = form.save(commit=False)
            ip.subnet = subnet
            ip.save()
            messages.success(request, f'IP address "{ip.ip_address}" added.')
            return redirect('monitoring:subnet_detail', pk=subnet.pk)
    else:
        form = IPAddressForm(subnet=subnet, organization=org)

    return render(request, 'monitoring/ip_address_form.html', {
        'form': form,
        'subnet': subnet,
        'action': 'Add',
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(IPAddress, 'subnet__organization_id'))
def ip_address_edit(request, pk):
    """Edit IP address."""
    ip_address = get_object_or_404(IPAddress, pk=pk)
    org = get_request_organization(request)

    if ip_address.subnet.organization != org:
        messages.error(request, 'IP address not found.')
        return redirect('monitoring:subnet_list')

    if request.method == 'POST':
        form = IPAddressForm(request.POST, instance=ip_address, subnet=ip_address.subnet, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'IP address "{ip_address.ip_address}" updated.')
            return redirect('monitoring:subnet_detail', pk=ip_address.subnet.pk)
    else:
        form = IPAddressForm(instance=ip_address, subnet=ip_address.subnet, organization=org)

    return render(request, 'monitoring/ip_address_form.html', {
        'form': form,
        'ip_address': ip_address,
        'subnet': ip_address.subnet,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(IPAddress, 'subnet__organization_id'))
def ip_address_delete(request, pk):
    """Delete IP address."""
    ip_address = get_object_or_404(IPAddress, pk=pk)
    org = get_request_organization(request)

    if ip_address.subnet.organization != org:
        messages.error(request, 'IP address not found.')
        return redirect('monitoring:subnet_list')

    subnet = ip_address.subnet

    if request.method == 'POST':
        ip = ip_address.ip_address
        ip_address.delete()
        messages.success(request, f'IP address "{ip}" deleted.')
        return redirect('monitoring:subnet_detail', pk=subnet.pk)

    return render(request, 'monitoring/ip_address_confirm_delete.html', {
        'ip_address': ip_address,
        'subnet': subnet,
    })


# ============================================================================
# Network Closets (Filtered Rack Views)
# ============================================================================

@login_required
def network_closet_list(request):
    """List all network closets and data closets."""
    org = get_request_organization(request)
    # MSP staff (User Type Staff); 117.44: not the Django admin-site flag.
    is_staff = getattr(request, 'is_staff_user', False)
    if not org and (request.user.is_superuser or is_staff):
        closets = _global_rows(request, Rack.objects.filter(
            rack_type__in=['network_closet', 'data_closet']
        )).select_related('organization')
    else:
        closets = Rack.objects.filter(
            organization=org,
            rack_type__in=['network_closet', 'data_closet']
        )

    # Search
    query = request.GET.get('q')
    if query:
        closets = closets.filter(
            Q(name__icontains=query) |
            Q(building__icontains=query) |
            Q(floor__icontains=query) |
            Q(room__icontains=query) |
            Q(location__icontains=query)
        )

    return render(request, 'monitoring/network_closet_list.html', {
        'closets': closets,
        'query': query,
    })


@login_required
@require_write
@require_organization_context
@monitoring_perm('monitoring_create')
def network_closet_create(request):
    """Create network closet."""
    org = get_request_organization(request)

    if request.method == 'POST':
        form = RackForm(request.POST, organization=org)
        if form.is_valid():
            closet = form.save(commit=False)
            closet.organization = org
            # Default to network_closet if not specified
            if closet.rack_type not in ['network_closet', 'data_closet']:
                closet.rack_type = 'network_closet'
            closet.save()
            messages.success(request, f'Network closet "{closet.name}" created.')
            return redirect('monitoring:network_closet_detail', pk=closet.pk)
        else:
            # Log form errors for debugging
            import logging
            logger = logging.getLogger('monitoring')
            logger.error(f"Network closet form validation failed: {form.errors}")
            messages.error(request, 'Please correct the errors below.')
    else:
        # Pre-populate form with network_closet type
        form = RackForm(organization=org, initial={'rack_type': 'network_closet'})

    return render(request, 'monitoring/network_closet_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@monitoring_perm(None)
def network_closet_detail(request, pk):
    """View network closet details."""
    import re
    org = get_request_organization(request)
    _closet_kwargs = {'pk': pk, 'rack_type__in': ['network_closet', 'data_closet']}
    if org:
        _closet_kwargs['organization'] = org
    closet = get_object_or_404(Rack, **_closet_kwargs
    )

    # Get devices in this closet — rack devices only (no board_position)
    devices = RackDevice.objects.filter(rack=closet, board_position_x__isnull=True).order_by('start_unit')

    # Build unit map for visual representation
    unit_map = {}
    for u in range(1, closet.units + 1):
        unit_map[u] = None
    for device in devices:
        for u in range(device.start_unit, device.end_unit + 1):
            unit_map[u] = device

    # Get all connections for devices in this closet
    device_ids = list(devices.values_list('id', flat=True))
    connections = RackConnection.objects.filter(
        from_device_id__in=device_ids
    ).select_related('from_device', 'to_device')

    # Build patch panel port data for port map visualization
    # Index connections by (device_id, port)
    conn_from = {}   # (device_id, port_str) -> connection
    conn_to = {}     # (device_id, port_str) -> connection
    for c in connections:
        if c.from_port:
            conn_from[(c.from_device_id, c.from_port)] = c
        if c.to_port:
            conn_to[(c.to_device_id, c.to_port)] = c

    patch_panels = []
    for device in devices:
        name_lower = device.name.lower()
        if 'patch' in name_lower or 'panel' in name_lower:
            match = re.search(r'\((\d+)-(\d+)\)', device.name)
            if match:
                port_start = int(match.group(1))
                port_end = int(match.group(2))
            else:
                port_start = 1
                port_end = 24

            ports = []
            for p in range(port_start, port_end + 1):
                port_str = str(p)
                if (device.id, port_str) in conn_from:
                    c = conn_from[(device.id, port_str)]
                    ports.append({
                        'number': p, 'status': 'connected',
                        'color': c.cable_color or '#0d6efd',
                        'label': f"{c.to_device.name} port {c.to_port or '?'}",
                    })
                elif (device.id, port_str) in conn_to:
                    c = conn_to[(device.id, port_str)]
                    ports.append({
                        'number': p, 'status': 'connected',
                        'color': c.cable_color or '#0d6efd',
                        'label': f"{c.from_device.name} port {c.from_port or '?'}",
                    })
                else:
                    ports.append({'number': p, 'status': 'empty', 'color': None, 'label': 'Empty'})

            patch_panels.append({'device': device, 'ports': ports,
                                  'port_start': port_start, 'port_end': port_end})

    # Embedded with json_script: port labels are user-entered text.
    from core.json_embed import jsonable
    patch_panels_data = jsonable([{
        'device_id': pp['device'].id,
        'ports': pp['ports'],
        'port_start': pp['port_start'],
        'port_end': pp['port_end'],
    } for pp in patch_panels])

    from assets.models import Asset
    from accounts.permission_utils import filter_by_org_perm
    all_org_assets = filter_by_org_perm(
        Asset.objects.filter(organization=closet.organization), request.user, 'assets_view',
    ).order_by('name').values(
        'id', 'name', 'asset_type', 'rack_units', 'port_count'
    )

    return render(request, 'monitoring/network_closet_detail.html', {
        'closet': closet,
        'devices': devices,
        'unit_map': unit_map,
        'patch_panels': patch_panels,
        'patch_panels_data': patch_panels_data,
        'connections': connections,
        'all_org_assets': list(all_org_assets),
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(Rack))
def network_closet_edit(request, pk):
    """Edit network closet."""
    org = get_request_organization(request)
    _closet_kwargs = {'pk': pk, 'rack_type__in': ['network_closet', 'data_closet']}
    if org:
        _closet_kwargs['organization'] = org
    closet = get_object_or_404(Rack, **_closet_kwargs
    )

    if request.method == 'POST':
        form = RackForm(request.POST, instance=closet, organization=org)
        if form.is_valid():
            form.save()
            messages.success(request, f'Network closet "{closet.name}" updated.')
            return redirect('monitoring:network_closet_detail', pk=closet.pk)
    else:
        form = RackForm(instance=closet, organization=org)

    return render(request, 'monitoring/network_closet_form.html', {
        'form': form,
        'closet': closet,
        'action': 'Edit',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(Rack))
def network_closet_delete(request, pk):
    """Delete network closet."""
    org = get_request_organization(request)
    _closet_kwargs = {'pk': pk, 'rack_type__in': ['network_closet', 'data_closet']}
    if org:
        _closet_kwargs['organization'] = org
    closet = get_object_or_404(Rack, **_closet_kwargs
    )

    if request.method == 'POST':
        name = closet.name
        closet.delete()
        messages.success(request, f'Network closet "{name}" deleted.')
        return redirect('monitoring:network_closet_list')

    return render(request, 'monitoring/network_closet_confirm_delete.html', {
        'closet': closet,
    })


# ============================================================================
# WAN Connection Monitoring
# ============================================================================

@login_required
def wan_monitor_list(request):
    """List all WAN connections with monitoring enabled."""
    from locations.models import WAN

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: show all monitored WANs across all organizations
        wans = _global_rows(request, WAN.objects.filter(monitoring_enabled=True)).select_related(
            'organization', 'location'
        ).order_by('organization__name', 'location__name', 'name')
    else:
        # Organization view: show only monitored WANs for current org
        wans = WAN.objects.filter(
            organization=org,
            monitoring_enabled=True
        ).select_related('location').order_by('location__name', 'name')

    # Filter by status
    status_filter = request.GET.get('status')
    if status_filter:
        wans = wans.filter(status=status_filter)

    # Filter by location
    location_filter = request.GET.get('location')
    if location_filter:
        wans = wans.filter(location_id=location_filter)

    # Search
    query = request.GET.get('q')
    if query:
        wans = wans.filter(
            Q(name__icontains=query) |
            Q(isp_name__icontains=query) |
            Q(location__name__icontains=query)
        )

    # Get all locations for filter dropdown
    if in_global_view:
        from locations.models import Location
        locations = _global_rows(request, Location.objects.all()).order_by('organization__name', 'name')
    else:
        locations = org.locations.all().order_by('name') if org else []

    return render(request, 'monitoring/wan_monitor_list.html', {
        'wans': wans,
        'query': query,
        'status_filter': status_filter,
        'location_filter': location_filter,
        'locations': locations,
        'in_global_view': in_global_view,
    })


# ============================================================================
# Rack Connection Management
# ============================================================================

def _rack_connection_post_data(request):
    """Return the submitted connection data, supporting both classic
    form-encoded POSTs and the JSON payload the rack detail page sends via
    fetch(). Without this, a JSON body leaves request.POST empty and every
    field reports "This field is required." (#136)."""
    if request.content_type and 'application/json' in request.content_type:
        import json
        try:
            return json.loads(request.body or b'{}')
        except (ValueError, TypeError):
            return {}
    return request.POST


@login_required
@require_write
@monitoring_perm('monitoring_create', owner(RackDevice, 'rack__organization_id', kwarg='device_id'))
def rack_connection_create(request, device_id):
    """Create a new connection from a device."""
    org = get_request_organization(request)
    from_device = get_object_or_404(RackDevice, pk=device_id) if not org else get_object_or_404(RackDevice, pk=device_id, rack__organization=org)

    if request.method == 'POST':
        from .forms import RackConnectionForm
        form = RackConnectionForm(_rack_connection_post_data(request), rack=from_device.rack, from_device=from_device, organization=org)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f'Connection created: {connection}')
            
            # Return JSON for AJAX requests
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({
                    'success': True,
                    'connection': {
                        'id': connection.id,
                        'from_device': connection.from_device.name,
                        'to_device': connection.to_device.name,
                        'connection_type': connection.connection_type,
                        'from_port': connection.from_port,
                        'to_port': connection.to_port,
                        'cable_color': connection.cable_color,
                        'speed': connection.speed,
                    }
                })
            return redirect('monitoring:rack_detail', pk=from_device.rack.pk)
        else:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': False, 'errors': form.errors}, status=400)
    else:
        from .forms import RackConnectionForm
        form = RackConnectionForm(rack=from_device.rack, from_device=from_device, organization=org)
    
    return render(request, 'monitoring/rack_connection_form.html', {
        'form': form,
        'from_device': from_device,
        'rack': from_device.rack,
        'title': 'Create Connection',
        'button_text': 'Create Connection',
    })


@login_required
@require_write
@monitoring_perm('monitoring_edit', owner(RackConnection, 'from_device__rack__organization_id'))
def rack_connection_edit(request, pk):
    """Edit an existing connection."""
    org = get_request_organization(request)
    from .models import RackConnection
    connection = get_object_or_404(RackConnection, pk=pk) if not org else get_object_or_404(RackConnection, pk=pk, from_device__rack__organization=org)
    
    if request.method == 'POST':
        from .forms import RackConnectionForm
        form = RackConnectionForm(_rack_connection_post_data(request), instance=connection, rack=connection.from_device.rack, organization=org)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f'Connection updated: {connection}')
            
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': True})
            return redirect('monitoring:rack_detail', pk=connection.from_device.rack.pk)
        else:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': False, 'errors': form.errors}, status=400)
    else:
        from .forms import RackConnectionForm
        form = RackConnectionForm(instance=connection, rack=connection.from_device.rack, organization=org)
    
    return render(request, 'monitoring/rack_connection_form.html', {
        'form': form,
        'connection': connection,
        'from_device': connection.from_device,
        'rack': connection.from_device.rack,
        'title': 'Edit Connection',
        'button_text': 'Update Connection',
    })


@login_required
@require_write
@monitoring_perm('monitoring_delete', owner(RackConnection, 'from_device__rack__organization_id'))
def rack_connection_delete(request, pk):
    """Delete a connection."""
    org = get_request_organization(request)
    from .models import RackConnection
    connection = get_object_or_404(RackConnection, pk=pk) if not org else get_object_or_404(RackConnection, pk=pk, from_device__rack__organization=org)
    rack = connection.from_device.rack
    
    if request.method == 'POST':
        connection_str = str(connection)
        connection.delete()
        messages.success(request, f'Connection deleted: {connection_str}')
        
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': True})
        return redirect('monitoring:rack_detail', pk=rack.pk)
    
    return render(request, 'monitoring/rack_connection_confirm_delete.html', {
        'connection': connection,
        'rack': rack,
    })
