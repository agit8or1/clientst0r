"""UniFi connection views, sync, asset import and placement review.

integrations.views.unifi: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import Http404, JsonResponse
from core.middleware import get_request_organization
from django.core.exceptions import PermissionDenied
from ..models import UnifiConnection
from ..ownership import (
    OwnershipError, can_manage_platform, get_connection_or_404, integration_access, make_platform_owned,
)
from audit.guard import audited_change
from .network import (
    _UNIFI, _clean_site_org_map, _network_create, _network_delete, _network_edit, _save_site_org_map,
)


# ============================================================================
# UniFi Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def unifi_create(request):
    """Create new UniFi connection."""
    return _network_create(request, _UNIFI)


@login_required
@integration_access('read')
def unifi_detail(request, pk):
    """View UniFi connection details and cached data."""
    connection = _get_unifi_connection(request, pk)
    data = connection.cached_data or {}
    is_cloud = data.get('mode') == 'cloud'
    has_legacy = data.get('has_legacy_data', False)
    legacy_ok = data.get('legacy_login_ok', False)

    def _norm_device(d):
        """Flatten device dict to safe, consistent keys for template rendering."""
        return {
            'display_name': d.get('name') or d.get('hostname') or d.get('mac') or d.get('macAddress') or '—',
            'product_type': d.get('productType') or d.get('type') or '—',
            'model': d.get('model') or d.get('shortname') or '—',
            'ip': d.get('ip') or d.get('ipAddress') or '—',
            'mac': d.get('mac') or d.get('macAddress') or '—',
            'serial': d.get('serial') or d.get('serialNumber') or d.get('serialno') or '—',
            'firmware': d.get('version') or d.get('firmwareVersion') or '—',
            'online': bool(d.get('online')) or d.get('state') == 1,
        }

    def _norm_vlan(v):
        """Flatten VLAN dict to safe, consistent keys for template rendering."""
        return {
            'name': v.get('name') or v.get('desc') or '—',
            'vlan_id': v.get('vlan_id') or v.get('vlan') or v.get('vlanId') or '—',
            'subnet': v.get('ip_subnet') or v.get('subnet') or v.get('ipSubnet') or '—',
            'purpose': v.get('purpose') or '—',
        }

    def _resolve_zone(zone_map, zid):
        if not zid and zid != 0:
            return 'any'
        name = zone_map.get(zid) or zone_map.get(str(zid))
        if not name:
            try:
                name = zone_map.get(int(zid))
            except (TypeError, ValueError):
                pass
        return name if name else str(zid)

    def _target_str(val):
        if val is None:
            return ''
        if isinstance(val, list):
            shown = val[:8]
            extra = len(val) - len(shown)
            s = ', '.join(str(x) for x in shown)
            return s + (f' (+{extra} more)' if extra else '')
        if isinstance(val, dict):
            return val.get('type') or val.get('name') or str(val)
        return str(val)

    def _norm_policy(r, zone_map):
        r = dict(r)
        src = r.get('source') or {}
        dst = r.get('destination') or {}
        src_zid = (src.get('zone') or src.get('zone_id') or src.get('zoneId') or
                   r.get('sourceZone') or r.get('source_zone') or r.get('sourceZoneId') or
                   r.get('from_zone') or r.get('fromZone') or '')
        dst_zid = (dst.get('zone') or dst.get('zone_id') or dst.get('zoneId') or
                   r.get('destinationZone') or r.get('destination_zone') or r.get('destinationZoneId') or
                   r.get('to_zone') or r.get('toZone') or '')
        # Try zone_map first, then inline zone name from policy object
        src_resolved = _resolve_zone(zone_map, src_zid)
        if src_resolved == str(src_zid) and src_zid:
            src_resolved = src.get('zoneName') or src.get('name') or src_resolved
        dst_resolved = _resolve_zone(zone_map, dst_zid)
        if dst_resolved == str(dst_zid) and dst_zid:
            dst_resolved = dst.get('zoneName') or dst.get('name') or dst_resolved
        r['src_zone_name'] = src_resolved
        r['dst_zone_name'] = dst_resolved
        # Flatten action if needed
        action = r.get('action', '')
        if isinstance(action, dict):
            r['action'] = action.get('type') or action.get('name') or str(action)
        elif isinstance(action, list):
            r['action'] = ', '.join(str(x) for x in action)
        return r

    def _norm_traffic_rule(r):
        r = dict(r)
        mt = r.get('matching_target') or r.get('matchingTarget')
        r['target_display'] = _target_str(mt) if mt else 'all'
        action = r.get('action', '')
        if isinstance(action, dict):
            r['action'] = action.get('type') or action.get('name') or str(action)
        return r

    def _norm_traffic_route(r):
        r = dict(r)
        mt = r.get('matchingTarget') or r.get('matching_target') or r.get('domains') or r.get('ipAddresses')
        r['target_display'] = _target_str(mt) if mt else 'all'
        return r

    from ..network_assets import resolve_unifi_sites
    resolutions = resolve_unifi_sites(connection, data.get('sites', []))
    sites = []
    for s, res in zip(data.get('sites', []), resolutions):
        zone_map = s.get('zone_map', {})
        site_name = s.get('name', '')
        sites.append({
            'name': site_name,
            'map_key': res.map_key,
            'resolution': res.as_dict(),
            'assigned_org_id': getattr(res.organization, 'pk', None) if res.status == 'mapped' else None,
            'devices': [_norm_device(d) for d in s.get('devices', [])],
            'wlans': s.get('wlans', []),
            'vlans': [_norm_vlan(v) for v in s.get('vlans', [])],
            'firewall_policies': [_norm_policy(r, zone_map) for r in s.get('firewall_policies', [])],
            'traffic_rules': [_norm_traffic_rule(r) for r in s.get('traffic_rules', [])],
            'traffic_routes': [_norm_traffic_route(r) for r in s.get('traffic_routes', [])],
            'zone_map': zone_map,
            'client_count': s.get('client_count', 0),
        })

    # Assignable customers for the site → customer mapping (every mode: a
    # self-hosted controller can serve several customers too).
    from core.models import Organization
    from accounts.models import Membership
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        available_orgs = list(Organization.objects.filter(is_active=True).order_by('name').values('id', 'name'))
    else:
        member_ids = Membership.objects.filter(
            user=request.user, is_active=True, organization__is_active=True
        ).values_list('organization_id', flat=True)
        available_orgs = list(Organization.objects.filter(id__in=member_ids).order_by('name').values('id', 'name'))

    site_org_map = connection.site_org_map or {}
    sites_needing_mapping = [r.as_dict() for r in resolutions if not r.importable]

    total_devices = sum(len(s['devices']) for s in sites)
    return render(request, 'integrations/unifi_detail.html', {
        'connection': connection,
        'sites': sites,
        'is_cloud': is_cloud,
        'has_legacy': has_legacy,
        'legacy_ok': legacy_ok,
        'total_devices': total_devices,
        'available_orgs': available_orgs,
        'site_org_map': site_org_map,
        'sites_needing_mapping': sites_needing_mapping,
        'can_review_placement': _is_staff_admin(request),
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def unifi_edit(request, pk):
    """Edit UniFi connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, UnifiConnection, pk, 'admin')
    return _network_edit(request, org, connection, _UNIFI)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def unifi_delete(request, pk):
    """Delete UniFi connection."""
    connection = get_connection_or_404(request, UnifiConnection, pk, 'admin')
    return _network_delete(request, connection, _UNIFI)


