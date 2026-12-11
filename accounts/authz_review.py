"""
Authorization review: what removing inherited and implicit access (117.1,
117.3) changed for existing accounts, and explicit, audited ways to give
access back.

Until v3.17.NEXT four rules handed out access nobody had assigned:

  * staff_memberships  MSP staff (User Type Staff) without a global role: a
                       permission any of their memberships granted held at
                       every client inside their client scope (vault
                       permissions excepted).
  * staff_no_sources   MSP staff with no global role, membership or access
                       group: every client's records (outside the vault)
                       were listed for them.
  * django_staff       A Django `is_staff` account that is not User Type
                       Staff (and not a superuser): every customer on
                       documents, the vault, the PSA, readiness, integrations
                       and the write / admin / owner checks.
  * restricted_scope   A membership or global role limited to assigned / own
                       records counted as the whole customer in org-level
                       filters.

Permissions now come only from explicitly assigned global roles, customer
memberships and access groups, each grant with its own customers and record
scope (accounts.permission_utils, accounts.scope). Nothing here grants
anything by itself:

  * `affected_accounts()` / `impact_report()` compute, from the current rows,
    what each account had under the old rules and holds now (read-only;
    `manage.py authz_impact`, Access Management -> Authorization review);
  * `find_review_items()` records the affected accounts as RoleReviewItem
    rows (accounts 0077) - field reads only, so it runs on a migration's
    historical models;
  * `restore_previous()`, `assign_global_role()` and `revert()` create or undo
    explicit grants an administrator chose, each recorded as an
    AuthorizationRestore row and in the role audit trail.
"""
from __future__ import annotations

from contextlib import contextmanager

STAFF_MEMBERSHIPS = 'staff_memberships'
STAFF_NO_SOURCES = 'staff_no_sources'
DJANGO_STAFF = 'django_staff'
RESTRICTED_SCOPE = 'restricted_scope'

CATEGORY_LABELS = {
    STAFF_MEMBERSHIPS: 'MSP staff without a global role: memberships no longer apply at every client',
    STAFF_NO_SOURCES: 'MSP staff with no role, membership or access group: no longer reaches any client',
    DJANGO_STAFF: 'Django staff account without a staff profile: no longer reaches every customer',
    RESTRICTED_SCOPE: 'Assigned / own record scope: no longer widened to the whole customer',
}
REVIEW_REASONS = {
    STAFF_MEMBERSHIPS: 'authz_staff_memberships',
    STAFF_NO_SOURCES: 'authz_staff_no_sources',
    DJANGO_STAFF: 'authz_django_staff',
    RESTRICTED_SCOPE: 'authz_restricted_scope',
}
# Old rule: vault permissions of staff without a global role stayed per
# membership (they are unchanged).
VAULT_PREFIX = 'vault_'


# --- identification (historical-model safe) -----------------------------------------

