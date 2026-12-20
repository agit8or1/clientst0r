"""Dispatch board, travel, assignment and heatmap."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from ..models import Ticket
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import get_object_or_404, render
from django.http import JsonResponse
from audit.models import AuditLog
from core.tenancy import is_cross_tenant_user
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from core.decorators import require_write
from ._common import _can_assign, _client_ip, _eligible_assignees, _scoped_ticket_qs, _staff_or_403, logger


# ---------------------------------------------------------------------------
# Dispatch board — weekly grid of assigned tickets per tech
# ---------------------------------------------------------------------------


def _dispatch_priority_key(ticket):
    """
    Phase 11.1: dispatch sort key — most urgent first.

    Combines (a) the priority's ``sort_order`` (lower = higher priority;
    P1 typically 0) and (b) the soonest applicable due timestamp. Tickets
    with no due date sink to the bottom within their priority band via
    a sentinel "has-no-due" flag in the sort tuple (avoids needing a
    far-future datetime sentinel and the tz-handling that goes with it).
    """
    sort_order = ticket.priority.sort_order if ticket.priority_id else 9999
    due = ticket.resolution_due_at or ticket.first_response_due_at
    # Tuple: (priority, no_due_flag, due). False sorts before True so
    # tickets WITH a due date come first within the priority band.
    return (sort_order, due is None, due)


def _dispatch_conflicts(tech_user, ticket):
    """
    Phase 11.2: returns a list of one-line conflict warnings for
    assigning ``ticket`` to ``tech_user``. Empty list = no conflicts.
    The caller (dispatch_assign / dispatch_board) decides whether to
    block, warn, or pass through.

    Conflicts checked:
      - **PTO**: approved ``resourcing.LeaveRequest`` covering the
        ticket's due date.
      - **Calendar overlap**: another open ticket already assigned to
        the same tech with a due date inside a ±2-hour window.
    """
    warnings = []
    if tech_user is None:
        return warnings

    due = ticket.resolution_due_at or ticket.first_response_due_at
    if due is None:
        return warnings  # no due date → no schedulable conflict

    # PTO check via resourcing.LeaveRequest. Wrapped in try/except so the
    # poller / dispatch view doesn't break if resourcing isn't installed
    # in a slim deployment.
    try:
        from resourcing.models import LeaveRequest
        from resourcing.shifts import user_tz
        # Leave is booked on the technician's local days, as the router reads it.
        target_date = due.astimezone(user_tz(tech_user)).date()
        if LeaveRequest.is_user_on_leave(tech_user, target_date):
            warnings.append(
                f'PTO conflict: {tech_user.username} is on approved leave on '
                f'{target_date.isoformat()}'
            )
    except Exception:  # noqa: BLE001 — resourcing may be absent
        pass

    # Shift schedule: a technician with a weekly schedule who is not on a
    # shift when the ticket is due. Technicians without one are not checked.
    try:
        from resourcing.shifts import has_schedule, shift_at, user_tz
        local_due = due.astimezone(user_tz(tech_user))
        if has_schedule(tech_user, on=local_due.date()) and shift_at(tech_user, due) is None:
            warnings.append(
                f'Shift conflict: {tech_user.username} has no scheduled shift at '
                f'{local_due.strftime("%a %H:%M")}'
            )
    except Exception:  # noqa: BLE001 — resourcing may be absent
        pass

    # Calendar overlap. Window = ±2 hours. Excludes the ticket itself
    # and any closed/cancelled tickets.
    from datetime import timedelta
    overlap_start = due - timedelta(hours=2)
    overlap_end = due + timedelta(hours=2)
    other_qs = (
        Ticket.objects
        .filter(assigned_to=tech_user)
        .exclude(pk=ticket.pk)
        .filter(status__is_terminal=False)
        .select_related('status')
    )
    for other in other_qs:
        other_due = other.resolution_due_at or other.first_response_due_at
        if other_due and overlap_start <= other_due <= overlap_end:
            warnings.append(
                f'Calendar conflict: {tech_user.username} also on '
                f'{other.ticket_number} due {other_due.strftime("%H:%M %Z")}'.rstrip()
            )
    return warnings


def _dispatch_geo(rows, open_unassigned):
    """Attach `position` to each technician row and return ({ticket_pk:
    'tech · 3.1 mi · ~8 min'}, enabled). Straight-line estimates only; never
    raises."""
    try:
        from field_ops import geo_dispatch
        cfg = geo_dispatch.load_settings()
        if not cfg.enabled:
            return {}, False
        techs = [r['tech'] for r in rows if r['is_tech']]
        pos = geo_dispatch.positions(techs, cfg=cfg)
        for r in rows:
            r['position'] = pos.get(r['tech'].pk)
        located = [r['tech'] for r in rows if r.get('position') is not None]
        out = {}
        if located:
            for t in open_unassigned[:200]:
                point = geo_dispatch.site_point(t)
                if point is None:
                    continue
                best = min(((u, geo_dispatch.estimate(pos[u.pk], point, cfg)) for u in located),
                           key=lambda r: (r[1].distance_km, r[0].pk))
                out[t.pk] = f'{best[0].username} · {best[1].label}'
        return out, True
    except Exception:  # noqa: BLE001 — geo is advisory
        logger.exception('dispatch geo lookup failed')
        return {}, False


@login_required
@require_psa_enabled
def dispatch_travel(request, ticket_number):
    """JSON travel estimates from each technician's last shared position to
    the ticket's site. Staff dispatchers only. Straight-line by default; with
    `?road=1` and a routing server configured by the administrator, the five
    nearest are refined through it. Never exposed to customers."""
    _staff_or_403(request)
    org = get_request_organization(request)
    qs = Ticket.objects.select_related('organization', 'site')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    if not _can_assign(request, ticket.organization):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Not allowed to dispatch this ticket.')
    from field_ops import geo_dispatch
    cfg = geo_dispatch.load_settings()
    if not cfg.enabled:
        return JsonResponse({'enabled': False, 'site': None, 'technicians': []})
    from psa.visibility import msp_technicians
    ranked, missing, point = geo_dispatch.nearest(ticket, list(msp_technicians()), cfg=cfg)
    if point is None:
        return JsonResponse({'enabled': True, 'site': None, 'technicians': [],
                             'error': 'The ticket has no site with coordinates.'})
    road = request.GET.get('road') == '1'
    pos = geo_dispatch.positions([u for u, _ in ranked], cfg=cfg) if road else {}
    out = []
    for i, (u, est) in enumerate(ranked):
        if road and i < 5:
            est = geo_dispatch.road_estimate(pos[u.pk], point, cfg)
        out.append({'user_id': u.pk, 'username': u.username, **est.as_dict()})
    AuditLog.log(user=request.user, action='read', organization=ticket.organization,
                 object_type='psa.Ticket', object_id=ticket.pk, object_repr=ticket.ticket_number,
                 description=f'Travel estimates viewed for {ticket.ticket_number}'
                             + (' (road estimates)' if road else ''), path=request.path)
    return JsonResponse({'enabled': True, 'site': point[2], 'technicians': out,
                         'without_position': len(missing)})


# 117.136: steps of dispatch_board, moved out of the view unchanged.

def _dispatch_queue_tickets(db, board):
    """The queue's tickets once each, tagged with their tabs and next appointment."""
    queue = board['queue']
    queue_tickets = []
    seen = set()
    tabs_of = {}
    for key, _label in db.QUEUE_TABS:
        for t in queue[key]:
            tabs_of.setdefault(t.pk, []).append(key)
            if t.pk not in seen:
                seen.add(t.pk)
                queue_tickets.append(t)
    for t in queue_tickets:
        t.queue_tabs = ' '.join(tabs_of[t.pk])
        t.next_appointment = board['next_appt'].get(t.pk)
    return queue_tickets


