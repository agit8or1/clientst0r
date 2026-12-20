"""Network controllers shared by UniFi, Omada and Grandstream (153.51): connection views, site mapping and asset import; Omada and Grandstream views.

integrations.views.network: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from core.middleware import get_request_organization
from ..models import UnifiConnection, OmadaConnection, GrandstreamConnection
from ..forms import UnifiConnectionForm, OmadaConnectionForm, GrandstreamConnectionForm
from ..ownership import can_manage_platform, get_connection_or_404, integration_access
from core.client_ip import get_client_ip
from core.credential_destination import audit_destination_change
from audit.guard import audited_change
from .common import _owner_choices_for, logger


# ============================================================================
# Shared network-controller connection views (UniFi, Omada, Grandstream; 153.51)
# ============================================================================

class _NetworkKind:
    """What differs between the network-controller connection types.

    Each view keeps its own decorators and its own get_connection_or_404 lookup
    (at the access level it needs), so the authorization inventory and a reader
    see the check in the view; the helpers only do the shared work.
    """

    def __init__(self, kind, label, model, form, sync_noun='site(s)', provider=None):
        self.kind = kind              # url-name and template prefix, health kind
        self.label = label            # "Omada connection 'x' created."
        self.model = model
        self.form = form
        self.sync_noun = sync_noun    # "Synced 3 site(s)." / "Synced 3 network(s)."
        self.provider = provider      # connection -> provider (flat controllers)

    @property
    def detail(self):
        return f'integrations:{self.kind}_detail'

    def template(self, page):
        return f'integrations/{self.kind}_{page}.html'


def _omada_provider(connection):
    from integrations.providers.omada import OmadaProvider
    creds = connection.get_credentials()
    return OmadaProvider(host=connection.host, username=creds.get('username', ''),
                         password=creds.get('password', ''), verify_ssl=connection.verify_ssl)


def _grandstream_provider(connection):
    from integrations.providers.grandstream import GrandstreamProvider
    creds = connection.get_credentials()
    return GrandstreamProvider(host=connection.host, api_key=creds.get('api_key', ''),
                               verify_ssl=connection.verify_ssl)


_UNIFI = _NetworkKind('unifi', 'UniFi', UnifiConnection, UnifiConnectionForm)
_OMADA = _NetworkKind('omada', 'Omada', OmadaConnection, OmadaConnectionForm, provider=_omada_provider)
_GRANDSTREAM = _NetworkKind('grandstream', 'Grandstream', GrandstreamConnection, GrandstreamConnectionForm,
                            sync_noun='network(s)', provider=_grandstream_provider)


def _network_create(request, k):
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)
    if request.method == 'POST':
        form = k.form(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"{k.label} connection '{connection.name}' created.")
            return redirect(k.detail, pk=connection.pk)
    else:
        form = k.form(organization=org, owner_choices=choices)
    return render(request, k.template('form'), {'form': form, 'action': 'Create'})


def _network_edit(request, org, connection, k):
    if request.method == 'POST':
        form = k.form(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     f'integrations.{k.model.__name__}')
            messages.success(request, f"{k.label} connection '{connection.name}' updated.")
            return redirect(k.detail, pk=connection.pk)
    else:
        form = k.form(instance=connection, organization=org)
    return render(request, k.template('form'), {'form': form, 'connection': connection, 'action': 'Edit'})


def _network_delete(request, connection, k):
    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"{k.label} connection '{name}' deleted.")
        return redirect('integrations:integration_list')
    return render(request, k.template('confirm_delete'), {'connection': connection})


def _flat_detail(request, connection, k):
    data = connection.cached_data or {}
    sites = [{'name': s.get('name', ''), 'devices': s.get('devices', [])} for s in data.get('sites', [])]
    site_rows, site_customers = _site_mapping_context(request, connection)
    return render(request, k.template('detail'), {
        'connection': connection,
        'sites': sites,
        'total_devices': sum(len(s['devices']) for s in sites),
        'site_rows': site_rows,
        'site_customers': site_customers,
    })


def _flat_test(request, connection, k):
    result = k.provider(connection).test_connection()
    if result['success']:
        messages.success(request, f"Connected: {result['message']}")
    else:
        from ..health import redact_for
        messages.error(request, f"Connection failed: {redact_for(connection, result.get('error', 'Unknown error'))}")
    return redirect(k.detail, pk=connection.pk)


def _flat_sync(request, connection, k):
    provider = k.provider(connection)
    from ..network_assets import sync_flat_connection
    result = sync_flat_connection(connection, k.kind, provider, import_assets=connection.auto_sync_assets)
    if result['status'] == 'error':
        messages.error(request, f"Sync failed: {result['error']}")
    elif result['status'] == 'partial':
        messages.warning(request, f"Synced {result['site_count']} {k.sync_noun}; "
                                  f"{result['failed']} device(s) failed to import.")
    else:
        messages.success(request, f"Synced {result['site_count']} {k.sync_noun}.")
    return redirect(k.detail, pk=connection.pk)


def _flat_import_assets(request, connection, k):
    data = connection.cached_data or {}
    all_devices = [{'site_name': site.get('name', ''), 'device': d}
                   for site in data.get('sites', []) for d in site.get('devices', [])]

    if request.method == 'POST':
        from django.utils import timezone
        from ..network_assets import import_flat_devices
        from .. import health as _health
        result = import_flat_devices(connection, k.kind, data)
        connection.last_asset_sync_at = timezone.now()
        connection.save(update_fields=['last_asset_sync_at'])
        _health.record_sync(connection, k.kind, status=result['status'], created=result['created'],
                            updated=result['updated'], skipped=result['skipped'],
                            failed=result['failed'], issues=result['issues'])
        msg = (f"Import complete: {result['created']} created, {result['updated']} updated, "
               f"{result['skipped']} unchanged, {result['failed']} failed.")
        if result.get('skipped_sites'):
            msg += (f" {result['skipped_sites']} site(s) map to no customer and were left unassigned —"
                    " map them on this page.")
        (messages.warning if (result['failed'] or result.get('skipped_sites')) else messages.success)(request, msg)
        return redirect(k.detail, pk=connection.pk)

    return render(request, k.template('import_assets'), {'connection': connection, 'all_devices': all_devices})


def _site_org_targets(request, connection):
    """Customer ids a controller's sites may be mapped to.

    A platform-owned controller maps to any active customer (only platform
    admins get here). A customer's own controller maps only within that
    customer (and its sub-customers), and a non-staff admin further only to
    customers they belong to — one customer's controller never feeds another.
    Below the superuser, a target needs integrations_configure for the whole
    target customer (accounts.permission_utils.orgs_with_perm, 117.4): before,
    MSP staff could assign a sub-customer outside their client scope.
    """
    from core.models import Organization
    from core.utils import descendant_org_ids
    active = set(Organization.objects.filter(is_active=True).values_list('id', flat=True))
    if connection.organization_id is None:
        return active
    allowed = active & set(descendant_org_ids(connection.organization_id))
    if request.user.is_superuser:
        return allowed
    from accounts.permission_utils import orgs_with_perm
    reach = orgs_with_perm(request.user, 'integrations_configure')
    if reach is not None:
        allowed &= reach
    if not getattr(request, 'is_staff_user', False):
        from accounts.models import Membership
        allowed &= set(Membership.objects.filter(user=request.user, is_active=True)
                       .values_list('organization_id', flat=True))
    return allowed


def _clean_site_org_map(request, connection, site_org_map):
    valid_ids = _site_org_targets(request, connection)
    cleaned = {}
    rejected = []
    for site_key, org_id in site_org_map.items():
        site_key = str(site_key)[:255]
        if not org_id:
            cleaned[site_key] = None
            continue
        try:
            oid = int(org_id)
        except (TypeError, ValueError):
            rejected.append(site_key)
            continue
        if oid in valid_ids:
            cleaned[site_key] = oid
        else:
            rejected.append(site_key)
    return cleaned, rejected


def _save_site_org_map(request, connection, cleaned, rejected, object_type, label):
    before = connection.site_org_map or {}
    connection.site_org_map = cleaned
    connection.save(update_fields=['site_org_map'])
    try:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action='update', organization=connection.organization,
                     object_type=object_type, object_id=connection.pk,
                     object_repr=str(connection)[:255],
                     description=f'{label} site → customer mapping changed',
                     ip_address=get_client_ip(request) or None, path=request.path,
                     extra_data={'before': before, 'after': cleaned, 'rejected': rejected})
    except Exception:
        logger.exception('could not audit %s site mapping change', label)


def _site_mapping_rows(connection):
    """Rows for the site → customer table on a platform-owned Omada or
    Grandstream controller."""
    from ..network_assets import resolve_unifi_sites
    return [r.as_dict() for r in resolve_unifi_sites(connection, (connection.cached_data or {}).get('sites', []))]


def _site_mapping_context(request, connection):
    """Site → customer rows and target customers, for a platform-owned
    controller viewed by a platform admin; empty otherwise."""
    if connection.organization_id is not None or not can_manage_platform(request.user):
        return [], []
    from core.models import Organization
    rows = _site_mapping_rows(connection)
    return rows, list(Organization.objects.filter(is_active=True).order_by('name').only('id', 'name'))


def _network_site_org(request, model, pk, object_type, label, detail_url):
    """Save a platform-owned Omada / Grandstream controller's site → customer
    mapping (form POST: one `site__<key>` field per site)."""
    connection = get_connection_or_404(request, model, pk, 'admin')
    if connection.organization_id is not None:
        messages.error(request, f'This {label} controller belongs to {connection.owner_label}; '
                                'all of its sites go to that customer.')
        return redirect(detail_url, pk=pk)
    submitted = {k[len('site__'):]: v for k, v in request.POST.items() if k.startswith('site__')}
    cleaned, rejected = _clean_site_org_map(request, connection, submitted)
    _save_site_org_map(request, connection, cleaned, rejected, object_type, label)
    if rejected:
        messages.warning(request, f'{len(rejected)} site(s) were not saved: that customer cannot be assigned.')
    else:
        messages.success(request, 'Site → customer mapping saved. Unmapped sites stay unassigned.')
    return redirect(detail_url, pk=pk)


@login_required
@integration_access('admin')
@require_POST
def omada_site_org(request, pk):
    return _network_site_org(request, OmadaConnection, pk, 'omada_connection', 'Omada',
                             'integrations:omada_detail')


@login_required
@integration_access('admin')
@require_POST
def grandstream_site_org(request, pk):
    return _network_site_org(request, GrandstreamConnection, pk, 'grandstream_connection', 'Grandstream',
                             'integrations:grandstream_detail')


# ============================================================================
# Shared network asset import helper
# ============================================================================

def _import_devices_to_assets(org, devices, source_label='Network', connection=None):
    """
    Create or update Asset records from a list of normalized device dicts.

    Thin wrapper over `integrations.network_assets.import_devices` (the one
    implementation every controller uses). Each device dict has:
        name, mac, ip, model, asset_type, manufacturer, serial_number, os_version
    Optional: hostname

    Devices without a mac AND without a serial_number are skipped.
    Returns {'created': N, 'updated': N, 'skipped': N, 'failed': N, 'issues': [...]}.
    """
    from ..network_assets import import_devices
    issues = []
    source = (source_label or '').strip().lower() if connection is not None else ''
    counts = import_devices(org, devices, source=source, connection=connection, issues=issues)
    counts['issues'] = issues
    return counts


# ============================================================================
# Omada Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def omada_create(request):
    """Create new Omada connection."""
    return _network_create(request, _OMADA)


@login_required
@integration_access('read')
def omada_detail(request, pk):
    """View Omada connection details and cached data."""
    connection = get_connection_or_404(request, OmadaConnection, pk, 'read')
    return _flat_detail(request, connection, _OMADA)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def omada_edit(request, pk):
    """Edit Omada connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')
    return _network_edit(request, org, connection, _OMADA)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def omada_delete(request, pk):
    """Delete Omada connection."""
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')
    return _network_delete(request, connection, _OMADA)


