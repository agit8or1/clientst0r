"""My Work: the technician workspace page."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from core.middleware import get_request_organization
from django.urls import reverse
from ..models import PSAApproval, TicketTimeEntry
from ..visibility import scope_staff_approvals
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render
from ._common import _scoped_ticket_qs, logger
from .changes import _scoped_change_request_qs


# ---------------------------------------------------------------------------
# My Work — technician workspace (/psa/my-work/)
# ---------------------------------------------------------------------------

MY_WORK_LIMIT = 25


def _my_work_approvals(request):
    """Pending approval queues this user can act on. MSP staff only.

    Each entry reuses the scoping of the page its link opens, so a count here
    matches what that page lists:
      * PSA approvals — approval_list (current customer if one is selected,
        else every customer for MSP staff), status pending.
      * Timesheets   — timesheet_approval_queue (superuser / Staff profile).
      * Change CAB   — pending_cab changes where this user is a required
        approver and has not voted yet (needs change_approve_cab). The linked
        list shows every pending_cab change, not only the ones awaiting you.
      * Invoices     — invoice_list scoping, requires_approval set; shown to
        whoever invoice_approve admits (require_admin: a superuser, MSP staff
        whose grants hold an admin permission, or an admin membership; 117.44:
        not the Django admin-site flag).
    """
    from accounts.permission_utils import user_has_perm
    from ..models import Invoice, TimesheetSubmission

    org = get_request_organization(request)
    staff_flag = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    queues = []

    approvals = PSAApproval.objects.select_related('related_ticket', 'requested_by')
    if org is not None:
        approvals = approvals.filter(organization=org)
    elif not staff_flag:
        approvals = approvals.none()
    else:
        approvals = scope_staff_approvals(approvals, request.user)
    approvals = approvals.filter(status='pending').order_by('-requested_at')
    approvals_url = reverse('psa:approval_list') + '?status=pending'

    def _approval_rows(qs):
        return [{
            'title': a.object_repr or f'{a.get_kind_display()} #{a.pk}',
            'context': (a.get_kind_display()
                        + (' · customer sign-off' if a.is_client_approval else '')),
            'when': a.requested_at,
            'url': approvals_url,
        } for a in qs]
    queues.append({
        'key': 'psa', 'label': 'Approvals', 'icon': 'fa-circle-check',
        'count': approvals.count(),
        'url': approvals_url,
        'items': _approval_rows(approvals[:5]),
        # Phase 110.4: every record the count counts (the dashboard figure's
        # records page and CSV); evaluated only when asked for.
        'records': (lambda qs=approvals: _approval_rows(qs)),
    })

    if staff_flag:
        sheets = (TimesheetSubmission.objects.filter(status='pending')
                  .select_related('user').order_by('-submitted_at'))
        sheets_url = reverse('psa:timesheet_approval_queue')

        def _sheet_rows(qs):
            return [{
                'title': (f'{s.user.get_full_name() or s.user.username} '
                          f'— week of {s.period_start}'),
                'context': '', 'when': s.submitted_at, 'url': sheets_url,
            } for s in qs]
        queues.append({
            'key': 'timesheets', 'label': 'Timesheets', 'icon': 'fa-clock',
            'count': sheets.count(),
            'url': sheets_url,
            'items': _sheet_rows(sheets[:5]),
            'records': (lambda qs=sheets: _sheet_rows(qs)),
        })

    if user_has_perm(request.user, 'change_approve_cab'):
        changes = (_scoped_change_request_qs(request)
                   .filter(implementation_status='pending_cab',
                           required_approvers=request.user)
                   .exclude(cab_votes__user=request.user)
                   .distinct().order_by('-created_at'))
        def _change_rows(qs):
            return [{
                'title': f'{c.ticket.ticket_number} {c.ticket.subject}',
                'context': f'{c.get_risk_display()} risk', 'when': c.created_at,
                'url': reverse('psa:change_request_detail',
                               args=[c.ticket.ticket_number]),
            } for c in qs]
        queues.append({
            'key': 'cab', 'label': 'Change votes', 'icon': 'fa-code-branch',
            'count': changes.count(),
            'url': reverse('psa:change_request_list') + '?status=pending_cab',
            'items': _change_rows(changes[:5]),
            'records': (lambda qs=changes: _change_rows(qs)),
        })

    from core.decorators import passes_require_admin
    if passes_require_admin(request):
        invoices = Invoice.objects.select_related('client_org')
        if org is not None:
            invoices = invoices.filter(organization=org)
        elif not staff_flag:
            invoices = invoices.none()
        invoices = invoices.filter(requires_approval=True).order_by('-created_at')
        def _invoice_rows(qs):
            return [{
                'title': i.invoice_number,
                'context': (i.approval_reason
                            or (i.client_org.name if i.client_org_id else '')),
                'when': i.created_at,
                'url': reverse('psa:invoice_detail', args=[i.pk]),
            } for i in qs]
        queues.append({
            'key': 'invoices', 'label': 'Invoices on hold', 'icon': 'fa-file-invoice',
            'count': invoices.count(),
            'url': reverse('psa:invoice_list'),
            'items': _invoice_rows(invoices[:5]),
            'records': (lambda qs=invoices: _invoice_rows(qs)),
        })

    # RMM approvals (rmm_permissions.approvals): other technicians' requests
    # this user qualifies to approve now. Only the customer, the kind of
    # action and the requester are shown; the details stay on the page.
    try:
        from rmm_permissions import approvals as rmm_approvals
        from rmm_permissions import catalog as rmm_catalog
        from rmm_permissions.decision import is_technician
        if request.user.is_superuser or is_technician(request.user):
            waiting = [a for a in rmm_approvals.open_for(request.user).exclude(requester=request.user)[:50]
                       if not rmm_approvals.refusal(a, request.user)]
            if waiting:
                rmm_url = reverse('rmm_permissions:approvals')
                rmm_rows = [{
                    'title': (rmm_catalog.ACTIONS[a.action].label if a.action in rmm_catalog.ACTIONS
                              else a.action),
                    'context': f'{a.organization.name} · asked by {a.requester.get_username()}',
                    'when': a.created_at, 'url': rmm_url,
                } for a in waiting]
                queues.append({
                    'key': 'rmm', 'label': 'RMM approvals', 'icon': 'fa-user-shield',
                    'count': len(waiting), 'url': rmm_url,
                    'items': rmm_rows[:5],
                    'records': (lambda rows=rmm_rows: rows),
                })
    except Exception:  # noqa: BLE001 — a broken queue must not take My Work down
        logger.debug('My Work: RMM approvals unavailable', exc_info=True)
    return queues


def _my_work_appointments(user):
    """Scheduled tasks assigned to this user — the TaskAssignment rows the
    mobile dispatch board and calendar read. Still-open overdue tasks plus
    today and the next 7 days, soonest first."""
    from datetime import datetime, time, timedelta
    from scheduling.models import TaskAssignment
    now = timezone.now()
    today = timezone.localdate()
    today_start = timezone.make_aware(datetime.combine(today, time.min))
    window_end = today_start + timedelta(days=8)
    qs = (TaskAssignment.objects
          .filter(user=user,
                  task__status__in=['pending', 'in_progress', 'overdue'],
                  task__due_date__isnull=False,
                  task__due_date__lt=window_end)
          .select_related('task', 'task__organization')
          .order_by('task__due_date'))
    rows = []
    for a in qs[:50]:
        due = a.task.due_date
        local_day = timezone.localtime(due).date()
        if due < now:
            bucket = 'overdue'
        elif local_day == today:
            bucket = 'today'
        else:
            bucket = 'upcoming'
        rows.append({'assignment': a, 'task': a.task, 'due': due,
                     'bucket': bucket, 'is_today': local_day == today})
    return rows


@login_required
@require_psa_enabled
def my_work(request):
    """Technician workspace: everything waiting on the signed-in user.

    Queue definitions live in psa/my_work.py and are shared with the ticket
    list's ?queue= filters, so each count here equals the list it links to.
    Tickets come from `_scoped_ticket_qs`, so a customer user sees only
    `client_can_view` tickets, and the queues read public comments only.
    ?scope=all (MSP staff only) widens the two waiting queues to every ticket.
    """
    from ..my_work import apply_work_queue, order_by_sla
    from ..visibility import is_msp_staff

    staff = is_msp_staff(request.user)
    scope_all = staff and request.GET.get('scope') == 'all'
    tab = request.GET.get('tab')
    if tab not in ('waiting_us', 'waiting_customer'):
        tab = 'waiting_us'

    base = _scoped_ticket_qs(request)
    mine = base.filter(assigned_to=request.user)
    list_url = reverse('psa:ticket_list')

    def section(qs, queue, assigned_me=True):
        qs = order_by_sla(apply_work_queue(qs, queue))
        prefix = 'assigned=me&' if assigned_me else ''
        return {
            'count': qs.count(),
            'tickets': list(qs[:MY_WORK_LIMIT]),
            'url': f'{list_url}?{prefix}queue={queue}',
        }

    open_sec = section(mine, 'open')
    replied_sec = section(mine, 'customer_replied')
    wait_src = base if scope_all else mine
    waiting_us = section(wait_src, 'waiting_us', assigned_me=not scope_all)
    waiting_customer = section(wait_src, 'waiting_customer', assigned_me=not scope_all)

    now = timezone.now()
    timers = []
    for te in (TicketTimeEntry.objects
               .filter(user=request.user, ended_at__isnull=True,
                       ticket__in=base.values('pk'))
               .select_related('ticket', 'ticket__organization')
               .order_by('started_at')):
        secs = max(0, int((now - te.started_at).total_seconds()))
        timers.append({'entry': te, 'elapsed_seconds': secs,
                       'elapsed': f'{secs // 3600}:{(secs % 3600) // 60:02d}'})

    approvals = _my_work_approvals(request) if staff else []
    reminders = []
    if staff:
        from ..reminders import reminders_for
        reminders = list(reminders_for(request.user, base).order_by('remind_at')[:MY_WORK_LIMIT])
    appointments = _my_work_appointments(request.user)
    # SLA risk, alerts, device health, maintenance, recent devices, remote
    # sessions, jobs to review and (OPTIONAL AI) suggestions — MSP staff
    # only, scoped to the technician's customers (core/workspace.py).
    from core.workspace import my_work_panels
    panels = my_work_panels(request, base, scope_all=scope_all)

    return render(request, 'psa/my_work.html', {
        'panels': panels,
        'is_staff_view': staff,
        'scope_all': scope_all,
        'tab': tab,
        'open_sec': open_sec,
        'replied_sec': replied_sec,
        'waiting_us': waiting_us,
        'waiting_customer': waiting_customer,
        'timers': timers,
        'approvals': approvals,
        'approvals_total': sum(q['count'] for q in approvals),
        'appointments': appointments,
        'reminders': reminders,
        'reminders_due': sum(1 for r in reminders if r.remind_at <= now),
        'appointments_today': sum(1 for a in appointments if a['is_today']),
        'limit': MY_WORK_LIMIT,
        'now': now,
    })
