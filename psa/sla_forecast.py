"""SLA at-risk forecast from queue load (roadmap 93.8).

The fixed at-risk state (psa.my_work.sla_bucket_qs 'at_risk') flags a ticket
once its next deadline is within two working hours. This forecast looks
further ahead: a ticket whose deadline is still comfortably away can be at risk
because its technician has more work queued in front of it than there is
working time left.

Rule
----
* **Queue.** An assignee's queue is their open tickets whose SLA clock is
  running (status does not pause the SLA) and that have a next deadline
  (first response until one is made, then resolution — the same
  ``sla_due_at`` as every SLA surface), ordered by that deadline (soonest
  first, then oldest). Tickets due earlier are worked first, so they are the
  work "ahead". Breached tickets stay in the queue: they still take the
  technician's time.
* **Expected handling time.** From the time logged on tickets resolved or
  closed in the last :data:`HISTORY_DAYS` days: the median per priority when a
  priority has at least :data:`MIN_SAMPLES` tickets with logged time,
  otherwise the median over all priorities with enough samples, otherwise
  :data:`DEFAULT_HANDLING` (one hour). Read once and kept for
  :data:`HISTORY_TTL` seconds per process.
* **Forecast at risk.** A ticket is flagged when the working time left until
  its deadline, on its own SLA calendar (93.2: working hours, time zone,
  holidays; around-the-clock tickets count wall-clock time), is less than the
  work it needs before that deadline: the expected time of every ticket ahead
  of it, plus its own expected time when the deadline is resolution (a first
  response only needs the technician to reach it).
* **Complements, never replaces, the fixed window.** Only tickets that are
  otherwise "On track" can be forecast at risk; breached, at-risk (two-hour
  window), paused and no-SLA tickets keep their state unchanged.
* **Unassigned tickets are skipped**: there is no technician queue to forecast
  from, and the Unassigned queue already asks for them to be picked up.

Cost: one query for the queues of the technicians asked about (all
technicians for the ``?sla=forecast_risk`` filter), plus the cached history
query; the arithmetic is in Python, with no query per ticket.

Scope: the queue load counts every open ticket assigned to the technician —
the technician's real workload — but the forecast only ever labels or narrows
tickets the caller has already scoped to the viewer (the ticket list's
``_scoped_ticket_qs``, the dispatch console's ``tickets_view`` scope); it never
adds a ticket, and the explanation is an aggregate (hours and a count), never
another record's details.
"""
from __future__ import annotations

import statistics
import threading
import time as _time
from dataclasses import dataclass
from datetime import timedelta
from typing import Dict, Iterable, Optional

from django.db.models import Q, Sum
from django.utils import timezone

DEFAULT_HANDLING = timedelta(hours=1)
HISTORY_DAYS = 90
MIN_SAMPLES = 3
HISTORY_TTL = 600  # seconds
HISTORY_ROWS = 5000

STATE = 'forecast_risk'
LABEL = 'Forecast at risk'

_lock = threading.Lock()
_memo = {'at': 0.0, 'value': None}


def clear_cache(*_args, **_kwargs):
    with _lock:
        _memo['at'], _memo['value'] = 0.0, None


def _median(values):
    return timedelta(minutes=statistics.median(values))


def handling_times(now=None) -> Dict[Optional[int], timedelta]:
    """{priority_id: expected handling time}; the ``None`` key is the fallback
    for priorities without enough history."""
    with _lock:
        if _memo['value'] is not None and _time.monotonic() - _memo['at'] < HISTORY_TTL:
            return _memo['value']
    from .models import TicketTimeEntry
    now = now or timezone.now()
    since = now - timedelta(days=HISTORY_DAYS)
    rows = (TicketTimeEntry.objects
            .filter(Q(ticket__resolved_at__gte=since) | Q(ticket__closed_at__gte=since))
            .values('ticket_id', 'ticket__priority_id')
            .annotate(total=Sum('duration_minutes'))
            .filter(total__gt=0)
            .order_by('-ticket_id')[:HISTORY_ROWS])
    by_priority: Dict[Optional[int], list] = {}
    every = []
    for r in rows:
        by_priority.setdefault(r['ticket__priority_id'], []).append(r['total'])
        every.append(r['total'])
    value: Dict[Optional[int], timedelta] = {
        pid: _median(v) for pid, v in by_priority.items() if pid is not None and len(v) >= MIN_SAMPLES}
    value[None] = _median(every) if len(every) >= MIN_SAMPLES else DEFAULT_HANDLING
    with _lock:
        _memo['at'], _memo['value'] = _time.monotonic(), value
    return value


def expected(times, priority_id) -> timedelta:
    return times.get(priority_id) or times[None]