def _dispatch_skill_rankings(board, queue_tickets):
    try:
        from resourcing.views import RankingFacts, rank_techs_for_ticket
        facts = RankingFacts(pool=board.get('technician_pool'))
        skill_rankings = {t.pk: rank_techs_for_ticket(t, facts=facts)[:5] for t in queue_tickets[:200]}
    except Exception:  # noqa: BLE001 — advisory
        skill_rankings = {}
    return skill_rankings


def _dispatch_place_day_blocks(db, rows, axis):
    for r in rows:
        for c in r['cells']:
            c.blocks = []
            for a in c.appointments:
                pos = db.place_in_axis(a.start, a.end, c.day, axis)
                if pos:
                    c.blocks.append({'a': a, 'left': pos[0], 'width': pos[1]})
            c.free = []
            for w0, w1 in c.windows:
                pos = db.place_in_axis(w0, w1, c.day, axis)
                if pos:
                    c.free.append({'left': pos[0], 'width': pos[1]})
            c.break_blocks = []
            for (b0, b1), label in zip(c.breaks, c.break_labels):
                pos = db.place_in_axis(b0, b1, c.day, axis)
                if pos:
                    c.break_blocks.append({'left': pos[0], 'width': pos[1], 'label': label})


def _dispatch_month_weeks(board, rng, prefs):
    from datetime import timedelta
    month_weeks = []
    by_day = {}
    for a in board['appointments']:
        by_day.setdefault(timezone.localtime(a.start).date(), []).append(a)
    start = rng.start - timedelta(days=rng.start.weekday())
    d = start
    while d <= rng.end or d.weekday() != 0:
        if d.weekday() == 0:
            month_weeks.append([])
        if prefs['weekends'] or d.weekday() < 5:
            month_weeks[-1].append({'day': d, 'in_month': d.month == rng.start.month,
                                    'appointments': by_day.get(d, [])})
        d += timedelta(days=1)
    return month_weeks