@login_required
@integration_access('write')
@require_POST
def omada_test(request, pk):
    """Test Omada connection."""
    connection = get_connection_or_404(request, OmadaConnection, pk, 'write')
    return _flat_test(request, connection, _OMADA)


@login_required
@integration_access('write')
@require_POST
def omada_sync(request, pk):
    """Sync Omada data and optionally import assets."""
    connection = get_connection_or_404(request, OmadaConnection, pk, 'write')
    return _flat_sync(request, connection, _OMADA)


@login_required
@integration_access('admin')
def omada_import_assets(request, pk):
    """Import Omada devices into the asset registry."""
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')
    return _flat_import_assets(request, connection, _OMADA)


# ============================================================================
# Grandstream Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_create(request):
    """Create new Grandstream connection."""
    return _network_create(request, _GRANDSTREAM)


@login_required
@integration_access('read')
def grandstream_detail(request, pk):
    """View Grandstream connection details and cached data."""
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'read')
    return _flat_detail(request, connection, _GRANDSTREAM)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_edit(request, pk):
    """Edit Grandstream connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')
    return _network_edit(request, org, connection, _GRANDSTREAM)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_delete(request, pk):
    """Delete Grandstream connection."""
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')
    return _network_delete(request, connection, _GRANDSTREAM)


@login_required
@integration_access('write')
@require_POST
def grandstream_test(request, pk):
    """Test Grandstream connection."""
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'write')
    return _flat_test(request, connection, _GRANDSTREAM)


@login_required
@integration_access('write')
@require_POST
def grandstream_sync(request, pk):
    """Sync Grandstream data and optionally import assets."""
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'write')
    return _flat_sync(request, connection, _GRANDSTREAM)


@login_required
@integration_access('admin')
def grandstream_import_assets(request, pk):
    """Import Grandstream devices into the asset registry."""
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')
    return _flat_import_assets(request, connection, _GRANDSTREAM)