def find_review_items(User, UserProfile, Membership, TechnicianGroup=None):
    """[(reason, dict(user_id=, membership_id=, detail=))] for every active,
    non-superuser account an old rule applied to. Reads fields only."""
    items = []
    profiles = {p.user_id: p for p in UserProfile.objects.all()}
    active = {u.pk: u for u in User.objects.filter(is_active=True, is_superuser=False)}
    members = {}
    for m in Membership.objects.filter(is_active=True, user_id__in=list(active)):
        members.setdefault(m.user_id, []).append(m)
    grouped = set()
    if TechnicianGroup is not None:
        through = TechnicianGroup.members.through
        grouped = set(through.objects.values_list('user_id', flat=True))
    for uid, user in sorted(active.items()):
        prof = profiles.get(uid)
        staff = prof is not None and prof.user_type == 'staff'
        if staff and prof.global_role_template_id is None:
            if members.get(uid):
                items.append((REVIEW_REASONS[STAFF_MEMBERSHIPS], dict(
                    user_id=uid, detail='MSP staff account without a global role. Its memberships used to apply '
                                        'at every client; now each applies only at its own customer. Review '
                                        'on Access Management -> Authorization review.')))
            elif uid not in grouped:
                items.append((REVIEW_REASONS[STAFF_NO_SOURCES], dict(
                    user_id=uid, detail='MSP staff account with no global role, membership or access group. It '
                                        'used to see every client\'s records; it now reaches nothing until it '
                                        'is given a role.')))
        elif not staff and user.is_staff:
            items.append((REVIEW_REASONS[DJANGO_STAFF], dict(
                user_id=uid, detail='Django staff account that is not User Type Staff. It used to reach every '
                                    'customer on several pages; it now holds only its explicit grants.')))
        if staff and prof.global_role_template_id is not None and (prof.record_scope or 'organization') != \
                'organization':
            items.append((REVIEW_REASONS[RESTRICTED_SCOPE], dict(
                user_id=uid, detail='Global role limited to assigned / own records: customer-wide lists no '
                                    'longer show every record.')))
        for m in members.get(uid, []):
            if (m.record_scope or 'organization') != 'organization':
                items.append((REVIEW_REASONS[RESTRICTED_SCOPE], dict(
                    user_id=uid, membership_id=m.pk,
                    detail='Membership limited to assigned / own records: customer-wide lists no longer show '
                           'every record of this customer.')))
    return items


def record_review_items(RoleReviewItem, items, source):
    created = 0
    for reason, data in items:
        _, was_created = RoleReviewItem.objects.get_or_create(
            reason=reason, status='open', user_id=data.get('user_id'), membership_id=data.get('membership_id'),
            organization_id=None, role_template_id=None,
            defaults={'detail': data.get('detail', ''), 'source': source})
        created += int(was_created)
    return created


# --- live computation ----------------------------------------------------------------

@contextmanager
def _memo():
    """Memoize permission answers while a report is computed (no request)."""
    from . import authz_cache
    token = authz_cache._ctx.set(authz_cache.RequestContext())
    try:
        yield
    finally:
        authz_cache.unbind(token)


def _active_org_ids():
    from core.models import Organization
    return set(Organization.objects.filter(is_active=True).values_list('pk', flat=True))


def legacy_union_keys(user):
    """Permissions (outside the vault) any active membership of `user`
    grants: what the old rule applied at every client in scope."""
    from .permission_registry import ALL_KEYS
    from .permission_utils import _membership_rows
    rows = _membership_rows(user)
    return sorted(k for k in ALL_KEYS if not k.startswith(VAULT_PREFIX)
                  and any(getattr(m.get_permissions(), k, False) for m in rows))


def _category(user):
    from . import access_groups
    from .permission_utils import _membership_rows, _profile_staff
    if not user.is_active or user.is_superuser:
        return None
    profile = _profile_staff(user)
    if profile is not None and profile.get_global_permissions() is None:
        if _membership_rows(user):
            return STAFF_MEMBERSHIPS
        if not access_groups.group_grants(user):
            return STAFF_NO_SOURCES
        return None
    if profile is None and user.is_staff:
        return DJANGO_STAFF
    return None


def _restricted(user):
    from .permission_utils import _membership_rows, _profile_staff
    out = []
    profile = _profile_staff(user)
    if profile is not None and profile.get_global_permissions() is not None and \
            (profile.record_scope or 'organization') != 'organization':
        out.append(f'global role ({profile.get_record_scope_display()})')
    for m in _membership_rows(user):
        if (m.record_scope or 'organization') != 'organization':
            out.append(f'{m.organization.name} ({m.get_record_scope_display()})')
    return out