@login_required
@integration_access('admin')
@require_POST
def unifi_site_org(request, pk):
    """Save cloud site → organization assignments (AJAX POST)."""
    connection = _get_unifi_connection(request, pk, 'admin')

    import json as _json
    try:
        body = _json.loads(request.body)
        site_org_map = body.get('site_org_map', {})
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON.'}, status=400)
    if not isinstance(site_org_map, dict):
        return JsonResponse({'ok': False, 'error': 'site_org_map must be an object.'}, status=400)
    cleaned, rejected = _clean_site_org_map(request, connection, site_org_map)
    _save_site_org_map(request, connection, cleaned, rejected, 'unifi_connection', 'UniFi')
    if rejected:
        return JsonResponse({'ok': False, 'error': 'Some customers are not ones you can assign.',
                             'rejected': rejected}, status=400)
    return JsonResponse({'ok': True})


@login_required
@integration_access('admin')
@require_POST
def make_platform_owned_view(request, type_key, pk):
    """Global view → Integrations → "Make platform-owned" (platform admins only).

    Requires `confirm=yes` from the confirmation dialog. Everything the
    connection already assigned keeps its customer; see
    integrations.ownership.make_platform_owned."""
    from ..ownership import connection_types
    if get_request_organization(request) is not None or not can_manage_platform(request.user):
        raise PermissionDenied('Only platform admins in global view can change who owns a connection.')
    types = connection_types()
    if type_key not in types:
        raise Http404('Unknown integration type.')
    model = types[type_key][0]
    connection = get_object_or_404(model, pk=pk)
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Confirm the change to make this connection platform-owned.')
        return redirect('integrations:integration_list')
    try:
        summary = make_platform_owned(connection, request.user, request=request)
    except OwnershipError as exc:
        messages.error(request, str(exc))
        return redirect('integrations:integration_list')
    messages.success(request, f'"{connection.name}" is now platform-owned (was {summary["previous_owner"]}). '
                              'Data it already assigned kept its customer; new data that maps to no customer '
                              'waits for you to assign it.')
    return redirect('integrations:integration_list')


