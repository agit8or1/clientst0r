"""Customer switching, global view and the access management page.

accounts.views.switching: moved verbatim from accounts/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.models import User
from core.models import Organization
from ..models import Membership


@login_required
def switch_organization(request, org_id):
    """
    Switch the current organization context (stay-on-current-page option).
    """
    org = get_object_or_404(Organization, id=org_id, is_active=True)

    # Superusers and staff users can access any organization
    is_staff = hasattr(request.user, 'profile') and request.user.profile.is_staff_user()

    if is_staff and not request.user.is_superuser:
        from ..permission_utils import navigable_org_ids
        scope = navigable_org_ids(request.user)
        if scope is not None and org.pk not in scope:
            messages.error(request, "This organization is outside your client scope.")
            return redirect('core:dashboard')
    if not (request.user.is_superuser or is_staff):
        # Verify regular user has membership
        membership = Membership.objects.filter(
            user=request.user,
            organization=org,
            is_active=True
        ).first()

        if not membership:
            messages.error(request, "You don't have access to this organization.")
            return redirect('core:dashboard')

    from core.org_handoff import switch_session_org
    switch_session_org(request, org)
    messages.success(request, f"Switched to {org.name}")

    # An explicit same-site ?next= (e.g. the Integrations page's organization
    # picker) wins over the stay-on-page setting.
    from core.safe_redirect import safe_next
    next_url = safe_next(request, request.GET.get('next', ''), '')
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)

    # Check if user wants to stay on current page
    from core.models import SystemSetting
    settings = SystemSetting.get_settings()

    if settings.stay_on_page_after_org_switch:
        # Get the referring page (where the user came from)
        from core.safe_redirect import safe_referer
        from urllib.parse import urlparse
        referer = safe_referer(request, '')
        if referer:
            try:
                # Only the path, and only if it is itself a same-site URL: a
                # referer of https://this-host//evil.example/ has the path
                # //evil.example/.
                path = safe_next(request, urlparse(referer).path, '')
                if path.startswith('/') and not path.startswith('//'):
                    return redirect(path)
            except Exception:
                pass

    return redirect('core:dashboard')


@login_required
def switch_to_global_view(request):
    """
    Switch to global view (clear organization context).
    Available to superusers and staff users (MSP techs), not tenant users.
    Stay-on-current-page option.
    """
    # Check if user is staff (MSP tech) or superuser
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False

    if not (request.user.is_superuser or is_staff):
        messages.error(request, "You don't have permission to access global view.")
        return redirect('core:dashboard')
    if not request.user.is_superuser:
        from ..permission_utils import staff_client_org_ids
        if staff_client_org_ids(request.user) is not None:
            messages.error(request, "Global View is not available with a limited client scope.")
            return redirect('core:dashboard')

    # Clear organization context and enable global view mode
    if 'current_organization_id' in request.session:
        del request.session['current_organization_id']
    request.session['global_view_mode'] = True
    request.session.modified = True
    from core.client_switcher import record_global_view
    record_global_view(request.user)

    messages.success(request, "Switched to Global View")

    # An explicit same-site ?next= (e.g. the Integrations page's organization
    # picker) wins over the stay-on-page setting.
    from core.safe_redirect import safe_next
    next_url = safe_next(request, request.GET.get('next', ''), '')
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)

    # Check if user wants to stay on current page
    from core.models import SystemSetting
    settings = SystemSetting.get_settings()

    if settings.stay_on_page_after_org_switch:
        # Get the referring page (where the user came from)
        from core.safe_redirect import safe_referer
        referer = safe_referer(request, '')
        if referer:
            # Extract the path from the referer URL
            from django.urls import resolve
            from urllib.parse import urlparse
            try:
                path = safe_next(request, urlparse(referer).path, '')
                if path.startswith('/') and not path.startswith('//'):
                    # Try to resolve the URL to make sure it's valid
                    resolve(path)
                    return redirect(path)
            except Exception:
                # If we can't resolve, fall back to global dashboard
                pass

    return redirect('core:global_dashboard')


@login_required
def access_management(request):
    """
    Access Management dashboard - consolidated view for orgs, users, members, roles.
    Superuser only.
    """
    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to access this page.")
        return redirect('core:dashboard')

    # Get counts
    org_count = Organization.objects.count()
    user_count = User.objects.count()
    member_count = Membership.objects.count()

    # Get recent data
    recent_orgs = Organization.objects.order_by('-created_at')[:5]
    recent_users = User.objects.order_by('-date_joined')[:5]
    recent_members = Membership.objects.select_related('user', 'organization').order_by('-created_at')[:10]

    return render(request, 'accounts/access_management.html', {
        'org_count': org_count,
        'user_count': user_count,
        'member_count': member_count,
        'recent_orgs': recent_orgs,
        'recent_users': recent_users,
        'recent_members': recent_members,
    })
