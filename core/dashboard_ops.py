"""Operational dashboard widgets (Phase 152, package D3: 152.7-152.10).

Builders for the redesigned dashboard's operational widgets. The dashboard
host (core.dashboard_widgets / core.dashboard_views, package D1) registers
them; every builder here reads the application's own queries, scoped to what
the viewer may open, for the selected customer (``org``) or, in Global View
(``org is None``), every customer the viewer reaches. Nothing is invented: a
figure that does not exist is reported as unknown / unavailable.

Contract (docs: the D-package brief):

    gate_attention(request)                     -> bool
    build_attention(request, org, size, settings) -> dict  (_w_attention.html)
    gate_health(request) / build_health(...)              (_w_health.html)
    gate_schedule(request) / build_schedule(...)          (_w_today.html)
    LIBRARY                                     -> list of widget dicts

``size`` is ``{'w': cols, 'h': rows, 'rows': list rows that fit}`` from the
grid cell; builders show as many rows as fit (``fit_rows``). ``settings`` is
the widget's saved options, validated against each widget's
``settings_schema``; an unknown value falls back to the default.

Every gate repeats the check of the page its data comes from (the widget
endpoint re-checks it on every fetch), and every builder narrows its rows to
that page's scope, so calling a widget directly never shows more than the
pages would.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.db.models import Count, OuterRef, Q, Subquery, TextField, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _dw():
    from core import dashboard_widgets as dw
    return dw


def _dg():
    from core import dashboard_global as dg
    return dg


def fit_rows(size, default, maximum=25, default_h=None):
    """How many list rows to show for a widget cell.

    ``size['rows']`` (rows that fit, computed by the host) wins; otherwise
    the default is scaled by the cell height against the widget's default
    height. Never below 1 or above `maximum`."""
    n = None
    if isinstance(size, dict):
        rows = size.get('rows')
        if isinstance(rows, int) and not isinstance(rows, bool) and rows > 0:
            n = rows
        elif default_h and isinstance(size.get('h'), int) and size['h'] > 0:
            n = round(default * size['h'] / default_h)
    if n is None:
        n = default
    return max(1, min(int(n), maximum))


def clean_settings(settings, schema):
    """Saved widget options limited to `schema` ({option: allowed values});
    anything else is dropped."""
    out = {}
    if not isinstance(settings, dict):
        return out
    for key, allowed in schema.items():
        value = settings.get(key)
        if value in allowed:
            out[key] = value
    return out


def _url(name, *args, query=''):
    return _dw().url(name, *args, query=query)


def _is_global(request):
    return _dw().current_org(request) is None


def _tickets(request, org):
    """The ticket list's own scope (psa.views._scoped_ticket_qs), narrowed to
    the selected customer; so a figure equals the list it opens."""
    from psa.views import _scoped_ticket_qs
    qs = _scoped_ticket_qs(request)
    if org is not None:
        qs = qs.filter(organization_id=org.pk)
    return qs


def _ticket_list(org, **params):
    if org is not None:
        params = dict(client=org.pk, **params)
    return _url('psa:ticket_list', query=urlencode(params))


def org_in_reach(request, org):
    """The selected customer is one this viewer reaches (client scope): a
    membership outside a scoped technician's client scope does not count."""
    if org is None:
        return True
    ids = _dg().reach(request)
    return ids is None or org.pk in ids


def scoped_build(build):
    """Builders refuse a customer outside the viewer's reach, whoever calls
    them (the widget endpoint re-checks the gate; this is the second line)."""
    from functools import wraps

    @wraps(build)
    def inner(request, org, size=None, settings=None):
        if not org_in_reach(request, org):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied('Customer outside your client scope.')
        return build(request, org, size, settings)
    return inner


def _gate_ticket_widget(request):
    """Needs attention's gate: the ticket list for MSP staff (customer users
    never get the operational widgets)."""
    dw = _dw()
    if _is_global(request):
        return _dg().gate_g_tickets(request)
    return dw.gate_staff_tickets(request) and org_in_reach(request, dw.current_org(request))


def _staff_view(request):
    """Signed-in MSP staff in Global View, or with a customer selected."""
    dw = _dw()
    if not request.user.is_authenticated or not dw.is_staff(request):
        return False
    if _is_global(request):
        return _dg().gate_global(request)
    return dw.gate_org(request) and org_in_reach(request, dw.current_org(request))


def _user_tz(user):
    from resourcing.shifts import user_tz
    return user_tz(user)


# ---------------------------------------------------------------------------
# Needs attention (152.7)
# ---------------------------------------------------------------------------

ATTENTION_ROWS = 5
ATTENTION_MAX = 15
ATTENTION_SCHEMA = {'scope': ('mine', 'team', 'all')}


def gate_attention(request):
    return _gate_ticket_widget(request)


def attention_scope(request, settings=None):
    """The saved scope when it is one this viewer is offered, else
    ``?ascope=``, else the default (core.dashboard_attention: technicians
    Mine, dispatchers Team, administrators All)."""
    from core import dashboard_attention as da
    offered = da.scopes_for(request)
    want = clean_settings(settings, ATTENTION_SCHEMA).get('scope')
    if want in offered:
        return want
    return da.chosen_scope(request)


def group_rows(rows):
    """Fold tickets that are recorded as the same incident into one row: a
    ticket marked a duplicate of another (Ticket.duplicate_of) and the child
    tickets of one parent (Ticket.parent_ticket) show once, at the most urgent
    member's place, with ``related`` counting the others. Nothing is grouped
    by subject or by guess."""
    out, by_key = [], {}
    for r in rows:
        keys = [k for k in (r.get('duplicate_of_id'), r.get('parent_id'), r['pk']) if k]
        hit = next((by_key[k] for k in keys if k in by_key), None)
        if hit is not None:
            hit['related'] += 1
            hit['related_numbers'].append(r['number'])
            for k in keys:
                by_key.setdefault(k, hit)
            continue
        row = dict(r, related=0, related_numbers=[])
        out.append(row)
        for k in keys:
            by_key.setdefault(k, row)
    return out


@scoped_build
def build_attention(request, org, size=None, settings=None):
    from core import dashboard_attention as da
    from psa import attention as att
    now = timezone.now()
    scope = attention_scope(request, settings)
    prepared = att.prepare(request, _tickets(request, org), scope, now)
    c = att.counts(prepared)
    limit = fit_rows(size, ATTENTION_ROWS, ATTENTION_MAX, default_h=8)
    # Read a few more than shown so grouped duplicates do not leave the
    # widget short (two queries whatever the limit).
    # 152.40: outages nobody has an open ticket for, above the ticket rows
    # (Team and All only; bounded, see core.dashboard_outages).
    from core import dashboard_outages as do
    outages = do.build(request, org, scope, now, limit=min(limit, do.ROW_LIMIT))
    rows = group_rows(att.rows(prepared, limit=min(limit * 3, 45), now=now, counts=c))[:max(limit - len(outages['rows']), 0)]
    offered = da.scopes_for(request)
    dash = _url('core:dashboard')
    scopes = [{'key': k, 'label': ('Everyone here' if (k == 'all' and org is not None) else att.SCOPES[k]),
               'url': f'{dash}?ascope={k}', 'current': k == scope} for k in offered]
    if scope == 'mine':
        empty = 'Nothing needs you right now.'
    elif scope == 'team':
        empty = 'Nothing needs your team right now.'
    else:
        empty = 'No open ticket needs attention.'
    return {
        'scope': scope,
        'scope_name': next(s['label'] for s in scopes if s['current']),
        'scope_label': da._scope_label(request, org),
        'scopes': scopes if len(scopes) > 1 else [],
        'total': c['total'],
        'critical': c.get('critical', 0),
        'rows': rows,
        'limit': limit,
        'more_url': da.list_url(org, scope),
        'empty': empty,
        'only_mine_note': len(offered) == 1,
        'errors': [da.ERROR_LABELS.get(k, k) for k in prepared.viewer.errors] + outages['errors'],
        'global': org is None,
        'outages': outages['rows'],
        'outage_total': outages['total'],
    }


