"""
What a customer user may see of a ticket, wherever they see it.

MSP staff see everything. Customer users (people who log in for one of the
MSP's customers) get the same rule as the portal: only tickets shared with the
client (`client_can_view`), no internal comments, and no internal attachments
or attachments on internal comments.
"""


def is_msp_staff(user):
    """MSP staff: superusers and User Type Staff. The Django admin-site flag
    (`is_staff`) is not a staff classification: an account holding only that
    flag is a customer user here, so it sees no internal notes, internal
    attachments or internal-only documentation (117.40; customer reach
    stopped following from it in 117.3)."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    return bool(profile is not None and profile.is_staff_user())


def msp_staff_q(prefix=''):
    """Q matching MSP technicians on a User queryset (or via `prefix`, e.g.
    'assigned_to__'). Same rule as `is_msp_staff`: superusers and User Type
    Staff, never the Django admin-site flag alone (117.40)."""
    from django.db.models import Q
    return Q(**{f'{prefix}is_superuser': True}) | Q(**{f'{prefix}profile__user_type': 'staff'})


def msp_technicians():
    """Active MSP technicians: the people tickets and dispatch work go to."""
    from django.contrib.auth.models import User
    return (User.objects.filter(is_active=True).filter(msp_staff_q())
            .distinct().order_by('username'))


def people_for(organization_ids, keep=()):
    """Active people a record of these customers may name (approver, release
    manager, assignee): MSP staff and the customers' own members, never the
    members of other customers. `keep`: ids already saved on the record."""
    from django.contrib.auth.models import User
    from django.db.models import Q

    from accounts.models import Membership
    members = Membership.objects.filter(organization_id__in=organization_ids, is_active=True)
    return (User.objects.filter(is_active=True)
            .filter(msp_staff_q() | Q(pk__in=members.values('user_id')) | Q(pk__in=[k for k in keep if k]))
            .distinct().order_by('username'))


def customer_visible_tickets(qs, user):
    """Narrow a Ticket queryset to what this user may see. Customer users get
    the portal rule (customer_ticket_q): shared tickets of customers where
    they hold an active membership with `tickets_view`, and only their own
    unless the role grants `portal_tickets_view_org`. Used by the mobile API,
    dispatch and dashboard counts, so no count shows a coworker's ticket."""
    if is_msp_staff(user):
        return qs
    if user is None or not getattr(user, 'is_authenticated', False) or not hasattr(user, 'memberships'):
        return qs.none()
    memberships = [m for m in customer_memberships(user) if membership_flag(m, 'tickets_view', True)]
    return qs.filter(customer_ticket_q(user, memberships))


def customer_memberships(user):
    """Active memberships of an active customer user (none for an inactive
    account): the only ones portal permissions are read from."""
    if user is None or not getattr(user, 'is_active', False) or not hasattr(user, 'memberships'):
        return []
    return list(user.memberships.filter(is_active=True)
                .select_related('role_template').prefetch_related('additional_roles'))


def customer_holds(user, organization_id, flag):
    """Whether a customer user's active membership at `organization_id`
    grants the portal permission `flag` (explicit grant; default False)."""
    return any(m.organization_id == organization_id and membership_flag(m, flag, False)
               for m in customer_memberships(user))


INTERNAL_NOTES_FLAG = 'tickets_view_internal'


def can_see_internal(user, ticket_or_org):
    """Internal notes and internal attachments: MSP staff whose role grants
    tickets_view_internal at the ticket's customer (64.8). Customer users
    never. Every built-in technician role has it and accounts 0046 gave it to
    every role that existed; staff with no role at all keep it, as before
    (accounts.permission_utils.orgs_with_perm's no-role rule)."""
    if not is_msp_staff(user):
        return False
    from accounts.permission_utils import staff_holds_at
    org_id = getattr(ticket_or_org, 'organization_id', None)
    if org_id is None:
        org_id = getattr(ticket_or_org, 'pk', ticket_or_org)
    return staff_holds_at(user, org_id, INTERNAL_NOTES_FLAG)


def visible_comments(ticket, user):
    qs = ticket.comments.all()
    if can_see_internal(user, ticket):
        return qs
    return qs.filter(is_internal=False)


