"""Working-time calendars for SLA clocks (roadmap 93.1, 93.2, 93.5).

A calendar says when the SLA clock runs: working hours per weekday in one time
zone, minus holidays. ``WorkingTime`` is the pure arithmetic (no database):

* ``add(start, delta)``      the moment ``delta`` of working time after ``start``
* ``between(a, b)``          the working time inside ``[a, b]``
* ``is_working(moment)``     whether the clock runs at ``moment``

Every window is built from local wall-clock times in the calendar's zone and
converted to UTC per day, so daylight-saving changes come out right: an 8×5
day stays eight hours on the day the clocks change, and an around-the-clock
calendar counts real elapsed time (23 hours on the spring-forward day, 25 on
the fall-back day).

Where a ticket's calendar comes from (``resolve_calendar``), most specific
first:

1. the active contract's coverage schedule for the ticket's priority (93.5,
   for example 24×7 for priority 1 while the rest of the contract is 8×5);
2. the active contract's calendar;
3. the customer's calendar, else the nearest parent customer's;
4. the install default calendar.

With none of those the clock runs around the clock, as it always did: an
install that never sets up a calendar keeps the behaviour it had.

Holidays reuse ``resourcing.Holiday``: a shared holiday (no calendar) applies
to every calendar that observes shared holidays — the install-wide ones (no
customer) for every ticket, a customer's own ones for that customer's tickets;
a holiday linked to a calendar applies to that calendar only.
"""
from __future__ import annotations

import threading
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from typing import Dict, Iterable, List, Optional, Tuple

from django.utils import timezone