# ---------------------------------------------------------------------------
# Client health (152.8)
# ---------------------------------------------------------------------------

HEALTH_ROWS = 3
HEALTH_MAX = 20
HEALTH_TONE = {'ok': 'success', 'warn': 'warning', 'critical': 'danger', 'unknown': 'neutral',
               'stale': 'neutral'}


def gate_health(request):
    """Customer health pages (health_score.views.staff_required +
    _client_or_404): MSP staff, the client_health module on, the
    /client-health/ section, and the selected customer in reach."""
    dw = _dw()
    if not _staff_view(request):
        return False
    from health_score import permissions
    if not permissions.can_use(request):
        return False
    if not dw.path_ok(request, _url('health_score:list') or '/client-health/'):
        return False
    org = dw.current_org(request)
    if org is None:
        return permissions.client_ids(request) != set()
    return permissions.can_view_client(request, org)


def _configs():
    """Every saved HealthScoreConfig in one query: (default, {org_id: config})."""
    from health_score.models import HealthScoreConfig
    own, default = {}, None
    for cfg in HealthScoreConfig.objects.order_by('pk'):
        if cfg.organization_id is None:
            default = default or cfg
        else:
            own.setdefault(cfg.organization_id, cfg)
    return default or HealthScoreConfig(), own


def _viewer_score(snapshot, user, client, config):
    """The overall score this viewer is shown on the Customer Health pages
    (health_score.present.present: signals the viewer may not see removed,
    then scoring.overall_from), without the history present() also loads."""
    from health_score import permissions, present, scoring
    hidden = permissions.hidden_requirements(user, client, config)
    dims = present.restrict(snapshot.dimensions, config, hidden)
    overall, status, known, total = scoring.overall_from(dims, config)
    return {
        'overall': overall, 'status': status, 'known': known, 'total': total,
        'coverage_pct': round(100 * known / total) if total else 0,
        'stale': any(d.get('status') == 'stale' for d in dims.values()),
        'dimensions': dims,
    }


class _SnapshotHead:
    """What the Global View rows read of a snapshot (pk, date; dimensions
    only for a snapshot stored before its variants)."""
    __slots__ = ('pk', 'date', 'dimensions')

    def __init__(self, pk, date):
        self.pk, self.date, self.dimensions = pk, date, None


def _snapshot_head(head):
    """(_SnapshotHead, variants JSON text) from build_health's
    "id|date|variants" text, or (None, None) without a snapshot."""
    if not head:
        return None, None
    pk, day, variants = head.split('|', 2)
    return _SnapshotHead(int(pk), date.fromisoformat(day[:10])), variants


def _variant_from_text(text, key):
    """The stored variant `key` from the variants JSON text: the one
    `"key": [...]` member is parsed instead of the whole object (16 members;
    decoding all of them for every customer was most of the widget's time at
    10,000 customers, 152.78). A key is matched only whole (a member name
    starts after a quote, and names hold no quote); anything unexpected falls
    back to decoding the whole object. None when the variant is not stored."""
    import json
    if not text:
        return None
    for sep in ('": [', '":['):
        at = text.find('"' + key + sep)
        if at < 0:
            continue
        start = at + len(key) + len(sep)
        end = text.find(']', start)
        if end < 0:
            break
        try:
            return json.loads(text[start:end + 1])
        except ValueError:
            break
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data.get(key) if isinstance(data, dict) else None


def _variant_score_text(text, hidden, config):
    """_viewer_score from the snapshot's stored variants (JSON text; no
    signal decoding), or None when the snapshot has none for this
    combination."""
    from health_score.present import variant_key
    v = _variant_from_text(text, variant_key(hidden))
    if not isinstance(v, list) or len(v) != 4:
        return None
    overall, known, total, stale = v
    return {
        'overall': overall, 'status': config.status_for(overall), 'known': known, 'total': total,
        'coverage_pct': round(100 * known / total) if total else 0, 'stale': bool(stale),
    }


def _health_row(client, score, snapshot):
    from health_score.presentation_labels import LABEL
    overall = score['overall'] if score else None
    status = score['status'] if score else 'unknown'
    if overall is None:
        status = 'unknown'
    return {
        'pk': client.pk,
        'name': client.name,
        'value': None if overall is None else int(round(overall)),
        'pct': 0 if overall is None else max(0, min(100, int(round(overall)))),
        'status': status,
        'status_label': LABEL.get(status, status),
        'tone': HEALTH_TONE.get(status, 'neutral'),
        'stale': bool(score and score['stale']),
        'coverage_pct': score['coverage_pct'] if score else 0,
        'computed': snapshot is not None,
        'date': snapshot.date if snapshot is not None else None,
        'url': _url('health_score:detail', client.pk),
    }


@scoped_build
def build_health(request, org, size=None, settings=None):
    from core.models import Organization
    from health_score import permissions, registry
    from health_score.models import CustomerHealthSnapshot
    from health_score.presentation_labels import LABEL
    limit = fit_rows(size, HEALTH_ROWS, HEALTH_MAX, default_h=5)
    default_cfg, own = _configs()
    list_url = _url('health_score:list')
    if org is not None:
        # One customer: its dimensions, lowest first (what the detail page
        # lists as contributing factors).
        from health_score import scoring
        snap = scoring.latest_snapshot(org)
        if snap is None:
            return {'mode': 'client', 'client': org.name, 'rows': [], 'overall': None,
                    'detail_url': _url('health_score:detail', org.pk), 'more_url': list_url,
                    'state': 'not_computed'}
        score = _viewer_score(snap, request.user, org, own.get(org.pk, default_cfg))
        names = dict(registry.DIMENSIONS)
        dims = []
        for key in registry.DIMENSION_KEYS:
            d = score['dimensions'].get(key)
            if d is None:
                continue
            value = d.get('value')
            st = d.get('status') or 'unknown'
            dims.append({
                'key': key, 'name': d.get('label') or names.get(key, key.replace('_', ' ').title()),
                'value': None if value is None else int(round(value)),
                'pct': 0 if value is None else max(0, min(100, int(round(value)))),
                'status': st, 'status_label': LABEL.get(st, st), 'tone': HEALTH_TONE.get(st, 'neutral'),
                'url': _url('health_score:detail', org.pk) + f'#dim-{key}',
            })
        dims.sort(key=lambda d: (d['value'] is None, d['value'] if d['value'] is not None else 0, d['name']))
        head = _health_row(org, score, snap)
        return {'mode': 'client', 'client': org.name, 'head': head, 'rows': dims[:limit],
                'more_rows': max(0, len(dims) - limit), 'overall': head['value'],
                'detail_url': head['url'], 'more_url': list_url, 'state': ''}

    allowed = permissions.client_ids(request)
    clients = Organization.objects.filter(is_active=True)
    if allowed is not None:
        clients = clients.filter(pk__in=allowed)
    latest = (CustomerHealthSnapshot.objects.filter(client=OuterRef('pk'))
              .order_by('-date', '-computed_at'))
    # 152.78: the latest snapshot comes with the customers in one query, as
    # one text "id|date|variants" (one lookup of the latest snapshot per
    # customer instead of one per column; no snapshot objects, no ids bound
    # back into a second query); only the viewer's combination is read from
    # the variants (_variant_from_text) instead of decoding all of them.
    clients = list(clients.only('pk', 'name').annotate(snap=Subquery(latest.annotate(
        head=Concat(Cast('pk', output_field=TextField()), Value('|'), Cast('date', output_field=TextField()),
                    Value('|'), Cast('variants', output_field=TextField()), output_field=TextField()),
    ).values('head')[:1])).order_by('name'))
    # 152.73: the snapshots' headline figures per combination of hidden
    # requirements (health_score.present.variants) instead of every signal;
    # only snapshots stored before those existed are decoded in full.
    hidden_for = permissions.hidden_requirements_reader(request.user)
    scored, legacy = [], []
    for c in clients:
        snap, variants = _snapshot_head(c.snap)
        score = None
        if snap is not None:
            cfg = own.get(c.pk, default_cfg)
            score = _variant_score_text(variants, hidden_for(c, cfg), cfg)
            if score is None:
                legacy.append((len(scored), c, snap, cfg))
        scored.append((c, score, snap))
    if legacy:
        full = CustomerHealthSnapshot.objects.only('pk', 'dimensions').in_bulk([s.pk for _i, _c, s, _f in legacy])
        for i, c, snap, cfg in legacy:
            snap.dimensions = full[snap.pk].dimensions
            scored[i] = (c, _viewer_score(snap, request.user, c, cfg), snap)

    def value(item):
        score = item[1]
        return None if score is None or score['overall'] is None else int(round(score['overall']))
    # Lowest score first; clients without a score after those with one
    # (health_score.views.client_list's "overall" order). Rows are built only
    # for the ones shown.
    scored.sort(key=lambda it: (value(it) is None, value(it) if value(it) is not None else 0,
                                it[0].name.lower()))
    unknown = sum(1 for it in scored if value(it) is None)
    at_risk = sum(1 for it in scored if value(it) is not None and it[1]['status'] in ('critical', 'warn'))
    rows = [_health_row(c, score, snap) for c, score, snap in scored[:limit]]
    return {
        'mode': 'all', 'rows': rows, 'total': len(scored), 'unknown': unknown, 'at_risk': at_risk,
        'more_url': list_url,
        'state': 'none' if not scored else ('not_computed' if unknown == len(scored) else ''),
    }


