"""
Customer-portal permissions: explicit grants, the upgrade plan for existing
memberships and the impact report (`manage.py portal_access_impact`).

The rule (docs/ROLES_AND_ACCESS.md, "Customer portal permissions"):

  * A portal user sees only their own tickets (they filed it, or it names
    them as requester / contact) unless a role grants
    `portal_tickets_view_org`.
  * Filing tickets / service requests (`portal_tickets_create`) and replying,
    escalating and voting (`portal_tickets_reply`) come only from a role.
  * Deciding client approvals (`portal_approve_requests`) and seeing
    coworkers' agreement signatures and evidence (`portal_agreements_view_org`)
    come only from a role.

Before this change every membership on a simple role (no role template:
Owner / Admin / Editor / Read-Only, including the Read-Only membership the
portal invite created) held all five. Now the simple Owner and Admin roles
(the customer's administrators) keep all five, Editor keeps the organization's
tickets, filing and replying (no approvals or coworkers' agreement evidence),
Read-Only holds none (accounts.models.LEGACY_ROLE_PORTAL_FLAGS). Role
templates are unchanged: they always carried explicit values.

The upgrade (portal 0003, or `portal_access_impact --apply`) keeps
legitimate access of existing customer memberships by adding customer add-on
roles, recorded as PortalAccessGrant rows so it can be reversed:

  * every active simple Read-Only customer member keeps filing and replying
    (Ticket Contributor): that is what a standard portal user does;
  * the customer's portal administrators (is_org_admin) keep organization-wide
    tickets, approvals and agreement evidence (Organization Ticket Viewer,
    Request Approver, Agreement Evidence Viewer);
  * people named as approvers of a request type at that customer keep
    approving those (Named Approver, which does not make them a default
    approver for request types without names).

Everyone else gets the new defaults. Works on live models and on a
migration's historical models (only fields and managers are used).
"""
from __future__ import annotations

from collections import OrderedDict

FLAGS = ('portal_tickets_view_org', 'portal_tickets_create', 'portal_tickets_reply',
         'portal_approve_requests', 'portal_agreements_view_org')
FLAG_LABELS = OrderedDict([
    ('portal_tickets_view_org', "organization's tickets"),
    ('portal_tickets_create', 'file tickets'),
    ('portal_tickets_reply', 'reply to tickets'),
    ('portal_approve_requests', 'approve requests'),
    ('portal_agreements_view_org', 'agreement evidence'),
])

CONTRIBUTOR = 'customer_ticket_contributor'
ORG_VIEWER = 'customer_org_ticket_viewer'
APPROVER = 'customer_request_approver'
AGREEMENTS = 'customer_agreement_evidence_viewer'
# Approves only the request types that name the person (not a default
# approver: psa.service_requests._org_admins leaves it out).
NAMED_APPROVER = 'customer_named_approver'

# add-on seed key -> portal flags it grants (same as accounts.role_seeds)
ADDON_FLAGS = OrderedDict([
    (CONTRIBUTOR, frozenset({'portal_tickets_create', 'portal_tickets_reply'})),
    (ORG_VIEWER, frozenset({'portal_tickets_view_org'})),
    (APPROVER, frozenset({'portal_approve_requests'})),
    (AGREEMENTS, frozenset({'portal_agreements_view_org'})),
    (NAMED_APPROVER, frozenset({'portal_approve_requests'})),
])

# simple role -> portal flags (mirror of accounts.models.LEGACY_ROLE_PORTAL_FLAGS,
# repeated here so a historical-model migration does not import models).
SIMPLE_ROLE_FLAGS = {
    'owner': frozenset(FLAGS),
    'admin': frozenset(FLAGS),
    'editor': frozenset({'portal_tickets_view_org', 'portal_tickets_create', 'portal_tickets_reply'}),
    'readonly': frozenset(),
}

REASON_PORTAL_USER = 'portal_user'
REASON_ORG_ADMIN = 'org_admin'
REASON_NAMED_APPROVER = 'named_approver'
REASON_RESTORE = 'restore'


def _staff_user_ids(UserProfile, User):
    ids = set(UserProfile.objects.filter(user_type='staff').values_list('user_id', flat=True))
    ids |= set(User.objects.filter(is_staff=True).values_list('pk', flat=True))
    ids |= set(User.objects.filter(is_superuser=True).values_list('pk', flat=True))
    return ids


def _held_addon_keys(membership):
    return {r.seed_key for r in membership.additional_roles.all() if r.seed_key}


def _addon_flags_of(membership):
    out = set()
    for r in membership.additional_roles.all():
        out |= {f for f in FLAGS if getattr(r, f, False)}
    return out


def _named_approver_pairs(ServiceRequestApprover):
    if ServiceRequestApprover is None:
        return set()
    try:
        return set(ServiceRequestApprover.objects.values_list('user_id', 'organization_id'))
    except Exception:  # pragma: no cover - psa tables missing
        return set()


