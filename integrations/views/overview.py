"""The integrations list page.

integrations.views.overview: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.urls import reverse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from core.middleware import get_request_organization
from ..models import (
    PSAConnection, RMMConnection, UnifiConnection, M365Connection, OmadaConnection, GrandstreamConnection,
    DistributorConnection, AccountingConnection,
)
from ..status import connection_status
from ..ownership import can_manage_platform, can_view_platform, connection_queryset
from .common import __reverse_safe, _platform_suppliers, _rem0te_summary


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
    from ..health import health_for
    from ..models import IntegrationSyncHealth
    from ..ownership import make_platform_refusal, type_key_for
    health_rows = {}
    try:
        from ..health import SUBSYSTEM_KINDS
        health_qs = IntegrationSyncHealth.objects.exclude(kind__in=SUBSYSTEM_KINDS)
        if org is not None:
            health_qs = health_qs.filter(organization=org)
        elif not platform_viewer:
            # 51.91: a narrowed technician's customers only (platform_scope).
            from ..ownership import platform_scope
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

    # 59.14: each card shows its integration's latest recorded run, or the unverified label.
    from .. import validation as _vr
    _runs = _vr.latest_runs()
    for r in rows:
        r['validation'] = _vr.badge(_runs.get(_vr.key_for_connection(r['conn'])))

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
        'can_view_validation': can_view_platform(request.user),  # the validation register's own check
        # Add buttons: a customer's own connection inside a customer, a
        # platform (or chosen customer's) connection in global view.
        'can_add': (not global_view) or platform_admin,
        'pick_orgs': pick_orgs,
        'platform_suppliers': [] if global_view else _platform_suppliers(request, org),
    })
