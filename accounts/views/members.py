"""Customer members: list, suspend, reactivate, welcome e-mail, add, edit, remove, ownership transfer.

accounts.views.members: moved verbatim from accounts/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.models import User
from django.db.models import Q
from core.models import Organization
from core.decorators import require_owner
from ..models import Membership
from ..forms import MembershipForm
from audit.guard import audited_change
from .common import logger


@login_required
def member_list(request):
    """
    List all members in the current organization.
    """
    from core.middleware import get_request_organization

    org = get_request_organization(request)
    if not org:
        messages.error(request, 'No organization selected.')
        return redirect('accounts:organization_list')

    # Get user's membership to check permissions
    membership = request.user.memberships.filter(organization=org, is_active=True).first()
    if not membership:
        messages.error(request, 'You are not a member of this organization.')
        return redirect('accounts:organization_list')

    # Get all members (including suspended)
    members = Membership.objects.filter(
        organization=org
    ).select_related('user', 'role_template').order_by('-created_at')

    from ..permission_utils import user_has_org_perm
    return render(request, 'accounts/member_list.html', {
        'current_organization': org,
        'members': members,
        'current_membership': membership,
        'can_manage_members': user_has_org_perm(request.user, org, 'org_manage_members'),
        'is_owner': membership.is_owner() or request.user.is_superuser,
    })


@login_required
@audited_change('membership_suspend')
def member_suspend(request, member_id):
    """Suspend a member (set is_active=False)."""
    from core.middleware import get_request_organization

    org = get_request_organization(request)
    if not org:
        messages.error(request, 'No organization selected.')
        return redirect('accounts:organization_list')

    if request.method != 'POST':
        return redirect('accounts:member_list')

    # Get member to suspend
    member = get_object_or_404(Membership, pk=member_id, organization=org)

    # Cannot suspend yourself
    if member.user == request.user:
        messages.error(request, 'You cannot suspend yourself.')
        return redirect('accounts:member_list')

    from ..delegation import can_manage_member, check_owner_change
    from ..role_audit import record_delegation_denied
    verdict = can_manage_member(request.user, org, member)
    if verdict:
        verdict = check_owner_change(member, deactivate=True)
    if not verdict:
        record_delegation_denied(request, 'suspend member', verdict.reason, organization=org, target=member)
        messages.error(request, verdict.reason)
        return redirect('accounts:member_list')

    # Suspend the member
    member.is_active = False
    member.save()

    messages.success(request, f'User {member.user.username} has been suspended.')
    return redirect('accounts:member_list')


@login_required
@audited_change('membership_reactivate')
def member_reactivate(request, member_id):
    """Reactivate a suspended member (set is_active=True)."""
    from core.middleware import get_request_organization

    org = get_request_organization(request)
    if not org:
        messages.error(request, 'No organization selected.')
        return redirect('accounts:organization_list')

    if request.method != 'POST':
        return redirect('accounts:member_list')

    # Get member to reactivate
    member = get_object_or_404(Membership, pk=member_id, organization=org)

    # Reactivating restores everything the membership holds, so it takes the
    # same authority as assigning that role.
    from ..delegation import can_assign_role
    from ..role_audit import record_delegation_denied
    verdict = can_assign_role(request.user, org, member.role_template, simple_role=member.role,
                              target_membership=member, additional_roles=list(member.additional_roles.all()))
    if not verdict:
        record_delegation_denied(request, 'reactivate member', verdict.reason, organization=org, target=member)
        messages.error(request, verdict.reason)
        return redirect('accounts:member_list')

    # Reactivate the member
    member.is_active = True
    member.save()

    messages.success(request, f'User {member.user.username} has been reactivated.')
    return redirect('accounts:member_list')


def send_member_welcome_email(membership, request=None, *, invited_by=None):
    """
    v3.17.214: Send a short welcome email to a user who was just added
    to an organization. Best-effort — failures are logged, never raised
    (so a transient SMTP outage can't block the membership creation).

    Returns True on send, False on skip / failure. Skips when:
    - the user has no email on file
    - the user is being added to their own / the staff org and is_active=False
      (uninitialized account — portal_invite handles those)
    """
    from django.core.mail import EmailMultiAlternatives
    user = membership.user
    if not user.email:
        return False
    org_name = membership.organization.name
    role_label = membership.get_role_display()
    inviter = invited_by or getattr(membership, 'invited_by', None)
    inviter_line = ''
    if inviter and getattr(inviter, 'username', ''):
        full = (f'{inviter.first_name} {inviter.last_name}').strip() or inviter.username
        inviter_line = f'You were added by {full}.\n\n'
    login_url = ''
    if request is not None:
        try:
            login_url = request.build_absolute_uri('/')
        except Exception:
            login_url = ''
    subject = f'You have been added to {org_name}'
    text = (
        f'Hello{(" " + (user.first_name or user.username))},\n\n'
        f'You now have access to {org_name} as {role_label}.\n\n'
        f'{inviter_line}'
        + (f'Sign in here: {login_url}\n\n' if login_url else '')
        + 'If you did not expect this, please contact your administrator.\n'
    )
    try:
        msg = EmailMultiAlternatives(subject, text, to=[user.email])
        msg.send(fail_silently=False)
        return True
    except Exception as exc:
        logger.warning('member welcome email failed for %s: %s', user.email, exc)
        return False


def _member_admin_or_redirect(request, org, perm='org_manage_members'):
    """The URL's organization decides, not the selected one: a role held at
    one customer never manages another customer's members."""
    from ..permission_utils import user_has_org_perm
    if user_has_org_perm(request.user, org, perm):
        return None
    if perm == 'org_manage_members' and user_has_org_perm(request.user, org, 'org_invite_members'):
        return None
    from ..role_audit import record_denied
    record_denied(request, perm, organization=org)
    messages.error(request, "You don't have permission to manage members of this organization.")
    return redirect('accounts:organization_detail', org_id=org.id)


@login_required
@require_owner
@audited_change('membership_add')
def member_add(request, org_id):
    """
    Add member to organization: needs org_invite_members (or
    org_manage_members) at this organization, and the role must be within
    the actor's delegation authority (accounts.delegation).
    """
    org = get_object_or_404(Organization, id=org_id)
    denied = _member_admin_or_redirect(request, org)
    if denied:
        return denied

    if request.method == 'POST':
        form = MembershipForm(request.POST, organization=org, actor=request.user)
        if form.is_valid():
            # Check if adding by email or selecting existing user
            email = form.cleaned_data.get('email')
            user = form.cleaned_data.get('user')

            if email:
                # Try to find user by email
                try:
                    user = User.objects.get(email=email)
                except User.DoesNotExist:
                    messages.error(request, f"No user found with email: {email}")
                    return redirect('accounts:member_add', org_id=org.id)

            if user:
                from ..delegation import can_assign_role
                verdict = can_assign_role(request.user, org, form.cleaned_data.get('role_template'),
                                          simple_role=form.cleaned_data.get('role'), target_user=user,
                                          additional_roles=list(form.cleaned_data.get('additional_roles') or []))
                if not verdict:
                    from ..role_audit import record_delegation_denied
                    record_delegation_denied(request, 'add member', verdict.reason, organization=org, target=user)
                    messages.error(request, verdict.reason)
                    return redirect('accounts:member_add', org_id=org.id)
                # Check if already a member
                existing = Membership.objects.filter(
                    user=user,
                    organization=org,
                    is_active=True
                ).exists()

                if existing:
                    messages.warning(request, f"{user.username} is already a member of this organization.")
                else:
                    membership = form.save(commit=False)
                    membership.user = user
                    membership.organization = org
                    membership.is_active = True
                    membership.invited_by = request.user
                    membership.save()
                    form.save_m2m()
                    from ..role_audit import record as audit_record
                    audit_record('invite.sent', target_type='membership', target_id=membership.pk,
                                 target_repr=f'{user.username} @ {org.name}', organization=org, request=request,
                                 after={'role': membership.role,
                                        'role_template': getattr(membership.role_template, 'name', None)})
                    sent = send_member_welcome_email(membership, request=request,
                                                     invited_by=request.user)
                    msg = f"Added {user.username} to {org.name} as {membership.get_role_display()}."
                    if sent:
                        msg += ' Welcome email sent.'
                    messages.success(request, msg)

                return redirect('accounts:organization_detail', org_id=org.id)
            else:
                messages.error(request, "Please select a user or enter an email address.")
    else:
        form = MembershipForm(organization=org, actor=request.user)

    return render(request, 'accounts/member_form.html', {
        'form': form,
        'organization': org,
        'action': 'Add',
    })


@login_required
@require_owner
@audited_change('membership_role_change')
def member_edit(request, org_id, member_id):
    """
    Edit a member's roles and scope. Delegation rules (no self-promotion,
    subset of the actor's own permissions, privileged roles need
    org_manage_privileged, last owner kept, ownership only by transfer) are
    enforced by MembershipForm.clean().
    """
    org = get_object_or_404(Organization, id=org_id)
    membership = get_object_or_404(Membership, id=member_id, organization=org)
    from ..permission_utils import user_has_org_perm
    if not user_has_org_perm(request.user, org, 'org_manage_members'):
        from ..role_audit import record_denied
        record_denied(request, 'org_manage_members', organization=org)
        messages.error(request, "You don't have permission to manage members of this organization.")
        return redirect('accounts:organization_detail', org_id=org.id)

    if request.method == 'POST':
        form = MembershipForm(request.POST, instance=membership, organization=org, actor=request.user)
        if form.is_valid():
            membership = form.save()
            messages.success(request, f"Updated {membership.user.username}'s role to {membership.get_role_display()}.")
            return redirect('accounts:organization_detail', org_id=org.id)
        if form.non_field_errors():
            from ..role_audit import record_delegation_denied
            record_delegation_denied(request, 'edit member', '; '.join(form.non_field_errors()),
                                     organization=org, target=membership)
    else:
        form = MembershipForm(instance=membership, organization=org, actor=request.user)

    return render(request, 'accounts/member_form.html', {
        'form': form,
        'organization': org,
        'membership': membership,
        'action': 'Edit',
    })


@login_required
@require_owner
@audited_change('membership_remove')
def member_remove(request, org_id, member_id):
    """
    Remove member from organization: org_manage_members at this
    organization, the member's access within the actor's own, never the
    last active owner.
    """
    org = get_object_or_404(Organization, id=org_id)
    membership = get_object_or_404(Membership, id=member_id, organization=org)

    from ..delegation import can_manage_member, check_owner_change
    verdict = can_manage_member(request.user, org, membership)
    if verdict:
        verdict = check_owner_change(membership, deactivate=True)
    if not verdict:
        from ..role_audit import record_delegation_denied
        record_delegation_denied(request, 'remove member', verdict.reason, organization=org, target=membership)
        messages.error(request, verdict.reason)
        return redirect('accounts:organization_detail', org_id=org.id)

    if request.method == 'POST':
        username = membership.user.username
        membership.is_active = False
        membership.save()
        messages.success(request, f"Removed {username} from {org.name}.")
        return redirect('accounts:organization_detail', org_id=org.id)

    return render(request, 'accounts/member_confirm_remove.html', {
        'organization': org,
        'membership': membership,
    })


@login_required
@audited_change('ownership_transfer')
def ownership_transfer(request, org_id):
    """Transfer ownership of an organization (accounts.ownership)."""
    from ..delegation import DelegationError
    from ..models import RoleTemplate
    from ..ownership import transfer_ownership
    org = get_object_or_404(Organization, id=org_id)
    own = Membership.objects.filter(user=request.user, organization=org, is_active=True).first()
    if not (request.user.is_superuser or (own is not None and own.is_owner())):
        messages.error(request, 'Only a current owner can transfer ownership.')
        return redirect('accounts:organization_detail', org_id=org.id)
    members = (Membership.objects.filter(organization=org, is_active=True, user__is_active=True)
               .exclude(user=request.user).select_related('user').order_by('user__username'))
    roles = [r for r in RoleTemplate.objects.filter(Q(organization__isnull=True) | Q(organization=org),
                                                    is_archived=False, org_owner=False).order_by('name')]
    if request.method == 'POST':
        to_user = User.objects.filter(pk=request.POST.get('to_user') or 0).first()
        keep = request.POST.get('previous_owner_role') or ''
        keep_role = RoleTemplate.objects.filter(pk=keep).first() if keep.isdigit() else None
        try:
            transfer_ownership(request.user, org, to_user, password=request.POST.get('password', ''),
                               confirm_name=request.POST.get('confirm_name', ''), previous_owner_role=keep_role,
                               request=request)
        except DelegationError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Ownership of {org.name} transferred to {to_user.username}.')
            return redirect('accounts:organization_detail', org_id=org.id)
    return render(request, 'accounts/ownership_transfer.html', {
        'organization': org, 'members': members, 'roles': roles,
    })