def _get_unifi_connection(request, pk, level='read'):
    """Get UniFi connection by pk.

    Inside a customer, superusers and MSP staff may still open another
    customer's own controller by id (as before), but never a platform-owned
    one: those are managed from global view, under the platform rule."""
    org = get_request_organization(request)
    if org is not None and (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        conn = get_object_or_404(UnifiConnection.objects.filter(organization__isnull=False), pk=pk)
        if not request.user.is_superuser:
            # The decorators only checked the *selected* customer; another
            # customer's controller needs the flag for the level in its own
            # customer (before this release staff needed nothing there).
            from accounts.permission_utils import has_perm_for_org
            flag = {'read': 'integrations_view', 'write': 'integrations_sync',
                    'admin': 'integrations_configure'}.get(level, 'integrations_configure')
            if not has_perm_for_org(request.user, conn.organization_id, flag):
                from django.http import Http404
                raise Http404('No UnifiConnection matches the given query.')
        return conn
    return get_connection_or_404(request, UnifiConnection, pk, level)


def _get_unifi_provider(connection):
    """Return the appropriate UniFi provider instance based on connection mode."""
    from ..network_assets import get_unifi_provider
    return get_unifi_provider(connection)


def _is_staff_admin(request):
    """MSP staff with admin rights (superuser; in global view a platform
    administrator; inside a customer, User Type Staff passing require_admin
    there). Customer admins are not enough for cross-customer actions such
    as the UniFi placement correction. 117.44: the Django admin-site flag
    alone is not MSP staff."""
    user = request.user
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if get_request_organization(request) is None:
        return can_manage_platform(user)
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    from core.decorators import passes_require_admin
    return passes_require_admin(request)


@login_required
@integration_access('write')
@require_POST
def unifi_test(request, pk):
    """Test UniFi connection."""
    connection = _get_unifi_connection(request, pk, 'write')
    provider = _get_unifi_provider(connection)
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"Connected: {result['message']}")
    else:
        from ..health import redact_for
        messages.error(request, f"Connection failed: {redact_for(connection, result['error'])}")
    return redirect('integrations:unifi_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def unifi_sync(request, pk):
    """Sync UniFi data and regenerate documentation."""
    from django.utils import timezone
    from django.utils.text import slugify
    from docs.models import Document
    import html as html_lib

    connection = _get_unifi_connection(request, pk, 'write')

    provider = _get_unifi_provider(connection)
    try:
        data = provider.sync()
        connection.cached_data = data
        connection.last_sync_at = timezone.now()
        connection.last_sync_status = 'ok'
        connection.last_error = ''

        # Build documentation HTML
        now_utc = timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
        now_display = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')
        has_legacy = data.get('has_legacy_data', False)
        legacy_login_ok = data.get('legacy_login_ok', False)
        site_sections = ''
        for site in data.get('sites', []):
            # Devices table
            device_rows = ''
            for d in site.get('devices', []):
                name = html_lib.escape(d.get('name') or d.get('hostname') or '—')
                model = html_lib.escape(d.get('model') or d.get('shortname') or '—')
                dtype = html_lib.escape(d.get('type') or d.get('productType') or d.get('productLine') or '—')
                ip = html_lib.escape(str(d.get('ip') or d.get('ipAddress') or '—'))
                mac = html_lib.escape(str(d.get('mac') or d.get('macAddress') or '—'))
                serial = html_lib.escape(str(d.get('serial') or d.get('serialNumber') or d.get('serialno') or '—'))
                firmware = html_lib.escape(str(d.get('version') or d.get('firmwareVersion') or '—'))
                # Self-hosted: state=1 or online=True; Cloud Site Manager: status="online"
                is_online = (d.get('online') if d.get('online') is not None
                             else (d.get('state', 0) == 1
                                   or str(d.get('status', '')).lower() == 'online'))
                status_badge = '<span class="badge bg-success">Online</span>' if is_online else '<span class="badge bg-secondary">Offline</span>'
                device_rows += f'<tr><td>{name}</td><td>{dtype}</td><td>{model}</td><td>{ip}</td><td>{mac}</td><td>{serial}</td><td>{firmware}</td><td>{status_badge}</td></tr>'

            devices_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-network-wired me-2"></i>Devices ({len(site["devices"])})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Name</th><th>Type</th><th>Model</th><th>IP</th><th>MAC</th><th>Serial</th><th>Firmware</th><th>Status</th></tr></thead>
      <tbody>{device_rows or "<tr><td colspan='8' class='text-muted'>No devices found.</td></tr>"}</tbody>
    </table>
  </div>
</div>''' if site.get('devices') else ''

            # WLANs table
            wlan_rows = ''
            for w in site.get('wlans', []):
                ssid = html_lib.escape(w.get('name', '—'))
                enabled = '<span class="badge bg-success">Enabled</span>' if w.get('enabled', True) else '<span class="badge bg-secondary">Disabled</span>'
                security = html_lib.escape(w.get('security', '—'))
                wlan_rows += f'<tr><td>{ssid}</td><td>{security}</td><td>{enabled}</td></tr>'

            wlans_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-wifi me-2"></i>Wireless Networks ({len(site["wlans"])})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>SSID</th><th>Security</th><th>Status</th></tr></thead>
      <tbody>{wlan_rows or "<tr><td colspan='3' class='text-muted'>No wireless networks.</td></tr>"}</tbody>
    </table>
  </div>
</div>''' if site.get('wlans') else ''

            # VLANs table
            vlan_rows = ''
            for v in site.get('vlans', []):
                vname = html_lib.escape(v.get('name', '—'))
                purpose = html_lib.escape(v.get('purpose', '—'))
                subnet = html_lib.escape(v.get('ip_subnet') or v.get('subnet') or '—')
                vlan_id = html_lib.escape(str(v.get('vlan') or v.get('vlan_id') or '—'))
                vlan_rows += f'<tr><td>{vname}</td><td>{vlan_id}</td><td>{subnet}</td><td>{purpose}</td></tr>'

            vlans_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-sitemap me-2"></i>Networks / VLANs ({len(site["vlans"])})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Name</th><th>VLAN ID</th><th>Subnet</th><th>Purpose</th></tr></thead>
      <tbody>{vlan_rows or "<tr><td colspan='4' class='text-muted'>No networks found.</td></tr>"}</tbody>
    </table>
  </div>
</div>''' if site.get('vlans') else ''

            # Firewall rules table
            fw_rules = site.get('firewall_rules', [])
            fw_rows = ''
            for r in fw_rules:
                rname = html_lib.escape(r.get('name') or r.get('_id') or '—')
                action = html_lib.escape(r.get('action', '—'))
                proto = html_lib.escape(r.get('protocol') or 'all')
                src = html_lib.escape(r.get('src_address') or r.get('src_networkconf_id') or 'any')
                dst = html_lib.escape(r.get('dst_address') or r.get('dst_networkconf_id') or 'any')
                dport = html_lib.escape(r.get('dst_port') or '')
                enabled = '\u2705' if r.get('enabled', True) else '\u274c'
                action_badge = 'bg-danger' if action == 'drop' else ('bg-warning text-dark' if action == 'reject' else 'bg-success')
                fw_rows += f'<tr><td>{enabled} {rname}</td><td><span class="badge {action_badge}">{action}</span></td><td>{proto}</td><td>{src}</td><td>{dst}{(" :" + dport) if dport else ""}</td></tr>'
            if not has_legacy:
                fw_empty = "<tr><td colspan='5' class='text-muted small'><i class='fas fa-info-circle me-1'></i>Legacy API credentials not configured — add a username + password in the connection settings to enable firewall rule data.</td></tr>"
            elif not legacy_login_ok:
                fw_empty = "<tr><td colspan='5' class='text-warning small'><i class='fas fa-exclamation-triangle me-1'></i>Legacy API login failed — verify the username and password in the connection settings are correct for this controller.</td></tr>"
            else:
                fw_empty = "<tr><td colspan='5' class='text-muted'>No firewall rules found for this site.</td></tr>"
            fw_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-fire-alt me-2"></i>Legacy Firewall Rules ({len(fw_rules)})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Rule</th><th>Action</th><th>Protocol</th><th>Source</th><th>Destination</th></tr></thead>
      <tbody>{fw_rows or fw_empty}</tbody>
    </table>
  </div>
</div>'''

            # Firewall Policies (zone-based, UniFi OS 3.x+)
            zone_map = site.get('zone_map', {})
            zone_diag = site.get('_zone_diag', [])
            fp_rules = site.get('firewall_policies', [])
            fp_rows = ''
            for r in fp_rules:
                rname = html_lib.escape(r.get('name') or r.get('description') or r.get('_id') or '—')
                action_raw = r.get('action') or r.get('ruleAction') or '—'
                if isinstance(action_raw, dict):
                    action_raw = action_raw.get('type') or action_raw.get('name') or str(action_raw)
                elif isinstance(action_raw, (list, tuple)):
                    action_raw = ', '.join(str(x) for x in action_raw)
                action = html_lib.escape(str(action_raw))
                src = r.get('source') or {}
                dst = r.get('destination') or {}
                src_zid = (src.get('zone') or src.get('zone_id') or src.get('zoneId') or
                           r.get('sourceZone') or r.get('source_zone') or r.get('sourceZoneId') or
                           r.get('from_zone') or r.get('fromZone') or '')
                dst_zid = (dst.get('zone') or dst.get('zone_id') or dst.get('zoneId') or
                           r.get('destinationZone') or r.get('destination_zone') or r.get('destinationZoneId') or
                           r.get('to_zone') or r.get('toZone') or '')
                # Zone name: zone_map lookup (str/int fallback), then inline zoneName, then raw ID
                src_zone_name = (zone_map.get(src_zid) or zone_map.get(str(src_zid)) or
                                 src.get('zoneName') or src.get('name') or '')
                if not src_zone_name and src_zid:
                    try:
                        src_zone_name = zone_map.get(int(src_zid)) or ''
                    except (TypeError, ValueError):
                        pass
                src_zone = html_lib.escape(src_zone_name or str(src_zid) if src_zid else 'any')
                dst_zone_name = (zone_map.get(dst_zid) or zone_map.get(str(dst_zid)) or
                                 dst.get('zoneName') or dst.get('name') or '')
                if not dst_zone_name and dst_zid:
                    try:
                        dst_zone_name = zone_map.get(int(dst_zid)) or ''
                    except (TypeError, ValueError):
                        pass
                dst_zone = html_lib.escape(dst_zone_name or str(dst_zid) if dst_zid else 'any')
                enabled = '\u2705' if r.get('enabled', True) else '\u274c'
                action_badge = 'bg-danger' if action.upper() in ('DROP', 'REJECT', 'BLOCK') else 'bg-success'
                fp_rows += f'<tr><td>{enabled} {rname}</td><td><span class="badge {action_badge}">{action}</span></td><td>{src_zone}</td><td>{dst_zone}</td></tr>'
            if not has_legacy:
                fp_empty = "<tr><td colspan='4' class='text-muted small'><i class='fas fa-info-circle me-1'></i>Legacy API credentials not configured — add a username + password in the connection settings to enable firewall policy data.</td></tr>"
            elif not legacy_login_ok:
                fp_empty = "<tr><td colspan='4' class='text-warning small'><i class='fas fa-exclamation-triangle me-1'></i>Legacy API login failed — verify the username and password in the connection settings are correct for this controller.</td></tr>"
            else:
                fp_diag = site.get('_fp_diag', [])
                if fp_diag:
                    diag_rows = ''.join(
                        f"<tr><td class='font-monospace small'>{html_lib.escape(d.get('path',''))}</td>"
                        f"<td>{html_lib.escape(d.get('auth',''))}</td>"
                        f"<td>{html_lib.escape(str(d.get('status','')))} "
                        f"{'✓ empty (' + str(d.get('keys','')) + ')' if 'keys' in d else html_lib.escape(str(d.get('snippet','')))}</td></tr>"
                        for d in fp_diag
                    )
                    fp_empty = (
                        "<tr><td colspan='4' class='text-muted'>No firewall policies found for this site. "
                        "API diagnostic (re-sync to refresh):</td></tr>"
                        f"<tr><td colspan='4' class='p-0'><table class='table table-sm mb-0 small'>"
                        f"<thead><tr><th>Path</th><th>Auth</th><th>Result</th></tr></thead>"
                        f"<tbody>{diag_rows}</tbody></table></td></tr>"
                    )
                else:
                    fp_empty = "<tr><td colspan='4' class='text-muted'>No firewall policies found for this site.</td></tr>"
            # Zone diagnostic (only shown when zone_map is empty and policies exist)
            zone_section = ''
            if not zone_map and zone_diag:
                zone_diag_rows = ''.join(
                    f"<tr><td class='font-monospace small'>{html_lib.escape(d.get('path',''))}</td>"
                    f"<td>{html_lib.escape(d.get('auth',''))}</td>"
                    f"<td>{html_lib.escape(str(d.get('status','')))} "
                    f"{'✓ empty (' + str(d.get('keys','')) + ')' if 'keys' in d else html_lib.escape(str(d.get('snippet','')))}</td></tr>"
                    for d in zone_diag
                )
                zone_section = (
                    f"<div class='card mb-3'>"
                    f"<div class='card-header text-warning'><i class='fas fa-exclamation-triangle me-2'></i>"
                    f"Zone Names Unavailable — API Diagnostic (re-sync to refresh)</div>"
                    f"<div class='card-body p-0'><table class='table table-sm mb-0 small'>"
                    f"<thead><tr><th>Path Tried</th><th>Auth</th><th>Result</th></tr></thead>"
                    f"<tbody>{zone_diag_rows}</tbody></table></div></div>"
                )

            fp_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-alt me-2"></i>Firewall Policies / Zone Rules ({len(fp_rules)})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Policy</th><th>Action</th><th>Source Zone</th><th>Dest Zone</th></tr></thead>
      <tbody>{fp_rows or fp_empty}</tbody>
    </table>
  </div>
</div>
{zone_section}'''

            # Traffic Rules (UniFi OS 3.x+)
            tr_rules = site.get('traffic_rules', [])
            tr_rows = ''
            for r in tr_rules:
                rname = html_lib.escape(r.get('description') or r.get('name') or r.get('_id') or '—')
                action_raw = r.get('action', '—')
                if isinstance(action_raw, dict):
                    action_raw = action_raw.get('type') or action_raw.get('name') or str(action_raw)
                action = html_lib.escape(str(action_raw))
                matching_raw = r.get('matching_target') or 'all'
                if isinstance(matching_raw, list):
                    shown = matching_raw[:8]
                    extra = len(matching_raw) - len(shown)
                    matching_raw = ', '.join(str(x) for x in shown) + (f' (+{extra} more)' if extra else '')
                elif isinstance(matching_raw, dict):
                    matching_raw = matching_raw.get('type') or matching_raw.get('name') or str(matching_raw)
                matching = html_lib.escape(str(matching_raw))
                enabled = '\u2705' if r.get('enabled', True) else '\u274c'
                action_badge = 'bg-danger' if action in ('BLOCK', 'REJECT') else ('bg-warning text-dark' if action == 'THROTTLE' else 'bg-success')
                tr_rows += f'<tr><td>{enabled} {rname}</td><td><span class="badge {action_badge}">{action}</span></td><td>{matching}</td></tr>'
            if not has_legacy:
                tr_empty = "<tr><td colspan='3' class='text-muted small'><i class='fas fa-info-circle me-1'></i>Legacy API credentials not configured — add a username + password in the connection settings to enable traffic rule data.</td></tr>"
            elif not legacy_login_ok:
                tr_empty = "<tr><td colspan='3' class='text-warning small'><i class='fas fa-exclamation-triangle me-1'></i>Legacy API login failed — verify the username and password in the connection settings are correct for this controller.</td></tr>"
            else:
                tr_empty = "<tr><td colspan='3' class='text-muted'>No traffic rules found.</td></tr>"
            tr_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-traffic-light me-2"></i>Traffic Rules ({len(tr_rules)})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Rule</th><th>Action</th><th>Target</th></tr></thead>
      <tbody>{tr_rows or tr_empty}</tbody>
    </table>
  </div>
</div>'''

            # Traffic Routes (Network 10.x — website/app routing and blocking)
            troute_rules = site.get('traffic_routes', [])
            troute_rows = ''
            for r in troute_rules:
                rname = html_lib.escape(r.get('name') or r.get('description') or r.get('_id') or '—')
                action_tr = r.get('action') or r.get('type') or '—'
                if isinstance(action_tr, dict):
                    action_tr = action_tr.get('type') or action_tr.get('name') or str(action_tr)
                action = html_lib.escape(str(action_tr))
                target_raw = (r.get('matchingTarget') or r.get('matching_target') or
                              r.get('domains') or r.get('ipAddresses') or 'all')
                if isinstance(target_raw, list):
                    shown = target_raw[:8]
                    extra = len(target_raw) - len(shown)
                    target_raw = ', '.join(str(x) for x in shown) + (f' (+{extra} more)' if extra else '')
                elif isinstance(target_raw, dict):
                    target_raw = target_raw.get('type') or target_raw.get('name') or str(target_raw)
                target = html_lib.escape(str(target_raw))
                enabled = '\u2705' if r.get('enabled', True) else '\u274c'
                action_badge = 'bg-danger' if action.upper() in ('BLOCK', 'DROP', 'REJECT') else 'bg-success'
                troute_rows += f'<tr><td>{enabled} {rname}</td><td><span class="badge {action_badge}">{action}</span></td><td class="small text-muted">{target}</td></tr>'
            troute_table = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-route me-2"></i>Traffic Routes / App Rules ({len(troute_rules)})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Route</th><th>Action</th><th>Target</th></tr></thead>
      <tbody>{troute_rows or "<tr><td colspan='3' class='text-muted'>No traffic routes configured.</td></tr>"}</tbody>
    </table>
  </div>
</div>''' if troute_rules else ''

            # Endpoint probe results (shown when both policies and rules are empty)
            probe = site.get('_probe', {})
            probe_section = ''
            if probe:
                probe_rows = ''.join(
                    f"<tr><td class='font-monospace small'>{html_lib.escape(p)}</td>"
                    f"<td class='small text-truncate u-maxw-400px'>{html_lib.escape(b[:120])}</td></tr>"
                    for p, b in probe.items()
                )
                probe_section = f'''
<div class="card mb-3 border-info">
  <div class="card-header bg-info text-white small">
    <i class="fas fa-search me-2"></i>Endpoint Discovery — paths that returned HTTP 200 (re-sync to refresh)
  </div>
  <div class="card-body p-0">
    <table class="table table-sm mb-0 small">
      <thead><tr><th>Path</th><th>Response snippet</th></tr></thead>
      <tbody>{probe_rows or "<tr><td colspan='2' class='text-muted'>No endpoints discovered at 200 — controller may use a completely different path structure.</td></tr>"}</tbody>
    </table>
  </div>
</div>'''

            site_sections += f'''
<div class="card mb-4">
  <div class="card-header bg-primary text-white">
    <i class="fas fa-map-marker-alt me-2"></i><strong>{html_lib.escape(site["name"])}</strong>
    <span class="badge bg-light text-dark ms-2">{site["client_count"]} clients connected</span>
  </div>
  <div class="card-body">
    {devices_table}{wlans_table}{vlans_table}{fw_table}{fp_table}{tr_table}{troute_table}{probe_section}
  </div>
</div>'''

        cloud_note = ''
        if data.get('mode') == 'cloud':
            cloud_note = '<div class="alert alert-info mb-3"><i class="fas fa-cloud me-2"></i><strong>Cloud mode (UniFi Site Manager):</strong> WLANs, VLANs, firewall rules, zone policies and traffic rules are not available via the Site Manager API. To see these, add a second <strong>Self-Hosted</strong> UniFi connection pointing at the same controller with username + password credentials.</div>'

        synced_by = request.user.get_full_name() or request.user.username if request.user.is_authenticated else ''
        synced_by_html = f' by <strong>{html_lib.escape(synced_by)}</strong>' if synced_by else ''
        content = f'''<div class="container-fluid p-0">
<div class="alert alert-secondary d-flex justify-content-between align-items-center mb-3">
  <span><i class="fas fa-info-circle me-2"></i>Auto-generated from UniFi — last updated <span class="local-time" data-utc="{now_utc}">{now_display}</span>{synced_by_html}</span>
  <span class="badge bg-primary">{len(data.get("sites", []))} site(s)</span>
</div>
{cloud_note}{site_sections or "<p class='text-muted'>No sites found.</p>"}
</div>'''

        # Create or update document
        doc_title = f'{connection.name} — UniFi Network Documentation'
        if connection.organization_id is None:
            # Platform-owned: the data stays on this page for platform staff.
            # Customer documentation is written only by a customer's own
            # connection, so a shared controller or the MSP's own tenant
            # never lands in one customer's documents.
            pass
        elif connection.doc:
            connection.doc.title = doc_title
            connection.doc.body = content
            connection.doc.content_type = 'html'
            connection.doc.save()
        else:
            base_slug = slugify(f'{connection.name}-unifi-network')
            slug = base_slug
            counter = 1
            while Document.objects.filter(organization=connection.organization, slug=slug).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            doc = Document.objects.create(
                organization=connection.organization,
                title=doc_title,
                body=content,
                content_type='html',
                slug=slug,
            )
            connection.doc = doc

        connection.save()
        from customer360.infra_sync import after_unifi_sync  # 116.14 DHCP / VPN, never raises
        after_unifi_sync(connection)
        site_count = len(data.get('sites', []))
        doc_note = ('' if connection.organization_id is None else 'Documentation updated. ')
        from .. import health as _health
        from ..network_assets import import_unifi_assets, record_unifi_import, summary_message
        if connection.auto_sync_assets:
            result = import_unifi_assets(connection, data)
            connection.last_asset_sync_at = timezone.now()
            connection.save(update_fields=['last_asset_sync_at'])
            record_unifi_import(connection, result)
            messages.success(request, f"Synced {site_count} site(s). {doc_note}"
                                      f"Assets: {summary_message(result)}.")
            for it in result['issues'][:5]:
                messages.warning(request, f"{it['message']} {it.get('action', '')}".strip())
        else:
            _health.record_sync(connection, 'unifi', status=_health.STATUS_SUCCESS)
            messages.success(request, f"Synced {site_count} site(s). {doc_note}".strip())
    except Exception as e:
        from .. import health as _health
        err = _health.redact_for(connection, e)
        _health.record_sync(connection, 'unifi', status=_health.STATUS_ERROR, error=err)
        messages.error(request, f"Sync failed: {err}")

    return redirect('integrations:unifi_detail', pk=pk)


@login_required
@integration_access('admin')
def unifi_import_assets(request, pk):
    """Import UniFi devices into the asset registry (manual path).

    Same implementation as the scheduled `sync_network_assets` command
    (integrations.network_assets): each site's devices go to the customer the
    site maps to; unmapped / ambiguous sites are skipped and reported.
    """
    from ..network_assets import (
        import_unifi_assets as _import, normalize_unifi_device, record_unifi_import,
        resolve_unifi_sites, summary_message,
    )

    connection = _get_unifi_connection(request, pk, 'admin')
    data = connection.cached_data or {}
    is_cloud = data.get('mode') == 'cloud'
    site_filter = request.GET.get('site', '').strip()

    resolutions = resolve_unifi_sites(connection, data.get('sites', []))
    if site_filter:
        resolutions = [r for r in resolutions if r.site_name == site_filter or r.site_id == site_filter]

    all_devices = []
    for res in resolutions:
        for d in res.devices:
            nd = normalize_unifi_device(d)
            all_devices.append({
                'site_name': res.site_name,
                'resolution': res.as_dict(),
                'assigned_org_id': getattr(res.organization, 'pk', None) if res.importable else None,
                'assigned_org_name': getattr(res.organization, 'name', '') if res.importable else '',
                'device': {
                    'name': nd['name'],
                    'productType': d.get('productType') or d.get('type') or '—',
                    'asset_type': nd['asset_type'],
                    'model': nd['model'] or '—',
                    'ip': nd['ip'] or '—',
                    'mac': nd['mac'] or '—',
                    'serial': nd['serial_number'] or '—',
                    'version': nd['os_version'] or '—',
                },
            })

    if request.method == 'POST':
        from django.utils import timezone
        result = _import(connection, data, site_filter=site_filter)
        connection.last_asset_sync_at = timezone.now()
        connection.save(update_fields=['last_asset_sync_at'])
        record_unifi_import(connection, result)
        if result['skipped_sites'] or result['failed']:
            messages.warning(request, f"Import finished with problems: {summary_message(result)}.")
            for it in result['issues'][:5]:
                messages.warning(request, f"{it['message']} {it.get('action', '')}".strip())
        else:
            messages.success(request, f"Import complete: {summary_message(result)}.")
        return redirect('integrations:unifi_detail', pk=pk)

    return render(request, 'integrations/unifi_import_assets.html', {
        'connection': connection,
        'all_devices': all_devices,
        'is_cloud': is_cloud,
        'site_filter': site_filter,
        'sites': [r.as_dict() for r in resolutions],
        'sites_needing_mapping': [r.as_dict() for r in resolutions if not r.importable],
        'importable_count': sum(1 for i in all_devices if i['assigned_org_id']),
    })


def _staff_admin_or_403(request):
    if not _is_staff_admin(request):
        raise PermissionDenied('MSP staff admin permission required')


@login_required
@integration_access('admin')
def unifi_placement_report(request, pk):
    """Read-only: assets earlier syncs put under the wrong customer, gave the
    wrong type, or created twice. Corrections are a separate POST."""
    from ..network_assets import build_unifi_placement_report
    _staff_admin_or_403(request)
    connection = _get_unifi_connection(request, pk, 'admin')
    report = build_unifi_placement_report(connection)
    return render(request, 'integrations/unifi_placement_report.html', {
        'connection': connection,
        'report': report,
    })


@login_required
@integration_access('admin')
@require_POST
def unifi_placement_correct(request, pk):
    """Apply the selected placement-report findings (audited, before-values logged)."""
    from ..network_assets import apply_unifi_corrections
    _staff_admin_or_403(request)
    connection = _get_unifi_connection(request, pk, 'admin')
    finding_ids = [f for f in request.POST.getlist('finding') if f][:500]
    if not finding_ids:
        messages.warning(request, 'Select at least one finding to correct.')
        return redirect('integrations:unifi_placement_report', pk=pk)
    if request.POST.get('confirm') != 'yes':
        messages.warning(request, 'Tick the confirmation box to apply corrections.')
        return redirect('integrations:unifi_placement_report', pk=pk)
    result = apply_unifi_corrections(connection, finding_ids, user=request.user, request=request)
    if result['applied']:
        messages.success(request, f"Applied {len(result['applied'])} correction(s). Each change is "
                                  "recorded in the audit log with the asset's previous values.")
    if result['stale']:
        messages.warning(request, f"{len(result['stale'])} selected finding(s) no longer apply and were skipped.")
    for f in result['failed'][:5]:
        messages.error(request, f"Could not apply {f['id']}: {f['error']}")
    return redirect('integrations:unifi_placement_report', pk=pk)
