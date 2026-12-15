"""
Integrations views
"""
from core.error_responses import public_error
from django.urls import reverse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.http import Http404, JsonResponse, HttpResponse, HttpResponseBadRequest
from django.db import IntegrityError
from core.middleware import get_request_organization
from core.decorators import require_admin, require_write
from django.core.exceptions import PermissionDenied
from .models import PSAConnection, PSACompany, PSAContact, PSATicket, RMMConnection, RMMDevice, RMMAlert, RMMSoftware, UnifiConnection, M365Connection, OmadaConnection, GrandstreamConnection, DistributorConnection, DistributorWebhookEvent, AccountingConnection
from .forms import PSAConnectionForm, RMMConnectionForm, UnifiConnectionForm, M365ConnectionForm, OmadaConnectionForm, GrandstreamConnectionForm
from .status import connection_status
from .sync import PSASync
from .providers import get_provider
from .providers.rmm import get_rmm_provider
from .providers.distributors import get_distributor_provider
from vault.encryption import EncryptionError
from django.conf import settings
from core.safe_redirect import redirect_to_current_path
from core.tenancy import get_org_object_or_404
from .ownership import (OwnershipError, can_manage_platform, can_sync_platform, can_view_platform,
                        connection_queryset, get_connection_or_404, integration_access, make_platform_owned,
                        owner_choices)
import logging
from core.client_ip import get_client_ip
from core.credential_destination import (audit_destination_change, destination_changes,
                                     secrets_to_reenter, REENTER_MESSAGE)
from audit.guard import audited_change

logger = logging.getLogger('integrations')


def _rem0te_summary(conn):
    """The Rem0te pairing status for a Rem0te RMM connection, else None."""
    if not isinstance(conn, RMMConnection) or conn.provider_type != 'rem0te':
        return None
    from .rem0te import health as rem0te_health
    return rem0te_health.summary(conn)


def psa_staff_only(view_func):
    """Synced PSA companies, contacts and tickets come from the MSP's own
    PSA (owners, resources, agreements, billing fields; the raw provider
    JSON is shown on the detail pages). MSP technician tooling, like RMM:
    customer users got them until this release through integrations_view."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from psa.visibility import is_msp_staff
        if not is_msp_staff(request.user):
            raise PermissionDenied('Synced PSA data is available to MSP staff only.')
        # 64.8: integrations_view_synced_psa at the selected customer (derived
        # from integrations_view for existing roles).
        from accounts.permission_utils import staff_holds_at
        org = get_request_organization(request)
        if not staff_holds_at(request.user, getattr(org, 'pk', None), 'integrations_view_synced_psa'):
            from accounts.role_audit import record_denied
            record_denied(request, 'integrations_view_synced_psa', organization=org)
            raise PermissionDenied("You don't have the 'integrations_view_synced_psa' permission here.")
        return view_func(request, *args, **kwargs)
    return wrapper


def rmm_staff_only(view_func):
    """RMM pages (devices, software, alerts, console links, connections,
    sync) are MSP technician tooling. Customer users get 403 on every one of
    them, whatever role they hold at their own organization; the same rule
    is enforced by URL prefix in accounts.middleware.SectionPermissionMiddleware."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from psa.visibility import is_msp_staff
        if not is_msp_staff(request.user):
            raise PermissionDenied('RMM pages are available to MSP staff only.')
        return view_func(request, *args, **kwargs)
    return wrapper


@login_required
def integration_list(request):
    """
    Unified integrations dashboard. Renders one combined list of every
    connection type (PSA / RMM / UniFi / M365 / Omada / Grandstream /
    Distributor / Accounting) with a status pill, search box, and Tile/List
    view toggle.

    Integrations belong to the platform owner. In global view platform staff
    see every connection — platform-owned ones first, then customers' own
    connections, which a platform administrator can make platform-owned.
    Inside a customer the page lists that customer's own connections, plus a
    read-only note naming the platform connections that supply its mapped
    data (integrations.ownership).
    """
    org = get_request_organization(request)
    global_view = org is None
    platform_viewer = global_view and can_view_platform(request.user)
    platform_admin = global_view and can_manage_platform(request.user)

    # Each row: (icon, category, provider_label, name, conn, configure_url,
    # detail_url_or_none, status_dict, health).
    rows = []
    from .health import health_for
    from .models import IntegrationSyncHealth
    from .ownership import make_platform_refusal, type_key_for
    health_rows = {}
    try:
        from .health import SUBSYSTEM_KINDS
        health_qs = IntegrationSyncHealth.objects.exclude(kind__in=SUBSYSTEM_KINDS)
        if org is not None:
            health_qs = health_qs.filter(organization=org)
        elif not platform_viewer:
            # 51.91: a narrowed technician's customers only (platform_scope).
            from .ownership import platform_scope
            health_qs = health_qs.filter(organization_id__in=platform_scope(request.user, 'read') or ())
        for h in health_qs:
            health_rows[(h.content_type_id, h.object_id)] = h
    except Exception:
        pass
    from django.contrib.contenttypes.models import ContentType

    def _add(qs, *, icon, category, configure_url_name, detail_url_name=None,
             provider_label_attr='get_provider_type_display',
             host_attr=None):
        for conn in qs.select_related('organization'):
            try:
                if callable(getattr(conn, provider_label_attr, None)):
                    provider_label = getattr(conn, provider_label_attr)()
                else:
                    provider_label = getattr(conn, provider_label_attr, category)
            except Exception:
                provider_label = category
            # Some integration types don't have a get_provider_type_display
            # (UniFi/M365/Omada/Grandstream are single-provider) — fall back
            # to a host string when available so the row still has a useful
            # secondary label.
            if not provider_label or provider_label == category:
                if host_attr:
                    provider_label = getattr(conn, host_attr, '') or category
            try:
                configure_url = configure_url_name and __reverse_safe(configure_url_name, conn.pk)
            except Exception:
                configure_url = None
            try:
                detail_url = detail_url_name and __reverse_safe(detail_url_name, conn.pk)
            except Exception:
                detail_url = None

            try:
                h_row = health_rows.get((ContentType.objects.get_for_model(type(conn)).pk, conn.pk))
            except Exception:
                h_row = None
            make_platform = None
            if platform_admin and conn.organization_id is not None:
                refusal = make_platform_refusal(conn)
                make_platform = {
                    'url': reverse('integrations:make_platform_owned', args=[type_key_for(conn), conn.pk]),
                    'refusal': refusal,
                }
            rows.append({
                'icon': icon,
                'category': category,
                'provider_label': provider_label,
                'name': conn.name,
                'conn': conn,
                'pk': conn.pk,
                'owner': conn.owner_label,
                'platform_owned': conn.organization_id is None,
                'make_platform': make_platform,
                'configure_url': configure_url,
                'detail_url': detail_url,
                'status': connection_status(conn, h_row),
                'health': health_for(conn, h_row) if h_row is not None else health_for(conn, False),
                'rem0te': _rem0te_summary(conn),
            })

    def scoped(model):
        return connection_queryset(request, model, 'read')

    _add(scoped(PSAConnection),
         icon='fas fa-ticket-alt', category='PSA',
         configure_url_name='integrations:integration_edit',
         detail_url_name='integrations:integration_detail')
    _add(scoped(RMMConnection),
         icon='fas fa-desktop', category='RMM',
         configure_url_name='integrations:rmm_edit',
         detail_url_name='integrations:rmm_detail')
    _add(scoped(UnifiConnection),
         icon='fas fa-network-wired', category='UniFi',
         configure_url_name='integrations:unifi_edit',
         detail_url_name='integrations:unifi_detail',
         provider_label_attr='host', host_attr='host')
    _add(scoped(M365Connection),
         icon='fab fa-microsoft', category='Microsoft 365',
         configure_url_name='integrations:m365_edit',
         detail_url_name='integrations:m365_detail',
         provider_label_attr='tenant_id')
    _add(scoped(OmadaConnection),
         icon='fas fa-network-wired', category='Omada',
         configure_url_name='integrations:omada_edit',
         detail_url_name='integrations:omada_detail',
         provider_label_attr='host', host_attr='host')
    _add(scoped(GrandstreamConnection),
         icon='fas fa-wifi', category='Grandstream',
         configure_url_name='integrations:grandstream_edit',
         detail_url_name='integrations:grandstream_detail',
         provider_label_attr='host', host_attr='host')
    try:
        _add(scoped(DistributorConnection),
             icon='fas fa-truck', category='Distributor',
             configure_url_name='integrations:distributor_edit')
    except Exception:
        pass
    try:
        _add(scoped(AccountingConnection),
             icon='fas fa-file-invoice-dollar', category='Accounting',
             configure_url_name='integrations:accounting_edit')
    except Exception:
        pass

    # Search filter — provider label OR name OR category.
    search_q = (request.GET.get('q') or '').strip()
    if search_q:
        needle = search_q.lower()
        rows = [
            r for r in rows
            if needle in (r['name'] or '').lower()
            or needle in (r['provider_label'] or '').lower()
            or needle in (r['category'] or '').lower()
            or needle in (r['owner'] or '').lower()
        ]

    # View mode — querystring is source of truth, JS layer mirrors to localStorage.
    view_mode = request.GET.get('view') or 'tile'
    if view_mode not in ('tile', 'list'):
        view_mode = 'tile'

    # Quick counters for the page header.
    counts = {'total': len(rows), 'broken': 0, 'working': 0, 'off': 0, 'unknown': 0}
    for r in rows:
        counts[r['status']['state']] = counts.get(r['status']['state'], 0) + 1

    # Platform-owned first, then by category and name.
    rows.sort(key=lambda r: (not r['platform_owned'], r['category'], r['name'].lower()))

    # Global view: platform staff may also open one customer to see only its
    # own connections.
    pick_orgs = []
    if global_view:
        from core.models import Organization
        from psa.visibility import is_msp_staff
        if request.user.is_superuser or is_msp_staff(request.user):
            # 51.91: only the customers this technician may select
            # (client scope plus access groups), as the customer switcher.
            from accounts.permission_utils import navigable_org_ids
            reach = None if request.user.is_superuser else navigable_org_ids(request.user)
            pick_qs = Organization.objects.filter(is_active=True)
            if reach is not None:
                pick_qs = pick_qs.filter(pk__in=reach)
            pick_orgs = list(pick_qs.order_by('name'))
        else:
            pick_orgs = [m.organization for m in request.user.memberships.filter(
                is_active=True, organization__is_active=True).select_related('organization')]

    return render(request, 'integrations/integration_list.html', {
        'rows': rows,
        'search_query': search_q,
        'view_mode': view_mode,
        'counts': counts,
        'no_organization': global_view,
        'platform_viewer': platform_viewer,
        'platform_admin': platform_admin,
        # Add buttons: a customer's own connection inside a customer, a
        # platform (or chosen customer's) connection in global view.
        'can_add': (not global_view) or platform_admin,
        'pick_orgs': pick_orgs,
        'platform_suppliers': [] if global_view else _platform_suppliers(request, org),
    })


def _platform_suppliers(request, org):
    """Platform-owned connections that supply this customer's mapped data,
    for the read-only note on a customer's Integrations page. Names are shown
    to MSP staff; a customer user sees only the kind of integration. No
    credential, setting or link to the connection is exposed."""
    from core.utils import descendant_org_ids
    from psa.visibility import is_msp_staff
    from .models import (AccountingCustomerLink, NetworkAssetLink, PSACompany, RMMDevice)
    ids = descendant_org_ids(org)
    found = []  # (category, connection name)
    try:
        for name in (RMMDevice.objects.filter(organization_id__in=ids, connection__organization__isnull=True,
                                              ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('RMM', name))
        for name in (PSACompany.objects.filter(organization_id__in=ids, connection__organization__isnull=True)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('PSA', name))
        network = (('unifi', UnifiConnection, 'UniFi'), ('omada', OmadaConnection, 'Omada'),
                   ('grandstream', GrandstreamConnection, 'Grandstream'))
        # Every network source's links in one query (was one per source).
        linked = {source: set() for source, _model, _label in network}
        for source, conn_id in (NetworkAssetLink.objects.filter(organization_id__in=ids, source__in=list(linked))
                                .values_list('source', 'connection_id')):
            linked[source].add(conn_id)
        for source, model, label in network:
            conn_ids = linked[source]
            for name in (model.objects.filter(pk__in=conn_ids, organization__isnull=True)
                         .values_list('name', flat=True)):
                found.append((label, name))
        for name in (AccountingCustomerLink.objects.filter(client_org_id__in=ids,
                                                           connection__organization__isnull=True)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('Accounting', name))
    except Exception:
        logger.debug('platform supplier note unavailable', exc_info=True)
        return []
    if is_msp_staff(request.user):
        return [{'category': c, 'name': n} for c, n in sorted(set(found))]
    return [{'category': c, 'name': ''} for c in sorted({c for c, _ in found})]


def __reverse_safe(url_name, pk):
    """Internal: reverse a URL name with `pk`, returning None if not registered."""
    from django.urls import reverse, NoReverseMatch
    try:
        return reverse(url_name, args=[pk])
    except NoReverseMatch:
        return None


def _encryption_error_message(request, e):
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


def _owner_choices_for(request, org):
    """Owner options on a create form: only in global view, where only
    platform administrators get this far."""
    return owner_choices(request.user) if org is None else None


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_create(request):
    """The old generic "Add PSA" URL. GET opens the PSA provider picker (or,
    with ?provider=, that provider's screen); a POST naming a provider_type is
    still handled as that provider's screen."""
    from .provider_catalog import PSA
    from .provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, PSA)
    spec = PSA.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported PSA provider.')
        return redirect('integrations:psa_new')
    return _psa_create(request, spec)