def plan_grants(Membership, User, UserProfile, ServiceRequestApprover=None, organization_ids=None):
    """[(membership, seed_key, reason)] the upgrade adds. Only active,
    template-less memberships of active customer (non-staff) users; an add-on
    the membership already holds, or whose flags it already has, is skipped."""
    staff = _staff_user_ids(UserProfile, User)
    approvers = _named_approver_pairs(ServiceRequestApprover)
    qs = (Membership.objects.filter(role_template__isnull=True, is_active=True, user__is_active=True)
          .exclude(user_id__in=staff).prefetch_related('additional_roles').order_by('organization_id', 'pk'))
    if organization_ids:
        qs = qs.filter(organization_id__in=list(organization_ids))
    plan = []
    for m in qs:
        have = set(SIMPLE_ROLE_FLAGS.get(m.role, frozenset())) | _addon_flags_of(m)
        held = _held_addon_keys(m)
        wanted = []
        if m.role not in ('owner', 'admin', 'editor'):
            wanted.append((CONTRIBUTOR, REASON_PORTAL_USER))
        if m.is_org_admin:
            wanted += [(ORG_VIEWER, REASON_ORG_ADMIN), (APPROVER, REASON_ORG_ADMIN),
                       (AGREEMENTS, REASON_ORG_ADMIN)]
        elif (m.user_id, m.organization_id) in approvers:
            wanted.append((NAMED_APPROVER, REASON_NAMED_APPROVER))
        for key, reason in wanted:
            if key in held or ADDON_FLAGS[key] <= have:
                continue
            plan.append((m, key, reason))
            have |= ADDON_FLAGS[key]
            held.add(key)
    return plan


def addon_templates(RoleTemplate):
    """{seed_key: RoleTemplate} of the portal add-on roles that exist."""
    rows = RoleTemplate.objects.filter(seed_key__in=list(ADDON_FLAGS), organization__isnull=True)
    return {r.seed_key: r for r in rows}


def apply_plan(plan, RoleTemplate, PortalAccessGrant, source='migration'):
    """Add the planned add-ons and record them. Returns (applied, missing_keys)."""
    templates = addon_templates(RoleTemplate)
    applied, missing = [], set()
    for m, key, reason in plan:
        rt = templates.get(key)
        if rt is None:
            missing.add(key)
            continue
        m.additional_roles.add(rt)
        PortalAccessGrant.objects.get_or_create(membership=m, role_template=rt,
                                                defaults={'reason': reason, 'source': source})
        applied.append((m, key, reason))
    return applied, missing


def revert_grants(PortalAccessGrant, source=None, organization_ids=None, membership_ids=None):
    """Remove recorded add-ons (and their records). Add-ons an administrator
    gave by hand have no record and are never touched. Returns the count."""
    qs = PortalAccessGrant.objects.select_related('membership', 'role_template')
    if source:
        qs = qs.filter(source=source)
    if organization_ids:
        qs = qs.filter(membership__organization_id__in=list(organization_ids))
    if membership_ids:
        qs = qs.filter(membership_id__in=list(membership_ids))
    n = 0
    for g in list(qs):
        g.membership.additional_roles.remove(g.role_template)
        g.delete()
        n += 1
    return n


def plan_restore(memberships):
    """[(membership, seed_key, 'restore')] giving back every portal
    permission a membership held before the change (all five)."""
    plan = []
    for m in memberships:
        have = {f for f in FLAGS if getattr(m.get_permissions(), f, False)}
        held = _held_addon_keys(m)
        for key, flags in ADDON_FLAGS.items():
            if key in held or flags <= have:
                continue
            plan.append((m, key, REASON_RESTORE))
            have |= flags
    return plan


# --- impact report (live models) ------------------------------------------------

def _legacy_flags(m):
    """Portal access before this change: every template-less membership held
    all five; a template held what it says (unchanged)."""
    if m.role_template_id is None:
        return set(FLAGS)
    return {f for f in FLAGS if getattr(m.get_permissions(), f, False)}


def _current_flags(m):
    return {f for f in FLAGS if getattr(m.get_permissions(), f, False)}