# ---------------------------------------------------------------------------
# Today's schedule (152.9)
# ---------------------------------------------------------------------------

SCHEDULE_ROWS = 3
SCHEDULE_MAX = 20
SCHEDULE_SCHEMA = {'scope': ('mine', 'all')}

# Options offered in each widget's menu (core.dashboard_widgets._schema).
SETTINGS_SCHEMAS = {'attention': ATTENTION_SCHEMA, 'schedule': SCHEDULE_SCHEMA}
SOURCE_LIMIT = 60
NEXT_DAYS = 14


def gate_schedule(request):
    """MSP staff, with at least one source whose page they may open: the
    ticket appointments (dispatch board / ticket list: PSA on, tickets_view
    somewhere in scope) or scheduled tasks (/scheduling/). Customer users
    (portal users included) get the customer schedule (portal.schedule) for
    the selected customer: their tickets' page rule (PSA on, for this
    customer too, and tickets_view on an active membership there)."""
    if _staff_view(request):
        return _appointments_ok(request) or _tasks_ok(request)
    return bool(_customer_schedule_memberships(request))


def _customer_schedule_memberships(request):
    """A customer user's active memberships at the selected customer that
    let them see its tickets, or [] (staff, no customer selected, PSA off for
    the customer, no tickets_view). Memoised per request."""
    dw = _dw()

    def compute():
        user = request.user
        if not user.is_authenticated or dw.is_staff(request) or _is_global(request):
            return []
        org = dw.current_org(request)
        if org is None or not dw.gate_tickets(request):
            return []
        from psa.feature_flags import is_psa_enabled_for_client
        from psa.visibility import customer_memberships, membership_flag
        mems = [m for m in customer_memberships(user)
                if m.organization_id == org.pk and membership_flag(m, 'tickets_view', True)]
        if not mems or not is_psa_enabled_for_client(org):
            return []
        return mems
    return dw._memo(request, 'cust_sched_mems', compute)


def _customer_portal_ok(request, org):
    """Whether this customer user may open the portal pages of `org` (a
    portal user whose membership there has the portal on)."""
    from core.portal_surface import is_portal_user
    if not is_portal_user(request.user):
        return False
    from psa.models import ClientPSASettings
    return ClientPSASettings.objects.filter(organization=org, portal_enabled=True).exists()


def _build_customer_schedule(request, org, size, settings):
    """Today's schedule for a customer user (portal.schedule): their
    organization's items the portal would show them, never MSP-internal ones.
    Links open the portal ticket page when the user signs in on the portal,
    otherwise the ticket page their ticket list opens (the same customer
    rule, psa.views._scoped_ticket_qs)."""
    from portal import schedule as ps
    mems = _customer_schedule_memberships(request)
    if org is None or not mems or any(m.organization_id != org.pk for m in mems):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Not your organization.')
    scope, offered = ps.pick_scope(mems, clean_settings(settings, SCHEDULE_SCHEMA).get('scope'))
    on_portal = _customer_portal_ok(request, org)
    if on_portal:
        def ticket_url(number):
            return _url('portal:ticket_detail', number)
        maintenance_orgs, maintenance_url = [org], _url('portal:status')
    else:
        detail_ok = _dw().path_ok(request, _url('psa:ticket_list') or '/psa/')

        def ticket_url(number):
            return _url('psa:ticket_detail', number) if detail_ok else ''
        # The status page is a portal page: without the portal there is no
        # page that shows this customer its planned maintenance.
        maintenance_orgs, maintenance_url = [], ''
    limit = fit_rows(size, SCHEDULE_ROWS, SCHEDULE_MAX, default_h=5)
    return ps.build(request.user, mems, _dw().visible_tickets(request, org), scope=scope, offered=offered,
                    ticket_url=ticket_url, maintenance_orgs=maintenance_orgs,
                    maintenance_url=maintenance_url, limit=limit)


def _appointments_ok(request):
    dw = _dw()
    if _is_global(request):
        return _dg().gate_g_tickets(request)
    return dw.gate_tickets(request)


def _tasks_ok(request):
    return _dw().path_ok(request, _url('scheduling:scheduling_dashboard') or '/scheduling/')


def _maintenance_ok(request):
    """psa.routing alert maintenance windows: the page's own rule
    (require_psa_enabled + routing_manage_rules)."""
    dw = _dw()
    if not dw.psa_on(request):
        return False
    path = _url('ticket_routing:alert_maintenance')
    if not path or not dw.path_ok(request, path):
        return False
    try:
        from psa.routing.permissions import can_manage
    except Exception:  # noqa: BLE001
        return False
    return bool(can_manage(request.user))


def schedule_scope(request, settings=None):
    from psa import attention as att
    offered = ('mine', 'all') if att.is_dispatcher(request.user) else ('mine',)
    want = clean_settings(settings, SCHEDULE_SCHEMA).get('scope')
    if want in offered:
        return want, offered
    return ('all' if len(offered) > 1 else 'mine'), offered


def _reach_ids(request, org):
    """Customer ids for the non-ticket sources: the selected customer, or
    every customer reached in Global View (None = all)."""
    if org is not None:
        return {org.pk}
    return _dg().reach(request)


