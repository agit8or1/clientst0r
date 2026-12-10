"""Explicit recompute of stored SLA due dates (roadmap 93.2).

Stored deadlines never move on their own when calendars, holidays or targets
change: tickets created before calendars existed keep the around-the-clock
deadlines they were given. An administrator can preview what a recompute on
today's settings would change and then apply it to the tickets chosen.

The recompute is the one priority changes use (`psa.sla.apply_due_dates` with
`keep_settled`): a target already met or missed keeps its deadline, and pause
credit is kept (counted in working time on the new calendar).
"""
from __future__ import annotations

from django.db import transaction

PREVIEW_LIMIT = 500


def candidates(qs=None):
    """Open tickets with a priority: the ones a recompute may change."""
    from psa.models import Ticket
    qs = Ticket.objects.all() if qs is None else qs
    return (qs.filter(priority__isnull=False, status__is_terminal=False)
            .select_related('organization', 'priority', 'status', 'sla_calendar')
            .order_by('created_at'))


def _proposal(ticket):
    from psa.sla import compute_sla
    out = compute_sla(ticket)
    new_fr = ticket.first_response_due_at if ticket.first_response_at else out['first_response_due_at']
    new_res = ticket.resolution_due_at if ticket.resolved_at else out['resolution_due_at']
    return new_fr, new_res, out['calendar'], out['calendar_source']


def preview(qs=None, limit=PREVIEW_LIMIT):
    """Rows for the tickets whose deadlines or calendar would change. Writes
    nothing."""
    rows = []
    for t in candidates(qs)[:limit]:
        new_fr, new_res, cal, source = _proposal(t)
        if (new_fr == t.first_response_due_at and new_res == t.resolution_due_at
                and (cal.pk if cal else None) == t.sla_calendar_id):
            continue
        rows.append({
            'ticket': t,
            'old_first_response': t.first_response_due_at, 'new_first_response': new_fr,
            'old_resolution': t.resolution_due_at, 'new_resolution': new_res,
            'old_calendar': t.sla_calendar, 'new_calendar': cal, 'new_source': source,
        })
    return rows


def apply(qs=None, *, ids, user=None, request=None):
    """Recompute the tickets in `ids` (among `qs`'s open tickets) and save.
    Values are computed again here, never taken from the form. Returns the
    number of tickets changed; each change is audited."""
    from audit.models import AuditLog
    from psa.sla import DUE_DATE_FIELDS, apply_due_dates, refresh_breach_flags
    wanted = {int(i) for i in ids if str(i).isdigit()}
    if not wanted:
        return 0
    changed = 0
    for t in candidates(qs).filter(pk__in=wanted):
        before = (t.first_response_due_at, t.resolution_due_at, t.sla_calendar_id)
        with transaction.atomic():
            apply_due_dates(t, save=False, keep_settled=True)
            after = (t.first_response_due_at, t.resolution_due_at, t.sla_calendar_id)
            if after == before:
                continue
            t.save(update_fields=[*DUE_DATE_FIELDS, 'updated_at'])
            refresh_breach_flags(t)
        changed += 1
        try:
            AuditLog.log(
                user=user, action='update', organization=t.organization,
                object_type='psa.Ticket', object_id=t.pk, object_repr=str(t)[:200],
                description='SLA due dates recomputed on the current calendar',
                path=getattr(request, 'path', '') or '',
                extra_data={'before': [str(v) if v is not None else None for v in before],
                            'after': [str(v) if v is not None else None for v in after],
                            'calendar_source': t.sla_calendar_source})
        except Exception:  # noqa: BLE001 — the audit row never undoes the change
            import logging
            logging.getLogger('psa.sla').exception('SLA recompute audit failed')
    return changed
