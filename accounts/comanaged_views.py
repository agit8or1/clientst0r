"""
Co-managed IT access for one customer: the MSP side (roadmap 77.10).

  * the switch (portal.CoManagedAccess): co-managed access on / off, and
    whether co-managed IT users may add / edit assets and write / edit
    documentation. Off by default; MSP staff with `org_manage_settings` at
    the customer (or a superuser) change it; every change is audited with
    before / after values;
  * who is co-managed IT: the customer's own (non-staff) members, given or
    relieved of the built-in "Co-managed IT" add-on role on their existing
    membership. Same delegation rules as every role change
    (accounts.delegation.can_assign_role / can_manage_member): nobody hands
    out permissions they do not hold, never to MSP staff. The membership
    change is audited by accounts.signals (membership.roles_changed) and a
    `comanaged.member_*` entry is written here.

Customer users see co-managed pages only in the portal (portal/comanaged.py).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from core.models import Organization

from . import role_audit
from .models import Membership, RoleTemplate
from .permission_utils import is_msp_staff, user_has_org_perm

SWITCHES = ('enabled', 'allow_asset_edit', 'allow_doc_edit')


def _role():
    from portal.comanaged import ROLE_SEED_KEY
    return RoleTemplate.objects.filter(seed_key=ROLE_SEED_KEY, organization__isnull=True).first()


def _customer_members(org):
    from psa.visibility import msp_staff_q
    from django.contrib.auth.models import User
    staff = User.objects.filter(msp_staff_q()).values('pk')
    return (Membership.objects.filter(organization=org).exclude(user_id__in=staff)
            .select_related('user', 'role_template').prefetch_related('additional_roles')
            .order_by('user__username'))


def _may_view(user, org):
    return user.is_superuser or (is_msp_staff(user) and (
        user_has_org_perm(user, org, 'org_manage_settings') or user_has_org_perm(user, org, 'org_manage_members')))


def _may_switch(user, org):
    return user.is_superuser or (is_msp_staff(user) and user_has_org_perm(user, org, 'org_manage_settings'))


def _row_state(m, role):
    from portal.comanaged import holds_comanaged_role
    via_addon = role is not None and any(r.pk == role.pk for r in m.additional_roles.all())
    return {'membership': m, 'holds': holds_comanaged_role(m), 'via_addon': via_addon}


def _portal_enabled(org):
    settings_row = getattr(org, 'psa_settings', None)
    return bool(settings_row is not None and settings_row.portal_enabled)


@login_required
@require_http_methods(['GET', 'POST'])
def comanaged_manage(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    if not _may_view(request.user, org):
        raise Http404()
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'settings':
            _save_settings(request, org)
        elif action in ('grant', 'revoke'):
            _change_member(request, org, action)
        else:
            messages.error(request, 'Unknown action.')
        return redirect('accounts:comanaged_manage', org_id=org.pk)
    from portal.comanaged import settings_for
    role = _role()
    return render(request, 'accounts/comanaged_manage.html', {
        'organization': org, 'access': settings_for(org), 'role': role,
        'rows': [_row_state(m, role) for m in _customer_members(org)],
        'can_switch': _may_switch(request.user, org), 'portal_enabled': _portal_enabled(org),
        'is_comanaged_type': org.organization_type == Organization.TYPE_COMANAGED,
    })


def _save_settings(request, org):
    from portal.models import CoManagedAccess
    if not _may_switch(request.user, org):
        role_audit.record_denied(request, 'org_manage_settings', organization=org,
                                 reason='co-managed access settings')
        raise PermissionDenied("Changing co-managed access needs 'org_manage_settings' at this customer.")
    access, _ = CoManagedAccess.objects.get_or_create(organization=org)
    before = {k: getattr(access, k) for k in SWITCHES}
    for k in SWITCHES:
        setattr(access, k, request.POST.get(k) == 'on')
    access.updated_by = request.user
    access.save()
    after = {k: getattr(access, k) for k in SWITCHES}
    old, new = role_audit.diff(before, after)
    if new:
        role_audit.record('comanaged.access_changed', target_type='portal.CoManagedAccess', target_id=access.pk,
                          target_repr=f'co-managed access for {org.name}', organization=org,
                          before=old, after=new, request=request)
    messages.success(request, 'Co-managed access saved.')


def _change_member(request, org, action):
    from .delegation import DelegationError, can_assign_role, can_manage_member, check_or_raise
    role = _role()
    if role is None:
        messages.error(request, 'The Co-managed IT role is missing; run manage.py seed_roles.')
        return
    m = get_object_or_404(_customer_members(org), pk=request.POST.get('membership_id') or 0)
    if action == 'grant':
        verdict = can_assign_role(request.user, org, m.role_template, simple_role=m.role, target_membership=m,
                                  additional_roles=[*m.additional_roles.all(), role])
    else:
        verdict = can_manage_member(request.user, org, m)
    try:
        check_or_raise(verdict, request=request, what='co-managed IT role', organization=org, target=m)
    except DelegationError as exc:
        messages.error(request, str(exc))
        return
    if action == 'grant':
        m.additional_roles.add(role)
    else:
        m.additional_roles.remove(role)
    event = 'comanaged.member_granted' if action == 'grant' else 'comanaged.member_revoked'
    role_audit.record(event, target_type='membership', target_id=m.pk,
                      target_repr=f'{m.user.username} @ {org.name}', organization=org, request=request)
    messages.success(request, f"{m.user.username}: Co-managed IT {'added' if action == 'grant' else 'removed'}.")