def _task_link(request, task):
    """scheduling:task_detail opens the task of the selected customer only;
    from Global View the link switches to its customer first."""
    detail = _url('scheduling:task_detail', task.pk)
    if not _is_global(request) or not detail:
        return detail
    switch = _url('accounts:switch_organization', task.organization_id)
    return f'{switch}?{urlencode({"next": detail})}' if switch else ''


def _schedule_items(request, org, scope, start, end, now):
    """Every scheduled item overlapping [start, end) that has not ended,
    cancelled ones excluded, as flat dicts sorted by time."""
    items = []
    user = request.user
    if _appointments_ok(request):
        from psa.models import TicketAppointment
        from psa.my_work import open_q
        tickets = _tickets(request, org)
        appts = (TicketAppointment.objects
                 .filter(status=TicketAppointment.STATUS_SCHEDULED, start__lt=end, end__gt=max(start, now),
                         ticket__in=tickets)
                 .select_related('ticket', 'organization', 'site', 'technician'))
        if scope == 'mine':
            appts = appts.filter(technician=user)
        for a in appts.order_by('start', 'pk')[:SOURCE_LIMIT]:
            onsite = a.mode == 'onsite'
            items.append({
                'kind': 'visit' if onsite else 'appointment', 'deadline': False,
                'start': a.start, 'end': a.end,
                'title': a.ticket.subject,
                'label': 'Onsite visit' if onsite else 'Remote appointment',
                'customer': a.organization.name,
                'where': a.site.name if (onsite and a.site_id) else '',
                'who': (a.technician.get_full_name() or a.technician.get_username()) if a.technician_id else '',
                'icon': 'fa-location-dot' if onsite else 'fa-headset',
                'url': _url('psa:ticket_detail', a.ticket.ticket_number),
            })
        # Ticket deadlines due in the window (the next SLA deadline, as the
        # ticket list's ?due= filter reads it), open tickets only.
        # Only the deadline is annotated (152.78): annotate_activity's two
        # comment subqueries, unused here, ran for every open ticket in reach
        # before the LIMIT (0.5 s per call at 10,000 customers).
        from psa.my_work import next_sla_due
        due = tickets.filter(open_q()).annotate(sla_due_at=next_sla_due()).filter(
            status__pauses_sla=False, sla_due_at__gte=max(start, now), sla_due_at__lt=end)
        if scope == 'mine':
            due = due.filter(assigned_to=user)
        due = due.select_related(None).select_related('organization').only(
            'pk', 'subject', 'ticket_number', 'first_response_at', 'first_response_due_at',
            'resolution_due_at', 'organization__name')
        for t in due.order_by('sla_due_at', 'pk')[:SOURCE_LIMIT]:
            first = t.first_response_at is None and t.first_response_due_at is not None
            items.append({
                'kind': 'deadline', 'deadline': True, 'start': t.sla_due_at, 'end': None,
                'title': t.subject,
                'label': 'First response due' if first else 'Resolution due',
                'customer': t.organization.name, 'where': '', 'who': '',
                'icon': 'fa-flag-checkered',
                'url': _url('psa:ticket_detail', t.ticket_number),
            })
    ids = _reach_ids(request, org)
    if _tasks_ok(request):
        from scheduling.models import ScheduledTask
        tasks = ScheduledTask.objects.filter(
            due_date__gte=max(start, now), due_date__lt=end, status__in=('pending', 'in_progress'),
            is_template=False, organization__is_active=True)
        if ids is not None:
            tasks = tasks.filter(organization_id__in=ids)
        if scope == 'mine':
            tasks = tasks.filter(task_assignments__user=user).distinct()
        for task in tasks.select_related('organization').order_by('due_date', 'pk')[:SOURCE_LIMIT]:
            items.append({
                'kind': 'task', 'deadline': True, 'start': task.due_date, 'end': None,
                'title': task.title, 'label': 'Scheduled task due',
                'customer': task.organization.name, 'where': '', 'who': '',
                'icon': 'fa-list-check', 'url': _task_link(request, task),
            })
    if _maintenance_ok(request):
        from accounts.permission_utils import orgs_with_perm
        from psa.routing.models import AlertMaintenanceWindow
        from psa.routing.permissions import PERM_MANAGE
        wins = AlertMaintenanceWindow.objects.filter(is_cancelled=False, starts_at__lt=end,
                                                     ends_at__gt=max(start, now),
                                                     organization__is_active=True)
        manage = None if user.is_superuser else orgs_with_perm(user, PERM_MANAGE)
        if manage is not None:
            wins = wins.filter(organization_id__in=manage)
        if ids is not None:
            wins = wins.filter(organization_id__in=ids)
        for w in wins.select_related('organization').order_by('starts_at', 'pk')[:SOURCE_LIMIT]:
            items.append({
                'kind': 'maintenance', 'deadline': False, 'start': w.starts_at, 'end': w.ends_at,
                'title': w.reason or 'Maintenance window', 'label': 'Maintenance window',
                'customer': w.organization.name, 'where': w.site_name, 'who': '',
                'icon': 'fa-screwdriver-wrench', 'url': _url('ticket_routing:alert_maintenance'),
            })
    items.sort(key=lambda i: (i['start'], i['deadline'], i['title']))
    return items


