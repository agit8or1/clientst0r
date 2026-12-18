"""RMM connections: create, pairing, edit, devices, alerts, software, sync, client import and organization mapping.

integrations.views.rmm: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import Http404
from django.db import IntegrityError
from core.middleware import get_request_organization
from ..models import RMMConnection, RMMDevice, RMMAlert, RMMSoftware
from ..forms import RMMConnectionForm
from ..providers.rmm import get_rmm_provider
from vault.encryption import EncryptionError
from django.conf import settings
from ..ownership import get_connection_or_404, integration_access
from core.client_ip import get_client_ip
from core.credential_destination import audit_destination_change
from audit.guard import audited_change
from .common import _owner_choices_for, _provider_picker, logger, rmm_staff_only
from .rmm_review import (
    _can_decide, _candidate_assets, _customer_assets, _refuse_blocked_device, _review_queryset,
)


# RMM Views
@login_required
@rmm_staff_only
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_create(request):
    """The old generic "Add RMM" URL. GET opens the RMM provider picker (or,
    with ?provider=, that provider's screen); a POST naming a provider_type is
    still handled as that provider's screen."""
    from ..provider_catalog import RMM
    from ..provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, RMM)
    spec = RMM.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported RMM provider.')
        return redirect('integrations:rmm_new')
    return _rmm_create(request, spec)


@login_required
@rmm_staff_only
@integration_access('admin')
def rmm_new(request):
    """Add an RMM connection: pick the RMM, then its own screen."""
    from ..provider_catalog import RMM
    return _provider_picker(request, RMM, RMMConnection)


@login_required
@rmm_staff_only
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_provider_new(request, provider):
    """One RMM provider's own configuration screen (new connection)."""
    from ..provider_catalog import RMM
    spec = RMM.get(provider)
    if spec is None:
        raise Http404('Unknown RMM provider')
    return _rmm_create(request, spec)


