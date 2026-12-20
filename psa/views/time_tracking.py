"""Time tracking (timers, manual entries), ticket expenses and timesheet approval."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.shortcuts import redirect, get_object_or_404, render
from django.http import JsonResponse, Http404
from django.urls import reverse
from ..models import TicketTimeEntry, Ticket, TicketExpense
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.views.decorators.http import require_http_methods
from core.decorators import require_write
from audit.models import AuditLog
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user
from audit.guard import audited_export
from core import csv_safe
from ._common import (
    _client_ip, _require_ticket_perm, _scoped_ticket_for_write, _scoped_ticket_qs, _staff_or_403, _wants_json,
)


# ---------------------------------------------------------------------------
# Phase 2c — time tracking endpoints + service catalog
# ---------------------------------------------------------------------------

def _time_form_billing(request, ticket, on_date=None, role_code=''):
    """Phase 101.5: classification, work type and (with billing_manage_charges)
    agreement from the timer / manual time forms. Returns (classification,
    rate_type, agreement or None). Blank classification keeps the billable
    tick box deciding, as before."""
    from ..billing import ticket_charges as tc
    cls = (request.POST.get('classification') or '').strip()
    if cls and cls not in tc.CLASSIFICATION_CODES:
        cls = ''
    work = (request.POST.get('work_type') or '').strip()
    if work not in dict(tc.WORK_TYPES):
        work = ''
    agreement = None
    raw = (request.POST.get('contract_id') or '').strip()
    if raw:
        if not tc.can_choose_agreement(request.user, ticket.organization):
            raise PermissionDenied(f"Your role does not include '{tc.CHOOSE_AGREEMENT}' for this customer.")
        ok = {c.pk: c for c in tc.agreements_for_ticket(ticket, on_date, role_code)}
        agreement = ok.get(int(raw)) if raw.isdigit() else None
        if agreement is None:
            raise PermissionDenied('That agreement does not cover this customer on this date.')
    return cls, work, agreement


def _choose_time_agreement(request, entry, agreement):
    if agreement is None:
        return
    from ..billing import ledger as _ledger
    try:
        _ledger.choose_agreement(entry, agreement, actor=request.user)
    except _ledger.LedgerError as exc:
        messages.warning(request, str(exc))


def _timer_done(request, ticket, entry, message):
    if _wants_json(request):
        entry = entry or TicketTimeEntry.objects.filter(
            ticket=ticket, user=request.user, ended_at__isnull=True).first()
        return JsonResponse(_timer_payload(ticket, entry, message))
    messages.info(request, message)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


def _timer_payload(ticket, entry, message=''):
    """Server truth for the inline timer control."""
    data = {'ok': True, 'ticket': ticket.ticket_number, 'running': bool(entry), 'message': message}
    if entry is not None:
        data.update(
            started_at=entry.started_at.isoformat(),
            elapsed_seconds=max(0, int((timezone.now() - entry.started_at).total_seconds())),
            is_billable=entry.is_billable)
    return data


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def timer_state(request, ticket_number):
    """Current user's running timer on this ticket, as JSON (refresh on focus)."""
    _staff_or_403(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    entry = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True).first()
    resp = JsonResponse(_timer_payload(ticket, entry))
    resp['Cache-Control'] = 'no-store'
    return resp


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def timer_start(request, ticket_number):
    """Start a running timer for the current user on this ticket. Idempotent
    — if a running timer already exists, it's returned unchanged."""
    # Time is technician working data (customers never see it on the
    # ticket); a customer user must not log billable time on their tickets.
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    existing = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True,
    ).first()
    if existing:
        if _wants_json(request):
            return JsonResponse(_timer_payload(ticket, existing, 'Timer already running.'))
        messages.info(request, 'Timer already running.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    is_billable = (request.POST.get('is_billable') or '').lower() in ('1', 'true', 'on', 'yes')
    role_code = (request.POST.get('role_code') or '').strip()[:40]
    classification, work_type, agreement = _time_form_billing(request, ticket, role_code=role_code)
    # 21.1: a start queued offline carries when it happened; 21.6: an
    # opted-in location fix (psa/field_mode.py).
    from .. import field_mode
    if field_mode.already_synced(request) is not None:
        return _timer_done(request, ticket, None, 'Timer start already synced.')
    refusal = field_mode.replay_refusal(request)
    if refusal is not None:
        return refusal
    entry = TicketTimeEntry.objects.create(
        ticket=ticket, user=request.user,
        started_at=field_mode.occurred_at(request) or timezone.now(), is_billable=is_billable,
        role_code=role_code, classification=classification, rate_type=work_type,
    )
    field_mode.apply_timer_geo(request, entry, 'start')
    field_mode.record_receipt(request, 'timer_start', entry)
    _choose_time_agreement(request, entry, agreement)
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'timer started on {ticket.ticket_number}',
        description=f'Started timer on {ticket.ticket_number} (billable={is_billable})',
        ip_address=_client_ip(request), path=request.path,
    )
    if _wants_json(request):
        return JsonResponse(_timer_payload(ticket, entry, 'Timer started.'))
    messages.success(request, 'Timer started.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def timer_stop(request, ticket_number):
    """Stop the user's running timer on this ticket and finalise duration."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    entry = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True,
    ).first()
    if entry is None:
        if _wants_json(request):
            return JsonResponse(_timer_payload(ticket, None, 'No running timer to stop.'))
        messages.info(request, 'No running timer to stop.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    from .. import field_mode
    refusal = field_mode.replay_refusal(request)
    if refusal is not None:
        return refusal
    entry.ended_at = field_mode.occurred_at(request, floor=entry.started_at) or timezone.now()
    entry.notes = (request.POST.get('notes') or entry.notes or '').strip()[:2000]
    entry.save()  # save() computes duration_minutes
    field_mode.apply_timer_geo(request, entry, 'stop')
    field_mode.record_receipt(request, 'timer_stop', entry)
    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'timer stopped on {ticket.ticket_number}',
        description=f'Stopped timer on {ticket.ticket_number} ({entry.duration_minutes}m, billable={entry.is_billable})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'minutes': entry.duration_minutes, 'billable': entry.is_billable},
    )
    if _wants_json(request):
        out = _timer_payload(ticket, None, f'Timer stopped, {entry.duration_minutes} minutes logged.')
        out['minutes'] = entry.duration_minutes
        return JsonResponse(out)
    messages.success(request, f'Timer stopped — {entry.duration_minutes}m logged.')
    # My Work posts here too and wants to land back on itself.
    from django.utils.http import url_has_allowed_host_and_scheme
    next_url = request.POST.get('next') or ''
    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_manual(request, ticket_number):
    """Add a manual time entry (e.g. for offline work). POST: minutes, is_billable, notes."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    try:
        minutes = int(request.POST.get('minutes') or 0)
    except ValueError:
        minutes = 0
    if minutes <= 0 or minutes > 24 * 60:
        if _wants_json(request):  # split workspace (113.20): the draft stays in the form
            return JsonResponse({'ok': False, 'message': 'Minutes must be between 1 and 1440.'}, status=400)
        messages.error(request, 'Minutes must be between 1 and 1440.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    is_billable = (request.POST.get('is_billable') or '').lower() in ('1', 'true', 'on', 'yes')
    notes = (request.POST.get('notes') or '').strip()[:2000]
    role_code = (request.POST.get('role_code') or '').strip()[:40]
    classification, work_type, agreement = _time_form_billing(request, ticket, role_code=role_code)
    now = timezone.now()
    entry = TicketTimeEntry.objects.create(
        ticket=ticket, user=request.user,
        started_at=now - timezone.timedelta(minutes=minutes),
        ended_at=now, duration_minutes=minutes,
        is_billable=is_billable, notes=notes, role_code=role_code,
        classification=classification, rate_type=work_type,
    )
    _choose_time_agreement(request, entry, agreement)
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'manual time entry on {ticket.ticket_number}',
        description=f'Logged {minutes}m on {ticket.ticket_number} (billable={is_billable})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'minutes': minutes, 'billable': is_billable},
    )
    if _wants_json(request):
        return JsonResponse({'ok': True, 'message': f'Logged {minutes}m.', 'entry': entry.pk})
    messages.success(request, f'Logged {minutes}m.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_expense_add(request, ticket_number):
    _staff_or_403(request)  # technician operation; customers use the portal
    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)

    description = (request.POST.get('description') or '').strip()
    if not description:
        messages.error(request, 'Description required.')
        return redirect('psa:ticket_detail', ticket_number=ticket_number)
    from core.money import parse_amount
    amount = parse_amount(request.POST.get('amount')) or 0  # FIN-06: Decimal, never float

    expense = TicketExpense.objects.create(
        ticket=ticket, user=request.user,
        category=request.POST.get('category') or 'other',
        description=description[:300],
        amount=amount,
        currency=(request.POST.get('currency') or 'USD')[:8],
        incurred_on=request.POST.get('incurred_on') or timezone.localdate(),
        is_billable=request.POST.get('is_billable') == 'on',
        is_reimbursable=request.POST.get('is_reimbursable') == 'on',
        receipt_file=request.FILES.get('receipt_file'),
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=ticket.organization,
        object_type='psa.TicketExpense', object_id=expense.pk,
        object_repr=expense.description,
        description=f'Added {expense.amount} {expense.currency} expense to {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Expense added: {amount:.2f} {expense.currency}.')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)