@scoped_build
def build_schedule(request, org, size=None, settings=None):
    """Today's schedule in the viewer's own timezone (UserProfile.timezone):
    what is still to come today, earliest first; appointments, onsite visits
    and maintenance windows as time ranges, ticket and task deadlines marked
    as deadlines. With nothing left today, the next item within two weeks is
    named. Customer users get their own schedule (_build_customer_schedule)."""
    if not _dw().is_staff(request):
        return _build_customer_schedule(request, org, size, settings)
    tz = _user_tz(request.user)
    now = timezone.now()
    local_now = now.astimezone(tz)
    day_start = datetime.combine(local_now.date(), time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    scope, offered = schedule_scope(request, settings)
    limit = fit_rows(size, SCHEDULE_ROWS, SCHEDULE_MAX, default_h=5)
    items = _schedule_items(request, org, scope, day_start, day_end, now)
    rows = [_schedule_row(i, tz, now) for i in items[:limit]]
    nxt = None
    if not items:
        later = _schedule_items(request, org, scope, day_end, day_end + timedelta(days=NEXT_DAYS), now)
        if later:
            nxt = _schedule_row(later[0], tz, now, with_day=True)
    if _appointments_ok(request) and _dw().path_ok(request, _url('psa:dispatch_board') or '/psa/'):
        calendar_url = _url('psa:dispatch_board')
    elif org is not None and _tasks_ok(request):
        calendar_url = _url('scheduling:task_calendar')
    else:
        calendar_url = ''
    return {
        'rows': rows, 'total': len(items), 'more': max(0, len(items) - limit),
        'next': nxt, 'scope': scope,
        'scopes': [{'key': k, 'label': {'mine': 'Mine', 'all': 'Everyone'}[k], 'current': k == scope}
                   for k in offered] if len(offered) > 1 else [],
        'tz_name': str(getattr(tz, 'key', tz)),
        'today': local_now.date(),
        'today_label': local_now.strftime('%A %-d %B'),
        'calendar_url': calendar_url,
    }


def _schedule_row(item, tz, now, with_day=False):
    start = item['start'].astimezone(tz)
    end = item['end'].astimezone(tz) if item.get('end') else None
    in_progress = bool(end and item['start'] <= now < item['end'])
    # Formatted here: the template's date filter would convert back to the
    # server's timezone.
    return dict(item, start_local=start, end_local=end, in_progress=in_progress, with_day=with_day,
                start_hm=start.strftime('%H:%M'), end_hm=end.strftime('%H:%M') if end else '',
                day_label=start.strftime('%a %-d %b'), iso=start.isoformat())


# ---------------------------------------------------------------------------
# Library widgets (152.10)
# ---------------------------------------------------------------------------

LIST_TPL = 'core/dashboard/_w_lib_list.html'
BARS_TPL = 'core/dashboard/_w_lib_bars.html'
LIB_ROWS = 5
LIB_MAX = 20


def _item(title, *, sub='', right='', url='', icon='fa-circle', tone='neutral', right_tone=''):
    return {'title': title, 'sub': sub, 'right': right, 'url': url, 'icon': icon, 'tone': tone,
            'right_tone': right_tone or ''}


# -- My assigned tickets ------------------------------------------------------

def gate_my_tickets(request):
    return _gate_ticket_widget(request)


@scoped_build
def build_my_tickets(request, org, size=None, settings=None):
    from psa.my_work import open_q
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    qs = _tickets(request, org).filter(open_q(), assigned_to=request.user)
    total = qs.count()
    dw = _dw()
    rows = []
    for r in dw._queue_rows(qs)[:limit]:
        rows.append(_item(r['subject'], sub=' · '.join(x for x in (r['priority'], r['status']) if x),
                          right=('overdue' if r['late'] else (f"in {r['due_in']}" if r['due_in'] else '')),
                          right_tone='danger' if r['late'] else '', url=r['url'], icon='fa-ticket',
                          tone='danger' if r['late'] else 'info'))
    return {'rows': rows, 'total': total, 'more_url': _ticket_list(org, assigned='me', queue='open'),
            'empty': 'Nothing assigned to you.'}


# -- SLA performance ----------------------------------------------------------

@scoped_build
def build_sla_performance(request, org, size=None, settings=None):
    from psa.my_work import open_q, sla_bucket_qs
    dw = _dw()
    now = timezone.now()
    qs = dw._with_deadline(_tickets(request, org).filter(open_q()))
    b = sla_bucket_qs('dash_due', now)
    c = qs.aggregate(open=Count('id'), breached=Count('id', filter=b['breached']),
                     at_risk=Count('id', filter=b['at_risk']), on_track=Count('id', filter=b['on_track']),
                     paused=Count('id', filter=b['paused']), no_sla=Count('id', filter=b['no_sla']))
    total = c['open'] or 0
    spec = (('breached', 'Breached', 'danger'), ('at_risk', 'At risk', 'warning'),
            ('on_track', 'On track', 'success'), ('paused', 'Paused', 'neutral'), ('no_sla', 'No SLA', 'neutral'))
    rows = [{'label': label, 'value': c[k], 'pct': round(100 * c[k] / total) if total else 0, 'tone': tone,
             'url': _ticket_list(org, view='sla', sla=k) if k in ('breached', 'at_risk', 'on_track') else ''}
            for k, label, tone in spec]
    timed = total - c['paused'] - c['no_sla']
    compliance = round(100 * (timed - c['breached']) / timed) if timed > 0 else None
    return {'rows': rows, 'total': total, 'headline': None if compliance is None else f'{compliance}%',
            'headline_label': 'of timed open tickets within SLA', 'more_url': _ticket_list(org, queue='open'),
            'empty': 'No open tickets.'}


# -- Ticket trends -------------------------------------------------------------

TREND_DAYS = 14


@scoped_build
def build_ticket_trends(request, org, size=None, settings=None):
    from django.db.models.functions import TruncDate
    tz = _user_tz(request.user)
    today = timezone.now().astimezone(tz).date()
    first = today - timedelta(days=TREND_DAYS - 1)
    since = datetime.combine(first, time.min, tzinfo=tz)
    qs = _tickets(request, org)
    opened = dict(qs.filter(created_at__gte=since).annotate(d=TruncDate('created_at', tzinfo=tz))
                  .values('d').annotate(n=Count('id')).values_list('d', 'n'))
    closed = dict(qs.filter(closed_at__gte=since).annotate(d=TruncDate('closed_at', tzinfo=tz))
                  .values('d').annotate(n=Count('id')).values_list('d', 'n'))
    days = [first + timedelta(days=i) for i in range(TREND_DAYS)]
    peak = max([opened.get(d, 0) for d in days] + [closed.get(d, 0) for d in days] + [1])
    cols = [{'day': d, 'opened': opened.get(d, 0), 'closed': closed.get(d, 0),
             'opened_pct': round(100 * opened.get(d, 0) / peak), 'closed_pct': round(100 * closed.get(d, 0) / peak)}
            for d in days]
    return {'cols': cols, 'opened': sum(c['opened'] for c in cols), 'closed': sum(c['closed'] for c in cols),
            'days': TREND_DAYS, 'more_url': _ticket_list(org)}


# -- Technician workload --------------------------------------------------------

def gate_workload(request):
    from psa import attention as att
    return _gate_ticket_widget(request) and att.is_dispatcher(request.user)


@scoped_build
def build_workload(request, org, size=None, settings=None):
    from django.contrib.auth import get_user_model
    from psa.my_work import open_q
    dw = _dw()
    now = timezone.now()
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    qs = dw._with_deadline(_tickets(request, org).filter(open_q()))
    agg = list(qs.values('assigned_to').annotate(
        n=Count('id'), late=Count('id', filter=~Q(status__pauses_sla=True) & Q(dash_due__lt=now)),
    ).order_by('-n', 'assigned_to'))
    names = {u.pk: (u.get_full_name() or u.get_username())
             for u in get_user_model().objects.filter(pk__in=[r['assigned_to'] for r in agg if r['assigned_to']])}
    peak = max([r['n'] for r in agg] or [1])
    rows = [{'label': names.get(r['assigned_to'], '?') if r['assigned_to'] else 'Unassigned',
             'value': r['n'], 'pct': round(100 * r['n'] / peak),
             'tone': 'warning' if not r['assigned_to'] else ('danger' if r['late'] else 'info'),
             'note': f"{r['late']} overdue" if r['late'] else '',
             'url': _ticket_list(org, assigned=r['assigned_to'] or 'unassigned', queue='open')}
            for r in agg[:limit]]
    return {'rows': rows, 'total': sum(r['n'] for r in agg), 'more_url': _url('psa:dispatch_board'),
            'empty': 'No open tickets.'}


# -- Pending approvals ----------------------------------------------------------

def gate_approvals(request):
    dw = _dw()
    if not (_staff_view(request) and dw.psa_on(request)):
        return False
    return dw.path_ok(request, _url('psa:my_work') or '/psa/')


@scoped_build
def build_approvals(request, org, size=None, settings=None):
    from psa.views import _my_work_approvals
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    queues = _my_work_approvals(request)
    rows = []
    for q in queues:
        for it in q.get('items', []):
            rows.append(_item(it['title'], sub=' · '.join(x for x in (q['label'], it.get('context')) if x),
                              url=it.get('url') or q['url'], icon=q.get('icon') or 'fa-circle-check', tone='info'))
    total = sum(q['count'] for q in queues)
    return {'rows': rows[:limit], 'total': total,
            'chips': [{'label': q['label'], 'count': q['count'], 'url': q['url']} for q in queues if q['count']],
            'more_url': _url('psa:my_work') + '#mw-approvals', 'empty': 'No approvals are waiting for you.'}


# -- Monitoring health ------------------------------------------------------------

def gate_monitoring(request):
    dw = _dw()
    if not org_in_reach(request, dw.current_org(request)):
        return False
    if _is_global(request):
        return _dg().gate_g_monitoring(request)
    return dw.gate_monitoring(request)


def _monitor_qs(request, org):
    from accounts.permission_utils import filter_by_org_perm
    from monitoring.models import WebsiteMonitor
    if org is None:
        return _dg()._monitors(request)
    return filter_by_org_perm(WebsiteMonitor.objects.filter(organization=org), request.user, 'monitoring_view')


@scoped_build
def build_monitoring(request, org, size=None, settings=None):
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    qs = _monitor_qs(request, org)
    nodata = Q(status='unknown') | Q(last_checked_at__isnull=True)
    c = qs.aggregate(total=Count('id'), down=Count('id', filter=Q(status='down')),
                     warning=Count('id', filter=Q(status='warning')),
                     healthy=Count('id', filter=Q(status='active', last_checked_at__isnull=False)),
                     nodata=Count('id', filter=nodata & ~Q(status__in=('down', 'warning'))))
    rows = []
    for m in (qs.filter(status__in=('down', 'warning')).select_related('organization')
              .order_by('status', 'organization__name', 'name')[:limit]):
        down = m.status == 'down'
        rows.append(_item(m.name, sub=m.organization.name if m.organization_id else '',
                          right='Down' if down else 'Warning', right_tone='danger' if down else 'warning',
                          url=_url('monitoring:website_monitor_detail', m.pk),
                          icon='fa-circle-xmark' if down else 'fa-triangle-exclamation',
                          tone='danger' if down else 'warning'))
    chips = [{'label': 'Down', 'count': c['down'], 'tone': 'danger'},
             {'label': 'Warning', 'count': c['warning'], 'tone': 'warning'},
             {'label': 'Healthy', 'count': c['healthy'], 'tone': 'success'},
             {'label': 'No data', 'count': c['nodata'], 'tone': 'neutral'}]
    empty = ('No monitors are set up.' if not c['total'] else
             'No monitor has reported yet.' if c['nodata'] == c['total'] else 'Every checked monitor is up.')
    return {'rows': rows, 'total': c['down'] + c['warning'], 'chips': chips,
            'more_url': _url('monitoring:website_monitor_list'), 'empty': empty}


# -- RMM alerts ---------------------------------------------------------------------

def gate_rmm(request):
    dw = _dw()
    if not org_in_reach(request, dw.current_org(request)):
        return False
    if _is_global(request):
        return _dg().gate_g_rmm(request)
    return dw.gate_rmm(request)


SEVERITY_ORDER = {'critical': 0, 'error': 1, 'warning': 2, 'info': 3}


@scoped_build
def build_rmm(request, org, size=None, settings=None):
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    qs = _dg()._rmm_alerts(request) if org is None else _dw()._rmm_alerts_qs(request, org)
    c = qs.aggregate(total=Count('id'), critical=Count('id', filter=Q(severity='critical')))
    alerts = list(qs.select_related('device', 'device__organization').order_by('-triggered_at')[:40])
    alerts.sort(key=lambda a: (SEVERITY_ORDER.get(a.severity, 9), -a.triggered_at.timestamp()))
    tones = {'critical': 'danger', 'error': 'danger', 'warning': 'warning'}
    rows = [_item((a.message or a.alert_type or 'Alert')[:120],
                  sub=' · '.join(x for x in ((a.device.name if a.device_id else ''),
                                             (a.device.organization.name if a.device_id and a.device.organization_id
                                              else '')) if x),
                  right=(a.severity or '').title(), right_tone=tones.get(a.severity, ''),
                  url=_url('integrations:rmm_alerts'), icon='fa-triangle-exclamation',
                  tone=tones.get(a.severity, 'info'))
            for a in alerts[:limit]]
    return {'rows': rows, 'total': c['total'],
            'chips': [{'label': 'Critical', 'count': c['critical'], 'tone': 'danger'}] if c['critical'] else [],
            'more_url': _url('integrations:rmm_alerts'), 'empty': 'No active RMM alerts.'}


# -- Backup health --------------------------------------------------------------------

def gate_backups(request):
    dw = _dw()
    if not _staff_view(request):
        return False
    if not dw.path_ok(request, _url('backup_monitoring:dashboard') or '/backup-monitoring/'):
        return False
    from accounts.permission_utils import orgs_with_perm
    from backup_monitoring.access import VIEW
    return orgs_with_perm(request.user, VIEW) != set()


@scoped_build
def build_backups(request, org, size=None, settings=None):
    from backup_monitoring.access import visible
    from backup_monitoring.models import BackupAlert, BackupJob
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    jobs = BackupJob.objects.filter(visible(request.user))
    alerts = BackupAlert.objects.filter(visible(request.user), status__in=['open', 'acknowledged'])
    if org is not None:
        jobs, alerts = jobs.filter(organization=org), alerts.filter(organization=org)
    else:
        ids = _dg().reach(request)
        if ids is not None:
            jobs = jobs.filter(Q(organization_id__in=ids) | Q(organization__isnull=True))
            alerts = alerts.filter(Q(organization_id__in=ids) | Q(organization__isnull=True))
    jc = jobs.aggregate(total=Count('id'), failed=Count('id', filter=Q(last_status__in=('failed', 'missed'))),
                        warning=Count('id', filter=Q(last_status='warning')),
                        ok=Count('id', filter=Q(last_status='success')))
    rows = []
    for a in alerts.select_related('organization', 'job').order_by('-last_seen_at')[:limit]:
        rows.append(_item(a.title,
                          sub=a.organization.name if a.organization_id else 'Not mapped to a customer',
                          right=a.get_status_display(), url=_url('backup_monitoring:alert_list'),
                          icon='fa-database', tone='danger'))
    chips = [{'label': 'Failed jobs', 'count': jc['failed'], 'tone': 'danger'},
             {'label': 'Warnings', 'count': jc['warning'], 'tone': 'warning'},
             {'label': 'Succeeded', 'count': jc['ok'], 'tone': 'success'}]
    return {'rows': rows, 'total': alerts.count(), 'chips': chips if jc['total'] else [],
            'more_url': _url('backup_monitoring:dashboard'),
            'empty': 'No backup jobs are monitored yet.' if not jc['total'] else 'No open backup alerts.'}


# -- Security alerts ---------------------------------------------------------------------

def gate_security(request):
    dw = _dw()
    if not _staff_view(request):
        return False
    if not dw.path_ok(request, _url('security_alerts:alert_list') or '/security/'):
        return False
    from accounts.permission_utils import user_has_perm
    return bool(user_has_perm(request.user, 'security_alerts_view'))


@scoped_build
def build_security(request, org, size=None, settings=None):
    from security_alerts.models import SecurityAlert
    from security_alerts.overview import OPEN_ALERT
    from security_alerts.views import _by_customer
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    qs = _by_customer(SecurityAlert.objects.all(), request.user).filter(status__in=OPEN_ALERT)
    if org is not None:
        qs = qs.filter(Q(client_org=org) | Q(client_org__isnull=True, organization=org))
    c = qs.aggregate(total=Count('id'), critical=Count('id', filter=Q(severity='critical')),
                     high=Count('id', filter=Q(severity='high')))
    order = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3, 'info': 4}
    alerts = list(qs.select_related('client_org', 'organization').order_by('-seen_at', '-pk')[:40])
    alerts.sort(key=lambda a: (order.get(a.severity, 9), -(a.seen_at.timestamp() if a.seen_at else 0)))
    tones = {'critical': 'danger', 'high': 'danger', 'medium': 'warning'}
    rows = []
    for a in alerts[:limit]:
        cust = a.client_org if a.client_org_id else a.organization
        rows.append(_item(a.title, sub=cust.name if cust else '', right=(a.severity or '').title(),
                          right_tone=tones.get(a.severity, ''), url=_url('security_alerts:alert_detail', a.pk),
                          icon='fa-shield-halved', tone=tones.get(a.severity, 'info')))
    chips = [x for x in ({'label': 'Critical', 'count': c['critical'], 'tone': 'danger'},
                         {'label': 'High', 'count': c['high'], 'tone': 'danger'}) if x['count']]
    return {'rows': rows, 'total': c['total'], 'chips': chips,
            'more_url': _url('security_alerts:alert_list'), 'empty': 'No open security alerts.'}


