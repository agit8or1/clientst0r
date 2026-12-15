"""Vault access pages (roadmap 151.12, WP-08).

* ``access_overview`` — Vault → Access: your requests, grants and checkouts;
  for approvers the active grants and checkouts of their customers.
* ``password_grant_create`` / ``grant_revoke`` — time-limited access grants
  (approver rights in the entry's customer; never to yourself).
* ``password_checkout`` / ``checkout_checkin`` — exclusive checkout.
* ``reveal_request_cancel`` — the requester withdraws a request.
* ``access_review`` — per customer: who can reveal, last disclosure, holdings;
  confirm or revoke (``vault_security_admin`` at the customer + confirmed identity).
* ``offboarding_report`` — what a person disclosed and still holds; one action
  revokes it all and queues rotation (install-wide ``vault_security_admin`` +
  confirmed identity).

Every change is decided by vault.policy.decide() where an action exists and
written with a durable audit row in the same transaction (vault.approvals).
Nothing here reads or shows a secret.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from accounts.permission_utils import filter_by_org_perm
from audit.guard import AuditUnavailable, unavailable_response
from core.models import Organization

from . import approvals
from .models import VaultAccessGrant, VaultCheckout, VaultRevealRequest
from .policy_state import can_admin_vault_security, can_view_vault_security
from .views import _decide_web, _lookup_password
from .views_classification import _fresh_auth


def _back(request, password=None):
    if password is not None and request.POST.get('next') == 'detail':
        return redirect('vault:password_detail', pk=password.pk)
    return redirect('vault:access_overview')


def _refuse(request, message, password=None):
    messages.error(request, message)
    return _back(request, password)


# --- overview -------------------------------------------------------------------

@login_required
def access_overview(request):
    now = timezone.now()
    user = request.user
    mine = {
        'requests': (VaultRevealRequest.objects.filter(requester=user)
                     .select_related('password').order_by('-requested_at')[:25]),
        'grants': (VaultAccessGrant.objects.filter(user=user, revoked_at__isnull=True, ends__gt=now)
                   .select_related('password', 'granted_by')),
        'checkouts': (VaultCheckout.objects.filter(user=user, checked_in_at__isnull=True)
                      .select_related('password')),
    }
    grants = (filter_by_org_perm(VaultAccessGrant.objects.filter(revoked_at__isnull=True, ends__gt=now), user,
                                 'vault_view')
              .exclude(user=user).select_related('password', 'user', 'granted_by', 'organization')[:200])
    checkouts = (filter_by_org_perm(VaultCheckout.objects.filter(checked_in_at__isnull=True), user, 'vault_view')
                 .exclude(user=user).select_related('password', 'user', 'organization')[:200])
    managed_grants = [g for g in grants if approvals.can_manage_grant(user, g)]
    managed_checkouts = [c for c in checkouts if approvals.can_manage_grant(user, c)]
    return render(request, 'vault/access/overview.html', {
        'mine': mine, 'grants': managed_grants, 'checkouts': managed_checkouts, 'now': now,
        'channel_labels': approvals.CHANNEL_LABELS, 'action_labels': approvals.ACTION_LABELS,
        'can_review': can_view_vault_security(user, None) or bool(_reviewable_orgs(user)),
        'can_offboard': can_view_vault_security(user, None),
    })


# --- requests ---------------------------------------------------------------------

@login_required
@require_POST
def reveal_request_cancel(request, pk):
    req = get_object_or_404(VaultRevealRequest.objects.select_related('password'), pk=pk, requester=request.user)
    try:
        approvals.cancel_request(request, req)
    except approvals.ApprovalError as e:
        messages.error(request, e.message)
    except AuditUnavailable:
        return unavailable_response(request)
    else:
        messages.success(request, 'Request withdrawn.')
    if request.POST.get('next') == 'detail':
        return redirect('vault:password_detail', pk=req.password_id)
    return redirect('vault:reveal_request_list')


# --- grants -----------------------------------------------------------------------

@login_required
@require_POST
def password_grant_create(request, pk):
    password, _ = _lookup_password(request, pk)
    User = get_user_model()
    grantee = User.objects.filter(pk=request.POST.get('user_id') or 0, is_active=True).first()
    if grantee is None:
        return _refuse(request, 'Choose the person to grant access to.', password)
    # The granting user needs approver rights for this entry (and is never the grantee).
    _access, decision = _decide_web(request, 'approve', password, requester_id=grantee.pk)
    if not decision.allowed:
        return _refuse(request, 'You cannot grant access to this entry.' if decision.status == 403
                       else decision.reason, password)
    try:
        approvals.create_grant(request, password, grantee, hours=request.POST.get('hours'),
                               channels=request.POST.getlist('channels'), reason=request.POST.get('reason', ''),
                               policy=decision.policy)
    except approvals.ApprovalError as e:
        return _refuse(request, e.message, password)
    except AuditUnavailable:
        return unavailable_response(request)
    messages.success(request, f'{grantee.get_username()} can use this entry without a new approval until the '
                              f'grant ends.')
    return _back(request, password)


@login_required
@require_POST
def grant_revoke(request, pk):
    grant = get_object_or_404(VaultAccessGrant.objects.select_related('password', 'user'), pk=pk)
    if not approvals.can_manage_grant(request.user, grant):
        raise PermissionDenied
    try:
        approvals.revoke_grant(request, grant)
    except approvals.ApprovalError as e:
        return _refuse(request, e.message, grant.password)
    except AuditUnavailable:
        return unavailable_response(request)
    messages.success(request, 'Grant revoked.')
    return _back(request, grant.password)


# --- checkouts --------------------------------------------------------------------

@login_required
@require_POST
def password_checkout(request, pk):
    password, _ = _lookup_password(request, pk)
    reason = (request.POST.get('reason') or '').strip()
    _access, decision = _decide_web(request, 'checkout', password, reason=reason)
    if not decision.allowed:
        return _refuse(request, decision.reason, password)
    try:
        checkout = approvals.check_out(request, password, hours=request.POST.get('hours'), reason=reason,
                                       channels=request.POST.getlist('channels') or ['web'],
                                       rotate_on_checkin=request.POST.get('rotate_on_checkin') == '1',
                                       policy=decision.policy)
    except approvals.ApprovalError as e:
        return _refuse(request, e.message, password)
    except AuditUnavailable:
        return unavailable_response(request)
    messages.success(request, f'Checked out until {timezone.localtime(checkout.due_at):%Y-%m-%d %H:%M}. '
                              f'Others cannot reveal it until you check it in.')
    return _back(request, password)


@login_required
@require_POST
def checkout_checkin(request, pk):
    checkout = get_object_or_404(VaultCheckout.objects.select_related('password', 'user'), pk=pk)
    if not approvals.can_manage_grant(request.user, checkout):
        raise PermissionDenied
    try:
        queued = approvals.check_in(request, checkout)
    except approvals.ApprovalError as e:
        return _refuse(request, e.message, checkout.password)
    except AuditUnavailable:
        return unavailable_response(request)
    messages.success(request, 'Checked in.' + (' A rotation task was opened for this entry.' if queued else ''))
    return _back(request, checkout.password)


# --- access review ----------------------------------------------------------------

def _reviewable_orgs(user):
    return [o for o in Organization.objects.filter(is_active=True).order_by('name')
            if can_view_vault_security(user, o)]


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def access_review(request):
    orgs = _reviewable_orgs(request.user)
    if not orgs:
        raise PermissionDenied
    org = None
    org_id = request.POST.get('org') or request.GET.get('org')
    if org_id:
        org = next((o for o in orgs if str(o.pk) == str(org_id)), None)
        if org is None:
            raise PermissionDenied
    if request.method == 'POST':
        if org is None or not can_admin_vault_security(request.user, org):
            raise PermissionDenied
        target = get_object_or_404(get_user_model(), pk=request.POST.get('user_id') or 0)
        action = request.POST.get('action')
        if action not in ('confirm', 'revoke'):
            messages.error(request, 'Unknown action.')
            return redirect(f"{reverse('vault:access_review')}?org={org.pk}")
        err = _fresh_auth(request)
        if err:
            messages.error(request, err)
            return redirect(f"{reverse('vault:access_review')}?org={org.pk}")
        try:
            if action == 'confirm':
                approvals.confirm_review(request, org, target)
                messages.success(request, f'Vault access of {target.get_username()} confirmed.')
            else:
                summary = approvals.revoke_review(request, org, target)
                messages.success(request, f"Revoked for {target.get_username()}: "
                                          f"{summary['approvals_cancelled']} approval(s), "
                                          f"{summary['grants_revoked']} grant(s), "
                                          f"{summary['checkouts_closed']} checkout(s). Their customer role is "
                                          f"unchanged; remove it under the customer's members.")
        except AuditUnavailable:
            return unavailable_response(request)
        return redirect(f"{reverse('vault:access_review')}?org={org.pk}")
    review = approvals.access_review(org) if org is not None else None
    return render(request, 'vault/access/review.html', {
        'orgs': orgs, 'org': org, 'review': review,
        'can_act': org is not None and can_admin_vault_security(request.user, org),
    })


# --- offboarding ------------------------------------------------------------------

@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def offboarding_report(request, user_id):
    if not can_view_vault_security(request.user, None):
        raise PermissionDenied
    target = get_object_or_404(get_user_model(), pk=user_id)
    if request.method == 'POST':
        if not can_admin_vault_security(request.user, None):
            raise PermissionDenied
        if target.pk == request.user.pk:
            messages.error(request, 'You cannot offboard yourself.')
            return redirect('vault:offboarding_report', user_id=target.pk)
        if (request.POST.get('confirm_text') or '').strip() != target.get_username():
            messages.error(request, 'Type the user name to confirm.')
            return redirect('vault:offboarding_report', user_id=target.pk)
        err = _fresh_auth(request)
        if err:
            messages.error(request, err)
            return redirect('vault:offboarding_report', user_id=target.pk)
        try:
            summary = approvals.offboard_vault(request, target)
        except AuditUnavailable:
            return unavailable_response(request)
        messages.success(request, f"Vault access of {target.get_username()} revoked: "
                                  f"{summary['approvals_cancelled']} approval(s), {summary['grants_revoked']} "
                                  f"grant(s), {summary['checkouts_closed']} checkout(s), "
                                  f"{summary['extension_tokens_revoked']} extension token(s); "
                                  f"{summary['rotations_queued']} rotation task(s) opened.")
        return redirect('vault:offboarding_report', user_id=target.pk)
    report = approvals.offboarding_report(target)
    return render(request, 'vault/access/offboarding.html', {
        'report': report, 'target': target,
        'can_act': can_admin_vault_security(request.user, None) and target.pk != request.user.pk,
    })


@login_required
def offboarding_index(request):
    if not can_view_vault_security(request.user, None):
        raise PermissionDenied
    q = (request.GET.get('q') or '').strip()
    users = get_user_model().objects.order_by('username')
    if q:
        users = users.filter(username__icontains=q)
    return render(request, 'vault/access/offboarding_index.html', {'users': users[:100], 'q': q})
