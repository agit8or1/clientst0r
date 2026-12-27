"""Helpers shared by the PSA staff views: customer reach, ticket scope, permission checks and
the small request helpers several view modules use."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
import logging
from ..visibility import is_msp_staff
from core.middleware import get_request_organization
from ..models import Quote, Ticket
from core.tenancy import is_cross_tenant_user
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404


logger = logging.getLogger('psa.views')


# Phase 2a constants
ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024  # 25 MB




def _is_msp_staff(request):
    """MSP techs work across every customer; customer users don't.
    Superusers and User Type Staff only, never the Django admin-site flag
    (117.40: psa.visibility.is_msp_staff)."""
    from ..visibility import is_msp_staff
    return (request.user.is_superuser or getattr(request, 'is_staff_user', False)
            or is_msp_staff(request.user))


def _member_org_ids(request):
    return list(
        request.user.memberships.filter(is_active=True).values_list('organization_id', flat=True)
    )


def _staff_reach(request):
    """MSP staff reach (None = every customer): superusers and technicians
    whose global role covers every client; otherwise only the customers
    their grants reach (client scope, or memberships without a global role;
    117.1 / 117.3)."""
    from accounts.permission_utils import staff_client_org_ids
    return staff_client_org_ids(request.user)


def _customer_orgs(request):
    """Customers this user may act for: the customers in an MSP staff
    member's reach (client scope; every customer when unrestricted), only
    their own memberships for customer users."""
    from core.models import Organization
    qs = Organization.objects.all()
    if _is_msp_staff(request):
        from core.tenancy import accessible_org_ids
        reach = accessible_org_ids(request)
        return qs if reach is None else qs.filter(id__in=reach)
    return qs.filter(id__in=_member_org_ids(request))


def _for_customer(request, qs):
    """Restrict a queryset of customer-owned records (`organization` FK) to
    the customers this user may act for."""
    if _is_msp_staff(request):
        from core.tenancy import accessible_org_ids
        reach = accessible_org_ids(request)
        return qs if reach is None else qs.filter(organization_id__in=reach)
    return qs.filter(organization_id__in=_member_org_ids(request))


def _quote_scope(request, qs):
    """70.6: quotes and requisitions for the selected customer.

    A record has an owning organization (`organization`) and a client
    (`client_org`); with a customer selected, either side matching shows it,
    so the list, detail and action pages agree with the edit page. Customer
    users stay limited to records their own organizations own
    (`_for_customer`), with or without a selection."""
    from django.db.models import Q
    qs = _for_customer(request, qs)
    org = get_request_organization(request)
    if org is not None:
        qs = qs.filter(Q(organization=org) | Q(client_org=org))
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    if qs.model is Quote:
        qs = _quotes_viewable(request, qs)
    return qs


def _quotes_viewable(request, qs):
    """64.8: MSP staff see the quotes of customers where their role grants
    quotes_view (every role that existed got it, accounts 0046). Customer
    users keep their own rule (_for_customer: the quotes addressed to them).
    Superusers and Django-staff accounts without a role are unchanged."""
    user = request.user
    if user.is_superuser or not _is_msp_staff(request) or _django_staff_without_role(user):
        return qs
    from django.db.models import Q
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, 'quotes_view')
    if allowed is None:
        return qs
    return qs.filter(Q(client_org_id__in=allowed) | Q(client_org__isnull=True, organization_id__in=allowed))


def _scoped_ticket_qs(request):
    """
    Tickets visible to the current request — PSA is now a global tool.

      * superuser / staff_user → every ticket of every client whose role
        (global role template) includes `tickets_view`; staff without a
        global role keep every client (accounts.permission_utils.orgs_with_perm)
      * org user               → only shared (`client_can_view`) tickets of
        orgs they're a member of with `tickets_view`, and of those only their
        own unless the role lets them see the whole organization's
        (psa.visibility.customer_ticket_q). Regardless of which org they have
        currently "selected" — the PSA page is global.
    """
    from accounts.permission_utils import filter_by_org_perm
    from ..visibility import customer_ticket_q, membership_flag
    qs = Ticket.objects.select_related(
        'organization', 'status', 'priority', 'queue', 'ticket_type', 'assigned_to'
    )
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        return filter_by_org_perm(qs, request.user, 'tickets_view')
    if hasattr(request.user, 'memberships'):
        memberships = [
            m for m in request.user.memberships.filter(is_active=True).select_related('role_template')
            if membership_flag(m, 'tickets_view', True)
        ]
        # Customer users see what the portal shows them: shared tickets only.
        return qs.filter(customer_ticket_q(request.user, memberships))
    return qs.none()


def _org_perm(request, org, flag):
    """`flag` on this customer (`org` instance, id or None for global view):
    a grant holding it there (superusers hold every customer)."""
    from accounts.permission_utils import has_perm_for_org
    return _django_staff_without_role(request.user) or has_perm_for_org(request.user, org, flag)


def _django_staff_without_role(user):
    """Retired (117.3, v3.17.890): a Django `is_staff` account that is not
    User Type Staff no longer reaches every customer by default; it holds
    what its explicit grants (superuser, memberships) give. Always False;
    kept so callers need no change."""
    return False


def _require_org_perm(request, org, flag):
    """403 unless the user holds `flag` for `org` (never a flag held only in
    some other customer)."""
    if not _org_perm(request, org, flag):
        raise PermissionDenied(f"Your role does not include '{flag}' for this customer.")


def _require_write_at(request, *orgs):
    """403 unless the user holds a write permission at every customer in
    `orgs` (instances or ids; None is skipped). `require_write` answers for
    the customer named in the URL or selected in the session; a view that
    finds its record by id, or takes the customer from a form field, asks
    again for that customer, so a role held at one customer never writes
    another's record."""
    from accounts.permission_utils import user_has_org_perm
    from core.decorators import WRITE_PERMS, passes_require_write
    for org in orgs:
        org_id = getattr(org, 'pk', org)
        if org_id is None or passes_require_write(request, org_id):
            continue
        # A membership in a parent customer covers its subsidiaries.
        if not any(user_has_org_perm(request.user, org_id, p) for p in WRITE_PERMS):
            raise PermissionDenied('Write permission required for this customer.')