def account_impact(user, all_orgs=None):
    """What `user` had under the old rules and holds now, or None when no old
    rule applied to them. Counts only (and permission keys)."""
    from .permission_registry import ALL_KEYS
    from .permission_utils import client_scope_org_ids, orgs_with_perm, staff_client_org_ids, user_has_perm_any_org
    all_orgs = _active_org_ids() if all_orgs is None else all_orgs
    category = _category(user)
    restricted = _restricted(user) if user.is_active and not user.is_superuser else []
    if category is None and not restricted:
        return None

    def count(ids):
        return len(all_orgs) if ids is None else len(set(ids) & all_orgs)

    scope = client_scope_org_ids(user)
    legacy_reach = all_orgs if scope is None else set(scope) & all_orgs
    if category == STAFF_MEMBERSHIPS:
        had_keys = legacy_union_keys(user)
        had_reach = legacy_reach
    elif category in (STAFF_NO_SOURCES, DJANGO_STAFF):
        # Data reach without capability (no-sources) / every customer on the
        # pages that had a Django-staff default: shown as reach only.
        had_keys = []
        had_reach = all_orgs if category == DJANGO_STAFF else legacy_reach
    else:
        had_keys, had_reach = [], set()
    lost = []
    for k in had_keys:
        now = orgs_with_perm(user, k)
        now_ids = all_orgs if now is None else set(now) & all_orgs
        gone = had_reach - now_ids
        if gone:
            lost.append({'permission': k, 'customers_lost': len(gone)})
    now_reach = staff_client_org_ids(user)
    held_now = sum(1 for k in ALL_KEYS if user_has_perm_any_org(user, k))
    return {
        'user_id': user.pk,
        'username': user.get_username(),
        'category': category or RESTRICTED_SCOPE,
        'category_label': CATEGORY_LABELS[category or RESTRICTED_SCOPE],
        'had_permissions': len(had_keys),
        'had_customers': len(had_reach),
        'had_scope': 'every client in scope' if had_reach == all_orgs else f'{len(had_reach)} customer(s)',
        'now_permissions': held_now,
        'now_customers': count(now_reach),
        'lost': lost,
        'lost_permissions': len(lost),
        'lost_customers': len(had_reach - (all_orgs if now_reach is None else set(now_reach) & all_orgs)),
        'restricted': restricted,
        'restorable': category == STAFF_MEMBERSHIPS and bool(had_keys),
    }


def affected_accounts(user_ids=None):
    """[account_impact(...)] for every active, non-superuser account an old
    rule applied to (computed from the current rows)."""
    from django.contrib.auth.models import User
    qs = User.objects.filter(is_active=True, is_superuser=False).select_related('profile').order_by('username')
    if user_ids:
        qs = qs.filter(pk__in=list(user_ids))
    out = []
    with _memo():
        all_orgs = _active_org_ids()
        for u in qs:
            row = account_impact(u, all_orgs)
            if row is not None:
                out.append(row)
    return out


def superuser_count():
    from django.contrib.auth.models import User
    return User.objects.filter(is_active=True, is_superuser=True).count()


def impact_report(user_ids=None):
    """{'accounts': [...], 'summary': {...}}: summary has counts only."""
    rows = affected_accounts(user_ids)
    from collections import Counter
    cats = Counter(r['category'] for r in rows)
    return {
        'accounts': rows,
        'summary': {
            'affected_accounts': len(rows),
            'by_category': {c: cats.get(c, 0) for c in CATEGORY_LABELS},
            'accounts_losing_customers': sum(1 for r in rows if r['lost_customers']),
            'permission_customer_pairs_lost': sum(x['customers_lost'] for r in rows for x in r['lost']),
            'restorable_accounts': sum(1 for r in rows if r['restorable']),
            'active_superusers': superuser_count(),
        },
    }


