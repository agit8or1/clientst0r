"""
Role permission checks, evaluated per organization.

Every check answers "may this user do <permission> at <organization>?". A
permission held in one organization's membership never answers for another
organization, and a permission held by one grant is never combined with the
organization or record scope of a different grant (accounts.scope).

Who holds what, at one organization:

  * Django superusers: everything (platform administration).
  * MSP staff (profile user type Staff): their *global* role template, at
    every client inside their client scope (UserProfile.client_scope; 'all'
    unless an administrator narrowed it) and with the profile's record
    scope. Memberships do not add to a global role. Staff WITHOUT a global
    role hold only what each membership grants, at that membership's
    customer (and its subsidiaries) inside their client scope - exactly like
    a customer user; they reach no other client. Since v3.17.890 (117.1,
    117.3) a membership no longer applies at every client and a staff account
    with no role, membership or access group holds and reaches nothing
    (accounts.authz_review lists the accounts this changed and restores
    access explicitly).
  * Everyone else (customer users): the membership at that organization, or
    at a parent organization (a parent's members see its subsidiaries). A
    membership's additional roles add to its primary role.
  * MSP staff in access groups (accounts.access_groups): each group's role
    and per-feature permissions (accounts.group_features) at the group's
    customers, added to the above (union). One group's grant never combines
    with another grant's customers.
  * Staff-only permissions (permission_registry.STAFF_ONLY_KEYS: internal
    notes, CRM, financial reports, AI...) are never effective for a customer
    user, whatever their role says.
  * Nobody else holds anything: no grant, no access (deny by default). The
    Django `is_staff` flag alone grants no customer data.

Record scope: org-level answers (orgs_with_perm, filter_by_org_perm,
has_perm_for_org) count only grants that cover every record of a customer
(record scope "organization"). A grant limited to assigned / own records
is applied by accounts.scope (scoped_queryset, can_access_object), never
widened to the whole customer by an org-level filter.

Helpers:

  user_has_org_perm(user, org, perm)   the per-organization check. Use it
                                       whenever there is a record or a
                                       selected organization.
  user_has_perm(user, perm)            capability check for a page or action
                                       with no record yet. Inside a request
                                       everyone but a superuser is checked
                                       at the organization they have
                                       selected (never "any of their
                                       grants").
  user_has_perm_any_org(user, perm)    "some single grant holds it
                                       somewhere". Only for surfaces that are
                                       themselves cross-organization and
                                       gated elsewhere (e.g. a staff-only
                                       report that is then filtered with
                                       filter_by_org_perm).
  orgs_with_perm / filter_by_org_perm  which organizations a permission
                                       reaches, for querysets.
  explain_access(user, org, perm)      why (or why not), for the UI.

Results are memoized for the length of one request only and the memo is
dropped whenever a role, membership, profile, scope or account changes
(accounts.authz_cache), so a revocation applies to the next check.
"""
from __future__ import annotations

from functools import wraps

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from . import authz_cache
from .permission_registry import STAFF_ONLY_KEYS


class CombinedPermissions:
    """Primary role + additional roles of ONE membership, added together."""

    def __init__(self, primary, extras):
        self._primary = primary
        self._roles = [primary] + list(extras)

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        values = [getattr(r, name, None) for r in self._roles]
        if all(isinstance(v, bool) or v is None for v in values):
            return any(bool(v) for v in values)
        return getattr(self._primary, name)

    @property
    def roles(self):
        return list(self._roles)


# --- identity -----------------------------------------------------------------

def _active(user):
    return bool(user is not None and getattr(user, 'is_authenticated', False)
                and getattr(user, 'is_active', False))


def is_msp_staff(user):
    from psa.visibility import is_msp_staff as _staff
    return _staff(user)


def _profile_staff(user):
    profile = getattr(user, 'profile', None)
    if profile is not None and getattr(profile, 'is_staff_user', lambda: False)():
        return profile
    return None