def _require_perm_at(request, flag, *orgs):
    """403 unless the user holds `flag` at every customer in `orgs`
    (None is skipped); `require_perm` asks at the selected customer only."""
    for org in orgs:
        if org is not None:
            _require_org_perm(request, org, flag)


def _new_targets(item, organization, client_org):
    """The customers a form files a record under that are not already the
    saved record's own (all of them for a new record). The saved ones were
    checked when the record was opened."""
    saved = (None, None) if item is None else (item.organization_id, item.client_org_id)
    return [org for org, was in ((organization, saved[0]), (client_org, saved[1])) if org.pk != was]


def _require_ticket_perm(request, ticket, flag):
    _require_org_perm(request, ticket.organization_id, flag)


def _may_see_margin(request, org):
    """Provider cost and margin (project / contract profitability): MSP
    staff holding view_profitability for the customer. Customer users
    never, whatever their role says."""
    return _is_msp_staff(request) and _org_perm(request, org, 'view_profitability')


def _usable_m365_connections(request, item_org=None):
    """Active M365 connections this user may point a mailbox config at:
    connections of customers whose role includes integrations_configure. A
    customer user additionally only gets their mailbox config's own
    customer's connection (`item_org`, when known)."""
    from accounts.permission_utils import filter_by_org_perm
    from integrations.models import M365Connection
    qs = filter_by_org_perm(M365Connection.objects.filter(is_active=True),
                            request.user, 'integrations_configure')
    if not _is_msp_staff(request):
        qs = qs.filter(organization_id__in=_member_org_ids(request))
        if item_org is not None:
            qs = qs.filter(organization=item_org)
    return qs


def _require_quote_writer(request):
    """Quotes are the MSP's offers to a customer. A customer user reads the
    quotes addressed to them and accepts one by signing it in the portal;
    only MSP staff write, send, route or accept them here. Before this a
    customer user with any write role could change their own quote's prices
    and mark it accepted, bypassing the signature. MSP staff also need
    crm_manage_pipeline for the quote's customer (checked per quote)."""
    if not _is_msp_staff(request):
        raise PermissionDenied('Only MSP staff can change quotes.')


def _client_ip(request):
    from core.client_ip import get_client_ip
    return get_client_ip(request)


def _scoped_ticket_for_write(request, ticket_number):
    """Resolve a ticket the user can write to: 404 if outside their scope,
    403 if they may only read at the ticket's customer."""
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    _require_write_at(request, ticket.organization_id)
    return ticket


def _can_assign(request, org):
    """
    True if `request.user` may assign work to technicians.

    Assigning is the MSP's job: only MSP staff (superusers, Django staff,
    User Type Staff) can, on any customer. A customer's own users — even an
    organization admin or owner — can't; they'd be choosing from the MSP's
    technician roster, which customer users don't see.

    Reassigning also needs the `tickets_assign` role flag for `org` (None =
    global view). MSP staff without a global role keep it everywhere, as
    before; a global role without `tickets_assign` leaves "Assign to me".
    """
    return is_msp_staff(request.user) and _org_perm(request, org, 'tickets_assign')


def _eligible_assignees(org):
    """
    Users who can be assigned work in `org`: the MSP's technicians
    (superusers and User Type Staff; 117.44: not the Django admin-site
    flag), who can work any customer.
    A customer's own users are never assignees, so `org` doesn't widen the
    pool. Returns a queryset ordered by username.
    """
    from psa.visibility import msp_technicians
    return msp_technicians()


def _wants_json(request):
    """Inline timer (113.9): fetch() asks for JSON; the plain form POST keeps
    its redirect."""
    return 'application/json' in (request.headers.get('Accept') or '')


def _staff_or_403(request):
    from django.core.exceptions import PermissionDenied
    from ..visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('MSP staff only.')