def _dispatch_agenda(board, rows, rng):
    by_day = {}
    for a in board['appointments']:
        by_day.setdefault(timezone.localtime(a.start).date(), []).append(a)
    due_by_day = {}
    for r in rows:
        for c in r['cells']:
            for t in c.due:
                due_by_day.setdefault(c.day, []).append(t)
    agenda = [{'day': d, 'appointments': by_day.get(d, []), 'due': due_by_day.get(d, [])}
              for d in rng.days]
    return agenda


def _ticket_suggestions(t, skill_rankings, can_assign):
    return [{'id': r['user'].pk, 'name': r['user'].username, 'score': r['score'],
             'reasons': list(r.get('reasons', []))[:3]}
            for r in skill_rankings.get(t.pk, [])] if can_assign else []


def _ticket_due(t):
    due = t.resolution_due_at or t.first_response_due_at
    return due.isoformat() if due else ''


def _dispatch_ticket_json(t, skill_rankings, nearest_by_ticket, can_assign):
    return {
        'number': t.ticket_number, 'subject': t.subject, 'customer': t.organization.name,
        'org': t.organization_id,
        'priority': t.priority.code if t.priority_id else '', 'status': t.status.name if t.status_id else '',
        'priority_id': t.priority_id or 0, 'status_id': t.status_id or 0,
        'assignee': t.assigned_to_id or 0, 'site': t.site_id or 0,
        'site_name': t.site.name if t.site_id else '',
        'due': _ticket_due(t), 'url': reverse('psa:ticket_detail', args=[t.ticket_number]),
        'description': (t.description or '')[:400],
        'suggest': _ticket_suggestions(t, skill_rankings, can_assign),
        'nearest': nearest_by_ticket.get(t.pk, ''),
    }


def _dispatch_tickets_json(queue_tickets, board, skill_rankings, nearest_by_ticket, can_assign):
    """Data for the scheduling dialog and the quick-view drawer."""
    tickets_json = {}
    for t in queue_tickets + [a.ticket for a in board['appointments']]:
        if t.ticket_number in tickets_json:
            continue
        tickets_json[t.ticket_number] = _dispatch_ticket_json(t, skill_rankings, nearest_by_ticket, can_assign)
    return tickets_json


def _dispatch_sites(queue_tickets, board):
    from django.db.models import Q
    sites = {}
    org_ids = {t.organization_id for t in queue_tickets} | {a.organization_id for a in board['appointments']}
    if org_ids:
        from locations.models import Location
        for loc in (Location.objects.filter(Q(organization_id__in=org_ids) | Q(organization__isnull=True))
                    .only('id', 'name', 'organization_id').order_by('name')[:1000]):
            sites.setdefault(loc.organization_id or 0, []).append({'id': loc.pk, 'name': loc.name})
    return sites