def staff_client_org_ids(user):
    """Row scope of an MSP staff member: their own client scope, None (all)
    or a set. Never includes access-group customers.

    Callers use this as the row scope for whatever permission they checked
    once (often the global role's), so adding a group's customers here would
    show rows the group's role does not grant. Group customers are added only
    per permission: client_org_ids_for_perm, orgs_with_perm,
    core.tenancy.scope_to_request(..., perm=...). For "which customers may
    this person select" (navigation) use navigable_org_ids.

    None (every customer) only for superusers and MSP staff whose global role
    has client scope 'all'. Staff without a global role: their memberships'
    customers (117.1). Anyone else (customer users, Django `is_staff`
    accounts that are not User Type Staff): their memberships' customers -
    never every customer (117.3)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return set()
    if getattr(user, 'is_superuser', False):
        return None
    if _profile_staff(user) is not None:
        return direct_client_org_ids(user)
    reach = set()
    for m in _membership_rows(user):
        reach |= _membership_reach(m)
    return reach


def navigable_org_ids(user):
    """Customers an MSP staff member may select in the switcher: their client
    scope plus their access groups' customers (None = all). Navigation only:
    data at a selected customer is gated by user_has_org_perm there."""
    direct = direct_client_org_ids(user)
    if direct is None:
        return None
    from . import access_groups
    extra = access_groups.reach(user)
    if extra is None:
        return None
    return set(direct) | extra if extra else direct


def client_org_ids_for_perm(user, perm_name):
    """Row scope for one permission: the staff member's own reach
    (staff_client_org_ids) plus the customers where an access group grants
    `perm_name` (None = all)."""
    direct = staff_client_org_ids(user)
    if direct is None:
        return None
    from . import access_groups
    extra = access_groups.orgs_with_perm(user, perm_name)
    if extra is None:
        return None
    return set(direct) | extra if extra else direct


def direct_client_org_ids(user):
    """Clients an MSP staff member reaches on their own: None (all) or a set.

    With a global role: the client scope - 'assigned' = customers where they
    hold a live technician access assignment (directly or through a
    technician group); 'selected' = the profile's scope organizations and
    their subsidiaries. Without a global role (117.1): only the customers of
    their memberships (and subsidiaries) inside that client scope - never
    every client. Superusers and non-staff: None (customers are bounded by
    memberships elsewhere)."""
    if user is None or getattr(user, 'is_superuser', False):
        return None
    profile = _profile_staff(user)
    if profile is None:
        return None
    scope = client_scope_org_ids(user, profile)
    if profile.get_global_permissions() is not None:
        return scope
    reach = set()
    for m in _membership_rows(user):
        reach |= _membership_reach(m)
    return reach if scope is None else reach & set(scope)


def _membership_reach(m):
    from core.utils import descendant_org_ids
    return authz_cache.memo(('descendants', m.organization_id),
                            lambda: descendant_org_ids(m.organization_id))


def client_scope_org_ids(user, profile=None):
    """The profile's client scope as stored (None = every client), whatever
    grants the staff member holds. Bounds every grant of an MSP staff member;
    grants nothing by itself."""
    if user is None or getattr(user, 'is_superuser', False):
        return None
    profile = profile if profile is not None else _profile_staff(user)
    if profile is None:
        return None
    scope = getattr(profile, 'client_scope', 'all') or 'all'
    if scope == 'all':
        return None

    def compute():
        from core.utils import descendant_org_ids_many
        ids = set()
        if scope == 'selected':
            # One walk for every selected customer (152.71), not one each.
            ids = descendant_org_ids_many(
                profile.scope_organizations.filter(is_active=True).values_list('pk', flat=True))
        elif scope == 'assigned':
            from django.db.models import Q
            from tech_access.models import AccessAssignment
            ids = set(AccessAssignment.objects.live()
                      .filter(Q(user=user) | Q(group__members=user))
                      .values_list('organization_id', flat=True))
        return ids
    return authz_cache.memo(('client_scope', user.pk), compute)


def _membership_rows(user):
    def compute():
        from django.db.models import Exists, OuterRef, prefetch_related_objects

        from .models import Membership
        # Whether a membership has additional roles rides on the same query;
        # the roles themselves are read (one query) only when some do, which
        # on most installs is none (113.7: one query less on every page).
        through = Membership.additional_roles.through
        owner = Membership._meta.get_field('additional_roles').m2m_field_name()
        rows = list(user.memberships.filter(is_active=True, organization__is_active=True)
                    .select_related('role_template', 'organization')
                    .annotate(_has_additional_roles=Exists(
                        through.objects.filter(**{owner: OuterRef('pk')}))))
        with_extras = [m for m in rows if m._has_additional_roles]
        if with_extras:
            prefetch_related_objects(with_extras, 'additional_roles')
        for m in rows:
            if not m._has_additional_roles:
                m._additional_roles_memo = []  # Membership._additional_role_list
        return rows
    return authz_cache.memo(('memberships', user.pk), compute)


def memberships_covering(user, organization):
    """Active memberships that apply at `organization`: its own, or a parent's."""
    org_id = getattr(organization, 'pk', organization)
    if org_id is None:
        return []
    from core.utils import descendant_org_ids
    out = []
    for m in _membership_rows(user):
        reach = authz_cache.memo(('descendants', m.organization_id),
                                 lambda m=m: descendant_org_ids(m.organization_id))
        if org_id in reach:
            out.append(m)
    return out