# -- Upcoming expirations -----------------------------------------------------------------

def gate_expirations(request):
    return _staff_view(request)


@scoped_build
def build_expirations(request, org, size=None, settings=None):
    """Expiring passwords, tracked expirations and certificates
    (core.dashboard_panels._expiring_rows: each source filtered by the
    permission of its own page), within the customers in reach."""
    from core.dashboard_panels import _expiring_rows
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    dw = _dw()
    # The vault and monitoring sections' own gates, on top of the per-row
    # permission filter (_expiring_rows: vault_view / monitoring_view, which
    # orgs_with_perm already bounds by the technician's client scope).
    sources = {'password': dw.section_ok(request, 'vault_view'),
               'expiration': dw.section_ok(request, 'monitoring_view'),
               'ssl': dw.section_ok(request, 'monitoring_view')}
    rows = [r for r in _expiring_rows(org, request.user) if sources.get(r.kind)]
    rows.sort(key=lambda r: r.due)
    out = []
    for r in rows[:limit]:
        days = r.days_until
        right = 'expired' if (days is not None and days < 0) else ('today' if days == 0 else f'in {days}d')
        out.append(_item(r.title, sub=r.context, right=right,
                         right_tone='danger' if (days is not None and days <= 7) else 'warning',
                         url=r.url, icon=r.icon, tone='danger' if (days is not None and days < 0) else 'warning'))
    return {'rows': out, 'total': len(rows), 'more_url': _url('monitoring:expiration_list'),
            'empty': 'Nothing expires in the next 30 days.'}