WEEKDAYS = [(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'),
            (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')]
MAX_DAYS = 3700  # ~10 years: an SLA target never needs more
ZERO = timedelta(0)


# ---------------------------------------------------------------------------
# Weekly hours: {"0": [["08:00", "17:00"]], ...}, Monday = 0, "24:00" allowed
# ---------------------------------------------------------------------------

def parse_hhmm(value) -> Optional[int]:
    """Minutes after midnight for 'HH:MM' (00:00–24:00), else None."""
    try:
        hh, mm = str(value).strip().split(':')
        hh, mm = int(hh), int(mm)
    except (ValueError, AttributeError):
        return None
    if not (0 <= mm < 60) or not (0 <= hh <= 24) or (hh == 24 and mm):
        return None
    return hh * 60 + mm


def format_hhmm(minutes: int) -> str:
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def weekly_errors(raw) -> List[str]:
    """Problems with a weekly-hours map, as sentences for the settings form."""
    errors = []
    if not isinstance(raw, dict):
        return ['Working hours are not in the expected format.']
    names = dict(WEEKDAYS)
    for key, ranges in raw.items():
        try:
            day = int(key)
        except (TypeError, ValueError):
            errors.append(f'Unknown weekday "{key}".')
            continue
        if day not in names:
            errors.append(f'Unknown weekday "{key}".')
            continue
        spans = []
        for pair in ranges or []:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                errors.append(f'{names[day]}: a time range needs a start and an end.')
                continue
            start, end = parse_hhmm(pair[0]), parse_hhmm(pair[1])
            if start is None or end is None:
                errors.append(f'{names[day]}: times are written HH:MM between 00:00 and 24:00.')
                continue
            if end <= start:
                errors.append(f'{names[day]}: {pair[0]}–{pair[1]} must end after it starts.')
                continue
            spans.append((start, end))
        spans.sort()
        for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
            if b0 < a1:
                errors.append(f'{names[day]}: {format_hhmm(a0)}–{format_hhmm(a1)} and '
                              f'{format_hhmm(b0)}–{format_hhmm(b1)} overlap.')
    return errors


def normalize_weekly(raw) -> Dict[int, List[Tuple[int, int]]]:
    """{weekday: [(start_min, end_min), ...]} sorted and merged; invalid
    entries are dropped (the settings form refuses them first)."""
    out: Dict[int, List[Tuple[int, int]]] = {}
    if not isinstance(raw, dict):
        return out
    for key, ranges in raw.items():
        try:
            day = int(key)
        except (TypeError, ValueError):
            continue
        if not 0 <= day <= 6:
            continue
        spans = []
        for pair in ranges or []:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                continue
            start, end = parse_hhmm(pair[0]), parse_hhmm(pair[1])
            if start is None or end is None or end <= start:
                continue
            spans.append((start, end))
        spans.sort()
        merged: List[Tuple[int, int]] = []
        for s, e in spans:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        if merged:
            out[day] = merged
    return out


def weekly_summary(raw) -> str:
    """'Mon–Fri 08:00–17:00' style one-liner for lists and the ticket page."""
    weekly = normalize_weekly(raw)
    if not weekly:
        return 'No working hours'
    short = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    groups: List[Tuple[List[int], str]] = []
    for day in range(7):
        spans = weekly.get(day)
        if not spans:
            continue
        text = ', '.join(f'{format_hhmm(s)}–{format_hhmm(e)}' for s, e in spans)
        if groups and groups[-1][1] == text and groups[-1][0][-1] == day - 1:
            groups[-1][0].append(day)
        else:
            groups.append(([day], text))
    parts = []
    for days, text in groups:
        label = short[days[0]] if len(days) == 1 else f'{short[days[0]]}–{short[days[-1]]}'
        parts.append(f'{label} {text}')
    return '; '.join(parts)


def zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name) if name else timezone.get_default_timezone()
    except Exception:  # noqa: BLE001 — an unknown zone falls back to the install's
        return timezone.get_default_timezone()


# ---------------------------------------------------------------------------
# Working-time arithmetic
# ---------------------------------------------------------------------------

@dataclass
class WorkingTime:
    """When the SLA clock runs. Pure Python; see the module docstring."""
    tz: object
    weekly: Dict[int, List[Tuple[int, int]]] = field(default_factory=dict)
    holidays: frozenset = frozenset()           # exact dates
    recurring: frozenset = frozenset()          # (month, day) every year
    always_open: bool = False
    name: str = ''
    calendar_id: Optional[int] = None
    _cache: dict = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def around_the_clock(cls):
        return cls(tz=dt_timezone.utc, always_open=True, name='Around the clock')

    @property
    def wall_clock(self) -> bool:
        """True when every moment counts (24×7, or no working hours at all,
        which a calendar can't be saved with — never stop the clock forever)."""
        return self.always_open or not self.weekly

    def is_holiday(self, d: date) -> bool:
        return d in self.holidays or (d.month, d.day) in self.recurring

    def windows(self, d: date) -> List[Tuple[datetime, datetime]]:
        """The working windows of local date `d`, as aware UTC datetimes."""
        hit = self._cache.get(d)
        if hit is not None:
            return hit
        out = []
        if not self.is_holiday(d):
            midnight = datetime.combine(d, time(0))
            for s, e in self.weekly.get(d.weekday(), ()):
                ws = (midnight + timedelta(minutes=s)).replace(tzinfo=self.tz).astimezone(dt_timezone.utc)
                we = (midnight + timedelta(minutes=e)).replace(tzinfo=self.tz).astimezone(dt_timezone.utc)
                if we > ws:
                    out.append((ws, we))
        if len(self._cache) > 4000:
            self._cache.clear()
        self._cache[d] = out
        return out

    def _local_date(self, moment: datetime) -> date:
        return moment.astimezone(self.tz).date()

    def is_working(self, moment: datetime) -> bool:
        if self.wall_clock:
            return True
        return any(ws <= moment < we for ws, we in self.windows(self._local_date(moment)))

    def add(self, start: datetime, delta: timedelta) -> datetime:
        """The moment `delta` of working time after `start`. A deadline that
        uses up a window exactly lands on that window's end."""
        # Absolute arithmetic: adding to a datetime in a DST zone would add
        # wall-clock time.
        start = start.astimezone(dt_timezone.utc)
        if delta <= ZERO:
            return start
        if self.wall_clock:
            return start + delta
        remaining = delta
        d = self._local_date(start)
        for _ in range(MAX_DAYS):
            for ws, we in self.windows(d):
                if we <= start:
                    continue
                s = max(ws, start)
                avail = we - s
                if remaining <= avail:
                    return s + remaining
                remaining -= avail
            d += timedelta(days=1)
        return start + delta  # unreachable with any working hours

    def between(self, a: datetime, b: datetime) -> timedelta:
        """Working time inside [a, b]; zero when b is not after a."""
        if b <= a:
            return ZERO
        a, b = a.astimezone(dt_timezone.utc), b.astimezone(dt_timezone.utc)
        if self.wall_clock:
            return b - a
        total = ZERO
        d, last = self._local_date(a), self._local_date(b)
        guard = 0
        while d <= last and guard < MAX_DAYS:
            for ws, we in self.windows(d):
                s, e = max(ws, a), min(we, b)
                if e > s:
                    total += e - s
            d += timedelta(days=1)
            guard += 1
        return total

    def next_open(self, moment: datetime) -> datetime:
        """`moment` if the clock runs then, else when it next starts."""
        if self.wall_clock or self.is_working(moment):
            return moment
        d = self._local_date(moment)
        for _ in range(MAX_DAYS):
            for ws, we in self.windows(d):
                if we > moment:
                    return max(ws, moment)
            d += timedelta(days=1)
        return moment


# ---------------------------------------------------------------------------
# Loading calendars from the database (cached briefly per process)
# ---------------------------------------------------------------------------

CACHE_SECONDS = 60
_lock = threading.Lock()
_state = {'at': 0.0, 'defs': None}


@dataclass
class _Defs:
    calendars: Dict[int, dict]
    shared: Tuple[frozenset, frozenset]                       # install-wide holidays
    by_org: Dict[int, Tuple[frozenset, frozenset]]           # a customer's own holidays
    own: Dict[int, Tuple[frozenset, frozenset]]              # a calendar's own holidays


def clear_cache(*_args, **_kwargs):
    with _lock:
        _state['at'] = 0.0
        _state['defs'] = None


def _split(rows):
    exact, recurring = set(), set()
    for d, yearly in rows:
        (recurring.add((d.month, d.day)) if yearly else exact.add(d))
    return frozenset(exact), frozenset(recurring)


def _load() -> _Defs:
    from psa.models import SLACalendar
    calendars = {c.pk: {'name': c.name, 'tz': c.time_zone, 'always_open': c.always_open,
                        'weekly': normalize_weekly(c.weekly_hours),
                        'observe': c.observe_shared_holidays}
                 for c in SLACalendar.objects.all()}
    shared_rows, org_rows, own_rows = [], {}, {}
    if calendars:
        from resourcing.models import Holiday
        for org_id, cal_id, d, yearly in Holiday.objects.values_list(
                'organization_id', 'calendar_id', 'date', 'is_recurring_yearly'):
            if cal_id is not None:
                own_rows.setdefault(cal_id, []).append((d, yearly))
            elif org_id is None:
                shared_rows.append((d, yearly))
            else:
                org_rows.setdefault(org_id, []).append((d, yearly))
    return _Defs(calendars=calendars, shared=_split(shared_rows),
                 by_org={k: _split(v) for k, v in org_rows.items()},
                 own={k: _split(v) for k, v in own_rows.items()})


def defs() -> _Defs:
    now = _time.monotonic()
    with _lock:
        hit = _state['defs']
        if hit is not None and now - _state['at'] < CACHE_SECONDS:
            return hit
    loaded = _load()
    with _lock:
        _state['defs'], _state['at'] = loaded, now
    return loaded


def working_time(calendar_id, organization_id=None) -> Optional[WorkingTime]:
    """The WorkingTime of a calendar for one customer's tickets, or None when
    there is no such calendar (the clock then runs around the clock)."""
    if not calendar_id:
        return None
    d = defs()
    c = d.calendars.get(calendar_id)
    if c is None:
        clear_cache()  # created a moment ago in another process
        d = defs()
        c = d.calendars.get(calendar_id)
        if c is None:
            return None
    exact, recurring = set(), set()
    if not c['always_open']:
        sources = [d.own.get(calendar_id)]
        if c['observe']:
            sources += [d.shared, d.by_org.get(organization_id)]
        for src in sources:
            if src:
                exact |= src[0]
                recurring |= src[1]
    return WorkingTime(tz=zone(c['tz']), weekly=c['weekly'], holidays=frozenset(exact),
                       recurring=frozenset(recurring), always_open=c['always_open'],
                       name=c['name'], calendar_id=calendar_id)


def for_ticket(ticket) -> Optional[WorkingTime]:
    """The calendar the ticket's SLA clock was set on (Ticket.sla_calendar),
    or None for around the clock."""
    cal_id = getattr(ticket, 'sla_calendar_id', None)
    if not cal_id:
        return None
    return working_time(cal_id, getattr(ticket, 'organization_id', None))


def calendar_ids() -> List[int]:
    return list(defs().calendars)


def orgs_with_holidays(calendar_id) -> List[int]:
    """Customers whose own holidays change the working time of `calendar_id`."""
    d = defs()
    c = d.calendars.get(calendar_id)
    if not c or c['always_open'] or not c['observe']:
        return []
    return sorted(d.by_org)


# ---------------------------------------------------------------------------
# Which calendar applies (93.1 precedence, 93.5 priority coverage)
# ---------------------------------------------------------------------------

AROUND_THE_CLOCK = 'Around the clock (no working-hours calendar applies)'


def resolve_calendar(ticket, contract=None, *, contract_known=False):
    """(SLACalendar or None, where it came from) for the ticket as it is now.

    Precedence: the active contract's coverage for the ticket's priority, the
    contract's calendar, the customer's (else nearest parent customer's)
    calendar, the install default. None means around the clock.
    """
    from psa.models import ContractSLACoverage, CustomerSLACalendar, SLACalendar
    if not contract_known:
        try:
            from psa.models import Contract
            contract = Contract.for_ticket(ticket)
        except Exception:  # noqa: BLE001 — a contract lookup never blocks a ticket save
            contract = None
    if contract is not None:
        prio_id = getattr(ticket, 'priority_id', None)
        if prio_id:
            cov = (ContractSLACoverage.objects.filter(contract=contract, priority_id=prio_id)
                   .select_related('calendar', 'priority').first())
            if cov is not None:
                return cov.calendar, f'Contract "{contract.name}", coverage for {cov.priority.code}'
        if contract.sla_calendar_id:
            return contract.sla_calendar, f'Contract "{contract.name}"'
    org = getattr(ticket, 'organization', None) if getattr(ticket, 'organization_id', None) else None
    if org is not None:
        chain = [org] + list(getattr(org, 'ancestors', []) or [])
        rows = {r.organization_id: r for r in CustomerSLACalendar.objects.filter(
            organization_id__in=[o.pk for o in chain]).select_related('calendar')}
        for o in chain:
            row = rows.get(o.pk)
            if row is not None:
                label = f'Customer "{o.name}"' if o.pk == org.pk else f'Parent customer "{o.name}"'
                return row.calendar, label
    default = SLACalendar.objects.filter(is_default=True).first()
    if default is not None:
        return default, 'Install default'
    return None, ''


def in_business_hours(moment, organization=None):
    """Routing's "business hours" from the same calendar the SLA clock uses
    (93.2): the customer's active contract calendar, else the customer's, else
    the install default. None when no calendar applies — routing then keeps
    its own business hours (Ticket routing settings)."""
    class _T:  # the bits of a ticket resolve_calendar reads
        priority_id = None
    t = _T()
    t.organization = organization
    t.organization_id = getattr(organization, 'pk', None)
    cal, _source = resolve_calendar(t)
    if cal is None:
        return None
    wt = working_time(cal.pk, t.organization_id)
    return None if wt is None else wt.is_working(moment)


def _connect_signals():
    from django.db.models.signals import post_delete, post_save
    from psa.models import SLACalendar
    from resourcing.models import Holiday
    for model in (SLACalendar, Holiday):
        post_save.connect(clear_cache, sender=model, dispatch_uid=f'sla_cal_cache_save_{model.__name__}')
        post_delete.connect(clear_cache, sender=model, dispatch_uid=f'sla_cal_cache_del_{model.__name__}')


def iter_dates(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)