# ---------------------------------------------------------------------------
# Phase 25 v1 (v3.17.242) — Timesheet Approval Workflow
# ---------------------------------------------------------------------------

def _week_bounds(d):
    """Return (Monday, Sunday) of the week containing `d`."""
    from datetime import timedelta as _td
    monday = d - _td(days=d.weekday())
    sunday = monday + _td(days=6)
    return monday, sunday


@login_required
@require_psa_enabled
def my_timesheet(request, year=None, week=None):
    """
    Phase 25 (v3.17.242): show the requesting user's time entries for
    a given week and let them submit the bundle for approval.

    URL: /psa/timesheet/                    → current week
         /psa/timesheet/<year>/<week>/      → ISO year+week
    """
    from datetime import date as _date, timedelta as _td
    from ..models import TimesheetSubmission, TicketTimeEntry
    if year is None or week is None:
        today = timezone.localdate()
        period_start, period_end = _week_bounds(today)
    else:
        try:
            period_start = _date.fromisocalendar(int(year), int(week), 1)
            period_end = period_start + _td(days=6)
        except (TypeError, ValueError):
            messages.error(request, 'Invalid week identifier.')
            return redirect('psa:my_timesheet')

    entries = (TicketTimeEntry.objects
               .filter(user=request.user,
                       started_at__date__gte=period_start,
                       started_at__date__lte=period_end)
               .select_related('ticket', 'ticket__priority', 'submission', 'rejected_by')
               .order_by('started_at'))

    # The week's latest revision. Revision 2+ exists only when entries were
    # returned from an approved week and then resubmitted.
    submission = (TimesheetSubmission.objects
                  .filter(user=request.user,
                          period_start=period_start, period_end=period_end)
                  .order_by('-revision').first())

    total_min = sum((e.duration_minutes or 0) for e in entries)
    billable_min = sum((e.duration_minutes or 0) for e in entries if e.is_billable)
    unsubmitted = [e for e in entries if not e.submission_id]
    returned = [e for e in unsubmitted if e.rejection_reason or e.rejected_at]

    if request.method == 'POST':
        if submission and submission.status == 'pending':
            messages.warning(request, 'Already submitted (pending).')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        if submission and submission.status == 'approved' and not unsubmitted:
            messages.warning(request, 'Already submitted (approved).')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        if not unsubmitted:
            messages.error(request, 'Nothing to submit — log some time first.')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        notes = (request.POST.get('notes') or '').strip()[:5000]
        if submission and submission.status == 'rejected':
            submission.status = 'pending'
            submission.submitter_notes = notes
            submission.decided_by = None
            submission.decided_at = None
            submission.decision_notes = ''
            submission.save()
        elif submission and submission.status == 'approved':
            # Returned (or newly logged) entries in an approved week go up as
            # a new revision; the approved one stays approved and locked.
            submission = TimesheetSubmission.objects.create(
                user=request.user,
                period_start=period_start, period_end=period_end,
                status='pending', submitter_notes=notes,
                revision=submission.revision + 1,
            )
        else:
            submission = TimesheetSubmission.objects.create(
                user=request.user,
                period_start=period_start, period_end=period_end,
                status='pending', submitter_notes=notes,
            )
        TicketTimeEntry.objects.filter(pk__in=[e.pk for e in unsubmitted]).update(
            submission=submission, rejection_reason='', rejected_at=None,
            rejected_by=None)
        from ..models import TimeEntryAuditEvent
        TimeEntryAuditEvent.record_for_entries(
            unsubmitted, action='submitted', actor=request.user, submission=submission,
            note=notes)
        messages.success(request,
            f'Submitted {len(unsubmitted)} entries for the week of {period_start}.')
        return redirect('psa:my_timesheet_iso',
                        year=period_start.isocalendar()[0],
                        week=period_start.isocalendar()[1])

    iso_year, iso_week, _iso_day = period_start.isocalendar()
    return render(request, 'psa/my_timesheet.html', {
        'period_start': period_start,
        'period_end': period_end,
        'iso_year': iso_year,
        'iso_week': iso_week,
        'entries': entries,
        'total_minutes': total_min,
        'billable_minutes': billable_min,
        'submission': submission,
        'unsubmitted_count': len(unsubmitted),
        'returned_entries': returned,
    })