@login_required
@require_psa_enabled
def dispatch_board(request):
    """
    Dispatch console (Phase 114): technicians against a date range in Day, Work
    week, Week, Two weeks, Month or Agenda view, appointments as blocks, due
    dates as markers, and a ticket queue on the right (unassigned, assigned
    but unscheduled, overdue, due today, upcoming, SLA at risk, scheduled
    outside the range). Data: psa.dispatch_board.build; changes go through
    psa.dispatch (scheduling) and psa:dispatch_assign (assignment only).

    Technicians only: it lists every ticket of the customers the viewer holds
    tickets_view for (internal ones too) and the technicians' workload.
    Context kept from the earlier board: rows (tech, is_tech), overdue,
    sla_burn, unassigned_by_day (one lane: the unassigned queue),
    unassigned_open_count, skill_rankings, nearest_by_ticket, geo_enabled.
    """
    _staff_or_403(request)
    from datetime import timedelta
    from core.models import Organization
    from .. import dispatch_board as db
    from .. import ticket_workspace as tw
    from ..my_work import open_q

    org = get_request_organization(request)
    can_assign = _can_assign(request, org)
    prefs = db.params_from_request(request)
    board = db.build(request, prefs, can_assign=can_assign, org=org)
    rows = board['rows']
    queue = board['queue']
    queue_tickets = _dispatch_queue_tickets(db, board)

    # Geo-aware dispatch (opt-in per technician, off unless switched on).
    nearest_by_ticket, geo_enabled = {}, False
    if can_assign:
        nearest_by_ticket, geo_enabled = _dispatch_geo(rows, [t for t in queue['unassigned']])

    # Phase 2.3 — skill ranking for the queue's cards (advisory).
    skill_rankings = _dispatch_skill_rankings(board, queue_tickets) if can_assign and queue_tickets else {}

    technicians = tw.decorate_assign(request, queue['unassigned']) if can_assign else []
    unassigned_qs = _scoped_ticket_qs(request).filter(open_q(), assigned_to__isnull=True)
    unassigned_url = reverse('psa:ticket_list') + '?view=unassigned'
    if org is not None:
        unassigned_qs = unassigned_qs.filter(organization=org)
        unassigned_url += f'&client={org.pk}'

    rng = board['range']
    axis = board['axis']
    if rng.view == 'day':
        _dispatch_place_day_blocks(db, rows, axis)
    month_weeks = _dispatch_month_weeks(board, rng, prefs) if rng.view == 'month' else []
    agenda = _dispatch_agenda(board, rows, rng) if rng.view == 'agenda' else []

    # Data for the scheduling dialog and the quick-view drawer.
    tickets_json = _dispatch_tickets_json(queue_tickets, board, skill_rankings, nearest_by_ticket, can_assign)
    appts_json = {a.pk: {'id': a.pk, 'ticket': a.ticket.ticket_number, 'technician': a.technician_id or 0,
                         'start': timezone.localtime(a.start).isoformat(),
                         'end': timezone.localtime(a.end).isoformat(), 'mode': a.mode, 'site': a.site_id or 0,
                         'notes': a.notes, 'version': a.version, 'status': a.status,
                         # 115.9: checklist progress and visit preparation (annotated, no extra query).
                         'steps': [getattr(a, 'si_steps_done', 0), getattr(a, 'si_steps_total', 0)],
                         'prep': getattr(a, 'si_prep_id', None) or 0}
                  for a in board['appointments']}
    sites = _dispatch_sites(queue_tickets, board)
    # Filter choices, and the quick view's status and priority lists (114.6).
    # Closing goes through the ticket page's close-out (summary, checklist).
    from ..models import TicketPriority, TicketStatus
    priorities = list(TicketPriority.objects.order_by('sort_order'))
    statuses = list(TicketStatus.objects.filter(is_terminal=False).order_by('name'))
    board_json = {
        'priorities': [{'id': p.pk, 'label': f'{p.code} {p.name}'.strip()} for p in priorities],
        'statuses': [{'id': st.pk, 'label': st.name} for st in statuses],
        'tickets': tickets_json, 'appointments': appts_json, 'sites': sites,
        'technicians': [{'id': r['tech'].pk, 'name': r['name'], 'is_tech': r['is_tech']} for r in rows],
        'view': rng.view, 'axis': list(axis), 'start': rng.start.isoformat(), 'end': rng.end.isoformat(),
        'can_assign': can_assign, 'stamp': timezone.now().isoformat(),
        'urls': {
            'create': reverse('psa:dispatch_appointment_create'),
            'update': reverse('psa:dispatch_appointment_update', args=[0]),
            'unschedule': reverse('psa:dispatch_appointment_unschedule', args=[0]),
            'undo': reverse('psa:dispatch_appointment_undo', args=[0]),
            'assign': reverse('psa:dispatch_assign'), 'changes': reverse('psa:dispatch_changes'),
            'prefs': reverse('psa:dispatch_prefs'),
            'action': reverse('psa:ticket_quick_action', args=['__T__']),
            'visit_prepare': reverse('service_intelligence:visit_prepare', args=['__T__', 0]),
            'visit_sheet': reverse('service_intelligence:visit_sheet', args=['__T__', 0]),
        },
        'prefs': {'queue_width': prefs['queue_width'], 'queue_open': prefs['queue_open']},
    }

    from django.http import QueryDict
    base_q = QueryDict(mutable=True)
    for key in ('view', 'start', 'end'):
        if request.GET.get(key) and (key == 'view' or rng.view == 'custom'):
            base_q[key] = request.GET[key]
    if prefs['q']:
        base_q['q'] = prefs['q']

    def nav_url(d):
        q = base_q.copy()
        q['date'] = d.isoformat()
        if rng.view == 'custom':
            span = rng.span
            q['start'] = d.isoformat()
            q['end'] = (d + timedelta(days=span - 1)).isoformat()
        return '?' + q.urlencode()

    # Customer filter choices: the customers already on the board (no query),
    # plus any still selected in the filter.
    seen_orgs = {t.organization_id: t.organization for t in queue_tickets}
    seen_orgs.update({a.organization_id: a.ticket.organization for a in board['appointments']})
    missing = set(prefs['client']) - set(seen_orgs)
    if missing:
        seen_orgs.update({o.pk: o for o in Organization.objects.filter(pk__in=missing)})
    clients = sorted(seen_orgs.values(), key=lambda o: o.name.lower())

    today = board['today']
    monday = today - timedelta(days=today.weekday())
    filters_active = any(prefs[k] for k in ('tech', 'team', 'client', 'priority', 'status', 'mode', 'sla')) \
        or bool(prefs['q']) or bool(prefs.get('site')) or prefs['hide_idle']
    from urllib.parse import urlencode as _urlencode
    from .. import ticket_filters as tf
    list_query = _urlencode(tf.to_query({
        'client': prefs['client'], 'site': [prefs['site']] if prefs.get('site') else [],
        'status': prefs['status'], 'priority': prefs['priority'], 'sla': prefs['sla']}))
    ctx = {
        'sla_states': tf.SLA_STATES, 'list_query': list_query,
        'board': board, 'range': rng, 'prefs': prefs, 'board_tz': timezone.get_current_timezone_name(), 'views': db.VIEWS, 'queue_tabs': [
            {'key': k, 'label': lbl, 'count': board['queue_totals'][k], 'shown': len(queue[k])}
            for k, lbl in db.QUEUE_TABS],
        'queue_limit': db.QUEUE_LIMIT, 'open_scan_capped': board['open_scan_capped'],
        'open_scan_limit': db.OPEN_SCAN_LIMIT,
        'queue_tickets': queue_tickets, 'queue_sorts': db.QUEUE_SORTS, 'card_fields': db.CARD_FIELDS,
        'densities': db.DENSITIES, 'summary': board['summary'], 'groups': board['groups'],
        'teams': board['teams'], 'overlapping': board['overlapping'], 'axis_hours': list(range(axis[0], axis[1])),
        'month_weeks': month_weeks, 'agenda': agenda, 'filters_active': filters_active,
        # Not 'nav': base.html's {% nav_state as nav %} overwrites that name.
        'dnav': {'prev': nav_url(rng.prev), 'next': nav_url(rng.next), 'today': nav_url(today),
                'this_week': f'?view=week&date={monday.isoformat()}',
                'next_week': f'?view=week&date={(monday + timedelta(days=7)).isoformat()}',
                'prev_week': f'?view=week&date={(monday - timedelta(days=7)).isoformat()}'},
        'priorities': priorities,
        'statuses': statuses,
        'clients': clients,
        'board_json': board_json,
        # Kept from the earlier board (tests, other callers).
        'technicians': technicians, 'unassigned_open_count': unassigned_qs.count(),
        'unassigned_url': unassigned_url, 'days': rng.days, 'rows': rows,
        'unassigned_by_day': [queue['unassigned']], 'unassigned_other': [],
        'overdue': queue['overdue'], 'sla_burn': queue['sla_risk'], 'can_assign': can_assign,
        'skill_rankings': skill_rankings, 'nearest_by_ticket': nearest_by_ticket, 'geo_enabled': geo_enabled,
    }
    template = 'psa/_dispatch_board_body.html' if request.GET.get('partial') == '1' else 'psa/dispatch_board.html'
    return render(request, template, ctx)