ORG_WIDE = 'organization'


def _org_wide(scope_value) -> bool:
    return (scope_value or ORG_WIDE) == ORG_WIDE


# --- the checks -------------------------------------------------------------------

def user_has_org_perm(user, organization, perm_name) -> bool:
    """May `user` use `perm_name` at `organization` (an Organization or pk)?

    A capability at that customer: any one grant that holds the permission
    and covers the customer, whatever its record scope (a grant limited to
    own / assigned records still lets the holder act on those records; which
    records is accounts.scope's answer)."""
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    org_id = getattr(organization, 'pk', organization)

    def compute():
        if _direct_org_perm(user, org_id, perm_name):
            return True
        from . import access_groups
        return access_groups.holds_at(user, org_id, perm_name)
    return authz_cache.memo(('org_perm', user.pk, org_id, perm_name), compute)


def _direct_org_perm(user, org_id, perm_name) -> bool:
    """user_has_org_perm without access groups: the global role inside the
    client scope, or else the memberships covering the organization."""
    profile = _profile_staff(user)
    if profile is not None:
        if org_id is not None:
            scope = client_scope_org_ids(user, profile)
            if scope is not None and org_id not in scope:
                return False
        global_permissions = profile.get_global_permissions()
        if global_permissions is not None:
            return bool(getattr(global_permissions, perm_name, False))
        # No global role: each membership at its own customer (below).
    elif perm_name in STAFF_ONLY_KEYS and not is_msp_staff(user):
        return False
    if org_id is None:
        return False
    return any(getattr(m.get_permissions(), perm_name, False)
               for m in memberships_covering(user, org_id))


def user_has_perm_any_org(user, perm_name, include_groups=True) -> bool:
    """True if some single grant of `user` holds `perm_name` somewhere: the
    global role (MSP staff; memberships do not add to it), a membership
    (customer users and staff without a global role, inside the client
    scope), an access group - or the user is a superuser.

    Deliberately cross-organization: it says nothing about any particular
    organization. Use it only to decide whether a cross-organization surface
    is shown at all, and then narrow the rows with `filter_by_org_perm` /
    accounts.scope.
    """
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    profile = _profile_staff(user)
    direct = False
    if profile is not None:
        global_permissions = profile.get_global_permissions()
        if global_permissions is not None:
            scope = client_scope_org_ids(user, profile)
            direct = bool(getattr(global_permissions, perm_name, False)) and (scope is None or bool(scope))
        else:
            scope = client_scope_org_ids(user, profile)
            for m in _membership_rows(user):
                if scope is not None and not (_membership_reach(m) & set(scope)):
                    continue
                if getattr(m.get_permissions(), perm_name, False):
                    direct = True
                    break
    elif perm_name in STAFF_ONLY_KEYS and not is_msp_staff(user):
        return False
    else:
        direct = any(getattr(m.get_permissions(), perm_name, False) for m in _membership_rows(user))
    if direct:
        return True
    if not include_groups:
        return False
    from . import access_groups
    return access_groups.holds_anywhere(user, perm_name)