def format_report(report, summary_only=False):
    s = report['summary']
    lines = ['Authorization review (117.1 / 117.3): access that came from inherited or implicit rules',
             f"  affected accounts:            {s['affected_accounts']}"]
    for c, n in s['by_category'].items():
        lines.append(f'    {c:<20} {n:>4}  {CATEGORY_LABELS[c]}')
    lines += [f"  accounts losing customers:    {s['accounts_losing_customers']}",
              f"  permission x customer lost:   {s['permission_customer_pairs_lost']}",
              f"  restorable (previous reach):  {s['restorable_accounts']}",
              f"  active superusers:            {s['active_superusers']}"]
    if s['active_superusers'] == 0:
        lines.append('  WARNING: no active superuser - create one (manage.py createsuperuser) before upgrading; '
                     'only superusers manage users and restore access.')
    if summary_only:
        return '\n'.join(lines)
    for r in report['accounts']:
        lines.append('')
        lines.append(f"- {r['username']} (id {r['user_id']}): {r['category_label']}")
        lines.append(f"    had: {r['had_permissions']} permission(s) at {r['had_scope']}")
        lines.append(f"    now: {r['now_permissions']} permission(s) somewhere; reaches {r['now_customers']} "
                     f"customer(s)")
        if r['lost']:
            lost = ', '.join(f"{x['permission']} (-{x['customers_lost']})" for x in r['lost'][:12])
            more = f" and {len(r['lost']) - 12} more" if len(r['lost']) > 12 else ''
            lines.append(f'    lost: {lost}{more}')
        if r['restricted']:
            lines.append('    record scope: ' + '; '.join(r['restricted']))
        if r['restorable']:
            lines.append(f"    restore: manage.py authz_impact --restore --user {r['user_id']}")
    return '\n'.join(lines)


# --- explicit restores -----------------------------------------------------------------

class RestoreError(ValueError):
    pass


def _resolve_items(user, actor, note):
    from django.utils import timezone

    from .models import RoleReviewItem
    RoleReviewItem.objects.filter(user=user, status='open', reason__in=list(REVIEW_REASONS.values())).update(
        status='resolved', resolved_by=actor, resolved_at=timezone.now())


def _audit(event, user, actor, request, after):
    from .role_audit import record
    record(event, target_type='user', target_id=user.pk, target_repr=user.get_username(), request=request,
           actor=actor, after=after)


def restore_previous(user, actor=None, *, request=None, source='review_screen'):
    """Give `user` (MSP staff without a global role) back exactly what the old
    rule applied: a role holding the permissions their memberships granted
    (outside the vault), through an access group covering their client
    scope. Their memberships keep working at their own customers. Returns
    the AuthorizationRestore row."""
    from django.db import transaction

    from .models import AuthorizationRestore, RoleTemplate
    from .permission_utils import _profile_staff, client_scope_org_ids
    with _memo():
        if _category(user) != STAFF_MEMBERSHIPS:
            raise RestoreError('Only MSP staff without a global role whose memberships used to apply at every '
                               'client can have that reach restored.')
        keys = legacy_union_keys(user)
        scope = client_scope_org_ids(user, _profile_staff(user))
    if not keys:
        raise RestoreError('Their memberships grant no permission outside the vault: nothing to restore.')
    from tech_access.models import TechnicianGroup
    label = f'Restored access - {user.get_username()} (#{user.pk})'
    with transaction.atomic():
        role = RoleTemplate(name=label, organization=None, audience='internal',
                            description='Created by the authorization review (117.1): the permissions this '
                                        "account's memberships used to grant at every client.")
        wanted = set(keys)
        for name in RoleTemplate.permission_field_names():
            setattr(role, name, name in wanted)
        role.save()
        group = TechnicianGroup.objects.create(
            name=label, role_template=role, all_customers=scope is None,
            description='Created by the authorization review (117.1). Remove the member or the group to take '
                        'the restored access away.')
        if scope is not None:
            group.customers.set(sorted(scope))
        group.members.add(user)
        row = AuthorizationRestore.objects.create(
            user=user, action=AuthorizationRestore.RESTORE_PREVIOUS, role_template=role, created_role=True,
            access_group_id=group.pk, permissions=keys,
            organization_ids=None if scope is None else sorted(scope), actor=actor, source=source)
        _resolve_items(user, actor, 'restored')
        _audit('authz.restored', user, actor, request,
               {'action': row.action, 'role': role.name, 'permissions': len(keys),
                'customers': 'all' if scope is None else len(scope), 'restore_id': row.pk})
    return row