def _provider_picker(request, category, model):
    """A category's provider picker page for categories without a list page
    of their own (PSA, RMM): the connections this request may see, under
    their provider's tile."""
    rows = list(connection_queryset(request, model, 'read').order_by('name'))
    return render(request, 'integrations/provider_picker.html', {
        'category': category,
        'provider_tiles': category.tiles(rows),
    })


@login_required
@integration_access('admin')
def psa_new(request):
    """Add a PSA connection: pick the PSA, then its own screen."""
    from .provider_catalog import PSA
    return _provider_picker(request, PSA, PSAConnection)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def psa_provider_new(request, provider):
    """One PSA provider's own configuration screen (new connection)."""
    from .provider_catalog import PSA
    spec = PSA.get(provider)
    if spec is None:
        raise Http404('Unknown PSA provider')
    return _psa_create(request, spec)


def _psa_create(request, spec):
    """Create a PSA connection: inside a customer, that customer's own; in
    global view (platform administrators), platform-owned by default or one
    chosen customer's."""
    from .provider_catalog import PSA
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = PSAConnectionForm(request.POST, organization=org, owner_choices=choices, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                messages.success(request, f"Connection '{connection.name}' created successfully.")
                return redirect('integrations:integration_detail', pk=connection.pk)
            except EncryptionError as e:
                _encryption_error_message(request, e)
    else:
        form = PSAConnectionForm(organization=org, owner_choices=choices, provider_spec=spec)

    return render(request, 'integrations/integration_form.html', PSA.screen_context(
        spec, form=form, action='Create', item=None))


@login_required
@integration_access('read')
def integration_detail(request, pk):
    """View connection details."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'read')

    companies = PSACompany.objects.filter(connection=connection)[:10]
    tickets = PSATicket.objects.filter(connection=connection).order_by('-external_updated_at')[:10]

    return render(request, 'integrations/integration_detail.html', {
        'connection': connection,
        'companies': companies,
        'tickets': tickets,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_edit(request, pk):
    """Edit PSA connection."""
    from .provider_catalog import PSA
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')
    spec = PSA.for_connection(connection)

    if request.method == 'POST':
        form = PSAConnectionForm(request.POST, instance=connection, organization=org, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                         'integrations.PSAConnection')
                messages.success(request, f"Connection '{connection.name}' updated successfully.")
                return redirect('integrations:integration_detail', pk=connection.pk)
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
        form = PSAConnectionForm(instance=connection, organization=org, provider_spec=spec)

    return render(request, 'integrations/integration_form.html', PSA.screen_context(
        spec, form=form, connection=connection, item=connection, action='Edit'))


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_delete(request, pk):
    """Delete PSA connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"Connection '{name}' deleted successfully.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/integration_confirm_delete.html', {
        'connection': connection,
    })


@login_required
@integration_access('admin')
def integration_test(request, pk):
    """Test PSA connection with diagnostic information (AJAX)."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        try:
            provider = get_provider(connection)
            success = provider.test_connection()

            if success:
                # Get diagnostic data - try to fetch a small sample
                diagnostic_info = {
                    'connection_ok': True,
                    'provider': connection.get_provider_type_display(),
                    'base_url': connection.base_url,
                }

                # Try to get sample counts
                try:
                    if connection.sync_companies:
                        companies = provider.list_companies(page_size=1)
                        diagnostic_info['companies_available'] = len(companies) > 0
                        diagnostic_info['sample_company'] = companies[0]['name'] if companies else None

                    if connection.sync_contacts:
                        contacts = provider.list_contacts(page_size=1)
                        diagnostic_info['contacts_available'] = len(contacts) > 0

                    if connection.sync_tickets:
                        tickets = provider.list_tickets(page_size=1)
                        diagnostic_info['tickets_available'] = len(tickets) > 0
                except Exception as e:
                    diagnostic_info['fetch_warning'] = public_error(e, 'Could not fetch sample data')

                return JsonResponse({
                    'success': True,
                    'message': 'Connection successful! Data is accessible.',
                    'diagnostic': diagnostic_info
                })
            else:
                return JsonResponse({
                    'success': False,
                    'message': 'Connection test failed. Please check your credentials and Base URL.',
                    'diagnostic': {
                        'connection_ok': False,
                        'base_url': connection.base_url,
                        'suggestion': 'Verify API credentials and Base URL format'
                    }
                }, status=400)

        except Exception as e:
            error_msg = str(e)
            suggestions = []

            # Provide helpful suggestions based on error type
            if 'authentication' in error_msg.lower() or '401' in error_msg:
                suggestions.append('Check your API key or credentials')
            elif '404' in error_msg or 'not found' in error_msg.lower():
                suggestions.append('Verify Base URL is correct (should include your subdomain)')
            elif 'connection' in error_msg.lower() or 'timeout' in error_msg.lower():
                suggestions.append('Check network connectivity and firewall settings')

            return JsonResponse({
                'success': False,
                'message': public_error(e, 'Connection error'),
                'suggestions': suggestions
            }, status=500)

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
@integration_access('admin')
def integration_sync(request, pk):
    """Trigger manual sync (AJAX)."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        try:
            syncer = PSASync(connection)
            stats = syncer.sync_all()

            # Build detailed message
            sync_messages = []
            if stats.get('companies', {}).get('created', 0) > 0:
                sync_messages.append(f"{stats['companies']['created']} companies created")
            if stats.get('companies', {}).get('updated', 0) > 0:
                sync_messages.append(f"{stats['companies']['updated']} companies updated")
            if stats.get('contacts', {}).get('created', 0) + stats.get('contacts', {}).get('updated', 0) > 0:
                total_contacts = stats.get('contacts', {}).get('created', 0) + stats.get('contacts', {}).get('updated', 0)
                sync_messages.append(f"{total_contacts} contacts synced")
            if stats.get('tickets', {}).get('created', 0) + stats.get('tickets', {}).get('updated', 0) > 0:
                total_tickets = stats.get('tickets', {}).get('created', 0) + stats.get('tickets', {}).get('updated', 0)
                sync_messages.append(f"{total_tickets} tickets synced")
            if stats.get('organizations', {}).get('created', 0) > 0:
                sync_messages.append(f"{stats['organizations']['created']} organizations imported")

            message = 'Sync completed: ' + ', '.join(sync_messages) if sync_messages else 'Sync completed (no changes)'

            return JsonResponse({
                'success': True,
                'message': message,
                'stats': stats
            })

        except Exception as e:
            return JsonResponse({'success': False, 'message': public_error(e, 'Sync failed')}, status=500)

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
@psa_staff_only
def psa_companies(request):
    """List synced PSA companies."""
    org = get_request_organization(request)
    companies = PSACompany.objects.for_organization(org).select_related('connection')

    return render(request, 'integrations/psa_companies.html', {
        'companies': companies,
    })


