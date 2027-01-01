"""User management (superusers) and customer merge.

accounts.views.users: moved verbatim from accounts/views.py (roadmap 153.71).
"""
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth import update_session_auth_hash
from core.models import Organization
from audit.models import AuditLog
from ..models import Membership, UserProfile
from ..forms import UserCreateForm, UserEditForm, UserPasswordResetForm
from core.client_ip import get_client_ip
from audit.guard import audited_change
from .common import logger
from .profile import _active_mobile_sessions, _azure_link_context
from .members import send_member_welcome_email


# User Management Views (Superuser Only)

@login_required
def user_list(request):
    """
    List all users (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to manage users.")
        return redirect('core:dashboard')

    users = User.objects.all().select_related('profile').prefetch_related('memberships')

    return render(request, 'accounts/user_list.html', {
        'users': users,
    })


_TIER_ROLE_PENDING = ('The global role was not changed yet: it gives or takes an RMM tier. Confirm the request '
                      'under Settings → Security → Technician Access; a different administrator then approves it.')
_SUPERUSER_PENDING = ('Superuser was not granted yet. Confirm the request under Admin → Security → '
                      'Superuser Approval; a different administrator then approves it.')


@login_required
@audited_change('user_access_create')
def user_create(request):
    """
    Create new user (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to create users.")
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = UserCreateForm(request.POST)
        if form.is_valid():
            from tech_access.services import propose_superuser_grant, superuser_policy_on
            # With the superuser-grant policy on, the account starts without
            # superuser and a second administrator approves the grant.
            hold = superuser_policy_on() and form.cleaned_data.get('is_superuser')
            if hold:
                form.instance.is_superuser = False
            # A global role with an RMM tier waits for a second administrator
            # (tech_access.services.propose_global_role); the account starts
            # without a global role.
            from tech_access.services import global_role_change_is_protected, propose_global_role
            tier_role = form.cleaned_data.get('global_role_template')
            if not global_role_change_is_protected(None, tier_role):
                tier_role = None
            else:
                form.cleaned_data['global_role_template'] = None
            with transaction.atomic():
                user = form.save()
                # Create profile
                UserProfile.objects.get_or_create(user=user)
                proposal = role_change = None
                if hold:
                    try:
                        proposal = propose_superuser_grant(user, request.user, request=request)
                    except ValueError as exc:
                        transaction.set_rollback(True)
                        form.add_error('is_superuser', str(exc))
                if tier_role is not None and not form.errors:
                    try:
                        role_change = propose_global_role(user, tier_role, request.user, request=request)
                    except ValueError as exc:
                        transaction.set_rollback(True)
                        form.add_error('global_role_template', str(exc))
            if not form.errors:
                messages.success(request, f"User '{user.username}' created successfully.")
                if proposal:
                    messages.warning(request, _SUPERUSER_PENDING)
                if role_change:
                    messages.warning(request, _TIER_ROLE_PENDING)
                return redirect('accounts:user_detail', user_id=user.id)
    else:
        form = UserCreateForm()

    return render(request, 'accounts/user_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
def user_detail(request, user_id):
    """
    View user details (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to view user details.")
        return redirect('core:dashboard')

    user = get_object_or_404(User, id=user_id)
    profile, created = UserProfile.objects.get_or_create(user=user)
    memberships = user.memberships.filter(is_active=True).select_related('organization')

    from django_otp.plugins.otp_totp.models import TOTPDevice
    return render(request, 'accounts/user_detail.html', {
        'viewed_user': user,
        'profile': profile,
        'memberships': memberships,
        'user_access_groups': user.technician_groups.select_related('role_template').prefetch_related(
            'customers').order_by('name'),
        'mobile_sessions': _active_mobile_sessions(user),
        **_azure_link_context(user),
        'admin_needs_otp': TOTPDevice.objects.filter(user=request.user, confirmed=True).exists(),
    })


@login_required
@audited_change('user_access_change')
def user_edit(request, user_id):
    """
    Edit user (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to edit users.")
        return redirect('core:dashboard')

    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        before = User.objects.get(pk=user.pk)
        form = UserEditForm(request.POST, instance=user)
        if form.is_valid():
            from tech_access.services import email_is_protected, propose_email_change
            new_email = (form.cleaned_data.get('email') or '').strip()
            proposal = None
            if (new_email.lower() != (before.email or '').lower()
                    and (email_is_protected(before) or form.cleaned_data.get('is_superuser'))):
                # A protected account's address moves only with a second
                # administrator's approval (tech_access.services).
                try:
                    proposal = propose_email_change(before, new_email, request.user, request=request)
                except ValueError as exc:
                    form.add_error('email', str(exc))
                else:
                    form.instance.email = before.email
            grant = None
            if (not form.errors and not before.is_superuser and form.cleaned_data.get('is_superuser')):
                from tech_access.services import propose_superuser_grant, superuser_policy_on
                if superuser_policy_on():
                    try:
                        grant = propose_superuser_grant(before, request.user, request=request)
                    except ValueError as exc:
                        form.add_error('is_superuser', str(exc))
                    else:
                        form.instance.is_superuser = False
            role_change = None
            if not form.errors:
                from tech_access.services import global_role_change_is_protected, propose_global_role
                old_role = UserProfile.objects.get_or_create(user=before)[0].global_role_template
                new_role = form.cleaned_data.get('global_role_template')
                if global_role_change_is_protected(old_role, new_role):
                    # Giving or taking an RMM tier waits for a second
                    # administrator; the rest of the edit saves now.
                    try:
                        role_change = propose_global_role(before, new_role, request.user, request=request)
                    except ValueError as exc:
                        form.add_error('global_role_template', str(exc))
                    else:
                        form.cleaned_data['global_role_template'] = old_role
            if not form.errors:
                from ..lockout import LastAdministratorError
                try:
                    user = form.save()
                except LastAdministratorError as exc:
                    form.add_error(None, exc.messages[0])
            if not form.errors:
                messages.success(request, f"User '{user.username}' updated successfully.")
                if grant:
                    messages.warning(request, _SUPERUSER_PENDING)
                if role_change:
                    messages.warning(request, _TIER_ROLE_PENDING)
                if proposal:
                    messages.info(request, 'The new e-mail address needs approval. Confirm it under '
                                           'Settings → Security → Technician Access; a second administrator '
                                           'then approves it.')
                return redirect('accounts:user_detail', user_id=user.id)
    else:
        form = UserEditForm(instance=user)

    # Get user's memberships and available organizations
    from ..models import RoleTemplate
    memberships = user.memberships.select_related('organization', 'role_template').order_by('-created_at')
    current_org_ids = memberships.values_list('organization_id', flat=True)
    available_organizations = Organization.objects.exclude(id__in=current_org_ids).filter(is_active=True)
    system_role_templates = RoleTemplate.objects.filter(is_system_template=True)

    return render(request, 'accounts/user_form.html', {
        'form': form,
        'action': 'Edit',
        'user_obj': user,
        'memberships': memberships,
        'available_organizations': available_organizations,
        'system_role_templates': system_role_templates,
    })


@login_required
def user_password_reset(request, user_id):
    """
    Reset user password (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to reset passwords.")
        return redirect('core:dashboard')

    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        form = UserPasswordResetForm(request.POST, user=user)
        if form.is_valid():
            user.set_password(form.cleaned_data['password1'])
            user.save()
            from .. import session_epoch
            if user.pk == request.user.pk:
                update_session_auth_hash(request, user)
                session_epoch.sign_out(user, session_epoch.SCOPE_OTHERS, actor=request.user,
                                       request=request, reason='password reset by administrator')
            else:
                session_epoch.sign_out(user, session_epoch.SCOPE_ALL, actor=request.user,
                                       request=request, reason='password reset by administrator')
            messages.success(request, f"Password for user '{user.username}' has been reset. "
                                      f"Their web sessions have been signed out.")
            return redirect('accounts:user_detail', user_id=user.id)
    else:
        form = UserPasswordResetForm(user=user)

    return render(request, 'accounts/user_password_reset.html', {
        'form': form,
        'user_obj': user,
    })


@login_required
@audited_change('membership_add')
def user_add_membership(request, user_id):
    """
    Add user to an organization (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to add memberships.")
        return redirect('core:dashboard')

    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        organization_id = request.POST.get('organization_id')
        role = request.POST.get('role')
        role_template_id = request.POST.get('role_template_id')

        if not organization_id or not role:
            messages.error(request, "Organization and role are required.")
            return redirect('accounts:user_edit', user_id=user_id)

        organization = get_object_or_404(Organization, id=organization_id)
        if role_template_id:
            from ..models import RoleTemplate
            chosen = get_object_or_404(RoleTemplate, id=role_template_id)
            if chosen.organization_id not in (None, organization.pk) or chosen.is_archived:
                messages.error(request, "That role belongs to another organization or is archived.")
                return redirect('accounts:user_edit', user_id=user_id)

        # Check if membership already exists
        existing = Membership.objects.filter(user=user, organization=organization).first()
        if existing:
            if existing.is_active:
                messages.warning(request, f"{user.username} is already a member of {organization.name}.")
            else:
                # Reactivate membership
                existing.is_active = True
                existing.role = role
                if role_template_id:
                    from ..models import RoleTemplate
                    existing.role_template = get_object_or_404(RoleTemplate, id=role_template_id)
                else:
                    existing.role_template = None
                existing.invited_by = request.user
                existing.save()
                send_member_welcome_email(existing, request=request, invited_by=request.user)
                messages.success(request, f"Reactivated {user.username}'s membership in {organization.name}.")
        else:
            # Create new membership
            membership = Membership(
                user=user,
                organization=organization,
                role=role,
                is_active=True,
                invited_by=request.user,
            )
            if role_template_id:
                from ..models import RoleTemplate
                membership.role_template = get_object_or_404(RoleTemplate, id=role_template_id)
            membership.save()
            send_member_welcome_email(membership, request=request, invited_by=request.user)
            messages.success(request, f"Added {user.username} to {organization.name} as {membership.get_role_display()}.")

    return redirect('accounts:user_edit', user_id=user_id)


@login_required
def user_delete(request, user_id):
    """
    Delete/deactivate user (superuser only).
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to delete users.")
        return redirect('core:dashboard')

    user = get_object_or_404(User, id=user_id)

    # Prevent deleting yourself
    if user == request.user:
        messages.error(request, "You cannot delete your own account.")
        return redirect('accounts:user_list')

    # Prevent deleting other superusers
    if user.is_superuser:
        messages.error(request, "Cannot delete superuser accounts.")
        return redirect('accounts:user_list')

    from ..delegation import last_owner_orgs
    stranded = last_owner_orgs(user)
    if stranded:
        messages.error(request, f"{user.username} is the last active owner of "
                                + ', '.join(o.name for o in stranded[:5])
                                + '. Transfer ownership first.')
        return redirect('accounts:user_detail', user_id=user.id)

    if request.method == 'POST':
        username = user.username
        # Deactivate instead of delete to preserve data integrity
        user.is_active = False
        from ..lockout import LastAdministratorError
        try:
            user.save()
        except LastAdministratorError as exc:
            messages.error(request, exc.messages[0])
            return redirect('accounts:user_detail', user_id=user.id)
        messages.success(request, f"User '{username}' has been deactivated.")
        return redirect('accounts:user_list')

    return render(request, 'accounts/user_confirm_delete.html', {
        'user_obj': user,
    })


@login_required
@user_passes_test(lambda u: u.is_superuser)
def organization_merge(request):
    """
    Merge multiple organizations into one.
    Handles reassignment of all related records.
    """
    from django.db import transaction
    from django.db.models import ProtectedError, RestrictedError
    from assets.models import Asset
    from core.delete_refusals import explain
    from core.models import Organization
    
    if request.method == 'POST':
        # Get selected organizations
        source_org_ids = request.POST.getlist('source_orgs')
        target_org_id = request.POST.get('target_org')
        
        if not source_org_ids or not target_org_id:
            messages.error(request, 'Please select organizations to merge.')
            return redirect('accounts:organization_merge')
        
        if target_org_id in source_org_ids:
            messages.error(request, 'Target organization cannot be in source list.')
            return redirect('accounts:organization_merge')
        
        try:
            target_org = Organization.objects.get(pk=target_org_id)
            source_orgs = Organization.objects.filter(pk__in=source_org_ids)
            
            if not source_orgs.exists():
                messages.error(request, 'No valid source organizations selected.')
                return redirect('accounts:organization_merge')

            # Roadmap 117.75: merging deletes each source customer, and its
            # invoices, payments and ledger entries are not moved, so a source
            # holding finalized financial records is refused (nothing merged).
            from core.customer_deletion import finalized_financial_records, refusal_message
            for source_org in source_orgs:
                records = finalized_financial_records(source_org)
                if records:
                    messages.error(request, refusal_message(source_org, records)
                                   + ' Nothing was merged.')
                    return redirect('accounts:organization_merge')

            # Perform merge in transaction
            with transaction.atomic():
                merge_stats = {
                    'assets': 0,
                    'devices': 0,
                    'contacts': 0,
                    'documents': 0,
                    'tickets': 0,
                    'memberships': 0,
                    'rmm_connections': 0,
                    'psa_connections': 0,
                }
                
                for source_org in source_orgs:
                    # Move Assets
                    assets_moved = Asset.objects.filter(organization=source_org).update(organization=target_org)
                    merge_stats['assets'] += assets_moved
                    
                    # Move Devices (from assets app)
                    try:
                        from assets.models import Device
                        devices_moved = Device.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['devices'] += devices_moved
                    except Exception:
                        pass
                    
                    # Move Contacts
                    try:
                        from contacts.models import Contact
                        contacts_moved = Contact.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['contacts'] += contacts_moved
                    except Exception:
                        pass
                    
                    # Move Documents
                    try:
                        from docs.models import Document
                        docs_moved = Document.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['documents'] += docs_moved
                    except Exception:
                        pass
                    
                    # Move Tickets
                    try:
                        from tickets.models import Ticket
                        tickets_moved = Ticket.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['tickets'] += tickets_moved
                    except Exception:
                        pass
                    
                    # Move Memberships
                    from accounts.models import Membership
                    memberships_moved = Membership.objects.filter(organization=source_org).update(organization=target_org)
                    # A queryset update sends no signals: drop the authorization
                    # memo and the navigation's kept decisions by hand.
                    from accounts import authz_cache
                    authz_cache.invalidate('organization merge')
                    merge_stats['memberships'] += memberships_moved
                    
                    # Move RMM Connections
                    try:
                        from integrations.models import RMMConnection
                        rmm_moved = RMMConnection.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['rmm_connections'] += rmm_moved
                    except Exception:
                        pass
                    
                    # Move PSA Connections
                    try:
                        from integrations.models import PSAConnection
                        psa_moved = PSAConnection.objects.filter(organization=source_org).update(organization=target_org)
                        merge_stats['psa_connections'] += psa_moved
                    except Exception:
                        pass

                    # Move ExternalObjectMap entries (PSA company mappings)
                    try:
                        from integrations.models import ExternalObjectMap
                        # Update both organization FK and local_id for organization mappings
                        external_maps = ExternalObjectMap.objects.filter(
                            organization=source_org,
                            local_type='organization'
                        )
                        for ext_map in external_maps:
                            ext_map.organization = target_org
                            ext_map.local_id = target_org.id
                            ext_map.save()

                        # Also move any other external object mappings
                        other_maps = ExternalObjectMap.objects.filter(
                            organization=source_org
                        ).exclude(local_type='organization')
                        other_maps.update(organization=target_org)

                        if 'external_mappings' not in merge_stats:
                            merge_stats['external_mappings'] = 0
                        merge_stats['external_mappings'] += external_maps.count() + other_maps.count()
                    except Exception as e:
                        logger.warning(f"Error moving external object maps: {e}")

                    # Log merge operation
                    AuditLog.objects.create(
                        user=request.user,
                        username=request.user.username,
                        action='delete',
                        object_type='organization',
                        object_id=source_org.id,
                        object_repr=source_org.name,
                        description=f"Merged organization '{source_org.name}' into '{target_org.name}'",
                        organization=target_org,
                        ip_address=get_client_ip(request),
                        user_agent=request.META.get('HTTP_USER_AGENT', ''),
                        path=request.path
                    )

                    # Delete source organization
                    source_org.delete()

                # Log target organization update
                AuditLog.objects.create(
                    user=request.user,
                    username=request.user.username,
                    action='update',
                    object_type='organization',
                    object_id=target_org.id,
                    object_repr=target_org.name,
                    description=f"Merged {len(source_orgs)} organizations into '{target_org.name}': {merge_stats}",
                    organization=target_org,
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', ''),
                    path=request.path
                )
                
                # Build success message
                stats_msg = []
                for key, count in merge_stats.items():
                    if count > 0:
                        stats_msg.append(f"{count} {key.replace('_', ' ')}")
                
                messages.success(
                    request,
                    f"Successfully merged {len(source_orgs)} organization(s) into '{target_org.name}'. "
                    f"Moved: {', '.join(stats_msg) if stats_msg else 'no records'}."
                )
                
                return redirect('accounts:organization_detail', org_id=target_org.id)
                
        except Organization.DoesNotExist:
            messages.error(request, 'Target organization not found.')
            return redirect('accounts:organization_merge')
        except (ProtectedError, RestrictedError) as exc:
            messages.error(request, explain(exc, request.user, 'A customer you chose, or one of its locations,',
                                            'Nothing was merged.'))
            return redirect('accounts:organization_merge')
        except Exception as e:
            messages.error(request, f'Error merging organizations: {str(e)}')
            logger.error(f"Organization merge error: {str(e)}", exc_info=True)
            return redirect('accounts:organization_merge')
    
    # GET request - show merge form
    from core.models import Organization
    # Show all organizations (active and inactive) to allow merging imported orgs
    organizations = Organization.objects.all().order_by('name')

    return render(request, 'accounts/organization_merge.html', {
        'organizations': organizations,
    })