def user_has_perm(user, perm_name) -> bool:
    """Capability check with no particular record.

    Inside a request with an organization selected, everyone but a superuser
    is checked at that organization (user_has_org_perm): a permission from
    one grant never opens a page while another grant's customer is selected.
    With no organization selected (Global View, API token requests that
    authenticate after the middleware, jobs, shell): whether some single
    grant holds it (`user_has_perm_any_org`).
    """
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    ctx = authz_cache.current_context()
    if ctx is not None and ctx.organization_id is not None:
        return user_has_org_perm(user, ctx.organization_id, perm_name)
    return user_has_perm_any_org(user, perm_name)


def require_perm(perm_name):
    """Decorator: raises PermissionDenied if user lacks the permission."""
    def decorator(view_fn):
        @wraps(view_fn)
        def _wrapped(request, *args, **kwargs):
            if not user_has_perm(request.user, perm_name):
                from .role_audit import record_denied
                record_denied(request, perm_name)
                raise PermissionDenied(
                    f"You don't have the '{perm_name}' permission."
                )
            return view_fn(request, *args, **kwargs)
        return _wrapped
    return decorator


def require_perm_any_org(perm_name):
    """Decorator: the user holds `perm_name` in at least one organization
    (user_has_perm_any_org). Only for views that then check EVERY record
    against its own organization (orgs_with_perm / has_perm_for_org) and
    offer only those organizations - e.g. a list of several customers'
    holidays. Never the only check on a record."""
    def decorator(view_fn):
        @wraps(view_fn)
        def _wrapped(request, *args, **kwargs):
            if not user_has_perm_any_org(request.user, perm_name):
                from .role_audit import record_denied
                record_denied(request, perm_name)
                raise PermissionDenied(f"You don't have the '{perm_name}' permission.")
            return view_fn(request, *args, **kwargs)
        return _wrapped
    return decorator


def require_org_perm(perm_name, org_kwarg='org_id', org_getter=None):
    """Decorator: the permission at the organization named by the URL
    (`org_kwarg`), or returned by `org_getter(request, *args, **kwargs)`
    (e.g. the organization of the record in the URL), else at the selected
    organization. Use this instead of require_perm on any view that acts on
    one organization's data."""
    def decorator(view_fn):
        @wraps(view_fn)
        def _wrapped(request, *args, **kwargs):
            org = org_getter(request, *args, **kwargs) if org_getter is not None else kwargs.get(org_kwarg)
            if org is None:
                org = getattr(request, 'current_organization', None)
            if not user_has_org_perm(request.user, org, perm_name):
                from .role_audit import record_denied
                record_denied(request, perm_name, organization=org)
                raise PermissionDenied(f"You don't have the '{perm_name}' permission here.")
            return view_fn(request, *args, **kwargs)
        return _wrapped
    return decorator


def orgs_with_perm(user, perm_name):
    """Customers whose every record `user` may use `perm_name` on.

    Returns None for "every customer" (superusers; MSP staff whose global
    role grants it with client scope 'all' and record scope 'organization';
    an access group covering every customer), otherwise a set of
    organization ids: the union of the customers of each single grant that
    holds the permission. A membership in a parent customer covers its
    subsidiaries, matching `user_has_org_perm`; an MSP staff member's client
    scope bounds every grant. Staff without a global role reach only their
    memberships' customers (117.1); with no grant at all, nothing (117.3).

    Only grants with record scope "organization" count: a grant limited to
    assigned / own records never makes a whole customer's rows visible
    through an org-level filter (accounts.scope applies those).
    """
    if not _active(user):
        return set()
    if user.is_superuser:
        return None

    def compute():
        direct = _direct_orgs_with_perm(user, perm_name)
        if direct is None:
            return None
        from . import access_groups
        extra = access_groups.orgs_with_perm(user, perm_name)
        if extra is None:
            return None
        return set(direct) | extra
    result = authz_cache.memo(('orgs_with', user.pk, perm_name), compute)
    return None if result is None else set(result)