def visible_attachments(ticket, user):
    qs = ticket.attachments.all()
    if can_see_internal(user, ticket):
        return qs
    return qs.filter(is_internal=False).exclude(comment__is_internal=True)


# ---------------------------------------------------------------------------
# Customer ticket audience: own tickets vs the whole customer organization.
#
# The spec's Customer Standard User sees only their own tickets; a customer
# role that allows it (`portal_tickets_view_org`, with record scope
# "organization": accounts.scope.portal_sees_org_tickets) sees every shared
# ticket of the organization. It is an explicit grant: a customer role, the
# Organization Ticket Viewer add-on, or the simple Owner / Admin / Editor
# role; the simple Read-Only role and new portal invitees see only their own
# (accounts.portal_access).
# ---------------------------------------------------------------------------

CUSTOMER_ORG_TICKETS_FLAG = 'portal_tickets_view_org'


def membership_flag(membership, flag, default=False):
    """A role flag on one membership; `default` when the role doesn't define it."""
    if membership is None:
        return False
    return bool(getattr(membership.get_permissions(), flag, default))


def own_tickets_q(user, prefix=''):
    """Q for tickets that belong to `user` as a customer: they filed it, or it
    names them as the requester (by e-mail on the ticket or its contact)."""
    from django.db.models import Q
    q = Q(**{f'{prefix}created_by': user})
    email = (getattr(user, 'email', '') or '').strip()
    if email:
        from core.address_match import same_address
        q |= same_address(f'{prefix}requester_email', email)
        q |= same_address(f'{prefix}contact__email', email)
    return q


def portal_sees_org_tickets(membership):
    from accounts.scope import portal_sees_org_tickets as _rule
    return _rule(membership)


def customer_ticket_q(user, memberships, prefix=''):
    """Q matching the tickets a customer user may see through `memberships`:
    shared with the client, in one of those organizations, and either any
    ticket there (role allows org-wide) or only their own."""
    from django.db.models import Q
    org_wide, own_only = [], []
    for m in memberships:
        (org_wide if portal_sees_org_tickets(m) else own_only).append(m.organization_id)
    q = Q(pk__in=[])
    if org_wide:
        q |= Q(**{f'{prefix}organization_id__in': org_wide})
    if own_only:
        q |= Q(**{f'{prefix}organization_id__in': own_only}) & own_tickets_q(user, prefix)
    return q & Q(**{f'{prefix}client_can_view': True})


def user_can_view_ticket(user, ticket):
    """Whether `user` may see `ticket` right now — the same rule as the
    ticket pages (psa.views._scoped_ticket_qs), for one user and one ticket.
    Used where something is sent to a user later (watcher and @mention
    e-mails), so revoked access or a customer role never receives what the
    pages would hide."""
    if not user or not user.is_active:
        return False
    from accounts.permission_utils import has_perm_for_org
    profile = getattr(user, 'profile', None)
    if user.is_superuser or (profile is not None and profile.is_staff_user()):
        return has_perm_for_org(user, ticket.organization_id, 'tickets_view')
    memberships = [m for m in user.memberships.filter(is_active=True).select_related('role_template')
                   if membership_flag(m, 'tickets_view', True)]
    from psa.models import Ticket
    return Ticket.objects.filter(pk=ticket.pk).filter(customer_ticket_q(user, memberships)).exists()


def user_can_see_comment(user, ticket, comment):
    """`user_can_view_ticket`, and internal notes only for MSP staff who may
    read them (can_see_internal)."""
    if comment.is_internal and not can_see_internal(user, ticket):
        return False
    return user_can_view_ticket(user, ticket)


def scope_staff_approvals(qs, user):
    """PSA approvals limited to the customers a staff member may reach: their
    client scope plus their access groups' customers (the customer switcher's
    rule, accounts.permission_utils.navigable_org_ids). Superusers and staff
    with every customer see all of them. Used when no customer is selected."""
    if user is None or getattr(user, 'is_superuser', False):
        return qs
    from accounts.permission_utils import navigable_org_ids
    ids = navigable_org_ids(user)
    if ids is None:
        return qs
    return qs.filter(organization_id__in=ids)
