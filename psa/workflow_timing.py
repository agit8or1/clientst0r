"""Time and reply arithmetic for workflow rules (roadmap 91.6).

Durations
  A duration is written "2 business hours", "30 minutes", "1.5 hours" or
  "1 day" (also as {"hours": 2, "minutes": 0, "business_hours": true} on a
  step). "business" means working time on the ticket's SLA calendar
  (Ticket.sla_calendar, else the calendar psa.sla_calendar.resolve_calendar
  picks for it now); a ticket with no calendar counts around the clock.
  Durations are capped at MAX_DURATION.

Who wrote a reply
  Only public replies count: TicketComment with is_internal False and
  is_system False. A reply's party is
    * "tech"     - written by MSP staff (psa.visibility.is_msp_staff);
    * "vendor"   - otherwise, when its sender address (author_email, else the
                   author's e-mail) is an address in the ticket's
                   vendor_contact, or on the same domain as one;
    * "customer" - every other public reply.

Awaiting a reply from a party (condition ``awaiting_reply_from``)
    * tech     - the ticket has no public reply yet, or the last one is not
                 from a technician;
    * customer - the last public reply is from a technician;
    * vendor   - the ticket is waiting on the vendor and the last public reply
                 is not from the vendor;
    * any      - always true (used by "no reply from anyone" rules).
  The waiting period starts at that last public reply (the ticket's creation
  when there is none).
"""
from __future__ import annotations

import re
from datetime import timedelta

MAX_DURATION = timedelta(days=90)
PARTIES = ('tech', 'customer', 'vendor', 'any')
PARTY_LABELS = {'tech': 'a technician', 'customer': 'the customer', 'vendor': 'the vendor', 'any': 'anyone'}
_UNITS = {'minute': 1, 'min': 1, 'hour': 60, 'hr': 60, 'day': 1440}
_DURATION_RE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(business\s+|working\s+)?(minute|min|hour|hr|day)s?\s*$', re.IGNORECASE)
_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')


class Duration:
    def __init__(self, delta: timedelta, business: bool):
        self.delta = delta
        self.business = business

    def __str__(self):
        minutes = int(self.delta.total_seconds() // 60)
        if minutes % 60 == 0:
            n, unit = minutes // 60, 'hour'
        else:
            n, unit = minutes, 'minute'
        return f'{n} {"business " if self.business else ""}{unit}{"s" if n != 1 else ""}'


def _from_dict(spec: dict) -> Duration:
    try:
        minutes = float(spec.get('hours') or 0) * 60 + float(spec.get('minutes') or 0)
    except (TypeError, ValueError):
        raise ValueError('duration: hours and minutes must be numbers')
    return Duration(timedelta(minutes=minutes), bool(spec.get('business_hours')))


def parse_duration(spec) -> Duration:
    """A Duration from "2 business hours" or {"hours": 2, "business_hours": true}.
    Raises ValueError for anything else, for zero and for more than 90 days."""
    if isinstance(spec, dict):
        if spec.get('duration'):
            return parse_duration(spec['duration'])
        d = _from_dict(spec)
    else:
        m = _DURATION_RE.match(str(spec or ''))
        if not m:
            raise ValueError(f'duration {spec!r}: write it like "2 business hours", "30 minutes" or "1 day"')
        unit = m.group(3).lower()
        if m.group(2) and unit == 'day':
            raise ValueError('duration: business days are not supported; use business hours')
        d = Duration(timedelta(minutes=float(m.group(1)) * _UNITS[unit]), bool(m.group(2)))
    if d.delta <= timedelta(0):
        raise ValueError('duration must be more than zero')
    if d.delta > MAX_DURATION:
        raise ValueError('duration may be at most 90 days')
    return d


def calendar_for(ticket):
    """The WorkingTime the ticket's business hours are counted on, or None
    (around the clock)."""
    from . import sla_calendar
    wt = sla_calendar.for_ticket(ticket)
    if wt is not None:
        return wt
    try:
        cal, _source = sla_calendar.resolve_calendar(ticket)
    except Exception:  # noqa: BLE001 - a calendar lookup never stops a rule
        return None
    if cal is None:
        return None
    return sla_calendar.working_time(cal.pk, getattr(ticket, 'organization_id', None))


def add(ticket, start, duration: Duration):
    """The moment `duration` after `start` for this ticket."""
    if duration.business:
        wt = calendar_for(ticket)
        if wt is not None:
            return wt.add(start, duration.delta)
    return start + duration.delta


def elapsed(ticket, start, end, business: bool) -> timedelta:
    if business:
        wt = calendar_for(ticket)
        if wt is not None:
            return wt.between(start, end)
    return max(timedelta(0), end - start)


# --- replies ----------------------------------------------------------------------

def public_comments(ticket):
    from .models import TicketComment
    return TicketComment.objects.filter(ticket_id=ticket.pk, is_internal=False, is_system=False)


def vendor_addresses(ticket):
    return {a.lower() for a in _EMAIL_RE.findall(getattr(ticket, 'vendor_contact', '') or '')}


def _vendor_sender(sender, vendor) -> bool:
    if not sender or not vendor:
        return False
    domains = {a.split('@', 1)[1] for a in vendor}
    return sender in vendor or sender.split('@', 1)[-1] in domains


def comment_party(comment, ticket, vendor=None) -> str:
    from .visibility import is_msp_staff
    author = comment.author if comment.author_id else None
    if author is not None and is_msp_staff(author):
        return 'tech'
    vendor = vendor_addresses(ticket) if vendor is None else vendor
    sender = (comment.author_email or getattr(author, 'email', '') or '').lower()
    return 'vendor' if _vendor_sender(sender, vendor) else 'customer'


def last_public(ticket):
    return public_comments(ticket).select_related('author').order_by('-created_at', '-pk').first()


def awaiting(ticket, party: str, last=False) -> bool:
    """Whether the ticket awaits a reply from `party` (see the module text).
    `last` may pass the last public reply when the caller has it."""
    if party not in PARTIES:
        return False
    if party == 'any':
        return True
    if party == 'vendor' and not getattr(ticket, 'waiting_on_vendor', False):
        return False
    comment = last_public(ticket) if last is False else last
    who = comment_party(comment, ticket) if comment is not None else None
    if party == 'customer':
        return who == 'tech'
    return who != party


def waiting_since(ticket, party: str):
    """When the wait for `party` began, or None when it is not awaited."""
    comment = last_public(ticket)
    if not awaiting(ticket, party, last=comment):
        return None
    return comment.created_at if comment is not None else ticket.created_at


def replied_since(ticket, party: str, since) -> bool:
    """Whether `party` posted a public reply after `since`."""
    qs = public_comments(ticket).filter(created_at__gt=since).select_related('author')
    if party == 'any':
        return qs.exists()
    vendor = vendor_addresses(ticket)
    return any(comment_party(c, ticket, vendor) == party for c in qs[:200])


def ticket_is_closed(ticket) -> bool:
    status = getattr(ticket, 'status', None) if getattr(ticket, 'status_id', None) else None
    return bool(status is not None and status.is_terminal)