def _direct_orgs_with_perm(user, perm_name):
    """orgs_with_perm without access groups."""
    profile = _profile_staff(user)
    scope = None
    if profile is not None:
        scope = client_scope_org_ids(user, profile)
        global_permissions = profile.get_global_permissions()
        if global_permissions is not None:
            if not getattr(global_permissions, perm_name, False) or not _org_wide(profile.record_scope):
                return set()
            return None if scope is None else set(scope)
        # No global role: each membership at its own customer (below).
    elif perm_name in STAFF_ONLY_KEYS and not is_msp_staff(user):
        return set()
    allowed = set()
    for membership in _membership_rows(user):
        if not _org_wide(membership.record_scope):
            continue
        if getattr(membership.get_permissions(), perm_name, False):
            allowed |= _membership_reach(membership)
    if scope is not None:
        allowed &= set(scope)
    return allowed


def filter_by_org_perm(qs, user, perm_name, field='organization'):
    """Narrow `qs` to rows whose customer (`field`) the user holds `perm_name`
    in org-wide, plus the rows an own / assigned-records grant covers there
    (created by / assigned to the user; 117.4)."""
    allowed = orgs_with_perm(user, perm_name)
    if allowed is None:
        return qs
    q = Q(**{f'{field}_id__in': allowed})
    from .scope import grants_for, ORGANIZATION
    limited = [g for g in grants_for(user, perm_name) if g.record_scope != ORGANIZATION]
    if limited:
        from .scope import _record_q, model_record_fields
        owner_fields, assignee_fields = model_record_fields(qs.model)
        for g in limited:
            rq = _record_q(g, user, owner_fields, assignee_fields)
            if rq is not None:
                q |= rq if g.org_ids is None else (Q(**{f'{field}_id__in': list(g.org_ids)}) & rq)
    return qs.filter(q)