@login_required
@require_psa_enabled
def timesheet_approval_queue(request):
    """Staff queue of pending TimesheetSubmissions to approve/reject."""
    from ..models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff/superuser can review timesheets.')
        return redirect('core:dashboard')
    pending = (TimesheetSubmission.objects.filter(status='pending')
               .select_related('user').order_by('-submitted_at')
               .prefetch_related('entries__ticket', 'entries__audit_events__actor'))
    decided = (TimesheetSubmission.objects
               .exclude(status__in=['pending', 'draft'])
               .select_related('user', 'decided_by').prefetch_related('entry_events')
               .order_by('-decided_at'))
    # Technician / decision filters (saved views:
    # core.workspace SAVED_VIEW_LISTS['timesheets']).
    from django.contrib.auth import get_user_model
    tech_ids = set(TimesheetSubmission.objects.exclude(status='draft')
                   .values_list('user_id', flat=True).distinct())
    tech = request.GET.get('tech') or ''
    if tech.isdigit() and int(tech) in tech_ids:
        pending = pending.filter(user_id=int(tech))
        decided = decided.filter(user_id=int(tech))
    else:
        tech = ''
    decision = request.GET.get('decision') or ''
    if decision in ('approved', 'rejected'):
        decided = decided.filter(status=decision)
    else:
        decision = ''
    return render(request, 'psa/timesheet_approval_queue.html', {
        'pending': pending,
        'decided': decided[:50],
        'technicians': get_user_model().objects.filter(pk__in=tech_ids).order_by('username'),
        'tech_filter': tech,
        'decision_filter': decision,
        'has_filters': bool(tech or decision),
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def timesheet_decide(request, pk):
    """Staff approve / reject a TimesheetSubmission."""
    from ..models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff can decide timesheets.')
        return redirect('core:dashboard')
    submission = get_object_or_404(TimesheetSubmission, pk=pk, status='pending')
    if submission.user_id == request.user.pk and not request.user.is_superuser:
        messages.error(request, 'Your own timesheet has to be decided by someone else.')
        return redirect('psa:timesheet_approval_queue')
    decision = request.POST.get('decision') or ''
    notes = (request.POST.get('notes') or '').strip()[:5000]
    # Per-entry returns: `return_entry_ids` (multi) with `return_reason_<id>`
    # each; the decision notes stand in for a blank reason.
    returns = {}
    entry_ids = set(submission.entries.values_list('pk', flat=True))
    for raw in request.POST.getlist('return_entry_ids'):
        try:
            entry_id = int(raw)
        except (TypeError, ValueError):
            continue
        if entry_id in entry_ids:
            returns[entry_id] = ((request.POST.get(f'return_reason_{entry_id}') or '').strip()
                                 or notes)[:5000]
    if returns and decision == 'approve':
        if not all(returns.values()):
            messages.error(request, 'Give a reason for each entry you send back.')
            return redirect('psa:timesheet_approval_queue')
        outcome = submission.decide_with_returns(returns, user=request.user, notes=notes)
        if outcome == 'approved':
            messages.success(request,
                f'Approved {submission.user.username}\'s week of {submission.period_start}; '
                f'{len(returns)} entr{"y" if len(returns) == 1 else "ies"} sent back to fix '
                f'and resubmit.')
        else:
            messages.success(request,
                f'Every entry was sent back, so {submission.user.username}\'s week of '
                f'{submission.period_start} is rejected.')
    elif decision == 'approve':
        submission.approve(user=request.user, notes=notes)
        messages.success(request,
            f'Approved {submission.user.username}\'s week of {submission.period_start}.')
    elif decision == 'reject':
        submission.reject(user=request.user, notes=notes)
        messages.success(request,
            f'Rejected {submission.user.username}\'s week of {submission.period_start}; '
            f'their entries are detached so they can fix and re-submit.')
    else:
        messages.error(request, 'Pick approve or reject.')
    return redirect('psa:timesheet_approval_queue')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def timesheet_bulk_decide(request):
    """
    Phase 25 v2 (v3.17.249): bulk approve / reject TimesheetSubmissions
    by pk. POST `submission_ids` (multi-value) and `decision` (approve | reject).
    Staff/superuser only.
    """
    from ..models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff can decide timesheets.')
        return redirect('core:dashboard')
    decision = request.POST.get('decision') or ''
    if decision not in ('approve', 'reject'):
        messages.error(request, 'Pick approve or reject.')
        return redirect('psa:timesheet_approval_queue')
    ids = request.POST.getlist('submission_ids')
    qs = TimesheetSubmission.objects.filter(pk__in=ids, status='pending')
    if not request.user.is_superuser:
        qs = qs.exclude(user=request.user)  # never your own (see timesheet_decide)
    notes = (request.POST.get('notes') or '').strip()[:5000]
    from core.bulk_preview import render_preview, wants_preview
    if wants_preview(request):
        # 113.11: the submissions this decision would change, before it runs.
        from django.urls import reverse
        affected = list(qs.select_related('user').order_by('period_start', 'user__username'))
        verb = 'Approve' if decision == 'approve' else 'Reject'
        return render_preview(
            request, title=f'{verb} timesheets', action_label=verb, danger=decision == 'reject',
            rows=[{'label': f'{sub.user.username}, week of {sub.period_start}',
                   'detail': f'{sub.total_minutes} min, {sub.total_billable_minutes} billable'}
                  for sub in affected],
            skipped=len([i for i in ids if str(i).isdigit()]) - len(affected),
            note=('Rejected weeks have their entries detached so the technician can fix and '
                  're-submit them.') if decision == 'reject' else '',
            columns=('Timesheet', 'Time'),
            cancel_url=reverse('psa:timesheet_approval_queue'))
    n = 0
    for sub in qs:
        if decision == 'approve':
            sub.approve(user=request.user, notes=notes)
        else:
            sub.reject(user=request.user, notes=notes)
        n += 1
    if n:
        verb = 'approved' if decision == 'approve' else 'rejected'
        messages.success(request, f'{verb.capitalize()} {n} timesheet{"s" if n != 1 else ""}.')
    else:
        messages.info(request, 'No pending submissions matched.')
    return redirect('psa:timesheet_approval_queue')


def _may_approve_timesheets(request):
    """Timesheet review: superusers, and MSP staff whose role holds
    timesheets_approve everywhere (64.8; derived from resourcing_approve_leave,
    the flag that gated it before, for existing roles). Staff without a
    global role keep the access they had."""
    if request.user.is_superuser:
        return True
    if not getattr(request, 'is_staff_user', False):
        return False
    from accounts.permission_utils import orgs_with_perm
    return orgs_with_perm(request.user, 'timesheets_approve') is None


def _can_see_time_entry_history(user, entry, request):
    """The entry's own technician, or staff who can see its ticket (117.49:
    any staff member read any customer's entry by pk)."""
    if user.is_superuser or entry.user_id == user.pk:
        return True
    if not getattr(request, 'is_staff_user', False):
        return False
    return _scoped_ticket_qs(request).filter(pk=entry.ticket_id).exists()


@login_required
@require_psa_enabled
def time_entry_history(request, pk):
    """Phase 25: one time entry's approval trail — submitted, approved or
    rejected (by whom, when, with what note) and any change after approval.
    Staff, superusers and the entry's own technician."""
    from ..models import TicketTimeEntry, TimeEntryAuditEvent
    entry = TicketTimeEntry.objects.select_related('ticket', 'user', 'submission').filter(pk=pk).first()
    events = TimeEntryAuditEvent.objects.filter(entry_ref=pk).select_related('actor', 'submission')
    if entry is None:
        # Deleted: the trail remains, for staff who see every customer's
        # tickets only (the ticket, and so its customer, is gone: 117.49).
        from accounts.permission_utils import orgs_with_perm
        if not (request.user.is_superuser or (getattr(request, 'is_staff_user', False)
                                              and orgs_with_perm(request.user, 'tickets_view') is None)) \
                or not events.exists():
            raise Http404
    elif not _can_see_time_entry_history(request.user, entry, request):
        raise Http404
    locked = bool(entry and entry.submission_id and entry.submission.status == 'approved')
    return render(request, 'psa/time_entry_history.html', {
        'entry': entry, 'entry_ref': pk, 'events': events, 'locked': locked,
        'can_correct': locked and request.user.is_superuser,
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_correct(request, pk):
    """Phase 25: a superuser changes an entry after its timesheet was
    approved. A reason is required and the change is recorded field by
    field on the entry's trail (and in the audit log)."""
    from ..models import TicketTimeEntry
    if not request.user.is_superuser:
        raise Http404
    entry = get_object_or_404(TicketTimeEntry.objects.select_related('submission', 'ticket'), pk=pk)
    back = redirect('psa:time_entry_history', pk=pk)
    if not (entry.submission_id and entry.submission.status == 'approved'):
        messages.info(request, 'This entry is not locked by an approved timesheet.')
        return back
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'Give a reason for changing an approved entry.')
        return back
    try:
        minutes = int(request.POST.get('duration_minutes') or entry.duration_minutes)
        if minutes < 0:
            raise ValueError
    except ValueError:
        messages.error(request, 'Minutes must be a whole number, zero or more.')
        return back
    entry.duration_minutes = minutes
    entry.is_billable = (request.POST.get('is_billable') or '') in ('1', 'on', 'true')
    # Phase 101.5: a classification change on approved time goes through
    # here (save re-allocates the prepaid hours through the ledger), never
    # on time already on a live invoice.
    from ..billing import ticket_charges as _tc
    cls = (request.POST.get('classification') or '').strip()
    if cls and cls in _tc.CLASSIFICATION_CODES and cls != entry.classification:
        if _tc.entry_on_invoice(entry):
            messages.error(request, 'This time is on an invoice. Void or credit the invoice before '
                                    'reclassifying it.')
            return back
        entry.classification = cls
    elif entry.classification and entry.is_billable != (
            entry.classification not in TicketTimeEntry.NO_CHARGE_CLASSIFICATIONS):
        # Only the billable box changed: keep the classification in step.
        entry.classification = 'billable' if entry.is_billable else 'non_billable'
    entry.notes = (request.POST.get('notes') if 'notes' in request.POST else entry.notes) or ''
    entry.save(_force_unlock=True, _audit_user=request.user, _audit_note=reason)
    AuditLog.log(
        user=request.user, action='update', organization=entry.ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'time entry {entry.pk} on {entry.ticket.ticket_number}',
        description=f'Changed approved time entry {entry.pk}: {reason[:200]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Entry changed; the change is on its approval trail.')
    return back


@login_required
@require_psa_enabled
@audited_export('timesheet_payroll_export', object_type='psa.TimesheetSubmission')
def timesheet_payroll_export(request):
    """
    Phase 25 v2 (v3.17.249): payroll CSV export. Returns approved
    TimesheetSubmission rows in a date range, one row per (tech, week)
    with total minutes + billable minutes. Tools like QuickBooks Time /
    Gusto can map this directly.

    Query params:
      ?start=YYYY-MM-DD&end=YYYY-MM-DD
        — period_start within the inclusive range. Defaults to last 30
          days.
    """
    from ..models import TimesheetSubmission
    from datetime import date as _date, timedelta as _td
    from django.http import HttpResponse
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    if not (request.user.is_superuser or is_staff):
        messages.error(request, 'Only staff can export payroll.')
        return redirect('core:dashboard')
    # Every technician's hours: the team-view flag (MSP staff without a
    # global role keep it, as before).
    from accounts.permission_utils import orgs_with_perm
    if orgs_with_perm(request.user, 'resourcing_view_team') is not None:
        raise PermissionDenied("You don't have the 'resourcing_view_team' permission.")
    # Payroll data (64.8): also resourcing_view_payroll.
    from accounts.permission_utils import staff_holds_everywhere
    if not staff_holds_everywhere(request.user, 'resourcing_view_payroll'):
        raise PermissionDenied("You don't have the 'resourcing_view_payroll' permission.")

    today = timezone.localdate()
    try:
        start = _date.fromisoformat(request.GET.get('start') or
                                     (today - _td(days=30)).isoformat())
        end = _date.fromisoformat(request.GET.get('end') or today.isoformat())
    except ValueError:
        messages.error(request, 'Invalid date range.')
        return redirect('psa:timesheet_approval_queue')

    qs = (TimesheetSubmission.objects
          .filter(status='approved',
                  period_start__gte=start, period_start__lte=end)
          .select_related('user', 'decided_by').order_by('user__username', 'period_start')
          # The totals read every entry: one query for all, not two per row (153.86).
          .prefetch_related('entries'))

    resp = HttpResponse(content_type='text/csv')
    resp['Content-Disposition'] = (
        f'attachment; filename="payroll-{start.isoformat()}-to-{end.isoformat()}.csv"'
    )
    w = csv_safe.writer(resp)
    w.writerow([
        'Username', 'Email', 'Period start', 'Period end',
        'Total minutes', 'Billable minutes', 'Approved at', 'Approved by',
    ])
    for sub in qs:
        w.writerow([
            sub.user.username,
            sub.user.email or '',
            sub.period_start.isoformat(),
            sub.period_end.isoformat(),
            sub.total_minutes,
            sub.total_billable_minutes,
            sub.decided_at.isoformat() if sub.decided_at else '',
            sub.decided_by.username if sub.decided_by_id else '',
        ])
    return resp
