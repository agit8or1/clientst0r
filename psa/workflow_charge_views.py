"""Workflow charges waiting for billing approval (roadmap 91.4).

A workflow rule's "Add a charge" step creates the charge at once only when the
amount is within the rule's automatic charge limit; anything above it (every
charge when the rule has no limit) is held as a pending WorkflowCharge and no
Charge exists until someone approves it here.

GET  rules/charge-approvals/                 held charges the user may decide
POST rules/charge-approvals/<pk>/decide/     action=approve|reject [note]

Who: MSP staff holding `billing_manage_charges` at the ticket's customer
(psa.billing.queue.can, the rule used for every other charge). Customer users
and customers out of reach get 404. Every decision is audited; a decision is
taken once (the row is locked and must still be pending).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .feature_flags import require_psa_enabled

PERM = 'billing_manage_charges'


def _staff_or_404(user):
    from .visibility import is_msp_staff
    if not is_msp_staff(user):
        raise Http404()


def decidable(user, qs):
    """`qs` (WorkflowCharge) narrowed to the customers where `user` may add
    charges."""
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, PERM)
    if allowed is None:
        return qs
    return qs.filter(ticket__organization_id__in=allowed)


@login_required
@require_psa_enabled
def workflow_charge_approvals(request):
    from .models import WorkflowCharge
    _staff_or_404(request.user)
    base = WorkflowCharge.objects.select_related('rule', 'ticket', 'ticket__organization', 'decided_by')
    pending = list(decidable(request.user, base.filter(status=WorkflowCharge.STATUS_PENDING))
                   .order_by('created_at')[:200])
    recent = list(decidable(request.user, base.filter(status__in=[WorkflowCharge.STATUS_APPROVED,
                                                                  WorkflowCharge.STATUS_REJECTED]))
                  .order_by('-decided_at')[:25])
    return render(request, 'psa/workflow_charge_approvals.html', {'pending': pending, 'recent': recent})


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_charge_decide(request, pk):
    from datetime import date
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    from .billing.queue import can
    from .models import Charge, WorkflowCharge
    _staff_or_404(request.user)
    action = (request.POST.get('action') or '').strip()
    note = (request.POST.get('note') or '').strip()[:500]
    if action not in ('approve', 'reject'):
        messages.error(request, 'Pick approve or reject.')
        return redirect('psa:workflow_charge_approvals')
    with transaction.atomic():
        item = (WorkflowCharge.objects.select_for_update()
                .select_related('ticket', 'ticket__organization', 'rule').filter(pk=pk).first())
        if item is None or item.ticket is None:
            raise Http404()
        org = item.ticket.organization
        if not can(request.user, org, PERM):
            # Out of reach (another customer, or no billing permission there):
            # indistinguishable from a missing row.
            from accounts.role_audit import record_denied
            record_denied(request, PERM, organization=org)
            raise Http404()
        if item.status != WorkflowCharge.STATUS_PENDING:
            messages.info(request, 'That charge was already decided.')
            return redirect('psa:workflow_charge_approvals')
        if action == 'approve':
            client = getattr(item.ticket, 'client_org', None) or org
            charge = Charge.objects.create(
                organization=org, client_org=client, description=item.description or
                f'Auto-charge for ticket {item.ticket.ticket_number}',
                amount=item.amount, currency=item.currency or 'USD', charge_date=date.today(),
                is_credit=item.is_credit, recurrence='once', ticket=item.ticket, created_by=request.user,
                notes=(f'Workflow rule "{item.rule.name}" for ticket {item.ticket.ticket_number}; '
                       f'approved by {request.user.get_username()}' + (f': {note}' if note else '')),
            )
            item.charge = charge
            item.status = WorkflowCharge.STATUS_APPROVED
        else:
            item.status = WorkflowCharge.STATUS_REJECTED
        item.decided_by = request.user
        item.decided_at = timezone.now()
        item.decision_note = note
        item.save(update_fields=['charge', 'status', 'decided_by', 'decided_at', 'decision_note'])
        AuditLog.log(
            user=request.user, action='update', organization=org,
            object_type='psa.WorkflowCharge', object_id=item.pk,
            object_repr=f'{item.amount} {item.currency} on {item.ticket.ticket_number}',
            description=(f'{"Approved" if action == "approve" else "Rejected"} workflow charge '
                         f'{item.amount} {item.currency} from rule "{item.rule.name}" on ticket '
                         f'{item.ticket.ticket_number}' + (f': {note}' if note else '')),
            ip_address=get_client_ip(request), path=request.path,
        )
    messages.success(request, 'Charge approved and added.' if action == 'approve' else 'Charge rejected.')
    return redirect('psa:workflow_charge_approvals')