def can_view_row(user, obj, perm_name, field='organization'):
    """Object-level `filter_by_org_perm`: the same answer the list gives, so
    a detail or edit page never opens a row its list hides (117.4)."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    allowed = orgs_with_perm(user, perm_name)
    if allowed is None:
        return True
    if getattr(obj, f'{field}_id', None) in allowed:
        return True
    model = type(obj)
    return filter_by_org_perm(model._default_manager.filter(pk=obj.pk), user, perm_name, field).exists()


def can_act_on_record(user, obj, perm_name, field='organization'):
    """117.41: may `user` use the capability `perm_name` (edit, delete, upload
    to, ...) on the existing record `obj`? One grant that holds the permission
    must cover the record's customer AND its record scope: an org-wide grant
    covers every record there, an own / assigned-records grant the records
    created by / assigned to the user (the model's owner / assignee fields).
    The same answer as `can_view_row` for that permission, so a member limited
    to own or assigned records keeps their role's per-customer capabilities on
    exactly the records they reach.

    For creating a new record use `user_has_org_perm` (a capability at the
    customer, whatever the grant's record scope: the new row is the user's own).
    `has_perm_for_org` stays the answer for "every row of this customer"."""
    return can_view_row(user, obj, perm_name, field)


def has_perm_for_org(user, organization, perm_name):
    """`orgs_with_perm` for a single customer: may `user` use `perm_name` on
    EVERY record of `organization`? `organization=None` is global view, which
    only users with every-customer reach hold. Not a capability check for a
    member limited to own / assigned records (117.41): use `user_has_org_perm`
    to create, `can_act_on_record` for one existing record."""
    allowed = orgs_with_perm(user, perm_name)
    if allowed is None:
        return True
    org_id = getattr(organization, 'pk', organization)
    return org_id is not None and org_id in allowed


def effective_permissions(user, organization):
    """{perm_key: bool} for every registry permission at `organization`."""
    from .permission_registry import ALL_KEYS
    return {k: user_has_org_perm(user, organization, k) for k in ALL_KEYS}


def explain_access(user, organization, perm_name):
    """Why `user` does (not) hold `perm_name` at `organization`.

    Returns {'allowed': bool, 'sources': [{'label', 'grants', 'scope',
    'note'}...], 'notes': [...]} built from the same rules as
    user_has_org_perm (the verdict is user_has_org_perm's)."""
    from .permission_registry import get as reg_get
    org_id = getattr(organization, 'pk', organization)
    allowed = user_has_org_perm(user, org_id, perm_name)
    sources, notes = [], []
    perm = reg_get(perm_name)
    if perm is None:
        notes.append(f"'{perm_name}' is not a registered permission.")
    if user is None or not getattr(user, 'is_active', False):
        notes.append('The account is inactive: it holds nothing.')
        return {'allowed': False, 'sources': sources, 'notes': notes}
    if user.is_superuser:
        sources.append({'label': 'Django superuser (platform administration)', 'grants': True,
                        'scope': 'Every organization', 'note': ''})
        return {'allowed': True, 'sources': sources, 'notes': notes}
    from . import access_groups
    group_rows = access_groups.sources_at(user, org_id, perm_name)
    profile = _profile_staff(user)
    if profile is not None:
        scope = client_scope_org_ids(user, profile)
        scope_label = profile.get_client_scope_display()
        in_scope = scope is None or org_id in scope
        if not in_scope:
            notes.append(f'This organization is outside the client scope ({scope_label}).')
        gr = profile.get_global_permissions()
        if gr is not None:
            sources.append({'label': f'Global role: {gr.name}', 'grants': bool(getattr(gr, perm_name, False))
                            and in_scope, 'scope': f'{scope_label}; records: {profile.get_record_scope_display()}',
                            'note': 'MSP staff: the global role decides; memberships do not add to it.'})
            sources.extend(group_rows)
            return {'allowed': allowed, 'sources': sources, 'notes': notes}
        notes.append('MSP staff without a global role: each membership applies only at its own customer (and '
                     'its subsidiaries); no other client is reached.')
    elif perm is not None and perm.staff_only and not is_msp_staff(user):
        notes.append('Staff-only permission: never effective for a customer user.')
    for m in memberships_covering(user, org_id):
        perms = m.get_permissions()
        roles = getattr(perms, 'roles', None) or [perms]
        for r in roles:
            name = getattr(r, 'name', None) or f'simple role {m.get_role_display()}'
            via = '' if m.organization_id == org_id else f' (membership in parent {m.organization.name})'
            sources.append({'label': f'{name}{via}', 'grants': bool(getattr(r, perm_name, False)),
                            'scope': m.get_record_scope_display(), 'note': ''})
    sources.extend(group_rows)
    if not sources:
        notes.append('No membership or access group applies at this organization: nothing is granted.')
    return {'allowed': allowed, 'sources': sources, 'notes': notes}


def staff_holds_everywhere(user, perm_name) -> bool:
    """An MSP-wide capability (one that is not about any single customer:
    payroll, timesheets, fleet, the wallboard, report exports): superusers,
    and MSP staff whose grants hold `perm_name` for every customer
    (orgs_with_perm is None: a global role with client scope 'all', or an
    access group covering every customer). An account with no such grant
    holds nothing here (117.3: the former "no role at all keeps everything"
    rule is gone)."""
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    if not is_msp_staff(user):
        return False
    return orgs_with_perm(user, perm_name) is None


def can_export_reports(user, organization=None) -> bool:
    """reports_export (64.8): a CSV / PDF / spreadsheet rendering of a report
    page or a generated report file, at `organization` (the selected
    customer) or, with none selected, for every customer. The one rule both
    SectionPermissionMiddleware (which refuses the export) and the
    `can_export_reports` template flag (which hides the buttons) use."""
    if organization is not None:
        return staff_holds_at(user, getattr(organization, 'pk', organization), 'reports_export')
    return staff_holds_everywhere(user, 'reports_export')


def staff_holds_at(user, organization, perm_name) -> bool:
    """`perm_name` for an MSP staff member at one customer (has_perm_for_org).
    Customer users: False - the caller applies their own rule. No grant, no
    access (117.3)."""
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    if not is_msp_staff(user):
        return False
    return has_perm_for_org(user, organization, perm_name)