def impact_report(organization_ids=None):
    """Per customer: the portal memberships whose effective access changes
    with this release (compared with the rule before it), after the
    upgrade's explicit grants (already applied, or still planned).

    Returns a JSON-ready dict."""
    from django.contrib.auth.models import User
    from .models import Membership, PortalAccessGrant, UserProfile
    try:
        from psa.models import ServiceRequestApprover
    except Exception:  # pragma: no cover
        ServiceRequestApprover = None

    planned = {}
    for m, key, reason in plan_grants(Membership, User, UserProfile, ServiceRequestApprover, organization_ids):
        planned.setdefault(m.pk, []).append((key, reason))
    try:
        recorded = {}
        for g in PortalAccessGrant.objects.select_related('role_template'):
            recorded.setdefault(g.membership_id, []).append((g.role_template.seed_key, g.reason))
    except Exception:  # table not there yet (report run before migrate)
        recorded = {}

    staff = _staff_user_ids(UserProfile, User)
    qs = (Membership.objects.exclude(user_id__in=staff)
          .select_related('user', 'organization', 'role_template')
          .prefetch_related('additional_roles').order_by('organization__name', 'user__username'))
    if organization_ids:
        qs = qs.filter(organization_id__in=list(organization_ids))

    customers = OrderedDict()
    for m in qs:
        org = m.organization
        c = customers.get(org.pk)
        if c is None:
            c = customers[org.pk] = {
                'customer_id': org.pk, 'customer': org.name, 'memberships': 0, 'revoked': 0,
                'unchanged': 0, 'changed': 0,
                'loses': {f: 0 for f in FLAGS}, 'kept_by_grant': 0, 'custom_role_org_wide': 0,
                'approvers_after': 0, 'rows': [],
            }
        c['memberships'] += 1
        if not (m.is_active and m.user.is_active):
            c['revoked'] += 1
            continue
        before = _legacy_flags(m)
        pend = planned.get(m.pk, [])
        after = _current_flags(m)
        for key, _ in pend:
            after |= ADDON_FLAGS[key]
        if 'portal_approve_requests' in after:
            c['approvers_after'] += 1
        if m.role_template_id and not m.role_template.seed_key and 'portal_tickets_view_org' in after:
            c['custom_role_org_wide'] += 1
        grants = [{'role': k, 'reason': r, 'state': 'applied'} for k, r in recorded.get(m.pk, [])]
        grants += [{'role': k, 'reason': r, 'state': 'planned'} for k, r in pend]
        lost = [f for f in FLAGS if f in before and f not in after]
        if grants:
            c['kept_by_grant'] += 1
        if not lost:
            c['unchanged'] += 1
            if not grants:
                continue
        else:
            c['changed'] += 1
            for f in lost:
                c['loses'][f] += 1
        c['rows'].append({
            'membership_id': m.pk, 'user_id': m.user_id, 'username': m.user.username,
            'email': m.user.email,
            'role': m.role_template.name if m.role_template_id else m.get_role_display(),
            'portal_admin': bool(m.is_org_admin),
            'loses': lost, 'keeps': [f for f in FLAGS if f in after], 'grants': grants,
        })
    for c in customers.values():
        c['warnings'] = []
        if c['approvers_after'] == 0 and c['memberships'] - c['revoked'] > 0:
            c['warnings'].append('No active portal user here can approve requests after the change; '
                                 'add the Request Approver role to someone if this customer uses '
                                 'portal approvals.')
    total = {'customers': len(customers),
             'memberships': sum(c['memberships'] for c in customers.values()),
             'changed': sum(c['changed'] for c in customers.values()),
             'kept_by_grant': sum(c['kept_by_grant'] for c in customers.values()),
             'revoked': sum(c['revoked'] for c in customers.values()),
             'loses': {f: sum(c['loses'][f] for c in customers.values()) for f in FLAGS}}
    pending = sum(len(v) for v in planned.values())
    return {'total': total, 'planned_grants': pending, 'customers': list(customers.values())}


def format_report(report):
    lines = []
    t = report['total']
    lines.append('Customer portal permissions: impact of explicit grants')
    lines.append(f"Customers: {t['customers']}  portal memberships: {t['memberships']}  "
                 f"access changes: {t['changed']}  kept through explicit grants: {t['kept_by_grant']}  "
                 f"revoked / inactive (no access): {t['revoked']}")
    lines.append('Lose: ' + ', '.join(f"{FLAG_LABELS[f]} {t['loses'][f]}" for f in FLAGS))
    if report['planned_grants']:
        lines.append(f"Grants still to apply: {report['planned_grants']} "
                     '(applied by the upgrade migration, or run with --apply)')
    for c in report['customers']:
        lines.append('')
        lines.append(f"== {c['customer']} (id {c['customer_id']}): {c['memberships']} memberships, "
                     f"{c['changed']} change, {c['kept_by_grant']} kept by grant, {c['revoked']} revoked")
        if any(c['loses'].values()):
            lines.append('   lose: ' + ', '.join(f"{FLAG_LABELS[f]} {n}" for f, n in c['loses'].items() if n))
        for w in c['warnings']:
            lines.append(f'   ! {w}')
        for r in c['rows']:
            lost = ', '.join(FLAG_LABELS[f] for f in r['loses']) or 'nothing'
            kept = ', '.join(f"{g['role']} ({g['reason']}, {g['state']})" for g in r['grants'])
            lines.append(f"   - {r['username']} <{r['email']}> [{r['role']}"
                         f"{', portal admin' if r['portal_admin'] else ''}] loses: {lost}"
                         + (f"; explicit grants: {kept}" if kept else ''))
    return '\n'.join(lines)