@login_required
@require_psa_enabled
def dispatch_changes(request):
    """Whether anything on the board changed since `since` (ISO time): an
    appointment or a ticket in the viewer's scope. The board polls this and
    reloads only its body when something did."""
    _staff_or_403(request)
    from datetime import datetime as _dt
    from accounts.permission_utils import filter_by_org_perm
    from ..models import TicketAppointment
    try:
        since = _dt.fromisoformat(request.GET.get('since', ''))
    except ValueError:
        return JsonResponse({'changed': True, 'stamp': timezone.now().isoformat()})
    if timezone.is_naive(since):
        since = timezone.make_aware(since)
    tickets = filter_by_org_perm(Ticket.objects.all(), request.user, 'tickets_view')
    org = get_request_organization(request)
    if org is not None:
        tickets = tickets.filter(organization=org)
    from ..models import TicketChecklistItem
    changed = (TicketAppointment.objects.filter(updated_at__gt=since, ticket__in=tickets).exists()
               or tickets.filter(updated_at__gt=since).exists()
               # 115.9: cards show checklist progress.
               or TicketChecklistItem.objects.filter(updated_at__gt=since, ticket__in=tickets).exists())
    return JsonResponse({'changed': changed, 'stamp': timezone.now().isoformat()})


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def dispatch_prefs(request):
    """Save the viewer's own board display settings (queue width, queue open)."""
    _staff_or_403(request)
    from .. import dispatch_board as db
    db.save_prefs(request.user, {k: request.POST[k] for k in ('queue_width', 'queue_open', 'queue', 'density')
                                 if k in request.POST})
    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# Dispatch board — drag-and-drop reassignment endpoint
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def dispatch_assign(request):
    """
    JSON endpoint hit by the dispatch board's drag-and-drop handler.
    POST: ticket_number, assignee (user pk or 'unassigned').
    Defence-in-depth: re-checks the ticket is in scope for the user's
    current org filter.
    """
    from django.http import JsonResponse
    from django.contrib.auth.models import User
    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    tn = (request.POST.get('ticket_number') or '').strip()
    assignee = (request.POST.get('assignee') or '').strip()
    if not tn:
        return JsonResponse({'error': 'ticket_number required'}, status=400)
    try:
        ticket = qs.get(ticket_number=tn)
    except Ticket.DoesNotExist:
        return JsonResponse({'error': 'ticket not found'}, status=404)
    # Admin-level assignment check — staff/superuser, or org admin/owner of
    # the TICKET's org (not just the requester's currently-selected org).
    if not _can_assign(request, ticket.organization):
        return JsonResponse({'error': 'forbidden'}, status=403)
    old_assignee = ticket.assigned_to
    if assignee in ('', 'unassigned'):
        ticket.assigned_to = None
    else:
        try:
            target = User.objects.get(pk=int(assignee), is_active=True)
        except (User.DoesNotExist, ValueError):
            return JsonResponse({'error': 'invalid assignee'}, status=400)
        # Target must be an MSP technician.
        eligible_ids = set(
            _eligible_assignees(ticket.organization).values_list('id', flat=True)
        )
        if target.id not in eligible_ids:
            return JsonResponse({'error': 'assignee is not an MSP technician'}, status=400)
        ticket.assigned_to = target
    ticket.save(update_fields=['assigned_to', 'updated_at'])
    # Phase 11.2: PTO + calendar conflict warnings. Computed AFTER the
    # save so the new tech is the one being checked. We don't block —
    # the dispatcher made an explicit decision; the warnings surface as
    # advisory chips in the response.
    conflict_warnings = _dispatch_conflicts(ticket.assigned_to, ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=(
            f'Dispatch DnD: {ticket.ticket_number} reassigned '
            f'from {old_assignee or "unassigned"} → {ticket.assigned_to or "unassigned"}'
            + (f' [conflicts: {"; ".join(conflict_warnings)}]'
               if conflict_warnings else '')
        ),
        ip_address=_client_ip(request), path=request.path,
    )
    return JsonResponse({
        'ok': True,
        'ticket_number': ticket.ticket_number,
        'assigned_to': ticket.assigned_to.username if ticket.assigned_to else '',
        'assigned_to_id': ticket.assigned_to_id or 0,
        'conflict_warnings': conflict_warnings,  # 11.2: empty list when no conflicts
    })


