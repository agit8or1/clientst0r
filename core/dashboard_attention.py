"""The dashboard's Needs attention panel (Batch 2, owner request 2026-12-09).

The first panel on the MSP Global View (`g_attention`) and on a selected
customer's dashboard (`attention`): the tickets someone has to act on, ranked
by psa.attention (one row per ticket, its primary reason and the others as
secondary indicators), with a count per reason.

Scope (whose tickets): technicians get Mine; dispatchers and managers
(tickets_assign at some customer, psa.attention.is_dispatcher) may switch to
Team or All, and start on Team (administrators on All). `?ascope=` on the
dashboard (and on the lazy widget fetch) picks one of the offered scopes;
anything else falls back to the default.

Every figure, "View all" and row comes from the same queryset the ticket list
builds for `?attention=<reason>&ascope=<scope>[&client=<customer>]`
(psa.views.ticket_list -> psa.attention.filter_for_list), starting from the
ticket list's own scope (psa.views._scoped_ticket_qs), so a count always
equals the rows of the list it opens.
"""
from __future__ import annotations

from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

# Rows sent to the panel. The page shows as many complete rows as fit the
# window (static/js/dashboard_attention.js) and says how many of the total it
# shows; the expanded view shows all of these. "View all" opens the list.
DASH_ROWS = 20

ERROR_LABELS = {
    'held_reply': 'held replies',
    'approval': 'approvals',
    'followup': 'reminders',
}


def scopes_for(request):
    from core import dashboard_widgets as dw
    from psa import attention as att

    def compute():
        return ('mine', 'team', 'all') if att.is_dispatcher(request.user) else ('mine',)
    return dw._memo(request, 'att_scopes', compute)


def default_scope(request):
    from core import dashboard_widgets as dw
    offered = scopes_for(request)
    if len(offered) == 1:
        return offered[0]
    if request.user.is_superuser or dw.user_preset(request) == dw.PRESET_ADMIN:
        return 'all'
    return 'team'


def chosen_scope(request):
    offered = scopes_for(request)
    get = getattr(request, 'GET', None) or {}
    want = get.get('ascope') if hasattr(get, 'get') else None
    return want if want in offered else default_scope(request)


def _scope_label(request, org):
    if org is not None:
        return org.name
    from accounts.permission_utils import orgs_with_perm
    ids = orgs_with_perm(request.user, 'tickets_view')
    if ids is None:
        return 'All clients'
    n = len(ids)
    return f'{n} client{"s" if n != 1 else ""} in your scope'


def list_url(org, scope, reason='any'):
    params = {}
    if org is not None:
        params['client'] = org.pk
    params['attention'] = reason
    params['ascope'] = scope
    return reverse('psa:ticket_list') + '?' + urlencode(params)


def build(request, org):
    from psa import attention as att
    from psa.views import _scoped_ticket_qs
    now = timezone.now()
    scope = chosen_scope(request)
    base = _scoped_ticket_qs(request)
    if org is not None:
        base = base.filter(organization_id=org.pk)
    prepared = att.prepare(request, base, scope, now)
    c = att.counts(prepared)
    rows = att.rows(prepared, limit=DASH_ROWS, now=now, counts=c)
    from core import dashboard_outages as do
    outages = do.build(request, org, scope, now)
    dash = reverse('core:dashboard')
    scopes = [{'key': k, 'label': ('Everyone here' if (k == 'all' and org is not None) else att.SCOPES[k]),
               'url': f'{dash}?ascope={k}', 'current': k == scope}
              for k in scopes_for(request)]
    chips = [{'key': k, 'label': att.REASONS[k][0], 'icon': att.REASONS[k][2],
              'tone': att.REASONS[k][3], 'count': c[k], 'url': list_url(org, scope, k)}
             for k in att.ORDER if c[k]]
    if scope == 'mine':
        empty = 'Nothing needs you right now: no ticket assigned to you, and no approval, held reply ' \
                'or reminder of yours, needs action.'
    elif scope == 'team':
        empty = 'Nothing needs your team right now.'
    else:
        empty = 'No open ticket needs attention.'
    return {
        'scope': scope,
        'scope_label': _scope_label(request, org),
        'scope_name': next(s['label'] for s in scopes if s['current']),
        'scopes': scopes if len(scopes) > 1 else [],
        'chips': chips,
        'total': c['total'],
        'rows': rows,
        'more_url': list_url(org, scope),
        'empty': empty,
        'only_mine_note': len(scopes) == 1,
        'errors': [ERROR_LABELS.get(k, k) for k in prepared.viewer.errors] + outages['errors'],
        'global': org is None,
        'outages': outages['rows'],
        'outage_total': outages['total'],
        'integrations_failing': _integrations_failing(request, org),
    }


def _integrations_failing(request, org):
    """Integrations whose latest sync failed (63.21), for the people who
    may sync them: one count query, linking Integration health. None when the
    viewer may not see integrations or nothing is failing."""
    try:
        from integrations.health_overview import failing_sync_rows
        from integrations.ownership import _org_flag_allowed, can_sync_platform
        user = request.user
        if org is None:
            if not can_sync_platform(user):
                return None
            qs = failing_sync_rows()
        else:
            if not _org_flag_allowed(user, org, 'integrations_sync'):
                return None
            qs = failing_sync_rows().filter(organization=org)
        n = qs.count()
    except Exception:  # noqa: BLE001 — never breaks the panel
        return None
    if not n:
        return None
    return {'count': n, 'url': reverse('integrations:health') + '?state=failing'}