# -- Recent customers -------------------------------------------------------------------

def gate_recent_customers(request):
    return _staff_view(request)


@scoped_build
def build_recent_customers(request, org, size=None, settings=None):
    from core.client_switcher import recent_clients
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    rows = [_item(o.name, url=_url('accounts:switch_organization', o.pk), icon='fa-building', tone='info')
            for o in recent_clients(request, limit=limit)]
    return {'rows': rows, 'total': len(rows), 'more_url': '', 'empty': 'No recently opened customers.'}


# -- Global View contracts and business overview (152.41) -----------------------------
#
# The contract renewals and billing widgets of a customer's dashboard read the
# selected customer only. These two read every customer the viewer reaches
# (core.dashboard_global.reach), each figure narrowed by the permission of the
# page it links to; a figure the viewer may not see is left out, never zero.
#
#   contracts ending / renewing   psa.Contract, active, end date in the
#                                 renewal window (accounts.client_workspace
#                                 .RENEWAL_WINDOW_DAYS) or passed; customers
#                                 holding contracts_view
#   monthly recurring revenue     the MRR forecast report's own figure
#                                 (reports.views.financial_reports
#                                 .mrr_forecast_report: reports_view_financial
#                                 across every customer, report_scope_ids,
#                                 reports.queries.monthly_amount, Decimal)
#   quotes awaiting the customer  psa.Quote sent, customers holding quotes_view
#   documents awaiting signature  contracts.ContractDocument open for signing,
#                                 contracts.permissions.scope

def _g_ids(request, perm):
    return _dg().org_ids_for(request, perm)


def _g_filter(qs, ids, field='organization'):
    qs = qs.filter(**{f'{field}__is_active': True})
    return qs if ids is None else qs.filter(**{f'{field}_id__in': sorted(ids)})


def gate_g_contracts(request):
    dw = _dw()
    return (_dg().gate_global(request) and dw.psa_on(request)
            and dw.path_ok(request, _url('psa:contract_list') or '/psa/contracts/')
            and _g_ids(request, 'contracts_view') != set())


def _g_contracts(request):
    from psa.models import Contract
    return _g_filter(Contract.objects.all(), _g_ids(request, 'contracts_view'))


def _contract_window(today):
    from accounts.client_workspace import RENEWAL_WINDOW_DAYS
    return RENEWAL_WINDOW_DAYS, today + timedelta(days=RENEWAL_WINDOW_DAYS)


def _contract_sub(k):
    return ' · '.join(x for x in (
        k.client_org.name if k.client_org_id else '', 'auto-renews' if k.auto_renew else 'ends') if x)


def _contract_row(k, today):
    past = k.end_date < today
    delta = (k.end_date - today).days
    right = 'ended' if past else ('today' if delta == 0 else f'in {delta}d')
    tone = 'danger' if past else ('info' if k.auto_renew else 'warning')
    return _item(k.name, sub=_contract_sub(k),
                 right=right, right_tone='danger' if past else ('' if k.auto_renew else 'warning'),
                 url=_url('psa:contract_detail', k.pk), icon='fa-file-contract', tone=tone)


@scoped_build
def build_g_contracts(request, org, size=None, settings=None):
    if org is not None:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Global View only.')
    limit = fit_rows(size, LIB_ROWS, LIB_MAX, default_h=5)
    today = timezone.localdate()
    days, until = _contract_window(today)
    qs = _g_contracts(request).filter(status='active')
    c = qs.aggregate(
        renewing=Count('id', filter=Q(auto_renew=True, end_date__gte=today, end_date__lte=until)),
        ending=Count('id', filter=Q(auto_renew=False, end_date__gte=today, end_date__lte=until)),
        lapsed=Count('id', filter=Q(end_date__lt=today)))
    rows = [_contract_row(k, today) for k in (qs.filter(end_date__isnull=False, end_date__lte=until)
                                               .select_related('client_org').order_by('end_date', 'pk')[:limit])]
    chips = [{'label': 'Ending', 'count': c['ending'], 'tone': 'warning'},
             {'label': 'Auto-renewing', 'count': c['renewing'], 'tone': 'info'},
             {'label': 'Past end date', 'count': c['lapsed'], 'tone': 'danger'}]
    return {'rows': rows, 'total': c['ending'] + c['renewing'] + c['lapsed'],
            'chips': [x for x in chips if x['count']], 'more_url': _url('psa:contract_list'),
            'empty': f'No active contract ends in the next {days} days.'}


def _g_mrr(request):
    """(Decimal MRR, contract count) as the MRR forecast report computes it,
    or None when the viewer may not open that report. Two queries (contracts,
    their bundle items)."""
    from decimal import Decimal
    from reports.access import scope_report_qs
    from reports.queries import monthly_amount
    if not _g_mrr_ok(request):
        return None
    from psa.models import Contract
    qs = scope_report_qs(request, Contract.objects.filter(status='active').exclude(billing_frequency='none'),
                         'client_org').prefetch_related('bundle_items')
    total, n = Decimal('0.00'), 0
    for k in qs.iterator(chunk_size=2000):
        m = monthly_amount(k)
        if m is not None:
            total += m
            n += 1
    return total.quantize(Decimal('0.01')), n


def _g_quotes_ok(request):
    return (_g_ids(request, 'quotes_view') != set()
            and _dw().path_ok(request, _url('psa:quote_list') or '/psa/quotes/'))


def _g_docs_ok(request):
    if not _dw().path_ok(request, _url('contracts:dashboard') or '/contracts/'):
        return False
    from contracts import permissions as cperms
    return bool(cperms.has_any(request.user, cperms.VIEW))


def _g_mrr_ok(request):
    from reports.access import has_msp_wide_perm
    return has_msp_wide_perm(request.user, 'reports_view_financial', legacy='staff')


