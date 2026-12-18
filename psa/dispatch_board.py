"""Phase 114: data for the dispatch console (psa.views.dispatch_board).

Everything the board shows for one visible date range, read in a fixed number
of queries whatever the number of technicians, tickets and appointments
(core.tests.test_page_budgets):

* the range from the chosen view (day, work week, week, two weeks, month,
  agenda or a custom range) and the anchor date, with previous and next;
* the technicians, each with team, avatar, availability now, and per day the
  shifts, working hours, approved leave and holidays from the resourcing app,
  the capacity they give, the scheduled time and what remains;
* the appointments (psa.TicketAppointment) that overlap the range;
* the queue: open tickets in tabs (unassigned, assigned but unscheduled,
  overdue, due today, upcoming, SLA at risk, scheduled outside the range);
* the summary strip.

A ticket's due date and its appointments are kept apart: due dates appear as
markers, appointments as blocks. Only the customers where the viewer holds
``tickets_view`` are read. Nothing here writes, apart from the viewer's own
board preferences.
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Dict, List

from django.db.models import Count, Q
from django.utils import timezone


VIEWS = [
    ('day', 'Day'), ('workweek', 'Work week'), ('week', 'Week'), ('twoweeks', 'Two weeks'),
    ('month', 'Month'), ('agenda', 'Agenda'),
]
VIEW_KEYS = {k for k, _ in VIEWS} | {'custom'}
DENSITIES = ('compact', 'comfortable', 'detailed')
QUEUE_TABS = [
    ('unassigned', 'Unassigned'), ('unscheduled', 'Assigned, not scheduled'), ('overdue', 'Overdue'),
    ('due_today', 'Due today'), ('upcoming', 'Upcoming'), ('sla_risk', 'SLA at risk'),
    ('sla_forecast', 'Forecast at risk'), ('outside', 'Scheduled outside this range'),
]
QUEUE_SORTS = [('priority', 'Sort: priority'), ('due', 'Sort: due date'), ('created', 'Sort: oldest'),
               ('customer', 'Sort: customer')]
CARD_FIELDS = [
    ('number', 'Ticket number'), ('subject', 'Subject'), ('customer', 'Customer'), ('priority', 'Priority'),
    ('status', 'Status'), ('technician', 'Technician'), ('time', 'Start and end'), ('duration', 'Duration'),
    ('sla', 'SLA deadline'), ('mode', 'Remote or onsite'), ('site', 'Site'),
]
DEFAULT_CARD_FIELDS = ['number', 'subject', 'customer', 'priority', 'time', 'mode']
MAX_CUSTOM_DAYS = 62
QUEUE_LIMIT = 400
# Open tickets classified per board render; past this the counts say so.
OPEN_SCAN_LIMIT = 20000
DAY_START_HOUR, DAY_END_HOUR = 6, 20  # Day view axis unless work runs outside it
NOMINAL_DAY = (time(8), time(17))      # capacity for a technician with no schedule at all

# Preferences remembered per user (UserProfile.dispatch_preferences).
PREF_KEYS = ('view', 'density', 'weekends', 'hide_idle', 'completed', 'queue', 'queue_sort', 'queue_open',
             'queue_width', 'fields', 'tech', 'team', 'client', 'priority', 'status', 'mode', 'sla', 'group')
FILTER_KEYS = ('tech', 'team', 'client', 'priority', 'status', 'mode', 'sla', 'site', 'q')


# ---------------------------------------------------------------------------
# Range
# ---------------------------------------------------------------------------

@dataclass
class Range:
    view: str
    anchor: date
    start: date
    end: date            # inclusive
    days: List[date]     # visible columns (weekends possibly hidden)
    prev: date
    next: date
    label: str

    @property
    def span(self):
        return (self.end - self.start).days + 1


def _parse_date(value, default=None):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return default


def _add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def resolve_range(view, anchor, *, start=None, end=None, weekends=True) -> Range:
    view = view if view in VIEW_KEYS else 'week'
    monday = anchor - timedelta(days=anchor.weekday())
    if view == 'day':
        s, e, step = anchor, anchor, timedelta(days=1)
    elif view == 'workweek':
        s, e, step = monday, monday + timedelta(days=4), timedelta(days=7)
    elif view == 'week':
        s, e, step = monday, monday + timedelta(days=6), timedelta(days=7)
    elif view == 'twoweeks':
        s, e, step = monday, monday + timedelta(days=13), timedelta(days=14)
    elif view == 'month':
        s = anchor.replace(day=1)
        e = s.replace(day=calendar.monthrange(s.year, s.month)[1])
        step = None
    elif view == 'agenda':
        s, e, step = anchor, anchor + timedelta(days=13), timedelta(days=14)
    else:  # custom
        s = start or anchor
        e = end or s
        if e < s:
            s, e = e, s
        e = min(e, s + timedelta(days=MAX_CUSTOM_DAYS - 1))
        step = timedelta(days=(e - s).days + 1)
        anchor = s
    if step is None:
        prev, nxt = _add_months(s, -1), _add_months(s, 1)
    else:
        prev, nxt = anchor - step, anchor + step
    days = [s + timedelta(days=i) for i in range((e - s).days + 1)]
    if not weekends and view not in ('day', 'workweek', 'agenda'):
        days = [d for d in days if d.weekday() < 5] or days
    if view == 'day':
        label = f'{s:%A %B} {s.day}, {s.year}'
    elif view == 'month':
        label = f'{s:%B %Y}'
    elif s.year == e.year:
        label = f'{s:%b} {s.day} – {e:%b} {e.day}, {e.year}'
    else:
        label = f'{s:%b} {s.day}, {s.year} – {e:%b} {e.day}, {e.year}'
    return Range(view, anchor, s, e, days, prev, nxt, label)


def range_bounds(rng):
    """Aware datetimes [start, end) of the range in the current time zone."""
    tz = timezone.get_current_timezone()
    lo = datetime.combine(rng.start, time.min).replace(tzinfo=tz)
    hi = datetime.combine(rng.end + timedelta(days=1), time.min).replace(tzinfo=tz)
    return lo, hi


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

def _clean_pref(key, value):
    if key == 'view':
        return value if value in VIEW_KEYS - {'custom'} else None
    if key == 'density':
        return value if value in DENSITIES else None
    if key in ('weekends', 'hide_idle', 'completed', 'queue_open'):
        return bool(value) if isinstance(value, bool) else str(value) in ('1', 'true', 'on')
    if key == 'queue':
        return value if value in dict(QUEUE_TABS) else None
    if key == 'queue_sort':
        return value if value in dict(QUEUE_SORTS) else None
    if key == 'group':
        return value if value in ('', 'team') else None
    if key == 'queue_width':
        try:
            return max(240, min(640, int(value)))
        except (TypeError, ValueError):
            return None
    if key == 'fields':
        items = value if isinstance(value, list) else str(value).split(',')
        allowed = dict(CARD_FIELDS)
        return [f for f in items if f in allowed][:len(allowed)] or None
    if key in ('tech', 'team', 'client', 'priority', 'status'):
        items = value if isinstance(value, list) else str(value).split(',')
        return [int(v) for v in items if str(v).isdigit()][:50]
    if key == 'mode':
        return value if value in ('', 'remote', 'onsite') else None
    if key == 'sla':
        # 113.18: the shared SLA states (psa/ticket_filters.py); "none" from
        # older bookmarks reads as "no_sla".
        from psa.ticket_filters import clean_sla
        return clean_sla(value) if (value == '' or clean_sla(value)) else None
    return None


DEFAULT_PREFS = {'view': 'week', 'density': 'comfortable', 'weekends': True, 'hide_idle': False,
                 'completed': True, 'queue': 'unassigned', 'queue_sort': 'priority', 'queue_open': True,
                 'queue_width': 300, 'fields': DEFAULT_CARD_FIELDS, 'group': '',
                 'tech': [], 'team': [], 'client': [], 'priority': [], 'status': [], 'mode': '', 'sla': ''}


def load_prefs(user):
    stored = {}
    profile = getattr(user, 'profile', None)
    if profile is not None and isinstance(profile.dispatch_preferences, dict):
        stored = profile.dispatch_preferences
    prefs = dict(DEFAULT_PREFS)
    for k, v in stored.items():
        if k in PREF_KEYS:
            cleaned = _clean_pref(k, v)
            if cleaned is not None:
                prefs[k] = cleaned
    return prefs


def save_prefs(user, changes):
    profile = getattr(user, 'profile', None)
    if profile is None:
        return
    current = dict(profile.dispatch_preferences or {}) if isinstance(profile.dispatch_preferences, dict) else {}
    changed = False
    for k, v in changes.items():
        if k not in PREF_KEYS:
            continue
        cleaned = _clean_pref(k, v)
        if cleaned is None or current.get(k) == cleaned:
            continue
        current[k] = cleaned
        changed = True
    if changed:
        type(profile).objects.filter(pk=profile.pk).update(dispatch_preferences=current)
        profile.dispatch_preferences = current


def params_from_request(request):
    """Board settings: the query string where given, else the saved preferences.
    Saves what the query string changed (never the date)."""
    prefs = load_prefs(request.user)
    g = request.GET
    if g.get('reset') == '1':
        save_prefs(request.user, {k: DEFAULT_PREFS[k] for k in PREF_KEYS if k in DEFAULT_PREFS})
        prefs = dict(DEFAULT_PREFS)
    given = {}
    for k in PREF_KEYS:
        if k in g:
            raw = g.get(k)
            if k in ('tech', 'team', 'client', 'priority', 'status'):
                raw = [v for v in g.getlist(k) if v]
            elif k in ('weekends', 'hide_idle', 'completed'):
                raw = g.getlist(k)[-1]  # a checkbox after its hidden "0"
            cleaned = _clean_pref(k, raw)
            if cleaned is not None:
                given[k] = cleaned
    if g.get('view') == 'custom':
        given.pop('view', None)
    if given:
        save_prefs(request.user, given)
    prefs.update(given)
    if g.get('view') == 'custom':
        prefs['view'] = 'custom'
    prefs['date'] = _parse_date(g.get('date'), timezone.localdate())
    prefs['start'] = _parse_date(g.get('start'))
    prefs['end'] = _parse_date(g.get('end'))
    prefs['q'] = (g.get('q') or '').strip()[:100]
    site = g.get('site') or ''
    prefs['site'] = int(site) if site.isdigit() else None
    return prefs


# ---------------------------------------------------------------------------
# Building the board
# ---------------------------------------------------------------------------

@dataclass
class DayCell:
    day: date
    shifts: list = field(default_factory=list)
    windows: list = field(default_factory=list)   # [(start_dt, end_dt)] available time
    breaks: list = field(default_factory=list)    # [(start_dt, end_dt)] short gaps between windows (114.5)
    leave: str = ''
    holiday: str = ''
    conflict: str = ''
    capacity: int = 0                              # minutes
    scheduled: int = 0                             # minutes
    appointments: list = field(default_factory=list)
    due: list = field(default_factory=list)        # assigned tickets due this day, not scheduled then
    nonworking: bool = False
    nominal: bool = False                          # capacity assumed (no shifts or working hours)

    @property
    def break_labels(self):
        return [f'{timezone.localtime(a):%H:%M}–{timezone.localtime(b):%H:%M}' for a, b in self.breaks]

    @property
    def remaining(self):
        return self.capacity - self.scheduled

    @property
    def scheduled_h(self):
        return round(self.scheduled / 60, 1)

    @property
    def capacity_h(self):
        return round(self.capacity / 60, 1)

    @property
    def overbooked(self):
        return self.scheduled > self.capacity

    @property
    def load_pct(self):
        if self.capacity <= 0:
            return 100 if self.scheduled else 0
        return min(100, round(100 * self.scheduled / self.capacity))


def _minutes(a, b):
    return max(0, int((b - a).total_seconds() // 60))


def _clip(a, b, lo, hi):
    a, b = max(a, lo), min(b, hi)
    return (a, b) if b > a else None


def _priority_key(t):
    from psa.views import _dispatch_priority_key
    return _dispatch_priority_key(t)


def _initials(u):
    name = (u.get_full_name() or u.username or '?').strip()
    parts = [p for p in name.replace('.', ' ').replace('_', ' ').split() if p]
    return ''.join(p[0] for p in parts[:2]).upper() or '?'


class _LiteTicket:
    """The columns the queue needs to place and sort an open ticket."""
    __slots__ = ('pk', 'assigned_to_id', 'resolution_due_at', 'first_response_due_at', 'created_at',
                 'priority_key', 'org_name', 'sla_calendar_id', 'organization_id')

    def __init__(self, pk, assigned_to_id, resolution_due_at, first_response_due_at, created_at,
                 sort_order, org_name, sla_calendar_id=None, organization_id=None):
        self.pk, self.assigned_to_id = pk, assigned_to_id
        # 93.2: "at risk" is working time on the ticket's SLA calendar.
        self.sla_calendar_id, self.organization_id = sla_calendar_id, organization_id
        self.resolution_due_at, self.first_response_due_at = resolution_due_at, first_response_due_at
        self.created_at, self.org_name = created_at, org_name
        due = resolution_due_at or first_response_due_at
        # Same order as psa.views._dispatch_priority_key.
        self.priority_key = (9999 if sort_order is None else sort_order, due is None, due)


def _ticket_due(t):
    return t.resolution_due_at or t.first_response_due_at


def annotate_visit_progress(appts_qs):
    """115.9: each appointment's ticket checklist progress (`si_steps_done`
    of `si_steps_total` applicable steps, as service_intelligence.workflows
    .progress counts them) and its visit preparation (`si_prep_id`), as
    correlated subqueries of the appointment query itself — no query per
    card and no extra query for the board."""
    from django.db.models import IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce
    from psa.models import TicketChecklistItem
    from service_intelligence.models import VisitPreparation

    applicable = (TicketChecklistItem.objects.filter(ticket_id=OuterRef('ticket_id'), awaiting_branch=False)
                  .exclude(status=TicketChecklistItem.STATUS_NOT_APPLICABLE).order_by())

    def counted(qs):
        return Coalesce(Subquery(qs.values('ticket_id').annotate(n=Count('pk')).values('n')[:1],
                                 output_field=IntegerField()), 0)
    return appts_qs.annotate(
        si_steps_total=counted(applicable),
        si_steps_done=counted(applicable.filter(is_completed=True)),
        si_prep_id=Subquery(VisitPreparation.objects.filter(appointment_id=OuterRef('pk')).values('pk')[:1]),
    )


def build(request, prefs, *, can_assign, org=None):
    from accounts.permission_utils import filter_by_org_perm
    from psa.models import Ticket, TicketAppointment
    from psa.my_work import open_q
    from psa.visibility import is_msp_staff, msp_technicians

    now = timezone.now()
    today = timezone.localdate()
    rng = resolve_range(prefs['view'], prefs['date'], start=prefs.get('start'), end=prefs.get('end'),
                        weekends=prefs['weekends'])
    lo, hi = range_bounds(rng)
    tz = timezone.get_current_timezone()
    tickets = filter_by_org_perm(
        Ticket.objects.select_related('organization', 'priority', 'status', 'assigned_to', 'site'),
        request.user, 'tickets_view')
    if org is not None:
        tickets = tickets.filter(organization=org)
    if prefs['client']:
        tickets = tickets.filter(organization_id__in=prefs['client'])
    if prefs['priority']:
        tickets = tickets.filter(priority_id__in=prefs['priority'])
    if prefs['status']:
        tickets = tickets.filter(status_id__in=prefs['status'])
    if prefs.get('site'):
        tickets = tickets.filter(site_id=prefs['site'])
    if prefs['q']:
        q = prefs['q']
        tickets = tickets.filter(Q(ticket_number__icontains=q) | Q(subject__icontains=q)
                                 | Q(organization__name__icontains=q))
    if prefs['sla']:
        # 113.18: the same SLA states as the ticket list and saved queues
        # (psa/ticket_filters.py over psa.my_work's next-deadline column).
        from psa.my_work import annotate_activity
        from psa.ticket_filters import sla_q
        tickets = tickets.filter(pk__in=annotate_activity(Ticket.objects.all())
                                 .filter(sla_q(prefs['sla'], now=now)).values('pk'))

    # Appointments overlapping the range, on tickets in scope.
    appt_status = [TicketAppointment.STATUS_SCHEDULED]
    if prefs['completed']:
        appt_status.append(TicketAppointment.STATUS_COMPLETED)
    appts_qs = (TicketAppointment.objects
                .filter(status__in=appt_status, start__lt=hi, end__gt=lo, ticket__in=tickets)
                .select_related('ticket', 'ticket__organization', 'ticket__priority', 'ticket__status',
                                'technician', 'site'))
    if prefs['mode']:
        appts_qs = appts_qs.filter(mode=prefs['mode'])
    appts_qs = annotate_visit_progress(appts_qs)
    appts = list(appts_qs.order_by('start')[:2000])

    # Open tickets: every one in scope is classified from a few columns, so the
    # queue counts are exact; full rows are loaded only for the cards shown and
    # the due markers (114.4).
    open_qs = tickets.filter(open_q())
    lite = [_LiteTicket(*row) for row in open_qs.order_by('-created_at').values_list(
        'pk', 'assigned_to_id', 'resolution_due_at', 'first_response_due_at', 'created_at',
        'priority__sort_order', 'organization__name', 'sla_calendar_id',
        'organization_id')[:OPEN_SCAN_LIMIT + 1]]
    open_scan_capped = len(lite) > OPEN_SCAN_LIMIT
    del lite[OPEN_SCAN_LIMIT:]
    # Upcoming scheduled appointments of those tickets, anywhere in time (one query).
    future = {}
    for tid, start, end in (TicketAppointment.objects
                            .filter(ticket__in=open_qs, status=TicketAppointment.STATUS_SCHEDULED,
                                    end__gte=now - timedelta(days=1))
                            .values_list('ticket_id', 'start', 'end')):
        future.setdefault(tid, []).append((start, end))

    # Queue tabs, sorted, with their full sizes.
    in_range_tickets = {a.ticket_id for a in appts if a.status == TicketAppointment.STATUS_SCHEDULED}
    # "SLA at risk" is the ticket list's at-risk state (psa/ticket_filters.py):
    # one definition, so the tab and ?sla=at_risk always hold the same tickets.
    from psa.my_work import annotate_activity
    from psa.ticket_filters import sla_q
    at_risk_ids = set(annotate_activity(Ticket.objects.filter(pk__in=[t.pk for t in lite]))
                      .filter(sla_q('at_risk', now=now)).values_list('pk', flat=True)) if lite else set()
    # 93.8: "Forecast at risk" — on track by that window, but the assignee's
    # queued work ahead is more than the working time left (psa.sla_forecast,
    # one query for the assignees' queues). Its own tab, so the at-risk tab
    # keeps matching ?sla=at_risk; the forecast only labels tickets in scope.
    from psa.sla_forecast import forecast as sla_forecast
    forecasts = sla_forecast({t.assigned_to_id for t in lite if t.assigned_to_id}, now=now) if lite else {}
    lite_buckets = {k: [] for k, _ in QUEUE_TABS}
    for t in lite:
        due = _ticket_due(t)
        upcoming_appts = [x for x in future.get(t.pk, []) if x[1] >= now]
        if not t.assigned_to_id:
            lite_buckets['unassigned'].append(t)
        elif not upcoming_appts:
            lite_buckets['unscheduled'].append(t)
        if due and due < now:
            lite_buckets['overdue'].append(t)
        elif due and timezone.localtime(due).date() == today:
            lite_buckets['due_today'].append(t)
        elif due and due <= now + timedelta(days=7):
            lite_buckets['upcoming'].append(t)
        if t.pk in at_risk_ids:
            lite_buckets['sla_risk'].append(t)
        elif t.pk in forecasts:
            lite_buckets['sla_forecast'].append(t)
        if upcoming_appts and t.pk not in in_range_tickets:
            lite_buckets['outside'].append(t)
    sort = prefs['queue_sort']
    queue_totals = {}
    for k, items in lite_buckets.items():
        if sort == 'due':
            items.sort(key=lambda t: (_ticket_due(t) is None, _ticket_due(t) or now))
        elif sort == 'created':
            items.sort(key=lambda t: t.created_at)
        elif sort == 'customer':
            items.sort(key=lambda t: ((t.org_name or '').lower(), t.priority_key))
        else:
            items.sort(key=lambda t: t.priority_key)
        queue_totals[k] = len(items)
        del items[QUEUE_LIMIT:]

    # Full rows: the cards shown, plus assigned tickets due on a visible day.
    lo_day, hi_day = timezone.localtime(lo).date(), timezone.localtime(hi).date()
    wanted = {t.pk for items in lite_buckets.values() for t in items}
    wanted.update(t.pk for t in lite if t.assigned_to_id and _ticket_due(t)
                  and lo_day <= timezone.localtime(_ticket_due(t)).date() <= hi_day)
    full = {t.pk: t for t in (Ticket.objects.filter(pk__in=wanted)
                              .select_related('organization', 'priority', 'status', 'assigned_to', 'site'))}
    open_tickets = [full[t.pk] for t in lite if t.pk in full]
    for t in full.values():
        t.sla_forecast = forecasts.get(t.pk)

    # Technicians: every MSP technician for a dispatcher; otherwise those with work in view.
    techs = {}
    technician_pool = None
    if can_assign:
        technician_pool = list(msp_technicians().select_related('profile'))
        for u in technician_pool:
            techs[u.pk] = u
    for a in appts:
        if a.technician_id and a.technician_id not in techs:
            techs[a.technician_id] = a.technician
    for t in open_tickets:
        if t.assigned_to_id and t.assigned_to_id not in techs:
            techs[t.assigned_to_id] = t.assigned_to
    users = list(techs.values())
    from django.contrib.auth.models import User
    team_rows = list(User.groups.through.objects.filter(user_id__in=[u.pk for u in users])
                     .select_related('group').values_list('user_id', 'group_id', 'group__name'))
    teams_of = {}
    for uid, gid, gname in team_rows:
        teams_of.setdefault(uid, []).append((gid, gname))
    all_teams = sorted({(gid, gname) for _, gid, gname in team_rows}, key=lambda x: x[1].lower())
    if prefs['tech']:
        users = [u for u in users if u.pk in prefs['tech']]
    if prefs['team']:
        users = [u for u in users if any(g in prefs['team'] for g, _ in teams_of.get(u.pk, []))]

    # Schedules for every technician at once (resourcing.shifts.ShiftBook + week_grid).
    grid = {}
    book = None
    try:
        from resourcing.shifts import ShiftBook, week_grid
        book = ShiftBook(users)
        for row in week_grid(users, rng.start, rng.span, book=book):
            grid[row['user'].pk] = {c['day']: c for c in row['cells']}
    except Exception:  # noqa: BLE001 — resourcing is optional
        book = None
    from .my_work import open_by_status_id_q
    open_counts = dict(Ticket.objects.filter(open_by_status_id_q(), assigned_to_id__in=[u.pk for u in users])
                       .values_list('assigned_to_id').annotate(n=Count('id')).values_list('assigned_to_id', 'n'))

    rows = []
    by_tech_day: Dict[tuple, DayCell] = {}
    visible = set(rng.days)
    from resourcing.shifts import user_tz
    for u in users:
        hours = book._hours.get(u.pk, []) if book is not None else []
        # 114.12: working hours are wall-clock times in the technician's own
        # profile time zone, as every scheduling check reads them.
        utz = user_tz(u)
        cells = []
        for d in rng.days:
            info = grid.get(u.pk, {}).get(d, {})
            cell = DayCell(day=d)
            day_lo = datetime.combine(d, time.min).replace(tzinfo=tz)
            day_hi = day_lo + timedelta(days=1)
            shifts = [s for s in info.get('shifts', []) if not s.on_call]
            cell.shifts = [s.label for s in info.get('shifts', [])]
            if shifts:
                cell.windows = [w for w in (_clip(s.starts_at, s.ends_at, day_lo, day_hi) for s in shifts) if w]
            elif hours:
                cell.windows = [(datetime.combine(d, h.start_time).replace(tzinfo=utz),
                                 datetime.combine(d, h.end_time).replace(tzinfo=utz))
                                for h in hours if h.weekday == d.weekday() and h.end_time > h.start_time]
            elif not (book is not None and book.has_schedule(u, on=d)):
                if d.weekday() < 5:
                    cell.windows = [(datetime.combine(d, NOMINAL_DAY[0]).replace(tzinfo=tz),
                                     datetime.combine(d, NOMINAL_DAY[1]).replace(tzinfo=tz))]
                cell.nominal = True
            if info.get('leave'):
                lr = info['leave'][0]
                cell.leave = lr.get_leave_type_display()
                if not getattr(lr, 'is_half_day', False):
                    cell.windows = []
            if info.get('holiday'):
                cell.holiday = info['holiday'].name
                cell.windows = []
            cell.conflict = info.get('conflict', '')
            from resourcing.shifts import breaks_between
            cell.breaks = breaks_between(cell.windows)
            cell.capacity = sum(_minutes(a, b) for a, b in cell.windows)
            if getattr(info.get('leave', [None])[0] if info.get('leave') else None, 'is_half_day', False):
                cell.capacity //= 2
            cell.nonworking = not cell.windows
            cells.append(cell)
            by_tech_day[(u.pk, d)] = cell
        is_tech = bool(u.is_active and is_msp_staff(u))
        current = None
        available_now = False
        if book is not None and is_tech:
            current = book.shift_at(u, now)
            try:
                available_now = book.is_working(u, now)
            except Exception:  # noqa: BLE001
                available_now = False
            if today in visible and by_tech_day.get((u.pk, today)) and (
                    by_tech_day[(u.pk, today)].leave or by_tech_day[(u.pk, today)].holiday):
                available_now = False
        profile = getattr(u, 'profile', None)
        avatar = ''
        if profile is not None and getattr(profile, 'avatar', None):
            try:
                avatar = profile.avatar.url
            except ValueError:
                avatar = ''
        rows.append({
            'tech': u, 'is_tech': is_tech, 'cells': cells, 'initials': _initials(u), 'avatar': avatar,
            'name': u.get_full_name() or u.username,
            'teams': [n for _, n in teams_of.get(u.pk, [])],
            'team_ids': [g for g, _ in teams_of.get(u.pk, [])],
            'shift_now': current.label if current else '', 'available_now': available_now,
            'open_tickets': open_counts.get(u.pk, 0),
            # Shown when the technician's zone differs from the board's now.
            'tz_name': (str(utz) if now.astimezone(utz).utcoffset() != now.astimezone(tz).utcoffset() else ''),
        })

    # Place appointments into technician days (split across midnight).
    unplaced = []
    for a in appts:
        placed = False
        d = timezone.localtime(a.start).date()
        last = timezone.localtime(a.end - timedelta(microseconds=1)).date()
        while d <= last:
            cell = by_tech_day.get((a.technician_id, d))
            if cell is not None:
                day_lo = datetime.combine(d, time.min).replace(tzinfo=tz)
                seg = _clip(a.start, a.end, day_lo, day_lo + timedelta(days=1))
                if seg:
                    cell.appointments.append(a)
                    if a.status == TicketAppointment.STATUS_SCHEDULED:
                        cell.scheduled += _minutes(*seg)
                    placed = True
            d += timedelta(days=1)
        if not placed:
            unplaced.append(a)

    # Appointment overlaps for the same technician (conflict highlight).
    overlapping = set()
    by_tech = {}
    for a in appts:
        if a.status == TicketAppointment.STATUS_SCHEDULED and a.technician_id:
            by_tech.setdefault(a.technician_id, []).append(a)
    for items in by_tech.values():
        items.sort(key=lambda x: x.start)
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if b.start >= a.end:
                    break
                overlapping.update((a.pk, b.pk))

    # Due markers: assigned open tickets due on a visible day with no
    # appointment that day for that technician.
    appt_days = {(a.ticket_id, timezone.localtime(a.start).date()) for a in appts}
    for t in open_tickets:
        due = _ticket_due(t)
        if not (due and t.assigned_to_id):
            continue
        d = timezone.localtime(due).date()
        cell = by_tech_day.get((t.assigned_to_id, d))
        if cell is not None and (t.pk, d) not in appt_days:
            cell.due.append(t)
    for r in rows:
        for c in r['cells']:
            c.appointments.sort(key=lambda a: a.start)
            c.due.sort(key=_priority_key)
        r['capacity'] = sum(c.capacity for c in r['cells'])
        r['scheduled'] = sum(c.scheduled for c in r['cells'])
        r['remaining'] = r['capacity'] - r['scheduled']
        r['utilization'] = round(100 * r['scheduled'] / r['capacity']) if r['capacity'] else 0
        r['scheduled_h'], r['capacity_h'], r['remaining_h'] = (
            round(r['scheduled'] / 60, 1), round(r['capacity'] / 60, 1), round(r['remaining'] / 60, 1))
        r['overbooked'] = any(c.overbooked for c in r['cells'])
        r['leave_days'] = [c.day for c in r['cells'] if c.leave]
        r['appointment_count'] = sum(len(c.appointments) for c in r['cells'])
        r['idle'] = not r['appointment_count'] and not any(c.due for c in r['cells'])
    if prefs['hide_idle']:
        rows = [r for r in rows if not r['idle']]
    rows.sort(key=lambda r: (not r['is_tech'], r['name'].lower()))
    groups = []
    if prefs['group'] == 'team':
        seen = {}
        for r in rows:
            key = r['teams'][0] if r['teams'] else 'No team'
            seen.setdefault(key, []).append(r)
        groups = [{'name': k, 'rows': v} for k, v in sorted(seen.items(), key=lambda kv: (kv[0] == 'No team', kv[0]))]
    else:
        groups = [{'name': '', 'rows': rows}]

    # Queue.
    buckets = {k: [full[t.pk] for t in items if t.pk in full] for k, items in lite_buckets.items()}
    next_appt = {tid: min(x[0] for x in v if x[1] >= now) for tid, v in future.items()
                 if any(x[1] >= now for x in v)}

    # Summary strip.
    today_cells = [c for r in rows if r['is_tech'] for c in r['cells'] if c.day == today]
    tech_rows = [r for r in rows if r['is_tech']]
    capacity = sum(r['capacity'] for r in tech_rows)
    scheduled = sum(r['scheduled'] for r in tech_rows)
    summary = {
        'unassigned': queue_totals['unassigned'], 'unscheduled': queue_totals['unscheduled'],
        'scheduled_today': sum(1 for c in today_cells for a in c.appointments if a.status == 'scheduled'),
        'overdue': queue_totals['overdue'], 'sla_risk': queue_totals['sla_risk'],
        'sla_forecast': queue_totals['sla_forecast'],
        'available': sum(1 for r in tech_rows if r['available_now']),
        'overbooked': sum(1 for r in tech_rows if r['overbooked']),
        'capacity_pct': round(100 * scheduled / capacity) if capacity else 0,
        'scheduled_hours': round(scheduled / 60, 1), 'capacity_hours': round(capacity / 60, 1),
        'technicians': len(tech_rows),
    }

    # Day view time axis.
    axis_start, axis_end = DAY_START_HOUR, DAY_END_HOUR
    if rng.view == 'day':
        for r in rows:
            for c in r['cells']:
                for a in c.appointments:
                    ls, le = timezone.localtime(a.start), timezone.localtime(a.end)
                    if ls.date() == rng.start:
                        axis_start = min(axis_start, ls.hour)
                    if le.date() == rng.start:
                        axis_end = max(axis_end, le.hour + (1 if le.minute else 0))
                    else:
                        axis_end = 24
                for w0, w1 in c.windows:
                    axis_start = min(axis_start, timezone.localtime(w0).hour)
                    w1l = timezone.localtime(w1)
                    axis_end = max(axis_end, 24 if w1l.date() != rng.start else w1l.hour + (1 if w1l.minute else 0))
        axis_end = min(24, max(axis_end, axis_start + 1))

    return {
        'range': rng, 'rows': rows, 'groups': groups, 'appointments': appts, 'unplaced': unplaced,
        'overlapping': overlapping, 'queue': buckets, 'queue_totals': queue_totals,
        'open_scan_capped': open_scan_capped, 'next_appt': next_appt, 'summary': summary,
        'teams': all_teams, 'today': today, 'now': now, 'axis': (axis_start, axis_end),
        'range_bounds': (lo, hi),
        # Every MSP technician (a dispatcher's board only): the skill ranking
        # reuses it instead of reading the same users again.
        'technician_pool': technician_pool,
    }


def place_in_axis(start, end, day, axis):
    """Left offset and width (percent) of [start, end) on a Day view axis."""
    tz = timezone.get_current_timezone()
    a0 = datetime.combine(day, time.min).replace(tzinfo=tz) + timedelta(hours=axis[0])
    a1 = datetime.combine(day, time.min).replace(tzinfo=tz) + timedelta(hours=axis[1])
    seg = _clip(start, end, a0, a1)
    if not seg:
        return None
    total = (a1 - a0).total_seconds()
    left = (seg[0] - a0).total_seconds() / total * 100
    width = (seg[1] - seg[0]).total_seconds() / total * 100
    return round(left, 3), round(max(width, 0.6), 3)
