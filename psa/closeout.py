"""Ticket closeout rules shared by every path that moves a ticket into a
terminal (resolved/closed) status: the web Close button and status menu,
the mobile API, AI-suggested actions and change-request verification.
Automatic closes (customer follow-up, alert and Connect incident recovery)
call :func:`automatic_close_problems` instead (115.18).

A path that closes a ticket calls :func:`closeout_errors` first and refuses
the move when it returns anything.
"""
from __future__ import annotations


def requires_time():
    """True when Settings → PSA requires logged time before closing."""
    try:
        from core.models import SystemSetting
        return bool(SystemSetting.get_settings_for_request().psa_closeout_require_time)
    except Exception:
        return False


def closeout_errors(ticket, target_status, summary, category, *, show_labels=True,
                    check_time=True, check_requirements=True):
    """Why `ticket` may not move to the terminal `target_status` yet.

    Checks the resolution summary, the closure category, the operational
    sign-off, required checklist items and the optional "time logged" rule
    (skipped with ``check_time=False`` — a merged duplicate has no work of
    its own to log). Empty list = OK to close.

    Then the configurable closure requirements of Service Intelligence
    (115.11, service_intelligence.quality): none unless an administrator
    configured some; met, or overridden with a recorded reason.
    """
    from .models import Ticket, TicketChecklistItem

    errors = []
    if not (summary or '').strip():
        errors.append('A resolution summary is required to close a ticket.')
    if category not in {key for key, _ in Ticket.CLOSURE_CATEGORIES}:
        errors.append('Pick a valid closure category.')
    if getattr(target_status, 'requires_signoff', False) and not ticket.signed_off_at:
        errors.append(
            f'"{target_status.name}" needs an operational sign-off first — '
            f'use Sign off in the closeout checklist panel.')
    outstanding = list(
        ticket.checklist_items.filter(TicketChecklistItem.outstanding_q())
        .values_list('label', flat=True)[:5]
    )
    if outstanding:
        errors.append('Required checklist items are incomplete'
                      + (': ' + '; '.join(outstanding) if show_labels else '.'))
    time_missing = bool(check_time and requires_time() and not ticket.time_entries.filter(
        ended_at__isnull=False, duration_minutes__gt=0).exists())
    if time_missing:
        errors.append('Log time on this ticket before closing it.')
    if check_requirements:
        from service_intelligence.quality import closeout_messages
        errors.extend(closeout_messages(
            ticket, summary=summary, show_labels=show_labels, check_time=check_time and not time_missing,
            checklist_reported=bool(outstanding)))
    return errors


def automatic_close_problems(ticket, *, source, summary=None, since=None, note=True,
                             note_source='quality'):
    """The check every automatic close runs before it changes anything
    (115.18): the configurable closure requirements of Service Intelligence,
    exactly as a manual close checks them. Empty list = may close; anything
    else = leave the ticket open (the blocked close is audited and noted).
    See service_intelligence.quality.automatic_close_problems."""
    from service_intelligence.quality import automatic_close_problems as _check
    return _check(ticket, source=source, summary=summary, since=since, note=note,
                  note_source=note_source)