def gate_g_business(request):
    """Global View, PSA on, and at least one of the figures open to the viewer."""
    if not (_dg().gate_global(request) and _dw().psa_on(request)):
        return False
    return _g_mrr_ok(request) or gate_g_contracts(request) or _g_quotes_ok(request) or _g_docs_ok(request)


def _g_business_contract_rows(request):
    today = timezone.localdate()
    days, until = _contract_window(today)
    c = _g_contracts(request).filter(status='active').aggregate(
        active=Count('id'), ending=Count('id', filter=Q(end_date__gte=today, end_date__lte=until)))
    return [_item('Active contracts', right=str(c['active']), url=_url('psa:contract_list'),
                  icon='fa-file-contract', tone='info'),
            _item(f'Contracts ending in {days} days', right=str(c['ending']),
                  right_tone='warning' if c['ending'] else '', url=_url('psa:contract_list'),
                  icon='fa-hourglass-half', tone='warning' if c['ending'] else 'neutral')]


def _g_docs_row(request):
    from contracts import permissions as cperms
    from contracts.models import ContractDocument as D
    docs = cperms.scope(D.objects.filter(status__in=D.OPEN_FOR_SIGNING), request.user)
    reach = _dg().reach(request)
    if reach is not None:
        docs = docs.filter(organization_id__in=sorted(reach))
    n = docs.count()
    return _item('Documents awaiting signature', right=str(n),
                 url=_url('contracts:dashboard', query='status=open'), icon='fa-file-signature',
                 tone='info' if n else 'neutral')


@scoped_build
def build_g_business(request, org, size=None, settings=None):
    if org is not None:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Global View only.')
    rows = []
    mrr = _g_mrr(request)
    if mrr is not None:
        rows.append(_item('Monthly recurring revenue', sub=f'{mrr[1]} recurring contracts',
                          right=f'{mrr[0]:,.2f}', url=_url('reports:mrr_forecast_report'),
                          icon='fa-arrow-trend-up', tone='success'))
    if gate_g_contracts(request):
        rows.extend(_g_business_contract_rows(request))
    if _g_quotes_ok(request):
        from psa.models import Quote
        n = _g_filter(Quote.objects.filter(status='sent'), _g_ids(request, 'quotes_view')).count()
        rows.append(_item('Quotes awaiting the customer', right=str(n),
                          url=_url('psa:quote_list', query='status=sent'), icon='fa-paper-plane',
                          tone='info' if n else 'neutral'))
    if _g_docs_ok(request):
        rows.append(_g_docs_row(request))
    return {'rows': rows, 'total': 0, 'chips': [], 'more_url': '',
            'empty': 'No business figures are available to your role.'}


# -- Registry entries ---------------------------------------------------------------------

def _lib(key, label, icon, gate, build, template=LIST_TPL, *, w=6, h=5, min_w=4, min_h=3, refresh=120,
         description='', scope='both'):
    return {'key': key, 'label': label, 'icon': icon, 'gate': gate, 'build': build, 'template': template,
            'min_w': min_w, 'min_h': min_h, 'default_w': w, 'default_h': h, 'refresh_seconds': refresh,
            'settings_schema': {}, 'size_aware': True, 'scope': scope, 'description': description,
            'assets': ('css/dashboard_widgets.css',)}


# The operational widgets' registration data (D1 registers them; the keys are
# the contract's 'attention', 'health', 'schedule').
CORE = (
    dict(_lib('attention', 'Needs attention', 'fa-bell', gate_attention, build_attention,
              'core/dashboard/_w_attention.html', w=10, h=8, min_w=6, min_h=4, refresh=60,
              description='Tickets that need someone to act, most urgent first.'),
         settings_schema=ATTENTION_SCHEMA),
    _lib('health', 'Client health', 'fa-heart-pulse', gate_health, build_health,
         'core/dashboard/_w_health.html', w=12, h=5, min_w=6, min_h=3, refresh=300,
         description='Customer health scores, lowest first.'),
    dict(_lib('schedule', "Today's schedule", 'fa-calendar-day', gate_schedule, build_schedule,
              'core/dashboard/_w_today.html', w=12, h=5, min_w=6, min_h=3, refresh=120,
              description='Appointments, visits, maintenance and deadlines still to come today.'),
         settings_schema=SCHEDULE_SCHEMA),
)

LIBRARY = [
    _lib('lib_my_tickets', 'My assigned tickets', 'fa-user-check', gate_my_tickets, build_my_tickets,
         description='Open tickets assigned to you, soonest deadline first.'),
    _lib('lib_ticket_trends', 'Ticket trends', 'fa-chart-column', gate_my_tickets, build_ticket_trends,
         'core/dashboard/_w_lib_trend.html', w=8,
         description='Tickets opened and closed per day, last 14 days.'),
    _lib('lib_workload', 'Technician workload', 'fa-people-group', gate_workload, build_workload, BARS_TPL,
         description='Open tickets per technician.'),
    _lib('lib_sla', 'SLA performance', 'fa-stopwatch', gate_my_tickets, build_sla_performance, BARS_TPL,
         description='Open tickets by SLA state.'),
    _lib('lib_monitoring', 'Monitoring health', 'fa-globe', gate_monitoring, build_monitoring,
         description='Monitors down or warning.'),
    _lib('lib_rmm_alerts', 'RMM alerts', 'fa-triangle-exclamation', gate_rmm, build_rmm,
         description='Active RMM alerts, most severe first.'),
    _lib('lib_backups', 'Backup health', 'fa-database', gate_backups, build_backups,
         description='Backup job results and open backup alerts.'),
    _lib('lib_security', 'Security alerts', 'fa-shield-halved', gate_security, build_security,
         description='Open security alerts, most severe first.'),
    _lib('lib_expirations', 'Upcoming expirations', 'fa-hourglass-half', gate_expirations, build_expirations,
         description='Passwords, tracked expirations and certificates expiring within 30 days.'),
    _lib('lib_approvals', 'Pending approvals', 'fa-circle-check', gate_approvals, build_approvals,
         description='Approvals waiting for you.'),
    _lib('lib_recent_customers', 'Recent customers', 'fa-clock-rotate-left', gate_recent_customers,
         build_recent_customers, description='Customers you opened recently.'),
    # 152.41: Global View versions of the contract renewals and billing widgets.
    _lib('lib_g_contracts', 'Contract renewals', 'fa-file-contract', gate_g_contracts, build_g_contracts,
         scope='global', refresh=300,
         description='Active contracts ending or auto-renewing soon, across your customers.'),
    _lib('lib_g_business', 'Business overview', 'fa-chart-line', gate_g_business, build_g_business,
         scope='global', refresh=300,
         description='Recurring revenue, contracts, quotes and documents awaiting signature, across your customers.'),
]

LIBRARY_KEYS = tuple(x['key'] for x in LIBRARY)


def entry(key):
    for x in CORE + tuple(LIBRARY):
        if x['key'] == key:
            return x
    return None


def render_context(key, request, org, size=None, settings=None):
    """Convenience for the host and tests: gate, then build. None when the
    gate refuses."""
    e = entry(key)
    if e is None:
        return None
    try:
        allowed = bool(e['gate'](request))
    except Exception:  # noqa: BLE001 — fail closed
        allowed = False
    if not allowed:
        return None
    return e['build'](request, org, size, clean_settings(settings, e['settings_schema']))


__all__ = ['gate_attention', 'build_attention', 'gate_health', 'build_health', 'gate_schedule',
           'build_schedule', 'LIBRARY', 'CORE', 'fit_rows', 'group_rows', 'render_context']