def assign_global_role(user, role, actor=None, *, limit_to_memberships=False, request=None,
                       source='review_screen'):
    """Make `user` MSP staff with global role `role`. With
    `limit_to_memberships` the client scope becomes their memberships'
    customers (selected organizations), so the role reaches no client they
    did not already have a membership at. RMM-tier roles are refused here
    (they need a second administrator: Users -> edit)."""
    from django.db import transaction

    from .models import AuthorizationRestore, UserProfile
    if role is None or role.organization_id is not None or role.is_archived or role.audience == 'customer':
        raise RestoreError('Pick an active, MSP-wide internal role.')
    if getattr(role, 'rmm_tier', ''):
        raise RestoreError('A role with an RMM tier needs a second administrator\'s approval: assign it from the '
                           'user\'s edit page.')
    if user.is_superuser:
        raise RestoreError('Superusers hold everything already.')
    with transaction.atomic():
        profile, _ = UserProfile.objects.get_or_create(user=user)
        previous_role, previous_type = profile.global_role_template, profile.user_type
        previous_scope = profile.client_scope
        previous_scope_orgs = sorted(profile.scope_organizations.values_list('pk', flat=True))
        orgs = None
        if limit_to_memberships:
            orgs = sorted(set(user.memberships.filter(is_active=True, organization__is_active=True)
                              .values_list('organization_id', flat=True)))
            if not orgs:
                raise RestoreError('The account has no active membership to limit the client scope to.')
        profile.user_type = 'staff'
        profile.global_role_template = role
        fields = ['user_type', 'global_role_template']
        if orgs is not None:
            profile.client_scope = UserProfile.CLIENT_SCOPE_SELECTED
            fields.append('client_scope')
        profile.save()
        if orgs is not None:
            profile.scope_organizations.set(orgs)
        row = AuthorizationRestore.objects.create(
            user=user, action=(AuthorizationRestore.ASSIGN_GLOBAL_ROLE if previous_type == 'staff'
                               else AuthorizationRestore.MAKE_STAFF),
            role_template=role, previous_global_role=previous_role, previous_user_type=previous_type or '',
            previous_client_scope=previous_scope or '', previous_scope_org_ids=previous_scope_orgs,
            organization_ids=orgs, actor=actor, source=source,
            permissions=sorted(k for k in role.permission_values() if getattr(role, k, False)))
        _resolve_items(user, actor, 'role assigned')
        _audit('authz.global_role_assigned', user, actor, request,
               {'action': row.action, 'role': role.name, 'client_scope': 'memberships' if orgs else 'unchanged',
                'restore_id': row.pk})
    return row


def revert(row, actor=None, *, request=None):
    """Undo one recorded restore (never anything given by hand)."""
    from django.db import transaction
    from django.utils import timezone
    if row.reverted_at is not None:
        raise RestoreError('Already reverted.')
    with transaction.atomic():
        if row.action == row.RESTORE_PREVIOUS:
            from tech_access.models import TechnicianGroup
            if row.access_group_id:
                TechnicianGroup.objects.filter(pk=row.access_group_id).delete()
            if row.created_role and row.role_template_id:
                rt = row.role_template
                still_used = (rt.access_groups.exists() or rt.staff_users.exists() or rt.memberships.exists()
                              or rt.additional_memberships.exists())
                if not still_used:
                    rt.delete()
                    row.role_template = None
        else:
            profile = row.user.profile
            if profile.global_role_template_id == row.role_template_id:
                profile.global_role_template = row.previous_global_role
                if row.previous_user_type:
                    profile.user_type = row.previous_user_type
                if row.previous_client_scope:
                    profile.client_scope = row.previous_client_scope
                profile.save()
                if row.previous_client_scope and row.previous_scope_org_ids is not None:
                    profile.scope_organizations.set(row.previous_scope_org_ids)
        row.reverted_at = timezone.now()
        row.reverted_by = actor
        row.save(update_fields=['reverted_at', 'reverted_by', 'role_template'])
        _audit('authz.restore_reverted', row.user, actor, request, {'action': row.action, 'restore_id': row.pk})
    return row