def _rmm_create(request, spec):
    """Create new RMM connection."""
    from ..provider_catalog import RMM
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = RMMConnectionForm(request.POST, organization=org, owner_choices=choices, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                messages.success(request, f"RMM connection '{connection.name}' created successfully.")
                _propose_pairing(request, form, connection)
                return redirect('integrations:rmm_detail', pk=connection.pk)
            except IntegrityError as e:
                # Handle database integrity errors (like missing organization_id)
                error_msg = str(e)
                if 'organization_id' in error_msg.lower() and 'cannot be null' in error_msg.lower():
                    messages.error(
                        request,
                        "❌ <strong>Organization Required</strong><br><br>"
                        "An organization must be selected before creating an RMM connection. "
                        "Please select an organization from the organization selector in the top navigation bar, "
                        "then try again.<br><br>"
                        "If you're a superuser, make sure you've selected an organization before accessing this page.",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Database error: {error_msg}")
                return redirect('integrations:integration_list')
            except EncryptionError as e:
                # Handle APP_MASTER_KEY errors - usually means Gunicorn isn't loading .env
                error_msg = str(e)
                if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower() or 'padding' in error_msg.lower():
                    messages.error(
                        request,
                        "🔐 <strong>Encryption Configuration Error</strong><br><br>"
                        "The Gunicorn service is not loading your .env file with the APP_MASTER_KEY. "
                        "This is a common setup issue that's easy to fix!<br><br>"
                        "<strong>Quick Fix:</strong><br>"
                        f"<code>cd {settings.BASE_DIR}<br>"
                        "./scripts/fix_gunicorn_env.sh</code><br><br>"
                        "<strong>Or run diagnostic to see what's wrong:</strong><br>"
                        "<code>./diagnose_gunicorn_fix.sh</code><br><br>"
                        "This will configure Gunicorn to load environment variables from your .env file. "
                        "See <a href='https://github.com/agit8or1/clientst0r/issues/4' target='_blank'>Issue #4</a> for details.",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Encryption error: {error_msg}")
    else:
        form = RMMConnectionForm(organization=org, owner_choices=choices, provider_spec=spec)

    return render(request, 'integrations/rmm_form.html', RMM.screen_context(
        spec, form=form, action='Create', item=None))


@login_required
@rmm_staff_only
@integration_access('read')
def rmm_detail(request, pk):
    """View RMM connection details."""
    connection = get_connection_or_404(request, RMMConnection, pk, 'read')

    # A connection (above all a platform one) syncs devices of many
    # customers: list and count only those this technician may see
    # (integrations.rmm_visibility), filtered before counting.
    from django.db.models import Count, Q
    from ..rmm_visibility import scope_devices
    visible = scope_devices(RMMDevice.objects.filter(connection=connection), request.user)
    devices = visible.order_by('-last_seen')[:20]
    counts = visible.aggregate(total=Count('id'), online=Count('id', filter=Q(is_online=True)))
    total_devices, online_devices = counts['total'], counts['online']

    review = _review_queryset(connection, request)
    from integrations.ticket_rmm import status as pairing_status
    return render(request, 'integrations/rmm_detail.html', {
        'connection': connection,
        'devices': devices,
        'total_devices': total_devices,
        'online_devices': online_devices,
        'review_count': review.count(),
        'unresolved_count': review.exclude(ownership_status=RMMDevice.OWNERSHIP_RESOLVED).count(),
        'pairing': pairing_status(connection),
    })


def _propose_pairing(request, form, connection):
    """A ticket integration pairing (any RMM provider) that widens what
    Clientst0r sends waits for a second administrator (tech_access.protected)."""
    req = getattr(form, 'pairing_request', None)
    if not req:
        return
    from tech_access.services import propose_pairing
    change = propose_pairing(connection, req, request.user, request=request)
    messages.info(request, f'Pairing this RMM for ticket integration needs a second administrator. Protected '
                           f'change #{change.pk} was created: confirm it with your password under Settings → '
                           f'Security → Technician Access, then another administrator approves it. Once '
                           f'approved, use Check pairing on the connection page.')


@login_required
@rmm_staff_only
@integration_access('admin')
@require_POST
def rmm_pairing_check(request, pk):
    """Ask the RMM for its ticket-rmm-v1 capabilities now (signed GET
    /capabilities). An RMM that doesn't implement the contract simply fails
    the check; the connection page says why."""
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')
    from integrations.ticket_rmm import settings as pairing_settings, status as pairing_status
    from psa_ai.services.processor import refresh_capabilities
    ps = pairing_settings(connection)
    if not ps['enabled']:
        why = ps.get('incomplete') if connection.provider_type == 'rem0te' else ''
        messages.warning(request, 'The pairing is not switched on and approved yet, so there is nothing to check.'
                         + (f' {why}' if why else ''))
        return redirect('integrations:rmm_detail', pk=connection.pk)
    refresh_capabilities(connection)
    connection.refresh_from_db()
    st = pairing_status(connection)
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='api_call', organization=connection.organization,
                 object_type='rmm_connection', object_id=connection.pk, object_repr=connection.name[:255],
                 description=f'Ticket integration pairing check: {st["label"]}', path=request.path,
                 extra_data={'capabilities': st['capabilities'], 'state': st['state']})
    (messages.success if st['state'] == 'ok' else messages.warning)(request, f'{st["label"]}. {st["detail"]}')
    return redirect('integrations:rmm_detail', pk=connection.pk)


@login_required
@rmm_staff_only
@integration_access('admin')
@require_POST
def rmm_rem0te_identity(request, pk):
    """Clientst0r's own Rem0te identity (instance-wide: one peer entry in
    Rem0te's peers file serves every Rem0te connection): generate or rotate
    its Ed25519 keys, or set its peer id, audience and public address.
    Superusers only, because it affects every organization's pairing.
    Private keys are encrypted at rest and never shown."""
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')
    if connection.provider_type != 'rem0te':
        raise Http404
    if not request.user.is_superuser:
        messages.error(request, "Clientst0r's Rem0te identity serves every organization; only a superuser can "
                                'change it.')
        return redirect('integrations:rmm_detail', pk=connection.pk)
    from integrations.rem0te import identity
    op = request.POST.get('op', '')
    try:
        if op in ('generate', 'rotate'):
            if op == 'generate' and identity.has_keys():
                messages.info(request, 'Clientst0r already has Rem0te keys; use Rotate to replace them.')
            else:
                identity.generate_keys(by=request.user, rotate=op == 'rotate')
                messages.success(request, 'New Rem0te keys generated. Put the new public keys in Rem0te\'s peers '
                                          'file and restart Rem0te before pressing Check pairing.'
                                 if op == 'rotate' else 'Clientst0r\'s Rem0te keys were generated.')
        elif op == 'update':
            identity.update(identity.get(), peer_id=request.POST.get('peer_id', ''),
                            audience=request.POST.get('audience', ''),
                            public_base_url=request.POST.get('public_base_url', ''), by=request.user)
            messages.success(request, 'Clientst0r\'s Rem0te identity was saved.')
        else:
            messages.error(request, 'Unknown action.')
    except identity.IdentityError as e:
        messages.error(request, str(e))
    return redirect('integrations:rmm_detail', pk=connection.pk)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_edit(request, pk):
    """Edit RMM connection (its provider's own screen)."""
    from ..provider_catalog import RMM
    org = get_request_organization(request)
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')
    spec = RMM.for_connection(connection)

    if request.method == 'POST':
        was_active = connection.is_active
        form = RMMConnectionForm(request.POST, instance=connection, organization=org, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                         'integrations.RMMConnection')
                if getattr(form, 'cleared_ninja_refresh', False):
                    # 63.20: the change is recorded, never the token.
                    _audit_rmm(request, connection, 'update',
                               f'Cleared the stored NinjaOne refresh token of "{connection.name}" '
                               '(signs in with client credentials)',
                               {'credential': 'refresh_token', 'cleared': True})
                if connection.is_active != was_active:
                    _audit_rmm(request, connection, 'update',
                               f'{"Enabled" if connection.is_active else "Disabled"} RMM connection '
                               f'"{connection.name}"', {'is_active': connection.is_active})
                messages.success(request, f"RMM connection '{connection.name}' updated successfully.")
                _propose_pairing(request, form, connection)
                return redirect('integrations:rmm_detail', pk=connection.pk)
            except EncryptionError as e:
                # Handle APP_MASTER_KEY errors - usually means Gunicorn isn't loading .env
                error_msg = str(e)
                if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower() or 'padding' in error_msg.lower():
                    messages.error(
                        request,
                        "🔐 <strong>Encryption Configuration Error</strong><br><br>"
                        "The Gunicorn service is not loading your .env file with the APP_MASTER_KEY. "
                        "This is a common setup issue that's easy to fix!<br><br>"
                        "<strong>Quick Fix:</strong><br>"
                        f"<code>cd {settings.BASE_DIR}<br>"
                        "./scripts/fix_gunicorn_env.sh</code><br><br>"
                        "<strong>Or run diagnostic to see what's wrong:</strong><br>"
                        "<code>./diagnose_gunicorn_fix.sh</code><br><br>"
                        "This will configure Gunicorn to load environment variables from your .env file. "
                        "See <a href='https://github.com/agit8or1/clientst0r/issues/4' target='_blank'>Issue #4</a> for details.",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Encryption error: {error_msg}")
    else:
        form = RMMConnectionForm(instance=connection, organization=org, provider_spec=spec)

    return render(request, 'integrations/rmm_form.html', RMM.screen_context(
        spec, form=form, connection=connection, item=connection, action='Edit'))


def _audit_rmm(request, connection, action, description, extra=None):
    from audit.models import AuditLog
    try:
        AuditLog.log(user=request.user, action=action, organization=connection.organization,
                     object_type='rmm_connection', object_id=connection.pk, object_repr=connection.name[:255],
                     description=description[:1000], ip_address=get_client_ip(request) or None,
                     path=request.path, extra_data=dict({'provider_type': connection.provider_type}, **(extra or {})))
    except Exception:  # pragma: no cover - the audit trail never blocks the change itself
        logger.exception('audit log for RMM connection %s failed', connection.pk)


@login_required
@rmm_staff_only
@integration_access('admin')
@require_POST
@audited_change('integration_settings_change')
def rmm_set_active(request, pk):
    """Disable (or enable again) an RMM connection. Disabling stops syncing
    and every RMM action through it and hides RMM-only pages' entries once
    no enabled RMM is left; devices, alerts, tickets and history all stay."""
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')
    enable = request.POST.get('active') == '1'
    if connection.is_active != enable:
        connection.is_active = enable
        connection.save(update_fields=['is_active', 'updated_at'])
        _audit_rmm(request, connection, 'update',
                   f'{"Enabled" if enable else "Disabled"} RMM connection "{connection.name}"',
                   {'is_active': enable})
    if enable:
        messages.success(request, f"RMM connection '{connection.name}' is enabled.")
    else:
        messages.success(request, f"RMM connection '{connection.name}' is disabled. Nothing was deleted: "
                                  'its devices, alerts, tickets and history stay, and you can enable it again.')
    return redirect('integrations:rmm_detail', pk=connection.pk)


@login_required
@rmm_staff_only
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_delete(request, pk):
    """Delete an RMM connection, after saying what that does. Disable is
    offered as the recommended action. Tickets and the alert-to-ticket
    history are never removed (integrations.removal); a connection that
    ticket requests or analyses went through can only be disabled, and the
    page says why instead of failing on the database's refusal."""
    from django.db.models import ProtectedError, RestrictedError

    from ..removal import explain_refusal, impact
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')
    counts = impact(connection)

    if request.method == 'POST':
        name = connection.name
        refusal = counts['blockers']
        if not refusal:
            try:
                connection.delete()
            except (ProtectedError, RestrictedError) as e:
                refusal = explain_refusal(e)
            except IntegrityError:
                logger.exception('Deleting RMM connection %s failed', pk)
                refusal = ['Other records still refer to this connection.']
        if refusal:
            return render(request, 'integrations/rmm_confirm_delete.html', {
                'connection': connection, 'impact': dict(counts, blockers=refusal, can_delete=False),
                'refused': True,
            }, status=409)
        connection.pk = pk  # for the audit row (delete() clears it)
        _audit_rmm(request, connection, 'delete', f'Deleted RMM connection "{name}"', {
            k: counts[k] for k in ('devices', 'alerts', 'ticket_links', 'linked_tickets')})
        messages.success(request, f"RMM connection '{name}' was deleted. Its synced devices and alerts were "
                                  'removed; tickets and the record of which alerts opened them were kept.')
        logger.info("RMM connection '%s' (pk=%s) deleted", name, pk)
        return redirect('integrations:integration_list')

    return render(request, 'integrations/rmm_confirm_delete.html', {
        'connection': connection,
        'impact': counts,
        'device_count': counts['devices'],
    })


@login_required
@rmm_staff_only
def rmm_devices(request):
    """List all RMM devices."""
    from django.db.models import Q
    org = get_request_organization(request)
    from core.utils import descendant_org_ids
    from ..rmm_visibility import scope_devices
    # The selected customer and its subsidiaries, narrowed to the customers
    # this technician may see (integrations.rmm_visibility) before counting.
    devices = scope_devices(RMMDevice.objects.all(), request.user, within=descendant_org_ids(org)
                            ).select_related('connection', 'linked_asset')
    total = devices.count()

    # Filters (saved views in core/workspace.py SAVED_VIEW_LISTS['rmm_devices']
    # store exactly these parameters).
    q = (request.GET.get('q') or '').strip()[:100]
    status = request.GET.get('status') or ''
    dtype = request.GET.get('type') or ''
    link = request.GET.get('link') or ''
    if q:
        devices = devices.filter(Q(device_name__icontains=q) | Q(hostname__icontains=q)
                                 | Q(serial_number__icontains=q) | Q(ip_address__icontains=q))
    if status == 'online':
        devices = devices.filter(is_online=True)
    elif status == 'offline':
        devices = devices.filter(is_online=False)
    else:
        status = ''
    if dtype in dict(RMMDevice.DEVICE_TYPES):
        devices = devices.filter(device_type=dtype)
    else:
        dtype = ''
    if link == 'linked':
        devices = devices.filter(linked_asset__isnull=False)
    elif link == 'unlinked':
        devices = devices.filter(linked_asset__isnull=True)
    else:
        link = ''
    # Name order, as before; the cap keeps a large fleet's page responsive.
    shown = devices.count()
    cap = 500

    return render(request, 'integrations/rmm_devices.html', {
        'devices': devices[:cap],
        'total': total,
        'shown': shown,
        'capped': shown > cap,
        'cap': cap,
        'device_types': RMMDevice.DEVICE_TYPES,
        'filters': {'q': q, 'status': status, 'type': dtype, 'link': link},
        'has_filters': any([q, status, dtype, link]),
    })


@login_required
@rmm_staff_only
def rmm_alerts(request):
    """List all RMM alerts."""
    org = get_request_organization(request)
    
    # Filter by status if provided
    status_filter = request.GET.get('status', 'active')
    
    # Scoped by the device's customer: older alerts were stored under the
    # connection owner, and an unowned device's alerts belong to no one.
    from core.utils import descendant_org_ids
    from ..rmm_visibility import ACTION_VIEW_ALERTS, scope_device_rows
    alerts = scope_device_rows(RMMAlert.objects.all(), request.user, within=descendant_org_ids(org),
                               action=ACTION_VIEW_ALERTS
                               ).select_related('connection', 'device', 'device__linked_asset')
    
    if status_filter == 'active':
        alerts = alerts.filter(status='active')
    elif status_filter == 'resolved':
        alerts = alerts.filter(status='resolved')
    else:
        status_filter = 'all'  # 'all' shows everything

    # Narrowing filters (saved views: core.workspace SAVED_VIEW_LISTS['rmm_alerts']).
    severity = request.GET.get('severity') or ''
    if severity in dict(RMMAlert.SEVERITY_CHOICES):
        alerts = alerts.filter(severity=severity)
    else:
        severity = ''
    # Customers below the current one (sites / subsidiaries) that have alerts.
    customer_ids = set(alerts.values_list('device__organization_id', flat=True).distinct())
    client = request.GET.get('client') or ''
    if client.isdigit() and int(client) in customer_ids:
        alerts = alerts.filter(device__organization_id=int(client))
    else:
        client = ''
    q = (request.GET.get('q') or '').strip()[:100]
    if q:
        from django.db.models import Q
        alerts = alerts.filter(Q(device__device_name__icontains=q) | Q(message__icontains=q)
                               | Q(alert_type__icontains=q))
    customers = []
    if len(customer_ids) > 1:
        from core.models import Organization
        customers = list(Organization.objects.filter(pk__in=customer_ids).order_by('name').values('pk', 'name'))

    # Order by most recent first
    alerts = alerts.order_by('-triggered_at')

    from psa.visibility import is_msp_staff
    return render(request, 'integrations/rmm_alerts.html', {
        'alerts': alerts[:500],
        'status_filter': status_filter,
        'severity_filter': severity,
        'severity_choices': RMMAlert.SEVERITY_CHOICES,
        'client_filter': client,
        'customers': customers,
        'q': q,
        'has_filters': bool(severity or client or q),
        # Connections usually belong to the MSP, not to the customer whose
        # devices they sync, so any connection counts for the empty state.
        'has_rmm': RMMConnection.objects.exists(),
        'can_open_ticket': is_msp_staff(request.user),
    })


@login_required
@rmm_staff_only
def rmm_software(request):
    """List all software from RMM integrations."""
    org = get_request_organization(request)
    
    # Get search query
    search_query = request.GET.get('q', '').strip()
    
    from core.utils import descendant_org_ids
    from ..rmm_visibility import scope_device_rows
    software = scope_device_rows(RMMSoftware.objects.all(), request.user, within=descendant_org_ids(org)
                                 ).select_related('device', 'device__connection')
    
    if search_query:
        from django.db.models import Q
        software = software.filter(
            Q(name__icontains=search_query) |
            Q(vendor__icontains=search_query) |
            Q(version__icontains=search_query)
        )
    
    # Get unique software (name + vendor)
    from django.db.models import Count
    software_summary = software.values('name', 'vendor', 'version').annotate(
        device_count=Count('device', distinct=True)
    ).order_by('name', 'vendor', 'version')
    
    return render(request, 'integrations/rmm_software.html', {
        'software_summary': software_summary,
        'search_query': search_query,
    })


@login_required
@rmm_staff_only
def rmm_device_detail(request, pk):
    """Show details of a single RMM device."""
    org = get_request_organization(request)
    from core.utils import descendant_org_ids
    from ..rmm_visibility import scope_devices
    device = get_object_or_404(
        scope_devices(RMMDevice.objects.all(), request.user, within=descendant_org_ids(org))
        .select_related('connection', 'linked_asset'), pk=pk)
    _refuse_blocked_device(request, device)

    # Get software for this device
    software = RMMSoftware.objects.filter(device=device).order_by('name')

    # Get recent alerts for this device
    alerts = RMMAlert.objects.filter(device=device).order_by('-triggered_at')[:10]

    from ..rmm_association import summary
    return render(request, 'integrations/rmm_device_detail.html', {
        'device': device,
        'software': software,
        'alerts': alerts,
        'rmm_summaries': [summary(device)],
        'candidate_assets': _candidate_assets(device),
        'customer_assets': _customer_assets(device),
        'can_decide': _can_decide(request),
    })


@login_required
@rmm_staff_only
@integration_access('write')
@require_POST
def rmm_trigger_sync(request, pk):
    """Manually trigger RMM sync for a connection."""
    connection = get_connection_or_404(request, RMMConnection, pk, 'write')

    try:
        from integrations.sync import RMMSync
        syncer = RMMSync(connection)
        stats = syncer.sync_all()

        messages.success(
            request,
            f'RMM sync completed successfully. '
            f'Devices: {stats["devices"]["created"]} created, {stats["devices"]["updated"]} updated. '
            f'Alerts: {stats["alerts"]["created"]} created. '
            f'Software: {stats["software"]["created"]} created.'
        )
    except Exception as e:
        messages.error(request, f'Sync failed: {str(e)}')
        logger.exception(f'Manual RMM sync failed for {connection}')

    return redirect('integrations:rmm_detail', pk=connection.pk)


@login_required
@rmm_staff_only
@integration_access('admin')
def rmm_import_clients(request, pk):
    """
    Import RMM clients as organizations.
    Fetches all unique clients from the RMM system and creates corresponding organizations.
    """
    from django.db import transaction

    org = get_request_organization(request)
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')

    if connection.provider_type == 'rem0te':
        # One key, one business: its computers already belong here.
        messages.info(request, 'A Rem0te connection covers one business, which is this organization. '
                               'Add a separate connection for each other customer.')
        return redirect('integrations:rmm_detail', pk=connection.pk)

    # GET: Show preview of what will be imported
    if request.method == 'GET':
        try:
            provider = get_rmm_provider(connection)

            # Test connection
            if not provider.test_connection():
                messages.error(request, 'RMM connection test failed. Check your API credentials.')
                return redirect('integrations:rmm_detail', pk=connection.pk)

            # Fetch devices to extract clients
            devices = provider.list_devices()

            # Extract unique clients
            clients = {}  # {client_id: {name, device_count}}
            for device in devices:
                client_id = device.get('client_id')
                client_name = device.get('client_name')

                if client_id and client_name:
                    if client_id not in clients:
                        clients[client_id] = {
                            'id': client_id,
                            'name': client_name,
                            'device_count': 0,
                            'existing_org': None,
                        }
                    clients[client_id]['device_count'] += 1

            # Which clients are already mapped on this connection
            from ..rmm_association import customer_identity, mapped_organization
            for client_id in clients:
                identity = customer_identity({'client_id': client_id, 'client_name': clients[client_id]['name']})
                clients[client_id]['existing_org'] = mapped_organization(connection, identity) if identity else None

            return render(request, 'integrations/rmm_import_clients.html', {
                'connection': connection,
                'clients': sorted(clients.values(), key=lambda x: x['name']),
                'total_devices': len(devices),
            })

        except Exception as e:
            messages.error(request, f'Failed to fetch clients: {str(e)}')
            logger.exception(f'Failed to fetch RMM clients for import from {connection}')
            return redirect('integrations:rmm_detail', pk=connection.pk)

    # POST: Create organizations
    elif request.method == 'POST':
        selected_clients = request.POST.getlist('clients')  # List of client_ids

        if not selected_clients:
            messages.warning(request, 'No clients selected for import.')
            return redirect('integrations:rmm_import_clients', pk=connection.pk)

        try:
            provider = get_rmm_provider(connection)
            devices = provider.list_devices()

            # Extract selected clients
            clients_to_import = {}
            for device in devices:
                client_id = device.get('client_id')
                client_name = device.get('client_name')

                if client_id in selected_clients and client_id and client_name:
                    clients_to_import[client_id] = client_name

            # Create organizations
            created_count = 0
            skipped_count = 0

            from ..org_import import import_organization_from_rmm
            from ..rmm_association import customer_identity, mapped_organization
            for client_id, client_name in clients_to_import.items():
                identity = customer_identity({'client_id': client_id, 'client_name': client_name})
                # Already mapped on this connection: nothing to import.
                if identity is None or mapped_organization(connection, identity) is not None:
                    skipped_count += 1
                    continue
                # Creates the organization (or adopts the one with exactly
                # this name) and records the RMM customer ID → organization
                # mapping, so syncs resolve it by ID rather than by name.
                try:
                    with transaction.atomic():
                        org = import_organization_from_rmm(connection, {
                            'external_id': client_id, 'client_id': client_id,
                            'client_name': client_name, 'name': client_name,
                        }, force=True)
                    if org is not None:
                        created_count += 1
                        logger.info(f'Imported organization {org.name} from RMM client {client_id}')
                except Exception as e:
                    logger.error(f'Failed to import organization for client {client_name}: {e}')

            if created_count > 0:
                messages.success(
                    request,
                    f'Successfully imported {created_count} client(s) as organization(s). '
                    f'{skipped_count} client(s) skipped (already exist).'
                )
            else:
                messages.info(request, f'No new organizations created. {skipped_count} client(s) already exist.')

            return redirect('integrations:rmm_detail', pk=connection.pk)

        except Exception as e:
            messages.error(request, f'Import failed: {str(e)}')
            logger.exception(f'Failed to import RMM clients from {connection}')
            return redirect('integrations:rmm_import_clients', pk=connection.pk)


@login_required
@rmm_staff_only
@integration_access('admin')
def rmm_organization_mapping(request, pk):
    """
    Map RMM sites to existing Clientst0r organizations.
    Note: RMM uses name-based matching instead of ExternalObjectMap.
    """
    from core.models import Organization
    connection = get_connection_or_404(request, RMMConnection, pk, 'admin')

    if request.method == 'POST':
        # For RMM, we can't use ExternalObjectMap (PSA-only)
        # Instead, we'll help users identify which orgs will match by name
        messages.info(
            request,
            "RMM organizations are matched by name during sync. "
            "Use the organization merge tool to combine duplicate organizations after syncing."
        )
        return redirect('integrations:rmm_detail', pk=connection.pk)

    # GET request - show RMM site analysis
    # Group by client+site so that sites with the same name under different
    # clients are shown separately (e.g. "Hometown" for ClientA ≠ "Hometown" for ClientB)
    from django.db.models import Count
    site_data = RMMDevice.objects.filter(
        connection=connection
    ).values('client_name', 'client_id', 'site_name', 'site_id').annotate(
        device_count=Count('id')
    ).order_by('client_name', 'site_name')

    # Get all organizations
    all_organizations = Organization.objects.all().order_by('name')

    # Build site list with potential matches
    site_mapping_data = []
    for site in site_data:
        client_name = site['client_name'] or ''
        site_name = site['site_name'] or ''

        # Org will be named after the client (preferred) or site
        base_name = client_name if client_name else site_name
        if connection.org_name_prefix:
            org_name = f"{connection.org_name_prefix}{base_name}"
        else:
            org_name = base_name

        existing_org = Organization.objects.filter(name=org_name).first()
        suggested_org = Organization.objects.filter(name__iexact=base_name).first()

        site_mapping_data.append({
            'client_name': client_name,
            'site_name': site_name,
            'site_id': site['site_id'],
            'device_count': site['device_count'],
            'will_create_as': org_name,
            'existing_org': existing_org,
            'suggested_match': suggested_org if not existing_org else None,
        })

    return render(request, 'integrations/rmm_organization_mapping.html', {
        'connection': connection,
        'site_mapping_data': site_mapping_data,
        'all_organizations': all_organizations,
    })