def hours_text(delta: timedelta) -> str:
    """'about 3h', 'about 1½h', 'about 40m' — a forecast is an estimate."""
    mins = max(0, int(round(delta.total_seconds() / 60)))
    if mins < 60:
        return f'{mins}m'
    halves = int(round(mins / 30))
    whole, half = divmod(halves, 2)
    return f'{whole}½h' if half else f'{whole}h'


@dataclass
class Forecast:
    ticket_id: int
    ahead: timedelta          # expected work queued in front of the ticket
    ahead_count: int          # tickets in front of it
    own: timedelta            # its own expected time counted (0 for a first response)
    left: timedelta           # working time left until its next deadline
    which: str                # 'First response' or 'Resolution'

    @property
    def needed(self) -> timedelta:
        return self.ahead + self.own

    @property
    def explanation(self) -> str:
        tickets = 'ticket' if self.ahead_count == 1 else 'tickets'
        own = f' plus about {hours_text(self.own)} for this one' if self.own else ''
        return (f'About {hours_text(self.ahead)} of queued work ahead ({self.ahead_count} {tickets}){own}, '
                f'{hours_text(self.left)} working time left to the {self.which.lower()} deadline.')


def _next_deadline(fr_at, fr_due, res_due):
    if fr_at is None and fr_due is not None:
        return fr_due, 'First response'
    return res_due, 'Resolution'


def forecast(assignee_ids: Optional[Iterable[int]] = None, now=None) -> Dict[int, Forecast]:
    """{ticket_id: Forecast} for every ticket forecast at risk in the queues
    of ``assignee_ids`` (every technician when None). One query plus the
    cached handling-time history."""
    from core.workspace import SLA_SOON
    from . import sla_calendar
    from .models import Ticket
    from .my_work import open_q
    now = now or timezone.now()
    qs = Ticket.objects.filter(open_q(), status__pauses_sla=False, assigned_to__isnull=False)
    if assignee_ids is not None:
        ids = sorted({int(i) for i in assignee_ids if i})
        if not ids:
            return {}
        qs = qs.filter(assigned_to_id__in=ids)
    qs = qs.filter(Q(resolution_due_at__isnull=False)
                   | Q(first_response_at__isnull=True, first_response_due_at__isnull=False))
    # Unordered: each queue is sorted below on a complete key. Ticket's default
    # ordering (-created_at) made SQLite walk every ticket through the created_at
    # index (psa 0118) instead of reading the open ones (DB-013).
    rows = list(qs.order_by().values_list('pk', 'assigned_to_id', 'priority_id', 'first_response_at',
                               'first_response_due_at', 'resolution_due_at', 'created_at',
                               'sla_calendar_id', 'organization_id'))
    if not rows:
        return {}
    times = handling_times(now)
    queues: Dict[int, list] = {}
    for pk, uid, pid, fr_at, fr_due, res_due, created, cal, org in rows:
        due, which = _next_deadline(fr_at, fr_due, res_due)
        if due is None:
            continue
        queues.setdefault(uid, []).append((due, created, pk, pid, which, cal, org))
    out: Dict[int, Forecast] = {}
    for items in queues.values():
        items.sort(key=lambda x: (x[0], x[1], x[2]))
        ahead, count = timedelta(0), 0
        for due, _created, pk, pid, which, cal, org in items:
            mine = expected(times, pid)
            if due > now:
                wt = sla_calendar.working_time(cal, org) if cal else None
                soon = now + SLA_SOON if wt is None else wt.add(now, SLA_SOON)
                if due > soon:  # otherwise breached / at risk already says it
                    left = (due - now) if wt is None else wt.between(now, due)
                    own = mine if which == 'Resolution' else timedelta(0)
                    if left < ahead + own:
                        out[pk] = Forecast(pk, ahead, count, own, left, which)
            ahead += mine
            count += 1
    return out


def ids(assignee_ids=None, now=None) -> list:
    return sorted(forecast(assignee_ids, now=now))


def decorate(tickets, now=None, *, only_on_track=True):
    """Set ``t.sla_forecast`` (a Forecast or None) on ticket rows, reading the
    queues of their assignees in one query. Rows already labelled by
    ticket_workspace.decorate_sla are only forecast when "On track"."""
    tickets = list(tickets)
    wanted = [t for t in tickets if t.assigned_to_id
              and (not only_on_track or getattr(t, 'sla_bucket', 'on_track') == 'on_track')]
    for t in tickets:
        t.sla_forecast = None
    if not wanted:
        return tickets
    fc = forecast({t.assigned_to_id for t in wanted}, now=now)
    for t in wanted:
        t.sla_forecast = fc.get(t.pk)
    return tickets