@login_required
@require_psa_enabled
def dispatch_heatmap(request):
    """
    Phase 11.3: per-tech / per-day load heatmap.

    Aggregates open tickets by (assigned_to, due_date) over a 14-day
    window — including 7 days back (already overdue) and
    7 days forward. Cells render with color intensity proportional to
    ticket count so dispatchers can see distribution at a glance.

    Tenant scope: same as ``dispatch_board`` — current org only, all
    tickets when superuser/staff in global view.
    """
    _staff_or_403(request)  # technician workload; never shown to customers
    from datetime import date, timedelta
    from psa.visibility import is_msp_staff

    org = get_request_organization(request)
    qs = Ticket.objects.select_related('assigned_to', 'priority', 'status')
    # Open load only: closed/resolved tickets are not workload.
    qs = qs.filter(closed_at__isnull=True, status__is_terminal=False)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()

    today = timezone.localdate()
    days = [today + timedelta(days=i) for i in range(-7, 8)]  # ±7 days

    # Aggregate: counts[user_id][date] = ticket_count
    counts: dict[int, dict[date, int]] = {}
    techs: dict[int, object] = {}
    max_count = 0

    for t in qs.order_by('-created_at')[:2000]:
        if not t.assigned_to_id:
            continue
        due = t.resolution_due_at or t.first_response_due_at
        if not due:
            continue
        d_local = timezone.localtime(due).date() if hasattr(due, 'date') else due
        if d_local not in days:
            continue
        techs[t.assigned_to_id] = t.assigned_to
        bucket = counts.setdefault(t.assigned_to_id, {})
        bucket[d_local] = bucket.get(d_local, 0) + 1
        if bucket[d_local] > max_count:
            max_count = bucket[d_local]

    # Build rows: list of dicts with tech + per-day cells, sorted by username.
    rows = []
    for tech in sorted(techs.values(), key=lambda u: (u.username or '').lower()):
        bucket = counts.get(tech.id, {})
        cells = []
        for d in days:
            count = bucket.get(d, 0)
            # Intensity 0..4 — bucketize the count into one of 5 shade classes
            # the template renders as background-color CSS.
            if count == 0:
                intensity = 0
            elif max_count <= 1:
                intensity = 4 if count else 0
            else:
                intensity = min(4, 1 + int((count - 1) * 4 / max(1, max_count - 1)))
            cells.append({
                'date': d,
                'count': count,
                'intensity': intensity,
                'is_today': d == today,
                'is_past': d < today,
            })
        rows.append({'tech': tech, 'is_tech': bool(tech.is_active and is_msp_staff(tech)),
                     'cells': cells})

    return render(request, 'psa/dispatch_heatmap.html', {
        'days': days,
        'rows': rows,
        'today': today,
        'max_count': max_count,
    })
