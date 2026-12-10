"""The weekly shift schedule, read by dispatch, on-call and routing.

A technician's shifts come from ShiftAssignment rows naming them directly or
naming a team (auth.Group) they belong to. Shift times are wall-clock times
in the technician's profile time zone; a shift whose end is at or before its
start finishes the next day.

Availability, in one place (`availability_problem`):
  * approved leave on the day                         -> unavailable
  * the technician has a shift schedule               -> available only
                                                         during a shift
  * otherwise, WorkingHours rows                      -> as before
  * neither                                           -> available

Technicians without any shift assignment behave exactly as before this
feature, so upgrades change nothing until a schedule is entered.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import List, Optional

from django.db.models import Q
from django.utils import timezone


@dataclass
class Shift:
    template: object
    assignment: object
    starts_at: datetime
    ends_at: datetime

    @property
    def on_call(self):
        return bool(self.template.is_on_call)

    @property
    def team_id(self):
        return self.assignment.team_id

    @property
    def label(self):
        return f'{self.template.name} {self.template.start_time:%H:%M}–{self.template.end_time:%H:%M}'


def user_tz(user, fallback=''):
    from zoneinfo import ZoneInfo
    name = getattr(getattr(user, 'profile', None), 'timezone', '') or fallback
    try:
        return ZoneInfo(name) if name else timezone.get_default_timezone()
    except Exception:  # noqa: BLE001
        return timezone.get_default_timezone()


def _team_ids(user):
    return list(user.groups.values_list('pk', flat=True))


def assignments_qs(user):
    from .models import ShiftAssignment
    return (ShiftAssignment.objects
            .filter(Q(user=user) | Q(team_id__in=_team_ids(user)))
            .filter(template__is_active=True)
            .select_related('template', 'team'))


def has_schedule(user, on=None) -> bool:
    """Has any shift assignment that has not ended by `on` (default today)."""
    on = on or timezone.localdate()
    return assignments_qs(user).filter(Q(effective_until__isnull=True) | Q(effective_until__gte=on)).exists()


def shifts_on(user, day: date, *, rows=None, tz=None) -> List[Shift]:
    """Shifts that start on `day` (the technician's local date)."""
    tz = tz or user_tz(user)
    rows = rows if rows is not None else list(assignments_qs(user))
    out = []
    for a in rows:
        if not a.covers(day):
            continue
        t = a.template
        start = datetime.combine(day, t.start_time, tzinfo=tz)
        end_day = day + timedelta(days=1) if t.overnight else day
        end = datetime.combine(end_day, t.end_time, tzinfo=tz)
        out.append(Shift(template=t, assignment=a, starts_at=start, ends_at=end))
    out.sort(key=lambda s: (s.starts_at, s.template.name))
    return out


def shift_at(user, when=None, *, rows=None) -> Optional[Shift]:
    """The shift running at `when`, including one that began the day before."""
    when = when or timezone.now()
    tz = user_tz(user)
    local_day = when.astimezone(tz).date()
    rows = rows if rows is not None else list(assignments_qs(user))
    for day in (local_day, local_day - timedelta(days=1)):
        for s in shifts_on(user, day, rows=rows, tz=tz):
            if s.starts_at <= when < s.ends_at:
                return s
    return None


def on_call_shift(user, when=None, team_id=None) -> Optional[Shift]:
    """A running on-call shift. A team-assigned shift counts for that team
    only (when the caller names one); a shift assigned to the technician
    directly counts for every team, like OnCallShift with no team."""
    when = when or timezone.now()
    rows = [a for a in assignments_qs(user) if a.template.is_on_call]
    if not rows:
        return None
    s = shift_at(user, when, rows=rows)
    if s is None:
        return None
    if team_id and s.team_id and int(s.team_id) != int(team_id):
        return None
    return s


def _working_hours_problem(user, local):
    from .models import WorkingHours
    rows = list(WorkingHours.objects.filter(user=user, is_active=True))
    if rows:
        t = local.time()
        if not any(r.weekday == local.weekday() and r.start_time <= t < r.end_time for r in rows):
            return 'outside their working hours'
    return None


# Breaks (roadmap 114.5): a gap of up to BREAK_MAX between two working windows
# on the same day — split working hours (09:00–12:00 and 13:00–17:00) or two
# shifts. Longer gaps are a split day, shown as plain non-working time.
BREAK_MAX = timedelta(hours=3)


def breaks_between(windows, max_gap=BREAK_MAX):
    """[(start, end)] gaps between the given working windows (any order, may
    overlap) that are at most `max_gap` long."""
    out = []
    end = None
    for s, e in sorted(windows):
        if end is not None and s > end and s - end <= max_gap:
            out.append((end, s))
        end = e if end is None else max(end, e)
    return out


def working_windows(user, day: date, *, tz=None):
    """The technician's working windows starting on `day`: their shifts (not
    on-call) when they have a schedule that day, else their working hours."""
    from .models import WorkingHours
    tz = tz or user_tz(user)
    if has_schedule(user, on=day):
        return [(s.starts_at, s.ends_at) for s in shifts_on(user, day, tz=tz) if not s.on_call]
    return [(datetime.combine(day, h.start_time, tzinfo=tz), datetime.combine(day, h.end_time, tzinfo=tz))
            for h in WorkingHours.objects.filter(user=user, is_active=True, weekday=day.weekday())
            if h.end_time > h.start_time]


def breaks_during(user, start, end):
    """Breaks of the technician that [start, end) runs into, as local
    (start, end) pairs."""
    tz = user_tz(user)
    out = []
    day = start.astimezone(tz).date()
    last = (end - timedelta(microseconds=1)).astimezone(tz).date()
    while day <= last:
        for b0, b1 in breaks_between(working_windows(user, day, tz=tz)):
            if b0 < end and start < b1:
                out.append((b0, b1))
        day += timedelta(days=1)
    return out


def availability_problem(user, when=None, *, tz_fallback='') -> Optional[str]:
    """None when the technician is available at `when`, else why not."""
    from .models import LeaveRequest
    when = when or timezone.now()
    local = when.astimezone(user_tz(user, tz_fallback))
    if LeaveRequest.is_user_on_leave(user, local.date()):
        return 'on approved leave today'
    if has_schedule(user, on=local.date()):
        if shift_at(user, when) is None:
            return 'outside their scheduled shifts'
        return None
    return _working_hours_problem(user, local)


def is_working(user, when=None, *, book=None) -> bool:
    """Shift-aware "on shift now", ignoring leave. Falls back to the
    WorkingHours rule (no rows = always working). `book`: a ShiftBook that
    already holds this user's rows (same answer, no queries)."""
    when = when or timezone.now()
    if book is not None:
        return book.is_working(user, when)
    if has_schedule(user, on=when.astimezone(user_tz(user)).date()):
        return shift_at(user, when) is not None
    return _working_hours_problem(user, when.astimezone(user_tz(user))) is None


class ShiftBook:
    """The shift assignments and working hours of several technicians, read
    in a fixed number of queries (113.7: dispatch and skill ranking used to
    read them once per technician, and per ticket). Each method gives the
    same answer as the per-user function it is named after, from the
    preloaded rows: the same filters, applied row by row, in the same order
    (ShiftAssignment's and WorkingHours' model ordering)."""

    def __init__(self, users):
        from django.contrib.auth import get_user_model

        from .models import ShiftAssignment, WorkingHours
        self.users = list(users)
        ids = [u.pk for u in self.users]
        self.teams = {pk: set() for pk in ids}
        through = get_user_model().groups.through
        for uid, gid in through.objects.filter(user_id__in=ids).values_list('user_id', 'group_id'):
            self.teams[uid].add(gid)
        all_teams = set().union(*self.teams.values()) if self.teams else set()
        rows = list(ShiftAssignment.objects
                    .filter(Q(user_id__in=ids) | Q(team_id__in=all_teams))
                    .filter(template__is_active=True)
                    .select_related('template', 'team'))
        self._rows = {pk: [a for a in rows if a.user_id == pk or (a.team_id is not None and a.team_id in self.teams[pk])]
                      for pk in ids}
        self._hours = {pk: [] for pk in ids}
        for wh in WorkingHours.objects.filter(user_id__in=ids, is_active=True):
            self._hours.setdefault(wh.user_id, []).append(wh)

    def rows(self, user):
        """list(assignments_qs(user))."""
        return list(self._rows.get(user.pk, []))

    def has_schedule(self, user, on=None) -> bool:
        on = on or timezone.localdate()
        return any(a.effective_until is None or a.effective_until >= on for a in self._rows.get(user.pk, []))

    def shift_at(self, user, when=None):
        return shift_at(user, when, rows=self.rows(user))

    def working_hours_problem(self, user, local):
        rows = self._hours.get(user.pk, [])
        if rows:
            t = local.time()
            if not any(r.weekday == local.weekday() and r.start_time <= t < r.end_time for r in rows):
                return 'outside their working hours'
        return None

    def is_working(self, user, when=None) -> bool:
        when = when or timezone.now()
        tz = user_tz(user)
        if self.has_schedule(user, on=when.astimezone(tz).date()):
            return self.shift_at(user, when) is not None
        return self.working_hours_problem(user, when.astimezone(tz)) is None


# ---------------------------------------------------------------------------
# Weekly grid (schedule page + dispatch)
# ---------------------------------------------------------------------------

def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_grid(users, start: date, days: int = 7, *, book=None):
    """Rows of {'user', 'cells': [{'day', 'shifts', 'leave', 'pending_leave',
    'holiday', 'conflict'}]} for the schedule page.

    `conflict` is the plain-language PTO clash: a shift scheduled on a day the
    technician has approved leave (or a pending request, flagged softer)."""
    from .models import Holiday, LeaveRequest
    end = start + timedelta(days=days - 1)
    users = list(users)
    leave = {}
    for lr in (LeaveRequest.objects.filter(user__in=users, status__in=('approved', 'pending'),
                                           start_date__lte=end, end_date__gte=start)):
        leave.setdefault(lr.user_id, []).append(lr)
    holidays = {}
    for h in Holiday.objects.filter(organization__isnull=True, calendar__isnull=True):
        holidays.setdefault((h.date.month, h.date.day) if h.is_recurring_yearly else h.date, h)
    rows = []
    for u in users:
        rows_for_user = book.rows(u) if book is not None else list(assignments_qs(u))
        tz = user_tz(u)
        cells = []
        for i in range(days):
            day = start + timedelta(days=i)
            shifts = shifts_on(u, day, rows=rows_for_user, tz=tz)
            approved = [lr for lr in leave.get(u.pk, []) if lr.status == 'approved'
                        and lr.start_date <= day <= lr.end_date]
            pending = [lr for lr in leave.get(u.pk, []) if lr.status == 'pending'
                       and lr.start_date <= day <= lr.end_date]
            holiday = holidays.get(day) or holidays.get((day.month, day.day))
            conflict = ''
            if shifts and approved:
                conflict = f'Scheduled while on approved {approved[0].get_leave_type_display().lower()}'
            elif shifts and pending:
                conflict = f'Pending {pending[0].get_leave_type_display().lower()} request on a scheduled day'
            elif shifts and holiday:
                conflict = f'Scheduled on {holiday.name}'
            cells.append({'day': day, 'shifts': shifts, 'leave': approved, 'pending_leave': pending,
                          'holiday': holiday, 'conflict': conflict})
        rows.append({'user': u, 'cells': cells,
                     'conflicts': sum(1 for c in cells if c['conflict'])})
    return rows


def pto_conflicts(user, start: date, end: date) -> List[str]:
    """Plain-language list of scheduled days that clash with leave."""
    rows = week_grid([user], start, (end - start).days + 1)
    return [f'{c["day"].isoformat()}: {c["conflict"]}' for c in rows[0]['cells'] if c['conflict']]
