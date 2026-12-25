"""PSA approvals."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from ..visibility import is_msp_staff, scope_staff_approvals
from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import PSAApproval
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from ._common import _require_org_perm


def _require_approvals_staff(request):
    """The internal Approvals pages are for MSP staff. Customer users decide
    their own sign-offs in the portal (Approvals there)."""
    from django.core.exceptions import PermissionDenied
    if not is_msp_staff(request.user):
        raise PermissionDenied('Approvals are for MSP staff.')


@login_required
@require_psa_enabled
def approval_list(request):
    """Tenant-scoped list of PSA approvals (pending first)."""
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.select_related('requested_by', 'decided_by', 'related_ticket')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):  # else branch scopes staff
        qs = qs.none()
    else:
        qs = scope_staff_approvals(qs, request.user)
    status = request.GET.get('status', 'pending')
    if status in {'pending', 'approved', 'denied', 'cancelled'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/approval_list.html', {
        'approvals': qs.order_by('-requested_at')[:200],
        'status_filter': status,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def approval_decide(request, pk):
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    else:
        qs = scope_staff_approvals(qs, request.user)
    approval = get_object_or_404(qs, pk=pk)
    if approval.status != 'pending':
        messages.error(request, 'This approval has already been decided.')
        return redirect('psa:approval_list')
    if approval.is_client_approval:
        # A customer sign-off means the customer agreed; staff can't give it
        # on their behalf.
        messages.error(request, 'This is a customer sign-off. The customer '
                                'approves or denies it in the portal.')
        return redirect('psa:approval_list')

    decision = request.POST.get('decision')
    comment = (request.POST.get('comment') or '').strip()
    if decision not in {'approve', 'deny'}:
        messages.error(request, 'Pick approve or deny.')
        return redirect('psa:approval_list')
    if approval.object_type == 'backup_monitoring.RestoreRequest':
        # 74.11: a restore is approved on the request's own page, where its
        # permission (approve_backup_restore), the second-person rule and the
        # step-up confirmation apply.
        messages.error(request, 'Approve or deny restore requests on the restore request page '
                                '(Backup Monitoring -> Restore requests); it asks you to confirm your password.')
        return redirect('psa:approval_list')
    if approval.object_type == 'customer360.DocumentationProposal':
        # 116.24: the proposal's own reviewer rule (the record's edit
        # permission, no self-approval) applies here too, and the proposal
        # records the decision.
        from customer360.doc_proposals import decide_from_approval
        try:
            decide_from_approval(request, approval, decision == 'approve', comment)
        except (ValueError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return redirect('psa:approval_list')
        messages.success(request, f'{decision.title()}d.')
        return redirect('psa:approval_list')
    if approval.object_type == 'customer360.PendingChange':
        # 116.29: a requested change to a verified critical record; the
        # customer's approver permission applies and approving applies it.
        from customer360.change_requests import decide_from_approval as c360_change_decide
        try:
            c360_change_decide(request, approval, decision == 'approve', comment)
        except (ValueError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return redirect('psa:approval_list')
        messages.success(request, f'{decision.title()}d.')
        return redirect('psa:approval_list')
    if (decision == 'approve' and approval.requested_by_id == request.user.pk
            and not request.user.is_superuser):
        # An approval is a second person's sign-off; approving your own
        # request (expense, quote, AI action...) would make it a formality.
        messages.error(request, 'You requested this approval, so someone else has to approve it.')
        return redirect('psa:approval_list')
    if approval.kind == 'action':
        # AI actions: the AI approval capability for that customer.
        _require_org_perm(request, approval.organization_id, 'psa_ai_approve_action')
    if approval.kind == 'quote':
        # 64.8: a quote's approval chain signs off its pricing (discounts and
        # exceptions): quotes_approve_discount for that customer.
        _require_org_perm(request, approval.organization_id, 'quotes_approve_discount')

    try:
        approval.decide(user=request.user, approved=(decision == 'approve'), comment=comment)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('psa:approval_list')
    # Phase 20 v6 (v3.17.274): the model's decide() now writes the
    # AuditLog row; the view just redirects.
    messages.success(request, f'{decision.title()}d.')
    return redirect('psa:approval_list')


@login_required
@require_psa_enabled
def approval_history(request, pk):
    """Phase 20 v6 (v3.17.274): per-approval audit trail viewer."""
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    else:
        qs = scope_staff_approvals(qs, request.user)
    approval = get_object_or_404(qs, pk=pk)
    return render(request, 'psa/approval_history.html', {
        'approval': approval,
        'history': approval.history(),
    })