@login_required
@psa_staff_only
def psa_tickets(request):
    """List synced PSA tickets."""
    org = get_request_organization(request)
    tickets = PSATicket.objects.for_organization(org).select_related('connection', 'company', 'contact')

    return render(request, 'integrations/psa_tickets.html', {
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_company_detail(request, pk):
    """View PSA company details."""
    org = get_request_organization(request)
    company = get_org_object_or_404(PSACompany, org, pk=pk)

    # Related rows of this customer only: a platform PSA's contacts and
    # tickets carry their own customer, which follows the company's mapping.
    from core.utils import descendant_org_ids
    ids = descendant_org_ids(org)
    contacts = company.contacts.filter(organization_id__in=ids)
    tickets = company.tickets.filter(organization_id__in=ids).order_by('-external_updated_at')[:20]

    return render(request, 'integrations/psa_company_detail.html', {
        'company': company,
        'contacts': contacts,
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_contacts(request):
    """List synced PSA contacts."""
    org = get_request_organization(request)
    contacts = PSAContact.objects.for_organization(org).select_related('connection', 'company')

    return render(request, 'integrations/psa_contacts.html', {
        'contacts': contacts,
    })


@login_required
@psa_staff_only
def psa_contact_detail(request, pk):
    """View PSA contact details."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(PSAContact, org, pk=pk)

    # Get related tickets (this customer's only)
    from core.utils import descendant_org_ids
    tickets = contact.tickets.filter(organization_id__in=descendant_org_ids(org)).order_by('-external_updated_at')[:20]

    return render(request, 'integrations/psa_contact_detail.html', {
        'contact': contact,
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_ticket_detail(request, pk):
    """View PSA ticket details."""
    org = get_request_organization(request)
    ticket = get_org_object_or_404(PSATicket, org, pk=pk)

    return render(request, 'integrations/psa_ticket_detail.html', {
        'ticket': ticket,
    })


# RMM Views
@login_required
@rmm_staff_only
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_create(request):
    """The old generic "Add RMM" URL. GET opens the RMM provider picker (or,
    with ?provider=, that provider's screen); a POST naming a provider_type is
    still handled as that provider's screen."""
    from .provider_catalog import RMM
    from .provider_screens import redirect_to_picker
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
    from .provider_catalog import RMM
    return _provider_picker(request, RMM, RMMConnection)


@login_required
@rmm_staff_only
@integration_access('admin')
@audited_change('integration_settings_change')
def rmm_provider_new(request, provider):
    """One RMM provider's own configuration screen (new connection)."""
    from .provider_catalog import RMM
    spec = RMM.get(provider)
    if spec is None:
        raise Http404('Unknown RMM provider')
    return _rmm_create(request, spec)


def _rmm_create(request, spec):
    """Create new RMM connection."""
    from .provider_catalog import RMM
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
    org = get_request_organization(request)
    connection = get_connection_or_404(request, RMMConnection, pk, 'read')

    # A connection (above all a platform one) syncs devices of many
    # customers: list and count only those this technician may see
    # (integrations.rmm_visibility), filtered before counting.
    from django.db.models import Count, Q
    from .rmm_visibility import scope_devices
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
    org = get_request_organization(request)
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
    org = get_request_organization(request)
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
    from .provider_catalog import RMM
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

    from .removal import explain_refusal, impact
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
    from .rmm_visibility import scope_devices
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
    from .rmm_visibility import ACTION_VIEW_ALERTS, scope_device_rows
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
    from .rmm_visibility import scope_device_rows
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


@login_required
@rmm_staff_only
def rmm_device_detail(request, pk):
    """Show details of a single RMM device."""
    org = get_request_organization(request)
    from core.utils import descendant_org_ids
    from .rmm_visibility import scope_devices
    device = get_object_or_404(
        scope_devices(RMMDevice.objects.all(), request.user, within=descendant_org_ids(org))
        .select_related('connection', 'linked_asset'), pk=pk)
    _refuse_blocked_device(request, device)

    # Get software for this device
    software = RMMSoftware.objects.filter(device=device).order_by('name')

    # Get recent alerts for this device
    alerts = RMMAlert.objects.filter(device=device).order_by('-triggered_at')[:10]

    from .rmm_association import summary
    return render(request, 'integrations/rmm_device_detail.html', {
        'device': device,
        'software': software,
        'alerts': alerts,
        'rmm_summaries': [summary(device)],
        'candidate_assets': _candidate_assets(device),
        'customer_assets': _customer_assets(device),
        'can_decide': _can_decide(request),
    })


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
    from .rmm_visibility import rmm_scope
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
    org = get_request_organization(request)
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
    from . import rmm_association as ra
    if not _can_decide(request):
        raise PermissionDenied
    org = get_request_organization(request)
    device = get_object_or_404(RMMDevice.objects.select_related('connection', 'organization'), pk=pk)
    # A device already placed with a customer is decided only by technicians
    # who may see that customer's devices (integrations.rmm_visibility).
    from .rmm_visibility import can_see_device, rmm_scope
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
    from .providers.rmm.console import validated_console_url
    if not is_msp_staff(request.user):
        raise PermissionDenied
    org = get_request_organization(request)
    from core.utils import descendant_org_ids
    from .rmm_visibility import scope_devices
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
    from .rmm_visibility import scope_devices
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

    from core.models import Organization

    # Get all devices with coordinates across all organizations
    # Every customer this technician may see, and only those: until this
    # release any MSP staff member got every customer's device locations.
    from .rmm_visibility import scope_devices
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


@login_required
@rmm_staff_only
@integration_access('write')
@require_POST
def rmm_trigger_sync(request, pk):
    """Manually trigger RMM sync for a connection."""
    org = get_request_organization(request)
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
    from core.models import Organization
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
            from .rmm_association import customer_identity, mapped_organization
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

            from .org_import import import_organization_from_rmm
            from .rmm_association import customer_identity, mapped_organization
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
@integration_access('admin')
def psa_organization_mapping(request, pk):
    """
    Map PSA companies to existing Clientst0r organizations.
    Allows pre-sync mapping to prevent duplicate organizations.
    """
    from core.models import Organization
    from integrations.models import ExternalObjectMap
    from django.db.models import Q

    from .psa_assignment import assign_company, mapping_targets
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')
    # Never another customer's organization for a customer's own connection.
    targets = mapping_targets(connection)

    if request.method == 'POST':
        # Process mappings
        from django.db import transaction
        mappings_created = 0
        mappings_updated = 0

        try:
            with transaction.atomic():
                for key, value in request.POST.items():
                    if key.startswith('mapping_'):
                        # Extract company ID from key (mapping_<company_id>)
                        company_id = key.replace('mapping_', '')
                        action = value

                        if action == 'ignore':
                            continue
                        elif action == 'create_new':
                            # Mark for org creation during next sync
                            continue
                        else:
                            # action is the organization ID to map to —
                            # one this connection may assign to.
                            try:
                                target_org = targets.get(pk=int(action))
                                company = PSACompany.objects.get(pk=company_id, connection=connection)
                                if connection.organization_id is None and company.organization_id != target_org.pk:
                                    # Platform PSA: the company, its contacts
                                    # and tickets go to the mapped customer.
                                    assign_company(company, target_org, request.user)

                                # Create or update ExternalObjectMap
                                from django.contrib.contenttypes.models import ContentType
                                ext_map, created = ExternalObjectMap.objects.update_or_create(
                                    connection_type=ContentType.objects.get_for_model(PSAConnection),
                                    connection_id=connection.pk,
                                    external_type='company',
                                    external_id=company.external_id,
                                    defaults={
                                        'organization': target_org,
                                        'local_type': 'organization',
                                        'local_id': target_org.id,
                                    }
                                )

                                if created:
                                    mappings_created += 1
                                else:
                                    mappings_updated += 1

                                logger.info(
                                    f"{'Created' if created else 'Updated'} mapping: "
                                    f"PSA company '{company.name}' -> Organization '{target_org.name}'"
                                )

                            except (ValueError, Organization.DoesNotExist, PSACompany.DoesNotExist) as e:
                                logger.warning(f"Error mapping company {company_id}: {e}")
                                continue

                if mappings_created > 0 or mappings_updated > 0:
                    messages.success(
                        request,
                        f"Organization mapping saved! Created {mappings_created} new mappings, "
                        f"updated {mappings_updated} existing mappings. Future syncs will respect these mappings."
                    )
                else:
                    messages.info(request, "No mappings were changed.")

                return redirect('integrations:psa_organization_mapping', pk=connection.pk)

        except Exception as e:
            messages.error(request, f"Error saving mappings: {str(e)}")
            logger.exception(f"Error in PSA organization mapping for {connection}")

    # GET request - show mapping form
    # Get all companies from this PSA connection
    companies = PSACompany.objects.filter(connection=connection).order_by('name')

    # Organizations this connection may map to (for dropdown)
    all_organizations = targets

    # Get existing mappings
    existing_mappings = {}
    from .org_import import _eom_filter
    for mapping in _eom_filter(connection, external_type='company', local_type='organization'):
        existing_mappings[mapping.external_id] = mapping.local_id

    # Build company list with mapping info
    company_mapping_data = []
    for company in companies:
        # Check if already mapped (a platform company's own customer is its mapping)
        mapped_org_id = existing_mappings.get(company.external_id)
        if connection.organization_id is None and company.organization_id:
            mapped_org_id = company.organization_id
        mapped_org = None
        if mapped_org_id:
            mapped_org = targets.filter(pk=mapped_org_id).first()

        # Try to find exact name match as suggestion
        suggested_org = None
        if not mapped_org:
            # Try exact match
            suggested_org = targets.filter(name__iexact=company.name).first()
            if not suggested_org:
                # Try with prefix removed
                if connection.org_name_prefix:
                    name_without_prefix = company.name.replace(connection.org_name_prefix, '', 1).strip()
                    suggested_org = targets.filter(name__iexact=name_without_prefix).first()

        company_mapping_data.append({
            'company': company,
            'mapped_org': mapped_org,
            'suggested_org': suggested_org,
        })

    return render(request, 'integrations/psa_organization_mapping.html', {
        'connection': connection,
        'company_mapping_data': company_mapping_data,
        'all_organizations': all_organizations,
    })


@login_required
@rmm_staff_only
@integration_access('admin')
def rmm_organization_mapping(request, pk):
    """
    Map RMM sites to existing Clientst0r organizations.
    Note: RMM uses name-based matching instead of ExternalObjectMap.
    """
    from core.models import Organization
    from django.db.models import Q

    org = get_request_organization(request)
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

# ============================================================================
# UniFi Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def unifi_create(request):
    """Create new UniFi connection."""
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = UnifiConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"UniFi connection '{connection.name}' created.")
            return redirect('integrations:unifi_detail', pk=connection.pk)
    else:
        form = UnifiConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/unifi_form.html', {'form': form, 'action': 'Create'})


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

    from .network_assets import resolve_unifi_sites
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

    if request.method == 'POST':
        form = UnifiConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.UnifiConnection')
            messages.success(request, f"UniFi connection '{connection.name}' updated.")
            return redirect('integrations:unifi_detail', pk=connection.pk)
    else:
        form = UnifiConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/unifi_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def unifi_delete(request, pk):
    """Delete UniFi connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, UnifiConnection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"UniFi connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/unifi_confirm_delete.html', {'connection': connection})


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


def _site_org_targets(request, connection):
    """Customer ids a controller's sites may be mapped to.

    A platform-owned controller maps to any active customer (only platform
    admins get here). A customer's own controller maps only within that
    customer (and its sub-customers), and a non-staff admin further only to
    customers they belong to — one customer's controller never feeds another.
    """
    from core.models import Organization
    from core.utils import descendant_org_ids
    active = set(Organization.objects.filter(is_active=True).values_list('id', flat=True))
    if connection.organization_id is None:
        return active
    allowed = active & set(descendant_org_ids(connection.organization_id))
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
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
    from .network_assets import resolve_unifi_sites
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


@login_required
@integration_access('admin')
@require_POST
def make_platform_owned_view(request, type_key, pk):
    """Global view → Integrations → "Make platform-owned" (platform admins only).

    Requires `confirm=yes` from the confirmation dialog. Everything the
    connection already assigned keeps its customer; see
    integrations.ownership.make_platform_owned."""
    from .ownership import connection_types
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
    from .network_assets import get_unifi_provider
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
        from .health import redact_for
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
                    f"<td class='small text-truncate' style='max-width:400px'>{html_lib.escape(b[:120])}</td></tr>"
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
        from . import health as _health
        from .network_assets import import_unifi_assets, record_unifi_import, summary_message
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
        from . import health as _health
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
    from .network_assets import (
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
    from .network_assets import build_unifi_placement_report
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
    from .network_assets import apply_unifi_corrections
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
    from .network_assets import import_devices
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
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = OmadaConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"Omada connection '{connection.name}' created.")
            return redirect('integrations:omada_detail', pk=connection.pk)
    else:
        form = OmadaConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/omada_form.html', {'form': form, 'action': 'Create'})


@login_required
@integration_access('read')
def omada_detail(request, pk):
    """View Omada connection details and cached data."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'read')
    data = connection.cached_data or {}

    sites = []
    for s in data.get('sites', []):
        devices = s.get('devices', [])
        sites.append({
            'name': s.get('name', ''),
            'devices': devices,
        })

    total_devices = sum(len(s['devices']) for s in sites)
    site_rows, site_customers = _site_mapping_context(request, connection)
    return render(request, 'integrations/omada_detail.html', {
        'connection': connection,
        'sites': sites,
        'total_devices': total_devices,
        'site_rows': site_rows,
        'site_customers': site_customers,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def omada_edit(request, pk):
    """Edit Omada connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')

    if request.method == 'POST':
        form = OmadaConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.OmadaConnection')
            messages.success(request, f"Omada connection '{connection.name}' updated.")
            return redirect('integrations:omada_detail', pk=connection.pk)
    else:
        form = OmadaConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/omada_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def omada_delete(request, pk):
    """Delete Omada connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"Omada connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/omada_confirm_delete.html', {'connection': connection})


@login_required
@integration_access('write')
@require_POST
def omada_test(request, pk):
    """Test Omada connection."""
    from integrations.providers.omada import OmadaProvider
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'write')
    creds = connection.get_credentials()
    provider = OmadaProvider(
        host=connection.host,
        username=creds.get('username', ''),
        password=creds.get('password', ''),
        verify_ssl=connection.verify_ssl,
    )
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"Connected: {result['message']}")
    else:
        from .health import redact_for
        messages.error(request, f"Connection failed: {redact_for(connection, result.get('error', 'Unknown error'))}")
    return redirect('integrations:omada_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def omada_sync(request, pk):
    """Sync Omada data and optionally import assets."""
    from django.utils import timezone
    from integrations.providers.omada import OmadaProvider

    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'write')
    creds = connection.get_credentials()
    provider = OmadaProvider(
        host=connection.host,
        username=creds.get('username', ''),
        password=creds.get('password', ''),
        verify_ssl=connection.verify_ssl,
    )
    from .network_assets import sync_flat_connection
    result = sync_flat_connection(connection, 'omada', provider, import_assets=connection.auto_sync_assets)
    if result['status'] == 'error':
        messages.error(request, f"Sync failed: {result['error']}")
    elif result['status'] == 'partial':
        messages.warning(request, f"Synced {result['site_count']} site(s); {result['failed']} device(s) failed to import.")
    else:
        messages.success(request, f"Synced {result['site_count']} site(s).")

    return redirect('integrations:omada_detail', pk=pk)


@login_required
@integration_access('admin')
def omada_import_assets(request, pk):
    """Import Omada devices into the asset registry."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, OmadaConnection, pk, 'admin')
    data = connection.cached_data or {}

    all_devices = []
    for site in data.get('sites', []):
        for d in site.get('devices', []):
            all_devices.append({
                'site_name': site.get('name', ''),
                'device': d,
            })

    if request.method == 'POST':
        from django.utils import timezone
        from .network_assets import import_flat_devices
        from . import health as _health
        result = import_flat_devices(connection, 'omada', data)
        connection.last_asset_sync_at = timezone.now()
        connection.save(update_fields=['last_asset_sync_at'])
        _health.record_sync(connection, 'omada', status=result['status'], created=result['created'],
                            updated=result['updated'], skipped=result['skipped'],
                            failed=result['failed'], issues=result['issues'])
        msg = (f"Import complete: {result['created']} created, {result['updated']} updated, "
               f"{result['skipped']} unchanged, {result['failed']} failed.")
        if result.get('skipped_sites'):
            msg += (f" {result['skipped_sites']} site(s) map to no customer and were left unassigned —"
                    " map them on this page.")
        (messages.warning if (result['failed'] or result.get('skipped_sites')) else messages.success)(request, msg)
        return redirect('integrations:omada_detail', pk=pk)

    return render(request, 'integrations/omada_import_assets.html', {
        'connection': connection,
        'all_devices': all_devices,
    })


# ============================================================================
# Grandstream Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_create(request):
    """Create new Grandstream connection."""
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = GrandstreamConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"Grandstream connection '{connection.name}' created.")
            return redirect('integrations:grandstream_detail', pk=connection.pk)
    else:
        form = GrandstreamConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/grandstream_form.html', {'form': form, 'action': 'Create'})


@login_required
@integration_access('read')
def grandstream_detail(request, pk):
    """View Grandstream connection details and cached data."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'read')
    data = connection.cached_data or {}

    sites = []
    for s in data.get('sites', []):
        devices = s.get('devices', [])
        sites.append({
            'name': s.get('name', ''),
            'devices': devices,
        })

    total_devices = sum(len(s['devices']) for s in sites)
    site_rows, site_customers = _site_mapping_context(request, connection)
    return render(request, 'integrations/grandstream_detail.html', {
        'connection': connection,
        'sites': sites,
        'total_devices': total_devices,
        'site_rows': site_rows,
        'site_customers': site_customers,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_edit(request, pk):
    """Edit Grandstream connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')

    if request.method == 'POST':
        form = GrandstreamConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.GrandstreamConnection')
            messages.success(request, f"Grandstream connection '{connection.name}' updated.")
            return redirect('integrations:grandstream_detail', pk=connection.pk)
    else:
        form = GrandstreamConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/grandstream_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def grandstream_delete(request, pk):
    """Delete Grandstream connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"Grandstream connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/grandstream_confirm_delete.html', {'connection': connection})


@login_required
@integration_access('write')
@require_POST
def grandstream_test(request, pk):
    """Test Grandstream connection."""
    from integrations.providers.grandstream import GrandstreamProvider
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'write')
    creds = connection.get_credentials()
    provider = GrandstreamProvider(
        host=connection.host,
        api_key=creds.get('api_key', ''),
        verify_ssl=connection.verify_ssl,
    )
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"Connected: {result['message']}")
    else:
        from .health import redact_for
        messages.error(request, f"Connection failed: {redact_for(connection, result.get('error', 'Unknown error'))}")
    return redirect('integrations:grandstream_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def grandstream_sync(request, pk):
    """Sync Grandstream data and optionally import assets."""
    from django.utils import timezone
    from integrations.providers.grandstream import GrandstreamProvider

    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'write')
    creds = connection.get_credentials()
    provider = GrandstreamProvider(
        host=connection.host,
        api_key=creds.get('api_key', ''),
        verify_ssl=connection.verify_ssl,
    )
    from .network_assets import sync_flat_connection
    result = sync_flat_connection(connection, 'grandstream', provider, import_assets=connection.auto_sync_assets)
    if result['status'] == 'error':
        messages.error(request, f"Sync failed: {result['error']}")
    elif result['status'] == 'partial':
        messages.warning(request, f"Synced {result['site_count']} network(s); {result['failed']} device(s) failed to import.")
    else:
        messages.success(request, f"Synced {result['site_count']} network(s).")

    return redirect('integrations:grandstream_detail', pk=pk)


@login_required
@integration_access('admin')
def grandstream_import_assets(request, pk):
    """Import Grandstream devices into the asset registry."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, GrandstreamConnection, pk, 'admin')
    data = connection.cached_data or {}

    all_devices = []
    for site in data.get('sites', []):
        for d in site.get('devices', []):
            all_devices.append({
                'site_name': site.get('name', ''),
                'device': d,
            })

    if request.method == 'POST':
        from django.utils import timezone
        from .network_assets import import_flat_devices
        from . import health as _health
        result = import_flat_devices(connection, 'grandstream', data)
        connection.last_asset_sync_at = timezone.now()
        connection.save(update_fields=['last_asset_sync_at'])
        _health.record_sync(connection, 'grandstream', status=result['status'], created=result['created'],
                            updated=result['updated'], skipped=result['skipped'],
                            failed=result['failed'], issues=result['issues'])
        msg = (f"Import complete: {result['created']} created, {result['updated']} updated, "
               f"{result['skipped']} unchanged, {result['failed']} failed.")
        if result.get('skipped_sites'):
            msg += (f" {result['skipped_sites']} site(s) map to no customer and were left unassigned —"
                    " map them on this page.")
        (messages.warning if (result['failed'] or result.get('skipped_sites')) else messages.success)(request, msg)
        return redirect('integrations:grandstream_detail', pk=pk)

    return render(request, 'integrations/grandstream_import_assets.html', {
        'connection': connection,
        'all_devices': all_devices,
    })


# ============================================================================
# M365 Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_create(request):
    """Create new M365 connection."""
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"M365 connection '{connection.name}' created.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/m365_form.html', {'form': form, 'action': 'Create'})


@login_required
@integration_access('read')
def m365_detail(request, pk):
    """View M365 connection details and cached data."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'read')
    data = connection.cached_data or {}
    raw_mailbox = data.get('mailbox_usage', [])
    first_mb = raw_mailbox[0] if raw_mailbox else {}
    mailbox_permission_error = bool(first_mb.get('permission_error') or first_mb.get('_permission_error'))
    mailbox_rows = [] if mailbox_permission_error else [
        r for r in raw_mailbox
        if not r.get('permission_error') and not r.get('_permission_error')
    ]
    onedrive_usage = data.get('onedrive_usage', [])
    return render(request, 'integrations/m365_detail.html', {
        'connection': connection,
        'users': data.get('users', []),
        'licenses': data.get('licenses', []),
        'teams': data.get('teams', []),
        'sharepoint_sites': data.get('sharepoint_sites', []),
        'roles': data.get('roles', []),
        'mailbox_rows': mailbox_rows,
        'mailbox_permission_error': mailbox_permission_error,
        'shared_mailboxes': data.get('shared_mailboxes', []),
        'onedrive_usage': onedrive_usage,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_edit(request, pk):
    """Edit M365 connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.M365Connection')
            messages.success(request, f"M365 connection '{connection.name}' updated.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/m365_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_delete(request, pk):
    """Delete M365 connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"M365 connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/m365_confirm_delete.html', {'connection': connection})


@login_required
@integration_access('write')
@require_POST
def m365_test(request, pk):
    """Test M365 connection."""
    from integrations.providers.m365 import M365Provider
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()
    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"\u2713 {result['message']}")
    else:
        from .health import redact_for
        messages.error(request, f"\u2717 {redact_for(connection, result['error'])}")
    return redirect('integrations:m365_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def m365_sync(request, pk):
    """Sync M365 data and regenerate documentation."""
    from integrations.providers.m365 import M365Provider
    from django.utils import timezone
    from django.utils.text import slugify
    from docs.models import Document
    import html as html_lib

    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()

    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    try:
        data = provider.sync()
        connection.cached_data = data
        connection.last_sync_at = timezone.now()
        connection.last_sync_status = 'ok'
        connection.last_error = ''

        now_utc = timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
        now_display = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')
        users = data.get('users', [])
        licenses = data.get('licenses', [])
        teams = data.get('teams', [])
        sites = data.get('sharepoint_sites', [])
        roles = data.get('roles', [])
        ca_policies = data.get('conditional_access_policies', [])
        secure_score = data.get('secure_score', {})
        devices = data.get('devices', [])
        sp_usage = data.get('sharepoint_usage', [])
        defender_alerts = data.get('defender_alerts', [])
        onedrive_usage = data.get('onedrive_usage', [])

        def _safe_section(fn, label):
            try:
                return fn()
            except Exception as exc:
                logger.error(f"M365 sync: error building {label} section: {exc}")
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-exclamation-triangle me-2"></i>Could not render <strong>{label}</strong> section: {html_lib.escape(str(exc))}</div>'

        def _build_users():
            user_rows = ''
            for u in users[:200]:
                name = html_lib.escape(u.get('displayName') or '\u2014')
                upn = html_lib.escape(u.get('userPrincipalName') or '\u2014')
                title = html_lib.escape(u.get('jobTitle') or '\u2014')
                dept = html_lib.escape(u.get('department') or '\u2014')
                user_rows += f'<tr><td>{name}</td><td>{upn}</td><td>{title}</td><td>{dept}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-users me-2"></i>Licensed Users ({len(users)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>UPN</th><th>Title</th><th>Department</th></tr></thead>
    <tbody>{user_rows or "<tr><td colspan='4' class='text-muted'>No users found.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_licenses():
            lic_rows = ''
            for lic in licenses:
                sku = html_lib.escape(lic.get('skuPartNumber') or '\u2014')
                consumed = lic.get('consumedUnits') or 0
                available = (lic.get('prepaidUnits') or {}).get('enabled') or 0
                lic_rows += f'<tr><td>{sku}</td><td>{consumed}</td><td>{available}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-key me-2"></i>Assigned Licenses ({len(licenses)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>License SKU</th><th>Assigned</th><th>Available</th></tr></thead>
    <tbody>{lic_rows or "<tr><td colspan='3' class='text-muted'>No licenses found.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_mailbox_usage():
            raw_mb = data.get('mailbox_usage', [])
            if raw_mb and raw_mb[0].get('permission_error'):
                perm = raw_mb[0].get('required', 'MailboxSettings.Read / Reports.Read.All')
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>Mailbox Usage</strong> — missing permission: <code>{html_lib.escape(perm)}</code>. Add this to your Azure AD app registration and grant admin consent.</div>'
            mb_rows = [r for r in raw_mb if not r.get('permission_error')]
            if not mb_rows:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-envelope me-2"></i>Mailbox Usage</div><div class="card-body"><p class="text-muted mb-0">No mailbox data returned. Ensure <code>Reports.Read.All</code> is granted and the M365 sync has run.</p></div></div>'
            # v3.17.489 / issue #133 — if any row is still anonymized
            # after the UPN-join de-anonymization in m365.sync(), show
            # a hint about the tenant admin setting that disables the
            # MS Graph privacy hashing entirely.
            anon_remaining = sum(1 for r in mb_rows if r.get('_anonymized'))
            anon_banner = ''
            if anon_remaining:
                anon_banner = (
                    f'<div class="alert alert-info small mb-3">'
                    f'<i class="fas fa-info-circle me-2"></i>'
                    f'<strong>{anon_remaining} of {len(mb_rows)} mailbox rows</strong> still '
                    f'show anonymized names (we couldn\'t match them to a user via UPN). '
                    f'To stop Microsoft Graph from anonymizing report data at all, '
                    f'a tenant admin can turn off "Concealed names" at: '
                    f'<a href="https://admin.microsoft.com/Adminportal/Home#/Settings/Services/:/Settings/L1/Reports" target="_blank" rel="noopener">'
                    f'M365 Admin Center → Settings → Org settings → Reports</a> → '
                    f'uncheck <em>"Display anonymous identifiers instead of names, '
                    f'group names, and sites in all reports"</em> → Save. Re-run the M365 sync after.'
                    f'</div>'
                )
            def _fmt_bytes(b):
                try:
                    b = int(b)
                    if b >= 1_073_741_824:
                        return f'{b/1_073_741_824:.1f} GB'
                    return f'{b/1_048_576:.1f} MB'
                except Exception:
                    return '\u2014'
            rows_html = ''
            for r in mb_rows[:500]:
                name = html_lib.escape(r.get('displayName') or '\u2014')
                upn = html_lib.escape(r.get('userPrincipalName') or '\u2014')
                rtype = html_lib.escape(r.get('recipientType') or '\u2014')
                storage = _fmt_bytes(r.get('storageUsedInBytes') or 0)
                items = r.get('itemCount') or 0
                last_active = html_lib.escape(r.get('lastActivityDate') or '\u2014')
                rows_html += f'<tr><td>{name}</td><td>{upn}</td><td>{rtype}</td><td>{storage}</td><td>{items}</td><td>{last_active}</td></tr>'
            return f'''{anon_banner}<div class="card mb-3">
  <div class="card-header"><i class="fas fa-envelope me-2"></i>Mailbox Usage ({len(mb_rows)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>UPN</th><th>Type</th><th>Storage Used</th><th>Items</th><th>Last Active</th></tr></thead>
    <tbody>{rows_html or "<tr><td colspan='6' class='text-muted'>No mailbox data.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_shared_mailboxes():
            shared_mbs = data.get('shared_mailboxes', [])
            if not shared_mbs:
                return ''
            smb_rows = ''
            for u in shared_mbs[:100]:
                sname = html_lib.escape(u.get('displayName') or '\u2014')
                mail = html_lib.escape(u.get('mail') or u.get('userPrincipalName') or '\u2014')
                smb_rows += f'<tr><td>{sname}</td><td>{mail}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-envelope me-2"></i>Shared Mailboxes ({len(shared_mbs)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>Address</th></tr></thead>
    <tbody>{smb_rows}</tbody>
  </table></div></div>'''

        def _build_teams():
            if not teams:
                return ''
            team_rows = ''
            for t in teams:
                tname = html_lib.escape(t.get('displayName') or '\u2014')
                vis = html_lib.escape(t.get('visibility') or 'Private')
                desc = html_lib.escape((t.get('description') or '')[:80])
                team_rows += f'<tr><td>{tname}</td><td>{vis}</td><td>{desc}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-comments me-2"></i>Microsoft Teams ({len(teams)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>Visibility</th><th>Description</th></tr></thead>
    <tbody>{team_rows}</tbody>
  </table></div></div>'''

        def _build_sharepoint():
            if not sites:
                return ''
            sp_rows = ''
            for s in sites[:50]:
                sname = html_lib.escape(s.get('displayName') or '\u2014')
                url = html_lib.escape(s.get('webUrl') or '')
                sp_rows += f'<tr><td>{sname}</td><td><a href="{url}" target="_blank">{url}</a></td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-globe me-2"></i>SharePoint Sites ({len(sites)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>URL</th></tr></thead>
    <tbody>{sp_rows}</tbody>
  </table></div></div>'''

        def _build_entra_devices():
            if not devices:
                return ''
            dev_rows = ''
            for d in devices[:200]:
                dname = html_lib.escape(d.get('displayName') or '\u2014')
                os_name = html_lib.escape(d.get('operatingSystem') or '\u2014')
                os_ver = html_lib.escape(d.get('operatingSystemVersion') or '')
                trust = html_lib.escape(d.get('trustType') or '\u2014')
                compliant = '\u2705' if d.get('isCompliant') else ('\u274c' if d.get('isManaged') else '\u2014')
                dev_rows += f'<tr><td>{dname}</td><td>{os_name} {os_ver}</td><td>{trust}</td><td>{compliant}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-laptop me-2"></i>Entra ID Devices ({len(devices)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Device</th><th>OS</th><th>Join Type</th><th>Compliant</th></tr></thead>
    <tbody>{dev_rows}</tbody>
  </table></div></div>'''

        def _build_roles():
            if not roles:
                return ''
            role_rows = ''
            for r in roles:
                rname = html_lib.escape(r.get('displayName') or '\u2014')
                members = r.get('members') or []
                member_names = ', '.join(html_lib.escape(m.get('displayName') or '') for m in members[:5])
                if len(members) > 5:
                    member_names += f' +{len(members)-5} more'
                role_rows += f'<tr><td>{rname}</td><td>{len(members)}</td><td>{member_names}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-alt me-2"></i>Entra ID Roles ({len(roles)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Role</th><th>Members</th><th>Assigned To</th></tr></thead>
    <tbody>{role_rows}</tbody>
  </table></div></div>'''

        def _build_ca_policies():
            ca_rows = ''
            for p in ca_policies:
                if not isinstance(p, dict):
                    continue
                pname = html_lib.escape(p.get('displayName') or '\u2014')
                state = str(p.get('state') or 'unknown')
                badge = {'enabled': 'bg-success', 'disabled': 'bg-secondary', 'enabledForReportingButNotEnforced': 'bg-warning text-dark'}.get(state, 'bg-secondary')
                state_label = html_lib.escape(state.replace('enabledForReportingButNotEnforced', 'Report-only'))
                modified = (p.get('modifiedDateTime') or p.get('createdDateTime') or '')[:10]
                ca_rows += f'<tr><td>{pname}</td><td><span class="badge {badge}">{state_label}</span></td><td>{modified}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-lock me-2"></i>Conditional Access Policies ({len(ca_policies)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Policy</th><th>State</th><th>Modified</th></tr></thead>
    <tbody>{ca_rows or "<tr><td colspan='3' class='text-muted'>No CA policies (may need Policy.Read.All permission).</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_secure_score():
            if not secure_score:
                return ''
            current = float(secure_score.get('currentScore') or 0)
            maximum = float(secure_score.get('maxScore') or 0)
            pct = float(secure_score.get('percentageScore') or (round(current / maximum * 100, 1) if maximum else 0))
            score_date = (secure_score.get('createdDateTime') or '')[:10]
            bar_colour = 'bg-danger' if pct < 40 else ('bg-warning' if pct < 70 else 'bg-success')
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-alt me-2"></i>Microsoft Secure Score</div>
  <div class="card-body">
    <div class="d-flex align-items-center mb-2">
      <span class="display-6 fw-bold me-3">{current:.0f}</span>
      <span class="text-muted">/ {maximum:.0f} points &nbsp;({pct:.1f}%)</span>
      <span class="ms-auto text-muted small">as of {score_date}</span>
    </div>
    <div class="progress" style="height:12px">
      <div class="progress-bar {bar_colour}" style="width:{min(pct,100):.1f}%"></div>
    </div>
  </div>
</div>'''

        def _build_sp_usage():
            if not sp_usage:
                return ''
            if sp_usage[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>SharePoint Storage Usage</strong> — missing permission: <code>{sp_usage[0].get("required")}</code>. Add this to your Azure AD app registration.</div>'
            if sp_usage[0].get('no_sites'):
                return '<div class="alert alert-info mb-3"><i class="fas fa-info-circle me-2"></i><strong>SharePoint Storage</strong> — no sites returned by the Graph API. Ensure admin consent has been granted for <code>Sites.Read.All</code> and that your tenant has SharePoint Online enabled.</div>'
            sp_rows = ''
            for s in sp_usage[:100]:
                sname = html_lib.escape(s.get('siteUrl') or s.get('siteName') or s.get('displayName') or '\u2014')
                owner = html_lib.escape(s.get('ownerDisplayName') or s.get('ownerPrincipalName') or '\u2014')
                used_bytes = s.get('storageUsedInBytes') or s.get('storageUsedInMB', 0)
                alloc_bytes = s.get('storageAllocatedInBytes') or s.get('storageAllocatedInMB', 0)
                # Handle MB vs bytes — report API returns bytes
                if used_bytes > 1_000_000:
                    used_gb = round(used_bytes / 1_073_741_824, 2)
                    alloc_gb = round(alloc_bytes / 1_073_741_824, 2) if alloc_bytes else 0
                else:
                    used_gb = round(used_bytes / 1024, 2)
                    alloc_gb = round(alloc_bytes / 1024, 2) if alloc_bytes else 0
                pct = round(used_gb / alloc_gb * 100, 1) if alloc_gb else 0
                bar = f'<div class="progress" style="height:6px;min-width:60px"><div class="progress-bar {"bg-danger" if pct>85 else "bg-warning" if pct>60 else "bg-success"}" style="width:{min(pct,100):.1f}%"></div></div>'
                sp_rows += f'<tr><td class="small">{sname}</td><td class="small">{owner}</td><td class="small">{used_gb:.2f} GB</td><td class="small">{alloc_gb:.2f} GB</td><td>{bar} {pct:.1f}%</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-chart-pie me-2"></i>SharePoint Storage Usage ({len(sp_usage)} sites)</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Site</th><th>Owner</th><th>Used</th><th>Quota</th><th>Usage</th></tr></thead>
    <tbody>{sp_rows}</tbody>
  </table></div></div>'''

        def _build_onedrive_usage():
            if not onedrive_usage:
                return ''
            if onedrive_usage[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>OneDrive Storage</strong> — missing permission: <code>{onedrive_usage[0].get("required")}</code>. Add <code>Reports.Read.All</code> to your Azure AD app registration.</div>'
            od_rows = ''
            for u in onedrive_usage[:200]:
                uname = html_lib.escape(u.get('displayName') or u.get('userPrincipalName') or '—')
                upn = html_lib.escape(u.get('userPrincipalName') or '—')
                used_bytes = u.get('storageUsedInBytes') or 0
                alloc_bytes = u.get('storageAllocatedInBytes') or 0
                file_count = u.get('fileCount') or 0
                last_act = html_lib.escape(u.get('lastActivityDate') or '—')
                used_gb = round(used_bytes / 1_073_741_824, 2) if used_bytes > 1_000_000 else round(used_bytes / 1024, 2)
                alloc_gb = round(alloc_bytes / 1_073_741_824, 2) if alloc_bytes > 1_000_000 else round(alloc_bytes / 1024, 2)
                pct = round(used_gb / alloc_gb * 100, 1) if alloc_gb else 0
                bar = f'<div class="progress" style="height:6px;min-width:60px"><div class="progress-bar {"bg-danger" if pct>85 else "bg-warning" if pct>60 else "bg-success"}" style="width:{min(pct,100):.1f}%"></div></div>'
                od_rows += f'<tr><td class="small">{uname}</td><td class="small text-muted">{upn}</td><td class="small">{used_gb:.2f} GB</td><td class="small">{alloc_gb:.2f} GB</td><td>{bar} {pct:.1f}%</td><td class="small">{file_count:,}</td><td class="small">{last_act}</td></tr>'
            if not od_rows:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-cloud me-2"></i>OneDrive Storage</div><div class="card-body"><p class="text-muted mb-0">No OneDrive activity found in the last 30 days.</p></div></div>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-cloud me-2"></i>OneDrive Storage ({len(onedrive_usage)} users)</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>User</th><th>Used</th><th>Quota</th><th>Usage</th><th>Files</th><th>Last Activity</th></tr></thead>
    <tbody>{od_rows}</tbody>
  </table></div></div>'''

        def _build_defender():
            if not defender_alerts:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts</div><div class="card-body"><p class="text-muted mb-0"><i class="fas fa-check-circle text-success me-1"></i>No active Defender alerts found.</p></div></div>'
            if defender_alerts[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>Defender Alerts</strong> — missing permission: <code>{defender_alerts[0].get("required")}</code>. Add <code>SecurityAlert.Read.All</code> to your Azure AD app registration (Application permission) and grant admin consent. <span class="text-muted">If you have already added it and granted consent, re-run the sync — a token issued before consent won\'t carry the new permission.</span></div>'
            if defender_alerts[0].get('unavailable'):
                # Issue #143: permission is fine, but the tenant isn't onboarded/
                # licensed for Microsoft Defender. Show a neutral note, not a
                # scary "you're missing a permission" warning.
                reason = html_lib.escape(defender_alerts[0].get('reason') or '')
                return f'<div class="card mb-3"><div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts</div><div class="card-body"><p class="text-muted mb-1"><i class="fas fa-circle-info me-1"></i>Defender alerts are unavailable for this tenant. This does not affect the rest of the M365 sync.</p><p class="small text-muted mb-0">{reason}</p></div></div>'
            sev_badge = {'high': 'bg-danger', 'medium': 'bg-warning text-dark', 'low': 'bg-info text-dark', 'informational': 'bg-secondary'}
            da_rows = ''
            for a in defender_alerts[:50]:
                title = html_lib.escape(a.get('title') or '\u2014')
                sev = (a.get('severity') or 'informational').lower()
                status = html_lib.escape(a.get('status') or '—')
                source = html_lib.escape(a.get('serviceSource') or a.get('category') or '—')
                # Format timestamp: Graph API returns UTC ISO 8601; render as local time via JS
                raw_ts = a.get('createdDateTime') or ''
                created = f'<span class="local-time" data-utc="{html_lib.escape(raw_ts)}">{raw_ts[:16].replace("T", " ")} UTC</span>' if raw_ts else '—'
                # Username: assignedTo or first entry in userStates
                assigned = a.get('assignedTo') or ''
                if not assigned:
                    user_states = a.get('userStates') or []
                    if user_states and isinstance(user_states, list):
                        assigned = (user_states[0].get('userPrincipalName') or
                                    user_states[0].get('accountName') or '')
                user_cell = html_lib.escape(assigned) if assigned else '<span class="text-muted">—</span>'
                badge = sev_badge.get(sev, 'bg-secondary')
                da_rows += f'<tr><td>{title}</td><td><span class="badge {badge}">{sev}</span></td><td>{status}</td><td>{source}</td><td>{user_cell}</td><td>{created}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts ({len(defender_alerts)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Alert</th><th>Severity</th><th>Status</th><th>Source</th><th>User</th><th>Date</th></tr></thead>
    <tbody>{da_rows}</tbody>
  </table></div></div>'''

        score_section    = _safe_section(_build_secure_score,     'Secure Score')
        users_section    = _safe_section(_build_users,            'Users')
        licenses_section = _safe_section(_build_licenses,         'Licenses')
        mailbox_section  = _safe_section(_build_mailbox_usage,    'Mailbox Usage')
        smb_section      = _safe_section(_build_shared_mailboxes, 'Shared Mailboxes')
        teams_section    = _safe_section(_build_teams,            'Teams')
        sp_section       = _safe_section(_build_sharepoint,       'SharePoint')
        devices_section  = _safe_section(_build_entra_devices,    'Entra Devices')
        roles_section    = _safe_section(_build_roles,            'Roles')
        ca_section       = _safe_section(_build_ca_policies,      'Conditional Access')
        sp_usage_section    = _safe_section(_build_sp_usage,         'SharePoint Usage')
        onedrive_section    = _safe_section(_build_onedrive_usage,  'OneDrive Usage')
        defender_section    = _safe_section(_build_defender,         'Defender Alerts')

        m365_synced_by = request.user.get_full_name() or request.user.username if request.user.is_authenticated else ''
        m365_synced_by_html = f' by <strong>{html_lib.escape(m365_synced_by)}</strong>' if m365_synced_by else ''
        content = f'''<div class="container-fluid p-0">
<div class="alert alert-secondary d-flex justify-content-between align-items-center mb-3">
  <span><i class="fas fa-info-circle me-2"></i>Auto-generated from Microsoft 365 \u2014 last updated <span class="local-time" data-utc="{now_utc}">{now_display}</span>{m365_synced_by_html}</span>
  <span class="badge bg-primary">Tenant: {html_lib.escape(connection.tenant_id[:8])}...</span>
</div>
{score_section}
{defender_section}
{users_section}
{licenses_section}
{mailbox_section}
{smb_section}
{teams_section}
{sp_section}
{sp_usage_section}
{onedrive_section}
{devices_section}
{roles_section}
{ca_section}
</div>'''

        doc_title = f'{connection.name} \u2014 M365 Tenant Documentation'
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
            base_slug = slugify(f'{connection.name}-m365-tenant')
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
        from customer360.infra_sync import after_m365_sync  # 116.14 Entra tenant, never raises
        after_m365_sync(connection)
        extras = []
        if ca_policies:
            extras.append(f"{len(ca_policies)} CA policies")
        if secure_score:
            extras.append(f"secure score {secure_score.get('currentScore', 0):.0f}/{secure_score.get('maxScore', 0):.0f}")
        extra_str = (', ' + ', '.join(extras)) if extras else ''
        from . import health as _health
        _health.record_sync(connection, 'm365', status=_health.STATUS_SUCCESS,
                            updated=len(users) + len(licenses) + len(teams))
        messages.success(request, f"\u2713 M365 sync complete. {len(users)} users, {len(licenses)} licenses, {len(teams)} teams{extra_str}.")
    except Exception as e:
        from . import health as _health
        err = _health.redact_for(connection, e)
        _health.record_sync(connection, 'm365', status=_health.STATUS_ERROR, error=err)
        messages.error(request, f"Sync failed: {err}")

    return redirect('integrations:m365_detail', pk=pk)


# ---------------------------------------------------------------------------
# Distributors (Workstream 8)
# ---------------------------------------------------------------------------

@login_required
@user_passes_test(can_manage_platform)
def distributor_list(request):
    from .models import DistributorConnection
    from .provider_catalog import DISTRIBUTORS
    rows = list(DistributorConnection.objects.select_related('organization').order_by('name'))
    return render(request, 'integrations/distributor_list.html', {
        'connections': rows,
        'category': DISTRIBUTORS,
        'provider_tiles': DISTRIBUTORS.tiles(rows),
    })


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_create(request):
    """The old generic "Add" URL: GET opens the provider picker (or the
    ?provider= screen); a POST naming a provider_type is still handled as that
    provider's screen."""
    from .provider_catalog import DISTRIBUTORS
    from .provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, DISTRIBUTORS)
    spec = DISTRIBUTORS.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported distributor provider.')
        return redirect('integrations:distributor_list')
    return _distributor_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_provider_new(request, provider):
    """One distributor's own configuration screen (new connection)."""
    from .provider_catalog import DISTRIBUTORS
    spec = DISTRIBUTORS.get(provider)
    if spec is None:
        raise Http404('Unknown distributor')
    return _distributor_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_edit(request, pk):
    return _distributor_form(request, pk=pk)


def _distributor_form(request, pk, spec=None):
    """The configuration screen of one distributor. The provider comes from
    the URL (new) or the stored connection (edit); only the fields that
    provider uses are read and saved."""
    from .models import DistributorConnection
    from core.models import Organization
    from .provider_catalog import DISTRIBUTORS

    item = get_object_or_404(DistributorConnection, pk=pk) if pk else None
    if item is not None:
        spec = DISTRIBUTORS.for_connection(item)
    provider_type = spec.key

    def _stored():
        if item is None:
            return {}
        creds = item.get_credentials() or {}
        out = {k: bool(creds.get(k)) for k in ('client_id', 'client_secret', 'customer_number')}
        out['webhook_secret'] = bool(item.encrypted_webhook_secret)
        return out

    def _render(**extra):
        creds = (item.get_credentials() or {}) if item is not None and item.pk else {}
        return render(request, 'integrations/distributor_form.html', DISTRIBUTORS.screen_context(
            spec, item=item, has_secret=_stored() if item is not None and item.pk else {},
            country=creds.get('country', ''),
            organizations=Organization.objects.filter(is_active=True).order_by('name'), **extra))

    if request.method == 'POST':
        post = request.POST
        org_id = post.get('organization') or ''
        name = (post.get('name') or '').strip()
        base_url = (post.get('base_url') or '').strip()
        client_id = (post.get('client_id') or '').strip()
        client_secret = (post.get('client_secret') or '').strip()
        customer_number = (post.get('customer_number') or '').strip()
        country = (post.get('country') or '').strip().upper()
        webhook_secret = (post.get('webhook_secret') or '').strip()
        is_active = post.get('is_active') == 'on'
        sync_enabled = post.get('sync_enabled') == 'on'

        missing = DISTRIBUTORS.missing_required(spec, post, creating=item is None, stored=_stored())
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)
        if spec.uses('country') and country and not (len(country) == 2 and country.isalpha()):
            messages.error(request, 'Country code: use the two-letter code (for example US).')
            return redirect_to_current_path(request)
        # 51.149: stored credentials are only sent to the address they were
        # saved for; a new address needs the client secret entered again.
        moved = {}
        if item is not None and spec.uses('base_url'):
            moved = destination_changes({'base_url': item.base_url}, {'base_url': base_url})
            stored_creds = item.get_credentials() or {}
            if secrets_to_reenter(moved, {'client_secret': client_secret},
                                  {'client_secret': bool(stored_creds.get('client_secret'))}):
                messages.error(request, f'Client secret: {REENTER_MESSAGE}')
                return redirect_to_current_path(request)

        # Blank owner = platform-owned (data is assigned by mapping). Moving
        # an existing connection between a customer and the platform goes
        # through "Make platform-owned", which keeps assigned data in place.
        org = None
        if org_id:
            try:
                org = Organization.objects.get(pk=org_id, is_active=True)
            except (Organization.DoesNotExist, ValueError):
                messages.error(request, 'Pick a valid owner.')
                return redirect_to_current_path(request)
        if item is not None and (item.organization_id is None) != (org is None):
            messages.error(request, 'To move this connection to or from the platform, use "Make platform-owned" '
                                    'on the Integrations page in global view.')
            return redirect_to_current_path(request)

        if item is None:
            item = DistributorConnection(organization=org, provider_type=provider_type, name=name)
        else:
            item.organization = org
            item.name = name
        if spec.uses('base_url'):
            item.base_url = base_url
        item.is_active = is_active
        item.sync_enabled = sync_enabled

        # Only update credentials if provided. Empty strings keep existing.
        creds = item.get_credentials() or {}
        if client_id:
            creds['client_id'] = client_id
        if client_secret:
            creds['client_secret'] = client_secret
        if customer_number and spec.uses('customer_number'):
            creds['customer_number'] = customer_number
        if spec.uses('country'):
            if country:
                creds['country'] = country
            else:
                creds.pop('country', None)
        if creds:
            item.set_credentials(creds)

        if webhook_secret and spec.uses('webhook_secret'):
            item.set_webhook_secret(webhook_secret)

        # The URL token is stored hashed, so it can only be shown when it is
        # minted: on create, or when the admin asks for a new one.
        if post.get('regenerate_webhook_token') == 'on':
            item.issue_webhook_token()

        item.save()
        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=org,
            object_type='integrations.DistributorConnection', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} distributor connection {item.name} ({provider_type})',
            path=request.path,
        )
        audit_destination_change(request, item, moved, 'integrations.DistributorConnection', organization=org)
        issued = getattr(item, 'issued_webhook_token', None)
        if issued:
            # Render instead of redirecting so the new URL is shown exactly
            # once and never round-trips through the session store.
            messages.success(request, f'Saved "{item.name}". Copy the webhook URL now — it is not shown again.')
            return _render(issued_webhook_token=issued)
        messages.success(request, f'Saved "{item.name}".')
        return redirect('integrations:distributor_list')

    return _render()


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_delete(request, pk):
    from .models import DistributorConnection
    item = get_object_or_404(DistributorConnection, pk=pk)
    if request.method == 'POST':
        name = item.name
        item.delete()
        messages.success(request, f'Deleted "{name}".')
        return redirect('integrations:distributor_list')
    return render(request, 'integrations/distributor_confirm_delete.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
def distributor_test(request, pk):
    from .models import DistributorConnection
    from .providers.distributors import get_distributor_provider
    item = get_object_or_404(DistributorConnection, pk=pk)
    provider = get_distributor_provider(item)
    if provider is None:
        return JsonResponse({'ok': False, 'error': 'No provider for this type'})
    try:
        ok = provider.test_connection()
    except Exception as e:
        return JsonResponse({'ok': False, 'error': public_error(e, 'Connection test failed')})
    return JsonResponse({'ok': bool(ok)})


@login_required
@user_passes_test(can_manage_platform)
def distributor_pricing(request, pk):
    """Ad-hoc price lookup form. POST: sku, qty → JSON."""
    from .models import DistributorConnection
    from .providers.distributors import get_distributor_provider
    item = get_object_or_404(DistributorConnection, pk=pk)
    provider = get_distributor_provider(item)
    if request.method == 'POST':
        sku = (request.POST.get('sku') or '').strip()
        try:
            qty = int(request.POST.get('qty') or '1')
        except ValueError:
            qty = 1
        if not provider or not sku:
            return JsonResponse({'error': 'Missing sku or unsupported provider'})
        try:
            return JsonResponse(provider.get_pricing(sku, qty=qty))
        except Exception as e:
            return JsonResponse({'error': public_error(e, 'Price lookup failed')})
    return render(request, 'integrations/distributor_pricing.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
def distributor_stock_check(request):
    """
    Phase 13 v10 (v3.17.272): query live stock for a SKU across ALL
    active DistributorConnection rows in one shot. Each adapter
    already implements `check_stock(sku)`; this view fans out, captures
    timing, and renders a comparison table so a buyer can pick the
    cheapest in-stock distributor for the same part.
    """
    from .models import DistributorConnection
    from .providers.distributors import get_distributor_provider
    import time as _time

    sku = (request.GET.get('sku') or '').strip()
    results = []

    if sku:
        connections = (DistributorConnection.objects
                       .filter(is_active=True)
                       .order_by('name'))
        for conn in connections:
            provider = get_distributor_provider(conn)
            if provider is None:
                results.append({
                    'connection': conn,
                    'ok': False,
                    'error': 'no provider for this type',
                    'qty': None, 'unit_price': None, 'elapsed_ms': 0,
                })
                continue
            t0 = _time.monotonic()
            try:
                stock = provider.check_stock(sku)
                pricing = {}
                try:
                    pricing = provider.get_pricing(sku, qty=1) or {}
                except Exception:
                    pricing = {}
                elapsed_ms = int((_time.monotonic() - t0) * 1000)
                if 'error' in stock:
                    results.append({
                        'connection': conn,
                        'ok': False,
                        'error': stock.get('error'),
                        'qty': None, 'unit_price': None,
                        'elapsed_ms': elapsed_ms,
                    })
                else:
                    results.append({
                        'connection': conn,
                        'ok': True,
                        'qty': stock.get('total_qty'),
                        'unit_price': pricing.get('unit_price'),
                        'currency': pricing.get('currency') or 'USD',
                        'elapsed_ms': elapsed_ms,
                        'error': '',
                    })
            except Exception as exc:
                results.append({
                    'connection': conn,
                    'ok': False,
                    'error': str(exc)[:300],
                    'qty': None, 'unit_price': None,
                    'elapsed_ms': int((_time.monotonic() - t0) * 1000),
                })

    return render(request, 'integrations/distributor_stock_check.html', {
        'sku': sku,
        'results': results,
        'has_query': bool(sku),
    })


@csrf_exempt
@require_http_methods(['POST'])
def distributor_webhook(request, token):
    """
    Public webhook receiver. Path token + per-connection HMAC signature
    are verified inside the provider's `handle_webhook`.

    v3.17.715 (roadmap 81.5): a missing or invalid signature is refused (401)
    and not stored; the signature is checked over the whole body (up to
    1 MB, 413 above); a repeated delivery is acknowledged but not stored
    again. Accepted events land in DistributorWebhookEvent.
    """
    from .models import DistributorConnection, DistributorWebhookEvent
    from .providers.distributors import get_distributor_provider
    # Only the token's HMAC is stored.
    conn = DistributorConnection.lookup_by_webhook_token(token, is_active=True)
    if conn is None:
        return JsonResponse({'ok': False, 'error': 'unknown token'}, status=404)
    from api_access import webhook_guard as _wg
    try:
        raw_body = _wg.read_body(request, 1024 * 1024)
    except _wg.Refused as exc:
        return exc.response()
    headers = {k: v for k, v in request.headers.items()}
    headers_summary = {k: v[:200] for k, v in headers.items()
                       if k.lower() in ('content-type', 'x-ingram-signature',
                                         'x-event-type', 'user-agent')}

    provider = get_distributor_provider(conn)
    parsed = {'event_type': '', 'signature_valid': False, 'parsed': {}}
    error = ''
    if provider is None:
        error = 'no provider for connection'
    else:
        try:
            parsed = provider.handle_webhook(headers=headers, raw_body=raw_body)
        except Exception as e:
            error = str(e)[:500]

    if not parsed.get('signature_valid'):
        import logging
        logging.getLogger(__name__).warning(
            'Distributor webhook refused for connection %s: missing or invalid signature', conn.pk)
        return JsonResponse({'ok': False, 'error': 'invalid signature'}, status=401)
    receiver = f'distributor:{conn.pk}'
    if not _wg.claim(receiver, raw_body, False):
        return _wg.duplicate_response()

    DistributorWebhookEvent.objects.create(
        connection=conn,
        event_type=parsed.get('event_type') or '',
        signature_valid=bool(parsed.get('signature_valid')),
        body_truncated=raw_body.decode('utf-8', errors='replace')[:64 * 1024],
        headers_summary=headers_summary,
        processed=not error,
        process_error=error,
    )
    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# Accounting connections (Workstream 5 — billing)
# ---------------------------------------------------------------------------

import secrets as _secrets


@login_required
@user_passes_test(can_manage_platform)
def accounting_list(request):
    from .provider_catalog import ACCOUNTING
    from .models import AccountingAuditLog, InvoicePushAttempt
    rows = list(AccountingConnection.objects.select_related('organization').order_by('name'))
    return render(request, 'integrations/accounting_list.html', {
        'connections': rows,
        'has_removed_history': (AccountingAuditLog.objects.filter(connection__isnull=True).exists()
                                or InvoicePushAttempt.objects.filter(connection__isnull=True).exists()),
        'category': ACCOUNTING,
        'provider_tiles': ACCOUNTING.tiles(rows),
    })


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_create(request):
    """The old generic "Add" URL. GET opens the provider picker (or, with
    ?provider=, that provider's screen); a POST naming a provider_type is
    still accepted and handled as that provider's screen."""
    from .provider_catalog import ACCOUNTING
    from .provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, ACCOUNTING)
    spec = ACCOUNTING.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported accounting provider.')
        return redirect('integrations:accounting_list')
    return _accounting_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_provider_new(request, provider):
    """One accounting provider's own configuration screen (new connection)."""
    from .provider_catalog import ACCOUNTING
    spec = ACCOUNTING.get(provider)
    if spec is None:
        raise Http404('Unknown accounting provider')
    return _accounting_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_edit(request, pk):
    return _accounting_form(request, pk=pk)


def _parse_item_mappings(text):
    """'GL code = provider item id' per line -> ([(code, item_id)], errors)."""
    rows, errors, seen = [], [], set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            errors.append(f'line {n}: expected "GL code = item id"')
            continue
        code, item_id = (p.strip() for p in line.split('=', 1))
        if not code or not item_id or len(code) > 40 or len(item_id) > 120:
            errors.append(f'line {n}: GL code and item id are both required')
            continue
        if code in seen:
            errors.append(f'line {n}: GL code {code} listed twice')
            continue
        seen.add(code)
        rows.append((code, item_id))
    return rows, errors


def _save_item_mappings(connection, rows):
    from .models import AccountingItemMapping
    wanted = dict(rows)
    AccountingItemMapping.objects.filter(connection=connection).exclude(
        gl_account_code__in=list(wanted)).delete()
    for code, item_id in wanted.items():
        AccountingItemMapping.objects.update_or_create(
            connection=connection, gl_account_code=code,
            defaults={'provider_item_id': item_id})


def _accounting_form(request, pk, spec=None):
    """The configuration screen of one accounting provider.

    The provider comes from the URL (new) or the stored connection (edit),
    never from the posted form, and only the fields that provider uses are
    read and saved: a field that is not on its screen keeps its value.
    """
    from core.models import Organization
    from .provider_catalog import ACCOUNTING

    item = get_object_or_404(AccountingConnection, pk=pk) if pk else None
    if item is not None:
        spec = ACCOUNTING.for_connection(item)
    provider_type = spec.key

    if request.method == 'POST':
        post = request.POST
        org_id = post.get('organization') or ''
        name = (post.get('name') or '').strip()
        client_id = (post.get('client_id') or '').strip()
        client_secret = (post.get('client_secret') or '').strip()
        is_active = post.get('is_active') == 'on'
        sync_enabled = post.get('sync_enabled') == 'on'

        stored = (item.get_credentials() or {}) if item is not None else {}
        missing = ACCOUNTING.missing_required(spec, post, creating=item is None,
                                              stored={k: bool(stored.get(k)) for k in spec.secrets})
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)

        # Blank owner = platform-owned (data is assigned by mapping). Moving
        # an existing connection between a customer and the platform goes
        # through "Make platform-owned", which keeps assigned data in place.
        org = None
        if org_id:
            try:
                org = Organization.objects.get(pk=org_id, is_active=True)
            except (Organization.DoesNotExist, ValueError):
                messages.error(request, 'Pick a valid owner.')
                return redirect_to_current_path(request)
        if item is not None and (item.organization_id is None) != (org is None):
            messages.error(request, 'To move this connection to or from the platform, use "Make platform-owned" '
                                    'on the Integrations page in global view.')
            return redirect_to_current_path(request)

        if item is None:
            item = AccountingConnection(organization=org, provider_type=provider_type, name=name)
        else:
            item.organization = org
            item.name = name
        item.is_active = is_active
        item.sync_enabled = sync_enabled
        if spec.uses('default_tax_rate'):
            try:
                item.default_tax_rate = post.get('default_tax_rate') or 0
            except (TypeError, ValueError):
                item.default_tax_rate = 0
        # Posting targets (71.2 / 71.3 / 71.6). These were posted by the form
        # but, through a merge slip, read by the distributor form instead.
        if spec.uses('default_item_id'):
            item.default_item_id = (post.get('default_item_id') or '').strip()[:120]
        if spec.uses('payment_account_code'):
            item.payment_account_code = (post.get('payment_account_code') or '').strip()[:40]
        mapping_lines = None
        if spec.uses('item_mappings'):
            mapping_lines, mapping_errors = _parse_item_mappings(post.get('item_mappings') or '')
            if mapping_errors:
                messages.error(request, 'Item mappings not saved: ' + '; '.join(mapping_errors))
                return redirect_to_current_path(request)

        creds = item.get_credentials() or {}
        if client_id:
            creds['client_id'] = client_id
        if client_secret:
            creds['client_secret'] = client_secret
        # 71.7: the provider's webhook verifier token / webhooks key. Kept
        # encrypted with the other credentials; blank keeps the stored one.
        if spec.uses('webhook_key'):
            webhook_key = (post.get('webhook_key') or '').strip()
            if webhook_key:
                creds['webhook_key'] = webhook_key[:200]
            if post.get('clear_webhook_key') == 'on':
                creds.pop('webhook_key', None)
        item.set_credentials(creds)
        item.save()
        if mapping_lines is not None:
            _save_item_mappings(item, mapping_lines)

        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=org,
            object_type='integrations.AccountingConnection', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} accounting connection {item.name} ({spec.label})',
            path=request.path,
        )
        if spec.auth == 'oauth2':
            messages.success(request, f'Saved "{item.name}". Click Connect to start the OAuth flow.')
        else:
            messages.success(request, f'Saved "{item.name}".')
        return redirect('integrations:accounting_list')

    mappings_text = ''
    if item is not None and spec.uses('item_mappings'):
        mappings_text = '\n'.join(
            f'{m.gl_account_code} = {m.provider_item_id}'
            for m in item.item_mappings.all())
    webhook_url = ''
    has_webhook_key = False
    if item is not None and spec.uses('webhook_key') and item.provider_type in ('quickbooks_online', 'xero'):
        webhook_url = request.build_absolute_uri(
            reverse('integrations:accounting_webhook', args=[item.provider_type, item.pk]))
        has_webhook_key = bool((item.get_credentials() or {}).get('webhook_key'))
    stored = (item.get_credentials() or {}) if item is not None else {}
    return render(request, 'integrations/accounting_form.html', ACCOUNTING.screen_context(
        spec,
        item=item,
        webhook_url=webhook_url,
        has_webhook_key=has_webhook_key,
        has_secret={k: bool(stored.get(k)) for k in spec.secrets},
        item_mappings_text=mappings_text,
        organizations=Organization.objects.filter(is_active=True).order_by('name'),
        redirect_uri=(request.build_absolute_uri(reverse('integrations:accounting_oauth_callback'))
                      if spec.auth == 'oauth2' else ''),
    ))


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_delete(request, pk):
    item = get_object_or_404(AccountingConnection, pk=pk)
    if request.method == 'POST':
        name = item.name
        item.delete()
        messages.success(request, f'Deleted "{name}".')
        return redirect('integrations:accounting_list')
    return render(request, 'integrations/accounting_confirm_delete.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_sync_now(request, pk):
    """Phase 44.3 (v3.17.531): run the sync on demand.

    The RMM and PSA connection pages have had a sync action for releases; the
    accounting page never did, so the only way to pull anything was a shell.
    """
    from django.core.management import call_command
    from io import StringIO

    item = get_object_or_404(AccountingConnection, pk=pk)
    if not (item.is_active and item.sync_enabled):
        messages.error(
            request,
            f'"{item.name}" is inactive or has sync disabled — enable it first.')
        return redirect('integrations:accounting_list')

    out, err = StringIO(), StringIO()
    try:
        call_command('accounting_sync', connection=item.pk,
                     stdout=out, stderr=err, verbosity=1)
    except Exception as exc:
        messages.error(request, f'Sync failed: {exc}')
        return redirect('integrations:accounting_list')

    item.refresh_from_db()
    if item.last_sync_status == 'ok':
        messages.success(request, f'Sync finished. {out.getvalue().strip()[:400]}')
    elif item.last_sync_status == 'attention':
        messages.warning(
            request, f'Sync finished; needs attention: {item.last_error[:600]}')
    else:
        messages.warning(
            request,
            f'Sync finished with errors: {item.last_error[:400] or err.getvalue()[:400]}')
    return redirect('integrations:accounting_list')


@login_required
@user_passes_test(can_manage_platform)
def accounting_customers(request, pk):
    """Phase 44.1 (v3.17.531): the customer mapping, now that it is queryable.

    Before this the organization -> provider-customer map was a dict inside the
    connection's encrypted credentials, so there was nothing to show. It is now
    a table, and an operator can see which clients are linked, which are not,
    and pull in customers that already exist provider-side.
    """
    from .models import AccountingCustomerLink
    from core.models import Organization

    item = get_object_or_404(AccountingConnection, pk=pk)
    links = AccountingCustomerLink.objects.filter(
        connection=item).select_related('client_org').order_by('display_name')
    linked_ids = set(links.values_list('client_org_id', flat=True))

    return render(request, 'integrations/accounting_customers.html', {
        'item': item,
        'links': links,
        # Clients with no mapping yet — the gap an operator actually wants to see.
        'unlinked': Organization.objects.filter(
            is_active=True).exclude(pk__in=linked_ids).order_by('name')[:200],
    })


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_pull_customers(request, pk):
    """Import provider customers and link them to organizations by name."""
    from integrations.providers.accounting import get_accounting_provider

    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('integrations:accounting_customers', pk=pk)

    try:
        result = provider.pull_customers()
    except Exception as exc:
        messages.error(request, f'Pull failed: {exc}')
        return redirect('integrations:accounting_customers', pk=pk)

    if not result.get('success'):
        messages.error(request, f"Pull failed: {result.get('error', 'unknown')}")
        return redirect('integrations:accounting_customers', pk=pk)

    unmatched = result.get('unmatched') or []
    messages.success(
        request,
        f"Linked {result.get('linked', 0)} customer(s); "
        f"{result.get('already_linked', 0)} already linked.")
    if unmatched:
        # Named rather than counted: the operator has to decide what each one is,
        # and a bare number gives them nothing to act on.
        shown = ', '.join(unmatched[:10])
        more = f' (+{len(unmatched) - 10} more)' if len(unmatched) > 10 else ''
        messages.warning(
            request,
            f'No matching client for: {shown}{more}. '
            f'Rename the client here to match, or ignore.')
    return redirect('integrations:accounting_customers', pk=pk)


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_push_customer(request, pk, org_pk):
    """Create or update one client in the accounting system."""
    from integrations.providers.accounting import get_accounting_provider
    from core.models import Organization

    item = get_object_or_404(AccountingConnection, pk=pk)
    client_org = get_object_or_404(Organization, pk=org_pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('integrations:accounting_customers', pk=pk)

    try:
        result = provider.push_customer(client_org)
    except Exception as exc:
        messages.error(request, f'Push failed: {exc}')
        return redirect('integrations:accounting_customers', pk=pk)

    if result.get('success'):
        verb = 'Created' if result.get('created') else 'Updated'
        messages.success(request, f'{verb} {client_org.name} '
                                  f"(id {result.get('customer_id')}).")
    else:
        messages.error(request, f"Push failed: {result.get('error', 'unknown')}")
    return redirect('integrations:accounting_customers', pk=pk)


@login_required
@user_passes_test(can_manage_platform)
def accounting_audit_log(request, pk):
    """Phase 27 v2 (v3.17.260): show every recorded interaction with a
    given accounting connection. Supports a simple `?ok=fail|ok` filter
    plus pagination via Django Paginator (50/page)."""
    from .models import AccountingAuditLog
    from django.core.paginator import Paginator

    item = get_object_or_404(AccountingConnection, pk=pk)
    qs = AccountingAuditLog.objects.filter(connection=item).order_by('-created_at')
    ok_filter = request.GET.get('ok') or ''
    if ok_filter == 'ok':
        qs = qs.filter(success=True)
    elif ok_filter == 'fail':
        qs = qs.filter(success=False)

    paginator = Paginator(qs, 50)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'integrations/accounting_audit_log.html', {
        'item': item,
        'page_obj': page_obj,
        'ok_filter': ok_filter,
        'total': qs.count(),
    })


@login_required
@user_passes_test(can_manage_platform)
def accounting_removed_history(request):
    """Roadmap 117.78: the audit log and invoice push attempts of accounting
    connections that were deleted. They are billing and audit history and are
    kept, with the connection's name and provider; read-only."""
    from django.core.paginator import Paginator

    from .models import AccountingAuditLog, InvoicePushAttempt
    logs = AccountingAuditLog.objects.filter(connection__isnull=True).order_by('-created_at')
    attempts = (InvoicePushAttempt.objects.filter(connection__isnull=True)
                .select_related('invoice').order_by('-requested_at'))
    return render(request, 'integrations/accounting_removed_history.html', {
        'page_obj': Paginator(logs, 50).get_page(request.GET.get('page')),
        'log_total': logs.count(),
        'attempts': attempts[:200],
        'attempt_total': attempts.count(),
    })


@login_required
@user_passes_test(can_manage_platform)
def accounting_test(request, pk):
    from .providers.accounting import get_accounting_provider
    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        return JsonResponse({'ok': False, 'error': 'No provider for this type'})
    try:
        ok = provider.test_connection()
    except Exception as e:
        return JsonResponse({'ok': False, 'error': public_error(e, 'Connection test failed')})
    return JsonResponse({'ok': bool(ok)})


@login_required
@user_passes_test(can_manage_platform)
def accounting_connect(request, pk):
    """Initiate OAuth — redirect the user to the provider's authorize URL."""
    from .providers.accounting import get_accounting_provider
    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Unknown provider.')
        return redirect('integrations:accounting_list')

    # Generate + persist a CSRF state token.
    state = _secrets.token_urlsafe(32)
    request.session[f'oauth_state_{item.pk}'] = state
    redirect_uri = request.build_absolute_uri(
        '/integrations/accounting/oauth/callback/'
    )
    request.session['oauth_pending_pk'] = item.pk
    try:
        url = provider.build_authorize_url(state=state, redirect_uri=redirect_uri)
    except Exception as exc:
        messages.error(request, f'OAuth setup failed: {exc}')
        return redirect('integrations:accounting_edit', pk=item.pk)
    from django.shortcuts import redirect as _redirect
    return _redirect(url)


@login_required
def accounting_oauth_callback(request):
    """Receive the OAuth callback from QuickBooks Online / Xero / etc."""
    from .providers.accounting import get_accounting_provider
    if not can_manage_platform(request.user):
        raise PermissionDenied()
    pk = request.session.get('oauth_pending_pk')
    if not pk:
        messages.error(request, 'No pending OAuth flow.')
        return redirect('integrations:accounting_list')
    item = get_object_or_404(AccountingConnection, pk=pk)
    expected_state = request.session.get(f'oauth_state_{pk}', '')
    state = request.GET.get('state', '')
    if not expected_state or expected_state != state:
        messages.error(request, 'OAuth state mismatch — abort.')
        return redirect('integrations:accounting_list')

    code = request.GET.get('code') or ''
    realm_id = request.GET.get('realmId') or ''  # QBO-specific param
    if not code:
        messages.error(request, f'OAuth callback missing code: {request.GET.get("error", "")}')
        return redirect('integrations:accounting_edit', pk=item.pk)

    provider = get_accounting_provider(item)
    redirect_uri = request.build_absolute_uri('/integrations/accounting/oauth/callback/')
    try:
        provider.handle_callback(code=code, redirect_uri=redirect_uri, realm_id=realm_id or None)
    except Exception as exc:
        messages.error(request, f'OAuth completion failed: {exc}')
        return redirect('integrations:accounting_edit', pk=item.pk)

    # Clean up session keys
    for k in [f'oauth_state_{pk}', 'oauth_pending_pk']:
        request.session.pop(k, None)

    messages.success(request, f'Connected to {item.get_provider_type_display()}.')
    return redirect('integrations:accounting_list')


# ---------------------------------------------------------------------------
# 73.5 — Warranty connections: the single warranty credential store
# ---------------------------------------------------------------------------

def _warranty_staff(user):
    # Platform warranty-provider settings: platform administrators (117.44:
    # superusers, or MSP technicians whose global role grants
    # integrations_configure; not the Django admin-site flag).
    return can_manage_platform(user)


WARRANTY_FIELDS = {
    'dell': ('client_id', 'client_secret', 'api_key'),
    'hp': ('client_id', 'client_secret'),
    'lenovo': ('client_id',),
    'hpe': (),
    'manual': (),
}


def _audit_warranty(request, conn, description):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=conn.organization,
                 object_type='integrations.WarrantyConnection', object_id=conn.pk, object_repr=conn.name[:200],
                 description=description, path=request.path)


@login_required
@user_passes_test(_warranty_staff)
def warranty_list(request):
    from .models import WarrantyConnection
    from .provider_catalog import WARRANTY
    if request.method == 'POST':
        # The old inline "Add" form; still accepted, handled as the posted
        # vendor's screen.
        return _warranty_save(request, None)
    rows = list(WarrantyConnection.objects.select_related('organization').order_by('provider_type', 'name'))
    return render(request, 'integrations/warranty_list.html', {
        'connections': rows,
        'category': WARRANTY,
        'provider_tiles': WARRANTY.tiles(rows),
    })


@login_required
@user_passes_test(_warranty_staff)
@audited_change('integration_settings_change')
def warranty_provider_new(request, provider):
    """One warranty vendor's own configuration screen (new connection)."""
    from core.models import Organization
    from .provider_catalog import WARRANTY
    spec = WARRANTY.get(provider)
    if spec is None:
        raise Http404('Unknown warranty vendor')
    if request.method == 'POST':
        return _warranty_save(request, None, spec=spec)
    return render(request, 'integrations/warranty_form.html', WARRANTY.screen_context(
        spec, conn=None, item=None, fields=WARRANTY_FIELDS.get(spec.key, ()), stored=[],
        organizations=Organization.objects.filter(is_active=True).order_by('name')))


@login_required
@user_passes_test(_warranty_staff)
@audited_change('integration_settings_change')
def warranty_edit(request, pk):
    from .models import WarrantyConnection
    from .provider_catalog import WARRANTY
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    if request.method == 'POST':
        return _warranty_save(request, conn)
    return render(request, 'integrations/warranty_form.html', WARRANTY.screen_context(
        WARRANTY.for_connection(conn), conn=conn, item=conn,
        fields=WARRANTY_FIELDS.get(conn.provider_type, ()),
        stored=sorted(k for k, v in conn.get_credentials().items() if v)))


def _warranty_save(request, conn, spec=None):
    from core.models import Organization
    from .models import WarrantyConnection
    from .provider_catalog import WARRANTY
    created = conn is None
    if created:
        # The provider comes from the vendor's screen URL; the old inline
        # form (POST to the list) still names it in provider_type.
        if spec is None:
            spec = WARRANTY.get(request.POST.get('provider_type') or '')
        if spec is None or spec.key not in dict(WarrantyConnection.PROVIDER_TYPES):
            messages.error(request, 'Choose a vendor.')
            return redirect('integrations:warranty_list')
        provider = spec.key
        missing = WARRANTY.missing_required(spec, request.POST, creating=True)
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)
        org = None
        org_id = (request.POST.get('organization') or '').strip()
        if org_id:
            org = Organization.objects.filter(pk=org_id if org_id.isdigit() else 0, is_active=True).first()
            if org is None:
                messages.error(request, 'Pick a valid owner.')
                return redirect('integrations:warranty_list')
        conn = WarrantyConnection(provider_type=provider, organization=org)
    name = (request.POST.get('name') or '').strip()[:200]
    if not name:
        messages.error(request, 'A name is required.')
        if created:
            return redirect('integrations:warranty_list')
        return redirect_to_current_path(request)
    conn.name = name
    conn.is_active = request.POST.get('is_active') == 'on' if not created else True
    creds = conn.get_credentials() if not created else {}
    for field in WARRANTY_FIELDS.get(conn.provider_type, ()):
        value = (request.POST.get(field) or '').strip()
        if value:   # blank keeps the stored value
            creds[field] = value
        if request.POST.get(f'clear_{field}') == 'on':
            creds.pop(field, None)
    conn.set_credentials(creds)
    try:
        conn.save()
    except IntegrityError:
        messages.error(request, 'A connection with that name already exists for this owner.')
        return redirect('integrations:warranty_list')
    _audit_warranty(request, conn, f'{"Created" if created else "Updated"} warranty connection {conn.name} '
                                   f'({conn.get_provider_type_display()}); credential fields set: '
                                   f'{", ".join(sorted(k for k, v in creds.items() if v)) or "none"}')
    messages.success(request, f'Saved "{conn.name}".')
    return redirect('integrations:warranty_list')


@login_required
@user_passes_test(_warranty_staff)
@require_POST
@audited_change('integration_settings_change')
def warranty_delete(request, pk):
    from .models import WarrantyConnection
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    _audit_warranty(request, conn, f'Deleted warranty connection {conn.name}')
    conn.delete()
    messages.success(request, 'Warranty connection deleted. Warranty dates already on assets are kept.')
    return redirect('integrations:warranty_list')


@login_required
@user_passes_test(_warranty_staff)
@require_POST
def warranty_test(request, pk):
    """Look up one serial number with this connection (nothing is saved to
    an asset)."""
    from .models import WarrantyConnection
    from .warranty_lookup import lookup_serial
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    serial = (request.POST.get('serial') or '').strip()[:100]
    if not serial:
        messages.error(request, 'Enter a serial number to test with.')
        return redirect('integrations:warranty_list')
    res = lookup_serial(conn, serial)
    if res.get('success'):
        messages.success(request, f'{conn.name}: {serial} — {res.get("service_level") or "found"}, '
                                  f'expires {res.get("expires_on") or "unknown"}.')
    else:
        messages.error(request, f'{conn.name}: {res.get("error")}')
    return redirect('integrations:warranty_list')


# Phase 71.7 / 71.8 / 71.10 — accounting webhooks, sync queue, integrity
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(['POST'])
def accounting_webhook(request, provider_type, pk):
    """QuickBooks Online / Xero webhook receiver (no sign-in).

    The provider's HMAC-SHA256 signature over the whole body is the only
    credential; an unknown connection, a connection with no webhook key and a
    bad signature all answer 401 with an empty body (Xero's intent-to-receive
    check requires exactly that), and nothing is stored. A verified delivery
    answers 200 at once; the refresh it asks for runs in the queue worker.
    """
    from api_access import webhook_guard as _wg
    from .services import accounting_webhooks as hooks
    try:
        raw_body = _wg.read_body(request, 1024 * 1024)
    except _wg.Refused as exc:
        return HttpResponse(status=exc.status)
    conn = AccountingConnection.objects.filter(
        pk=pk, provider_type=provider_type, is_active=True).first()
    if conn is None or not hooks.verify(conn, request.headers, raw_body):
        logger.warning('Accounting webhook refused for %s connection %s: unknown connection '
                       'or invalid signature', provider_type, pk)
        return HttpResponse(status=401)
    receiver = f'accounting:{conn.pk}'
    if not _wg.claim(receiver, raw_body, False):
        return HttpResponse(status=200)       # redelivery: acknowledged, not reprocessed
    try:
        hooks.handle(conn, raw_body)
    except ValueError:
        _wg.release(receiver, raw_body)
        return HttpResponse(status=400)
    except Exception:
        _wg.release(receiver, raw_body)
        logger.exception('Accounting webhook processing failed for connection %s', conn.pk)
        return HttpResponse(status=500)
    return HttpResponse(status=200)


def _require_accounting_staff(request):
    """Platform administrators (can_manage_platform) — the same people the
    accounting connection pages are for (117.44). Customer users never."""
    if not can_manage_platform(request.user):
        raise PermissionDenied('Accounting sync is available to MSP staff only.')


_QUEUE_FILTERS = {
    'open': ('queued', 'running', 'retry'),
    'review': ('dead',),
    'done': ('succeeded', 'cancelled', 'resolved'),
}


@login_required
def accounting_queue(request):
    """71.8 / 71.10: the accounting outbox — what is waiting, retrying or needs
    review — plus the duplicate-detection report. Reads only local tables."""
    _require_accounting_staff(request)
    from django.core.paginator import Paginator
    from .models import AccountingSyncJob, AccountingWebhookEvent
    from .services.accounting_queue import integrity_report

    jobs = AccountingSyncJob.objects.select_related('connection', 'invoice', 'payment')
    state = request.GET.get('state') or 'open'
    if state in _QUEUE_FILTERS:
        jobs = jobs.filter(state__in=_QUEUE_FILTERS[state])
    else:
        state = 'all'
    connection = None
    conn_id = request.GET.get('connection') or ''
    if conn_id.isdigit():
        connection = AccountingConnection.objects.filter(pk=int(conn_id)).first()
        if connection is not None:
            jobs = jobs.filter(connection=connection)
    kind = request.GET.get('kind') or ''
    if kind in dict(AccountingSyncJob.KINDS):
        jobs = jobs.filter(kind=kind)
    else:
        kind = ''
    page = Paginator(jobs.order_by('-created_at', '-pk'), 50).get_page(request.GET.get('page'))
    counts = {k: AccountingSyncJob.objects.filter(state__in=v).count()
              for k, v in _QUEUE_FILTERS.items()}
    return render(request, 'integrations/accounting_queue.html', {
        'page_obj': page,
        'state': state,
        'kind': kind,
        'kinds': AccountingSyncJob.KINDS,
        'connection': connection,
        'connections': AccountingConnection.objects.order_by('name'),
        'counts': counts,
        'report': integrity_report(connection),
        'webhook_events': AccountingWebhookEvent.objects.select_related('connection')[:10],
    })


def _queue_redirect(request):
    from core.safe_redirect import safe_next
    return redirect(safe_next(request, request.POST.get('next') or '',
                              reverse('integrations:accounting_queue')))


@login_required
@require_POST
def warranty_check_asset(request, asset_id):
    """'Check warranty now' on the asset page. Needs assets_edit for the
    asset's customer; other customers' assets are 404."""
    from accounts.permission_utils import user_has_org_perm
    from assets.models import Asset
    from .warranty_lookup import lookup_asset
    asset = get_object_or_404(Asset.objects.select_related('organization'), pk=asset_id)
    if not user_has_org_perm(request.user, asset.organization_id, 'assets_view'):
        raise Http404
    if not user_has_org_perm(request.user, asset.organization_id, 'assets_edit'):
        raise PermissionDenied
    out = lookup_asset(asset)
    level = {'updated': messages.success, 'error': messages.error}.get(out['state'], messages.info)
    level(request, f'Warranty: {out["message"]}')
    return redirect('assets:asset_detail', pk=asset.pk)


@login_required
@require_POST
def accounting_queue_process(request):
    """Run due jobs now (the scheduler does this every five minutes)."""
    _require_accounting_staff(request)
    from .services.accounting_queue import enqueue_pending_payment_posts, process_due
    queued = enqueue_pending_payment_posts()
    counts = process_due(limit=25)
    messages.info(request, f'Queued {queued} payment post(s); ran {counts["run"]} job(s): '
                           f'{counts.get("succeeded", 0)} succeeded, {counts.get("retry", 0)} '
                           f'waiting to retry, {counts.get("dead", 0)} need review.')
    return _queue_redirect(request)


@login_required
@require_POST
def accounting_job_action(request, pk, action):
    """Retry now / cancel / mark resolved on one job (audited)."""
    _require_accounting_staff(request)
    from audit.models import AuditLog
    from .models import AccountingSyncJob
    from .services.accounting_queue import close_job, retry_job, run_job

    job = get_object_or_404(AccountingSyncJob, pk=pk)
    note = (request.POST.get('note') or '').strip()[:500]
    if action == 'retry':
        ok = retry_job(job, user=request.user)
        if ok:
            ran = run_job(job, force=True)
            job = ran or job
            job.refresh_from_db()
            messages.info(request, f'Job #{job.pk}: {job.get_state_display()}'
                                   + (f' — {job.last_error[:300]}' if job.last_error else ''))
        else:
            messages.error(request, f'Job #{job.pk} is {job.get_state_display().lower()}; '
                                    f'it cannot be retried.')
    elif action in ('cancel', 'resolve'):
        if action == 'resolve' and not note:
            messages.error(request, 'Say what was done by hand before marking it resolved.')
            return _queue_redirect(request)
        target = AccountingSyncJob.STATE_CANCELLED if action == 'cancel' else AccountingSyncJob.STATE_RESOLVED
        ok = close_job(job, target, user=request.user, note=note)
        if ok:
            messages.success(request, f'Job #{job.pk} {job.get_state_display().lower()}.')
        else:
            messages.error(request, f'Job #{job.pk} is {job.get_state_display().lower()}; '
                                    f'nothing changed.')
    else:
        raise Http404()
    if ok:
        AuditLog.log(
            user=request.user, action='update', organization=job.organization,
            object_type='integrations.AccountingSyncJob', object_id=job.pk,
            object_repr=f'{job.get_kind_display()} #{job.pk}',
            description=f'Accounting sync job #{job.pk} ({job.kind}): {action}'
                        + (f' — {note}' if note else ''),
            path=request.path,
        )
    return _queue_redirect(request)
