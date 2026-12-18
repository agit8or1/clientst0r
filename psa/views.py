"""
PSA staff-side views.

Phase 1: list + detail + minimal create — enough to exercise the feature
flag gating, RBAC integration, audit logging, and tenant scoping. Phase 2
will flesh out merge/split, macros, canned replies, etc.
"""
from core import csv_safe
from core.error_responses import public_error
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from core.public_throttle import limited, throttled
from django.db import models
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from audit.guard import audited_export

from audit.models import AuditLog
from core.decorators import WRITE_PERMS, require_admin, require_form_write, require_write
from core.permissions_policy import allow_browser_features
from core.safe_redirect import redirect_to_current_path, safe_post_next, safe_referer
from core.middleware import get_request_organization
from core.tenancy import get_scoped_object_or_404, scope_to_request
from vault.models import Password
from inventory.models import InventoryItem, Tool

from .feature_flags import (
    is_psa_enabled_for_client,
    require_psa_enabled,
)
from .models import (
    CannedReply,
    ClientPSASettings,
    Contract,
    EmailIngestionConfig,
    Project,
    PSAApproval,
    Queue,
    Quote,
    QuoteLineItem,
    QuoteSignature,
    RecurringTicketSchedule,
    ServiceCatalogItem,
    Ticket,
    TicketAttachment,
    TicketComment,
    TicketExpense,
    TicketKBLink,
    TicketPriority,
    TicketStatus,
    TicketTimeEntry,
    TicketType,
    TicketWatcher,
)
from .sla import DUE_DATE_FIELDS, hygiene_flags, recompute_for_priority_change, status_chip

logger = logging.getLogger('psa.views')


# Phase 2a constants
ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024  # 25 MB
from .attachment_rules import attachment_problem  # noqa: E402  (SR-06)


from .visibility import (can_see_internal, is_msp_staff, msp_technicians, scope_staff_approvals, visible_attachments,
                         visible_comments)
from core.tenancy import is_cross_tenant_user
from integrations.settings_audit import audited_settings_view


def _is_msp_staff(request):
    """MSP techs work across every customer; customer users don't.
    Superusers and User Type Staff only, never the Django admin-site flag
    (117.40: psa.visibility.is_msp_staff)."""
    from .visibility import is_msp_staff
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
    from .visibility import customer_ticket_q, membership_flag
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


def _ticket_list_params(GET):
    """The ticket list's own URL filters (the shared ones are
    psa.ticket_filters.parse), each reset to '' when its value is unknown so
    a bookmark never breaks the page."""
    from . import attention as att
    from . import ticket_workspace as tw
    from .my_work import WORK_QUEUES

    def pick(name, allowed):
        value = GET.get(name) or ''
        return value if value in allowed else ''

    type_id = GET.get('type') or ''
    queue_id = GET.get('queue') or ''
    request_type = GET.get('request_type') or ''
    # Batch 2: the dashboard's Needs attention panel (psa/attention.py) and
    # "Due today" open these filters, so each figure equals this list.
    attention = GET.get('attention') or ''
    if attention not in att.REASONS and attention != 'any':
        attention = ''
    work_queue = queue_id if queue_id in WORK_QUEUES else ''
    return {
        'search': (GET.get('q') or '').strip(),
        'type_id': type_id if type_id.isdigit() else '',
        'age': pick('age', tw.AGE_FILTERS),
        'sort': pick('sort', tw.SORTS),
        'attention': attention,
        'ascope': pick('ascope', att.SCOPES) if attention else '',
        'due': pick('due', ('today',)),
        'work_queue': work_queue,
        'queue_id': queue_id if (work_queue or queue_id.isdigit()) else '',
        'request_type': request_type if request_type in ('', 'any') or request_type.isdigit() else '',
    }


def _ticket_list_filter(request, GET, view):
    """Parse the ticket list's URL filters from ``GET`` and apply them to the
    viewer's scoped tickets (psa.views._scoped_ticket_qs). Shared by the list
    and the queue counts (psa/queues.py, 113.19), so a queue's count is the
    number of rows its list shows. Returns a dict with the parsed values,
    ``qs`` (filtered, unordered) and ``pre_sla`` (before the SLA state)."""
    from . import attention as att
    from . import ticket_filters as tf
    from .my_work import open_q
    qs = _scoped_ticket_qs(request)
    p = _ticket_list_params(GET)
    # 113.18: customer, site, team, access group, owner, status, priority and
    # SLA state are the shared filters (psa/ticket_filters.py), read the same
    # way by saved queues and the dispatch console. Each may repeat.
    shared = tf.parse(GET)
    if view == 'unassigned':
        shared['assigned'] = 'unassigned'
    sla = shared['sla']
    qs = _filter_ticket_list(request, qs, {
        'queue': p['queue_id'], 'q': p['search'],
        'request_type': p['request_type'], 'type': p['type_id'], 'age': p['age'],
    }, user=request.user)
    qs = tf.apply(qs, dict(shared, sla=''), request.user)
    # The workspace views and an SLA filter are about live work: open only.
    if view in ('unassigned', 'sla', 'escalated') or sla:
        qs = qs.filter(open_q())
    if view == 'escalated':
        qs = qs.filter(escalated_at__isnull=False)
    pre_sla = qs
    if sla:
        qs = qs.filter(tf.sla_q(sla))
    if p['due']:
        from .my_work import due_today_q
        qs = qs.filter(open_q()).filter(due_today_q('sla_due_at'))
    if p['attention']:
        qs = att.filter_for_list(request, qs, p['attention'], p['ascope'] or 'all')

    def first(key):
        return str(shared[key][0]) if shared[key] else ''

    return dict(p, qs=qs, pre_sla=pre_sla, shared=shared, client_id=first('client'),
                status_id=first('status'), priority_id=first('priority'), assigned=shared['assigned'],
                sla=sla, att=att)


def _order_ticket_list(qs, sort, att):
    """The ticket list in the order `sort` names (newest first otherwise)."""
    from .my_work import order_by_sla
    if sort == 'attention':
        return qs.order_by(*att.ORDERING)
    if sort == 'deadline':
        return order_by_sla(qs)
    return qs.order_by({'age': 'created_at', 'escalated': '-escalated_at'}.get(sort, '-created_at'))


def _ticket_page(ordered_qs, limit):
    """The first `limit` rows of `ordered_qs`, in its order (153.13, OPT-001).

    The ticket list's rows carry correlated subqueries (the latest staff and
    customer comment, psa.my_work.annotate_activity). Selected with the rows,
    the database computes them for every ticket that matches the filters
    before sorting and cutting the page: seconds at tens of thousands of
    tickets. The page is picked first by primary key, with the same filters
    and ordering (an annotation still runs where a filter or the sort uses
    it), and only those rows are read with every column. The order is the
    first query's, so rows that tie on every sort key keep one order within
    the response (SQL never defined one for them)."""
    pks = list(ordered_qs.values_list('pk', flat=True)[:limit])
    if not pks:
        return []
    by_pk = {t.pk: t for t in ordered_qs.order_by().filter(pk__in=pks)}
    return [by_pk[pk] for pk in pks if pk in by_pk]


@login_required
@require_psa_enabled
def ticket_list(request):
    """
    Global ticket list with internal filtering. Filters are URL params:
      ?client=<org_id>&site=<id>&team=<group_id>&agroup=<access_group_id>
      &status=<status_id>&priority=<priority_id>&assigned=<user_id|me|unassigned>
      &sla=<breached|at_risk|forecast_risk|due_today|on_track|paused|no_sla>   (shared filters,
      psa/ticket_filters.py; each may repeat)
      &queue=<queue_id>&q=<text>&type=<ticket_type_id>&age=<1d|3d|7d|30d>&sort=<key>
    and ?view= picks a ticket-workspace view (psa/ticket_workspace.py:
    overview, unassigned, sla, escalated, approvals — MSP technicians).
    Unknown values are ignored, so a bookmark never breaks the page.
    """
    from . import ticket_workspace as tw
    from .my_work import SLA_BUCKETS, sla_bucket_qs
    view = tw.view_for(request)
    lf = _ticket_list_filter(request, request.GET, view)
    qs, shared, att = lf['qs'], lf['shared'], lf['att']
    client_id, status_id, priority_id = lf['client_id'], lf['status_id'], lf['priority_id']
    assigned, sla, sort, attention, ascope, due = (lf['assigned'], lf['sla'], lf['sort'], lf['attention'],
                                                    lf['ascope'], lf['due'])
    queue_id, work_queue, search = lf['queue_id'], lf['work_queue'], lf['search']
    request_type, type_id, age = lf['request_type'], lf['type_id'], lf['age']
    from . import ticket_filters as tf
    from .my_work import WORK_QUEUES

    if view in ('overview', 'approvals'):
        qs = _scoped_ticket_qs(request)
    if view == 'overview':
        return render(request, 'psa/ticket_list.html', {
            'view': view, 'view_label': tw.TICKET_VIEWS[view],
            'overview': tw.overview_counts(request, qs, client_id),
            'available_clients': _ticket_list_clients(request),
            'filter_values': {'client': client_id},
        })
    if view == 'approvals':
        return render(request, 'psa/ticket_list.html', {
            'view': view, 'view_label': tw.TICKET_VIEWS[view],
            'approval_rows': tw.approval_rows(request, qs),
            'filter_values': {},
        })

    sla_counts = None
    if view == 'sla':
        # Chips above the SLA list: every bucket under the other filters.
        from django.db.models import Count
        # 93.8: plus the queue-load forecast, a chip of its own beside them.
        sla_counts = lf['pre_sla'].aggregate(**{k: Count('id', filter=q)
                                                for k, q in sla_bucket_qs('sla_due_at').items()},
                                             forecast_risk=Count('id', filter=tf.sla_q('forecast_risk')))

    # Bound the page; full pagination is Phase 2 polish. Work queues and the
    # SLA / unassigned views read soonest-SLA-first, like My Work.
    from .activity import decorate
    from .visibility import is_msp_staff
    qs = qs.select_related('status', 'priority', 'queue', 'organization', 'assigned_to', 'ticket_type',
                           'escalated_by')
    if not sort:
        sort = ('attention' if attention
                else 'deadline' if (work_queue or due or sla or view in ('unassigned', 'sla'))
                else 'escalated' if view == 'escalated' else 'newest')
    tickets = _ticket_page(_order_ticket_list(qs, sort, att), 200)
    # Last activity and whose move it is (v3.17.654).
    staff = is_msp_staff(request.user)
    tickets = decorate(tickets, include_internal=staff)
    technicians = []
    if staff:
        tw.decorate_sla(tickets)
        # 93.8: "Forecast at risk" on rows on track by the two-hour window
        # whose assignee has more queued work ahead than working time left.
        # Only the views with an SLA column show it (unassigned rows have no
        # queue to forecast from).
        if view in ('sla', 'escalated'):
            from .sla_forecast import decorate as decorate_forecast
            decorate_forecast(tickets)
        technicians = tw.decorate_assign(request, tickets)

    filters = {
        'client': client_id, 'status': status_id, 'priority': priority_id,
        'queue': queue_id, 'assigned': '' if view == 'unassigned' else assigned,
        'q': search, 'request_type': request_type, 'type': type_id, 'age': age,
        'sla': sla, 'sort': request.GET.get('sort') if request.GET.get('sort') in tw.SORTS else '',
        'attention': attention, 'ascope': ascope, 'due': due,
        'site': str(shared['site'][0]) if shared['site'] else '',
        'team': str(shared['team'][0]) if shared['team'] else '',
        'agroup': str(shared['agroup'][0]) if shared['agroup'] else '',
    }
    filter_choices = tf.choices(request)
    available_clients = _ticket_list_clients(request)
    # Every site of every customer would be a long list: sites are offered
    # once a customer is picked (or when a site is already in the URL).
    filter_choices['sites'] = tf.site_choices(shared['client']) if staff else []
    if shared['site'] and not filter_choices['sites']:
        from locations.models import Location
        filter_choices['sites'] = list(Location.objects.filter(pk__in=shared['site']).values_list('id', 'name'))
    from urllib.parse import urlencode as _urlencode
    from .bulk_tickets import ACTIONS as bulk_actions
    return render(request, 'psa/ticket_list.html', {
        'filter_choices': filter_choices,
        'sla_states': tf.SLA_STATES,
        'shared_filters': shared,
        'dispatch_query': _urlencode(tf.to_query(shared, keep=('client', 'site', 'team', 'status', 'priority', 'sla'))),
        'split_enabled': staff,
        'bulk_enabled': staff and bool(tickets),
        'bulk_actions': bulk_actions,
        'closure_categories': Ticket.CLOSURE_CATEGORIES,
        'list_next': request.get_full_path(),
        'view': view,
        'view_label': tw.TICKET_VIEWS.get(view, ''),
        'is_tech': staff,
        'tickets': tickets,
        'technicians': technicians,
        'any_assign': any(getattr(t, 'can_assign', False) or getattr(t, 'can_take', False)
                          for t in tickets),
        'available_clients': available_clients,
        'available_statuses': TicketStatus.objects.all(),
        'available_priorities': TicketPriority.objects.all(),
        'available_queues': Queue.objects.filter(is_active=True),
        'available_types': TicketType.objects.filter(is_active=True),
        'available_request_types': ServiceCatalogItem.objects.filter(
            submissions__isnull=False).distinct().order_by('name').only('pk', 'name', 'organization'),
        'age_filters': {k: v[0] for k, v in tw.AGE_FILTERS.items()},
        'sla_buckets': SLA_BUCKETS,
        'sorts': tw.SORTS,
        'sla_counts': sla_counts,
        'work_queues': WORK_QUEUES,
        'work_queue': work_queue,
        'filter_values': filters,
        'has_filters': any([client_id, status_id, priority_id, queue_id,
                            filters['assigned'], search, request_type, type_id, age, sla,
                            filters['sort'], attention, due, shared['site'], shared['team'],
                            shared['agroup']]),
        'attention_label': ('Any reason' if attention == 'any' else att.reason_label(attention)),
        'ascope_label': att.SCOPES.get(ascope, ''),
    })


def _filter_ticket_list(request, qs, p, user):
    """Apply the ticket list's validated URL filters (``p``) to ``qs``. The
    result carries psa.my_work.annotate_activity()'s columns (sla_due_at)."""
    from django.db.models import Q
    from . import ticket_workspace as tw
    from .my_work import WORK_QUEUES, annotate_activity, apply_work_queue
    rt = p['request_type']
    if rt == 'any':
        qs = qs.filter(service_request_submission__isnull=False)
    elif rt:
        qs = qs.filter(service_request_submission__catalog_item_id=int(rt))
    # Customer, status, priority and owner are the shared filters
    # (psa/ticket_filters.py), applied by the caller.
    if p['type']:
        qs = qs.filter(ticket_type_id=int(p['type']))
    if p['age']:
        qs = qs.filter(created_at__lte=timezone.now() - tw.AGE_FILTERS[p['age']][1])
    # `queue` is either a Queue id or one of the My Work work queues
    # (open / waiting_us / waiting_customer / customer_replied), defined in
    # psa/my_work.py so these lists match the counts on My Work.
    if p['queue'] in WORK_QUEUES:
        qs = apply_work_queue(qs, p['queue'])
    else:
        if p['queue']:
            qs = qs.filter(queue_id=p['queue'])
        qs = annotate_activity(qs)
    if p['q']:
        qs = qs.filter(Q(ticket_number__icontains=p['q']) | Q(subject__icontains=p['q']))
    return qs


def _ticket_list_clients(request):
    """Client filter options — for org-bound users only their member orgs."""
    from core.models import Organization
    # The filter menus read only id and name; the organization rows are wide.
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        # 117.4: the customers whose tickets the list can show (tickets_view;
        # every customer only with every-customer reach), not every name.
        from accounts.permission_utils import client_org_ids_for_perm
        qs = Organization.objects.filter(is_active=True).order_by('name').only('id', 'name')
        reach = client_org_ids_for_perm(request.user, 'tickets_view')
        return qs if reach is None else qs.filter(id__in=reach)
    if hasattr(request.user, 'memberships'):
        ids = request.user.memberships.filter(is_active=True).values_list('organization_id', flat=True)
        return Organization.objects.filter(id__in=list(ids), is_active=True).order_by('name').only('id', 'name')
    return Organization.objects.none()


def _record_ai_draft_decision(ticket, request, body, **kw):
    """Ticket AI and automation history: what the technician did with an AI
    draft (psa_ai/services/history.py). Recording never blocks the reply."""
    try:
        from psa_ai.services.history import record_draft_decision
        record_draft_decision(ticket, request.user, body, (request.POST.get('ai_draft') or '').strip(), **kw)
    except Exception:
        logger.exception('recording the AI draft decision on %s failed', ticket.ticket_number)


def _can_edit_request_answers(user, ticket):
    if not isinstance((ticket.custom_fields or {}).get('service_request'), dict):
        return False
    from .request_builder_views import can_edit_answers
    return can_edit_answers(user, ticket)


@login_required
@require_psa_enabled
@allow_browser_features('microphone', 'geolocation')  # 21.10 dictation, 21.7 signature location
def ticket_detail(request, ticket_number):
    org = get_request_organization(request)
    # 116.11: whether the customer has a support policy notice rides on the
    # ticket's own query (no extra query when there is none).
    from customer360.policies import notice_flag_annotation
    # 21.7: the completion signature card rides on the same query.
    qs = (_scoped_ticket_qs(request).annotate(**notice_flag_annotation())
          .select_related('completion_signature', 'completion_signature__captured_by'))
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    # If the requester's active org doesn't match the ticket's org and the
    # user is not staff/superuser, refuse — defence-in-depth.
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if ticket.organization_id != getattr(org, 'id', None):
            raise Http404("Ticket not found")

    # Titles only: this card renders on every ticket view without an audit
    # entry, so usernames stay on the audited "View all" page.
    from accounts.permission_utils import has_perm_for_org
    can_view_vault = has_perm_for_org(request.user, ticket.organization_id, 'vault_view')
    vault_qs = Password.objects.filter(
        organization=ticket.organization,
        is_personal=False,
    ) if can_view_vault else Password.objects.none()
    vault_entries = vault_qs.only('id', 'title', 'updated_at')[:5]
    vault_count = vault_qs.count()

    is_closed = bool(ticket.closed_at) or (ticket.status_id and ticket.status.is_terminal)

    # Phase 2b — watchers + canned replies
    watcher_ids = list(ticket.watchers.values_list('user_id', flat=True))
    watchers_count = len(watcher_ids)
    is_watcher = request.user.pk in watcher_ids

    # Phase 2c — SLA + time + hygiene + similar tickets (recurring detect)
    sla = status_chip(ticket)
    from .sla import clock_info
    sla_clock = clock_info(ticket)
    time_entries = list(ticket.time_entries.select_related('user').order_by('-started_at')[:30])
    # An empty first page means no time entry at all.
    hygiene = hygiene_flags(ticket, has_time_entries=bool(time_entries))
    running_timer = ticket.time_entries.filter(user=request.user, ended_at__isnull=True).first()
    total_minutes = sum(te.duration_minutes for te in time_entries)
    billable_minutes = sum(te.duration_minutes for te in time_entries if te.is_billable)

    from psa.sla import find_similar_tickets
    similar = find_similar_tickets(ticket)

    # Phase 4 — surface the active client contract on the ticket
    contract = Contract.for_ticket(ticket)

    # Phase 5 — list expenses on the ticket (most recent first)
    expenses = list(ticket.expenses.select_related('user').order_by('-incurred_on')[:30])
    total_expense = sum(float(e.amount) for e in expenses if e.is_billable)

    # Canned replies visible for this ticket: global ones + ones scoped to the
    # ticket's client. Pre-render each so the template can drop the result
    # into the textarea on click without a round-trip.
    canned = (
        CannedReply.objects
        .filter(is_active=True)
        .filter(models.Q(organization__isnull=True) | models.Q(organization=ticket.organization))
        .order_by('sort_order', 'name')
    )
    canned_replies = [
        {'id': c.id, 'name': c.name, 'rendered': c.render(ticket=ticket, user=request.user)}
        for c in canned
    ]

    # Phase 10a — surface AI suggestions on the ticket
    ai_suggestions = []
    ai_suggestions_json = []
    ai_enabled = ai_can_send = ai_can_compare = False
    try:
        from core.models import SystemSetting
        from psa_ai.models import AISuggestion
        from psa.visibility import is_msp_staff
        from psa_ai.permissions import has_capability
        ss = SystemSetting.get_settings_for_request()
        # AI output is internal working material: technicians only.
        ai_enabled = (bool(ss.psa_ai_enabled) and is_msp_staff(request.user)
                      and has_capability(request.user, ticket.organization, 'view_output', ticket=ticket))
        if ai_enabled:
            ai_can_send = has_capability(request.user, ticket.organization, 'send_reply', ticket=ticket)
            ai_can_compare = has_capability(request.user, ticket.organization, 'compare', ticket=ticket)
            ai_suggestions = list(
                AISuggestion.objects
                .filter(native_ticket=ticket).exclude(kind='handoff')
                .order_by('-created_at')[:10]
            )
            ai_suggestions_json = [
                {'id': s.id, 'suggested_body': s.suggested_body}
                for s in ai_suggestions
            ]
    except Exception:
        ai_enabled = False

    # The most recent triage suggestion is rendered expanded with the
    # full warning banner; older triages collapse into <details> blocks.
    ai_latest_triage_id = None
    for _s in ai_suggestions:
        if getattr(_s, 'kind', '') == 'triage':
            ai_latest_triage_id = _s.id
            break

    # Workflow executions tied to this ticket (Operations → Workflows)
    # Eager-load stage completions so the ticket detail page can render the
    # full inline stage checklist without N+1 queries.
    workflow_executions = []
    try:
        from django.db.models import Prefetch
        from processes.models import (
            ProcessExecution, ProcessStageCompletion, ProcessExecutionAuditLog,
        )
        workflow_executions = list(
            ProcessExecution.objects.filter(native_psa_ticket=ticket)
            .select_related('process', 'assigned_to', 'started_by')
            .prefetch_related(
                Prefetch(
                    'stage_completions',
                    queryset=ProcessStageCompletion.objects.select_related(
                        'stage',
                        'stage__linked_document',
                        'stage__linked_password',
                        'stage__linked_secure_note',
                        'stage__linked_asset',
                        'completed_by',
                    ).order_by('stage__order'),
                ),
                # Recent audit-log entries (sign-off history) so the ticket
                # detail page can render an inline timeline of stage events.
                Prefetch(
                    'audit_logs',
                    queryset=ProcessExecutionAuditLog.objects
                    .select_related('user', 'stage')
                    .order_by('-created_at')[:25],
                    to_attr='recent_audit_logs',
                ),
            )
            .order_by('-created_at')[:10]
        )
    except Exception:
        pass

    # v3.17.129 — admin-only "Assign to tech" sub-menu in the Actions dropdown.
    can_assign = _can_assign(request, ticket.organization)
    eligible_assignees = _eligible_assignees(ticket.organization).select_related('profile') if can_assign else []

    # Phase 6.2 — surface linked Problem records (the M2M reverse).
    problems = list(ticket.problems.all().order_by('-created_at'))
    from accounts.permission_utils import user_has_perm as _uhp
    problem_can_create = _uhp(request.user, 'problem_create')

    kit_items = list(ticket.kit_items.select_related(
        'tool', 'inventory_item', 'packed_by').all())

    # Conversation: same presentation + sender classification as the portal
    # (psa/conversation.py). Customer users reaching this page get the
    # customer rule from visible_comments / visible_attachments, and
    # build_conversation re-applies it.
    from .conversation import build_conversation
    comments = list(visible_comments(ticket, request.user)
                    .select_related('author', 'author__profile').order_by('created_at'))

    workspace = _ticket_workspace_context(request, ticket, visible_comment_list=comments,
                                          time_entry_page=time_entries)
    attachments = list(visible_attachments(ticket, request.user)
                       .select_related('uploaded_by').order_by('-created_at'))
    conversation = build_conversation(
        ticket, comments, attachments=attachments,
        include_internal=can_see_internal(request.user, ticket),
    )

    context = {
        **workspace,
        **_ticket_asset_context(ticket, workspace['is_msp_staff'], request.user),
        **_ticket_site_context(ticket, workspace['is_msp_staff']),
        'ticket_rmm_panel': _ticket_rmm_panel(request, ticket, workspace['is_msp_staff']),
        'ticket': ticket,
        'workflow_executions': workflow_executions,
        'comments': comments,
        'conversation': conversation,
        'reply_open': not is_closed,
        'attachments': attachments,
        'vault_entries': vault_entries,
        'vault_count': vault_count,
        'can_view_vault': can_view_vault,
        'available_statuses': workspace['all_statuses'],
        'closure_categories': Ticket.CLOSURE_CATEGORIES,
        'is_closed': is_closed,
        'can_edit_request_answers': _can_edit_request_answers(request.user, ticket),
        'can_set_customer_visible': (workspace['is_msp_staff']
                                     and _org_perm(request, ticket.organization_id, 'tickets_edit')),
        'attachment_max_mb': ATTACHMENT_MAX_BYTES // (1024 * 1024),
        'watchers_count': watchers_count,
        'activity': _ticket_activity(request, ticket),
        'is_watcher': is_watcher,
        'canned_replies': canned_replies,
        'ai_enabled': ai_enabled,
        'ai_can_send': ai_can_send,
        'ai_can_compare': ai_can_compare,
        'ai_suggestions': ai_suggestions,
        'ai_suggestions_json': ai_suggestions_json,
        'ai_latest_triage_id': ai_latest_triage_id,
        'sla': sla,
        'sla_clock': sla_clock,
        'hygiene': hygiene,
        'time_entries': time_entries,
        'running_timer': running_timer,
        'total_minutes': total_minutes,
        'billable_minutes': billable_minutes,
        'similar_tickets': similar,
        'contract': contract,
        'expenses': expenses,
        'total_expense_billable': total_expense,
        'expense_categories': TicketExpense.CATEGORY_CHOICES,
        'can_assign': can_assign,
        'eligible_assignees': eligible_assignees,
        # Phase 6.2 — Problem records linked to this ticket
        'problems': problems,
        'problem_can_create': problem_can_create,
        # Phase 46 (v3.17.533): what the tech has to take to this job.
        'kit_items': kit_items,
        'kit_packed_count': sum(1 for k in kit_items if k.packed),
        'kit_tools': Tool.objects.for_organization(
            ticket.organization).filter(is_active=True),
        'kit_inventory': InventoryItem.objects.for_organization(
            ticket.organization),
    }
    if workspace['is_msp_staff']:
        # The kit picker and the stock picker list the same items: read once.
        context['kit_inventory'] = list(context['kit_inventory'])
        context.update(_ticket_charges_context(request, ticket, inventory=context['kit_inventory']))
        if kit_items:
            # 116.7: parts on the job kit checked against the customer's
            # technology standards (no queries when the kit is empty).
            from customer360.standards import document_context as _standards_context
            context.update(_standards_context(request, 'ticket_kit', ticket, kit_items))
        from .ticket_secure import thread_for_ticket
        context['secure_thread'] = thread_for_ticket(ticket)
        # 116.11: the customer's critical instructions and the "requester is
        # not an authorized requestor" notice (one query; staff only).
        from customer360.policies import ticket_notice as _policy_notice
        context['c360_policy_notice'] = _policy_notice(ticket, request.user)
        # Roadmap 52.21: the technician's own reminders on this ticket.
        context['ticket_reminders'] = list(ticket.reminders.filter(
            user=request.user, completed_at__isnull=True))
        from .followup import schedule_for
        context['followup'] = schedule_for(ticket)
        # Phase 115.1/115.3: reply-rule findings and the communication preference in the composer.
        if not is_closed:
            from service_intelligence.communication_views import composer_context
            context['si_comm'] = composer_context(request, ticket)
        from .handoff import build_handoff, render_text
        _handoff = build_handoff(ticket, request.user)
        context['handoff'] = _handoff
        context['handoff_text'] = render_text(_handoff) if _handoff else ''
        # OPTIONAL AI (52.22): the latest AI wording, only while AI is on.
        if _handoff and context.get('ai_enabled'):
            from psa_ai.services.handoff_generator import latest_for
            context['handoff_ai'] = latest_for(ticket)
    if not workspace['is_msp_staff']:
        # A customer user reaching the staff ticket page gets the portal's
        # view of the ticket: the shared conversation and their own
        # attachments, never technician working data. Time, expenses,
        # contract hours, problems, kit, workflow runs, canned replies and
        # "similar tickets" (which can include tickets never shared with
        # them) are not sent at all, not merely hidden in the template.
        context.update(STAFF_ONLY_TICKET_CONTEXT)
    return render(request, 'psa/ticket_detail.html', context)


def _ticket_charges_context(request, ticket, inventory=None):
    """Phase 101.5-101.7: Time & Charges, items and the billing summary.
    Cost and margin are computed only with pricing_view_internal_cost_rates
    at the ticket's customer; the agreement picker only with
    billing_manage_charges, listing agreements valid for the customer today."""
    from .billing import coverage
    from .billing import ticket_charges as tc
    org = ticket.organization
    show_costs = tc.can_view_costs(request.user, org)
    can_choose = tc.can_choose_agreement(request.user, org)
    # Read-only: the estimate, its forecast and the agreement picker take the
    # customer's agreements from one read (coverage.preload_agreements)
    # instead of one query per date and pass (113.7).
    with coverage.agreements_read_once():
        coverage.preload_agreements([ticket.organization_id])
        try:
            charges = tc.ticket_estimate(ticket, show_costs=show_costs)
        except Exception:
            logger.exception('ticket billing estimate failed for %s', ticket.ticket_number)
            charges = None
        agreement_options = tc.agreements_for_ticket(ticket) if can_choose else []
    # Phase 102.9: customer and MSP stock, optionally one storage location
    # (supersedes the customer-only `inventory` list passed by ticket_detail).
    raw_loc = (request.GET.get('stock_location') or '')
    stock, stock_locations = tc.stock_choices(ticket, get_request_organization(request),
                                              int(raw_loc) if raw_loc.isdigit() else None)
    from .billing import extra_work as _xw
    return {
        'charges': charges,
        'show_costs': show_costs,
        'can_choose_agreement': can_choose,
        'agreement_options': agreement_options,
        'can_add_credit': tc.can_add_credit(request.user, org),
        'classification_choices': tc.CLASSIFICATION_FORM_CHOICES,
        'work_types': tc.WORK_TYPES,
        'item_categories': TicketExpense.CATEGORY_CHOICES,
        'catalog_items': tc.catalog_items(ticket),
        'stock_items': stock,
        'stock_locations': stock_locations,
        'stock_location': int(raw_loc) if raw_loc.isdigit() else None,
        'extra_work_requests': _xw.for_ticket(ticket),
        'can_record_extra_work': tc._perm(request.user, org, _xw.RECORD_PERMISSION),
    }


# ticket_detail context keys a customer user never receives (see above).
STAFF_ONLY_TICKET_CONTEXT = {
    'workflow_executions': [], 'canned_replies': [], 'time_entries': [], 'running_timer': None,
    'total_minutes': 0, 'billable_minutes': 0, 'similar_tickets': [], 'contract': None,
    'expenses': [], 'total_expense_billable': 0, 'problems': [], 'problem_can_create': False,
    'kit_items': [], 'kit_packed_count': 0, 'kit_tools': [], 'kit_inventory': [],
    'can_assign': False, 'eligible_assignees': [], 'hygiene': [], 'secure_thread': [],
    'charges': None, 'show_costs': False, 'can_choose_agreement': False, 'agreement_options': [],
    'can_add_credit': False, 'catalog_items': [], 'stock_items': [], 'c360_policy_notice': None,
    'stock_locations': [], 'stock_location': None, 'extra_work_requests': [], 'can_record_extra_work': False,
}


@login_required
@require_psa_enabled
def ticket_conversation(request, ticket_number):
    """
    Phase 10.4: per-ticket email conversation panel.

    Lists every captured ``EmailMessage`` row for the ticket — inbound
    polled mail (10.1), outbound threaded replies sent via
    ``email_outbound.send_threaded_reply`` (10.4), in chronological order.
    HTML body renders inside a sandboxed iframe so any residual markup
    after sanitization can't escape.

    Same tenant-isolation rules as ``ticket_detail``: org users only see
    their own org's tickets; superusers / staff see anything.
    """
    from .models import EmailMessage

    # The raw mail log holds every captured message — mail with vendors and
    # Cc'd third parties, and inbound mail never posted as a reply — so it is
    # technician material. Customers read the conversation on the ticket page.
    _staff_or_403(request)
    org = get_request_organization(request)
    qs = _scoped_ticket_qs(request)
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if ticket.organization_id != getattr(org, 'id', None):
            raise Http404('Ticket not found')

    messages_qs = (
        EmailMessage.objects
        .filter(ticket=ticket)
        .order_by('received_at')
    )
    return render(request, 'psa/ticket_conversation.html', {
        'ticket': ticket,
        'email_messages': messages_qs,
    })


def _visible_project_or_none(request, raw):
    """The PSA project with id `raw`, only if this user may see it (same rule
    as project_list/project_detail); otherwise None."""
    raw = str(raw or '').strip()
    if not raw.isdigit() or len(raw) > 12:
        return None
    qs = Project.objects.select_related('client_org')
    org = get_request_organization(request)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        return None
    return qs.filter(pk=int(raw)).first()


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
@allow_browser_features('microphone')  # 21.10 dictation
def ticket_create(request):
    """
    Create a ticket. The client/organization is chosen from a dropdown in
    the form (filtered to clients without an active external PSA — the
    hard rule). PSA is global; we don't depend on `current_organization`.
    """
    from psa.feature_flags import clients_eligible_for_native_psa
    queues = Queue.objects.filter(is_active=True)
    statuses = TicketStatus.objects.all()
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.filter(is_active=True)
    eligible_clients = clients_eligible_for_native_psa(request.user)

    # If the user has zero eligible clients, we can't proceed — show a
    # friendly dead end (every client they could pick has an external PSA,
    # OR they have no memberships at all).
    if not eligible_clients.exists():
        return render(request, 'psa/ticket_create.html', {
            'queues': [], 'statuses': [], 'priorities': [], 'types': [],
            'eligible_clients': eligible_clients,
            'no_eligible_clients': True,
        })

    if request.method == 'POST':
        # If a catalog template was used, harvest the dynamic field values
        # and render the subject/body templates.
        catalog_slug = request.POST.get('catalog_slug') or ''
        catalog_post = ServiceCatalogItem.objects.filter(slug=catalog_slug, is_active=True).exclude(lifecycle='archived').first() if catalog_slug else None

        if catalog_post is not None:
            values = {}
            missing = []
            for f in (catalog_post.fields_json or []):
                key = f.get('key') or ''
                if not key:
                    continue
                # Checkbox = "on"/None → "yes"/"no"; everything else is text-like.
                if f.get('type') == 'checkbox':
                    raw = (request.POST.get(f'field_{key}') or '').lower()
                    values[key] = 'yes' if raw in ('1', 'true', 'on', 'yes') else 'no'
                else:
                    raw = (request.POST.get(f'field_{key}') or '').strip()
                    values[key] = raw
                    if f.get('required') and not raw:
                        missing.append(f.get('label') or key)
            if missing:
                messages.error(request, 'Required field(s) missing: ' + ', '.join(missing))
                return redirect(reverse('psa:ticket_create') + f'?from_catalog={catalog_slug}')
            subject = ServiceCatalogItem.render_template(catalog_post.default_subject, values).strip()
            description = ServiceCatalogItem.render_template(catalog_post.default_body, values).strip()
        else:
            subject = (request.POST.get('subject') or '').strip()
            description = (request.POST.get('description') or '').strip()

        client_id = request.POST.get('client') or ''
        if not subject:
            messages.error(request, 'Subject is required.')
            return redirect(reverse('psa:ticket_create'))
        if not client_id:
            messages.error(request, 'Please pick a client for this ticket.')
            return redirect(reverse('psa:ticket_create'))

        try:
            org = eligible_clients.get(pk=client_id)
        except Exception:
            messages.error(request, 'That client is not eligible for native PSA tickets.')
            return redirect(reverse('psa:ticket_create'))
        _require_org_perm(request, org, 'tickets_create')

        try:
            queue = queues.get(pk=request.POST.get('queue'))
            status = statuses.get(pk=request.POST.get('status'))
            priority = priorities.get(pk=request.POST.get('priority'))
            ticket_type = types.get(pk=request.POST.get('ticket_type'))
        except (Queue.DoesNotExist, TicketStatus.DoesNotExist,
                TicketPriority.DoesNotExist, TicketType.DoesNotExist):
            messages.error(request, 'Invalid queue/status/priority/type selection.')
            return redirect(reverse('psa:ticket_create'))

        # The asset must belong to the chosen client; checked here, not just
        # in the picker, so a crafted form can't attach another customer's.
        try:
            related_asset = _asset_for_ticket(org, (request.POST.get('related_asset') or '').strip())
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(reverse('psa:ticket_create'))

        # v3.17.129 — admin-only "Assign to" picker on ticket creation.
        # The form may post `assigned_to`; only honour it when the requester
        # has permission to assign work in this org AND the target is
        # eligible (org member, or staff/superuser).
        initial_assignee = None
        posted_assignee = (request.POST.get('assigned_to') or '').strip()
        if posted_assignee and _can_assign(request, org):
            from django.contrib.auth.models import User
            try:
                cand = User.objects.get(pk=int(posted_assignee), is_active=True)
                eligible_ids = set(_eligible_assignees(org).values_list('id', flat=True))
                if cand.id in eligible_ids:
                    initial_assignee = cand
            except (User.DoesNotExist, ValueError, TypeError):
                pass

        customer_visible = request.POST.get('client_can_view') in ('1', 'on', 'true')
        # 21.10: dictated description — recorded in the audit entry.
        from .field_views import clean_voice_meta
        voice_meta = clean_voice_meta(request.POST.get('voice_meta'))
        ticket = Ticket.objects.create(
            organization=org,
            subject=subject,
            description=description,
            queue=queue,
            status=status,
            priority=priority,
            ticket_type=ticket_type,
            source='manual',
            created_by=request.user,
            updated_by=request.user,
            assigned_to=initial_assignee,
            related_asset=related_asset,
            project=_visible_project_or_none(request, request.POST.get('project')),
            # "Visible to customer" switch; off unless ticked (staff-created
            # tickets stay internal by default).
            visibility='client' if customer_visible else 'staff',
            client_can_view=customer_visible,
        )
        # SLA due dates are set by Ticket.save on create (93.3).

        AuditLog.log(
            user=request.user,
            action='create',
            organization=org,
            object_type='psa.Ticket',
            object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Created PSA ticket {ticket.ticket_number}: {ticket.subject[:120]}',
            ip_address=_client_ip(request),
            path=request.path,
            extra_data={'client_can_view': customer_visible,
                        **({'voice': voice_meta} if voice_meta is not None else {})},
        )

        # Optional workflow attachment — if the user picked a Process template,
        # spawn a ProcessExecution linked to the new ticket and seed the stage
        # completions so the embedded checklist appears immediately.
        workflow_id = (request.POST.get('workflow_id') or '').strip()
        if workflow_id:
            try:
                from processes.models import (
                    Process, ProcessExecution, ProcessStageCompletion,
                    ProcessExecutionAuditLog,
                )
                # The ticket's own customer's workflows or global ones; a
                # posted id from another customer is ignored.
                process = Process.objects.filter(
                    models.Q(organization=org) | models.Q(is_global=True),
                    pk=int(workflow_id), is_published=True, is_archived=False,
                ).first()
                if process is not None:
                    execution = ProcessExecution.objects.create(
                        process=process,
                        organization=org,
                        assigned_to=request.user,
                        started_by=request.user,
                        status='in_progress',
                        started_at=timezone.now(),
                        native_psa_ticket=ticket,
                        notes=f'Attached at ticket creation.',
                    )
                    for stage in process.stages.all().order_by('order'):
                        ProcessStageCompletion.objects.create(
                            execution=execution, stage=stage, is_completed=False,
                        )
                    ProcessExecutionAuditLog.log_action(
                        execution=execution,
                        action_type='execution_created',
                        user=request.user,
                        description=(
                            f"{request.user.username} attached workflow "
                            f"'{process.title}' at ticket creation"
                        ),
                        request=request,
                    )
            except (ValueError, TypeError):
                pass  # invalid workflow_id — silently ignore

        messages.success(request, f'Ticket {ticket.ticket_number} created.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))

    # Pre-select the active org if the user has one and it's eligible.
    preselected = get_request_organization(request)
    preselected_id = preselected.id if preselected and eligible_clients.filter(id=preselected.id).exists() else None

    # From an RMM alert: preselect the client and asset only when the alert's
    # device is verified — its customer settled and its asset link inside
    # that customer.
    prefill_subject = ''
    preselected_asset_id = None
    alert_id = (request.GET.get('rmm_alert') or '').strip()
    if alert_id.isdigit() and is_msp_staff(request.user):
        from integrations.models import RMMAlert, RMMDevice
        from integrations.rmm_visibility import ACTION_VIEW_ALERTS, scope_device_rows
        # Prefilled from an alert only when the technician may see it
        # (integrations.rmm_visibility), so its device name and message
        # can't be read through this form.
        alert = (scope_device_rows(RMMAlert.objects.select_related('device', 'device__linked_asset'),
                                   request.user, action=ACTION_VIEW_ALERTS)
                 .filter(pk=int(alert_id), device__organization__in=eligible_clients).first())
        if alert is not None:
            preselected_id = alert.device.organization_id
            prefill_subject = f'{alert.device.device_name}: {alert.message}'[:300]
            linked = alert.device.linked_asset
            if (linked is not None and linked.organization_id == alert.device.organization_id
                    and alert.device.link_status in (RMMDevice.LINK_AUTO, RMMDevice.LINK_CONFIRMED)):
                preselected_asset_id = linked.pk
    # From customer operations ("Plan replacement", "Open ticket"):
    # ?asset=<id> preselects that asset and its customer, only when the
    # customer is one this user may file for and their role there includes
    # assets_view; ?subject= prefills the subject. Nothing is saved.
    from core.prefill import text_param
    asset_param = (request.GET.get('asset') or '').strip()
    if not alert_id and asset_param.isdigit() and len(asset_param) <= 12:
        from accounts.permission_utils import has_perm_for_org
        from assets.models import Asset as _Asset
        asset = (_Asset.objects.filter(pk=int(asset_param), organization__in=eligible_clients)
                 .select_related('organization').first())
        if asset is not None and has_perm_for_org(request.user, asset.organization, 'assets_view'):
            preselected_id = asset.organization_id
            preselected_asset_id = asset.pk
    client_param = (request.GET.get('client') or '').strip()
    if (not alert_id and preselected_asset_id is None and client_param.isdigit()
            and len(client_param) <= 12 and eligible_clients.filter(id=int(client_param)).exists()):
        preselected_id = int(client_param)
    # ?project=<id> (project page "New Ticket"): attach to that project when
    # the user can see it, and default the client to the project's customer.
    preselected_project = _visible_project_or_none(request, request.GET.get('project'))
    if (preselected_project is not None and preselected_asset_id is None
            and not client_param and preselected_project.client_org_id
            and eligible_clients.filter(id=preselected_project.client_org_id).exists()):
        preselected_id = preselected_project.client_org_id
    if not prefill_subject:
        prefill_subject = text_param(request, 'subject', max_length=300)
    from assets.models import Asset
    client_assets = (list(Asset.objects.filter(organization_id=preselected_id).order_by('name')
                          .only('id', 'name', 'hostname')[:500]) if preselected_id else [])

    # If invoked via /psa/new/?from_catalog=<slug>, pre-fill from the
    # service-catalog template
    catalog_slug = request.GET.get('from_catalog') or ''
    catalog_item = None
    if catalog_slug:
        catalog_item = ServiceCatalogItem.objects.filter(slug=catalog_slug, is_active=True).exclude(lifecycle='archived').first()

    # Workflow templates available to attach at creation. List ALL published,
    # non-archived templates — the user picks one and the org is set when the
    # ticket is saved. (Earlier we tried to scope by current-org, but most
    # processes are tied to a specific org so the dropdown went empty in
    # Global view.)
    available_workflows = []
    try:
        from processes.models import Process
        wf_qs = Process.objects.filter(is_published=True, is_archived=False)
        if not is_msp_staff(request.user):
            # Customer users see their own customers' workflows (and global
            # ones), never other customers' names and process titles.
            wf_qs = wf_qs.filter(models.Q(organization__in=eligible_clients) | models.Q(is_global=True))
        available_workflows = list(
            wf_qs
            .order_by('organization__name', 'title')
            .values('pk', 'title', 'organization_id', 'organization__name')
        )
    except Exception:
        pass

    # v3.17.129 — show the optional "Assign to" picker to org admins +
    # staff/superusers. At GET time we don't know which client the user will
    # pick, so we offer the union of eligible techs across every eligible
    # client. The save path re-validates against the chosen org.
    can_assign = (
        request.user.is_superuser
        or getattr(request, 'is_staff_user', False)
        or any(_can_assign(request, c) for c in eligible_clients)
    )
    eligible_assignees = []
    if can_assign:
        from django.contrib.auth.models import User
        from .visibility import msp_staff_q
        client_ids = list(eligible_clients.values_list('id', flat=True))
        eligible_assignees = list(
            User.objects.filter(is_active=True)
            .filter(
                # MSP staff (superusers and User Type Staff; not the Django
                # admin-site flag, 117.44) or members of these customers.
                msp_staff_q()
                | models.Q(memberships__organization_id__in=client_ids,
                           memberships__is_active=True)
            )
            .select_related('profile')
            .distinct()
            .order_by('username')
        )

    # 116.11: the picked customer's critical instructions and requestor rule
    # (technicians only; the form reloads it when another client is picked).
    c360_staff = is_msp_staff(request.user)
    c360_new_ticket_notice = None
    if c360_staff and preselected_id:
        from customer360.access import can_view as _c360_can_view
        from customer360.policies import org_notice
        _org = eligible_clients.filter(id=preselected_id).first()
        if _org is not None and _c360_can_view(request, _org):
            c360_new_ticket_notice = org_notice(_org)

    return render(request, 'psa/ticket_create.html', {
        'c360_policy_notice_enabled': c360_staff,
        'c360_new_ticket_notice': c360_new_ticket_notice,
        'queues': queues,
        'statuses': statuses,
        'priorities': priorities,
        'types': types,
        'eligible_clients': eligible_clients,
        'preselected_client_id': preselected_id,
        'preselected_project': preselected_project,
        'preselected_asset_id': preselected_asset_id,
        'client_assets': client_assets,
        'prefill_subject': prefill_subject,
        'no_eligible_clients': False,
        'catalog_item': catalog_item,
        'available_workflows': available_workflows,
        'can_assign': can_assign,
        'eligible_assignees': eligible_assignees,
    })


@login_required
@require_psa_enabled
def ticket_client_assets(request):
    """Assets of one client for the new-ticket asset picker. Only clients
    the user may open native tickets for."""
    from psa.feature_flags import clients_eligible_for_native_psa
    from assets.models import Asset
    client_id = (request.GET.get('client') or '').strip()
    if not client_id.isdigit() or not clients_eligible_for_native_psa(request.user).filter(pk=int(client_id)).exists():
        return JsonResponse({'assets': []}, status=404)
    # 117.4: the asset list's answer at that customer (assets_view, with the
    # grant's record scope), not every asset of any customer the user may pick.
    from accounts.permission_utils import filter_by_org_perm
    assets = (filter_by_org_perm(Asset.objects.filter(organization_id=int(client_id)), request.user, 'assets_view')
              .order_by('name').values('id', 'name', 'hostname')[:500])
    return JsonResponse({'assets': list(assets)})


@login_required
@require_psa_enabled
def psa_global_settings_view(request):
    """
    Global PSA settings page. Replaces the previous per-client settings —
    per-surface flags now live on `core.SystemSetting` and apply to every
    client. Per-client manual opt-outs (rare; used to override the
    auto-detect that already excludes external-PSA clients) are listed
    here too with un-opt-out buttons.

    v3.17.244: tightened to superuser-only. Previously allowed
    `is_staff_user` too, which meant any MSP staff (not just admins)
    could mutate `SystemSetting` feature toggles. Now matches the
    pattern in `core/settings_views.py` where every settings_* view is
    `@user_passes_test(is_superuser)`.
    """
    if not request.user.is_superuser:
        raise Http404()

    from core.models import SystemSetting
    settings = SystemSetting.get_settings()

    # All explicit ClientPSASettings rows that are opt-OUTs (the only useful
    # use of the row in the global model — admin-disabled native PSA for
    # a specific client even though they have no external PSA).
    opt_outs = ClientPSASettings.objects.filter(enabled=False).select_related('organization')

    if request.method == 'POST':
        action = request.POST.get('action') or 'save_globals'

        if action == 'save_followup':
            _save_followup_policy(request)
            return redirect('psa:settings')

        if action in ('save_ranking_weights', 'reset_ranking_weights'):
            _save_ranking_weights(request, reset=action == 'reset_ranking_weights')
            return redirect('psa:settings')

        if action == 'remove_opt_out':
            org_id = request.POST.get('organization_id') or ''
            cps = ClientPSASettings.objects.filter(organization_id=org_id, enabled=False).first()
            if cps is not None:
                cps_pk = cps.pk
                org_repr = str(cps.organization)
                # enabled=True is the auto-detect default. The row is kept,
                # not deleted: it also holds the customer's portal switch.
                cps.enabled = True
                cps.save(update_fields=['enabled', 'updated_at'])
                AuditLog.log(
                    user=request.user, action='update',
                    organization=cps.organization,
                    object_type='psa.ClientPSASettings', object_id=cps_pk,
                    object_repr=f'PSA opt-out removed for {org_repr}',
                    description='Removed PSA opt-out — client returns to auto-detect',
                    ip_address=_client_ip(request), path=request.path,
                )
                messages.success(request, f'Removed opt-out for {org_repr}.')
            return redirect('psa:settings')

        # Default: save the close-out rule + AI behavior knobs
        previous = {
            'psa_closeout_require_time': settings.psa_closeout_require_time,
            'psa_ai_enabled': settings.psa_ai_enabled,
            'psa_ai_voice': settings.psa_ai_voice,
            'psa_ai_min_confidence': str(settings.psa_ai_min_confidence),
            'psa_ai_blocked_subject_keywords': settings.psa_ai_blocked_subject_keywords,
        }
        settings.psa_closeout_require_time = request.POST.get('psa_closeout_require_time') == 'on'

        settings.psa_ai_enabled = request.POST.get('psa_ai_enabled') == 'on'
        settings.psa_ai_voice = (request.POST.get('psa_ai_voice') or '').strip()[:1000]
        try:
            from decimal import Decimal as _D
            v = _D(request.POST.get('psa_ai_min_confidence') or '0.75')
            if v < 0:
                v = _D('0')
            if v > 1:
                v = _D('1')
            settings.psa_ai_min_confidence = v
        except Exception:
            pass
        settings.psa_ai_blocked_subject_keywords = (
            request.POST.get('psa_ai_blocked_subject_keywords') or ''
        ).strip()[:5000]

        settings.updated_by = request.user
        settings.save()

        # Build the current snapshot with the SAME normalisation as `previous`
        # so the diff is like-for-like. `psa_ai_min_confidence` is a Decimal,
        # which (a) never compares equal to the stringified `previous` value —
        # so it always showed as "changed" — and (b) is not JSON-serialisable,
        # which crashed the AuditLog JSONField write with
        # "Object of type Decimal is not JSON serializable" (issue #141).
        # Stringifying both sides fixes the false diff and the crash.
        current = {k: getattr(settings, k) for k in previous}
        current['psa_ai_min_confidence'] = str(settings.psa_ai_min_confidence)
        changed = {k: (previous[k], current[k]) for k in previous if previous[k] != current[k]}
        AuditLog.log(
            user=request.user, action='update',
            object_type='core.SystemSetting',
            object_id=settings.pk, object_repr='Global PSA settings',
            description=f'Updated global PSA settings ({len(changed)} change(s))',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'changed_fields': {k: {'from': v[0], 'to': v[1]} for k, v in changed.items()}},
        )
        messages.success(request, 'PSA global settings saved.')
        return redirect('psa:settings')

    from .models import FollowUpPolicy, TicketStatus
    return render(request, 'psa/global_settings.html', {
        'settings': settings,
        'followup': FollowUpPolicy.get(),
        'ranking_weights': _ranking_weight_rows(),
        'terminal_statuses': TicketStatus.objects.filter(is_terminal=True),
        'opt_outs': opt_outs,
    })


# 114.9: points for the advisory technician suggestions. (field, label, sign, max)
_RANKING_WEIGHT_FIELDS = [
    ('skill_match', 'Each matching skill', '+', 200),
    ('customer_member', "Member of the ticket's customer", '+', 200),
    ('working_now', 'Working now', '+', 200),
    ('on_leave', 'On leave today', '−', 500),
    ('busy', 'Busy (at the open-ticket limit)', '−', 500),
    ('busy_threshold', 'Open tickets that count as busy', '', 100),
    ('preferred', "Customer's preferred technician", '+', 500),
    ('avoided', 'Customer asked for someone else', '−', 1000),
    ('sla_working', 'SLA urgent: working now (+) or not (−)', '±', 200),
    ('sla_busy', 'SLA urgent and busy', '−', 200),
    ('nearby', 'Travel time: points at the site', '+', 200),
    ('nearby_minutes', 'Travel minutes at which those points reach zero', '', 600),
]


def _ranking_weight_rows():
    from resourcing.models import RankingWeights
    w = RankingWeights.load()
    default = RankingWeights()
    return [{'name': f, 'label': lbl, 'sign': sign, 'max': hi, 'value': getattr(w, f),
             'default': getattr(default, f)} for f, lbl, sign, hi in _RANKING_WEIGHT_FIELDS]


def _save_ranking_weights(request, reset=False):
    """Superuser POST from the global settings page (action=save_ranking_weights)."""
    from resourcing.models import RankingWeights
    w = RankingWeights.load()
    before = w.as_dict()
    if reset:
        for f in RankingWeights.FIELDS:
            setattr(w, f, getattr(RankingWeights(), f))
    else:
        for f, _lbl, _sign, hi in _RANKING_WEIGHT_FIELDS:
            try:
                val = int(request.POST.get(f'rank_{f}', getattr(w, f)))
            except (TypeError, ValueError):
                continue
            setattr(w, f, max(1 if f in ('busy_threshold', 'nearby_minutes') else 0, min(hi, val)))
    w.updated_by = request.user
    w.save()
    after = w.as_dict()
    changed = {k: {'from': before[k], 'to': after[k]} for k in before if before[k] != after[k]}
    AuditLog.log(
        user=request.user, action='update', object_type='resourcing.RankingWeights',
        object_id=w.pk, object_repr='Technician suggestion weights',
        description=f'Updated technician suggestion weights ({len(changed)} change(s))',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'changed_fields': changed})
    messages.success(request, 'Technician suggestion weights saved.')


_FOLLOWUP_INT_FIELDS = {'first_after_days': (1, 90), 'second_after_days': (0, 90),
                        'close_after_days': (0, 365)}


def _save_followup_policy(request):
    """Superuser POST from the global settings page (action=save_followup)."""
    from .models import FollowUpPolicy, TicketStatus
    policy = FollowUpPolicy.get()
    before = {f: getattr(policy, f) for f in (
        'enabled', 'business_days', 'first_after_days', 'second_after_days',
        'close_after_days', 'closing_status_id')}
    policy.enabled = request.POST.get('followup_enabled') == 'on'
    policy.business_days = request.POST.get('followup_business_days') == 'on'
    for name, (lo, hi) in _FOLLOWUP_INT_FIELDS.items():
        try:
            val = int(request.POST.get(f'followup_{name}', getattr(policy, name)))
        except (TypeError, ValueError):
            continue
        setattr(policy, name, max(lo, min(hi, val)))
    policy.followup_message = (request.POST.get('followup_message') or '').strip()[:5000] \
        or FollowUpPolicy.DEFAULT_FOLLOWUP
    policy.closure_message = (request.POST.get('closure_message') or '').strip()[:5000] \
        or FollowUpPolicy.DEFAULT_CLOSURE
    status = TicketStatus.objects.filter(
        pk=request.POST.get('followup_closing_status') or 0, is_terminal=True).first()
    policy.closing_status = status
    policy.save()
    after = {f: getattr(policy, f) for f in before}
    changed = {k: {'from': before[k], 'to': after[k]} for k in before if before[k] != after[k]}
    AuditLog.log(
        user=request.user, action='update', object_type='psa.FollowUpPolicy',
        object_id=policy.pk, object_repr='Customer follow-up policy',
        description=f'Updated customer follow-up settings ({len(changed)} change(s))',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'changed_fields': changed})
    messages.success(request, 'Customer follow-up settings saved.')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_followup_pause(request, ticket_number):
    """Pause or resume the customer follow-up cycle for one ticket."""
    _staff_or_403(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    pause = request.POST.get('pause') != '0'
    if ticket.followup_paused != pause:
        Ticket.objects.filter(pk=ticket.pk).update(followup_paused=pause)
        AuditLog.log(
            user=request.user, action='update', organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=f'{ticket.ticket_number} customer follow-up'[:255],
            description=f'{"Paused" if pause else "Resumed"} customer follow-up on {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'followup_pause', 'paused': pause})
        TicketComment.objects.create(
            ticket=ticket, author=request.user, is_internal=True, is_system=True,
            body=f'Customer follow-up {"paused" if pause else "resumed"}.')
    messages.success(request, 'Customer follow-up paused.' if pause else 'Customer follow-up resumed.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
def client_settings_view(request):
    """Per-customer PSA settings for the selected customer: the native PSA
    opt-out and the customer portal switch.

    Those are the only two per-customer switches anything reads
    (`is_psa_enabled_for_client` and the portal's membership query). The
    five other per-customer switches this page used to show (anonymous
    form, email-to-ticket, SMS, desktop alerts, external ingest) were never
    read and were removed in psa 0083, as the global ones were in core 0087.
    Superuser-only, like the global PSA settings page. Audited.
    """
    if not request.user.is_superuser:
        raise Http404()
    from psa.feature_flags import client_has_external_psa, get_external_psa_summary
    org = get_request_organization(request)
    if org is None:
        messages.info(request, 'Select a customer to change its PSA settings.')
        return redirect('psa:settings')
    has_external = client_has_external_psa(org)
    cps = ClientPSASettings.objects.filter(organization=org).first()

    from psa.models import CustomerTechnicianPreference as _Pref
    from psa.visibility import msp_technicians
    technician_choices = list(msp_technicians().order_by('username'))
    if request.method == 'POST' and request.POST.get('section') == 'technicians':
        # 114.9: preferred / avoided technicians for the dispatch suggestions.
        allowed = {u.pk for u in technician_choices}

        def _ids(key):
            return {int(v) for v in request.POST.getlist(key) if str(v).isdigit() and int(v) in allowed}
        preferred, avoid = _ids('preferred'), _ids('avoid')
        if preferred & avoid:
            messages.error(request, 'A technician can be preferred or avoided, not both.')
            return redirect(reverse('psa:client_settings') + '#technician-preferences')
        current = dict(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
        wanted = {**{uid: _Pref.KIND_PREFERRED for uid in preferred}, **{uid: _Pref.KIND_AVOID for uid in avoid}}
        if current != wanted:
            from django.db import transaction
            with transaction.atomic():
                _Pref.objects.filter(organization=org).exclude(technician_id__in=list(wanted)).delete()
                for uid, kind in wanted.items():
                    _Pref.objects.update_or_create(organization=org, technician_id=uid,
                                                   defaults={'kind': kind, 'created_by': request.user})
            names = {u.pk: u.username for u in technician_choices}
            fmt = lambda ids: ', '.join(sorted(names.get(i, f'#{i}') for i in ids)) or 'none'  # noqa: E731
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.CustomerTechnicianPreference', object_id=org.pk,
                object_repr=f'Technician preferences for {org.name}'[:255],
                description=f'Technician preferences for {org.name}: preferred {fmt(preferred)}; avoid {fmt(avoid)}',
                ip_address=_client_ip(request), path=request.path,
                extra_data={'from': {str(k): v for k, v in current.items()},
                            'to': {str(k): v for k, v in wanted.items()}},
            )
        messages.success(request, f'Technician preferences for {org.name} saved.')
        return redirect(reverse('psa:client_settings') + '#technician-preferences')

    if request.method == 'POST':
        row = cps or ClientPSASettings(organization=org)
        before = ({'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                   'followup_override': row.followup_override} if cps else {})
        choices = dict(ClientPSASettings.FOLLOWUP_CHOICES)
        posted = request.POST.get('followup_override')
        if posted in choices:
            row.followup_override = posted
        if request.POST.get('reset_to_auto'):
            row.enabled = True  # a row with enabled=True is the auto-detect default
        else:
            row.enabled = (request.POST.get('enabled') == 'on') if not has_external else row.enabled
            row.portal_enabled = request.POST.get('portal_enabled') == 'on'
        row.save()
        after = {'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                 'followup_override': row.followup_override}
        changed = {k: {'from': before.get(k), 'to': v} for k, v in after.items() if before.get(k) != v}
        if changed:
            AuditLog.log(
                user=request.user, action='update' if cps else 'create', organization=org,
                object_type='psa.ClientPSASettings', object_id=row.pk,
                object_repr=f'PSA settings for {org.name}'[:255],
                description=f'Updated PSA settings for {org.name}: ' + ', '.join(
                    f'{k} {v["from"]} -> {v["to"]}' for k, v in changed.items()),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'changed_fields': changed},
            )
        messages.success(request, f'PSA settings for {org.name} saved.')
        return redirect('psa:client_settings')

    saved_prefs = list(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
    return render(request, 'psa/client_settings.html', {
        'cps': cps or ClientPSASettings(organization=org),
        'current_organization': org,
        'effective_enabled': is_psa_enabled_for_client(org),
        'using_auto_detect': cps is None or cps.enabled,
        'has_external_psa': has_external,
        'external_psa_summary': get_external_psa_summary(org) if has_external else '',
        'technician_choices': technician_choices,
        'preferred_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_PREFERRED},
        'avoid_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_AVOID},
    })


@login_required
@require_psa_enabled
def ticket_vault_context(request, ticket_number):
    """
    Read-only metadata view of the ticket organization's vault entries.

    Renders titles + links to the existing vault detail page only — never
    inlines secret values or loads encrypted columns. The vault detail
    view enforces its own permission and audit checks when the tech opens
    an entry in a new tab.
    """
    org = get_request_organization(request)
    qs = _scoped_ticket_qs(request)
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    # Defence-in-depth: non-staff users must be acting in the ticket's org.
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if ticket.organization_id != getattr(org, 'id', None):
            raise Http404("Ticket not found")

    from accounts.permission_utils import has_perm_for_org
    from django.core.exceptions import PermissionDenied
    if not has_perm_for_org(request.user, ticket.organization_id, 'vault_view'):
        raise PermissionDenied("Vault access required")

    vault_entries = (
        Password.objects
        .filter(organization=ticket.organization, is_personal=False)
        .only('id', 'title', 'username', 'updated_at', 'organization_id')
        .order_by('title')
    )

    AuditLog.log(
        user=request.user,
        action='read',
        organization=ticket.organization,
        object_type='psa.TicketContext',
        object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=f'Opened vault context for ticket {ticket.ticket_number}',
        ip_address=_client_ip(request),
        path=request.path,
    )

    return render(request, 'psa/ticket_vault_context.html', {
        'ticket': ticket,
        'vault_entries': vault_entries,
    })


def _ticket_asset_context(ticket, staff, user=None):
    """The ticket's asset and, for technicians, what its RMMs report.

    Built from synced data only, so an RMM outage never slows or breaks the
    page. Customers get none of it: the summary, the picker and the RMM
    details are technician-only.
    """
    asset = ticket.related_asset
    foreign = bool(asset and asset.organization_id != ticket.organization_id)
    ctx = {'ticket_asset': None if foreign else asset, 'ticket_asset_foreign': foreign,
           'ticket_rmm': [], 'ticket_asset_choices': []}
    if not staff:
        return ctx
    # RMM details follow integrations_view (or RMM device access) for the
    # ticket's customer, like the same devices under /integrations/.
    from integrations.rmm_visibility import can_see_rmm_data
    if asset and not foreign and (user is None or can_see_rmm_data(user, ticket.organization)):
        from integrations.rmm_association import summaries_for_asset
        ctx['ticket_rmm'] = summaries_for_asset(asset)
    from psa.affected import asset_choices
    ctx['ticket_asset_choices'] = asset_choices(ticket.organization_id)
    return ctx


def _ticket_site_context(ticket, staff):
    """Phase 60.6: the ticket's site and, for technicians, the sites they can
    pick from. A site that no longer belongs to the customer is hidden."""
    from psa.ticket_site import SOURCE_CHOICES, site_allowed, sites_for
    site = ticket.site if ticket.site_id else None
    if site is not None and not site_allowed(ticket.organization, site):
        site = None
    ctx = {'ticket_site': site, 'ticket_site_source': dict(SOURCE_CHOICES).get(ticket.site_source or '', ''),
           'ticket_site_choices': []}
    if staff:
        ctx['ticket_site_choices'] = list(sites_for(ticket.organization)[:500])
    return ctx


def _ticket_rmm_panel(request, ticket, staff):
    """Handoff / diagnostics / remote / fix actions for the ticket's device
    through a paired RMM (psa_ai.services.rmm_actions). Technicians only —
    customers never get this, and it doesn't depend on AI being on. Built
    from stored data only: no RMM call while the page renders."""
    from tech_access.resolver import has_any_assignment, is_technician
    if not staff or not is_technician(request.user) or not has_any_assignment(request.user, ticket.organization):
        return None
    try:
        import uuid
        from psa_ai.services.rmm_actions import panel
        data = panel(request.user, ticket)
        data['key'] = uuid.uuid4().hex
        return data
    except Exception:  # never let the RMM panel break the ticket page
        logger.exception('Building the RMM panel failed for ticket %s', ticket.pk)
        return None


def _asset_for_ticket(org, raw_id):
    """The asset with this id if it belongs to the ticket's customer."""
    from assets.models import Asset
    if not raw_id:
        return None
    try:
        return Asset.objects.get(pk=int(raw_id), organization=org)
    except (Asset.DoesNotExist, ValueError, TypeError):
        raise ValueError('That asset belongs to a different customer, or no longer exists.')


def _client_ip(request):
    from core.client_ip import get_client_ip
    return get_client_ip(request)


def _scoped_ticket_for_write(request, ticket_number):
    """Resolve a ticket the user can write to (404 if outside their scope)."""
    qs = _scoped_ticket_qs(request)
    return get_object_or_404(qs, ticket_number=ticket_number)


# ---------------------------------------------------------------------------
# Phase 2a — comments / internal notes / attachments / quick actions / close
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_post_comment(request, ticket_number):
    """Reply / internal note. HTML callers get the redirect as before; the
    split workspace (113.20) asks for JSON: {ok, message}, or 409 with
    {conflict: true, changes: [...]} when others changed the ticket (113.22),
    or 400 {ok: false, message}."""
    response = _ticket_post_comment(request, ticket_number)
    if not _wants_json(request):
        return response
    from django.contrib.messages import constants as _mc
    from .desk import as_json
    stored = list(messages.get_messages(request))
    conflict = getattr(request, '_desk_conflict', None)
    if conflict:
        return JsonResponse({'ok': False, 'conflict': True, 'changes': as_json(conflict),
                             'markers': getattr(request, '_desk_markers', {}),
                             'message': 'Others changed this ticket while you were writing.'}, status=409)
    errors = [str(m) for m in stored if m.level >= _mc.ERROR]
    if errors:
        return JsonResponse({'ok': False, 'message': ' '.join(errors)}, status=400)
    text = ' '.join(str(m) for m in stored)
    if any(m.level == _mc.SUCCESS for m in stored):
        return JsonResponse({'ok': True, 'message': text or 'Posted.'})
    if any(m.level == _mc.WARNING for m in stored):
        # e.g. a communication rule wants an acknowledgement: finish it on the
        # ticket page, where the draft is waiting.
        return JsonResponse({'ok': False, 'message': text, 'url': getattr(response, 'url', '')}, status=400)
    # Held for approval by a communication rule (an info message): not lost.
    return JsonResponse({'ok': True, 'held': True, 'message': text or 'Held for review.'})


def _ticket_post_comment(request, ticket_number):
    """Add a reply or internal note.

    POST: body, is_internal, send_email, and from the ticket page's composer
    ``last_seen_comment_id`` (newest activity id it rendered) +
    ``confirm_stale``. When someone else added activity after that id the
    post is held: the text is kept as the user's draft and the ticket page
    re-renders with the new entries highlighted so they can re-read and
    confirm. Clients that don't send ``last_seen_comment_id`` skip the check.
    """
    from .models import TicketDraft
    from .visibility import is_msp_staff

    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    body = (request.POST.get('body') or '').strip()
    if not body:
        messages.error(request, 'Comment cannot be empty.')
        return redirect(detail_url)

    is_internal = (request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    if is_internal and not is_msp_staff(request.user):
        # Customer users only ever post public replies (portal rule).
        is_internal = False
    send_email = (request.POST.get('send_email') or '').lower() in ('1', 'true', 'on', 'yes')

    # Cc and secure message (v3.17.654) — both technician-only, both only on
    # a public reply that is e-mailed. Refused before anything is saved, with
    # the text kept as the draft.
    from .ticket_secure import (DEFAULT_SECURE_EXPIRY, MAX_SECURE_LENGTH, create_secure_message,
                                parse_addresses)
    cc_emails, secure_text, secure_hours, secure_once = [], '', DEFAULT_SECURE_EXPIRY, True
    if is_msp_staff(request.user) and not is_internal:
        cc_emails, cc_invalid = parse_addresses(request.POST.get('cc') or '')
        secure_text = (request.POST.get('secure_message') or '').strip()
        try:
            secure_hours = int(request.POST.get('secure_expires_hours') or DEFAULT_SECURE_EXPIRY)
        except ValueError:
            secure_hours = DEFAULT_SECURE_EXPIRY
        secure_once = (request.POST.get('secure_read_once') or '1') in ('1', 'on', 'true')
        problem = ''
        if cc_invalid:
            problem = f'These Cc addresses are not valid: {", ".join(cc_invalid)}.'
        elif cc_emails and not send_email:
            problem = 'Cc only applies to an e-mailed reply. Tick "Email this reply", or clear the Cc field.'
        elif secure_text and not (send_email and ticket.requester_email):
            problem = ('A secure message is delivered by e-mail to the requester. Tick "Email this reply" '
                       '(the ticket needs a requester e-mail address).')
        elif secure_text and cc_emails:
            problem = ('A secure message goes only to the requester. Clear the Cc field, or send the secure '
                       'message in a separate reply.')
        elif len(secure_text) > MAX_SECURE_LENGTH:
            problem = f'A secure message can be at most {MAX_SECURE_LENGTH} characters.'
        if problem:
            TicketDraft.objects.update_or_create(
                user=request.user, ticket=ticket, defaults={'body': body, 'is_internal': False})
            messages.error(request, problem + ' Nothing was posted; your reply is kept as a draft.')
            return redirect(detail_url + '#composer')

    # A public reply that came from an AI draft needs the ai_send technician
    # capability (tech_access). Manual replies and internal notes are not
    # affected; the text is kept as the draft so nothing typed is lost.
    ai_assisted = False
    if not is_internal and is_msp_staff(request.user):
        from psa_ai.services.drafts import is_ai_assisted
        ai_assisted = is_ai_assisted(ticket, body, (request.POST.get('ai_draft') or '').strip())
        if ai_assisted:
            from psa_ai.permissions import has_capability
            if not has_capability(request.user, ticket.organization, 'send_reply', ticket=ticket):
                TicketDraft.objects.update_or_create(
                    user=request.user, ticket=ticket, defaults={'body': body, 'is_internal': False})
                _record_ai_draft_decision(ticket, request, body, refused=True)
                messages.error(
                    request,
                    "This reply came from an AI draft, and your technician access doesn't include sending "
                    'AI-assisted replies. It was NOT sent. Post it as an internal note for a colleague to '
                    'review, or write the reply in your own words.')
                return redirect(detail_url + '#composer')

    # Optimistic concurrency — don't talk over activity the user hasn't seen.
    # 113.22: besides new comments, changes others made to the ticket itself
    # since the form was shown (seen_rev: status, owner, priority, ... from
    # the audit trail) hold the post too, and the user is told who changed
    # what and when. The text is kept as the draft either way.
    from .desk import changes_since, markers_from_post, summary_text
    last_seen_id, seen_rev, confirm_stale = markers_from_post(request.POST)
    if (last_seen_id is not None or seen_rev is not None) and not confirm_stale:
        changes = changes_since(ticket, request.user, last_seen_comment_id=last_seen_id, seen_rev=seen_rev)
        if changes:
            TicketDraft.objects.update_or_create(
                user=request.user, ticket=ticket,
                defaults={'body': body, 'is_internal': is_internal},
            )
            request._desk_conflict = changes
            from .desk import fresh_markers
            request._desk_markers = fresh_markers(ticket, request.user)
            n = len(changes)
            messages.warning(
                request,
                f'{n} new entr{"y" if n == 1 else "ies"} arrived on this ticket while you were writing '
                f'({summary_text(changes)}). Your text was NOT posted yet and is kept as your draft. '
                f'Review the ticket, then post again to send it, or keep editing.')
            qs = f'?stale_since={last_seen_id}' if last_seen_id is not None else '?stale=1'
            if send_email and not is_internal:
                qs += '&send_email=1'
            return redirect(detail_url + qs + '#composer')

    # Threaded reply: the parent must be a non-system comment on this ticket
    # that the poster can see; anything else posts top-level. A public reply
    # may answer an internal note — the conversation renderer only quotes a
    # parent the reader may see, so the note never reaches the customer.
    parent = None
    parent_raw = (request.POST.get('parent_id') or '').strip()
    if parent_raw.isdigit():
        parent = (visible_comments(ticket, request.user)
                  .filter(pk=int(parent_raw), is_system=False).first())

    # Phase 115.1 — communication rules on public replies (the same gate the
    # mobile API runs). No rule configured: one query, nothing changes.
    si_gate = None
    if not is_internal:
        from service_intelligence.communication_views import refuse_reply_redirect
        from service_intelligence.communication import gate_public_reply
        si_gate = gate_public_reply(
            ticket, request.user, body, channel='web',
            acknowledged=(request.POST.get('si_acknowledge') or '') == '1',
            exception_reason=request.POST.get('si_exception_reason') or '',
            send_email=send_email, cc_emails=cc_emails, parent_comment=parent,
            has_secure_message=bool(secure_text), request=request)
        if not si_gate.proceed:
            return refuse_reply_redirect(request, ticket, body, si_gate, detail_url, send_email)

    secure_note = None
    if secure_text:
        secure_note = create_secure_message(ticket=ticket, sender=request.user, text=secure_text,
                                            expires_hours=secure_hours, read_once=secure_once)
    # 21.10: a dictated reply is stored as source='voice' with its metadata.
    from .field_views import clean_voice_meta
    voice_meta = clean_voice_meta(request.POST.get('voice_meta'))
    comment = TicketComment.objects.create(
        ticket=ticket, author=request.user,
        body=body, is_internal=is_internal, is_system=False,
        parent_comment=parent, cc_emails=cc_emails if send_email else [],
        secure_note=secure_note,
        **({'source': 'voice', 'voice_meta': voice_meta} if voice_meta is not None else {}),
    )

    if si_gate is not None:
        si_gate.finish(comment)
    if is_msp_staff(request.user) and (ai_assisted or is_internal):
        _record_ai_draft_decision(ticket, request, body, comment=comment, internal=is_internal)

    now = timezone.now()
    update_fields = ['updated_by', 'updated_at', 'last_tech_response_at']
    ticket.updated_by = request.user
    ticket.last_tech_response_at = now
    if not ticket.first_response_at and not is_internal:
        ticket.first_response_at = now
        update_fields.append('first_response_at')
    ticket.save(update_fields=update_fields)

    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketComment', object_id=comment.pk,
        object_repr=f'{"internal note" if is_internal else "reply"} on {ticket.ticket_number}',
        description=f'Added {"internal note" if is_internal else "reply"} to {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'is_internal': is_internal, 'length': len(body), 'ai_assisted': ai_assisted,
                    'cc': cc_emails, 'secure_message': bool(secure_note)},
    )
    if secure_note is not None:
        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='secure_note', object_id=secure_note.pk,
            object_repr=f'secure message on {ticket.ticket_number}',
            description=f'Secure message sent with a reply on {ticket.ticket_number} to {ticket.requester_email}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'ticket_secure_message', 'comment': comment.pk,
                        'expires_at': secure_note.expires_at.isoformat(), 'read_once': secure_note.read_once},
        )
    # Notify watchers (best-effort; SMTP failures don't block the request).
    _notify_watchers(ticket, comment, request.user)
    # Parse @mentions, auto-add as watcher + notify.
    _process_mentions(ticket, comment, request.user)
    messages.success(request, 'Comment added.')
    # Posted — the autosaved draft has served its purpose.
    TicketDraft.objects.filter(user=request.user, ticket=ticket).delete()

    # Issue #142 — opt-in: also send this reply to the requester as email,
    # via whichever transport the mailbox is configured for (SMTP or Graph).
    # Internal notes are never emailed. Send failures surface as a message but
    # never discard the comment that was already saved.
    if send_email and not is_internal:
        _email_reply_to_requester(request, ticket, comment, secure_note=secure_note)

    return redirect(detail_url)


def _ticket_activity(request, ticket):
    """Last activity and whose move it is, for the ticket page header."""
    from .activity import decorate
    from .my_work import annotate_activity
    from .visibility import can_see_internal
    rows = decorate(annotate_activity(Ticket.objects.filter(pk=ticket.pk)).select_related('status'),
                    include_internal=can_see_internal(request.user, ticket))
    return rows[0] if rows else None


def _email_reply_to_requester(request, ticket, comment, secure_note=None):
    """Email a public ticket reply to the requester (issue #142).

    Best-effort by design: the comment is already committed, so every failure
    path here reports through ``messages`` rather than raising. Graph sends
    return an ``EmailOutboundJob`` whose status distinguishes accepted from
    queued-for-retry from failed; SMTP returns the persisted ``EmailMessage``.
    """
    from psa.email_outbound import resolve_ticket_email_config, send_ticket_reply
    from psa.models import EmailOutboundJob

    if not ticket.requester_email:
        messages.warning(
            request,
            'Comment saved, but no email was sent — this ticket has no requester email address.')
        return

    body_text = comment.body
    if secure_note is not None:
        # The link exists only here and in the e-mail; only its hash is kept.
        url = secure_note.get_share_url(request)
        body_text += (f'\n\n--\nSecure message: {url}\n'
                      f'{"It can be opened once and " if secure_note.read_once else "It "}'
                      f'expires {secure_note.expires_at:%Y-%m-%d %H:%M} UTC.')
    try:
        config = resolve_ticket_email_config(ticket)
        result = send_ticket_reply(
            ticket=ticket, config=config, comment=comment,
            body_text=body_text, cc_emails=comment.cc_emails or None, created_by=request.user,
        )
    except Exception as exc:
        logger.warning('ticket reply email failed ticket=%s: %s', ticket.ticket_number, exc)
        messages.error(request, f'Comment saved, but the email could not be sent: {exc}')
        _withdraw_secure_note(secure_note, request)
        return

    if secure_note is not None:
        from psa.ticket_secure import scrub_stored_copies
        if isinstance(result, EmailOutboundJob):
            if result.status != EmailOutboundJob.STATUS_QUEUED:  # a queued job still needs it
                scrub_stored_copies(result, result.email_message)
        else:
            scrub_stored_copies(result)

    if isinstance(result, EmailOutboundJob):
        if result.status == EmailOutboundJob.STATUS_SENT:
            outcome = f'Reply accepted by Microsoft 365 for delivery to {ticket.requester_email}.'
            messages.success(request, outcome)
        elif result.status == EmailOutboundJob.STATUS_QUEUED:
            outcome = 'Reply queued — Microsoft 365 was busy; it will retry automatically.'
            messages.warning(request, outcome)
        elif result.status == EmailOutboundJob.STATUS_UNCERTAIN:
            outcome = ('Reply submitted but the result is unconfirmed. It will NOT be resent '
                       'automatically — check the mailbox Sent Items before resending.')
            messages.warning(request, outcome)
        else:
            outcome = f'Reply could not be sent: {result.last_error or "unknown error"}'
            messages.error(request, outcome)
            _withdraw_secure_note(secure_note, request)
        transport, status = 'graph', result.status
    else:
        outcome = f'Reply emailed to {ticket.requester_email}.'
        messages.success(request, outcome)
        transport, status = 'smtp', 'sent'

    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.TicketComment', object_id=comment.pk,
        object_repr=f'emailed reply on {ticket.ticket_number}',
        description=f'Emailed ticket reply to requester via {transport} ({status})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'transport': transport, 'status': status,
                    'to': ticket.requester_email, 'cc': comment.cc_emails or []},
    )


def _withdraw_secure_note(note, request):
    """The e-mail carrying the only copy of the link failed: nobody can open
    the message, so withdraw it rather than leave it waiting."""
    if note is None:
        return
    note.is_deleted = True
    note.save(update_fields=['is_deleted'])
    messages.warning(request, 'The secure message was withdrawn because its e-mail was not sent. '
                              'Send it again in a new reply.')


# ---------------------------------------------------------------------------
# Phase 2c — @mentions
# ---------------------------------------------------------------------------

import re as _re

# Match @username — letters, digits, underscore, dot, hyphen. Anchor on
# whitespace or start-of-string so we don't grab `email@domain.com`.
_MENTION_RE = _re.compile(r'(?:^|\s)@([A-Za-z0-9_.\-]{2,150})\b')


def _extract_mentions(body: str):
    if not body:
        return []
    # Dedupe while preserving order.
    seen = set()
    out = []
    for m in _MENTION_RE.finditer(body):
        u = m.group(1)
        if u.lower() not in seen:
            seen.add(u.lower())
            out.append(u)
    return out


def _process_mentions(ticket, comment, actor):
    """Resolve @username mentions, add each mentioned user as a watcher,
    and (best-effort) email them. Mentions only fire on staff-side
    comments — internal AND external both notify, since we treat all
    mentioned users as staff. Phase 3 portal will gate this."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    usernames = _extract_mentions(comment.body or '')
    if not usernames:
        return 0
    qs = User.objects.filter(username__in=usernames, is_active=True)
    notified = 0
    from .visibility import user_can_see_comment
    for u in qs:
        # Tenant-scope: only staff/superuser can be mentioned cross-tenant;
        # everyone else must be a member of the ticket's org.
        if not (u.is_superuser or _user_is_org_member(u, ticket.organization_id)):
            continue
        # Only people who may read this comment on this ticket: an internal
        # note never mentions (and e-mails) a customer user.
        if not user_can_see_comment(u, ticket, comment):
            continue
        TicketWatcher.objects.get_or_create(ticket=ticket, user=u)
        if u.email and u != actor:
            _send_mention_email(ticket, comment, actor, u)
        notified += 1
    if notified:
        AuditLog.log(
            user=actor, action='create', organization=ticket.organization,
            object_type='psa.TicketComment', object_id=comment.pk,
            object_repr=f'mentions on {ticket.ticket_number}',
            description=f'Mentioned {notified} user(s) in {ticket.ticket_number}',
            extra_data={'usernames': [u.username for u in qs]},
        )
    return notified


def _user_is_org_member(user, org_id):
    if not hasattr(user, 'memberships'):
        return False
    return user.memberships.filter(organization_id=org_id, is_active=True).exists()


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


def _send_mention_email(ticket, comment, actor, recipient):
    try:
        from core.models import SystemSetting
        from django.core.mail import send_mail, get_connection
    except Exception:
        return
    s = SystemSetting.get_settings()
    if not s.smtp_enabled or not s.smtp_host:
        return
    # EncryptedTextField: the attribute is already the plaintext.
    smtp_password = s.smtp_password or ''
    try:
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=s.smtp_host, port=s.smtp_port,
            username=s.smtp_username, password=smtp_password,
            use_tls=s.smtp_use_tls, use_ssl=s.smtp_use_ssl, timeout=15,
        )
    except Exception:
        return
    site_url = (s.site_url or '').rstrip('/')
    brand = s.custom_company_name or s.site_name or 'Clientst0r'
    subject = f'[{brand}] {ticket.ticket_number}: you were mentioned'
    body = (
        f'{actor.username} mentioned you in {ticket.ticket_number} '
        f'({ticket.organization.name}):\n\n'
        f'{comment.body[:1500]}\n\n'
        f'View ticket: {site_url}/psa/t/{ticket.ticket_number}/\n'
    )
    from_email = (
        f'{s.smtp_from_name} <{s.smtp_from_email}>'
        if s.smtp_from_email else s.smtp_username
    )
    try:
        send_mail(subject=subject, message=body, from_email=from_email,
                  recipient_list=[recipient.email], connection=connection,
                  fail_silently=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Phase 2c — Ticket merge
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_merge(request, ticket_number):
    """
    Merge `ticket_number` (source) INTO the `target` ticket (POST param).
    Both must be in the same organization. Operations:
      * Move all source comments + attachments to target (preserve
        ordering by created_at).
      * Add a system internal-note on the target referencing the source.
      * Mark the source as `closed` with a system comment + closure
        category 'duplicate' + duplicate_of=target.
      * Audit-log both sides.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    source = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, source, 'tickets_close')
    target_number = (request.POST.get('target') or '').strip()
    if not target_number or target_number == source.ticket_number:
        messages.error(request, 'Pick a different target ticket to merge into.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    target = (
        _scoped_ticket_qs(request)
        .filter(ticket_number=target_number, organization=source.organization)
        .first()
    )
    if target is None:
        messages.error(request, 'Target ticket not found in this client.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))
    if target.closed_at or (target.status_id and target.status.is_terminal):
        messages.error(request, 'Cannot merge into a closed ticket.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    # Merging closes the source, so its sign-off and required checklist
    # must be done first. Checked before anything moves.
    closed_status = (
        TicketStatus.objects.filter(slug='closed').first()
        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
    )
    if closed_status:
        errors = _closeout_errors(
            source, closed_status, f'Merged into {target.ticket_number}', 'duplicate',
            check_time=False)
        if errors:
            for msg in errors:
                messages.error(request, f'Cannot merge yet: {msg}')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    # Move comments + attachments
    moved_comments = source.comments.update(ticket=target)
    moved_attachments = source.attachments.update(ticket=target)

    # System note on target
    TicketComment.objects.create(
        ticket=target, author=request.user, is_internal=True, is_system=True,
        body=(f'[merge] {source.ticket_number} merged into {target.ticket_number} '
              f'by {request.user.username}. Moved {moved_comments} comment(s) and '
              f'{moved_attachments} attachment(s).'),
    )

    # Close the source
    source.duplicate_of = target
    source.closure_category = 'duplicate'
    source.resolution_summary = f'Merged into {target.ticket_number}'
    source.closed_at = timezone.now()
    source.resolved_at = source.resolved_at or source.closed_at
    if closed_status:
        source.status = closed_status
    source.updated_by = request.user
    source.save(update_fields=[
        'duplicate_of', 'closure_category', 'resolution_summary',
        'closed_at', 'resolved_at', 'status', 'updated_by', 'updated_at',
    ])
    TicketComment.objects.create(
        ticket=source, author=request.user, is_internal=True, is_system=True,
        body=f'[merge] Closed as duplicate of {target.ticket_number}.',
    )

    AuditLog.log(
        user=request.user, action='update', organization=source.organization,
        object_type='psa.Ticket', object_id=source.pk,
        object_repr=source.ticket_number,
        description=f'Merged {source.ticket_number} → {target.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'target': target.ticket_number,
                    'comments_moved': moved_comments,
                    'attachments_moved': moved_attachments},
    )
    messages.success(request,
        f'Merged {source.ticket_number} into {target.ticket_number} '
        f'({moved_comments} comment(s), {moved_attachments} attachment(s) moved).')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': target.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_attach(request, ticket_number):
    """Upload a file. Enforces size, MIME allowlist, tenant-scoped storage."""
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    files = request.FILES.getlist('file')
    detail = redirect(_attach_return_url(request, ticket))
    if not files:
        messages.error(request, 'No file selected.')
        return detail

    is_internal = (request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    if is_internal and not is_msp_staff(request.user):
        is_internal = False  # customers can't file internal attachments
    for f in files:
        # Each file is checked on its own, so one bad file in a drag-and-drop
        # batch does not stop the others (the user sees a message per refusal).
        label = (f.name or 'attachment')[:80]
        if f.size > ATTACHMENT_MAX_BYTES:
            messages.error(request, f'{label}: file too large (max {ATTACHMENT_MAX_BYTES // (1024 * 1024)} MB).')
            continue
        content_type, problem = attachment_problem(f)
        if problem:
            messages.error(request, f'{label}: {problem}' if len(files) > 1 else problem)
            continue
        safe_name = (f.name or 'attachment').rsplit('/', 1)[-1].rsplit('\\', 1)[-1].replace('\x00', '')[:255]
        attachment = TicketAttachment.objects.create(
            ticket=ticket, uploaded_by=request.user, file=f,
            filename=safe_name, content_type=content_type, size_bytes=f.size,
            is_internal=is_internal,
        )
        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='psa.TicketAttachment', object_id=attachment.pk,
            object_repr=safe_name,
            description=f'Attached {safe_name} ({f.size} bytes) to {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'is_internal': is_internal, 'mime': content_type, 'size': f.size},
        )
        messages.success(request, f'Attached {safe_name}.')
        _attach_as_step_evidence(request, ticket, attachment)
    return detail


def _attach_return_url(request, ticket):
    """Where the upload returns: the ticket, or (115.9 visit sheet) a local
    path the form names in `next` — same host only, never another site."""
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = (request.POST.get('next') or '').strip()
    if nxt.startswith('/') and not nxt.startswith('//') and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})


def _attach_as_step_evidence(request, ticket, attachment):
    """115.9: a photo taken from the visit sheet becomes the evidence of the
    checklist step named in `evidence_for` (a step of this ticket), under the
    checklist's own rules and permission."""
    try:
        item_pk = int(request.POST.get('evidence_for') or 0)
    except (TypeError, ValueError):
        return
    if not item_pk:
        return
    from service_intelligence import workflows as si_wf
    item = ticket.checklist_items.filter(pk=item_pk).first()
    if item is None or not si_wf.can_work_ticket(request.user, ticket):
        messages.error(request, 'The photo was attached to the ticket, but not linked to that step.')
        return
    try:
        si_wf.record_details(item, user=request.user, evidence_attachment=attachment, request=request)
    except si_wf.WorkflowRuleError as exc:
        messages.error(request, f'{item.label}: {exc}')


# ---------------------------------------------------------------------------
# Unified closeout — every transition into a terminal status runs these checks
# ---------------------------------------------------------------------------

# Shared with the mobile API, AI actions and change verification.
from .closeout import closeout_errors as _closeout_errors  # noqa: E402
from .closeout import requires_time as _closeout_requires_time  # noqa: E402


def _closeout_transition(request, ticket, target_status, *, mark_closed):
    """Validate + apply a move into a terminal status.

    Returns ``(description, audit_extra)`` on success, or ``None`` after
    queueing error messages. Never raises for a business-rule refusal: the
    pre_save sign-off/checklist gate (psa/signals.py) raises ValidationError,
    which becomes a message instead of an HTTP 500.
    """
    from django.core.exceptions import ValidationError

    posted_summary = (request.POST.get('resolution_summary') or '').strip()
    posted_category = (request.POST.get('closure_category') or '').strip()
    # A ticket that already carries a resolution (e.g. Resolved → Closed)
    # keeps it unless the form supplies a new one.
    summary = posted_summary or (ticket.resolution_summary or '').strip()
    category = posted_category or (ticket.closure_category or '')

    from .visibility import is_msp_staff
    errors = _closeout_errors(ticket, target_status, summary, category,
                              show_labels=is_msp_staff(request.user))
    if errors:
        for msg in errors:
            messages.error(request, msg)
        return None

    now = timezone.now()
    prev = ticket.status.name if ticket.status_id else '—'
    resolution_changed = (summary != (ticket.resolution_summary or '').strip()
                          or category != (ticket.closure_category or ''))
    ticket.status = target_status
    ticket.closure_category = category
    ticket.resolution_summary = summary
    if not ticket.resolved_at:
        ticket.resolved_at = now
    update_fields = ['status', 'closure_category', 'resolution_summary',
                     'resolved_at', 'updated_by', 'updated_at']
    if mark_closed:
        ticket.closed_at = now
        update_fields.append('closed_at')
    ticket.updated_by = request.user
    try:
        ticket.save(update_fields=update_fields)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return None

    label = dict(Ticket.CLOSURE_CATEGORIES).get(category, category)
    if mark_closed or resolution_changed:
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'{"Closed" if mark_closed else target_status.name} ({label}). '
                  f'Resolution: {summary}'),
            is_internal=False, is_system=True,
        )
    if not mark_closed:
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Status changed: {prev} → {target_status.name}',
            is_internal=True, is_system=True,
        )
    request.session.pop(f'psa_closeout_prefill_{ticket.pk}', None)
    if mark_closed:
        description = f'Closed {ticket.ticket_number} ({category})'
    else:
        description = f'Status of {ticket.ticket_number}: {prev} → {target_status.name}'
    return description, {
        'from': prev, 'to': target_status.name,
        'closure_category': category, 'summary_length': len(summary),
    }


def _closeout_refused_redirect(request, ticket, target_status):
    """Back to the ticket with the closeout panel re-opened and what the user
    typed preserved (summary + category ride in the session for one view)."""
    request.session[f'psa_closeout_prefill_{ticket.pk}'] = {
        'resolution_summary': (request.POST.get('resolution_summary') or '')[:10000],
        'closure_category': (request.POST.get('closure_category') or '')[:30],
    }
    url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    return redirect(f'{url}?closeout={target_status.pk}')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_quick_action(request, ticket_number):
    """One-button actions: assign_me, set_status, reopen, close.

    A business-rule refusal raised from a model signal (ValidationError —
    the sign-off / checklist gate) is shown as a message, never a 500.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.core.exceptions import ValidationError
    # 113.22: a form that says when it was shown (seen_rev) is held when
    # others changed the ticket since, unless the user confirmed.
    from .desk import as_json, changes_since, markers_from_post, summary_text
    last_seen_id, seen_rev, confirmed = markers_from_post(request.POST)
    if (seen_rev is not None or last_seen_id is not None) and not confirmed:
        held_ticket = _scoped_ticket_for_write(request, ticket_number)
        changes = changes_since(held_ticket, request.user, last_seen_comment_id=last_seen_id, seen_rev=seen_rev)
        if changes:
            if _wants_json(request):
                from .desk import fresh_markers
                return JsonResponse({'ok': False, 'conflict': True, 'changes': as_json(changes),
                                     'markers': fresh_markers(held_ticket, request.user),
                                     'message': 'Others changed this ticket since you opened it.'}, status=409)
            messages.warning(request, f'Not changed yet: others changed this ticket since you opened it '
                                      f'({summary_text(changes)}). Review it and try again.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number}))
    try:
        response = _ticket_quick_action(request, ticket_number)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        response = redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number}))
    if 'application/json' in request.headers.get('Accept', ''):
        # Phase 114.6: the dispatch board's quick view asks for JSON. The
        # outcome is the message the action left (the same text the ticket
        # page would show); an error message means nothing was changed.
        from django.contrib.messages import constants as _mc
        stored = list(messages.get_messages(request))
        errors = [str(m) for m in stored if m.level >= _mc.ERROR]
        if errors:
            out = {'ok': False, 'message': ' '.join(errors)}
            if 'closeout=' in response.url:
                out['url'] = response.url  # the ticket page with the close-out panel open
            return JsonResponse(out, status=400)
        text = ' '.join(str(m) for m in stored)
        if not response.url.startswith(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number})):
            # Refused into another page (the close-out checklist): open it.
            return JsonResponse({'ok': False, 'message': text or 'Finish this on the ticket page.',
                                 'url': response.url}, status=400)
        return JsonResponse({'ok': True, 'message': text})
    return response


def _ticket_quick_action(request, ticket_number):
    ticket = _scoped_ticket_for_write(request, ticket_number)
    action = request.POST.get('action') or ''
    # Role flags per action, on the ticket's own customer: closing (and any
    # move into a terminal status) needs tickets_close, reassignment
    # tickets_assign (checked in _can_assign), everything else tickets_edit.
    if action == 'close':
        _require_ticket_perm(request, ticket, 'tickets_close')
    elif action == 'set_status':
        target_status = TicketStatus.objects.filter(
            pk=request.POST.get('status') if str(request.POST.get('status') or '').isdigit() else 0).first()
        _require_ticket_perm(request, ticket, 'tickets_close' if (
            target_status is not None and target_status.is_terminal) else 'tickets_edit')
    elif action != 'set_assignee':
        _require_ticket_perm(request, ticket, 'tickets_edit')
    audit_extra = {'action': action}
    description = ''

    if action == 'assign_me':
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can be assigned tickets.')
        prev = ticket.assigned_to_id
        ticket.assigned_to = request.user
        ticket.updated_by = request.user
        ticket.save(update_fields=['assigned_to', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Assigned to {request.user.username}.',
            is_internal=True, is_system=True,
        )
        description = f'Assigned {ticket.ticket_number} to {request.user.username}'
        audit_extra['previous_assignee_id'] = prev

    elif action == 'set_assignee':
        # Admin-only: assign the ticket to any eligible tech (or unassign).
        if not _can_assign(request, ticket.organization):
            messages.error(request, "You don't have permission to reassign this ticket.")
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        from django.contrib.auth.models import User
        prev = ticket.assigned_to
        prev_id = ticket.assigned_to_id
        target_id = (request.POST.get('assignee_id') or '').strip()
        if target_id in ('', '0', 'unassigned'):
            ticket.assigned_to = None
            new_label = 'unassigned'
        else:
            try:
                target = User.objects.get(pk=int(target_id), is_active=True)
            except (User.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid assignee.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            # Defence-in-depth: the target must be staff/superuser OR a member
            # of the ticket's org. Prevents arbitrary user IDs from being
            # injected via the form.
            eligible_ids = set(_eligible_assignees(ticket.organization).values_list('id', flat=True))
            if target.id not in eligible_ids:
                messages.error(request, 'That user cannot be assigned to this ticket.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            ticket.assigned_to = target
            new_label = target.username
        ticket.updated_by = request.user
        ticket.save(update_fields=['assigned_to', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Reassigned: {prev.username if prev else "unassigned"} → {new_label}.',
            is_internal=True, is_system=True,
        )
        description = (
            f'Reassigned {ticket.ticket_number}: '
            f'{prev.username if prev else "unassigned"} → {new_label}'
        )
        audit_extra['previous_assignee_id'] = prev_id

    elif action == 'set_asset':
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can change the ticket asset.')
        try:
            asset = _asset_for_ticket(ticket.organization, (request.POST.get('asset') or '').strip())
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.related_asset
        ticket.related_asset = asset
        ticket.updated_by = request.user
        ticket.save(update_fields=['related_asset', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Asset: {prev.name if prev else "none"} → {asset.name if asset else "none"}.',
            is_internal=True, is_system=True,
        )
        description = f'Asset of {ticket.ticket_number}: {prev.name if prev else "none"} → {asset.name if asset else "none"}'
        audit_extra['previous_asset_id'] = prev.pk if prev else None

    elif action == 'set_site':
        # Phase 60.6. Changes the site only — never the customer, access,
        # assignment or SLA. Routing does not re-run because of it.
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can change the ticket site.')
        from locations.models import Location
        from psa.ticket_site import SOURCE_MANUAL, remember_default, site_allowed
        raw = (request.POST.get('site') or '').strip()
        site = None
        if raw:
            site = Location.objects.filter(pk=int(raw) if raw.isdigit() else 0).first()
            if site is None or not site_allowed(ticket.organization, site):
                messages.error(request, "That site doesn't belong to this ticket's customer.")
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.site if ticket.site_id else None
        ticket.site = site
        ticket.site_source = SOURCE_MANUAL if site else ''
        ticket.updated_by = request.user
        ticket.save(update_fields=['site', 'site_source', 'updated_by', 'updated_at'])
        remembered = ''
        if site is not None and request.POST.get('remember') == 'on':
            remembered = remember_default(ticket, site, actor=request.user)
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Site: {prev.name if prev else "none"} → {site.name if site else "none"}.'
                  + (f' Remembered as the {remembered}.' if remembered else '')),
            is_internal=True, is_system=True,
        )
        description = f'Site of {ticket.ticket_number}: {prev.name if prev else "none"} → {site.name if site else "none"}'
        audit_extra['previous_site_id'] = prev.pk if prev else None
        if remembered:
            audit_extra['remembered'] = remembered

    elif action == 'set_status':
        try:
            new_status = TicketStatus.objects.get(pk=request.POST.get('status') or '')
        except (TicketStatus.DoesNotExist, ValueError):
            messages.error(request, 'Invalid status.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        if new_status.is_terminal:
            # Every way into a resolved/closed status goes through the same
            # closeout checks as the Close button.
            result = _closeout_transition(request, ticket, new_status, mark_closed=False)
            if result is None:
                return _closeout_refused_redirect(request, ticket, new_status)
            description, extra = result
            audit_extra.update(extra)
        else:
            from django.core.exceptions import ValidationError
            prev = ticket.status.name if ticket.status_id else '—'
            ticket.status = new_status
            ticket.updated_by = request.user
            try:
                ticket.save(update_fields=['status', 'updated_by', 'updated_at'])
            except ValidationError as exc:
                # e.g. the status requires an operational sign-off.
                for msg in exc.messages:
                    messages.error(request, msg)
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            TicketComment.objects.create(
                ticket=ticket, author=request.user,
                body=f'Status changed: {prev} → {new_status.name}',
                is_internal=True, is_system=True,
            )
            description = f'Status of {ticket.ticket_number}: {prev} → {new_status.name}'
            audit_extra['from'] = prev
            audit_extra['to'] = new_status.name

    elif action == 'set_customer_visible':
        # Share the ticket with the customer's portal users, or stop sharing
        # it. Needs tickets_edit on the ticket's customer (checked above).
        visible = (request.POST.get('visible') or '') in ('1', 'on', 'true')
        prev = bool(ticket.client_can_view)
        ticket.client_can_view = visible
        ticket.visibility = 'client' if visible else 'staff'
        ticket.updated_by = request.user
        ticket.save(update_fields=['client_can_view', 'visibility', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=('Shared with the customer: now visible in the portal.' if visible
                  else 'No longer shared with the customer: hidden from the portal.'),
            is_internal=True, is_system=True,
        )
        description = (f'{ticket.ticket_number} '
                       + ('shared with the customer' if visible else 'no longer shared with the customer'))
        audit_extra['from'] = prev
        audit_extra['to'] = visible

    elif action == 'reopen':
        target = (
            TicketStatus.objects.filter(slug='in-progress').first()
            or TicketStatus.objects.filter(is_terminal=False).order_by('sort_order').first()
        )
        if not target:
            messages.error(request, 'No non-terminal status defined to reopen into.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.status.name if ticket.status_id else '—'
        ticket.status = target
        ticket.resolved_at = None
        ticket.closed_at = None
        ticket.closure_category = ''
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'resolved_at', 'closed_at', 'closure_category', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Reopened. Status: {prev} → {target.name}',
            is_internal=True, is_system=True,
        )
        description = f'Reopened {ticket.ticket_number}'

    elif action == 'close':
        status_id = (request.POST.get('status') or '').strip()
        if status_id:
            target = (TicketStatus.objects.filter(pk=status_id, is_terminal=True).first()
                      if status_id.isdigit() else None)
            if target is None:
                messages.error(request, 'Pick a resolved/closed status.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        else:
            target = (
                TicketStatus.objects.filter(slug='closed').first()
                or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
            )
        if not target:
            messages.error(request, 'No terminal status defined.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        result = _closeout_transition(request, ticket, target, mark_closed=True)
        if result is None:
            return _closeout_refused_redirect(request, ticket, target)
        description, extra = result
        audit_extra.update(extra)

    elif action == 'set_priority':
        # Phase 114.6: from the dispatch board's quick view. The SLA deadlines
        # follow the new priority (psa.sla.recompute_for_priority_change: the
        # contract SLA matrix and customer overrides as on create, pause
        # credit kept — 93.4), written in the same save as the priority.
        target = TicketPriority.objects.filter(
            pk=request.POST.get('priority') if str(request.POST.get('priority') or '').isdigit() else 0).first()
        if target is None:
            messages.error(request, 'Invalid priority.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.priority
        if prev and prev.pk == target.pk:
            messages.info(request, f'{ticket.ticket_number} is already {target.code}.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        ticket.priority = target
        ticket.updated_by = request.user
        recompute_for_priority_change(ticket, prev.pk if prev else None, save=False)
        ticket.save(update_fields=['priority', *DUE_DATE_FIELDS, 'updated_by', 'updated_at'])
        due = ticket.resolution_due_at or ticket.first_response_due_at
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Priority: {prev.code if prev else "—"} → {target.code}.'
                  + (f' Due {timezone.localtime(due):%Y-%m-%d %H:%M}.' if due else ' No SLA deadline.')),
            is_internal=True, is_system=True,
        )
        description = f'Priority of {ticket.ticket_number}: {prev.code if prev else "—"} → {target.code}'
        audit_extra.update({'from': prev.code if prev else None, 'to': target.code})

    else:
        messages.error(request, 'Unknown action.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))

    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number, description=description,
        ip_address=_client_ip(request), path=request.path, extra_data=audit_extra,
    )
    messages.success(request, description)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


# ---------------------------------------------------------------------------
# Phase 2b — watchers + canned replies
# ---------------------------------------------------------------------------

def _notify_watchers(ticket, comment, actor):
    """
    Email each watcher (excluding the comment author) about new activity.
    Best-effort: SMTP failures are logged but don't block the request.
    Internal notes go to staff watchers only — current model has all
    watchers as authenticated staff users, so we send all of them.
    """
    try:
        from core.models import SystemSetting
        from django.core.mail import send_mail, get_connection
    except Exception:
        return 0

    settings = SystemSetting.get_settings()
    if not settings.smtp_enabled or not settings.smtp_host:
        return 0

    # Re-checked at send time: a watcher whose access was revoked, or a
    # customer user watching the ticket, never receives an internal note (or
    # anything the ticket pages would no longer show them).
    from .visibility import user_can_see_comment
    watchers = TicketWatcher.objects.filter(ticket=ticket).exclude(user=actor).select_related('user')
    recipients = [w.user.email for w in watchers
                  if w.user.email and user_can_see_comment(w.user, ticket, comment)]
    if not recipients:
        return 0

    # EncryptedTextField: the attribute is already the plaintext.
    smtp_password = settings.smtp_password or ''

    try:
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=settings.smtp_host, port=settings.smtp_port,
            username=settings.smtp_username, password=smtp_password,
            use_tls=settings.smtp_use_tls, use_ssl=settings.smtp_use_ssl,
            timeout=15,
        )
    except Exception:
        return 0

    from_email = (
        f'{settings.smtp_from_name} <{settings.smtp_from_email}>'
        if settings.smtp_from_email else settings.smtp_username
    )
    site_url = (settings.site_url or '').rstrip('/')
    brand = settings.custom_company_name or settings.site_name or 'Clientst0r'
    detail_url = f'{site_url}/psa/t/{ticket.ticket_number}/'
    flag = ' [INTERNAL NOTE]' if comment.is_internal else ''
    subject = f'[{brand}] {ticket.ticket_number}: {ticket.subject}{flag}'
    body = (
        f'{actor.username} added a {"internal note" if comment.is_internal else "reply"} '
        f'to {ticket.ticket_number} ({ticket.organization.name}):\n\n'
        f'{comment.body[:2000]}\n\n'
        f'View ticket: {detail_url}\n'
    )

    sent = 0
    for email in recipients:
        try:
            send_mail(subject=subject, message=body, from_email=from_email,
                      recipient_list=[email], connection=connection, fail_silently=False)
            sent += 1
        except Exception:
            continue
    return sent


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_watch_toggle(request, ticket_number):
    """Subscribe / unsubscribe the current user from ticket activity."""
    ticket = _scoped_ticket_for_write(request, ticket_number)
    existing = TicketWatcher.objects.filter(ticket=ticket, user=request.user).first()
    if existing:
        existing.delete()
        messages.success(request, 'Unwatched. You will no longer receive emails for activity on this ticket.')
        action_label = 'unwatch'
    else:
        TicketWatcher.objects.create(ticket=ticket, user=request.user)
        messages.success(request, 'Watching. You will receive emails for new activity on this ticket.')
        action_label = 'watch'
    AuditLog.log(
        user=request.user, action='update',
        organization=ticket.organization,
        object_type='psa.TicketWatcher',
        object_id=ticket.pk, object_repr=ticket.ticket_number,
        description=f'{request.user.username} {action_label}ed {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_cc_update(request, ticket_number):
    """Set who is copied on this ticket's e-mailed replies (v3.17.654).
    Technicians only. POST: cc (comma / space separated addresses)."""
    from .ticket_secure import parse_addresses
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    valid, invalid = parse_addresses(request.POST.get('cc') or '')
    if invalid:
        messages.error(request, f'Not saved — these are not valid addresses: {", ".join(invalid)}.')
        return redirect(detail_url + '#ticketCc')
    requester = (ticket.requester_email or '').lower()
    valid = [a for a in valid if a != requester]
    before = list(ticket.cc_emails or [])
    ticket.cc_emails = valid
    ticket.save(update_fields=['cc_emails'])
    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk, object_repr=ticket.ticket_number,
        description=f'Cc on {ticket.ticket_number} set to {", ".join(valid) or "nobody"}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'ticket_cc_update', 'before': before, 'after': valid},
    )
    messages.success(request, 'Cc list saved.' if valid else 'Nobody is copied on this ticket now.')
    return redirect(detail_url + '#ticketCc')


def _canned_reply_reach(request):
    """117.4: customers whose canned replies an MSP staff member reaches -
    the customers they may select (client scope plus access groups), the
    same set the create form offers (psa.feature_flags.
    clients_eligible_for_native_psa). None = every customer (superusers,
    staff with every customer in reach). Global replies (no customer) are
    MSP-wide wording, shared by every technician by design."""
    if request.user.is_superuser:
        return None
    from accounts.permission_utils import navigable_org_ids
    return navigable_org_ids(request.user)


@login_required
@require_psa_enabled
def canned_reply_list(request):
    """List available canned replies. Superusers see every reply; MSP staff
    the global ones and those of the customers they may select (117.4:
    _canned_reply_reach); org-bound users global + their member orgs only."""
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        qs = CannedReply.objects.select_related('organization')
        reach = _canned_reply_reach(request)
        if reach is not None:
            qs = qs.filter(models.Q(organization__isnull=True) | models.Q(organization_id__in=reach))
    else:
        org_ids = list(
            request.user.memberships.filter(is_active=True).values_list('organization_id', flat=True)
        ) if hasattr(request.user, 'memberships') else []
        qs = CannedReply.objects.select_related('organization').filter(
            models.Q(organization__isnull=True) | models.Q(organization_id__in=org_ids)
        )
    return render(request, 'psa/canned_reply_list.html', {
        'replies': qs.order_by('organization__name', 'sort_order', 'name'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def canned_reply_create(request):
    """Create a canned reply. Org dropdown filtered by user's eligible
    clients (no external PSA, no opt-out). Empty value = global."""
    from psa.feature_flags import clients_eligible_for_native_psa
    eligible_clients = clients_eligible_for_native_psa(request.user)
    can_create_global = request.user.is_superuser or getattr(request, 'is_staff_user', False)

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        body = (request.POST.get('body') or '').strip()
        org_id = request.POST.get('organization') or ''
        if not name or not body:
            messages.error(request, 'Name and body are required.')
            return redirect(reverse('psa:canned_reply_create'))
        org = None
        if org_id:
            try:
                org = eligible_clients.get(pk=org_id)
            except Exception:
                messages.error(request, 'That client is not eligible.')
                return redirect(reverse('psa:canned_reply_create'))
        elif not can_create_global:
            messages.error(request, 'Only staff/superusers can create global canned replies. Pick a client.')
            return redirect(reverse('psa:canned_reply_create'))
        reply = CannedReply.objects.create(
            name=name, body=body, organization=org, created_by=request.user,
            is_active=True,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.CannedReply', object_id=reply.pk,
            object_repr=reply.name,
            description=f'Created canned reply "{name}" ({"global" if not org else org.name})',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Canned reply "{name}" created.')
        return redirect(reverse('psa:canned_reply_list'))

    return render(request, 'psa/canned_reply_form.html', {
        'reply': None,
        'eligible_clients': eligible_clients,
        'can_create_global': can_create_global,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def canned_reply_edit(request, pk):
    from psa.feature_flags import clients_eligible_for_native_psa
    reply = get_object_or_404(CannedReply, pk=pk)
    if getattr(request, 'is_staff_user', False) and not request.user.is_superuser:
        # 117.4: the list's answer - another customer's reply is not found.
        reach = _canned_reply_reach(request)
        if reply.organization_id is not None and reach is not None and reply.organization_id not in reach:
            raise Http404()
    # Visibility check: org-bound users can edit only their org or global
    # replies they created.
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if reply.organization_id is None and reply.created_by_id != request.user.id:
            raise Http404()
        if reply.organization_id is not None and reply.organization_id not in _member_org_ids(request):
            raise Http404()
        if reply.organization_id is not None:
            if not request.user.memberships.filter(
                organization_id=reply.organization_id, is_active=True
            ).exists():
                raise Http404()

    eligible_clients = clients_eligible_for_native_psa(request.user)
    can_create_global = request.user.is_superuser or getattr(request, 'is_staff_user', False)

    if request.method == 'POST':
        if request.POST.get('delete') == '1':
            org = reply.organization
            name = reply.name
            pk_ = reply.pk
            reply.delete()
            AuditLog.log(
                user=request.user, action='delete',
                organization=org,
                object_type='psa.CannedReply', object_id=pk_,
                object_repr=name,
                description=f'Deleted canned reply "{name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Deleted "{name}".')
            return redirect(reverse('psa:canned_reply_list'))

        reply.name = (request.POST.get('name') or '').strip() or reply.name
        reply.body = (request.POST.get('body') or '').strip() or reply.body
        reply.is_active = request.POST.get('is_active') == 'on'
        org_id = request.POST.get('organization') or ''
        if org_id:
            try:
                reply.organization = eligible_clients.get(pk=org_id)
            except Exception:
                messages.error(request, 'That client is not eligible.')
                return redirect(reverse('psa:canned_reply_edit', kwargs={'pk': reply.pk}))
        elif can_create_global:
            reply.organization = None
        reply.save()
        AuditLog.log(
            user=request.user, action='update',
            organization=reply.organization,
            object_type='psa.CannedReply', object_id=reply.pk,
            object_repr=reply.name,
            description=f'Updated canned reply "{reply.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Saved.')
        return redirect(reverse('psa:canned_reply_list'))

    return render(request, 'psa/canned_reply_form.html', {
        'reply': reply,
        'eligible_clients': eligible_clients,
        'can_create_global': can_create_global,
    })


# ---------------------------------------------------------------------------
# Phase 2c — time tracking endpoints + service catalog
# ---------------------------------------------------------------------------

def _time_form_billing(request, ticket, on_date=None, role_code=''):
    """Phase 101.5: classification, work type and (with billing_manage_charges)
    agreement from the timer / manual time forms. Returns (classification,
    rate_type, agreement or None). Blank classification keeps the billable
    tick box deciding, as before."""
    from .billing import ticket_charges as tc
    cls = (request.POST.get('classification') or '').strip()
    if cls and cls not in tc.CLASSIFICATION_CODES:
        cls = ''
    work = (request.POST.get('work_type') or '').strip()
    if work not in dict(tc.WORK_TYPES):
        work = ''
    agreement = None
    raw = (request.POST.get('contract_id') or '').strip()
    if raw:
        if not tc.can_choose_agreement(request.user, ticket.organization):
            raise PermissionDenied(f"Your role does not include '{tc.CHOOSE_AGREEMENT}' for this customer.")
        ok = {c.pk: c for c in tc.agreements_for_ticket(ticket, on_date, role_code)}
        agreement = ok.get(int(raw)) if raw.isdigit() else None
        if agreement is None:
            raise PermissionDenied('That agreement does not cover this customer on this date.')
    return cls, work, agreement


def _choose_time_agreement(request, entry, agreement):
    if agreement is None:
        return
    from .billing import ledger as _ledger
    try:
        _ledger.choose_agreement(entry, agreement, actor=request.user)
    except _ledger.LedgerError as exc:
        messages.warning(request, str(exc))


def _wants_json(request):
    """Inline timer (113.9): fetch() asks for JSON; the plain form POST keeps
    its redirect."""
    return 'application/json' in (request.headers.get('Accept') or '')


def _timer_done(request, ticket, entry, message):
    if _wants_json(request):
        entry = entry or TicketTimeEntry.objects.filter(
            ticket=ticket, user=request.user, ended_at__isnull=True).first()
        return JsonResponse(_timer_payload(ticket, entry, message))
    messages.info(request, message)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


def _timer_payload(ticket, entry, message=''):
    """Server truth for the inline timer control."""
    data = {'ok': True, 'ticket': ticket.ticket_number, 'running': bool(entry), 'message': message}
    if entry is not None:
        data.update(
            started_at=entry.started_at.isoformat(),
            elapsed_seconds=max(0, int((timezone.now() - entry.started_at).total_seconds())),
            is_billable=entry.is_billable)
    return data


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def timer_state(request, ticket_number):
    """Current user's running timer on this ticket, as JSON (refresh on focus)."""
    _staff_or_403(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    entry = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True).first()
    resp = JsonResponse(_timer_payload(ticket, entry))
    resp['Cache-Control'] = 'no-store'
    return resp


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def timer_start(request, ticket_number):
    """Start a running timer for the current user on this ticket. Idempotent
    — if a running timer already exists, it's returned unchanged."""
    # Time is technician working data (customers never see it on the
    # ticket); a customer user must not log billable time on their tickets.
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    existing = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True,
    ).first()
    if existing:
        if _wants_json(request):
            return JsonResponse(_timer_payload(ticket, existing, 'Timer already running.'))
        messages.info(request, 'Timer already running.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    is_billable = (request.POST.get('is_billable') or '').lower() in ('1', 'true', 'on', 'yes')
    role_code = (request.POST.get('role_code') or '').strip()[:40]
    classification, work_type, agreement = _time_form_billing(request, ticket, role_code=role_code)
    # 21.1: a start queued offline carries when it happened; 21.6: an
    # opted-in location fix (psa/field_mode.py).
    from . import field_mode
    if field_mode.already_synced(request) is not None:
        return _timer_done(request, ticket, None, 'Timer start already synced.')
    refusal = field_mode.replay_refusal(request)
    if refusal is not None:
        return refusal
    entry = TicketTimeEntry.objects.create(
        ticket=ticket, user=request.user,
        started_at=field_mode.occurred_at(request) or timezone.now(), is_billable=is_billable,
        role_code=role_code, classification=classification, rate_type=work_type,
    )
    field_mode.apply_timer_geo(request, entry, 'start')
    field_mode.record_receipt(request, 'timer_start', entry)
    _choose_time_agreement(request, entry, agreement)
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'timer started on {ticket.ticket_number}',
        description=f'Started timer on {ticket.ticket_number} (billable={is_billable})',
        ip_address=_client_ip(request), path=request.path,
    )
    if _wants_json(request):
        return JsonResponse(_timer_payload(ticket, entry, 'Timer started.'))
    messages.success(request, 'Timer started.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def timer_stop(request, ticket_number):
    """Stop the user's running timer on this ticket and finalise duration."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    entry = TicketTimeEntry.objects.filter(
        ticket=ticket, user=request.user, ended_at__isnull=True,
    ).first()
    if entry is None:
        if _wants_json(request):
            return JsonResponse(_timer_payload(ticket, None, 'No running timer to stop.'))
        messages.info(request, 'No running timer to stop.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    from . import field_mode
    refusal = field_mode.replay_refusal(request)
    if refusal is not None:
        return refusal
    entry.ended_at = field_mode.occurred_at(request, floor=entry.started_at) or timezone.now()
    entry.notes = (request.POST.get('notes') or entry.notes or '').strip()[:2000]
    entry.save()  # save() computes duration_minutes
    field_mode.apply_timer_geo(request, entry, 'stop')
    field_mode.record_receipt(request, 'timer_stop', entry)
    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'timer stopped on {ticket.ticket_number}',
        description=f'Stopped timer on {ticket.ticket_number} ({entry.duration_minutes}m, billable={entry.is_billable})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'minutes': entry.duration_minutes, 'billable': entry.is_billable},
    )
    if _wants_json(request):
        out = _timer_payload(ticket, None, f'Timer stopped, {entry.duration_minutes} minutes logged.')
        out['minutes'] = entry.duration_minutes
        return JsonResponse(out)
    messages.success(request, f'Timer stopped — {entry.duration_minutes}m logged.')
    # My Work posts here too and wants to land back on itself.
    from django.utils.http import url_has_allowed_host_and_scheme
    next_url = request.POST.get('next') or ''
    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_manual(request, ticket_number):
    """Add a manual time entry (e.g. for offline work). POST: minutes, is_billable, notes."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    try:
        minutes = int(request.POST.get('minutes') or 0)
    except ValueError:
        minutes = 0
    if minutes <= 0 or minutes > 24 * 60:
        if _wants_json(request):  # split workspace (113.20): the draft stays in the form
            return JsonResponse({'ok': False, 'message': 'Minutes must be between 1 and 1440.'}, status=400)
        messages.error(request, 'Minutes must be between 1 and 1440.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
    is_billable = (request.POST.get('is_billable') or '').lower() in ('1', 'true', 'on', 'yes')
    notes = (request.POST.get('notes') or '').strip()[:2000]
    role_code = (request.POST.get('role_code') or '').strip()[:40]
    classification, work_type, agreement = _time_form_billing(request, ticket, role_code=role_code)
    now = timezone.now()
    entry = TicketTimeEntry.objects.create(
        ticket=ticket, user=request.user,
        started_at=now - timezone.timedelta(minutes=minutes),
        ended_at=now, duration_minutes=minutes,
        is_billable=is_billable, notes=notes, role_code=role_code,
        classification=classification, rate_type=work_type,
    )
    _choose_time_agreement(request, entry, agreement)
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'manual time entry on {ticket.ticket_number}',
        description=f'Logged {minutes}m on {ticket.ticket_number} (billable={is_billable})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'minutes': minutes, 'billable': is_billable},
    )
    if _wants_json(request):
        return JsonResponse({'ok': True, 'message': f'Logged {minutes}m.', 'entry': entry.pk})
    messages.success(request, f'Logged {minutes}m.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


# Service catalog ---------------------------------------------------------

@login_required
@require_psa_enabled
def service_catalog(request):
    """Browse-the-catalog grid. Click a tile → /psa/new/?from_catalog=<slug>."""
    is_admin = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    qs = ServiceCatalogItem.objects.select_related(
        'default_priority', 'default_queue', 'default_type',
    ).order_by('sort_order', 'name')
    if not is_admin:
        qs = qs.filter(is_active=True)
    reach = _catalog_reach(request) if is_admin else None
    if reach is not None:
        # 117.4: customers' own copies only for customers in reach.
        qs = qs.filter(models.Q(organization__isnull=True) | models.Q(organization_id__in=reach))
    qs = qs.exclude(lifecycle=ServiceCatalogItem.LIFECYCLE_ARCHIVED)
    view_mode = request.GET.get('view', 'tile')
    if view_mode not in ('tile', 'list'):
        view_mode = 'tile'
    return render(request, 'psa/service_catalog.html', {
        'items': qs,
        'is_catalog_admin': is_admin,
        'view_mode': view_mode,
    })


def _catalog_admin_or_404(request):
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        raise Http404()


def _catalog_reach(request):
    """117.4: the catalog itself (MSP-wide request types) is install-wide MSP
    configuration every technician shares by design; a customer's own copy,
    and a customer's approvers, are that customer's. MSP staff reach those of
    the customers they may select (accounts.permission_utils.
    navigable_org_ids; None = every customer)."""
    if request.user.is_superuser:
        return None
    from accounts.permission_utils import navigable_org_ids
    return navigable_org_ids(request.user)


def _catalog_item_or_404(request, pk):
    """A catalog item the catalog list shows this user (117.4)."""
    item = get_object_or_404(ServiceCatalogItem, pk=pk)
    reach = _catalog_reach(request)
    if item.organization_id is not None and reach is not None and item.organization_id not in reach:
        raise Http404()
    return item


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_form(request, pk=None):
    """Create or edit a ServiceCatalogItem. Staff/superuser only.

    Phase 6.3 governance: when editing an item flagged
    `requires_approval=True`, route the editor through the propose-change
    form unless they also have `catalog_approve_change` (in which case
    they can publish straight away).
    """
    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk) if pk else None

    if item is not None and item.requires_approval:
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'catalog_approve_change'):
            return redirect('psa:catalog_propose_change', pk=item.pk)

    queues = Queue.objects.filter(is_active=True).order_by('name')
    priorities = TicketPriority.objects.all().order_by('sort_order', 'code')
    types = TicketType.objects.filter(is_active=True).order_by('name')

    if request.method == 'POST':
        if request.POST.get('delete') == '1' and item is not None:
            name = item.name
            pk_ = item.pk
            item.delete()
            AuditLog.log(
                user=request.user, action='delete',
                object_type='psa.ServiceCatalogItem', object_id=pk_,
                object_repr=name,
                description=f'Deleted service catalog item "{name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Deleted "{name}".')
            return redirect('psa:service_catalog')

        from django.utils.text import slugify
        import json as _json

        name = (request.POST.get('name') or '').strip()
        description = (request.POST.get('description') or '').strip()
        subject_tpl = (request.POST.get('default_subject') or '').strip()
        body_tpl = (request.POST.get('default_body') or '').strip()
        icon = (request.POST.get('icon') or '').strip()[:80]
        is_active = request.POST.get('is_active') == 'on'
        sort_order = int(request.POST.get('sort_order') or 0)
        fields_raw = (request.POST.get('fields_json') or '[]').strip()

        if not name:
            messages.error(request, 'Name is required.')
            return redirect_to_current_path(request)
        from .request_forms import name_taken
        if name_taken(name, getattr(item, 'organization', None),
                      exclude_pk=getattr(item, 'pk', None)):
            messages.error(request, f'Another catalog item is already called "{name}".')
            return redirect_to_current_path(request)

        # Guided service requests: the editor posts the form builder's
        # schema + portal/routing settings. Older posts (no marker) keep
        # the legacy fields_json path below.
        from . import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item)
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)

        if guided:
            fields = guided['fields_json']
        else:
            try:
                fields = _json.loads(fields_raw) if fields_raw else []
            except Exception as e:
                messages.error(request, f'Fields JSON is not valid: {e}')
                return redirect_to_current_path(request)
            if not isinstance(fields, list) or any(
                not isinstance(f, dict) or 'key' not in f or 'label' not in f for f in fields
            ):
                messages.error(request, 'Fields JSON must be a list of objects with at least "key" and "label".')
                return redirect_to_current_path(request)
            for f in fields:
                allowed_types = {'text', 'email', 'date', 'number', 'textarea', 'select', 'checkbox'}
                if f.get('type', 'text') not in allowed_types:
                    messages.error(request, f'Invalid field type: {f.get("type")!r}. Allowed: {sorted(allowed_types)}')
                    return redirect_to_current_path(request)

        try:
            queue = queues.filter(pk=request.POST.get('default_queue') or 0).first()
            priority = priorities.filter(pk=request.POST.get('default_priority') or 0).first()
            ttype = types.filter(pk=request.POST.get('default_type') or 0).first()
        except Exception:
            queue = priority = ttype = None

        if item is None:
            slug = slugify(name)
            # ensure unique
            base = slug
            n = 1
            while ServiceCatalogItem.objects.filter(slug=slug).exists():
                n += 1
                slug = f'{base}-{n}'
            item = ServiceCatalogItem(slug=slug)
        item.name = name
        item.description = description
        item.default_subject = subject_tpl
        item.default_body = body_tpl
        item.icon = icon
        item.is_active = is_active
        item.sort_order = sort_order
        item.fields_json = fields
        item.default_queue = queue
        item.default_priority = priority
        item.default_type = ttype
        if guided:
            catalog_editor.apply_values(item, guided)
        else:
            from .service_requests import schema_from_legacy
            item.form_schema = schema_from_legacy(fields)
        # Governance toggle (Phase 6.3 — v3.17.165)
        item.requires_approval = request.POST.get('requires_approval') == 'on'
        # Direct save by an admin counts as a publish.
        item.last_published_at = timezone.now()
        item.last_published_by = request.user
        item.save()
        if guided:
            catalog_editor.apply_m2m(item, guided)

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            object_type='psa.ServiceCatalogItem', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} service catalog item "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'field_count': len(fields)},
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:service_catalog')

    import json as _json
    from . import catalog_editor
    return render(request, 'psa/service_catalog_form.html', {
        'item': item,
        'queues': queues,
        'priorities': priorities,
        'types': types,
        'fields_json_pretty': _json.dumps(item.fields_json if item else [], indent=2),
        **catalog_editor.editor_context(item),
    })


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_approvers(request, pk):
    """Named approvers for one request type, per customer. Staff only.

    For each customer the item is offered to, staff pick which of that
    customer's people approve the request in the portal (any one of them).
    No names = the customer's org admins approve, as before. Only active
    customer members of that customer can be named; people who have since
    left are listed as ignored and dropped on the next save.
    """
    from . import catalog_editor
    from .models import ServiceRequestApprover
    from .service_requests import eligible_approver_memberships, named_approver_rows

    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk)
    reach = _catalog_reach(request)
    # 117.4: approvers only at customers in the technician's reach.
    orgs = [o for o in catalog_editor.organization_choices() if item.is_available_to(o)
            and (reach is None or o.pk in reach)]
    org_by_id = {o.pk: o for o in orgs}

    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    if request.method == 'POST':
        if item.requires_approval:
            from accounts.permission_utils import user_has_perm
            if not user_has_perm(request.user, 'catalog_approve_change'):
                messages.error(request, 'This item has change governance on; only people '
                                        'who can approve catalog changes can set its approvers.')
                return redirect('psa:service_catalog_approvers', pk=item.pk)
        org = org_by_id.get(_int(request.POST.get('organization_id')))
        if org is None:
            messages.error(request, 'Pick a customer this item is offered to.')
            return redirect('psa:service_catalog_approvers', pk=item.pk)
        eligible = set(eligible_approver_memberships(org).values_list('user_id', flat=True))
        posted = {_int(v) for v in request.POST.getlist('approver_user_ids')}
        if None in posted or not posted <= eligible:
            messages.error(request, f'Approvers must be active people at {org.name}. '
                                    f'Nothing was changed.')
            return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")
        before = set(ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).values_list('user_id', flat=True))
        ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).exclude(user_id__in=posted).delete()
        for uid in sorted(posted - before):
            ServiceRequestApprover.objects.create(
                catalog_item=item, organization=org, user_id=uid, added_by=request.user)
        added, removed = sorted(posted - before), sorted(before - posted)
        if added or removed:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.ServiceCatalogItem', object_id=item.pk,
                object_repr=item.name,
                description=(f'Named approvers for "{item.name}" at {org.name}: '
                             f'{len(posted)} now (added {len(added)}, removed {len(removed)})'),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'approver_user_ids': sorted(posted),
                            'added_user_ids': added, 'removed_user_ids': removed},
            )
        if posted:
            messages.success(request, f'Saved {len(posted)} approver(s) for {org.name}.')
        else:
            messages.success(request, f'{org.name} now uses its org admins as approvers.')
        return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")

    summary = []
    for o in orgs:
        current, departed = named_approver_rows(item, o)
        summary.append({'org': o, 'current': current, 'departed': departed})
    selected = org_by_id.get(_int(request.GET.get('org')))
    members, departed, chosen_ids = [], [], set()
    if selected is not None:
        members = list(eligible_approver_memberships(selected))
        current, departed = named_approver_rows(item, selected)
        chosen_ids = {u.pk for u in current}
    return render(request, 'psa/service_catalog_approvers.html', {
        'item': item,
        'summary': summary,
        'selected': selected,
        'members': members,
        'departed': departed,
        'chosen_ids': chosen_ids,
    })


# ---------------------------------------------------------------------------
# Phase 3 — Projects, Recurring Tickets, KB linking, Approvals
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def project_list(request):
    """Tenant-scoped list of PSA projects with status filter."""
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {'planning', 'active', 'on_hold', 'completed', 'cancelled'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/project_list.html', {
        'projects': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def project_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, Project.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admin-only Owner picker. Show eligible techs for
        # whichever org is currently picked (falls back to current org or
        # the project's saved org).
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/project_form.html', {
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': Project.STATUS_CHOICES,
            'selected_client_org_id': scope_org_id,
            'can_assign': can_assign,
            'eligible_assignees': eligible_assignees,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this project.')
            return _render()

        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Name is required.')
            return _render(selected_org_id=item_org.pk)
        if item is None:
            item = Project(organization=item_org, name=name)
        else:
            item.organization = item_org
            item.name = name
        item.description = (request.POST.get('description') or '').strip()
        item.status = request.POST.get('status') or 'planning'
        item.start_date = request.POST.get('start_date') or None
        item.due_date = request.POST.get('due_date') or None
        item.is_billable = request.POST.get('is_billable') == 'on'
        try:
            item.estimated_hours = request.POST.get('estimated_hours') or None
        except (TypeError, ValueError):
            item.estimated_hours = None
        # Phase 35.2 (v3.17.549) — budget. Blank clears the budget; 0 is a
        # real (if unusual) budget and is kept, so `.strip()` decides rather
        # than falsiness.
        for field in ('budget_hours', 'budget_amount'):
            raw = (request.POST.get(field) or '').strip()
            try:
                setattr(item, field, raw if raw else None)
            except (TypeError, ValueError):
                setattr(item, field, None)
        # Phase 35.6 (v3.17.555) — billing type and fixed fee.
        billing_type = request.POST.get('billing_type')
        if billing_type in dict(Project.BILLING_TYPES):
            item.billing_type = billing_type
        fee_raw = (request.POST.get('fixed_fee_amount') or '').strip()
        try:
            item.fixed_fee_amount = fee_raw if fee_raw else None
        except (TypeError, ValueError):
            item.fixed_fee_amount = None
        warn_raw = (request.POST.get('budget_warn_at_percent') or '').strip()
        try:
            item.budget_warn_at_percent = max(1, min(int(warn_raw), 100)) if warn_raw else 80
        except (TypeError, ValueError):
            item.budget_warn_at_percent = 80
        client_org_id = request.POST.get('client_org') or ''
        if client_org_id:
            item.client_org = _customer_orgs(request).filter(pk=client_org_id).first()
        else:
            item.client_org = None
        # v3.17.129 — admins can choose an owner; otherwise default to creator.
        owner_id = (request.POST.get('owner_id') or '').strip()
        if owner_id and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            try:
                cand = User.objects.get(pk=int(owner_id), is_active=True)
                eligible_ids = set(_eligible_assignees(item_org).values_list('id', flat=True))
                if cand.id in eligible_ids:
                    item.owner = cand
            except (User.DoesNotExist, ValueError, TypeError):
                pass
        if not item.owner_id:
            item.owner = request.user
        item.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Project', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} PSA project "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:project_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def project_detail(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    tickets = item.tickets.select_related('status', 'priority').order_by('-created_at')[:100]
    tasks = item.tasks.select_related('assigned_to').order_by('sort_order', 'created_at')
    from .models import ProjectTask
    # v3.17.129 — surface assignee picker on tasks for admins of the
    # project's org.
    can_assign = _can_assign(request, item.organization)
    eligible_assignees = _eligible_assignees(item.organization).select_related('profile') if can_assign else []
    # Phase 35.1 (v3.17.548) — templates available to apply to this project.
    from .models import ProjectTemplate
    templates = ProjectTemplate.objects.filter(
        organization=item.organization, is_active=True).order_by('name')
    return render(request, 'psa/project_detail.html', {
        'item': item,
        'tickets': tickets,
        'tasks': tasks,
        'task_status_choices': ProjectTask.STATUS_CHOICES,
        'can_assign': can_assign,
        'eligible_assignees': eligible_assignees,
        'project_templates': templates,
        # Phase 35.2 (v3.17.549) — budget vs actuals.
        'budget': item.budget_summary(),
        # Phase 35.3 (v3.17.553) — revenue, cost and margin: provider cost
        # data, so MSP staff whose role includes view_profitability for
        # this customer only — never a customer user.
        'profit': item.profitability() if _may_see_margin(request, item.organization_id) else None,
        # Phase 35.6 (v3.17.555) — what is waiting to be billed.
        'billable': item.billable_summary(),
        'billing_types': Project.BILLING_TYPES,
    })


@login_required
@require_psa_enabled
def recurring_list(request):
    """Tenant-scoped list of recurring ticket schedules."""
    org = get_request_organization(request)
    qs = RecurringTicketSchedule.objects.select_related('queue', 'priority', 'ticket_type', 'assigned_to')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/recurring_list.html', {
        'schedules': qs.order_by('next_run_at')[:200],
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def recurring_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, RecurringTicketSchedule.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    queues = Queue.objects.filter(is_active=True)
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.all()
    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admins can pre-pick a default assignee for the schedule.
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/recurring_form.html', {
            'item': item,
            'queues': queues, 'priorities': priorities, 'types': types,
            'frequency_choices': RecurringTicketSchedule.FREQUENCY_CHOICES,
            'client_orgs': client_orgs,
            'selected_client_org_id': scope_org_id,
            'can_assign': can_assign,
            'eligible_assignees': eligible_assignees,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this schedule.')
            return _render()

        name = (request.POST.get('name') or '').strip()
        subject = (request.POST.get('template_subject') or '').strip()
        if not name or not subject:
            messages.error(request, 'Name and template subject are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            queue = queues.get(pk=request.POST.get('queue'))
            priority = priorities.get(pk=request.POST.get('priority'))
            ticket_type = types.get(pk=request.POST.get('ticket_type'))
        except (Queue.DoesNotExist, TicketPriority.DoesNotExist,
                TicketType.DoesNotExist, ValueError):
            messages.error(request, 'Pick a valid queue / priority / type.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = RecurringTicketSchedule(
                organization=item_org,
                queue=queue, priority=priority, ticket_type=ticket_type,
                next_run_at=timezone.now(),
                created_by=request.user,
            )
        else:
            item.organization = item_org
            item.queue = queue
            item.priority = priority
            item.ticket_type = ticket_type
        item.name = name
        item.template_subject = subject
        item.template_body = (request.POST.get('template_body') or '').strip()
        item.frequency = request.POST.get('frequency') or 'monthly'
        try:
            item.interval = max(1, int(request.POST.get('interval') or 1))
        except ValueError:
            item.interval = 1
        item.is_active = request.POST.get('is_active') == 'on'

        first_run = request.POST.get('next_run_at')
        if first_run:
            try:
                from django.utils.dateparse import parse_datetime
                parsed = parse_datetime(first_run)
                if parsed:
                    item.next_run_at = parsed
            except (TypeError, ValueError):
                pass

        client_org_id = request.POST.get('client_org') or ''
        if client_org_id:
            item.client_org = _customer_orgs(request).filter(pk=client_org_id).first()
        else:
            item.client_org = None

        # v3.17.129 — admins can set the default assignee for generated tickets.
        if 'assigned_to' in request.POST and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            posted = (request.POST.get('assigned_to') or '').strip()
            if posted in ('', '0', 'unassigned'):
                item.assigned_to = None
            else:
                try:
                    cand = User.objects.get(pk=int(posted), is_active=True)
                    eligible_ids = set(
                        _eligible_assignees(item_org).values_list('id', flat=True)
                    )
                    if cand.id in eligible_ids:
                        item.assigned_to = cand
                except (User.DoesNotExist, ValueError, TypeError):
                    pass

        item.save()
        messages.success(request, f'Saved schedule "{item.name}".')
        return redirect('psa:recurring_list')

    return _render()


def _check_kb_perm(user, perm_name):
    """Global KB permission check.

    The global KB belongs to the MSP and is shared by every customer, so
    only MSP staff hold these permissions. Superusers always pass; other
    MSP staff (User Type Staff) need the flag on their global role or a
    membership; the Django admin-site flag alone passes nothing (117.44). Before v3.17.625, customer users passed whenever a
    membership role granted the flag, and customer Owner, Admin and Editor
    roles grant kb_edit_articles and kb_move_articles by default.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    from accounts.permission_utils import user_has_perm
    return user_has_perm(user, perm_name)


def _flatten_categories(cats_by_parent, parent_id=None, depth=0):
    """Walk a parent_id→children dict, yielding (cat, depth) in tree order."""
    for c in cats_by_parent.get(parent_id, []):
        yield c, depth
        yield from _flatten_categories(cats_by_parent, c.id, depth + 1)


@login_required
@require_psa_enabled
def kb_browse(request):
    """KB browser — wraps docs.Document filtered to global KB articles.
    Shows a category tree sidebar; ?category=<slug> filters to that
    category and all its descendants.
    """
    from django.core.exceptions import PermissionDenied
    from docs.models import Document, DocumentCategory
    from psa.visibility import is_msp_staff

    # The global KB is staff-only, as on the Docs side (global_kb_list).
    # Before v3.17.625 any signed-in user could list and search it here,
    # drafts included.
    if not is_msp_staff(request.user):
        raise PermissionDenied('The knowledge base is available to MSP staff only.')
    can_edit_kb = _check_kb_perm(request.user, 'kb_edit_articles')

    # Global categories tree (parent first, then children)
    cats_qs = DocumentCategory.objects.filter(
        organization__isnull=True
    ).order_by('order', 'name')
    cats = list(cats_qs)
    # Build a parent_id → [children] map for cheap recursive rendering
    cats_by_parent = {}
    for c in cats:
        cats_by_parent.setdefault(c.parent_id, []).append(c)
    roots = cats_by_parent.get(None, [])

    # Resolve ?category=<slug> selection
    cat_slug = (request.GET.get('category') or '').strip()
    selected_cat = None
    selected_breadcrumb = []
    descendant_ids = []
    if cat_slug:
        selected_cat = next((c for c in cats if c.slug == cat_slug), None)
        if selected_cat:
            # Walk up the tree to build breadcrumbs
            walk = selected_cat
            while walk:
                selected_breadcrumb.insert(0, walk)
                walk = walk.parent if walk.parent_id else None
            # Walk down to gather all descendant IDs (inclusive)
            stack = [selected_cat.id]
            descendant_ids = [selected_cat.id]
            while stack:
                pid = stack.pop()
                for child in cats_by_parent.get(pid, []):
                    descendant_ids.append(child.id)
                    stack.append(child.id)

    # Articles
    qs = Document.objects.filter(is_global=True, is_archived=False)
    if not can_edit_kb:
        # Drafts and articles pending review are for the people who edit them.
        qs = qs.filter(is_published=True, is_draft=False)
    if descendant_ids:
        qs = qs.filter(category_id__in=descendant_ids)

    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(models.Q(title__icontains=q) | models.Q(body__icontains=q))

    articles = qs.select_related('category', 'created_by').prefetch_related(
        'shared_with', 'shared_with_groups').order_by('-updated_at')[:100]

    # Permission flags — drive button visibility in the template.
    can_move_kb = _check_kb_perm(request.user, 'kb_move_articles')
    # v3.17.711: who sees an article is a publishing decision.
    can_share_kb = can_edit_kb and _check_kb_perm(request.user, 'kb_publish_articles')
    from core.models import Organization
    from docs.models import CustomerGroup
    can_manage_categories = _check_kb_perm(request.user, 'kb_manage_categories')

    # Pre-built flat category list for the "Move to →" dropdown.
    flat_cats = list(_flatten_categories(cats_by_parent))

    return render(request, 'psa/kb_browse.html', {
        'articles': articles,
        'query': q,
        'category_roots': roots,
        'cats_by_parent': cats_by_parent,
        'selected_cat': selected_cat,
        'selected_breadcrumb': selected_breadcrumb,
        'all_categories_count': cats_qs.count(),
        'can_edit_kb': can_edit_kb,
        'can_move_kb': can_move_kb,
        'can_share_kb': can_share_kb,
        'can_bulk_kb': can_move_kb or can_share_kb,
        'share_orgs': Organization.objects.filter(is_active=True).order_by('name') if can_share_kb else [],
        'share_groups': CustomerGroup.objects.order_by('name') if can_share_kb else [],
        'can_manage_categories': can_manage_categories,
        'flat_categories': flat_cats,
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def kb_move_articles(request):
    """Bulk-move KB articles between categories.

    POST body:
      article_ids[] -- list of Document IDs (must be is_global=True)
      target_category_id -- DocumentCategory.id, or empty/'' for "uncategorized"

    Permission: kb_move_articles (cross-org check via _check_kb_perm).
    """
    from django.core.exceptions import PermissionDenied
    from docs.models import Document, DocumentCategory

    if not _check_kb_perm(request.user, 'kb_move_articles'):
        raise PermissionDenied("You don't have permission to move KB articles.")

    raw_ids = request.POST.getlist('article_ids') or request.POST.getlist('article_ids[]')
    try:
        article_ids = [int(x) for x in raw_ids if str(x).strip()]
    except (TypeError, ValueError):
        article_ids = []

    if not article_ids:
        messages.error(request, 'Select at least one article to move.')
        return redirect(safe_referer(request, reverse('psa:kb_browse')))

    target_raw = (request.POST.get('target_category_id') or '').strip()
    target_id = None
    target_cat = None
    if target_raw:
        try:
            target_id = int(target_raw)
        except (TypeError, ValueError):
            target_id = None
        if target_id is not None:
            target_cat = DocumentCategory.objects.filter(
                pk=target_id, organization__isnull=True
            ).first()
            if not target_cat:
                messages.error(request, 'Invalid target category.')
                return redirect(safe_referer(request, reverse('psa:kb_browse')))

    # Single-query update across all selected global KB articles.
    qs = Document.objects.filter(pk__in=article_ids, is_global=True)
    n = qs.update(category=target_cat)

    AuditLog.log(
        user=request.user,
        action='update',
        organization=None,
        object_type='docs.Document',
        object_id=None,
        object_repr=f'KB bulk move ({n} article{"s" if n != 1 else ""})',
        description=(
            f'Moved {n} KB article(s) to '
            f'{target_cat.name if target_cat else "Uncategorized"} '
            f'(ids={article_ids})'
        ),
        ip_address=_client_ip(request),
        path=request.path,
    )

    if n:
        target_label = target_cat.name if target_cat else 'Uncategorized'
        messages.success(
            request,
            f'Moved {n} article{"s" if n != 1 else ""} to "{target_label}".'
        )
    else:
        messages.warning(request, 'No matching KB articles to move.')

    # Preserve the user's current category filter on redirect.
    return redirect(safe_post_next(request, reverse('psa:kb_browse')))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_link(request, ticket_number):
    """Link a docs.Document KB article to a ticket."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from docs.models import Document
    org = get_request_organization(request)
    # 117.49: the tickets the user can see (grant and record scope), not
    # every ticket when no customer is selected.
    qs = _scoped_ticket_qs(request)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')

    article_id = request.POST.get('article_id')
    if not article_id:
        messages.error(request, 'Pick an article.')
        return redirect('psa:ticket_detail', ticket_number=ticket_number)

    article = get_object_or_404(Document, pk=article_id, is_global=True)
    link, created = TicketKBLink.objects.get_or_create(
        ticket=ticket, article=article,
        defaults={'linked_by': request.user, 'note': request.POST.get('note', '')[:300]},
    )
    if created:
        messages.success(request, f'Linked KB: {article.title}')
        AuditLog.log(
            user=request.user, action='update',
            organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Linked KB article "{article.title}" to {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
    else:
        messages.info(request, f'Already linked to "{article.title}".')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_unlink(request, ticket_number, link_pk):
    _staff_or_403(request)  # technician operation; customers use the portal
    org = get_request_organization(request)
    qs = TicketKBLink.objects.select_related('ticket', 'article').filter(
        ticket__in=_scoped_ticket_qs(request))  # 117.49: grant and record scope
    if org is not None:
        qs = qs.filter(ticket__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    link = get_object_or_404(qs, pk=link_pk, ticket__ticket_number=ticket_number)
    _require_ticket_perm(request, link.ticket, 'tickets_edit')
    title = link.article.title
    link.delete()
    messages.success(request, f'Unlinked "{title}".')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)


def _require_approvals_staff(request):
    """The internal Approvals pages are for MSP staff. Customer users decide
    their own sign-offs in the portal (Approvals there)."""
    from django.core.exceptions import PermissionDenied
    if not is_msp_staff(request.user):
        raise PermissionDenied('Approvals are for MSP staff.')


@login_required
@require_psa_enabled
def approval_list(request):
    """Tenant-scoped list of PSA approvals (pending first)."""
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.select_related('requested_by', 'decided_by', 'related_ticket')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):  # else branch scopes staff
        qs = qs.none()
    else:
        qs = scope_staff_approvals(qs, request.user)
    status = request.GET.get('status', 'pending')
    if status in {'pending', 'approved', 'denied', 'cancelled'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/approval_list.html', {
        'approvals': qs.order_by('-requested_at')[:200],
        'status_filter': status,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def approval_decide(request, pk):
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    else:
        qs = scope_staff_approvals(qs, request.user)
    approval = get_object_or_404(qs, pk=pk)
    if approval.status != 'pending':
        messages.error(request, 'This approval has already been decided.')
        return redirect('psa:approval_list')
    if approval.is_client_approval:
        # A customer sign-off means the customer agreed; staff can't give it
        # on their behalf.
        messages.error(request, 'This is a customer sign-off. The customer '
                                'approves or denies it in the portal.')
        return redirect('psa:approval_list')

    decision = request.POST.get('decision')
    comment = (request.POST.get('comment') or '').strip()
    if decision not in {'approve', 'deny'}:
        messages.error(request, 'Pick approve or deny.')
        return redirect('psa:approval_list')
    if approval.object_type == 'customer360.DocumentationProposal':
        # 116.24: the proposal's own reviewer rule (the record's edit
        # permission, no self-approval) applies here too, and the proposal
        # records the decision.
        from customer360.doc_proposals import decide_from_approval
        try:
            decide_from_approval(request, approval, decision == 'approve', comment)
        except (ValueError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return redirect('psa:approval_list')
        messages.success(request, f'{decision.title()}d.')
        return redirect('psa:approval_list')
    if approval.object_type == 'customer360.PendingChange':
        # 116.29: a requested change to a verified critical record; the
        # customer's approver permission applies and approving applies it.
        from customer360.change_requests import decide_from_approval as c360_change_decide
        try:
            c360_change_decide(request, approval, decision == 'approve', comment)
        except (ValueError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return redirect('psa:approval_list')
        messages.success(request, f'{decision.title()}d.')
        return redirect('psa:approval_list')
    if (decision == 'approve' and approval.requested_by_id == request.user.pk
            and not request.user.is_superuser):
        # An approval is a second person's sign-off; approving your own
        # request (expense, quote, AI action...) would make it a formality.
        messages.error(request, 'You requested this approval, so someone else has to approve it.')
        return redirect('psa:approval_list')
    if approval.kind == 'action':
        # AI actions: the AI approval capability for that customer.
        _require_org_perm(request, approval.organization_id, 'psa_ai_approve_action')
    if approval.kind == 'quote':
        # 64.8: a quote's approval chain signs off its pricing (discounts and
        # exceptions): quotes_approve_discount for that customer.
        _require_org_perm(request, approval.organization_id, 'quotes_approve_discount')

    try:
        approval.decide(user=request.user, approved=(decision == 'approve'), comment=comment)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('psa:approval_list')
    # Phase 20 v6 (v3.17.274): the model's decide() now writes the
    # AuditLog row; the view just redirects.
    messages.success(request, f'{decision.title()}d.')
    return redirect('psa:approval_list')


@login_required
@require_psa_enabled
def approval_history(request, pk):
    """Phase 20 v6 (v3.17.274): per-approval audit trail viewer."""
    _require_approvals_staff(request)
    org = get_request_organization(request)
    qs = PSAApproval.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    else:
        qs = scope_staff_approvals(qs, request.user)
    approval = get_object_or_404(qs, pk=pk)
    return render(request, 'psa/approval_history.html', {
        'approval': approval,
        'history': approval.history(),
    })


# ---------------------------------------------------------------------------
# Phase 4 — Contracts + Email Ingestion
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def contract_list(request):
    """Tenant-scoped contract list."""
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/contract_list.html', {
        'contracts': qs.order_by('-start_date')[:200],
    })


# 75.5: contract form fields only MSP staff change.
_CONTRACT_COMMERCIAL_KEYS = ('total_hours', 'hourly_rate', 'overage_rate', 'payment_terms_days',
                             'bill_bundle_items', 'bundle_items_json')


# 117.42: MSP staff change a billing contract with billing_send_invoices (the
# permission a contract created from a quote needs, quote_contract) or, as
# before, one of the generic create permissions - at the contract's customer,
# not only at the customer selected when the form opened.
_CONTRACT_FORM_PERMS = ('billing_send_invoices', *WRITE_PERMS)


def _require_contract_writer(request, *orgs):
    """403 unless MSP staff hold one of _CONTRACT_FORM_PERMS at every
    customer in `orgs`. Customer users keep their rule (a writing membership,
    customers limited to their own by _customer_orgs)."""
    if request.user.is_superuser or not _is_msp_staff(request):
        return
    for org in orgs:
        if org is not None and not any(_org_perm(request, org, p) for p in _CONTRACT_FORM_PERMS):
            raise PermissionDenied("Your role does not include 'billing_send_invoices' for this customer.")


@login_required
@require_form_write(*_CONTRACT_FORM_PERMS)  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def contract_form(request, pk=None):
    from core.models import Organization
    from .contract_terms import TERM_TYPES
    if pk:
        item = get_object_or_404(_for_customer(request, Contract.objects.all()), pk=pk)
        _require_contract_writer(request, item.organization_id, item.client_org_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # SLA overrides are rendered into the inputs server-side: filling them
        # from a script meant a save with that script not run cleared them.
        matrix = (item.sla_matrix if item else None) or {}
        priorities = list(TicketPriority.objects.all().order_by('sort_order'))
        # 93.1 / 93.5: the contract's calendar and per-priority coverage.
        from .models import ContractSLACoverage, SLACalendar
        coverage = ({c.priority_id: c.calendar_id for c in ContractSLACoverage.objects.filter(contract=item)}
                    if item and item.pk else {})
        for p in priorities:
            entry = matrix.get(p.code) if isinstance(matrix.get(p.code), dict) else {}
            p.override_response = entry.get('response_minutes')
            p.override_resolution = entry.get('resolution_minutes')
            p.coverage_calendar_id = coverage.get(p.pk)
        return render(request, 'psa/contract_form.html', {
            'sla_calendars': list(SLACalendar.objects.order_by('name')),
            'item': item,
            'is_msp_staff': _is_msp_staff(request),
            'client_orgs': client_orgs,
            'contract_types': Contract.CONTRACT_TYPES,
            'status_choices': Contract.STATUS_CHOICES,
            'term_types': TERM_TYPES,
            'esign': item.esign_status() if item and item.pk else None,
            'priorities': priorities,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this contract.')
            return _render()

        # On an edit, a POST that does not carry the name or client keeps
        # the saved ones; posting either blank is still refused.
        name = (request.POST.get('name', item.name if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not name or not client_org_id:
            messages.error(request, 'Name and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        _require_contract_writer(request, item_org.pk, client_org.pk)

        if item is None:
            item = Contract(organization=item_org, client_org=client_org, name=name,
                            created_by=request.user, start_date=timezone.localdate())
        else:
            item.organization = item_org
            item.client_org = client_org
            item.name = name
        # A field the POST does not carry keeps the saved value; only a
        # field posted blank is a clear (see psa/form_fields.py).
        from decimal import Decimal
        from .form_fields import PostedFields
        f = PostedFields(request.POST)
        item.contract_type = f.choice('contract_type', item.contract_type or 'block_hours',
                                      dict(Contract.CONTRACT_TYPES))
        item.status = f.choice('status', item.status or 'draft', dict(Contract.STATUS_CHOICES))
        item.start_date = f.date('start_date', item.start_date, blank=item.start_date)
        item.end_date = f.date('end_date', item.end_date, blank=None)
        # Term (psa.contract_terms). Anything but month-to-month is activated
        # and billed only after the customer's e-signature.
        from .contract_terms import normalize as _norm_term, term_errors as _term_errors
        term = f.choice('term_type', item.term_type or 'month_to_month', dict(TERM_TYPES))
        months = f.integer('term_months', item.term_months, blank=None, minimum=1)
        bad_term = _term_errors(term, months)
        if bad_term:
            for e in bad_term:
                messages.error(request, e)
            return _render(selected_org_id=item_org.pk)
        item.term_type, item.term_months = _norm_term(term, months)
        item.notice_period_days = f.integer('notice_period_days', item.notice_period_days, blank=None, minimum=0)
        if item.status == 'active' and (not item.pk or not Contract.objects.filter(pk=item.pk, status='active').exists()):
            esign = item.esign_status()
            if not esign['satisfied']:
                messages.error(request, f'Not activated: {esign["message"]}')
                item.status = (Contract.objects.filter(pk=item.pk).values_list('status', flat=True).first()
                               if item.pk else 'draft') or 'draft'
        elif item.status == 'active':
            esign = item.esign_status(for_billing=True)
            if not esign['satisfied']:
                messages.warning(request, f'Recurring billing of this contract is held: {esign["message"]}')
        # 75.5: hours, rates, payment terms and bundle billing are the MSP's
        # commercial terms; a customer user's edit keeps the saved values.
        is_staff = _is_msp_staff(request)
        if is_staff:
            item.total_hours = f.decimal('total_hours', item.total_hours, minimum=Decimal('0'))
            item.hourly_rate = f.decimal('hourly_rate', item.hourly_rate, minimum=Decimal('0'))
            item.overage_rate = f.decimal('overage_rate', item.overage_rate, minimum=Decimal('0'))
            item.payment_terms_days = f.integer('payment_terms_days', item.payment_terms_days, blank=None,
                                                minimum=0)
            item.bill_bundle_items = f.flag('bill_bundle_items', item.bill_bundle_items, 'contract_flags')
        elif any((request.POST.get(k) or '').strip() for k in _CONTRACT_COMMERCIAL_KEYS):
            messages.warning(request, 'Hours, rates, payment terms and bundled services are set by your '
                                      'service provider; those fields were not changed.')
        item.inclusions = f.text('inclusions', item.inclusions or '')
        item.exclusions = f.text('exclusions', item.exclusions or '')
        item.notes = f.text('notes', item.notes or '')

        # Phase 1 contract-engine fields (rollover, auto-renew, role gates).
        # rolled_over_minutes / rollover_expires_at / parent_contract are
        # intentionally NOT exposed here — they're set by the renewal cron.
        item.rollover_percent = f.decimal('rollover_percent', item.rollover_percent, minimum=Decimal('0'))
        item.rollover_expiry_days = f.integer('rollover_expiry_days', item.rollover_expiry_days, minimum=0)
        # Unticked checkboxes post nothing; `contract_flags` marks that the
        # form rendered them, so their absence means "off" only then.
        item.auto_renew = f.flag('auto_renew', item.auto_renew, 'contract_flags')
        item.proration_enabled = f.flag('proration_enabled', item.proration_enabled, 'contract_flags')
        item.bill_in_arrears = f.flag('bill_in_arrears', item.bill_in_arrears, 'contract_flags')
        item.auto_renew_period_months = f.integer('auto_renew_period_months', item.auto_renew_period_months,
                                                  blank=12, minimum=1) or 12
        # Phase 101: agreement precedence and prepaid-balance policy.
        item.billing_priority = f.integer('billing_priority', item.billing_priority, blank=0, minimum=0)
        item.allow_negative_balance = f.flag('allow_negative_balance', item.allow_negative_balance,
                                             'contract_flags')
        item.low_balance_threshold_hours = f.decimal('low_balance_threshold_hours',
                                                     item.low_balance_threshold_hours, blank=None,
                                                     minimum=Decimal('0'))
        item.billable_role_codes = f.csv_list('billable_role_codes', item.billable_role_codes or [])
        item.excluded_role_codes = f.csv_list('excluded_role_codes', item.excluded_role_codes or [])

        # SLA matrix — POST keys are sla_<code>_response and sla_<code>_resolution.
        # Blank = "use priority default" (drop the override); a key the POST
        # does not carry, or a value that is not a number, keeps the saved one.
        matrix = {code: dict(entry) for code, entry in (item.sla_matrix or {}).items()
                  if isinstance(entry, dict)}
        for p in TicketPriority.objects.all():
            entry = matrix.get(p.code, {})
            for kind in ('response', 'resolution'):
                key = f'{kind}_minutes'
                value = f.integer(f'sla_{p.code}_{kind}', entry.get(key), blank=None, minimum=0)
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
            if entry:
                matrix[p.code] = entry
            else:
                matrix.pop(p.code, None)
        item.sla_matrix = matrix
        # 93.1: the contract's working-hours calendar (MSP staff only; the
        # calendars are the MSP's set-up). A key the POST does not carry keeps
        # the saved value; blank clears it.
        coverage_posted = {}
        if is_staff:
            from .models import SLACalendar
            cal_ids = set(SLACalendar.objects.values_list('pk', flat=True))

            def _cal(raw):
                raw = (raw or '').strip()
                return int(raw) if raw.isdigit() and int(raw) in cal_ids else None
            if 'sla_calendar' in request.POST:
                item.sla_calendar_id = _cal(request.POST.get('sla_calendar'))
            for p in TicketPriority.objects.all():
                key = f'sla_{p.code}_calendar'
                if key in request.POST:
                    coverage_posted[p.pk] = _cal(request.POST.get(key))
        item.save()
        if coverage_posted:
            # 93.5: priority-specific coverage schedules.
            from .models import ContractSLACoverage
            for prio_id, cal_id in coverage_posted.items():
                if cal_id is None:
                    ContractSLACoverage.objects.filter(contract=item, priority_id=prio_id).delete()
                else:
                    ContractSLACoverage.objects.update_or_create(
                        contract=item, priority_id=prio_id, defaults={'calendar_id': cal_id})
        # Window, client and role gates all decide which time entries count
        # against the allowance, and any of them may have just changed.
        item.recompute_hours_used()

        # Bundle items — JSON payload from the dynamic editor on the form.
        # Reconcile by pk: update existing rows, create new ones, delete
        # those no longer in the submitted list.
        import json

        # A submission that carries no `bundle_items_json` at all is not the
        # same as one carrying an empty list. The empty list means the user
        # cleared every row and the reconciliation below should delete them;
        # a missing field means the editor never ran — which is exactly what
        # issue #147 was, and it made saving a contract for any other reason
        # silently delete a bundle the form had never even shown as removed.
        # Auto-renewal copies bundle items onto the renewal contract, so rows
        # can exist without this form ever having created them.
        #
        # An empty string is the editor's untouched state too: the hidden
        # field renders blank and is only filled once the editor serializes,
        # so a blank value means "no bundle submitted", never "clear it". The
        # editor posts `[]` when the user removes every row.
        bundle_json = (request.POST.get('bundle_items_json') or '').strip()
        bundle_rows = None
        if bundle_json:
            try:
                bundle_rows = json.loads(bundle_json)
            except (ValueError, TypeError):
                f.malformed.append('bundled services')

        if isinstance(bundle_rows, list) and is_staff:
            from psa.models import ContractBundleItem
            from pricing import catalog as _catalog
            from decimal import Decimal, InvalidOperation

            def _row_decimal(row, key, current):
                raw = row.get(key)
                if raw is None or str(raw).strip() == '':
                    return current
                try:
                    value = Decimal(str(raw).strip())
                except (InvalidOperation, ValueError):
                    f.malformed.append(f'bundled service {key.replace("_", " ")}')
                    return current
                if not value.is_finite() or value < 0:
                    f.malformed.append(f'bundled service {key.replace("_", " ")}')
                    return current
                return value

            periods = ('one_time', 'monthly', 'quarterly', 'yearly')
            seen_pks = set()
            for i, row in enumerate(bundle_rows):
                if not isinstance(row, dict):
                    continue
                row_pk = row.get('pk') or ''
                existing = None
                if row_pk:
                    try:
                        existing = ContractBundleItem.objects.filter(
                            pk=int(row_pk), contract=item
                        ).first()
                    except (ValueError, TypeError):
                        existing = None
                row_name = str(row.get('name') or '').strip()
                if not row_name:
                    # A row that still names an existing line but carries no
                    # name is malformed, not a removal — removing a line drops
                    # it from the list. Keep it as saved.
                    if existing:
                        seen_pks.add(existing.pk)
                    continue
                qty = _row_decimal(row, 'quantity', existing.quantity if existing else Decimal('1'))
                price = _row_decimal(row, 'unit_price', existing.unit_price if existing else Decimal('0'))
                period = row.get('recurring_period')
                if period not in periods:
                    period = existing.recurring_period if existing else 'monthly'
                unit_label = row.get('unit_label')
                if unit_label is None:
                    unit_label = existing.unit_label if existing else ''

                target = existing or ContractBundleItem(contract=item)
                target.name = row_name[:200]
                target.quantity = qty
                target.unit_label = str(unit_label)[:40]
                target.unit_price = price
                target.recurring_period = period
                target.sort_order = i
                # 68.3: the price book item picked for the row ('price_book_item'
                # in the row; absent = unchanged). An unchanged link keeps its
                # snapshot; nothing re-prices a line.
                if 'price_book_item' in row:
                    ref = str(row.get('price_book_item') or '').strip()
                    if not ref:
                        if target.price_book_item_id:
                            _catalog.clear_link(target)
                    elif str(target.price_book_item_id or '') != ref:
                        pbi = _catalog.item_for_client(ref, client_org)
                        if pbi is None:
                            f.malformed.append('bundled service price book item')
                        else:
                            _catalog.link_line(target, pbi, client_org, contract=item)
                target.save()
                seen_pks.add(target.pk)

            # Delete rows the user removed (pks in DB but not in submitted JSON)
            item.bundle_items.exclude(pk__in=seen_pks).delete()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Contract', object_id=item.pk,
            object_repr=str(item),
            description=f'{"Updated" if pk else "Created"} contract "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved "{item.name}"')
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:contract_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def contract_detail(request, pk):
    """Read-only contract detail with bundle items + profitability snapshot.

    v3.17.130 — Phase 1.2 of the contract engine.
    """
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org', 'organization', 'parent_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)

    bundle_items = item.bundle_items.all()
    # Revenue / cost / margin are the MSP's numbers (see _may_see_margin).
    snapshot = item.profitability_snapshot() if _may_see_margin(request, item.organization_id) else None

    # Pull priority list so we can render the SLA-matrix preview with
    # human labels alongside any per-priority overrides.
    priorities = list(TicketPriority.objects.all().order_by('sort_order'))

    from core import workflow_links
    return render(request, 'psa/contract_detail.html', {
        'item': item,
        'client_url': workflow_links.client_url(request, item.client_org_id),
        'contract_doc_links': workflow_links.contract_doc_links(request, item),
        'bundle_items': bundle_items,
        'snapshot': snapshot,
        'priorities': priorities,
        'effective_hours_remaining': item.effective_hours_remaining(),
        'renewal_history': item.renewals.all().order_by('-start_date') if hasattr(item, 'renewals') else [],
        'esign': item.esign_status(for_billing=item.status == 'active'),
        # 68.2: plans this contract may reference (MSP staff only).
        'apply_plans': (_plans_for(item.client_org) if _is_msp_staff(request) else []),
    })


def _plans_for(client):
    from pricing.catalog import plans_for_client
    return list(plans_for_client(client).order_by('name'))


@login_required
@require_psa_enabled
def email_config_list(request):
    from accounts.permission_utils import filter_by_org_perm
    org = get_request_organization(request)
    qs = EmailIngestionConfig.objects.select_related('default_queue', 'default_priority', 'default_type')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    # Mailbox connections are integration settings.
    qs = filter_by_org_perm(qs, request.user, 'integrations_view')
    return render(request, 'psa/email_config_list.html', {
        'configs': qs.order_by('name')[:100],
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
@audited_settings_view
def email_config_form(request, pk=None):
    from core.models import Organization
    from integrations.models import M365Connection
    if pk:
        item = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
        org = item.organization
        _require_org_perm(request, item.organization_id, 'integrations_configure')
    else:
        item = None
        org = get_request_organization(request)

    queues = Queue.objects.filter(is_active=True)
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.all()
    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')
    # Issue #142 — M365 Graph mailbox source reuses an existing M365 connection's
    # app-registration credentials. Only connections the user may configure:
    # a connection's app registration can read and send as any mailbox in
    # its tenant, so offering another customer's (or the MSP's own) would let
    # a mailbox config read that tenant's mail into tickets here.
    m365_connections = _usable_m365_connections(request).select_related(
        'organization').order_by('organization__name', 'name')

    def _render(selected_org_id=None):
        return render(request, 'psa/email_config_form.html', {
            'item': item,
            'queues': queues, 'priorities': priorities, 'types': types,
            'client_orgs': client_orgs,
            'm365_connections': m365_connections,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this email config.')
            return _render()
        _require_org_perm(request, item_org, 'integrations_configure')

        source = (request.POST.get('source') or 'imap').strip()
        if source not in ('imap', 'graph'):
            source = 'imap'
        outbound_method = (request.POST.get('outbound_method') or 'smtp').strip()
        if outbound_method not in ('smtp', 'graph'):
            outbound_method = 'smtp'
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Name is required.')
            return _render(selected_org_id=item_org.pk)

        # Source-specific required fields (issue #142).
        host = (request.POST.get('imap_host') or '').strip()
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        m365_conn = None
        graph_mailbox = (request.POST.get('graph_mailbox') or '').strip()
        # An M365 connection + mailbox are needed when Graph is used for EITHER
        # inbound (source) or outbound.
        needs_graph = (source == 'graph') or (outbound_method == 'graph')
        if needs_graph:
            try:
                m365_conn = _usable_m365_connections(request, item_org).get(
                    pk=request.POST.get('m365_connection'))
            except (M365Connection.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Select an active Microsoft 365 connection for Graph.')
                return _render(selected_org_id=item_org.pk)
            if not graph_mailbox:
                messages.error(request, 'Enter the Microsoft 365 mailbox address (e.g. support@contoso.com).')
                return _render(selected_org_id=item_org.pk)
        if source == 'imap':
            if not host or not username:
                messages.error(request, 'Host and username are required for IMAP.')
                return _render(selected_org_id=item_org.pk)

        try:
            port = int(request.POST.get('imap_port') or 993)
        except ValueError:
            port = 993

        from psa.subject_pattern import DEFAULT_PATTERN, PatternError, check_pattern
        subject_pattern = (request.POST.get('subject_ticket_pattern') or '').strip() or DEFAULT_PATTERN
        try:
            check_pattern(subject_pattern)
        except PatternError as exc:
            messages.error(request, str(exc))
            return _render(selected_org_id=item_org.pk)

        try:
            queue = queues.get(pk=request.POST.get('default_queue'))
            priority = priorities.get(pk=request.POST.get('default_priority'))
            ticket_type = types.get(pk=request.POST.get('default_type'))
        except (Queue.DoesNotExist, TicketPriority.DoesNotExist, TicketType.DoesNotExist, ValueError):
            messages.error(request, 'Pick valid defaults.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = EmailIngestionConfig(organization=item_org, default_queue=queue,
                                        default_priority=priority, default_type=ticket_type)
        else:
            item.organization = item_org
            item.default_queue = queue
            item.default_priority = priority
            item.default_type = ticket_type
        item.name = name
        item.source = source
        item.outbound_method = outbound_method
        item.smtp_fallback_enabled = request.POST.get('smtp_fallback_enabled') == 'on'
        if needs_graph:
            item.m365_connection = m365_conn
            item.graph_mailbox = graph_mailbox
        else:
            item.m365_connection = None
            item.graph_mailbox = ''
        if source == 'imap':
            item.imap_host = host
            item.imap_port = port
            item.use_ssl = request.POST.get('use_ssl') == 'on'
            item.username = username
            if password:
                item.set_password(password)
        item.folder = (request.POST.get('folder') or 'INBOX').strip()
        item.subject_ticket_pattern = subject_pattern
        item.is_active = request.POST.get('is_active') == 'on'
        try:
            item.poll_interval_minutes = max(1, int(request.POST.get('poll_interval_minutes') or 5))
        except ValueError:
            item.poll_interval_minutes = 5
        item.save()

        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:email_config_list')

    return _render()


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET'])
def email_graph_readiness(request, pk):
    """Issue #142 outbound — JSON readiness for the Graph transport. Reports
    separate inbound (Mail.Read) and outbound (Mail.Send) status. Never returns
    tokens, secrets, or raw auth headers — only Graph error messages."""
    from django.http import JsonResponse
    config = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
    _require_org_perm(request, config.organization_id, 'integrations_configure')
    conn = config.m365_connection
    result = {
        'connection_active': bool(conn and conn.is_active),
        'mailbox_configured': bool(config.graph_mailbox),
        'token_ok': False,
        'inbound_ok': False,
        'inbound_message': '',
        'outbound_verified': bool(config.graph_send_verified_at),
        'outbound_message': '',
    }
    if config.graph_send_verified_at:
        result['outbound_message'] = f'Verified {config.graph_send_verified_at:%Y-%m-%d %H:%M} UTC'
    elif config.graph_send_last_error:
        result['outbound_message'] = config.graph_send_last_error
    else:
        result['outbound_message'] = 'Not yet tested — use Test outbound.'

    if not result['connection_active']:
        result['inbound_message'] = 'No active Microsoft 365 connection.'
        return JsonResponse(result)
    if not result['mailbox_configured']:
        result['inbound_message'] = 'No mailbox address configured.'
        return JsonResponse(result)

    try:
        from integrations.providers.m365 import M365Provider
        creds = conn.get_credentials()
        provider = M365Provider(conn.tenant_id, creds.get('client_id', ''),
                                creds.get('client_secret', ''))
        folder = config.folder or 'inbox'
        if folder.upper() == 'INBOX':
            folder = 'inbox'
        probe = provider.probe_mailbox(config.graph_mailbox, folder)
        if probe.get('success'):
            result['token_ok'] = True
            result['inbound_ok'] = True
            result['inbound_message'] = 'Mail.Read OK'
        else:
            err = probe.get('error', '')
            # If we got an HTTP status back, the token was acquired.
            result['token_ok'] = 'HTTP' in err
            result['inbound_ok'] = False
            result['inbound_message'] = err
    except Exception as e:  # noqa: BLE001
        result['token_ok'] = False
        result['inbound_message'] = public_error(e, 'Token/connection error')
    return JsonResponse(result)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def email_graph_test_send(request, pk):
    """Issue #142 outbound — send a single, clearly-labeled test message to an
    admin-specified recipient to verify Mail.Send + Exchange RBAC scope."""
    from django.http import JsonResponse
    from django.utils import timezone
    import json
    config = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
    _require_org_perm(request, config.organization_id, 'integrations_configure')

    try:
        data = json.loads(request.body or '{}')
    except ValueError:
        data = {}
    from psa.graph_outbound import validate_recipients, _extract_error, classify_error
    valid, _invalid = validate_recipients([(data.get('test_recipient') or '').strip()])
    if not valid:
        return JsonResponse({'success': False, 'error': 'Enter a valid test recipient address.'}, status=400)

    conn = config.m365_connection
    if not (conn and conn.is_active and config.graph_mailbox):
        return JsonResponse({'success': False,
                             'error': 'Graph outbound is not fully configured (connection/mailbox).'},
                            status=400)

    from integrations.providers.m365 import M365Provider
    from psa.email_parsing import sanitize_html
    creds = conn.get_credentials()
    provider = M365Provider(conn.tenant_id, creds.get('client_id', ''),
                            creds.get('client_secret', ''))
    message = {
        'subject': '[TEST] Clientst0r Microsoft Graph outbound test',
        'body': {'contentType': 'HTML', 'content': sanitize_html(
            '<p>This is a <strong>test message</strong> sent by Clientst0r to verify '
            'Microsoft Graph outbound (Mail.Send) for this mailbox. No action is required.</p>')},
        'toRecipients': [{'emailAddress': {'address': valid[0]}}],
    }
    try:
        resp = provider.send_mail(config.graph_mailbox, message, save_to_sent_items=True)
    except Exception as e:  # noqa: BLE001
        msg = public_error(e, 'Send failed')
        config.graph_send_last_error = msg[:300]
        config.save(update_fields=['graph_send_last_error'])
        return JsonResponse({'success': False, 'error': msg}, status=502)

    if resp.status_code in (200, 202):
        config.graph_send_verified_at = timezone.now()
        config.graph_send_last_error = ''
        config.save(update_fields=['graph_send_verified_at', 'graph_send_last_error'])
        return JsonResponse({
            'success': True,
            'request_id': resp.headers.get('request-id', ''),
            'message': (f'Accepted (HTTP {resp.status_code}). Note: 202 means Microsoft accepted '
                        'the message for processing — not a final delivery confirmation.'),
        })

    msg, _req = _extract_error(resp)
    detail = msg
    if resp.status_code == 403:
        detail = (f'{msg} — Mail.Send may not be granted, or the mailbox is outside the app\'s '
                  'Exchange RBAC scope.')
    config.graph_send_last_error = f'HTTP {resp.status_code}: {detail}'[:300]
    config.save(update_fields=['graph_send_last_error'])
    return JsonResponse({'success': False, 'error': config.graph_send_last_error,
                         'category': classify_error(resp.status_code, msg)}, status=502)


# ---------------------------------------------------------------------------
# Phase 5 — Quotes + Expenses
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def quote_list(request):
    org = get_request_organization(request)
    qs = Quote.objects.select_related('client_org', 'created_by', 'signature')
    if org is not None:
        qs = _quote_scope(request, qs)
    elif not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):  # else branch scopes staff
        qs = qs.none()
    else:
        qs = _quotes_viewable(request, qs)
    status = request.GET.get('status')
    if status in {'draft', 'sent', 'accepted', 'rejected', 'expired'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/quote_list.html', {
        'quotes': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


def _quote_apply_contract_terms(item, post, client_org):
    """68.2 / 70.1: the quote's service plan and contract terms from the form
    (fields ct_*). Blank included hours and SLA are filled from the plan.
    Returns an error message, or '' when applied."""
    from decimal import Decimal, InvalidOperation
    from pricing.catalog import plans_for_client
    plan_id = (post.get('ct_service_plan') or '').strip()
    plan = None
    if plan_id:
        plan = plans_for_client(client_org).filter(pk=plan_id if plan_id.isdigit() else 0).first()
        if plan is None:
            return 'That service plan is inactive or another customer\'s own plan.'
    terms = {}
    for key in ('included_hours', 'hourly_rate', 'overage_rate'):
        raw = (post.get(f'ct_{key}') or '').strip()
        if not raw:
            continue
        try:
            v = Decimal(raw)
        except InvalidOperation:
            return f'{key.replace("_", " ").capitalize()} is not a number.'
        if not v.is_finite() or v < 0:
            return f'{key.replace("_", " ").capitalize()} must be zero or more.'
        terms[key] = f'{v.quantize(Decimal("0.01"))}'
    raw = (post.get('ct_payment_terms_days') or '').strip()
    if raw:
        if not raw.isdigit() or int(raw) > 365:
            return 'Payment terms are a number of days from 0 to 365.'
        terms['payment_terms_days'] = int(raw)
    for key in ('inclusions', 'exclusions'):
        v = (post.get(f'ct_{key}') or '').strip()
        if v:
            terms[key] = v[:4000]
    prior = item.contract_terms if isinstance(item.contract_terms, dict) else {}
    if plan is not None:
        if 'included_hours' not in terms and plan.included_support_hours is not None:
            terms['included_hours'] = f'{plan.included_support_hours:.2f}'
        sla = prior.get('sla_matrix') if (item.service_plan_id == plan.pk) else None
        if sla or plan.sla_matrix:
            terms['sla_matrix'] = dict(sla or plan.sla_matrix)
    item.service_plan = plan
    item.contract_terms = terms
    return ''


@login_required
@require_form_write('quotes_edit')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_form(request, pk=None):
    from core.models import Organization, SystemSetting
    _require_quote_writer(request)
    if pk:
        item = get_object_or_404(_for_customer(request, Quote.objects.all()), pk=pk)
        org = item.organization
        _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
        _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8
        if item.is_signature_locked:
            # The signature is bound to this exact content (lines, totals,
            # terms): changing it would make the signature describe a quote
            # the customer never saw.
            messages.error(request, f'Quote {item.quote_number} was signed by the customer, so it can no '
                                    'longer be edited. Create a new quote for any change.')
            return redirect('psa:quote_detail', pk=item.pk)
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    from pricing.models import ServicePlan as _ServicePlan

    def _render(selected_org_id=None):
        settings = SystemSetting.get_settings()
        default_tax_rate = settings.psa_default_tax_rate if not item else item.tax_rate
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/quote_form.html', {
            # 116.7: standards warnings for the saved lines (edit only).
            **(_standards_context(request, 'quote', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': Quote.STATUS_CHOICES,
            'line_items': item.line_items.select_related('price_book_item') if item else [],
            'default_tax_rate': default_tax_rate,
            # 68.2 / 70.1: plan and contract terms signed with the quote.
            'service_plans': _ServicePlan.objects.filter(is_active=True).select_related('organization')
                                             .order_by('organization_id', 'name'),
            'contract_terms': item.normalized_contract_terms() if item else {},
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this quote.')
            return _render()
        _require_org_perm(request, item_org, 'crm_manage_pipeline')
        _require_org_perm(request, item_org, 'quotes_edit')  # 64.8

        # On an edit, a POST that does not carry the title or client keeps
        # the saved ones; posting either blank is still refused.
        title = (request.POST.get('title', item.title if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not title or not client_org_id:
            messages.error(request, 'Title and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = Quote(organization=item_org, client_org=client_org, title=title,
                         created_by=request.user)
        else:
            item.organization = item_org
            item.client_org = client_org
            item.title = title
        # Missing fields keep the saved value, malformed ones too (reported);
        # only a field posted blank clears (see psa/form_fields.py).
        from decimal import Decimal
        from .form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        status_before = item.status if pk else 'draft'
        item.status = f.choice('status', item.status or 'draft', dict(Quote.STATUS_CHOICES))
        # Sending is gated on tax (tax.document_hooks.gate_send, below): the
        # quote stays a draft until its tax is determined.
        requested_sent = item.status == 'sent' and status_before == 'draft'
        if requested_sent:
            item.status = 'draft'
        if item.status == 'accepted' and status_before != 'accepted':
            # Accepted only by the customer's e-signature (Quote.save refuses
            # it too); keep the previous status and say why.
            esign = item.esign_status() if item.pk else {'satisfied': False}
            if not esign['satisfied']:
                item.status = status_before if status_before != 'accepted' else 'draft'
                messages.warning(request, 'A quote is accepted only when the customer e-signs it on the sign '
                                          'page; the status was left unchanged.')
        item.valid_until = f.date('valid_until', item.valid_until, blank=None)
        if not pk:
            # Explicit, never a silent zero: tax.document_hooks reports
            # "tax not configured" when no rate or tax mode applies.
            from tax.document_hooks import default_tax_rate
            default_tax = default_tax_rate(item_org)
        else:
            default_tax = item.tax_rate
        item.tax_rate = f.decimal('tax_rate', default_tax, minimum=Decimal('0'), maximum=Decimal('1'))
        if request.POST.get('ct_present'):
            problem = _quote_apply_contract_terms(item, request.POST, client_org)
            if problem:
                messages.error(request, problem)
                return _render(selected_org_id=item_org.pk)
        item.save()

        # Replace line items if posted. No `li_description` at all leaves
        # the lines alone; so does a submission whose columns do not line up
        # or that carries a quantity or price that is not a number — the
        # lines are replaced wholesale, so a partly-readable set would lose
        # rows. Removing the last row in the editor blanks it, which clears.
        line_descs = request.POST.getlist('li_description')
        line_qtys = request.POST.getlist('li_quantity')
        line_prices = request.POST.getlist('li_unit_price')
        # 68.3: optional price book item and line id per row (the item picker).
        line_items_ref = request.POST.getlist('li_item')
        line_ids = request.POST.getlist('li_id')
        rows = None
        if line_descs:
            if (len(line_qtys) != len(line_descs) or len(line_prices) != len(line_descs)
                    or (line_items_ref and len(line_items_ref) != len(line_descs))
                    or (line_ids and len(line_ids) != len(line_descs))):
                f.malformed.append('line items')
            else:
                rows = []
                n = len(line_descs)
                refs = line_items_ref or [''] * n
                ids = line_ids or [''] * n
                for d, q, p, ref, lid in zip(line_descs, line_qtys, line_prices, refs, ids):
                    if not (d or '').strip():
                        continue
                    bad = []
                    qd = _parse_line_decimal(q, Decimal('1'), bad, 'line quantity')
                    pd = _parse_line_decimal(p, Decimal('0'), bad, 'line unit price')
                    if bad:
                        f.malformed.extend(bad)
                        rows = None
                        break
                    rows.append((d.strip()[:300], qd, pd, (ref or '').strip(), (lid or '').strip()))
        if rows is not None:
            from pricing import catalog as _catalog
            old_lines = {str(li.pk): li for li in item.line_items.all()}
            new_lines = []
            for i, (d, qd, pd, ref, lid) in enumerate(rows):
                li = QuoteLineItem(quote=item, sort_order=i, description=d, quantity=qd, unit_price=pd)
                if ref:
                    pbi = _catalog.item_for_client(ref, client_org)
                    prior = old_lines.get(lid)
                    if pbi is None:
                        f.malformed.append('price book item')
                    elif prior is not None and prior.price_book_item_id == pbi.pk:
                        _catalog.copy_snapshot(prior, li)   # never re-priced
                    else:
                        res = _catalog.link_line(li, pbi, client_org)
                        if res.below_minimum or (res.minimum_price is not None and pd < res.minimum_price):
                            messages.warning(request, f'{pbi.sku}: the price {pd} is below the item minimum '
                                                      f'{res.minimum_price}; it needs discount approval.')
                new_lines.append(li)
            item.line_items.all().delete()
            for li in new_lines:
                li.save()
        item.recompute_totals()
        from tax.document_hooks import gate_send, on_document_saved
        on_document_saved(item, request)
        if requested_sent:
            # 116.7: a category whose standard needs approval holds the quote
            # as a draft until the conflict is accepted (saving is not blocked).
            from customer360.standards import blocking_findings, blocking_message
            _blocking = blocking_findings('quote', item)
            if _blocking:
                messages.warning(request, blocking_message(_blocking))
                messages.warning(request, f'"{item.quote_number}" was saved as a draft.')
            elif gate_send(item, request):
                item.status = 'sent'
                item.sent_at = item.sent_at or timezone.now()
                item.save(update_fields=['status', 'sent_at', 'updated_at'])
            else:
                messages.warning(request, f'"{item.quote_number}" was saved as a draft.')

        f.warn(request, f'Saved "{item.quote_number}"')
        messages.success(request, f'Saved "{item.quote_number}".')
        return redirect('psa:quote_list')

    return _render()


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_accept(request, pk):
    _require_quote_writer(request)
    org = get_request_organization(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8
    # Phase 20 v7 (v3.17.275): block acceptance while approvals are open.
    if item.has_open_approvals:
        messages.error(
            request,
            f'Quote {item.quote_number} has open approvals — resolve the '
            f'chain at /psa/approvals/ before accepting.',
        )
        return redirect('psa:quote_detail', pk=item.pk)
    create = request.POST.get('create_ticket') == 'on'
    create_proj = request.POST.get('create_project') == 'on'
    queue = Queue.objects.filter(is_active=True).first()
    priority = TicketPriority.objects.first()
    ttype = TicketType.objects.first()
    status = TicketStatus.objects.filter(slug='new').first()
    try:
        item.mark_accepted(user=request.user, create_ticket=create,
                           queue=queue, priority=priority,
                           ticket_type=ttype, status=status,
                           create_project=create_proj)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_detail', pk=item.pk)
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Quote', object_id=item.pk,
        object_repr=item.quote_number,
        description=(
            f'Accepted quote {item.quote_number}; '
            f'ticket={item.converted_ticket_id or "—"}; '
            f'project={item.converted_project_id or "—"}'
        ),
        ip_address=_client_ip(request), path=request.path,
    )
    if item.converted_project:
        messages.success(
            request,
            f'Accepted. Project "{item.converted_project.name}" created'
            + (f' (ticket {item.converted_ticket.ticket_number}).' if item.converted_ticket else '.'),
        )
        return redirect('psa:project_detail', pk=item.converted_project.pk)
    if item.converted_ticket:
        messages.success(request, f'Accepted. Ticket {item.converted_ticket.ticket_number} created.')
        return redirect('psa:ticket_detail', ticket_number=item.converted_ticket.ticket_number)
    messages.success(request, 'Quote accepted.')
    return redirect('psa:quote_list')


@login_required
@require_psa_enabled
def ticket_route_urls(request, ticket_number):
    """Phase 21 v11 (v3.17.317): mobile dispatch routing helper.

    Returns JSON `{address, urls: {google, apple, waze}}` so the PWA
    can render a "Navigate" picker on the ticket detail page. URLs
    use the ticket's `client_org` (else `organization`) address —
    fails gracefully when no street address is set.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from urllib.parse import quote_plus
    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    target_org = ticket.organization
    addr = (target_org.full_address or '').strip() if target_org else ''
    if not addr:
        return JsonResponse({
            'success': False,
            'error': 'No street address on the ticket\'s organization.',
            'address': '', 'urls': {},
        })
    encoded = quote_plus(addr)
    return JsonResponse({
        'success': True,
        'address': addr,
        'urls': {
            # Google Maps universal URL
            'google': f'https://www.google.com/maps/dir/?api=1&destination={encoded}',
            # Apple Maps universal URL
            'apple': f'https://maps.apple.com/?daddr={encoded}',
            # Waze deep link
            'waze': f'https://www.waze.com/ul?q={encoded}&navigate=yes',
        },
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_send_for_approval(request, pk):
    """Phase 20 v4 (v3.17.270): route a quote through a PSAApproval chain.

    POST fields:
      - threshold: optional; quotes at or above this dollar total get a
                   2-stage manager → director chain. Below, single stage.
                   Empty / 0 means single stage regardless of total.
    """
    from core.models import SystemSetting
    _require_quote_writer(request)
    org = get_request_organization(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8

    threshold_raw = (request.POST.get('threshold') or '').strip()
    threshold = None
    if threshold_raw:
        try:
            threshold = float(threshold_raw)
        except (TypeError, ValueError):
            threshold = None
    if threshold is None or threshold <= 0:
        # Fall back to SystemSetting.invoice_approval_threshold_total
        # which the org already configured for invoice gating.
        try:
            ss = SystemSetting.get_settings()
            threshold = float(ss.invoice_approval_threshold_total or 0) or None
        except Exception:
            threshold = None

    chain = item.send_for_approval(user=request.user,
                                    default_threshold_total=threshold)
    n = len(chain)
    AuditLog.log(
        user=request.user, action='create',
        organization=org or item.organization,
        object_type='psa.Quote', object_id=item.pk,
        object_repr=item.quote_number,
        description=f'Routed quote {item.quote_number} through {n}-stage approval chain',
        ip_address=_client_ip(request), path=request.path,
    )
    if n == 1 and chain[0].status == 'pending':
        messages.success(request, f'Sent {item.quote_number} for single-stage approval.')
    else:
        messages.success(request,
                         f'Sent {item.quote_number} for {n}-stage approval routing.')
    return redirect('psa:quote_detail', pk=item.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_expense_add(request, ticket_number):
    _staff_or_403(request)  # technician operation; customers use the portal
    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)

    description = (request.POST.get('description') or '').strip()
    if not description:
        messages.error(request, 'Description required.')
        return redirect('psa:ticket_detail', ticket_number=ticket_number)
    try:
        amount = float(request.POST.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0

    expense = TicketExpense.objects.create(
        ticket=ticket, user=request.user,
        category=request.POST.get('category') or 'other',
        description=description[:300],
        amount=amount,
        currency=(request.POST.get('currency') or 'USD')[:8],
        incurred_on=request.POST.get('incurred_on') or timezone.localdate(),
        is_billable=request.POST.get('is_billable') == 'on',
        is_reimbursable=request.POST.get('is_reimbursable') == 'on',
        receipt_file=request.FILES.get('receipt_file'),
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=ticket.organization,
        object_type='psa.TicketExpense', object_id=expense.pk,
        object_repr=expense.description,
        description=f'Added {expense.amount} {expense.currency} expense to {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Expense added: {amount:.2f} {expense.currency}.')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)


# ---------------------------------------------------------------------------
# Project tasks (Workstream 3 expansion)
# ---------------------------------------------------------------------------


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_add(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    title = (request.POST.get('title') or '').strip()
    if not title:
        messages.error(request, 'Task title is required.')
        return redirect('psa:project_detail', pk=project.pk)

    # v3.17.129 — admins can pick the task's assignee from any eligible tech
    # in the project's org (falls back to creator-assignment if not allowed).
    initial_assignee = None
    posted_assignee = (request.POST.get('assigned_to') or '').strip()
    if posted_assignee and _can_assign(request, project.organization):
        from django.contrib.auth.models import User
        try:
            cand = User.objects.get(pk=int(posted_assignee), is_active=True)
            eligible_ids = set(
                _eligible_assignees(project.organization).values_list('id', flat=True)
            )
            if cand.id in eligible_ids:
                initial_assignee = cand
        except (User.DoesNotExist, ValueError, TypeError):
            pass

    from .models import ProjectTask
    ProjectTask.objects.create(
        project=project,
        title=title[:300],
        description=(request.POST.get('description') or '').strip()[:5000],
        is_milestone=request.POST.get('is_milestone') == 'on',
        due_date=request.POST.get('due_date') or None,
        created_by=request.user,
        assigned_to=initial_assignee,
        sort_order=project.tasks.count(),
    )
    messages.success(request, f'Added task "{title}".')
    return redirect('psa:project_detail', pk=project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_update(request, task_pk):
    from .models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    new_status = request.POST.get('status')
    changed = False
    if new_status in {'todo', 'in_progress', 'blocked', 'done', 'cancelled'}:
        task.status = new_status
        changed = True
    # v3.17.129 — admins can reassign a project task. Posting `assigned_to`
    # with empty value clears the assignee.
    if 'assigned_to' in request.POST and _can_assign(request, task.project.organization):
        from django.contrib.auth.models import User
        posted = (request.POST.get('assigned_to') or '').strip()
        if posted in ('', '0', 'unassigned'):
            task.assigned_to = None
            changed = True
        else:
            try:
                cand = User.objects.get(pk=int(posted), is_active=True)
                eligible_ids = set(
                    _eligible_assignees(task.project.organization).values_list('id', flat=True)
                )
                if cand.id in eligible_ids:
                    task.assigned_to = cand
                    changed = True
            except (User.DoesNotExist, ValueError, TypeError):
                pass
    if changed:
        task.save()
        messages.success(request, f'Updated "{task.title}".')
    return redirect('psa:project_detail', pk=task.project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_delete(request, task_pk):
    from .models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)
    project_pk = task.project_id
    title = task.title
    task.delete()
    messages.success(request, f'Deleted "{title}".')
    return redirect('psa:project_detail', pk=project_pk)


# ---------------------------------------------------------------------------
# Workflow Rules (Workstream 9)
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def workflow_rule_list(request):
    """Workflow rules are MSP-level config — they apply to ANY ticket, so the
    list ignores the client switcher. A technician with a narrowed client
    scope sees the rules of their customers plus the MSP-wide ones
    (read-only); see psa.workflow_access."""
    _staff_or_403(request)  # MSP-wide automation: technicians only
    from .models import WorkflowRule
    from . import workflow_access
    qs = workflow_access.visible_rules(
        WorkflowRule.objects.select_related('organization').order_by('sort_order', 'name'), request.user)
    rules = list(qs[:200])
    return render(request, 'psa/workflow_rule_list.html', {
        'rules': rules,
        'editable_ids': workflow_access.editable_rule_ids(request.user, rules),
        'can_manage': workflow_access.can_manage(request.user),
    })


@login_required
@require_psa_enabled
def workflow_template_list(request):
    """Phase 14 v9 (v3.17.288): list workflow rule templates and offer
    one-click instantiation against the active org."""
    # Offers only the customers the caller may write rules for.
    _staff_or_403(request)
    from .models import WorkflowRuleTemplate
    from . import workflow_access
    qs = WorkflowRuleTemplate.objects.order_by('category', 'name')
    return render(request, 'psa/workflow_template_list.html', {
        'templates': qs,
        'organizations': workflow_access.editable_organizations(request.user)[:500],
        'can_manage': workflow_access.can_manage(request.user),
        'can_msp_wide': workflow_access.can_edit_org(request.user, None),
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_template_instantiate(request, pk):
    """Phase 14 v9 (v3.17.288): clone a template into a new
    WorkflowRule. Optional `organization` POST field scopes it to a
    specific client; blank = MSP-wide."""
    from .models import WorkflowRuleTemplate
    from core.models import Organization
    from . import workflow_access
    # Customer users never qualify (a customer Owner/Admin once could create
    # a rule for every customer's tickets).
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    template = get_object_or_404(WorkflowRuleTemplate, pk=pk)

    org = None
    org_id = (request.POST.get('organization') or '').strip()
    if org_id:
        try:
            org = Organization.objects.get(pk=int(org_id), is_active=True)
        except (Organization.DoesNotExist, ValueError):
            raise Http404()
    if not workflow_access.can_edit_org(request.user, org.pk if org else None):
        scope = workflow_access.client_scope(request.user)
        if org is not None and scope is not None and org.pk not in scope:
            raise Http404()
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission for this scope.")

    name_override = (request.POST.get('name') or '').strip() or None
    rule = template.instantiate(
        organization=org, name_override=name_override,
        created_by=request.user,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=org or rule.organization,
        object_type='psa.WorkflowRule', object_id=rule.pk,
        object_repr=rule.name,
        description=f'Instantiated rule from template "{template.name}"',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Created rule "{rule.name}" from template.')
    return redirect('psa:workflow_rule_edit', pk=rule.pk)


@login_required
@require_psa_enabled
def workflow_suggestion_list(request):
    """Phase 14 v13 (v3.17.290): list pending workflow suggestions
    generated by the OPTIONAL AI engine. Shows summary + suggested
    payload + accept/dismiss buttons. The list is empty when
    `psa_ai_enabled=False` so admins on AI-disabled installs see
    nothing."""
    from .models import WorkflowSuggestion
    from core.models import SystemSetting
    from psa.visibility import is_msp_staff
    ss = SystemSetting.get_settings()
    # AI-derived suggestions are technician material (v3.17.646).
    ai_enabled = bool(getattr(ss, 'psa_ai_enabled', False)) and is_msp_staff(request.user)
    # Scoped to the caller's organizations: these carry AI-derived summaries
    # and rationales about a client's ticket patterns, and the list was
    # previously rendering every tenant's to any signed-in user.
    qs = scope_to_request(
        WorkflowSuggestion.objects.order_by('-generated_at'), request,
    )
    if ai_enabled:
        qs = qs.filter(status='pending')
    else:
        qs = qs.none()
    return render(request, 'psa/workflow_suggestion_list.html', {
        'suggestions': qs[:100],
        'ai_enabled': ai_enabled,
    })


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_suggestion_decide(request, pk):
    """Accept or dismiss a workflow suggestion. POST `action=accept|dismiss`."""
    from .models import WorkflowSuggestion
    from core.models import SystemSetting
    ss = SystemSetting.get_settings()
    if not getattr(ss, 'psa_ai_enabled', False):
        messages.error(request, 'AI features are disabled in System Settings.')
        return redirect('psa:workflow_suggestion_list')
    _staff_or_403(request)
    s = get_scoped_object_or_404(WorkflowSuggestion, request, pk=pk)
    from psa_ai.permissions import has_capability
    if not has_capability(request.user, s.organization, 'create_workflow'):
        raise Http404()
    action = (request.POST.get('action') or '').strip()
    if action == 'accept':
        rule = s.accept(user=request.user)
        AuditLog.log(
            user=request.user, action='create',
            organization=rule.organization,
            object_type='psa.WorkflowRule', object_id=rule.pk,
            object_repr=rule.name,
            description=f'Accepted suggestion #{s.pk}: {s.summary[:200]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Accepted suggestion → rule "{rule.name}".')
        return redirect('psa:workflow_rule_edit', pk=rule.pk)
    elif action == 'dismiss':
        s.dismiss(user=request.user)
        messages.info(request, 'Suggestion dismissed.')
    else:
        messages.error(request, 'Pick accept or dismiss.')
    return redirect('psa:workflow_suggestion_list')


def _workflow_manager_or_403(request):
    """Roles registry permission psa_manage_workflow_rules (Phase 64.8),
    replacing @require_admin on the workflow rule pages."""
    from . import workflow_access
    if not workflow_access.can_manage(request.user):
        from accounts.role_audit import record_denied
        record_denied(request, workflow_access.PERM)
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission.")


def _workflow_rule_for_edit(request, pk):
    """The rule `pk` if the caller may change it: 404 when it is another
    customer's (outside the client scope), 403 when visible but read-only
    (MSP-wide rules for a restricted technician)."""
    from .models import WorkflowRule
    from . import workflow_access
    item = get_object_or_404(workflow_access.visible_rules(WorkflowRule.objects.all(), request.user), pk=pk)
    if not workflow_access.can_edit_rule(request.user, item):
        raise PermissionDenied('You may not change this workflow rule.')
    return item


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def workflow_rule_form(request, pk=None):
    """Create/edit an MSP-level workflow rule. The rule's organization is
    optional — leave blank to apply to every client's tickets, or pick a
    specific client to scope it. No 'pick a client first' requirement.

    Phase 14: the builder edits both branches (then / otherwise), chained
    rules (fire_rule) and the once-per-ticket guard. The definition is
    validated (action types, required settings, fire_rule targets, loops)
    before it is saved; on an error the form comes back with what was
    entered."""
    from .models import WorkflowRule
    from core.models import Organization
    from . import workflow_graph
    import json as _json
    from . import workflow_access
    # Rules run on customers' tickets; customer users never write them.
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    item = _workflow_rule_for_edit(request, pk) if pk else None

    if request.method == 'POST':
        errors = []
        name = (request.POST.get('name') or '').strip()
        trigger = request.POST.get('trigger') or ''
        if not name or trigger not in {c[0] for c in WorkflowRule.TRIGGER_CHOICES}:
            errors.append('Name and a valid trigger are required.')
        parsed = {}
        for field, default, label in (('conditions', '{}', 'Conditions'), ('actions', '[]', 'Actions'),
                                      ('else_actions', '[]', 'Otherwise actions')):
            try:
                parsed[field] = _json.loads(request.POST.get(field) or default)
            except _json.JSONDecodeError:
                errors.append(f'{label} must be valid JSON.')
                parsed[field] = None
        # Optional client scope
        scoped_org = None
        org_id = (request.POST.get('organization') or '').strip()
        if org_id:
            try:
                scoped_org = Organization.objects.get(pk=int(org_id))
            except (Organization.DoesNotExist, ValueError):
                scoped_org = None
                errors.append('Pick a customer from the list.')
        # Server-side scope check (the dropdown only offers allowed ones):
        # a restricted technician cannot pick another customer, nor MSP-wide.
        if not errors and not workflow_access.can_edit_org(request.user, scoped_org.pk if scoped_org else None):
            errors.append('You may not create rules for every customer; pick one of your customers.'
                          if scoped_org is None else 'Pick a customer from the list.')
            scoped_org = None
        if not errors:
            errors = workflow_graph.validate(name, parsed['conditions'], parsed['actions'],
                                             parsed['else_actions'], rule=item, organization=scoped_org)
        if not errors:
            errors = workflow_access.reference_problems(request.user, scoped_org, parsed['actions'],
                                                        parsed['else_actions'])
        limits, limit_errors = _workflow_limit_fields(request, item, scoped_org)
        errors = list(errors) + limit_errors
        if errors:
            for e in errors:
                messages.error(request, e)
            return _workflow_rule_form_render(request, item, posted={
                'name': name, 'trigger': trigger, 'description': request.POST.get('description') or '',
                'organization_id': scoped_org.pk if scoped_org else None,
                'is_active': request.POST.get('is_active') == 'on',
                'fire_once_per_ticket': request.POST.get('fire_once_per_ticket') == 'on',
                'sort_order': request.POST.get('sort_order') or 0,
                'conditions': request.POST.get('conditions') or '{}',
                'actions': request.POST.get('actions') or '[]',
                'else_actions': request.POST.get('else_actions') or '[]',
                'max_fires_per_hour': request.POST.get('max_fires_per_hour') or None,
                'max_fires_per_ticket_per_hour': request.POST.get('max_fires_per_ticket_per_hour') or None,
                'charge_auto_limit': (request.POST.get('charge_auto_limit') or None) if 'charge_auto_limit' in request.POST
                else (item.charge_auto_limit if item else None),
            })

        if item is None:
            item = WorkflowRule(name=name, trigger=trigger, created_by=request.user,
                                organization=scoped_org)
        else:
            item.name = name
            item.trigger = trigger
            item.organization = scoped_org
        item.description = (request.POST.get('description') or '').strip()
        item.conditions = parsed['conditions']
        item.actions = parsed['actions']
        item.else_actions = parsed['else_actions']
        item.is_active = request.POST.get('is_active') == 'on'
        item.fire_once_per_ticket = request.POST.get('fire_once_per_ticket') == 'on'
        for field, value in limits.items():
            setattr(item, field, value)
        try:
            item.sort_order = max(0, int(request.POST.get('sort_order') or 0))
        except ValueError:
            item.sort_order = 0
        item.save()
        messages.success(request, f'Saved rule "{item.name}".')
        return redirect('psa:workflow_rule_list')

    return _workflow_rule_form_render(request, item)


def _workflow_rule_form_render(request, item, posted=None):
    from django.contrib.auth.models import Group
    from .workflow_engine import LIMIT_CEILING, default_limits
    from .models import WorkflowRule
    from . import workflow_access
    import json as _json

    def pretty(raw, fallback):
        try:
            return _json.dumps(_json.loads(raw), indent=2)
        except (TypeError, ValueError):
            return raw if isinstance(raw, str) else _json.dumps(fallback)

    if posted is not None:
        state = dict(posted)
        conditions_pretty = pretty(posted['conditions'], {})
        actions_pretty = pretty(posted['actions'], [])
        else_pretty = pretty(posted['else_actions'], [])
    else:
        state = {
            'name': item.name if item else '', 'trigger': item.trigger if item else '',
            'description': item.description if item else '',
            'organization_id': item.organization_id if item else None,
            'is_active': item.is_active if item else True,
            'fire_once_per_ticket': item.fire_once_per_ticket if item else False,
            'sort_order': item.sort_order if item else 0,
            'max_fires_per_hour': item.max_fires_per_hour if item else None,
            'max_fires_per_ticket_per_hour': item.max_fires_per_ticket_per_hour if item else None,
            'charge_auto_limit': item.charge_auto_limit if item else None,
        }
        conditions_pretty = _json.dumps(item.conditions if item else {}, indent=2)
        actions_pretty = _json.dumps(item.actions if item else [], indent=2)
        else_pretty = _json.dumps(item.else_actions if item else [], indent=2)
    return render(request, 'psa/workflow_rule_form.html', {
        'item': item,
        'state': state,
        'trigger_choices': WorkflowRule.TRIGGER_CHOICES,
        'conditions_pretty': conditions_pretty,
        'actions_pretty': actions_pretty,
        'else_actions_pretty': else_pretty,
        'client_orgs': workflow_access.editable_organizations(request.user),
        'can_msp_wide': workflow_access.can_edit_org(request.user, None),
        'priorities': TicketPriority.objects.all().order_by('sort_order'),
        'queues': Queue.objects.filter(is_active=True).order_by('name'),
        'statuses': TicketStatus.objects.all().order_by('sort_order'),
        # Group names offered to the round-robin / skill / least-loaded actions.
        'groups': list(Group.objects.order_by('name').values_list('name', flat=True)),
        # Rules a "Run another rule" step can chain to.
        'rule_names': workflow_access.rule_names_for(request.user, state.get('organization_id'),
                                                     exclude_pk=item.pk if item else None),
        'default_limits': default_limits(), 'limit_ceiling': LIMIT_CEILING,
        'can_set_charge_limit': _may_set_charge_limit(request.user, state.get('organization_id')),
    }, status=400 if posted is not None else 200)


def _may_set_charge_limit(user, organization_id):
    """Roadmap 91.4: the automatic charge limit decides what a rule may bill
    without a person, so only someone who may add charges there sets it: at
    the rule's customer, or at every customer for an MSP-wide rule."""
    from accounts.permission_utils import has_perm_for_org
    return has_perm_for_org(user, organization_id, 'billing_manage_charges')


def _workflow_limit_fields(request, item, scoped_org):
    """({field: value}, errors) for the firing limits (91.9) and the automatic
    charge limit (91.4) from the rule form. The charge limit is kept as it was
    unless the user may set it; a change attempted without that permission is
    refused."""
    from decimal import Decimal, InvalidOperation
    from .workflow_engine import LIMIT_CEILING as _ceiling
    out, errors = {}, []
    for field, label in (('max_fires_per_hour', 'Most runs per hour'),
                         ('max_fires_per_ticket_per_hour', 'Most runs per ticket per hour')):
        raw = (request.POST.get(field) or '').strip()
        if not raw:
            out[field] = None
            continue
        if not raw.isdigit() or not (1 <= int(raw) <= _ceiling):
            errors.append(f'{label} must be a whole number from 1 to {_ceiling}.')
            continue
        out[field] = int(raw)
    current = item.charge_auto_limit if item is not None else None
    if 'charge_auto_limit' in request.POST:
        raw = (request.POST.get('charge_auto_limit') or '').strip()
        new = None
        if raw:
            try:
                new = Decimal(raw).quantize(Decimal('0.01'))
            except (InvalidOperation, ValueError):
                errors.append('Automatic charge limit must be an amount.')
                return out, errors
            if new < 0 or new >= Decimal('10000000000'):
                errors.append('Automatic charge limit must be zero or more.')
                return out, errors
        if new != current:
            if not _may_set_charge_limit(request.user, scoped_org.pk if scoped_org else None):
                errors.append("Changing the automatic charge limit needs the 'billing_manage_charges' "
                              'permission for this customer.')
                return out, errors
            out['charge_auto_limit'] = new
    elif (item is not None and current is not None
          and item.organization_id != (scoped_org.pk if scoped_org else None)
          and not _may_set_charge_limit(request.user, scoped_org.pk if scoped_org else None)):
        # Moving a rule to a customer where the editor may not bill does not
        # carry an automatic limit along.
        out['charge_auto_limit'] = None
    return out, errors


@login_required
@require_psa_enabled
def workflow_rule_flow(request, pk=None):
    """Phase 14: the visual flow of one rule (pk) or of every rule, with
    the rules each one chains to drawn inline and problems (missing
    targets, loops) flagged."""
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    from .models import WorkflowRule
    from . import workflow_access, workflow_graph
    visible = workflow_access.visible_rules(WorkflowRule.objects.select_related('organization'), request.user)
    if pk:
        rules = [get_object_or_404(visible, pk=pk)]
    else:
        rules = list(visible.order_by('trigger', 'sort_order', 'name'))
    chained = workflow_graph.chained_into(rules) if not pk else set()
    flows = []
    for rule in rules:
        flow = workflow_graph.build_flow(rule)
        # An MSP-wide rule can chain into any customer's rule: cut those
        # branches before listing problems, so neither names them.
        workflow_access.redact_flow(flow, request.user)
        problems = workflow_graph.problems(flow)
        flows.append({'flow': flow, 'problems': problems,
                      'only_chained': rule.name in chained,
                      'can_edit': workflow_access.can_edit_rule(request.user, rule)})
    runs, current_fp, rule_limits = [], '', None
    if pk:
        from .workflow_engine import effective_limits
        rule_limits = effective_limits(rules[0])
        # Roadmap 91.2: the rule's recent runs, limited to tickets of
        # customers the viewer can reach (an MSP-wide rule's runs on other
        # customers' tickets are left out).
        from . import workflow_runs
        runs = list(workflow_runs.visible_runs(rules[0].runs.select_related('ticket', 'actor'), request.user)
                    .order_by('-started_at', '-id')[:RULE_RUNS_SHOWN])
        current_fp = workflow_runs.fingerprint(rules[0])
        labels = dict(WorkflowRule.TRIGGER_CHOICES)
        for run in runs:
            run.trigger_label = labels.get(run.trigger, run.trigger)
    return render(request, 'psa/workflow_rule_flow.html', {
        'flows': flows, 'single': bool(pk), 'trigger_labels': dict(WorkflowRule.TRIGGER_CHOICES),
        'runs': runs, 'current_fingerprint': current_fp, 'runs_shown': RULE_RUNS_SHOWN,
        'rule_limits': rule_limits,
    })


RULE_RUNS_SHOWN = 25


def _dry_run_tickets(request, rule):
    """Tickets the caller may dry-run `rule` on: visible to them (the ticket
    pages' rule), inside their client scope, at a customer where they hold
    psa_manage_workflow_rules, and the rule's own customer when it has one."""
    from . import workflow_access
    qs = _scoped_ticket_qs(request)
    scope = workflow_access.client_scope(request.user)
    if scope is not None:
        qs = qs.filter(organization_id__in=scope)
    if rule.organization_id is not None:
        qs = qs.filter(organization_id=rule.organization_id)
    return qs


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def workflow_rule_dry_run(request, pk):
    """Roadmap 91.3: what a rule would do to a chosen ticket, with no side
    effects (psa.workflow_dry_run). GET shows the form and finds tickets by
    number or subject; POST runs the preview.

    Access: the flow page's checks (MSP staff, psa_manage_workflow_rules, the
    rule visible to the caller - other customers' rules are a 404), plus
    psa_manage_workflow_rules held at the ticket's customer: a dry run shows
    what the rule would do there, which is a rule manager's question for
    that customer. A ticket outside the caller's reach is a 404."""
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    from .models import WorkflowRule
    from . import workflow_access, workflow_dry_run
    from django.db.models import Q
    rule = get_object_or_404(
        workflow_access.visible_rules(WorkflowRule.objects.select_related('organization'), request.user), pk=pk)
    triggers = workflow_dry_run.triggers_for(rule)
    labels = dict(WorkflowRule.TRIGGER_CHOICES)
    tickets = _dry_run_tickets(request, rule)
    ctx = {'rule': rule, 'trigger_options': [(t, labels.get(t, t)) for t in triggers],
           'query': '', 'matches': [], 'result': None, 'ticket_number': '', 'chosen_trigger': rule.trigger}

    if request.method == 'GET':
        q = (request.GET.get('q') or '').strip()[:100]
        ctx['query'] = q
        if q:
            ctx['matches'] = list(tickets.filter(Q(ticket_number__icontains=q) | Q(subject__icontains=q))
                                  .order_by('-created_at')[:10])
        ctx['ticket_number'] = (request.GET.get('ticket') or '').strip()[:32]
        return render(request, 'psa/workflow_rule_dry_run.html', ctx)

    number = (request.POST.get('ticket') or '').strip()[:32]
    trigger = (request.POST.get('trigger') or rule.trigger or '').strip()
    ctx['ticket_number'], ctx['chosen_trigger'] = number, trigger
    if trigger not in triggers:
        messages.error(request, 'Choose an event this rule listens to.')
        return render(request, 'psa/workflow_rule_dry_run.html', ctx, status=400)
    ticket = get_object_or_404(tickets, ticket_number=number)
    if not workflow_access.can_edit_org(request.user, ticket.organization_id):
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission for this customer.")
    ctx['result'] = workflow_dry_run.dry_run(rule, ticket, trigger, user=request.user)
    AuditLog.log(
        user=request.user, action='read', organization=ticket.organization,
        object_type='psa.WorkflowRule', object_id=rule.pk, object_repr=rule.name[:255],
        description=f'Workflow rule dry run on ticket {ticket.ticket_number} ({trigger}); nothing was changed',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'dry_run': True, 'ticket': ticket.ticket_number, 'trigger': trigger},
    )
    return render(request, 'psa/workflow_rule_dry_run.html', ctx)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_rule_delete(request, pk):
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    item = _workflow_rule_for_edit(request, pk)
    name = item.name
    item.delete()
    messages.success(request, f'Deleted "{name}".')
    return redirect('psa:workflow_rule_list')


# ---------------------------------------------------------------------------
# Dispatch board — weekly grid of assigned tickets per tech
# ---------------------------------------------------------------------------


def _dispatch_priority_key(ticket):
    """
    Phase 11.1: dispatch sort key — most urgent first.

    Combines (a) the priority's ``sort_order`` (lower = higher priority;
    P1 typically 0) and (b) the soonest applicable due timestamp. Tickets
    with no due date sink to the bottom within their priority band via
    a sentinel "has-no-due" flag in the sort tuple (avoids needing a
    far-future datetime sentinel and the tz-handling that goes with it).
    """
    sort_order = ticket.priority.sort_order if ticket.priority_id else 9999
    due = ticket.resolution_due_at or ticket.first_response_due_at
    # Tuple: (priority, no_due_flag, due). False sorts before True so
    # tickets WITH a due date come first within the priority band.
    return (sort_order, due is None, due)


def _dispatch_conflicts(tech_user, ticket):
    """
    Phase 11.2: returns a list of one-line conflict warnings for
    assigning ``ticket`` to ``tech_user``. Empty list = no conflicts.
    The caller (dispatch_assign / dispatch_board) decides whether to
    block, warn, or pass through.

    Conflicts checked:
      - **PTO**: approved ``resourcing.LeaveRequest`` covering the
        ticket's due date.
      - **Calendar overlap**: another open ticket already assigned to
        the same tech with a due date inside a ±2-hour window.
    """
    warnings = []
    if tech_user is None:
        return warnings

    due = ticket.resolution_due_at or ticket.first_response_due_at
    if due is None:
        return warnings  # no due date → no schedulable conflict

    # PTO check via resourcing.LeaveRequest. Wrapped in try/except so the
    # poller / dispatch view doesn't break if resourcing isn't installed
    # in a slim deployment.
    try:
        from resourcing.models import LeaveRequest
        from resourcing.shifts import user_tz
        # Leave is booked on the technician's local days, as the router reads it.
        target_date = due.astimezone(user_tz(tech_user)).date()
        if LeaveRequest.is_user_on_leave(tech_user, target_date):
            warnings.append(
                f'PTO conflict: {tech_user.username} is on approved leave on '
                f'{target_date.isoformat()}'
            )
    except Exception:  # noqa: BLE001 — resourcing may be absent
        pass

    # Shift schedule: a technician with a weekly schedule who is not on a
    # shift when the ticket is due. Technicians without one are not checked.
    try:
        from resourcing.shifts import has_schedule, shift_at, user_tz
        local_due = due.astimezone(user_tz(tech_user))
        if has_schedule(tech_user, on=local_due.date()) and shift_at(tech_user, due) is None:
            warnings.append(
                f'Shift conflict: {tech_user.username} has no scheduled shift at '
                f'{local_due.strftime("%a %H:%M")}'
            )
    except Exception:  # noqa: BLE001 — resourcing may be absent
        pass

    # Calendar overlap. Window = ±2 hours. Excludes the ticket itself
    # and any closed/cancelled tickets.
    from datetime import timedelta
    overlap_start = due - timedelta(hours=2)
    overlap_end = due + timedelta(hours=2)
    other_qs = (
        Ticket.objects
        .filter(assigned_to=tech_user)
        .exclude(pk=ticket.pk)
        .filter(status__is_terminal=False)
        .select_related('status')
    )
    for other in other_qs:
        other_due = other.resolution_due_at or other.first_response_due_at
        if other_due and overlap_start <= other_due <= overlap_end:
            warnings.append(
                f'Calendar conflict: {tech_user.username} also on '
                f'{other.ticket_number} due {other_due.strftime("%H:%M %Z")}'.rstrip()
            )
    return warnings


def _dispatch_geo(rows, open_unassigned):
    """Attach `position` to each technician row and return ({ticket_pk:
    'tech · 3.1 mi · ~8 min'}, enabled). Straight-line estimates only; never
    raises."""
    try:
        from field_ops import geo_dispatch
        cfg = geo_dispatch.load_settings()
        if not cfg.enabled:
            return {}, False
        techs = [r['tech'] for r in rows if r['is_tech']]
        pos = geo_dispatch.positions(techs, cfg=cfg)
        for r in rows:
            r['position'] = pos.get(r['tech'].pk)
        located = [r['tech'] for r in rows if r.get('position') is not None]
        out = {}
        if located:
            for t in open_unassigned[:200]:
                point = geo_dispatch.site_point(t)
                if point is None:
                    continue
                best = min(((u, geo_dispatch.estimate(pos[u.pk], point, cfg)) for u in located),
                           key=lambda r: (r[1].distance_km, r[0].pk))
                out[t.pk] = f'{best[0].username} · {best[1].label}'
        return out, True
    except Exception:  # noqa: BLE001 — geo is advisory
        logger.exception('dispatch geo lookup failed')
        return {}, False


@login_required
@require_psa_enabled
def dispatch_travel(request, ticket_number):
    """JSON travel estimates from each technician's last shared position to
    the ticket's site. Staff dispatchers only. Straight-line by default; with
    `?road=1` and a routing server configured by the administrator, the five
    nearest are refined through it. Never exposed to customers."""
    _staff_or_403(request)
    org = get_request_organization(request)
    qs = Ticket.objects.select_related('organization', 'site')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    if not _can_assign(request, ticket.organization):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Not allowed to dispatch this ticket.')
    from field_ops import geo_dispatch
    cfg = geo_dispatch.load_settings()
    if not cfg.enabled:
        return JsonResponse({'enabled': False, 'site': None, 'technicians': []})
    from psa.visibility import msp_technicians
    ranked, missing, point = geo_dispatch.nearest(ticket, list(msp_technicians()), cfg=cfg)
    if point is None:
        return JsonResponse({'enabled': True, 'site': None, 'technicians': [],
                             'error': 'The ticket has no site with coordinates.'})
    road = request.GET.get('road') == '1'
    pos = geo_dispatch.positions([u for u, _ in ranked], cfg=cfg) if road else {}
    out = []
    for i, (u, est) in enumerate(ranked):
        if road and i < 5:
            est = geo_dispatch.road_estimate(pos[u.pk], point, cfg)
        out.append({'user_id': u.pk, 'username': u.username, **est.as_dict()})
    AuditLog.log(user=request.user, action='read', organization=ticket.organization,
                 object_type='psa.Ticket', object_id=ticket.pk, object_repr=ticket.ticket_number,
                 description=f'Travel estimates viewed for {ticket.ticket_number}'
                             + (' (road estimates)' if road else ''), path=request.path)
    return JsonResponse({'enabled': True, 'site': point[2], 'technicians': out,
                         'without_position': len(missing)})


@login_required
@require_psa_enabled
def dispatch_board(request):
    """
    Dispatch console (Phase 114): technicians against a date range in Day, Work
    week, Week, Two weeks, Month or Agenda view, appointments as blocks, due
    dates as markers, and a ticket queue on the right (unassigned, assigned
    but unscheduled, overdue, due today, upcoming, SLA at risk, scheduled
    outside the range). Data: psa.dispatch_board.build; changes go through
    psa.dispatch (scheduling) and psa:dispatch_assign (assignment only).

    Technicians only: it lists every ticket of the customers the viewer holds
    tickets_view for (internal ones too) and the technicians' workload.
    Context kept from the earlier board: rows (tech, is_tech), overdue,
    sla_burn, unassigned_by_day (one lane: the unassigned queue),
    unassigned_open_count, skill_rankings, nearest_by_ticket, geo_enabled.
    """
    _staff_or_403(request)
    from datetime import timedelta
    from django.db.models import Q
    from core.models import Organization
    from . import dispatch_board as db
    from . import ticket_workspace as tw
    from .my_work import open_q

    org = get_request_organization(request)
    can_assign = _can_assign(request, org)
    prefs = db.params_from_request(request)
    board = db.build(request, prefs, can_assign=can_assign, org=org)
    rows = board['rows']
    queue = board['queue']
    queue_tickets = []
    seen = set()
    tabs_of = {}
    for key, _label in db.QUEUE_TABS:
        for t in queue[key]:
            tabs_of.setdefault(t.pk, []).append(key)
            if t.pk not in seen:
                seen.add(t.pk)
                queue_tickets.append(t)
    for t in queue_tickets:
        t.queue_tabs = ' '.join(tabs_of[t.pk])
        t.next_appointment = board['next_appt'].get(t.pk)

    # Geo-aware dispatch (opt-in per technician, off unless switched on).
    nearest_by_ticket, geo_enabled = {}, False
    if can_assign:
        nearest_by_ticket, geo_enabled = _dispatch_geo(rows, [t for t in queue['unassigned']])

    # Phase 2.3 — skill ranking for the queue's cards (advisory).
    skill_rankings = {}
    if can_assign and queue_tickets:
        try:
            from resourcing.views import RankingFacts, rank_techs_for_ticket
            facts = RankingFacts(pool=board.get('technician_pool'))
            skill_rankings = {t.pk: rank_techs_for_ticket(t, facts=facts)[:5] for t in queue_tickets[:200]}
        except Exception:  # noqa: BLE001 — advisory
            skill_rankings = {}

    technicians = tw.decorate_assign(request, queue['unassigned']) if can_assign else []
    unassigned_qs = _scoped_ticket_qs(request).filter(open_q(), assigned_to__isnull=True)
    unassigned_url = reverse('psa:ticket_list') + '?view=unassigned'
    if org is not None:
        unassigned_qs = unassigned_qs.filter(organization=org)
        unassigned_url += f'&client={org.pk}'

    rng = board['range']
    axis = board['axis']
    if rng.view == 'day':
        for r in rows:
            for c in r['cells']:
                c.blocks = []
                for a in c.appointments:
                    pos = db.place_in_axis(a.start, a.end, c.day, axis)
                    if pos:
                        c.blocks.append({'a': a, 'left': pos[0], 'width': pos[1]})
                c.free = []
                for w0, w1 in c.windows:
                    pos = db.place_in_axis(w0, w1, c.day, axis)
                    if pos:
                        c.free.append({'left': pos[0], 'width': pos[1]})
                c.break_blocks = []
                for (b0, b1), label in zip(c.breaks, c.break_labels):
                    pos = db.place_in_axis(b0, b1, c.day, axis)
                    if pos:
                        c.break_blocks.append({'left': pos[0], 'width': pos[1], 'label': label})
    month_weeks = []
    if rng.view == 'month':
        by_day = {}
        for a in board['appointments']:
            by_day.setdefault(timezone.localtime(a.start).date(), []).append(a)
        start = rng.start - timedelta(days=rng.start.weekday())
        d = start
        while d <= rng.end or d.weekday() != 0:
            if d.weekday() == 0:
                month_weeks.append([])
            if prefs['weekends'] or d.weekday() < 5:
                month_weeks[-1].append({'day': d, 'in_month': d.month == rng.start.month,
                                        'appointments': by_day.get(d, [])})
            d += timedelta(days=1)
    agenda = []
    if rng.view == 'agenda':
        by_day = {}
        for a in board['appointments']:
            by_day.setdefault(timezone.localtime(a.start).date(), []).append(a)
        due_by_day = {}
        for r in rows:
            for c in r['cells']:
                for t in c.due:
                    due_by_day.setdefault(c.day, []).append(t)
        agenda = [{'day': d, 'appointments': by_day.get(d, []), 'due': due_by_day.get(d, [])}
                  for d in rng.days]

    # Data for the scheduling dialog and the quick-view drawer.
    tickets_json = {}
    for t in queue_tickets + [a.ticket for a in board['appointments']]:
        if t.ticket_number in tickets_json:
            continue
        due = t.resolution_due_at or t.first_response_due_at
        tickets_json[t.ticket_number] = {
            'number': t.ticket_number, 'subject': t.subject, 'customer': t.organization.name,
            'org': t.organization_id,
            'priority': t.priority.code if t.priority_id else '', 'status': t.status.name if t.status_id else '',
            'priority_id': t.priority_id or 0, 'status_id': t.status_id or 0,
            'assignee': t.assigned_to_id or 0, 'site': t.site_id or 0,
            'site_name': t.site.name if t.site_id else '',
            'due': due.isoformat() if due else '', 'url': reverse('psa:ticket_detail', args=[t.ticket_number]),
            'description': (t.description or '')[:400],
            'suggest': [{'id': r['user'].pk, 'name': r['user'].username, 'score': r['score'],
                         'reasons': list(r.get('reasons', []))[:3]}
                        for r in skill_rankings.get(t.pk, [])] if can_assign else [],
            'nearest': nearest_by_ticket.get(t.pk, ''),
        }
    appts_json = {a.pk: {'id': a.pk, 'ticket': a.ticket.ticket_number, 'technician': a.technician_id or 0,
                         'start': timezone.localtime(a.start).isoformat(),
                         'end': timezone.localtime(a.end).isoformat(), 'mode': a.mode, 'site': a.site_id or 0,
                         'notes': a.notes, 'version': a.version, 'status': a.status,
                         # 115.9: checklist progress and visit preparation (annotated, no extra query).
                         'steps': [getattr(a, 'si_steps_done', 0), getattr(a, 'si_steps_total', 0)],
                         'prep': getattr(a, 'si_prep_id', None) or 0}
                  for a in board['appointments']}
    sites = {}
    org_ids = {t.organization_id for t in queue_tickets} | {a.organization_id for a in board['appointments']}
    if org_ids:
        from locations.models import Location
        for loc in (Location.objects.filter(Q(organization_id__in=org_ids) | Q(organization__isnull=True))
                    .only('id', 'name', 'organization_id').order_by('name')[:1000]):
            sites.setdefault(loc.organization_id or 0, []).append({'id': loc.pk, 'name': loc.name})
    # Filter choices, and the quick view's status and priority lists (114.6).
    # Closing goes through the ticket page's close-out (summary, checklist).
    from .models import TicketPriority, TicketStatus
    priorities = list(TicketPriority.objects.order_by('sort_order'))
    statuses = list(TicketStatus.objects.filter(is_terminal=False).order_by('name'))
    board_json = {
        'priorities': [{'id': p.pk, 'label': f'{p.code} {p.name}'.strip()} for p in priorities],
        'statuses': [{'id': st.pk, 'label': st.name} for st in statuses],
        'tickets': tickets_json, 'appointments': appts_json, 'sites': sites,
        'technicians': [{'id': r['tech'].pk, 'name': r['name'], 'is_tech': r['is_tech']} for r in rows],
        'view': rng.view, 'axis': list(axis), 'start': rng.start.isoformat(), 'end': rng.end.isoformat(),
        'can_assign': can_assign, 'stamp': timezone.now().isoformat(),
        'urls': {
            'create': reverse('psa:dispatch_appointment_create'),
            'update': reverse('psa:dispatch_appointment_update', args=[0]),
            'unschedule': reverse('psa:dispatch_appointment_unschedule', args=[0]),
            'undo': reverse('psa:dispatch_appointment_undo', args=[0]),
            'assign': reverse('psa:dispatch_assign'), 'changes': reverse('psa:dispatch_changes'),
            'prefs': reverse('psa:dispatch_prefs'),
            'action': reverse('psa:ticket_quick_action', args=['__T__']),
            'visit_prepare': reverse('service_intelligence:visit_prepare', args=['__T__', 0]),
            'visit_sheet': reverse('service_intelligence:visit_sheet', args=['__T__', 0]),
        },
        'prefs': {'queue_width': prefs['queue_width'], 'queue_open': prefs['queue_open']},
    }

    from django.http import QueryDict
    base_q = QueryDict(mutable=True)
    for key in ('view', 'start', 'end'):
        if request.GET.get(key) and (key == 'view' or rng.view == 'custom'):
            base_q[key] = request.GET[key]
    if prefs['q']:
        base_q['q'] = prefs['q']

    def nav_url(d):
        q = base_q.copy()
        q['date'] = d.isoformat()
        if rng.view == 'custom':
            span = rng.span
            q['start'] = d.isoformat()
            q['end'] = (d + timedelta(days=span - 1)).isoformat()
        return '?' + q.urlencode()

    # Customer filter choices: the customers already on the board (no query),
    # plus any still selected in the filter.
    seen_orgs = {t.organization_id: t.organization for t in queue_tickets}
    seen_orgs.update({a.organization_id: a.ticket.organization for a in board['appointments']})
    missing = set(prefs['client']) - set(seen_orgs)
    if missing:
        seen_orgs.update({o.pk: o for o in Organization.objects.filter(pk__in=missing)})
    clients = sorted(seen_orgs.values(), key=lambda o: o.name.lower())

    today = board['today']
    monday = today - timedelta(days=today.weekday())
    filters_active = any(prefs[k] for k in ('tech', 'team', 'client', 'priority', 'status', 'mode', 'sla')) \
        or bool(prefs['q']) or bool(prefs.get('site')) or prefs['hide_idle']
    from urllib.parse import urlencode as _urlencode
    from . import ticket_filters as tf
    list_query = _urlencode(tf.to_query({
        'client': prefs['client'], 'site': [prefs['site']] if prefs.get('site') else [],
        'status': prefs['status'], 'priority': prefs['priority'], 'sla': prefs['sla']}))
    ctx = {
        'sla_states': tf.SLA_STATES, 'list_query': list_query,
        'board': board, 'range': rng, 'prefs': prefs, 'board_tz': timezone.get_current_timezone_name(), 'views': db.VIEWS, 'queue_tabs': [
            {'key': k, 'label': lbl, 'count': board['queue_totals'][k], 'shown': len(queue[k])}
            for k, lbl in db.QUEUE_TABS],
        'queue_limit': db.QUEUE_LIMIT, 'open_scan_capped': board['open_scan_capped'],
        'open_scan_limit': db.OPEN_SCAN_LIMIT,
        'queue_tickets': queue_tickets, 'queue_sorts': db.QUEUE_SORTS, 'card_fields': db.CARD_FIELDS,
        'densities': db.DENSITIES, 'summary': board['summary'], 'groups': board['groups'],
        'teams': board['teams'], 'overlapping': board['overlapping'], 'axis_hours': list(range(axis[0], axis[1])),
        'month_weeks': month_weeks, 'agenda': agenda, 'filters_active': filters_active,
        # Not 'nav': base.html's {% nav_state as nav %} overwrites that name.
        'dnav': {'prev': nav_url(rng.prev), 'next': nav_url(rng.next), 'today': nav_url(today),
                'this_week': f'?view=week&date={monday.isoformat()}',
                'next_week': f'?view=week&date={(monday + timedelta(days=7)).isoformat()}',
                'prev_week': f'?view=week&date={(monday - timedelta(days=7)).isoformat()}'},
        'priorities': priorities,
        'statuses': statuses,
        'clients': clients,
        'board_json': board_json,
        # Kept from the earlier board (tests, other callers).
        'technicians': technicians, 'unassigned_open_count': unassigned_qs.count(),
        'unassigned_url': unassigned_url, 'days': rng.days, 'rows': rows,
        'unassigned_by_day': [queue['unassigned']], 'unassigned_other': [],
        'overdue': queue['overdue'], 'sla_burn': queue['sla_risk'], 'can_assign': can_assign,
        'skill_rankings': skill_rankings, 'nearest_by_ticket': nearest_by_ticket, 'geo_enabled': geo_enabled,
    }
    template = 'psa/_dispatch_board_body.html' if request.GET.get('partial') == '1' else 'psa/dispatch_board.html'
    return render(request, template, ctx)


@login_required
@require_psa_enabled
def dispatch_changes(request):
    """Whether anything on the board changed since `since` (ISO time): an
    appointment or a ticket in the viewer's scope. The board polls this and
    reloads only its body when something did."""
    _staff_or_403(request)
    from datetime import datetime as _dt
    from accounts.permission_utils import filter_by_org_perm
    from .models import TicketAppointment
    try:
        since = _dt.fromisoformat(request.GET.get('since', ''))
    except ValueError:
        return JsonResponse({'changed': True, 'stamp': timezone.now().isoformat()})
    if timezone.is_naive(since):
        since = timezone.make_aware(since)
    tickets = filter_by_org_perm(Ticket.objects.all(), request.user, 'tickets_view')
    org = get_request_organization(request)
    if org is not None:
        tickets = tickets.filter(organization=org)
    from .models import TicketChecklistItem
    changed = (TicketAppointment.objects.filter(updated_at__gt=since, ticket__in=tickets).exists()
               or tickets.filter(updated_at__gt=since).exists()
               # 115.9: cards show checklist progress.
               or TicketChecklistItem.objects.filter(updated_at__gt=since, ticket__in=tickets).exists())
    return JsonResponse({'changed': changed, 'stamp': timezone.now().isoformat()})


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def dispatch_prefs(request):
    """Save the viewer's own board display settings (queue width, queue open)."""
    _staff_or_403(request)
    from . import dispatch_board as db
    db.save_prefs(request.user, {k: request.POST[k] for k in ('queue_width', 'queue_open', 'queue', 'density')
                                 if k in request.POST})
    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# Phase 8 — Invoices + Payments + Accounting integration handoff
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def invoice_list(request):
    from .models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.select_related('client_org', 'created_by')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    # Same rule as the invoice page: only invoices whose billed customer (or
    # booking customer) the user holds billing_view_invoices for, and for a
    # customer user only their own customers.
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(request.user, 'billing_view_invoices')
    if allowed is not None:
        qs = qs.filter(models.Q(client_org_id__in=allowed) | models.Q(organization_id__in=allowed))
    qs = _invoices_for_customer(request, qs)
    status = request.GET.get('status')
    if status in {'draft', 'sent', 'partial', 'paid', 'overdue', 'void'}:
        qs = qs.filter(status=status)
    # Billed-customer filter and search (saved views:
    # core.workspace SAVED_VIEW_LISTS['invoices']). Choices come from the
    # already-scoped list, so a filter can only hide rows.
    client_ids = set(qs.values_list('client_org_id', flat=True).distinct()) - {None}
    client = request.GET.get('client') or ''
    if client.isdigit() and int(client) in client_ids:
        qs = qs.filter(client_org_id=int(client))
    else:
        client = ''
    q = (request.GET.get('q') or '').strip()[:100]
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(invoice_number__icontains=q) | Q(title__icontains=q))
    clients = []
    if len(client_ids) > 1:
        from core.models import Organization
        clients = list(Organization.objects.filter(pk__in=client_ids).order_by('name').values('pk', 'name'))
    return render(request, 'psa/invoice_list.html', {
        'invoices': qs.order_by('-invoice_date', '-created_at')[:200],
        'status_filter': status or '',
        'client_filter': client,
        'clients': clients,
        'q': q,
        'has_filters': bool(status or client or q),
    })


def _invoices_for_customer(request, qs):
    """Customer users reach only invoices billed to their own customers,
    whatever customer (or Global View) the session is on. MSP staff
    are bounded by their reach (117.1)."""
    if _is_msp_staff(request):
        reach = _staff_reach(request)
        if reach is None:
            return qs
        from django.db.models import Q
        return qs.filter(Q(client_org_id__in=reach) | Q(organization_id__in=reach))
    return qs.filter(client_org_id__in=_member_org_ids(request))


def _require_invoice_view(request, invoice):
    """403 unless the user holds `billing_view_invoices` for the customer
    billed (or the customer the invoice is booked under). Superusers, and
    MSP staff without a global role, keep the access they always had
    (accounts.permission_utils.orgs_with_perm)."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_view_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_view_invoices')):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")


def _require_invoice_flag(request, invoice, flag):
    """403 unless the user holds `flag` for the customer billed (or the
    customer the invoice is booked under); `_require_invoice_view`'s rule
    for the other billing flags."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, flag)
            or has_perm_for_org(request.user, invoice.organization_id, flag)):
        raise PermissionDenied(f"You don't have the '{flag}' permission for this customer.")


@login_required
@require_psa_enabled
def invoice_detail(request, pk):
    from .models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.select_related('client_org', 'source_quote', 'source_ticket', 'source_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_view(request, item)
    from . import doc_views
    from .billing import integrity, presentation
    from .visibility import is_msp_staff
    staff = is_msp_staff(request.user) or request.user.is_superuser
    return render(request, 'psa/invoice_detail.html', {
        'item': item,
        'line_items': item.line_items.all(),
        'present': presentation.build(item, detail=True),
        'brand': presentation.branding(item),
        'payments': item.payments.all(),
        'doc_progress': doc_views.progress(item, 'invoice') if is_msp_staff(request.user) else None,
        # Phase 102.10-102.16: line provenance, changes since the last
        # invoice, review flags and approval history (MSP staff only).
        'integrity': integrity.invoice_panel(item) if staff else None,
    })


def _queue_accounting_change(request, invoice):
    """Phase 71.4: a pushed invoice that changed (edited while draft, or
    voided) is queued for the accounting system. Best effort: queuing never
    blocks the save; the sync queue page shows what is waiting."""
    if not invoice.accounting_external_id:
        return
    try:
        from integrations.services.accounting_queue import on_invoice_changed
        job = on_invoice_changed(invoice, user=request.user)
    except Exception:
        logger.exception('could not queue accounting change for invoice %s', invoice.pk)
        return
    if job is not None:
        messages.info(request, f'{job.get_kind_display()} of {invoice.invoice_number} queued for the '
                               f'accounting system.')


# Statuses in which an invoice has left draft: its amounts are fixed and
# change only through a credit memo or a payment.
_INVOICE_LOCKED_STATUSES = ('sent', 'partial', 'paid', 'overdue', 'void')


def _parse_decimal(raw, default):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(raw).strip()) if str(raw or '').strip() else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _parse_line_decimal(raw, current, malformed, label):
    """A line's quantity or price: blank → `current`, malformed → `current`
    (noted in `malformed`), otherwise the posted value."""
    from decimal import Decimal, InvalidOperation
    text = str(raw or '').strip()
    if not text:
        return current
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        value = None
    if value is None or not value.is_finite():
        if malformed is not None:
            malformed.append(label)
        return current
    return value


def _sync_invoice_lines(invoice, descs, qtys, prices, ids, malformed=None, item_refs=None, actor=None):
    """Apply the invoice form's line rows to `invoice` by line id.

    A row carrying the id of one of this invoice's lines updates that line in
    place (source, source_id, is_taxable and gl_account_code untouched). A row
    with no id — or an id that is not this invoice's — becomes a new manual
    line. Lines whose id no row carries, or whose row was blanked, are
    deleted. A quantity or price that is blank or not a number keeps the
    line's saved value (1 and 0 for a new line).
    """
    from decimal import Decimal
    from .models import InvoiceLineItem
    from pricing import catalog as _catalog
    existing = {li.pk: li for li in invoice.line_items.all()}
    kept = set()
    n = len(descs)
    qtys = list(qtys) + [''] * (n - len(qtys))
    prices = list(prices) + [''] * (n - len(prices))
    ids = list(ids) + [''] * (n - len(ids))
    # 68.3: the item picker posts li_item per row. Not posted: links untouched.
    refs_posted = bool(item_refs)
    refs = list(item_refs or []) + [''] * (n - len(item_refs or []))

    def _link(line, ref):
        """Set / change / clear the line's price book item; an unchanged
        link keeps its snapshot (nothing re-prices a line)."""
        if not refs_posted:
            return
        ref = (ref or '').strip()
        if not ref:
            if line.price_book_item_id:
                _catalog.clear_link(line)
            return
        if line.price_book_item_id and str(line.price_book_item_id) == ref:
            return
        pbi = _catalog.item_for_client(ref, invoice.client_org)
        if pbi is None:
            if malformed is not None:
                malformed.append('price book item')
            return
        _catalog.link_line(line, pbi, invoice.client_org)

    for i, (d, q, p, raw_id, ref) in enumerate(zip(descs, qtys, prices, ids, refs)):
        d = (d or '').strip()
        if not d:
            continue
        try:
            line_id = int(raw_id)
        except (TypeError, ValueError):
            line_id = None
        line = existing.get(line_id)
        qty = _parse_line_decimal(q, line.quantity if line is not None else Decimal('1'),
                                  malformed, 'line quantity')
        price = _parse_line_decimal(p, line.unit_price if line is not None else Decimal('0'),
                                    malformed, 'line unit price')
        if line is not None and line_id not in kept:
            if actor is not None and (line.quantity != qty or line.unit_price != price):
                # Phase 102.10: a hand change to a line's quantity or price
                # stays visible on the line's provenance.
                from .billing.integrity import record_line_edit
                record_line_edit(line, actor, line.quantity, line.unit_price, qty, price)
            line.sort_order = i
            line.description = d[:300]
            line.quantity = qty
            line.unit_price = price
            _link(line, ref)
            line.save(update_fields=['sort_order', 'description',
                                     'quantity', 'unit_price', 'price_book_item', 'unit_cost',
                                     'list_price_snapshot', 'price_source', 'price_resolved_at',
                                     'provenance'])
            kept.add(line_id)
        else:
            new_line = InvoiceLineItem(
                invoice=invoice, sort_order=i, description=d[:300],
                quantity=qty, unit_price=price, source='manual')
            if actor is not None:
                from .billing.integrity import manual_snapshot
                new_line.provenance = manual_snapshot(actor)
            _link(new_line, ref)
            new_line.save()
    stale = [pk for pk in existing if pk not in kept]
    if stale:
        InvoiceLineItem.objects.filter(invoice=invoice, pk__in=stale).delete()


def _invoice_form_locked_post(request, item, render_form):
    """POST to the invoice form for an invoice no longer in draft.

    Accepts a status change and internal notes; refuses everything else
    (client, title, dates, currency, tax, line items) so a sent or paid
    invoice cannot be rewritten after the customer has it. Fields the form
    renders read-only are simply not posted; a field that *is* posted with a
    different value is an attempted change and the whole save is refused.
    Every accepted change is audit-logged with before and after values.
    """
    from decimal import Decimal
    post = request.POST
    attempted = []

    def _differs(name, current):
        if name not in post:
            return False
        return (post.get(name) or '').strip() != (current or '').strip()

    checks = [
        ('client_org_id', str(item.organization_id)),
        ('client_org', str(item.client_org_id)),
        ('title', item.title),
        ('description', item.description),
        ('invoice_date', item.invoice_date.isoformat() if item.invoice_date else ''),
        ('due_date', item.due_date.isoformat() if item.due_date else ''),
        ('currency', item.currency),
    ]
    attempted += [name for name, cur in checks if _differs(name, cur)]
    if 'tax_rate' in post and _parse_decimal(post.get('tax_rate'), '0') != Decimal(str(item.tax_rate or 0)):
        attempted.append('tax_rate')
    if 'li_description' in post:
        posted = [
            ((d or '').strip()[:300], _parse_decimal(q, '1'), _parse_decimal(p, '0'))
            for d, q, p in zip(post.getlist('li_description'),
                               post.getlist('li_quantity'),
                               post.getlist('li_unit_price'))
            if (d or '').strip()
        ]
        current = [(li.description, Decimal(str(li.quantity)), Decimal(str(li.unit_price)))
                   for li in item.line_items.all()]
        if posted != current:
            attempted.append('line items')

    if attempted:
        messages.error(
            request,
            f'{item.invoice_number} is {item.get_status_display().lower()}; '
            f'{", ".join(attempted)} can no longer be changed. Issue a credit '
            f'memo or record a payment instead.')
        return render_form()

    new_status = post.get('status') or item.status
    if new_status not in dict(item.STATUS_CHOICES):
        new_status = item.status
    if new_status != item.status:
        if new_status == 'draft':
            messages.error(request, f'{item.invoice_number} has left draft and cannot be moved back to it.')
            return render_form()
        if item.status == 'void':
            messages.error(request, f'{item.invoice_number} is void; its status cannot be changed.')
            return render_form()

    new_notes = (post.get('notes') or '').strip() if 'notes' in post else item.notes
    changes = []
    if new_status != item.status:
        changes.append(f'status {item.status} → {new_status}')
    if new_notes != (item.notes or ''):
        changes.append(f'notes {item.notes!r} → {new_notes!r}')
    if changes:
        before = {'status': item.status, 'notes': item.notes}
        status_changed = item.status != new_status
        item.status = new_status
        item.notes = new_notes
        item.save(update_fields=['status', 'notes', 'updated_at'])
        if status_changed and new_status == 'void':
            _queue_accounting_change(request, item)
        AuditLog.log(
            user=request.user, action='update',
            organization=item.organization,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'Updated invoice {item.invoice_number}: ' + '; '.join(changes),
            ip_address=_client_ip(request), path=request.path,
            extra_data={'before': before,
                        'after': {'status': item.status, 'notes': item.notes}},
        )
    messages.success(request, f'Saved {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def invoice_form(request, pk=None):
    from .models import Invoice
    from core.models import Organization, SystemSetting
    from datetime import date as _date
    from .billing.presentation import LAYOUTS
    # Creating or editing an invoice needs `billing_send_invoices` (there is
    # no separate invoice-edit flag) for its customer; customer users reach
    # only their own customers' invoices.
    from accounts.permission_utils import has_perm_for_org, orgs_with_perm
    may_bill = orgs_with_perm(request.user, 'billing_send_invoices')
    if pk:
        item = get_object_or_404(
            _invoices_for_customer(request, _for_customer(request, Invoice.objects.all())), pk=pk)
        _require_invoice_flag(request, item, 'billing_send_invoices')
        org = item.organization
    else:
        if may_bill is not None and not may_bill:
            raise PermissionDenied("You don't have the 'billing_send_invoices' permission.")
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')
    if may_bill is not None:
        client_orgs = client_orgs.filter(pk__in=may_bill)

    # An invoice that has gone to the customer (or been voided) is a record,
    # not a draft: its amounts and details change only through a credit memo
    # or a payment. The form still accepts a status change (marking it paid
    # by hand, voiding it) and internal notes, each audit-logged.
    locked = item is not None and item.status in _INVOICE_LOCKED_STATUSES

    def _render(selected_org_id=None):
        settings = SystemSetting.get_settings()
        default_tax_rate = settings.psa_default_tax_rate if not item else item.tax_rate
        default_currency = settings.psa_default_currency if not item else item.currency
        return render(request, 'psa/invoice_form.html', {
            'item': item,
            'locked': locked,
            'client_orgs': client_orgs,
            'status_choices': Invoice.STATUS_CHOICES,
            'line_items': item.line_items.select_related('price_book_item') if item else [],
            'default_tax_rate': default_tax_rate,
            'default_currency': default_currency,
            'presentation_choices': LAYOUTS,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST' and locked:
        return _invoice_form_locked_post(request, item, _render)

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this invoice.')
            return _render()

        # On an edit, a POST that does not carry the title or client keeps
        # the saved ones; posting either blank is still refused.
        title = (request.POST.get('title', item.title if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not title or not client_org_id:
            messages.error(request, 'Title and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        if not (has_perm_for_org(request.user, client_org, 'billing_send_invoices')
                or has_perm_for_org(request.user, item_org, 'billing_send_invoices')):
            raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")

        if item is None:
            item = Invoice(organization=item_org, client_org=client_org, title=title,
                           invoice_date=_date.today(), created_by=request.user)
        else:
            item.organization = item_org
            item.client_org = client_org
            item.title = title
        # A field the POST does not carry keeps the saved value; a malformed
        # one keeps it too and is reported. Only a field posted blank clears
        # (see psa/form_fields.py).
        from decimal import Decimal
        from .form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        # Only drafts reach this path (see `locked` above). The invoice is
        # saved as a draft first and moved to the requested status only after
        # its totals — and so the approval gate — have been re-evaluated.
        requested_status = f.choice('status', 'draft', dict(Invoice.STATUS_CHOICES))
        item.status = 'draft'
        item.invoice_date = f.date('invoice_date', item.invoice_date, blank=item.invoice_date)
        item.due_date = f.date('due_date', item.due_date, blank=None)
        if pk:
            default_currency = item.currency or 'USD'
            default_tax = item.tax_rate
        else:
            _settings = SystemSetting.get_settings()
            default_currency = getattr(_settings, 'psa_default_currency', None) or 'USD'
            from tax.document_hooks import default_tax_rate
            default_tax = default_tax_rate(item_org)
        item.currency = (f.text('currency', default_currency) or default_currency)[:8]
        item.tax_rate = f.decimal('tax_rate', default_tax, minimum=Decimal('0'), maximum=Decimal('1'))
        item.notes = f.text('notes', item.notes or '')
        from .billing.presentation import LAYOUT_KEYS
        item.presentation = f.choice('presentation', item.presentation or '', ('',) + LAYOUT_KEYS)
        total_before = item.total if pk else None
        item.save()

        # Sync line items by id. Lines the form carries back keep their
        # source/source_id (time entry, expense, contract period...), so an
        # edit does not make billed work look unbilled; new rows are manual;
        # rows removed from the form are deleted.
        #
        # No `li_description` at all means the line editor was not submitted:
        # the lines stay as they are. The editor always posts at least one row
        # (removing the last one blanks it), so clearing every line is a
        # single blank row. Columns of different lengths cannot be matched
        # row by row, so such a submission leaves the lines untouched too.
        descs = request.POST.getlist('li_description')
        if descs:
            qtys = request.POST.getlist('li_quantity')
            prices = request.POST.getlist('li_unit_price')
            ids = request.POST.getlist('li_id')
            item_refs = request.POST.getlist('li_item')
            if (len(qtys) != len(descs) or len(prices) != len(descs) or (ids and len(ids) != len(descs))
                    or (item_refs and len(item_refs) != len(descs))):
                f.malformed.append('line items')
            else:
                _sync_invoice_lines(item, descs, qtys, prices, ids, actor=request.user, malformed=f.malformed,
                                    item_refs=item_refs)
        item.recompute_totals()
        from tax.document_hooks import on_document_saved
        on_document_saved(item, request)

        # An approval covers the amount that was approved. If the total moves
        # afterwards, the invoice goes back on hold.
        if (pk and item.approved_at and total_before is not None
                and item.total != total_before):
            item.requires_approval = True
            item.approval_reason = (
                f'Edited after approval (total {total_before} → {item.total})')[:200]
            item.approved_at = None
            item.approved_by = None
            item.save(update_fields=['requires_approval', 'approval_reason',
                                     'approved_at', 'approved_by', 'updated_at'])

        status_note = ''
        if requested_status != 'draft':
            # Voiding never needs approval; anything that bills does.
            from tax.document_hooks import gate_send
            if item.requires_approval and requested_status != 'void':
                messages.error(
                    request,
                    f'{item.invoice_number} requires approval before it can be '
                    f'marked {requested_status} '
                    f'({item.approval_reason or "no reason given"}); saved as draft.')
                status_note = f'; status change to {requested_status} refused (approval pending)'
            elif requested_status != 'void' and not gate_send(item, request):
                # Tax could not be determined (tax.services.finalize_document):
                # never billed at a silent zero.
                status_note = f'; status change to {requested_status} refused (tax not determined)'
            else:
                item.status = requested_status
                fields = ['status', 'updated_at']
                if requested_status == 'sent' and not item.sent_at:
                    item.sent_at = timezone.now()
                    fields.append('sent_at')
                item.save(update_fields=fields)
                status_note = f'; status draft → {requested_status}'
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'{"Updated" if pk else "Created"} invoice {item.invoice_number}{status_note}',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved {item.invoice_number}')
        messages.success(request, f'Saved {item.invoice_number}.')
        if pk:
            _queue_accounting_change(request, item)
        return redirect('psa:invoice_detail', pk=item.pk)

    return _render()


def _ticket_billing_notes(request, info):
    """Tell the person invoicing what was left off and why (Phase 101.4)."""
    if info.get('awaiting_approval'):
        n = len(info['awaiting_approval'])
        messages.warning(request, f'{n} time entr{"y is" if n == 1 else "ies are"} under prepaid hours and '
                                  f'not approved yet; approve the timesheet to invoice '
                                  f'{"it" if n == 1 else "them"}.')
    if info.get('needs_choice'):
        n = len(info['needs_choice'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} an agreement choice '
                                  f'(several agreements cover the date) before invoicing.')
    if info.get('no_rate'):
        n = len(info['no_rate'])
        messages.warning(request, f'{n} time entr{"y has" if n == 1 else "ies have"} no labor rate (no rate '
                                  f'card line and no agreement rate) and {"was" if n == 1 else "were"} left off; '
                                  f'add a rate card line to bill {"it" if n == 1 else "them"}.')
    if info.get('needs_classification'):
        n = len(info['needs_classification'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} classification '
                                  f'(awaiting classification, or "covered" with no agreement) and '
                                  f'{"was" if n == 1 else "were"} left off.')
    if info.get('unused_stock'):
        n = len(info['unused_stock'])
        messages.warning(request, f'{n} reserved stock item{"" if n == 1 else "s"} not marked used '
                                  f'{"was" if n == 1 else "were"} left off; mark {"it" if n == 1 else "them"} '
                                  f'used to bill.')
    if info.get('before_cutoff'):
        n = len(info['before_cutoff'])
        messages.info(request, f'{n} time entr{"y" if n == 1 else "ies"} worked before the billing upgrade '
                               f'{"was" if n == 1 else "were"} invoiced the old way (no agreement: no charge). '
                               f'Tick "include earlier unbilled time" to price them from the rate cards.')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_from_ticket(request, ticket_number):
    """Generate a draft invoice from a ticket's billable time + expenses.

    Bills only work not already on a live invoice, and under a contract with
    an hours allowance bills only the overage — see
    `Ticket.uninvoiced_billing_lines` for the rules.
    """
    org = get_request_organization(request)
    qs = Ticket.objects.select_related('organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    # Same flag as creating an invoice by hand (invoice_form); this path
    # checked none, so any write role could raise invoices.
    _require_org_perm(request, ticket.organization_id, 'billing_send_invoices')
    if org is not None and org.pk != ticket.organization_id:
        _require_org_perm(request, org, 'billing_send_invoices')

    # Phase 102.1: one transaction under the customer's billing lock (and the
    # ticket row), re-reading what is unbilled after taking it; a concurrent
    # writer that billed a line first rolls this one back.
    from .billing.billed import DoubleBilling, draft_ticket_invoice
    include_earlier = request.POST.get('include_before_cutoff') in ('1', 'on', 'true')
    try:
        invoice, info, contract = draft_ticket_invoice(
            ticket, actor=request.user, msp_org=org, include_before_cutoff=include_earlier)
    except DoubleBilling:
        messages.error(request, f'{ticket.ticket_number} was being invoiced at the same time; nothing was added. '
                                'Check its invoices.')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    _ticket_billing_notes(request, info)
    if invoice is None:
        messages.info(
            request,
            f'Nothing to invoice on {ticket.ticket_number}: all billable '
            f'time and expenses are already on an invoice or waiting (see above).')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    if info['covered_minutes']:
        messages.info(
            request,
            f'{info["covered_minutes"] / 60:.2f}h covered'
            + (f' by {contract.name}' if contract else '') + ' (shown at no charge); '
            f'{info["overage_minutes"] / 60:.2f}h billed as overage.')
    messages.success(request, f'Draft invoice {invoice.invoice_number} created from {ticket.ticket_number}. '
                              f'Review it before sending.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def payment_add(request, pk):
    """Record a payment. Needs `billing_record_payments` for the invoice's
    customer; customer users reach only their own customers' invoices."""
    from .models import Invoice, Payment
    from datetime import date as _date
    org = get_request_organization(request)
    qs = _invoices_for_customer(request, _for_customer(request, Invoice.objects.all()))
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(qs, pk=pk)
    _require_invoice_flag(request, invoice, 'billing_record_payments')
    try:
        amount = float(request.POST.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    Payment.objects.create(
        invoice=invoice, amount=amount,
        paid_on=request.POST.get('paid_on') or _date.today(),
        method=request.POST.get('method') or 'ach',
        reference=(request.POST.get('reference') or '')[:120],
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    messages.success(request, f'Payment of {amount:.2f} recorded.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_approve(request, pk):
    """
    Phase 36 v2 (v3.17.228): clear the pre-invoice approval gate. Sets
    `approved_by` + `approved_at`, clears `requires_approval`. Logs the
    action to AuditLog. Restricted to admin/owner roles.
    """
    from .models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    # SR-04: only MSP staff clear the approval gate, never a customer user
    # (even a customer administrator holding the billing flag for their own
    # organization), and not the person who created the invoice while
    # another staff member could approve it instead.
    if not is_msp_staff(request.user):
        raise PermissionDenied('Only MSP staff can approve invoices.')
    _require_invoice_flag(request, item, 'billing_send_invoices')
    _require_invoice_flag(request, item, 'billing_approve_invoices')  # 64.8
    if not item.requires_approval:
        messages.info(request, f'Invoice {item.invoice_number} does not require approval.')
        return redirect('psa:invoice_detail', pk=item.pk)
    self_approval = bool(item.created_by_id and item.created_by_id == request.user.pk)
    if self_approval:
        from django.contrib.auth import get_user_model
        from .visibility import msp_staff_q
        others = (get_user_model().objects.filter(msp_staff_q(), is_active=True)
                  .exclude(pk=request.user.pk).exists())
        if others:
            AuditLog.log(
                user=request.user, action='update',
                organization=org or item.organization,
                object_type='psa.Invoice', object_id=item.pk,
                object_repr=item.invoice_number,
                description=f'Refused: {request.user} tried to approve invoice {item.invoice_number} they created',
                ip_address=_client_ip(request), path=request.path,
            )
            raise PermissionDenied('You created this invoice, so another staff member has to approve it.')
    item.approve(user=request.user)
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=(f'Approved invoice {item.invoice_number} (was: {item.approval_reason or "manual hold"})'
                     + (' — approved by its creator, the only active staff member' if self_approval else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Approved invoice {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


def _tc_queue(user):
    from .billing.ticket_charges import billing_queue
    return billing_queue(user)


def _billing_review_contracts(request):
    from .models import Contract
    org = get_request_organization(request)
    qs = Contract.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not request.user.is_superuser:
        qs = qs.none()
    return qs


@login_required
@require_admin
@require_psa_enabled
def billing_review(request):
    """Phase 36: per-cycle agreement billing review — included hours
    consumed, overage and the draft invoice for every agreement, with
    approve / hold feeding the pre-invoice approval gate."""
    from dateutil.relativedelta import relativedelta
    from . import billing_review as br
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    _require_org_perm(request, get_request_organization(request), 'billing_view_invoices')
    start, end = br.parse_cycle(request.GET.get('period'))
    rows = br.build_rows(br.contracts_for_cycle(_billing_review_contracts(request), start, end), start, end)
    from .billing import queue as bq
    customer = request.GET.get('customer') or ''
    customer = int(customer) if customer.isdigit() else None
    ready_queue = bq.build_queue(request.user, customer=customer)
    state = request.GET.get('state') or ''
    shown = [r for r in rows if not state or r.state == state
             or (state == 'overage' and r.overage_minutes)
             or (state == 'none' and r.invoice is None)]
    return render(request, 'psa/billing_review.html', {
        'rows': shown, 'summary': br.summary(rows), 'cycle_start': start,
        'cycle_end': end - relativedelta(days=1), 'period': f'{start:%Y-%m}',
        'prev_period': f'{start - relativedelta(months=1):%Y-%m}',
        'next_period': f'{end:%Y-%m}', 'state': state,
        # Phase 101.7: tickets sent to billing / flagged on close (per-customer billing_view_invoices).
        'ticket_queue': list(_tc_queue(request.user)[:200]),
        # Phase 102.3: Ready for Billing — the lines of those tickets, account
        # charges and milestones per customer, with approve / hold / exclude / adjust.
        'ready_queue': ready_queue, 'ready_summary': bq.summary(ready_queue),
        'customer_filter': customer,
    })


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def billing_review_decide(request, pk):
    """Approve or hold one agreement's draft invoice from the billing review."""
    from . import billing_review as br
    from .models import Invoice
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    period = (request.POST.get('period') or '')[:7]
    back = redirect(reverse('psa:billing_review') + (f'?period={period}' if period else ''))
    contract_ids = _billing_review_contracts(request).values_list('pk', flat=True)
    invoice = get_object_or_404(Invoice.objects.filter(source_contract_id__in=contract_ids,
                                                       is_credit_memo=False), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    decision = request.POST.get('decision') or ''
    note = (request.POST.get('note') or '').strip()[:150]
    if invoice.status != 'draft':
        messages.error(request, f'{invoice.invoice_number} is already {invoice.get_status_display().lower()}; '
                                'only draft invoices are reviewed here.')
        return back
    if decision == 'approve':
        _require_invoice_flag(request, invoice, 'billing_approve_invoices')  # 64.8
        was = invoice.approval_reason if invoice.requires_approval else ''
        br.approve(invoice, user=request.user)
        description = (f'Approved invoice {invoice.invoice_number} at billing review'
                       + (f' (was: {was})' if was else '') + (f' — {note}' if note else ''))
        messages.success(request, f'Approved {invoice.invoice_number}.')
    elif decision == 'hold':
        reason = br.hold(invoice, user=request.user, note=note)
        description = f'Held invoice {invoice.invoice_number}: {reason}'
        messages.success(request, f'{invoice.invoice_number} is on hold; it cannot be sent until approved.')
    else:
        messages.error(request, 'Pick approve or hold.')
        return back
    AuditLog.log(
        user=request.user, action='update', organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'billing_review', 'decision': decision, 'period': period},
    )
    return back


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_request_approval(request, pk):
    """
    Phase 36 v2 (v3.17.228): manually flag an invoice as requiring
    approval before it can be sent. Used when the threshold-based auto
    flag missed an edge case (e.g. unusual customer, billing dispute).
    """
    from .models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, item, 'billing_send_invoices')
    reason = (request.POST.get('reason') or 'Manual hold').strip()[:200]
    item.requires_approval = True
    item.approval_reason = reason
    item.approved_by = None
    item.approved_at = None
    item.save(update_fields=['requires_approval', 'approval_reason',
                             'approved_by', 'approved_at', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=f'Flagged invoice {item.invoice_number} for approval: {reason}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Invoice {item.invoice_number} flagged for approval.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_credit_memo(request, pk):
    """Phase 27 v3 (v3.17.264): issue a credit memo against this invoice.

    POST fields:
      - reason: optional, captured on the new memo's description
      - amount: optional decimal; when set, creates a single-line lump-sum
                credit. When blank, copies all source line items with
                negated unit_price (full credit).

    Forbidden against credit memos themselves (model raises ValueError).
    """
    from .models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    _require_invoice_flag(request, invoice, 'billing_issue_credit')  # 64.8

    reason = (request.POST.get('reason') or '').strip()[:500]
    amount_raw = (request.POST.get('amount') or '').strip()
    amount = None
    if amount_raw:
        try:
            from decimal import Decimal as _D
            amount = _D(amount_raw)
            if amount <= 0:
                raise ValueError('Amount must be positive')
        except Exception as e:
            messages.error(request, f'Invalid credit amount: {e}')
            return redirect('psa:invoice_detail', pk=invoice.pk)

    try:
        memo = invoice.create_credit_memo(user=request.user, reason=reason, amount=amount)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('psa:invoice_detail', pk=invoice.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=org or invoice.organization,
        object_type='psa.Invoice', object_id=memo.pk,
        object_repr=memo.invoice_number,
        description=f'Issued credit memo {memo.invoice_number} against {invoice.invoice_number} (total {memo.total})',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Credit memo {memo.invoice_number} created.')
    try:
        from integrations.services.accounting_queue import on_credit_memo_issued
        if on_credit_memo_issued(memo, user=request.user) is not None:
            messages.info(request, f'{memo.invoice_number} queued for the accounting system '
                                   f'(credited against {invoice.invoice_number}).')
    except Exception:
        logger.exception('could not queue credit memo %s for accounting', memo.pk)
    return redirect('psa:invoice_detail', pk=memo.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_push_to_accounting(request, pk):
    """Push the invoice to the configured accounting provider for this org."""
    from .models import Invoice
    from integrations.providers.accounting import get_accounting_provider
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')

    # Phase 36 v2: block pushes when the approval gate is set.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before push '
            f'({invoice.approval_reason or "no reason given"}).',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # v3.17.526: refuse to push an invoice that already carries a provider id.
    # The push is not idempotent — the provider creates a new invoice on every
    # call — so a double-click, a browser resend or an impatient second click
    # put duplicate invoices in front of the client's accounts payable. The
    # reconciliation report at /reports/accounting-reconciliation/ has only ever
    # caught these *after* they existed in the accounting system.
    #
    # A re-push is still possible (the invoice was deleted provider-side, say)
    # but it now has to be asked for explicitly rather than being one stray
    # click away.
    # v3.17.6xx: `force` is a deliberate, permissioned act. It no longer skips
    # anything else: the push service still checks the recorded provider copy
    # is gone and searches for one carrying our push key before creating.
    force = bool(request.POST.get('force'))
    if force and invoice.accounting_external_id:
        from .visibility import is_msp_staff
        if not (is_msp_staff(request.user)
                and request.user.has_perm('psa.force_repush_invoice')):
            messages.error(
                request,
                'Re-pushing an invoice that already has an accounting id needs '
                'MSP staff with the "Can force re-push of an invoice to '
                'accounting" permission.')
            return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.accounting_external_id and not force:
        pushed = invoice.pushed_to_accounting_at
        # `accounting_provider` is a plain CharField with no choices, so there
        # is no get_..._display() to call — format the stored slug instead.
        where = (invoice.accounting_provider or '').replace('_', ' ').title() \
            or 'an accounting provider'
        messages.warning(
            request,
            f'Invoice {invoice.invoice_number} was already pushed to {where} '
            f'as id {invoice.accounting_external_id}'
            + (f' on {pushed:%Y-%m-%d %H:%M}' if pushed else '')
            + '. Pushing again would create a second invoice there. Use '
              '"Re-push" if that is genuinely what you want.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # Phase 27 v7 (v3.17.279): when the invoice is pinned to a specific
    # connection (multi-entity / multi-book), use that. Otherwise fall
    # back to the first sync-enabled connection on the org.
    conn = invoice.target_connection
    if conn is not None and not (conn.is_active and conn.sync_enabled):
        messages.error(
            request,
            f'Pinned connection "{conn.name}" is inactive or sync-disabled. '
            f'Edit it in Integrations or unpin the invoice.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if conn is None:
        # The customer's own connection, else the platform's — the platform
        # books only for MSP staff, never a customer's own admins.
        from integrations.ownership import accounting_connection_for
        from .visibility import is_msp_staff
        conn = accounting_connection_for(invoice.organization,
                                         platform_fallback=is_msp_staff(request.user))
    if conn is None:
        messages.error(request, 'No active accounting connection with sync enabled. Configure one in Integrations.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    provider = get_accounting_provider(conn)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    if invoice.is_credit_memo:
        # 71.4: a credit memo goes to the provider as a credit memo / credit
        # note (positive amounts, applied to the invoice it credits), never as
        # a negative invoice. Through the queue, so a failure stays visible
        # and retries without duplicating.
        from integrations.services.accounting_queue import enqueue_credit_memo, run_job
        job = enqueue_credit_memo(invoice, conn, user=request.user)
        ran = run_job(job, force=True)
        job.refresh_from_db()
        if job.state == 'succeeded':
            messages.success(request, f'Credit memo pushed to {conn.get_provider_type_display()} '
                                      f'(id {job.external_id or invoice.accounting_external_id}). '
                                      f'{job.resolution_note}')
        elif ran is None and job.is_open:
            messages.info(request, 'This credit memo is already queued; see the accounting sync queue.')
        else:
            messages.warning(request, f'Credit memo not pushed yet ({job.get_state_display().lower()}): '
                                      f'{job.last_error[:300]}')
        AuditLog.log(
            user=request.user, action='update', organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
            description=f'Accounting push of credit memo {invoice.invoice_number} to {conn.name}: {job.state}',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    from integrations.services.invoice_push import push_invoice_safely
    try:
        result = push_invoice_safely(invoice, conn, provider,
                                     user=request.user, force=force)
    except Exception as exc:
        messages.error(request, f'Push failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    outcome = result.get('outcome')
    where = conn.get_provider_type_display()
    if outcome == 'created':
        messages.success(request, f'Pushed to {where} (id {result.get("invoice_id")}).')
    elif outcome == 'adopted':
        messages.success(
            request,
            f'Found this invoice already in {where} (id {result.get("invoice_id")}) '
            f'from an earlier push and linked it. No new invoice was created.')
    elif outcome in ('in_flight', 'unknown', 'already_pushed', 'exists'):
        messages.warning(request, result.get('error') or 'Not pushed.')
    else:
        messages.error(request, f'Push failed: {result.get("error") or "unknown"}')
    AuditLog.log(
        user=request.user, action='update',
        organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=(f'Accounting push of {invoice.invoice_number} to {conn.name}'
                     f'{" (forced)" if force else ""}: {outcome}'
                     + (f' id {result.get("invoice_id")}' if result.get('invoice_id') else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    return redirect('psa:invoice_detail', pk=invoice.pk)


# ---------------------------------------------------------------------------
# Phase 9 — PDF downloads + customer email for quotes and invoices
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def quote_pdf(request, pk):
    from django.http import HttpResponse
    from .pdf import render_quote_pdf
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    from core.portal_surface import portal_absolute_url
    sign_url = portal_absolute_url(
        f'/portal/quote/{quote.customer_token}/sign/', request
    ) if quote.customer_token and quote.status not in ('accepted', 'rejected') else ''
    pdf_bytes = render_quote_pdf(quote, sign_url=sign_url)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{quote.quote_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
def invoice_pdf(request, pk):
    from django.http import HttpResponse
    # `Invoice` is not in the module-level imports; without this the PDF
    # view raised NameError on every call.
    from .models import Invoice
    from .pdf import render_invoice_pdf
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    _require_invoice_view(request, invoice)
    pdf_bytes = render_invoice_pdf(invoice, detail=request.GET.get('detail') == '1')
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{invoice.invoice_number}.pdf"'
    return resp


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_email(request, pk):
    from .pdf import email_quote
    _require_quote_writer(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    _require_org_perm(request, quote.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, quote.organization_id, 'quotes_send')  # 64.8
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:quote_list')
    if quote.status == 'draft':
        from customer360.standards import blocking_findings, blocking_message
        _blocking = blocking_findings('quote', quote)
        if _blocking:
            messages.error(request, blocking_message(_blocking))
            return redirect('psa:quote_detail', pk=quote.pk)
        from tax.document_hooks import gate_send
        if not gate_send(quote, request):
            return redirect('psa:quote_detail', pk=quote.pk)
        quote.refresh_from_db()
    try:
        ok = email_quote(quote, recipient=recipient, subject=subject, body=body, request=request)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:quote_list')
    if ok:
        # Mark sent if it was draft
        if quote.status == 'draft':
            quote.status = 'sent'
            quote.sent_at = timezone.now()
            quote.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=quote.organization,
            object_type='psa.Quote', object_id=quote.pk,
            object_repr=quote.quote_number,
            description=f'Emailed quote {quote.quote_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent quote {quote.quote_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:quote_list')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_email(request, pk):
    # `Invoice` is not in the module-level import list; without this the view
    # raised NameError on every call.
    from .models import Invoice
    from .pdf import email_invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    # Bounded to a customer user's own customers even when no customer is
    # selected, and sending needs billing_send_invoices for the customer.
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_send_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_send_invoices')):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    # The approval gate covers sending, not only the accounting push: an
    # invoice held for approval must not reach the customer by email either.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before it can '
            f'be sent ({invoice.approval_reason or "no reason given"}).')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.status == 'draft':
        from tax.document_hooks import gate_send
        if not gate_send(invoice, request):
            return redirect('psa:invoice_detail', pk=invoice.pk)
        invoice.refresh_from_db()
    try:
        ok = email_invoice(invoice, recipient=recipient, subject=subject, body=body, request=request,
                           public_link=request.POST.get('public_link') == 'on')
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if ok:
        if invoice.status == 'draft':
            invoice.status = 'sent'
            invoice.sent_at = timezone.now()
            invoice.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk,
            object_repr=invoice.invoice_number,
            description=f'Emailed invoice {invoice.invoice_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent invoice {invoice.invoice_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
def quote_detail(request, pk):
    from accounts.permission_utils import user_has_perm
    from . import doc_views
    qs = Quote.objects.select_related('client_org', 'organization', 'created_by')
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = QuoteSignature.objects.filter(quote=item).first()
    from core import workflow_links
    from customer360.standards import document_context as _standards_context
    from .quote_invoicing import existing_invoice
    from .quote_contracting import existing_contract
    line_items = list(item.line_items.select_related('price_book_item'))
    return render(request, 'psa/quote_detail.html', {
        # 116.7: technology standards warnings for the quote's customer.
        **_standards_context(request, 'quote', item, line_items),
        'item': item,
        'quote_invoice': existing_invoice(item) if item.status == 'accepted' else None,
        'quote_contract': existing_contract(item) if item.status == 'accepted' else None,
        'client_url': workflow_links.client_url(request, item.client_org_id),
        'opportunity_links': workflow_links.opportunity_links(request, item),
        'line_items': line_items,
        'can_create_po': user_has_perm(request.user, 'procurement_create_po'),
        'linked_pos': item.purchase_orders.all().order_by('-created_at'),
        'signature_checks': sig.verify() if sig else {},
        'doc_progress': doc_views.progress(item, 'quote'),
        'esign': item.esign_status(),
    })


@login_required
@require_psa_enabled
@audited_export('quote_signature_evidence', object_type='psa.Quote')
def quote_signature_evidence(request, pk):
    """ZIP of what the customer signed: content.json (the quote exactly as
    signed), quote.pdf, signature.png, evidence.json and SHA256SUMS. MSP
    staff only, same customer scoping as the quote page."""
    import base64
    import hashlib
    import io
    import zipfile
    from django.http import HttpResponse
    _staff_or_403(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = get_object_or_404(QuoteSignature, quote=item)
    if not sig.is_bound:
        raise Http404('This signature was recorded before signatures were bound to a quote revision.')
    files = {'content.json': sig.content_json.encode('utf-8'), 'evidence.json': sig.evidence_json()}
    if sig.pdf:
        files['quote.pdf'] = bytes(sig.pdf)
    if sig.signature_data.startswith('data:image/png;base64,'):
        try:
            files['signature.png'] = base64.b64decode(sig.signature_data.split(',', 1)[1])
        except Exception:  # noqa: BLE001
            pass
    sums = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in sorted(files.items()))
    sums += f'# content.json sha256 = content_hash {sig.content_hash}\n'
    sums += f'# evidence.json sha256 = evidence_hash {sig.evidence_hash}\n'
    if sig.pdf_hash:
        sums += f'# quote.pdf sha256 = pdf_hash {sig.pdf_hash}\n'
    files['SHA256SUMS'] = sums.encode('utf-8')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    AuditLog.log(user=request.user, action='export', organization=item.organization,
                 object_type='psa.QuoteSignature', object_id=sig.pk, object_repr=item.quote_number,
                 description=f'Downloaded signature evidence for quote {item.quote_number}',
                 ip_address=_client_ip(request), path=request.path)
    response = HttpResponse(buf.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{item.quote_number}-signature-evidence.zip"'
    response['Cache-Control'] = 'private, no-store'
    return response


# ---------------------------------------------------------------------------
# Phase 10 — Client account view + Charges + Aging report
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def client_account(request, org_id):
    """Per-client account summary: balance, aging, invoices, charges,
    payments, unbilled time + expenses ready to invoice."""
    from .models import Charge, Invoice, Payment, get_psa_balance
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    from accounts.permission_utils import has_perm_for_org
    if not has_perm_for_org(request.user, client, 'billing_view_invoices'):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")

    org = get_request_organization(request)
    summary = get_psa_balance(client, msp_org=org)
    invoices = Invoice.objects.filter(client_org=client)
    charges = Charge.objects.filter(client_org=client)
    if org is not None:
        invoices = invoices.filter(organization=org)
        charges = charges.filter(organization=org)

    payments = Payment.objects.filter(invoice__client_org=client)
    if org is not None:
        payments = payments.filter(invoice__organization=org)

    # Unbilled work — billable time and items on this client's tickets that
    # are not on a live invoice. Phase 102.2: the same rule invoicing uses
    # (psa.billing.billed); this list used to show invoiced time too.
    from .billing.billed import unbilled_expenses as _unbilled_exp, unbilled_time as _unbilled_time
    unbilled_time = (_unbilled_time(TicketTimeEntry.objects.filter(ticket__organization=client))
                     .select_related('ticket', 'user').order_by('-started_at')[:50])
    unbilled_expenses = (_unbilled_exp(TicketExpense.objects.filter(ticket__organization=client))
                         .select_related('ticket', 'user').order_by('-incurred_on')[:50])

    return render(request, 'psa/client_account.html', {
        'client': client,
        'summary': summary,
        'invoices': invoices.select_related('client_org').order_by('-invoice_date')[:100],
        'charges': charges.order_by('-charge_date')[:100],
        'payments': payments.select_related('invoice').order_by('-paid_on')[:50],
        'unbilled_time': unbilled_time,
        'unbilled_expenses': unbilled_expenses,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_add(request, org_id):
    """Quick-add a one-off charge against a client's account."""
    from .models import Charge
    from datetime import date as _date
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    # Charges become invoice lines: the invoice-writing flag, which this
    # path never checked.
    _require_org_perm(request, client, 'billing_send_invoices')
    _require_org_perm(request, client, 'billing_manage_charges')  # 64.8

    description = (request.POST.get('description') or '').strip()
    if not description:
        messages.error(request, 'Description is required.')
        return redirect('psa:client_account', org_id=org_id)
    try:
        amount = float(request.POST.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:client_account', org_id=org_id)

    Charge.objects.create(
        organization=org or client,
        client_org=client,
        description=description[:300],
        amount=amount,
        currency=(request.POST.get('currency') or 'USD')[:8],
        charge_date=request.POST.get('charge_date') or _date.today(),
        is_credit=request.POST.get('is_credit') == 'on',
        is_recurring=request.POST.get('is_recurring') == 'on',
        recurrence=request.POST.get('recurrence') or 'once',
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=org or client,
        object_type='psa.Charge', object_id=0,
        object_repr=description,
        description=f'{"Credit" if request.POST.get("is_credit") == "on" else "Charge"} {amount:.2f} on {client.name}: {description}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Recorded {"credit" if request.POST.get("is_credit") == "on" else "charge"} of {amount:.2f}.')
    return redirect('psa:client_account', org_id=org_id)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_invoice(request, org_id):
    """Roll all uninvoiced charges + credits for this client into a new
    draft invoice. Marks each charge invoiced=True with invoice FK set."""
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    _require_org_perm(request, client, 'billing_send_invoices')
    # Phase 102.1: one transaction under the customer's billing lock; each
    # charge is claimed only while still unbilled, so a double click or retry
    # bills nothing twice (psa.billing.billed.bundle_charges).
    from .billing.billed import DoubleBilling, bundle_charges
    try:
        invoice, bundled = bundle_charges(client, actor=request.user, msp_org=org)
    except DoubleBilling:
        messages.error(request, 'These charges were being invoiced at the same time; nothing was added.')
        return redirect('psa:client_account', org_id=org_id)
    if invoice is None:
        messages.info(request, 'No uninvoiced charges or credits to bill.')
        return redirect('psa:client_account', org_id=org_id)
    messages.success(request, f'Bundled {bundled} item(s) into invoice {invoice.invoice_number}.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
def aging_report(request):
    """Cross-client aging report. Sums each client's outstanding balance
    bucketed by 0-30 / 31-60 / 61-90 / 90+ days past due_date."""
    from .models import Invoice, get_psa_balance
    from core.models import Organization
    from accounts.permission_utils import orgs_with_perm
    org = get_request_organization(request)
    # AR aging had no permission check: any signed-in user (a customer user
    # included) read it. It needs billing_view_aging, and lists only the
    # customers the user holds it for (customer users: their own).
    allowed = orgs_with_perm(request.user, 'billing_view_aging')
    if allowed is not None and not allowed:
        raise PermissionDenied("You don't have the 'billing_view_aging' permission.")

    # Find every client that has at least one non-void invoice
    client_ids = Invoice.objects.exclude(status='void').values_list('client_org', flat=True)
    if org is not None:
        client_ids = Invoice.objects.filter(organization=org).exclude(status='void').values_list('client_org', flat=True)
    client_ids = set(client_ids)
    if allowed is not None:
        client_ids &= allowed
    if not _is_msp_staff(request):
        client_ids &= set(_member_org_ids(request))
    client_ids = list(client_ids)
    rows = []
    totals = {'outstanding': 0, '0_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0,
              'credit_total': 0, 'invoice_credits': 0, 'net_balance': 0}
    for client in Organization.objects.filter(pk__in=client_ids).order_by('name'):
        s = get_psa_balance(client, msp_org=org)
        # A client whose only balance is a credit memo has nothing
        # outstanding and no account credit, and would drop off the report
        # entirely — hiding the very thing that needs actioning.
        if (s['outstanding'] == 0 and s['credit_total'] == 0
                and s['invoice_credits'] == 0):
            continue
        rows.append({'client': client, 'summary': s})
        totals['outstanding'] += float(s['outstanding'])
        totals['credit_total'] += float(s['credit_total'])
        totals['invoice_credits'] += float(s['invoice_credits'])
        totals['net_balance'] += float(s['net_balance'])
        for k in ('0_30', '31_60', '61_90', '90_plus'):
            totals[k] += float(s['aging'][k])

    return render(request, 'psa/aging_report.html', {
        'rows': rows,
        'totals': totals,
    })


# ---------------------------------------------------------------------------
# Apply a Process workflow to a native PSA ticket
# ---------------------------------------------------------------------------


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_launch_workflow(request, ticket_number):
    """
    Pick a process from the catalog (organization-scoped + global) and
    launch a ProcessExecution against this ticket. The execution gets
    `native_psa_ticket=ticket` so the relationship is queryable from
    either side.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from processes.models import Process, ProcessExecution
    from django.db.models import Q

    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)

    # Available processes — global + same-org as the ticket's client
    processes = Process.objects.filter(
        Q(is_global=True) | Q(organization=ticket.organization),
        is_active=True,
    ).order_by('name')

    if request.method == 'POST':
        try:
            process = processes.get(pk=request.POST.get('process') or 0)
        except (Process.DoesNotExist, ValueError):
            messages.error(request, 'Pick a valid workflow.')
            return redirect('psa:ticket_detail', ticket_number=ticket_number)

        execution = ProcessExecution.objects.create(
            process=process,
            organization=ticket.organization,
            assigned_to=request.user,
            started_by=request.user,
            started_at=timezone.now(),
            status='in_progress',
            native_psa_ticket=ticket,
            notes=(request.POST.get('notes') or '').strip()[:5000],
        )

        # Drop a system note on the ticket so timeline shows the launch
        TicketComment.objects.create(
            ticket=ticket, body=f'Launched workflow: **{process.name}** (execution #{execution.pk})',
            is_internal=True, is_system=True,
            source='workflow',
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=ticket.organization,
            object_type='processes.ProcessExecution', object_id=execution.pk,
            object_repr=f'{process.name} on {ticket.ticket_number}',
            description=f'Launched workflow "{process.name}" against {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Launched "{process.name}".')
        try:
            return redirect('processes:execution_detail', pk=execution.pk)
        except Exception:
            return redirect('psa:ticket_detail', ticket_number=ticket_number)

    return render(request, 'psa/ticket_launch_workflow.html', {
        'ticket': ticket,
        'processes': processes,
    })


# ---------------------------------------------------------------------------
# Invite a client portal user — creates User + Membership + emails a set-password link
# ---------------------------------------------------------------------------


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def portal_invite(request, org_id):
    """
    Send a portal invite to a client user. Creates a Django User (with
    an unusable password), a Membership in the client org, and emails
    a one-time tokenized set-password link.
    """
    from django.contrib.auth.models import User
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from django.urls import reverse
    from django.core.mail import EmailMultiAlternatives
    from accounts.models import Membership, Role
    from psa.models import ClientPSASettings

    org = get_object_or_404(_customer_orgs(request), pk=org_id)

    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip().lower()
        full_name = (request.POST.get('full_name') or '').strip()
        if not email or '@' not in email:
            messages.error(request, 'A valid email is required.')
            return redirect_to_current_path(request)

        # Ensure the org has portal_enabled — invite is meaningless otherwise.
        settings_row, _ = ClientPSASettings.objects.get_or_create(organization=org)
        if not settings_row.portal_enabled:
            settings_row.portal_enabled = True
            settings_row.save(update_fields=['portal_enabled', 'updated_at'])
            messages.info(request, f'Enabled the customer portal for {org.name}.')

        first, _, last = full_name.partition(' ')
        existing = User.objects.filter(email__iexact=email).order_by('pk').first()
        if existing is not None and (
                existing.is_superuser or existing.is_staff or is_msp_staff(existing)):
            # A portal invite would mint a set-password link for this account
            # (shown on screen when mail fails) and attach it to a customer:
            # never for an MSP account.
            messages.error(request, f'{email} belongs to an MSP staff account and cannot be '
                                    f'invited to a customer portal.')
            return redirect_to_current_path(request)
        if existing is None:
            user = User.objects.create(
                username=email[:150], email=email, first_name=first[:30],
                last_name=last[:150], is_active=True)
            user.set_unusable_password()
            user.save()
        else:
            user = existing
        # An account that already has a password, or belongs to another
        # customer, is added without a set-password link: the link resets the
        # password, and handing it to whoever sent the invite would let them
        # take over somebody else's account.
        fresh_account = (not user.has_usable_password() and not Membership.objects.filter(
            user=user).exclude(organization=org).exists())

        is_org_admin = request.POST.get('is_org_admin') == 'on'
        # Delegation (accounts.delegation): a new member needs invite rights
        # here and gets Read-Only; re-inviting an existing member (which
        # reactivates a suspended one) is managing that member, so the
        # inviter may not exceed or undo what they could not change
        # directly; nobody re-invites themselves.
        from accounts.delegation import can_assign_role, can_manage_member
        existing_m = Membership.objects.filter(user=user, organization=org).first()
        # A new portal user sees only their own tickets and may file and
        # reply to them: Read-Only plus the Ticket Contributor add-on
        # (accounts.portal_access). Organization-wide tickets, approvals and
        # agreement evidence are separate, explicit grants.
        from accounts.portal_access import CONTRIBUTOR, addon_templates
        from accounts.models import RoleTemplate
        contributor = addon_templates(RoleTemplate).get(CONTRIBUTOR)
        contributor_denied = ''
        if existing_m is None:
            verdict = can_assign_role(request.user, org, None, simple_role=Role.READONLY, target_user=user)
            if verdict and contributor is not None:
                with_addon = can_assign_role(request.user, org, None, simple_role=Role.READONLY,
                                             target_user=user, additional_roles=[contributor])
                if not with_addon:
                    contributor_denied = with_addon.reason
                    contributor = None
        else:
            verdict = can_manage_member(request.user, org, existing_m)
        if verdict and is_org_admin and not request.user.is_superuser:
            from accounts.permission_utils import user_has_org_perm
            if not user_has_org_perm(request.user, org, 'org_manage_members'):
                from accounts.delegation import Verdict
                verdict = Verdict(False, "Making someone a portal administrator needs 'org_manage_members'.")
        if not verdict:
            from accounts.role_audit import record_delegation_denied
            record_delegation_denied(request, 'portal invite', verdict.reason, organization=org, target=user)
            if existing is None:
                user.delete()
            messages.error(request, verdict.reason)
            return redirect_to_current_path(request)
        membership, m_created = Membership.objects.get_or_create(
            user=user, organization=org,
            defaults={'role': Role.READONLY, 'is_active': True,
                      'is_org_admin': is_org_admin,
                      'invited_by': request.user},
        )
        if m_created:
            if contributor is not None:
                membership.additional_roles.add(contributor)
            else:
                messages.warning(request, f'{email} can sign in but cannot file or reply to tickets until '
                                          'someone adds the Ticket Contributor role'
                                          + (f' ({contributor_denied})' if contributor_denied else '') + '.')
        if not m_created:
            # Re-inviting someone reactivates them; it never changes the
            # role they already hold (it used to reset it to Read-Only).
            membership.is_active = True
            membership.is_org_admin = membership.is_org_admin or is_org_admin
            membership.save(update_fields=['is_active', 'is_org_admin', 'updated_at'])

        if not fresh_account:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='auth.User', object_id=user.pk,
                object_repr=f'portal user {email}',
                description=f'Added existing account {email} to {org.name} portal (no password link)',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'{email} already has an account; they can sign in at '
                                      f'{request.build_absolute_uri("/portal/")} to reach {org.name}.')
            return redirect('psa:client_account', org_id=org.pk)

        # Build one-time password-set link
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        # Both links are on the customer portal (its own host name when one
        # is configured), never on the staff sign-in.
        from core.portal_surface import portal_absolute_url, portal_login_path
        path = reverse('portal_auth:set_password',
                       kwargs={'uidb64': uid, 'token': token})
        link = portal_absolute_url(path, request)

        portal_url = portal_absolute_url(portal_login_path(), request)
        subject = f'Your support portal account for {org.name}'
        text = (
            f'Hello{(" " + first) if first else ""},\n\n'
            f'You have been invited to access the support portal for {org.name}.\n\n'
            f'1. Click the link below to set your password:\n   {link}\n\n'
            f'2. After setting your password, sign in at:\n   {portal_url}\n\n'
            f'From there you can submit tickets, see updates from our support '
            f'team, and read knowledge-base articles we make available.\n\n'
            f'If you did not expect this invitation, you can safely ignore this email.\n'
        )
        try:
            msg = EmailMultiAlternatives(subject, text, to=[email])
            msg.send(fail_silently=False)
        except Exception as exc:
            messages.warning(request, f'User created but email send failed: {exc}. Invite link: {link}')
        else:
            messages.success(request, f'Invited {email} to the {org.name} portal.')

        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='auth.User', object_id=user.pk,
            object_repr=f'portal user {email}',
            description=f'Invited {email} to {org.name} portal (membership=readonly)',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:client_account', org_id=org.pk)

    # GET — show the invite form
    return render(request, 'psa/portal_invite.html', {
        'org': org,
    })


# ---------------------------------------------------------------------------
# Dispatch board — drag-and-drop reassignment endpoint
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def dispatch_assign(request):
    """
    JSON endpoint hit by the dispatch board's drag-and-drop handler.
    POST: ticket_number, assignee (user pk or 'unassigned').
    Defence-in-depth: re-checks the ticket is in scope for the user's
    current org filter.
    """
    from django.http import JsonResponse
    from django.contrib.auth.models import User
    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    tn = (request.POST.get('ticket_number') or '').strip()
    assignee = (request.POST.get('assignee') or '').strip()
    if not tn:
        return JsonResponse({'error': 'ticket_number required'}, status=400)
    try:
        ticket = qs.get(ticket_number=tn)
    except Ticket.DoesNotExist:
        return JsonResponse({'error': 'ticket not found'}, status=404)
    # Admin-level assignment check — staff/superuser, or org admin/owner of
    # the TICKET's org (not just the requester's currently-selected org).
    if not _can_assign(request, ticket.organization):
        return JsonResponse({'error': 'forbidden'}, status=403)
    old_assignee = ticket.assigned_to
    if assignee in ('', 'unassigned'):
        ticket.assigned_to = None
    else:
        try:
            target = User.objects.get(pk=int(assignee), is_active=True)
        except (User.DoesNotExist, ValueError):
            return JsonResponse({'error': 'invalid assignee'}, status=400)
        # Target must be an MSP technician.
        eligible_ids = set(
            _eligible_assignees(ticket.organization).values_list('id', flat=True)
        )
        if target.id not in eligible_ids:
            return JsonResponse({'error': 'assignee is not an MSP technician'}, status=400)
        ticket.assigned_to = target
    ticket.save(update_fields=['assigned_to', 'updated_at'])
    # Phase 11.2: PTO + calendar conflict warnings. Computed AFTER the
    # save so the new tech is the one being checked. We don't block —
    # the dispatcher made an explicit decision; the warnings surface as
    # advisory chips in the response.
    conflict_warnings = _dispatch_conflicts(ticket.assigned_to, ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=(
            f'Dispatch DnD: {ticket.ticket_number} reassigned '
            f'from {old_assignee or "unassigned"} → {ticket.assigned_to or "unassigned"}'
            + (f' [conflicts: {"; ".join(conflict_warnings)}]'
               if conflict_warnings else '')
        ),
        ip_address=_client_ip(request), path=request.path,
    )
    return JsonResponse({
        'ok': True,
        'ticket_number': ticket.ticket_number,
        'assigned_to': ticket.assigned_to.username if ticket.assigned_to else '',
        'assigned_to_id': ticket.assigned_to_id or 0,
        'conflict_warnings': conflict_warnings,  # 11.2: empty list when no conflicts
    })


@login_required
@require_psa_enabled
def dispatch_heatmap(request):
    """
    Phase 11.3: per-tech / per-day load heatmap.

    Aggregates open tickets by (assigned_to, due_date) over a 14-day
    window — including 7 days back (already overdue) and
    7 days forward. Cells render with color intensity proportional to
    ticket count so dispatchers can see distribution at a glance.

    Tenant scope: same as ``dispatch_board`` — current org only, all
    tickets when superuser/staff in global view.
    """
    _staff_or_403(request)  # technician workload; never shown to customers
    from datetime import date, timedelta
    from psa.visibility import is_msp_staff

    org = get_request_organization(request)
    qs = Ticket.objects.select_related('assigned_to', 'priority', 'status')
    # Open load only: closed/resolved tickets are not workload.
    qs = qs.filter(closed_at__isnull=True, status__is_terminal=False)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()

    today = date.today()
    days = [today + timedelta(days=i) for i in range(-7, 8)]  # ±7 days

    # Aggregate: counts[user_id][date] = ticket_count
    counts: dict[int, dict[date, int]] = {}
    techs: dict[int, object] = {}
    max_count = 0

    for t in qs.order_by('-created_at')[:2000]:
        if not t.assigned_to_id:
            continue
        due = t.resolution_due_at or t.first_response_due_at
        if not due:
            continue
        d_local = timezone.localtime(due).date() if hasattr(due, 'date') else due
        if d_local not in days:
            continue
        techs[t.assigned_to_id] = t.assigned_to
        bucket = counts.setdefault(t.assigned_to_id, {})
        bucket[d_local] = bucket.get(d_local, 0) + 1
        if bucket[d_local] > max_count:
            max_count = bucket[d_local]

    # Build rows: list of dicts with tech + per-day cells, sorted by username.
    rows = []
    for tech in sorted(techs.values(), key=lambda u: (u.username or '').lower()):
        bucket = counts.get(tech.id, {})
        cells = []
        for d in days:
            count = bucket.get(d, 0)
            # Intensity 0..4 — bucketize the count into one of 5 shade classes
            # the template renders as background-color CSS.
            if count == 0:
                intensity = 0
            elif max_count <= 1:
                intensity = 4 if count else 0
            else:
                intensity = min(4, 1 + int((count - 1) * 4 / max(1, max_count - 1)))
            cells.append({
                'date': d,
                'count': count,
                'intensity': intensity,
                'is_today': d == today,
                'is_past': d < today,
            })
        rows.append({'tech': tech, 'is_tech': bool(tech.is_active and is_msp_staff(tech)),
                     'cells': cells})

    return render(request, 'psa/dispatch_heatmap.html', {
        'days': days,
        'rows': rows,
        'today': today,
        'max_count': max_count,
    })


# ---------------------------------------------------------------------------
# Procurement (Phase 4.1) — Purchase Requisitions + Purchase Orders
# ---------------------------------------------------------------------------

from accounts.permission_utils import require_perm, user_has_perm  # noqa: E402


def _msp_staff_only(view_fn):
    """Procurement is the MSP's purchasing: requisitions, purchase orders,
    vendors and receiving carry vendor costs (the MSP's cost of what it sells
    on). Customer users never reach it, whatever their role's procurement_*
    flags say; customer roles granted procurement_view and
    procurement_create_pr by default, so until this a customer user could
    read their purchase orders' unit costs."""
    from functools import wraps

    @wraps(view_fn)
    def _wrapped(request, *args, **kwargs):
        _staff_or_403(request)
        return view_fn(request, *args, **kwargs)
    return _wrapped



def _procurement_save_lines(item, line_model, request):
    """Replace line_items on a PR/PO from POSTed lists.

    No line fields posted → lines untouched. Columns of different lengths or
    a malformed quantity/price → lines untouched and the problem returned, so
    the caller can warn; rows carry no ids, so a bad row can't be matched to
    the saved line it would replace. Every row blank → lines cleared.
    Returns a list of problem descriptions (empty when saved).
    """
    from decimal import Decimal, InvalidOperation
    descs = request.POST.getlist('li_description')
    if not descs:
        return []
    skus = request.POST.getlist('li_sku')
    providers = request.POST.getlist('li_provider')
    qtys = request.POST.getlist('li_quantity')
    prices = request.POST.getlist('li_unit_price')
    if any(len(col) != len(descs) for col in (qtys, prices)) or \
            any(col and len(col) != len(descs) for col in (skus, providers)):
        return ['the line columns did not line up']
    rows = []
    for i, d in enumerate(descs):
        if not (d or '').strip():
            continue
        try:
            qf = Decimal(qtys[i].strip() or '1')
            pf = Decimal(prices[i].strip() or '0')
        except (InvalidOperation, ValueError):
            return [f'line {i + 1} has a quantity or price that is not a number']
        if not (qf.is_finite() and pf.is_finite()) or qf < 0 or pf < 0:
            return [f'line {i + 1} has a quantity or price that is not a number']
        kwargs = dict(
            sort_order=i,
            description=d.strip()[:300],
            sku=(skus[i] if i < len(skus) else '')[:80],
            distributor_provider=(providers[i] if i < len(providers) else '')[:40],
            quantity=qf, unit_price=pf,
        )
        if line_model.__name__ == 'PurchaseOrderLineItem':
            kwargs['po'] = item
        else:
            kwargs['requisition'] = item
        rows.append(kwargs)
    item.line_items.all().delete()
    for kwargs in rows:
        line_model.objects.create(**kwargs)
    return []


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_list(request):
    from .models import PurchaseRequisition
    org = get_request_organization(request)
    qs = PurchaseRequisition.objects.select_related('client_org', 'requested_by', 'approver')
    if org is not None:
        qs = _quote_scope(request, qs)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseRequisition.STATUS_CHOICES}:
        qs = qs.filter(status=status)

    # Mine vs. everyone — non-approvers see only their own PRs by default.
    can_approve = user_has_perm(request.user, 'procurement_approve_pr')
    mine_param = request.GET.get('mine')
    if can_approve:
        # Approvers see all by default; ?mine=1 narrows to their own.
        view_mine = mine_param == '1'
    else:
        # Techs without approve perm see only their PRs (always).
        view_mine = True
    if view_mine:
        qs = qs.filter(requested_by=request.user)

    return render(request, 'psa/requisition_list.html', {
        'requisitions': qs.order_by('-requested_at')[:200],
        'status_filter': status or '',
        'view_mine': view_mine,
        'can_approve': can_approve,
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_detail(request, pk):
    from .models import PurchaseRequisition
    from accounts.permission_utils import user_has_perm
    qs = PurchaseRequisition.objects.select_related(
        'client_org', 'organization', 'requested_by', 'approver',
        'source_ticket', 'source_project',
    )
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/requisition_detail.html', {
        # 116.7: technology standards warnings for the requisition's customer.
        **_standards_context(request, 'requisition', item, line_items),
        'item': item,
        'line_items': line_items,
        'can_approve': user_has_perm(request.user, 'procurement_approve_pr'),
        'can_create_po': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['GET', 'POST'])
def requisition_form(request, pk=None):
    from decimal import Decimal
    from .models import PurchaseRequisition, PurchaseRequisitionLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseRequisition.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/requisition_form.html', {
            **(_standards_context(request, 'requisition', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseRequisition.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this requisition.')
            return _render()

        title = (request.POST.get('title') or '').strip()
        if not title:
            messages.error(request, 'Title is required.')
            return _render()

        from .form_fields import PostedFields
        f = PostedFields(request.POST)
        # Absent keeps the saved client; blank clears it; unknown keeps it.
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None

        if item is None:
            item = PurchaseRequisition(
                organization=item_org,
                title=title,
                requested_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.title = title
        item.description = f.text('description', item.description)
        item.notes = f.text('notes', item.notes)
        # status only changeable if approve/reject — drafts stay draft from form
        if not pk:
            item.status = 'draft'
        # A percentage (8.75 = 8.75%).
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Requisition saved')

        line_problems = _procurement_save_lines(item, PurchaseRequisitionLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseRequisition', object_id=item.pk,
            object_repr=item.pr_number,
            description=f'{"Updated" if pk else "Created"} requisition {item.pr_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.pr_number}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['POST'])
def requisition_submit(request, pk):
    from .models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'draft':
        messages.error(request, f'Cannot submit — already {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)
    # 116.7: conflicts in a category whose standard needs approval are
    # accepted (recorded) before the requisition goes for approval.
    from customer360.standards import blocking_findings, blocking_message
    _blocking = blocking_findings('requisition', item)
    if _blocking:
        messages.error(request, blocking_message(_blocking))
        return redirect('psa:requisition_detail', pk=item.pk)
    item.status = 'submitted'
    item.save(update_fields=['status', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'Submitted requisition {item.pr_number} for approval',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} submitted for approval.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_approve_pr')
@require_http_methods(['POST'])
def requisition_decide(request, pk):
    from .models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'submitted':
        messages.error(request, f'Cannot decide — requisition is {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    decision = (request.POST.get('decision') or '').strip()
    note = (request.POST.get('decision_note') or '').strip()
    if decision == 'approve':
        item.status = 'approved'
    elif decision == 'reject':
        item.status = 'rejected'
    else:
        messages.error(request, 'Decision must be approve or reject.')
        return redirect('psa:requisition_detail', pk=item.pk)

    item.approver = request.user
    item.decided_at = timezone.now()
    item.decision_note = note
    item.save(update_fields=['status', 'approver', 'decided_at',
                             'decision_note', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'{decision.capitalize()}d requisition {item.pr_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} {item.get_status_display().lower()}.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_http_methods(['POST'])
def requisition_to_po(request, pk):
    """Convert an approved PR into a draft PO with the same line items.

    Either approve-PR or create-PO permission is sufficient — managers who
    approve the PR are usually the same people kicking off the PO step.
    """
    if not (
        user_has_perm(request.user, 'procurement_approve_pr')
        or user_has_perm(request.user, 'procurement_create_po')
    ):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied(
            "You don't have the 'procurement_approve_pr' or 'procurement_create_po' permission."
        )
    from .models import (
        PurchaseRequisition, PurchaseOrder, PurchaseOrderLineItem,
    )
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    pr = get_object_or_404(qs, pk=pk)
    if pr.status != 'approved':
        messages.error(request, f'Cannot convert — requisition is {pr.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=pr.pk)

    vendor_name = (request.POST.get('vendor_name') or '').strip() or 'Vendor TBD'
    vendor_email = (request.POST.get('vendor_email') or '').strip()

    po = PurchaseOrder.objects.create(
        organization=pr.organization,
        client_org=pr.client_org,
        requisition=pr,
        vendor_name=vendor_name[:200],
        vendor_email=vendor_email[:254],
        title=pr.title[:200],
        notes=pr.notes,
        tax_rate=pr.tax_rate,
        currency=pr.currency,
        created_by=request.user,
    )
    for li in pr.line_items.all():
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=li.description,
            sku=li.sku,
            distributor_provider=li.distributor_provider,
            quantity=li.quantity,
            unit_price=li.unit_price,
            sort_order=li.sort_order,
        )
    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    pr.status = 'converted'
    pr.save(update_fields=['status', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk,
        object_repr=po.po_number,
        description=f'Converted {pr.pr_number} to PO {po.po_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Created {po.po_number} from {pr.pr_number}.')
    return redirect('psa:po_detail', pk=po.pk)


# --- Purchase Orders ---


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_list(request):
    from .models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'created_by')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseOrder.STATUS_CHOICES}:
        qs = qs.filter(status=status)
    return render(request, 'psa/po_list.html', {
        'pos': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_detail(request, pk):
    from .distributor_orders import available_connections as _distributor_connections
    from .models import PurchaseOrder
    from accounts.permission_utils import user_has_perm
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related(
        'client_org', 'organization', 'requisition', 'created_by',
    )
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/po_detail.html', {
        # 116.7: technology standards warnings for the order's customer.
        **_standards_context(request, 'purchase_order', item, line_items),
        'item': item,
        'line_items': line_items,
        'receipts': item.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
        'open_back_orders': item.back_orders.filter(status='open').select_related('po_line'),
        'can_edit_po': user_has_perm(request.user, 'procurement_create_po'),
        'can_send_po': user_has_perm(request.user, 'procurement_send_po'),
        'can_receive': user_has_perm(request.user, 'procurement_view'),
        # 73.2: distributor submissions and the connections an order can go to.
        'distributor_orders': list(item.distributor_orders.all()),
        'distributor_connections': (list(_distributor_connections(item))
                                    if user_has_perm(request.user, 'procurement_send_po') else []),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def po_form(request, pk=None):
    from decimal import Decimal
    from .models import PurchaseOrder, PurchaseOrderLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseOrder.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    # Phase 4.3: list of selectable vendors for the FK dropdown
    from assets.models import Vendor as ProcurementVendor
    vendor_choices = ProcurementVendor.objects.filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/po_form.html', {
            **(_standards_context(request, 'purchase_order', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseOrder.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
            'vendor_choices': vendor_choices,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org
        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this PO.')
            return _render()

        # Phase 4.3 — vendor FK lookup (optional). If set, snapshot fields
        # auto-fill from the vendor row when the corresponding form field
        # is blank.
        vendor_obj = None
        vendor_id = (request.POST.get('vendor') or '').strip()
        if vendor_id:
            try:
                vendor_obj = ProcurementVendor.objects.get(pk=int(vendor_id))
            except (ProcurementVendor.DoesNotExist, ValueError, TypeError):
                vendor_obj = None

        title = (request.POST.get('title') or '').strip()
        vendor_name = (request.POST.get('vendor_name') or '').strip()
        # If user picked a vendor and didn't type a name, fall back to vendor.name
        if not vendor_name and vendor_obj:
            vendor_name = vendor_obj.name
        if not title or not vendor_name:
            messages.error(request, 'Title and vendor name are required.')
            return _render()

        from .form_fields import PostedFields
        f = PostedFields(request.POST)
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None

        if item is None:
            item = PurchaseOrder(
                organization=item_org,
                created_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.vendor = vendor_obj
        item.title = title[:200]
        item.vendor_name = vendor_name[:200]
        # Auto-fill snapshot fields from the vendor when the form field is blank
        posted_vendor_email = f.text('vendor_email', item.vendor_email or '')
        posted_vendor_phone = f.text('vendor_phone', item.vendor_phone or '')
        posted_vendor_address = f.text('vendor_address', item.vendor_address or '')
        if vendor_obj:
            posted_vendor_email = posted_vendor_email or (vendor_obj.contact_email or '')
            posted_vendor_phone = posted_vendor_phone or (vendor_obj.contact_phone or '')
            posted_vendor_address = posted_vendor_address or (vendor_obj.billing_address or '')
        item.vendor_email = posted_vendor_email[:254]
        item.vendor_phone = posted_vendor_phone[:40]
        item.vendor_address = posted_vendor_address
        item.notes = f.text('notes', item.notes)
        item.status = f.choice('status', item.status or 'draft',
                               {c[0] for c in PurchaseOrder.STATUS_CHOICES})
        item.issue_date = f.date('issue_date', item.issue_date)
        # Auto-fill expected delivery from issue_date + vendor lead time when
        # blank and a vendor is set.
        expected = f.date('expected_delivery_date', item.expected_delivery_date)
        if not expected and vendor_obj and item.issue_date:
            from datetime import timedelta as _td
            try:
                expected = (item.issue_date + _td(days=vendor_obj.default_lead_time_days)).isoformat() \
                    if hasattr(item.issue_date, 'isoformat') else None
            except Exception:
                expected = None
        elif not expected and vendor_obj:
            from datetime import date as _d, timedelta as _td
            expected = (_d.today() + _td(days=vendor_obj.default_lead_time_days)).isoformat()
        item.expected_delivery_date = expected or None
        # `po_flags` marks that the drop-ship checkbox was rendered.
        item.is_drop_ship = f.flag('is_drop_ship', item.is_drop_ship, 'po_flags')
        item.ship_to_name = f.text('ship_to_name', item.ship_to_name or '')[:200]
        item.ship_to_address = f.text('ship_to_address', item.ship_to_address or '')
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.shipping_cost = f.decimal('shipping_cost', item.shipping_cost, minimum=Decimal('0'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Purchase order saved')

        line_problems = _procurement_save_lines(item, PurchaseOrderLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseOrder', object_id=item.pk,
            object_repr=item.po_number,
            description=f'{"Updated" if pk else "Created"} purchase order {item.po_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.po_number}.')
        return redirect('psa:po_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_pdf(request, pk):
    from django.http import HttpResponse
    from .po_pdf import render_po_pdf
    from .models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(
        qs.select_related('client_org', 'organization'), pk=pk,
    )
    pdf_bytes = render_po_pdf(po)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{po.po_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_send(request, pk):
    from .po_pdf import email_po
    from .models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    recipient = (request.POST.get('recipient') or po.vendor_email or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid vendor recipient email.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        ok = email_po(po, recipient=recipient, subject=subject, body=body)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:po_detail', pk=po.pk)
    if ok:
        if po.status == 'draft':
            po.status = 'sent'
            po.sent_at = timezone.now()
            po.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk,
            object_repr=po.po_number,
            description=f'Emailed PO {po.po_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent PO {po.po_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# 73.2 — Distributor ordering (submit a PO through a distributor's API)
# ---------------------------------------------------------------------------

def _po_for_request(request, pk):
    from .models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return get_object_or_404(qs, pk=pk)


def _audit_distributor_order(request, po, description, order):
    AuditLog.log(
        user=request.user, action='update', organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'distributor_order', 'distributor_order': order.pk if order else None,
                    'connection': order.connection_name if order else ''},
    )


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_submit(request, pk):
    from .distributor_orders import OrderError, available_connections, submit_po
    po = _po_for_request(request, pk)
    conn_id = (request.POST.get('connection') or '').strip()
    conn = available_connections(po).filter(pk=conn_id).first() if conn_id.isdigit() else None
    if conn is None:
        messages.error(request, 'Choose an active distributor connection.')
        return redirect('psa:po_detail', pk=po.pk)
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Confirm that the order should be placed with the distributor.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        order = submit_po(po, conn, request.user)
    except OrderError as exc:
        messages.error(request, str(exc))
        return redirect('psa:po_detail', pk=po.pk)
    if order.state == 'failed':
        _audit_distributor_order(request, po, f'Distributor order for {po.po_number} to {conn.name} failed', order)
        messages.error(request, f'{conn.name} did not accept the order: {order.error}')
    else:
        _audit_distributor_order(
            request, po, f'Submitted {po.po_number} to {conn.name} (order {order.external_order_id})', order)
        messages.success(request, f'Submitted to {conn.name}: order {order.external_order_id}'
                                  + (f' ({order.distributor_status})' if order.distributor_status else '') + '.')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_refresh(request, pk, order_id):
    from .distributor_orders import refresh_order
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders.select_related('connection'), pk=order_id)
    ok, msg = refresh_order(order)
    (messages.success if ok else messages.error)(request, f'{order.connection_name}: {msg}')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_cancel(request, pk, order_id):
    """Stop tracking a submission here (e.g. cancelled by phone). It does not
    cancel anything at the distributor, and says so."""
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders, pk=order_id, state='submitted')
    order.state = 'cancelled'
    order.save(update_fields=['state'])
    _audit_distributor_order(request, po, f'Marked distributor order {order.external_order_id or order.pk} for '
                                          f'{po.po_number} as cancelled in Clientst0r', order)
    messages.info(request, 'Marked as cancelled here. This does not cancel the order at the distributor.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# Procurement (Phase 4.2) — Receiving + back-orders + serial-number capture
# ---------------------------------------------------------------------------

def _recompute_po_status(po):
    """Set PO status to draft / partial / received based on line aggregates."""
    if po.status in ('cancelled', 'void', 'draft'):
        return
    total_qty = sum((l.quantity or 0) for l in po.line_items.all())
    received_qty = sum((l.received_quantity or 0) for l in po.line_items.all())
    if total_qty == 0:
        return
    if received_qty == 0:
        # Don't downgrade from sent/acknowledged
        return
    if received_qty < total_qty:
        po.status = 'partial'
    else:
        po.status = 'received'
        # Close any open back-orders
        po.back_orders.filter(status='open').update(
            status='filled', closed_at=timezone.now(),
        )
    po.save(update_fields=['status'])


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
@require_http_methods(['GET', 'POST'])
def po_receive(request, pk):
    """
    GET: render receiving form for an open PO (one row per line item with
    a 'qty received' input, optional serial-numbers comma-separated
    textarea, carrier + tracking inputs).
    POST: create POReceipt + POReceiptLine rows, roll up
    PurchaseOrderLineItem.received_quantity, recompute PO status,
    create POBackOrder rows for shorted lines, optionally create
    assets.Asset rows from captured serial numbers, audit-log.
    """
    from .models import (
        PurchaseOrder,
    )
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs, pk=pk)

    # Recording a delivery changes the order (quantities, status, back-orders)
    # and creates assets, so it needs the right to edit purchase orders.
    if request.method == 'POST':
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'procurement_create_po'):
            raise PermissionDenied

    # Nothing arrives against an order that was never sent or has been closed
    # out; the PO page only offers Receive Items for sent / acknowledged /
    # partial orders, and the URL now holds to the same rule.
    if po.status in ('draft', 'cancelled', 'void'):
        messages.error(request, f'{po.po_number} is {po.get_status_display().lower()}; items cannot be received against it.')
        return redirect('psa:po_detail', pk=po.pk)

    if request.method == 'POST':
        from .receiving import ReceivingError, parse_receipt, record_receipt

        plan = parse_receipt(po, request.POST)
        if plan.errors:
            for err in plan.errors:
                messages.error(request, err)
            return redirect('psa:po_receive', pk=po.pk)
        try:
            receipt, summary = record_receipt(
                po, plan, request.user,
                carrier=(request.POST.get('carrier') or '').strip()[:80],
                tracking=(request.POST.get('tracking_number') or '').strip()[:120],
                notes=(request.POST.get('notes') or '').strip(),
                drop_ship_confirmed=(request.POST.get('is_drop_ship_confirmed') == 'on'),
            )
        except ReceivingError as exc:
            messages.error(request, f'Nothing was recorded: {exc}')
            return redirect('psa:po_receive', pk=po.pk)
        _recompute_po_status(po)
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
            description=(f'Received against {po.po_number} (receipt #{receipt.pk}): {summary["lines"]} line(s), '
                         f'{summary["stock_units"]} unit(s) into stock, {summary["assets"]} asset(s)'),
            ip_address=_client_ip(request), path=request.path,
        )
        for note in plan.notices:
            messages.warning(request, note)
        messages.success(request, f'Receipt #{receipt.pk} recorded: {summary["stock_units"]} unit(s) into stock, '
                                  f'{summary["assets"]} asset(s).')
        return redirect('psa:po_detail', pk=po.pk)

    return render(request, 'psa/po_receive_form.html', {
        'po': po,
        'line_items': po.line_items.all(),
        'prior_receipts': po.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def back_order_list(request):
    from .models import POBackOrder
    org = get_request_organization(request)
    status = (request.GET.get('status') or 'open').strip()
    qs = POBackOrder.objects.select_related('po', 'po_line', 'po__client_org', 'po__organization')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    if status != 'all':
        qs = qs.filter(status=status)
    from accounts.permission_utils import user_has_perm
    return render(request, 'psa/back_order_list.html', {
        'back_orders': qs.order_by('-created_at')[:300],
        'status_filter': status,
        'can_cancel': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def back_order_cancel(request, pk):
    from .models import POBackOrder
    org = get_request_organization(request)
    qs = POBackOrder.objects.select_related('po')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    bo = get_object_or_404(qs, pk=pk)
    if bo.status == 'open':
        bo.status = 'cancelled'
        bo.closed_at = timezone.now()
        bo.save(update_fields=['status', 'closed_at'])
        try:
            AuditLog.log(
                user=request.user, action='update',
                organization=bo.po.organization,
                object_type='psa.POBackOrder', object_id=bo.pk,
                object_repr=str(bo),
                description=f'Cancelled back-order on {bo.po.po_number}',
                ip_address=_client_ip(request), path=request.path,
            )
        except Exception:
            pass
        messages.success(request, 'Back-order cancelled.')
    else:
        messages.info(request, 'Back-order is not open; nothing changed.')
    return redirect('psa:back_order_list')


# ---------------------------------------------------------------------------
# Phase 4.3 — Vendor CRUD (procurement metadata on assets.Vendor)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_list(request):
    """List all procurement vendors with key metadata + open POs counts."""
    from assets.models import Vendor
    from datetime import timedelta as _td
    from django.db.models import Count, Sum, Q
    from accounts.permission_utils import user_has_perm

    cutoff = timezone.now() - _td(days=30)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    vendors = Vendor.objects.annotate(
        open_pos_count=Count(
            'purchase_orders',
            filter=Q(purchase_orders__status__in=open_statuses),
        ),
        spend_30d=Sum(
            'purchase_orders__total',
            filter=Q(purchase_orders__created_at__gte=cutoff),
        ),
    ).order_by('name')

    show_inactive = (request.GET.get('show_inactive') or '0') == '1'
    if not show_inactive:
        vendors = vendors.filter(is_active=True)

    return render(request, 'psa/vendor_list.html', {
        'vendors': vendors,
        'show_inactive': show_inactive,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_detail(request, pk):
    """Vendor detail: metadata header, open POs, recent POs, 90d spend."""
    from assets.models import Vendor
    from .models import PurchaseOrder
    from datetime import timedelta as _td
    from decimal import Decimal as _Dec
    from django.db.models import Sum
    from accounts.permission_utils import user_has_perm

    vendor = get_object_or_404(Vendor, pk=pk)

    pos = PurchaseOrder.objects.filter(vendor=vendor)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    closed_statuses = ['received', 'cancelled', 'void']

    open_pos = pos.filter(status__in=open_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')
    recent_pos = pos.filter(status__in=closed_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')[:10]

    cutoff = timezone.now() - _td(days=90)
    spend_90d = pos.filter(created_at__gte=cutoff).aggregate(
        total=Sum('total'))['total'] or _Dec('0')

    return render(request, 'psa/vendor_detail.html', {
        'vendor': vendor,
        'open_pos': open_pos,
        'recent_pos': recent_pos,
        'spend_90d': spend_90d,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_form(request, pk=None):
    """Create or edit a procurement vendor."""
    from assets.models import Vendor
    from django.utils.text import slugify

    vendor = get_object_or_404(Vendor, pk=pk) if pk else None

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Vendor name is required.')
            return render(request, 'psa/vendor_form.html', {
                'vendor': vendor,
                'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
                'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
            })

        if vendor is None:
            base = slugify(name) or 'vendor'
            slug = base
            i = 2
            while Vendor.objects.filter(slug=slug).exists():
                slug = f'{base}-{i}'
                i += 1
            vendor = Vendor(name=name, slug=slug)
        else:
            vendor.name = name[:200]

        # Basic fields
        vendor.website = (request.POST.get('website') or '').strip()[:200]
        vendor.support_url = (request.POST.get('support_url') or '').strip()[:200]
        vendor.support_phone = (request.POST.get('support_phone') or '').strip()[:50]
        vendor.description = (request.POST.get('description') or '').strip()
        vendor.is_active = (request.POST.get('is_active') == 'on')

        # Procurement metadata
        try:
            lt = int(request.POST.get('default_lead_time_days') or 7)
            vendor.default_lead_time_days = max(0, min(lt, 365))
        except (TypeError, ValueError):
            vendor.default_lead_time_days = 7
        valid_terms = {c[0] for c in Vendor.PAYMENT_TERMS_CHOICES}
        terms = (request.POST.get('payment_terms') or '').strip()
        vendor.payment_terms = terms if terms in valid_terms else ''
        valid_methods = {c[0] for c in Vendor.CONTACT_METHOD_CHOICES}
        method = (request.POST.get('preferred_contact_method') or '').strip()
        vendor.preferred_contact_method = method if method in valid_methods else ''
        vendor.contact_email = (request.POST.get('contact_email') or '').strip()[:254]
        vendor.contact_phone = (request.POST.get('contact_phone') or '').strip()[:40]
        vendor.billing_address = (request.POST.get('billing_address') or '').strip()
        vendor.account_number = (request.POST.get('account_number') or '').strip()[:80]
        vendor.notes = (request.POST.get('notes') or '').strip()
        vendor.distributor_provider = (request.POST.get('distributor_provider') or '').strip()[:40]

        vendor.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=None,
            object_type='assets.Vendor', object_id=vendor.pk,
            object_repr=vendor.name,
            description=f'{"Updated" if pk else "Created"} vendor {vendor.name}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved vendor "{vendor.name}".')
        return redirect('psa:vendor_detail', pk=vendor.pk)

    return render(request, 'psa/vendor_form.html', {
        'vendor': vendor,
        'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
        'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
    })


# ---------------------------------------------------------------------------
# Phase 4.4 — One-click PO from accepted quote
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
def quote_to_po(request, pk):
    """
    POST: create a draft PurchaseOrder from an accepted Quote.
    Copies line items, sets status='draft', links via po.source_quote
    (and an audit-crumb in po.notes back to the source quote).

    Optional vendor preselection via POST/GET ``vendor_id`` / ``vendor``.
    """
    from .models import Quote, PurchaseOrder, PurchaseOrderLineItem

    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)

    if quote.status != 'accepted':
        messages.error(request, 'Only accepted quotes can be converted to a PO.')
        return redirect('psa:quote_detail', pk=quote.pk)

    if request.method != 'POST':
        # Optional GET-style preview / confirm; redirect for safety.
        return redirect('psa:quote_detail', pk=quote.pk)

    # Optional vendor pre-fill
    vendor = None
    vendor_id = request.POST.get('vendor_id') or request.GET.get('vendor') or ''
    if vendor_id:
        try:
            from assets.models import Vendor
            vendor = Vendor.objects.filter(pk=int(vendor_id)).first()
        except (ValueError, TypeError):
            vendor = None

    po = PurchaseOrder(
        organization=quote.organization,
        client_org=quote.client_org,
        source_quote=quote,
        title=f'PO from quote {quote.quote_number}'[:200],
        status='draft',
        vendor=vendor,
        vendor_name=(vendor.name if vendor else '')[:200] or 'Vendor TBD',
        vendor_email=(getattr(vendor, 'contact_email', '') or '')[:254],
        vendor_phone=(getattr(vendor, 'contact_phone', '') or '')[:40],
        vendor_address=getattr(vendor, 'billing_address', '') or '',
        currency=getattr(quote, 'currency', 'USD') or 'USD',
        tax_rate=getattr(quote, 'tax_rate', 0) or 0,
        notes=f'Auto-created from accepted quote {quote.quote_number}.',
        created_by=request.user,
    )
    if vendor and getattr(vendor, 'default_lead_time_days', 0):
        from datetime import timedelta, date as _date
        po.expected_delivery_date = _date.today() + timedelta(days=vendor.default_lead_time_days)
    po.save()  # PO number auto-assigned via save() override

    # Copy line items — QuoteLineItem has description / quantity /
    # unit_price / sort_order (no sku / distributor on quote lines).
    for i, ql in enumerate(quote.line_items.all()):
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=ql.description or '',
            sku=getattr(ql, 'sku', '') or '',
            distributor_provider=getattr(ql, 'distributor_provider', '') or '',
            quantity=ql.quantity or 0,
            unit_price=ql.unit_price or 0,
            sort_order=i,
        )

    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    # Audit-log the conversion
    try:
        AuditLog.log(
            user=request.user, action='create',
            organization=po.organization,
            object_type='psa.PurchaseOrder',
            object_id=po.pk,
            object_repr=po.po_number,
            description=f'Created PO {po.po_number} from quote {quote.quote_number}',
            ip_address=_client_ip(request), path=request.path,
        )
    except Exception:
        pass

    messages.success(
        request,
        f'PO {po.po_number} drafted from quote {quote.quote_number}. '
        f'Pick a vendor and review before sending.',
    )
    return redirect('psa:po_edit', pk=po.pk)


# ---------------------------------------------------------------------------
# Phase 6.1 — Change requests with CAB approval workflow
# ---------------------------------------------------------------------------


def _itil_rows(request, qs, perm):
    """117.4: change requests, problems and releases a user may see: the
    customers where one grant holds `perm` (accounts.permission_utils.
    filter_by_org_perm, with own / assigned records for a limited grant),
    the rule their detail pages check (_require_org_perm). Before, every MSP
    staff member - client-scoped technicians included - listed every
    customer's rows, and customer users every row of their memberships
    without the permission there."""
    from accounts.permission_utils import filter_by_org_perm
    return filter_by_org_perm(qs, request.user, perm)


def _itil_org_choices(request, perm):
    """Customers a new problem / release may be filed against: those where
    the user holds `perm` for every record (accounts.permission_utils.
    orgs_with_perm; every customer only with every-customer reach, 117.4)."""
    from core.models import Organization
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(request.user, perm)
    qs = Organization.objects.all().order_by('name')
    return qs if allowed is None else qs.filter(id__in=allowed)


def _scoped_change_request_qs(request):
    """Tenant-scoped ChangeRequest queryset following the same staff/org
    pattern as `_scoped_ticket_qs`."""
    from .models import ChangeRequest
    qs = ChangeRequest.objects.select_related(
        'organization', 'ticket', 'ticket__ticket_type', 'ticket__status',
        'submitted_by', 'decided_by',
    )
    return _itil_rows(request, qs, 'change_view')


def _get_change_for_ticket(request, ticket_number):
    """Resolve a ChangeRequest by ticket number with tenant scoping. Auto-
    creates the CR if the ticket is type='change' but no CR exists yet
    (covers tickets created before the signal was wired up)."""
    from .models import ChangeRequest
    qs = _scoped_ticket_qs(request).filter(ticket_number=ticket_number)
    ticket = get_object_or_404(qs)
    if not ticket.ticket_type or ticket.ticket_type.slug != 'change':
        raise Http404('Ticket is not a change request')
    cr, _ = ChangeRequest.objects.get_or_create(
        ticket=ticket,
        defaults={'organization': ticket.organization},
    )
    return ticket, cr


@login_required
@require_psa_enabled
def change_request_list(request):
    """Staff queue of change requests, filterable by risk + status."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_view'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_view' permission.")
    from .models import ChangeRequest
    qs = _scoped_change_request_qs(request)
    risk = request.GET.get('risk') or ''
    status = request.GET.get('status') or ''
    if risk in {'low', 'medium', 'high', 'emergency'}:
        qs = qs.filter(risk=risk)
    valid_status = {s for s, _ in ChangeRequest.IMPLEMENTATION_STATUS}
    if status in valid_status:
        qs = qs.filter(implementation_status=status)
    return render(request, 'psa/change_request_list.html', {
        'change_requests': qs.order_by('-created_at')[:200],
        'risk_filter': risk,
        'status_filter': status,
    })


@login_required
@require_psa_enabled
def change_request_detail(request, ticket_number):
    """View a CR — plans, schedule, votes, gate state."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_view'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_view' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_view')
    user_is_required_approver = cr.required_approvers.filter(pk=request.user.pk).exists()
    user_vote = cr.cab_votes.filter(user=request.user).first()
    single_approval = not cr.required_approvers.exists()
    user_is_submitter = (
        cr.submitted_by_id is not None
        and cr.submitted_by_id == request.user.pk
        and not request.user.is_superuser
    )
    return render(request, 'psa/change_request_detail.html', {
        'ticket': ticket,
        'cr': cr,
        'votes': cr.cab_votes.select_related('user').all(),
        'required_approvers': cr.required_approvers.all(),
        'user_is_required_approver': user_is_required_approver,
        'user_vote': user_vote,
        'can_create': user_has_perm(request.user, 'change_create'),
        'single_approval': single_approval,
        'user_is_submitter': user_is_submitter,
        # With required approvers only they vote; with none (single
        # approval) anyone holding change_approve_cab can.
        'can_vote': (
            user_has_perm(request.user, 'change_approve_cab')
            and (user_is_required_approver or single_approval)
        ),
        'can_implement': user_has_perm(request.user, 'change_implement') and cr.can_implement(),
        'can_edit': (
            user_has_perm(request.user, 'change_create')
            and cr.implementation_status in {'draft', 'rejected'}
        ),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def change_request_form(request, ticket_number):
    """Edit plans / risk / schedule / required approvers."""
    from accounts.permission_utils import user_has_perm, require_perm  # noqa: F401
    if not user_has_perm(request.user, 'change_create'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_create' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_create')
    if cr.implementation_status not in {'draft', 'rejected'}:
        messages.error(request, f'Cannot edit — change is {cr.get_implementation_status_display()}.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)

    if request.method == 'POST':
        cr.risk = request.POST.get('risk') or cr.risk
        cr.implementation_plan = (request.POST.get('implementation_plan') or '').strip()
        cr.rollback_plan = (request.POST.get('rollback_plan') or '').strip()
        cr.impact_assessment = (request.POST.get('impact_assessment') or '').strip()
        backout = (request.POST.get('backout_window_minutes') or '').strip()
        cr.backout_window_minutes = int(backout) if backout.isdigit() else None
        for fname in ('scheduled_start', 'scheduled_end'):
            val = (request.POST.get(fname) or '').strip()
            if val:
                from django.utils.dateparse import parse_datetime
                parsed = parse_datetime(val)
                setattr(cr, fname, parsed)
            else:
                setattr(cr, fname, None)
        cr.save()
        # Required approvers (m2m)
        approver_ids = request.POST.getlist('required_approvers')
        if approver_ids is not None:
            from django.contrib.auth.models import User as _User
            ids = [int(x) for x in approver_ids if x.isdigit()]
            users = list(_User.objects.filter(id__in=ids))
            cr.required_approvers.set(users)
        AuditLog.log(
            user=request.user, action='update',
            organization=cr.organization,
            object_type='psa.ChangeRequest', object_id=cr.pk,
            object_repr=str(cr),
            description=f'Edited change request for {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Change request saved.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)

    from django.contrib.auth.models import User as _User
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]
    return render(request, 'psa/change_request_form.html', {
        'ticket': ticket,
        'cr': cr,
        'candidate_users': candidate_users,
        'selected_approver_ids': set(cr.required_approvers.values_list('id', flat=True)),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_submit(request, ticket_number):
    """Submit a draft change for CAB review."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_create'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_create' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_create')
    if cr.implementation_status not in {'draft', 'rejected'}:
        messages.error(request, f'Cannot submit — change is {cr.get_implementation_status_display()}.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    # Require plans
    if not cr.implementation_plan.strip():
        messages.error(request, 'Implementation plan is required before submitting.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    if cr.risk in {'high', 'emergency'} and not cr.rollback_plan.strip():
        messages.error(request, 'Rollback plan is required for high or emergency risk changes.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    cr.implementation_status = 'pending_cab'
    cr.submitted_at = timezone.now()
    cr.submitted_by = request.user
    cr.save(update_fields=['implementation_status', 'submitted_at', 'submitted_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Submitted change request for {ticket.ticket_number} to CAB',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Submitted to CAB.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_vote(request, ticket_number):
    """A CAB member casts (or updates) their vote on a change request."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import CABVote
    if not user_has_perm(request.user, 'change_approve_cab'):
        raise PermissionDenied("You don't have the 'change_approve_cab' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_approve_cab')
    single_approval = not cr.required_approvers.exists()
    if not single_approval and not cr.required_approvers.filter(pk=request.user.pk).exists():
        raise PermissionDenied('You are not a required approver for this change.')
    if cr.implementation_status not in {'pending_cab', 'approved', 'rejected'}:
        messages.error(
            request,
            f'Cannot vote — change is {cr.get_implementation_status_display()}.',
        )
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    decision = (request.POST.get('decision') or '').strip()
    note = (request.POST.get('note') or '').strip()
    if decision not in {'approved', 'rejected', 'abstained'}:
        messages.error(request, 'Pick Approve, Reject, or Abstain.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    if (single_approval and decision == 'approved'
            and cr.submitted_by_id == request.user.pk
            and not request.user.is_superuser):
        # Single approval is a second person's sign-off, same rule as
        # PSAApproval: the submitter can't approve their own change.
        messages.error(request, 'You submitted this change, so someone else has to approve it.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    vote, _ = CABVote.objects.update_or_create(
        change_request=cr, user=request.user,
        defaults={'decision': decision, 'note': note},
    )
    # Recompute aggregate state
    if cr.has_cab_rejection:
        cr.implementation_status = 'rejected'
        cr.decided_at = timezone.now()
        cr.decided_by = request.user
        cr.save(update_fields=['implementation_status', 'decided_at', 'decided_by', 'updated_at'])
    elif cr.is_cab_satisfied:
        cr.implementation_status = 'approved'
        cr.decided_at = timezone.now()
        cr.decided_by = request.user
        cr.save(update_fields=['implementation_status', 'decided_at', 'decided_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'CAB vote {decision} on change for {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Vote recorded: {decision}.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_implement(request, ticket_number):
    """Begin implementation of an approved change."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if not cr.can_implement():
        messages.error(request, 'Change is not yet approved by all CAB members.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    cr.implementation_status = 'implementing'
    cr.actual_start = timezone.now()
    cr.save(update_fields=['implementation_status', 'actual_start', 'updated_at'])
    # Best-effort flip ticket status to In Progress (not all installs have an
    # 'Implementing' status; the CR's own status is the canonical state).
    in_progress_status = (
        TicketStatus.objects.filter(slug='in-progress').first()
        or TicketStatus.objects.filter(is_terminal=False).order_by('sort_order').first()
    )
    if in_progress_status and ticket.status_id != in_progress_status.pk:
        ticket.status = in_progress_status
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'updated_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Started implementing change for {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Change is now implementing.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_verify(request, ticket_number):
    """Mark change as verified (successful) and close the ticket."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if cr.implementation_status != 'implementing':
        messages.error(request, 'Change must be in Implementing state to verify.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    summary = (request.POST.get('outcome_summary') or '').strip()
    closed_status = (
        TicketStatus.objects.filter(slug='closed').first()
        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
    )
    # Verifying closes the ticket, so the same closeout rules apply as for
    # the Close button. The outcome becomes the resolution unless the
    # ticket already carries one. Nothing changes when a rule fails.
    resolution = (ticket.resolution_summary or '').strip() or summary
    category = ticket.closure_category or 'fixed'
    if closed_status:
        errors = _closeout_errors(ticket, closed_status, resolution, category)
        if errors:
            for msg in errors:
                messages.error(request, msg)
            return redirect('psa:change_request_detail', ticket_number=ticket_number)
    now = timezone.now()
    cr.outcome_summary = summary
    cr.implementation_status = 'verified'
    cr.actual_end = now
    cr.save(update_fields=['outcome_summary', 'implementation_status', 'actual_end', 'updated_at'])
    if closed_status:
        ticket.status = closed_status
        ticket.closed_at = now
        ticket.resolved_at = ticket.resolved_at or now
        ticket.resolution_summary = resolution
        ticket.closure_category = category
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'closed_at', 'resolved_at', 'resolution_summary',
                                   'closure_category', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Closed ({dict(Ticket.CLOSURE_CATEGORIES).get(category, category)}) '
                  f'after the change was verified. Resolution: {resolution}'),
            is_internal=False, is_system=True,
        )
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Verified change for {ticket.ticket_number}: {summary[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Change verified and ticket closed.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_fail(request, ticket_number):
    """Mark change as failed/rolled back."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if cr.implementation_status != 'implementing':
        messages.error(request, 'Change must be in Implementing state to fail.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    summary = (request.POST.get('outcome_summary') or '').strip()
    cr.outcome_summary = summary
    cr.implementation_status = 'failed'
    cr.actual_end = timezone.now()
    cr.save(update_fields=['outcome_summary', 'implementation_status', 'actual_end', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Failed change for {ticket.ticket_number}: {summary[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.warning(request, 'Change marked as failed / rolled back.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


# ---------------------------------------------------------------------------
# Phase 6.2 — Problem records + root-cause analysis
# ---------------------------------------------------------------------------


def _scoped_problem_qs(request):
    """Tenant-scoped Problem queryset following the same staff/org pattern
    as `_scoped_change_request_qs`."""
    from .models import Problem
    qs = Problem.objects.select_related(
        'organization', 'assigned_to', 'investigated_by', 'created_by',
        'duplicate_of', 'fix_change_request',
    )
    return _itil_rows(request, qs, 'problem_view')


def _problem_org_choices(request):
    """Orgs the requester is allowed to file a Problem against."""
    return _itil_org_choices(request, 'problem_create')


@login_required
@require_psa_enabled
def problem_list(request):
    """Filterable Problem queue. Open problems first, then by priority desc,
    then created_at desc."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_view'):
        raise PermissionDenied("You don't have the 'problem_view' permission.")
    from .models import Problem

    qs = _scoped_problem_qs(request)

    status = (request.GET.get('status') or '').strip()
    priority = (request.GET.get('priority') or '').strip()
    assigned = (request.GET.get('assigned') or '').strip()

    valid_statuses = {s for s, _ in Problem.STATUS_CHOICES}
    valid_priorities = {p for p, _ in Problem.PRIORITY_CHOICES}
    if status in valid_statuses:
        qs = qs.filter(status=status)
    if priority in valid_priorities:
        qs = qs.filter(priority=priority)
    if assigned == 'me':
        qs = qs.filter(assigned_to=request.user)
    elif assigned == 'unassigned':
        qs = qs.filter(assigned_to__isnull=True)
    elif assigned.isdigit():
        qs = qs.filter(assigned_to_id=int(assigned))

    # Default sort: open (investigating, known_error) first, then by priority,
    # then created_at desc. Use Case for the open ranking.
    from django.db.models import Case, When, IntegerField, Value
    qs = qs.annotate(
        is_open_rank=Case(
            When(status='investigating', then=Value(0)),
            When(status='known_error', then=Value(1)),
            When(status='resolved', then=Value(2)),
            When(status='closed', then=Value(3)),
            When(status='duplicate', then=Value(4)),
            default=Value(5),
            output_field=IntegerField(),
        ),
        priority_rank=Case(
            When(priority='critical', then=Value(0)),
            When(priority='high', then=Value(1)),
            When(priority='medium', then=Value(2)),
            When(priority='low', then=Value(3)),
            default=Value(4),
            output_field=IntegerField(),
        ),
    ).order_by('is_open_rank', 'priority_rank', '-created_at')

    return render(request, 'psa/problem_list.html', {
        'problems': qs[:300],
        'status_filter': status,
        'priority_filter': priority,
        'assigned_filter': assigned,
        'status_choices': Problem.STATUS_CHOICES,
        'priority_choices': Problem.PRIORITY_CHOICES,
        'can_create': user_has_perm(request.user, 'problem_create'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def problem_form(request, pk=None):
    """Create or edit a Problem. Editing allows changing status (gated via
    `can_advance_to`)."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from django.contrib.auth.models import User as _User
    from .models import Problem, ChangeRequest

    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")

    is_edit = pk is not None
    problem = None
    if is_edit:
        problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
        _require_org_perm(request, problem.organization_id, 'problem_create')

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        priority = (request.POST.get('priority') or 'medium').strip()
        symptoms = (request.POST.get('symptoms') or '').strip()
        root_cause = (request.POST.get('root_cause') or '').strip()
        workaround = (request.POST.get('workaround') or '').strip()
        permanent_fix = (request.POST.get('permanent_fix') or '').strip()
        org_id = (request.POST.get('organization') or '').strip()
        assigned_to_id = (request.POST.get('assigned_to') or '').strip()
        fix_cr_id = (request.POST.get('fix_change_request') or '').strip()
        duplicate_of_id = (request.POST.get('duplicate_of') or '').strip()

        # 5-whys list — accept a textarea with one why per line
        five_whys_raw = (request.POST.get('five_whys') or '').strip()
        five_whys = [line.strip() for line in five_whys_raw.split('\n') if line.strip()] if five_whys_raw else []

        valid_priorities = {p for p, _ in Problem.PRIORITY_CHOICES}
        if priority not in valid_priorities:
            priority = 'medium'

        if not title:
            messages.error(request, 'Title is required.')
            return redirect_to_current_path(request)

        if is_edit:
            problem.title = title
            problem.description = description
            problem.priority = priority
            problem.symptoms = symptoms
            problem.root_cause = root_cause
            problem.workaround = workaround
            problem.permanent_fix = permanent_fix
            problem.five_whys = five_whys

            # Status change is gated through can_advance_to.
            new_status = (request.POST.get('status') or problem.status).strip()
            valid_statuses = {s for s, _ in Problem.STATUS_CHOICES}
            if new_status in valid_statuses and new_status != problem.status:
                # Snapshot RCA fields BEFORE the gate so the saved values
                # (set above) are what feeds the validator.
                if not problem.can_advance_to(new_status):
                    messages.error(
                        request,
                        f'Cannot move to "{new_status}" without the required RCA fields '
                        '(known_error needs root_cause + workaround; '
                        'resolved needs root_cause + permanent_fix).',
                    )
                    return redirect_to_current_path(request)
                problem.status = new_status
                if new_status == 'resolved' and not problem.resolved_at:
                    problem.resolved_at = timezone.now()
                if new_status == 'closed' and not problem.closed_at:
                    problem.closed_at = timezone.now()

            # Assignment (optional) — only if the user has problem_assign.
            if user_has_perm(request.user, 'problem_assign'):
                if assigned_to_id.isdigit():
                    cand = msp_technicians().filter(pk=int(assigned_to_id)).first()
                    if cand is not None:
                        problem.assigned_to = cand
                elif assigned_to_id == '':
                    problem.assigned_to = None

            # Optional fix_change_request linkage.
            if fix_cr_id.isdigit():
                cr = ChangeRequest.objects.filter(
                    pk=int(fix_cr_id), organization=problem.organization
                ).first()
                problem.fix_change_request = cr
            elif fix_cr_id == '':
                problem.fix_change_request = None

            # Optional duplicate_of linkage.
            if duplicate_of_id.isdigit():
                dup = Problem.objects.filter(pk=int(duplicate_of_id)).exclude(pk=problem.pk).first()
                problem.duplicate_of = dup
            elif duplicate_of_id == '':
                problem.duplicate_of = None

            problem.save()
            AuditLog.log(
                user=request.user, action='update',
                organization=problem.organization,
                object_type='psa.Problem', object_id=problem.pk,
                object_repr=str(problem),
                description=f'Edited problem {problem.problem_number}',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, 'Problem saved.')
            return redirect('psa:problem_detail', pk=problem.pk)

        # CREATE branch
        org_choices = _problem_org_choices(request)
        try:
            org = org_choices.get(pk=int(org_id)) if org_id.isdigit() else None
        except Exception:
            org = None
        if org is None:
            messages.error(request, 'Pick a client / organization for this problem.')
            return redirect_to_current_path(request)

        problem = Problem.objects.create(
            organization=org,
            title=title,
            description=description,
            priority=priority,
            symptoms=symptoms,
            root_cause=root_cause,
            workaround=workaround,
            permanent_fix=permanent_fix,
            five_whys=five_whys,
            created_by=request.user,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.Problem', object_id=problem.pk,
            object_repr=str(problem),
            description=f'Created problem {problem.problem_number}: {title[:120]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Problem {problem.problem_number} created.')
        return redirect('psa:problem_detail', pk=problem.pk)

    # GET
    org_choices = _problem_org_choices(request)
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]

    fix_cr_choices = []
    if is_edit:
        from .models import ChangeRequest
        fix_cr_choices = ChangeRequest.objects.filter(
            organization=problem.organization,
        ).select_related('ticket').order_by('-created_at')[:200]

    five_whys_text = '\n'.join(problem.five_whys) if (is_edit and problem.five_whys) else ''

    return render(request, 'psa/problem_form.html', {
        'problem': problem,
        'is_edit': is_edit,
        'org_choices': org_choices,
        'candidate_users': candidate_users,
        'fix_cr_choices': fix_cr_choices,
        'five_whys_text': five_whys_text,
        'can_assign': user_has_perm(request.user, 'problem_assign'),
        'can_resolve': user_has_perm(request.user, 'problem_resolve'),
        # Choices for dropdowns
        'priority_choices': [
            ('critical', 'Critical'), ('high', 'High'),
            ('medium', 'Medium'), ('low', 'Low'),
        ],
        'status_choices': [
            ('investigating', 'Investigating'),
            ('known_error', 'Known Error - Workaround Available'),
            ('resolved', 'Resolved - Permanent Fix Deployed'),
            ('closed', 'Closed'),
            ('duplicate', 'Duplicate of Another Problem'),
        ],
    })


@login_required
@require_psa_enabled
def problem_detail(request, pk):
    """Full Problem view: header, RCA, 5-whys, related tickets, notes timeline."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_view'):
        raise PermissionDenied("You don't have the 'problem_view' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_view')
    notes = problem.notes.select_related('user').order_by('-created_at')[:100]
    related_tickets = problem.related_tickets.select_related(
        'organization', 'status', 'priority', 'assigned_to'
    ).order_by('-created_at')

    return render(request, 'psa/problem_detail.html', {
        'problem': problem,
        'notes': notes,
        'related_tickets': related_tickets,
        'can_create': user_has_perm(request.user, 'problem_create'),
        'can_assign': user_has_perm(request.user, 'problem_assign'),
        'can_resolve': user_has_perm(request.user, 'problem_resolve'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_link_ticket(request, pk):
    """Link a Ticket to this Problem by ticket_number."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    ticket_number = (request.POST.get('ticket_number') or '').strip()
    if not ticket_number:
        messages.error(request, 'Ticket number is required.')
        return redirect('psa:problem_detail', pk=problem.pk)
    ticket_qs = _scoped_ticket_qs(request).filter(ticket_number=ticket_number)
    ticket = ticket_qs.first()
    if not ticket:
        messages.error(request, f'Ticket {ticket_number} not found (or outside your scope).')
        return redirect('psa:problem_detail', pk=problem.pk)
    if problem.related_tickets.filter(pk=ticket.pk).exists():
        messages.info(request, f'{ticket.ticket_number} is already linked.')
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.related_tickets.add(ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Linked ticket {ticket.ticket_number} to problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Linked {ticket.ticket_number}.')
    # If POST came from a ticket page, redirect back there.
    redirect_to = (request.POST.get('redirect_to') or '').strip()
    if redirect_to == 'ticket':
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_unlink_ticket(request, pk, ticket_pk):
    """Remove a ticket from a Problem's related_tickets M2M."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    ticket = problem.related_tickets.filter(pk=ticket_pk).first()
    if not ticket:
        messages.info(request, 'That ticket is not linked.')
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.related_tickets.remove(ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Unlinked ticket {ticket.ticket_number} from problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Unlinked {ticket.ticket_number}.')
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_add_note(request, pk):
    """Add an investigation note to a Problem."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ProblemNote
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    body = (request.POST.get('body') or '').strip()
    is_breakthrough = (request.POST.get('is_breakthrough') or '').lower() in ('on', '1', 'true', 'yes')
    if not body:
        messages.error(request, 'Note body is required.')
        return redirect('psa:problem_detail', pk=problem.pk)
    ProblemNote.objects.create(
        problem=problem, user=request.user, body=body,
        is_breakthrough=is_breakthrough,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=problem.organization,
        object_type='psa.ProblemNote', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Added investigation note to problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Note added.')
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_advance_status(request, pk):
    """Advance a Problem's status. Validates RCA gates via `can_advance_to`."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import Problem
    if not user_has_perm(request.user, 'problem_resolve'):
        raise PermissionDenied("You don't have the 'problem_resolve' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_resolve')
    new_status = (request.POST.get('status') or '').strip()
    valid = {s for s, _ in Problem.STATUS_CHOICES}
    if new_status not in valid:
        messages.error(request, 'Invalid status.')
        return redirect('psa:problem_detail', pk=problem.pk)
    if not problem.can_advance_to(new_status):
        messages.error(
            request,
            f'Cannot advance to "{new_status}" — RCA fields incomplete '
            '(known_error needs root_cause + workaround; '
            'resolved needs root_cause + permanent_fix).',
        )
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.status = new_status
    if new_status == 'resolved' and not problem.resolved_at:
        problem.resolved_at = timezone.now()
    if new_status == 'closed' and not problem.closed_at:
        problem.closed_at = timezone.now()
    problem.save(update_fields=['status', 'resolved_at', 'closed_at', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Advanced problem {problem.problem_number} to {new_status}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Problem moved to {problem.get_status_display()}.')
    return redirect('psa:problem_detail', pk=problem.pk)


# ---------------------------------------------------------------------------
# Phase 6.3 — Release management + Service-catalog governance
# ---------------------------------------------------------------------------


def _scoped_release_qs(request):
    """Tenant-scoped ReleaseWindow queryset."""
    from .models import ReleaseWindow
    qs = ReleaseWindow.objects.select_related(
        'organization', 'release_manager', 'created_by',
    ).prefetch_related('changes')
    return _itil_rows(request, qs, 'release_view')


def _release_org_choices(request):
    """Orgs the requester is allowed to file a Release against."""
    return _itil_org_choices(request, 'release_manage')


@login_required
@require_psa_enabled
def release_list(request):
    """Staff queue of release windows, filterable by status."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    from .models import ReleaseWindow
    qs = _scoped_release_qs(request)
    status = (request.GET.get('status') or '').strip()
    valid_statuses = {s for s, _ in ReleaseWindow.STATUS_CHOICES}
    if status in valid_statuses:
        qs = qs.filter(status=status)
    return render(request, 'psa/release_list.html', {
        'releases': qs[:300],
        'status_filter': status,
        'status_choices': ReleaseWindow.STATUS_CHOICES,
        'can_manage': user_has_perm(request.user, 'release_manage'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def release_form(request, pk=None):
    """Create or edit a ReleaseWindow."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from django.contrib.auth.models import User as _User
    from django.utils.dateparse import parse_datetime
    from .models import ReleaseWindow

    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")

    is_edit = pk is not None
    release = None
    if is_edit:
        release = get_object_or_404(_scoped_release_qs(request), pk=pk)
        _require_org_perm(request, release.organization_id, 'release_manage')
        if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
            messages.error(request, f'Cannot edit — release is {release.get_status_display()}.')
            return redirect('psa:release_detail', pk=release.pk)

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        rollback_plan = (request.POST.get('rollback_plan') or '').strip()
        scheduled_start = (request.POST.get('scheduled_start') or '').strip()
        scheduled_end = (request.POST.get('scheduled_end') or '').strip()
        org_id = (request.POST.get('organization') or '').strip()
        manager_id = (request.POST.get('release_manager') or '').strip()

        if not title:
            messages.error(request, 'Title is required.')
            return redirect_to_current_path(request)

        start_dt = parse_datetime(scheduled_start) if scheduled_start else None
        end_dt = parse_datetime(scheduled_end) if scheduled_end else None
        if not start_dt or not end_dt:
            messages.error(request, 'Both scheduled start and scheduled end are required.')
            return redirect_to_current_path(request)

        if is_edit:
            release.title = title
            release.description = description
            release.rollback_plan = rollback_plan
            release.scheduled_start = start_dt
            release.scheduled_end = end_dt
            if manager_id.isdigit():
                try:
                    release.release_manager = _User.objects.get(pk=int(manager_id), is_active=True)
                except _User.DoesNotExist:
                    pass
            elif manager_id == '':
                release.release_manager = None
            release.save()
            AuditLog.log(
                user=request.user, action='update',
                organization=release.organization,
                object_type='psa.ReleaseWindow', object_id=release.pk,
                object_repr=str(release),
                description=f'Edited release window {release.release_number}',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, 'Release saved.')
            return redirect('psa:release_detail', pk=release.pk)

        # CREATE branch
        org_choices = _release_org_choices(request)
        try:
            org = org_choices.get(pk=int(org_id)) if org_id.isdigit() else None
        except Exception:
            org = None
        if org is None:
            messages.error(request, 'Pick a client / organization for this release.')
            return redirect_to_current_path(request)

        manager = None
        if manager_id.isdigit():
            try:
                manager = _User.objects.get(pk=int(manager_id), is_active=True)
            except _User.DoesNotExist:
                manager = None

        release = ReleaseWindow.objects.create(
            organization=org,
            title=title,
            description=description,
            rollback_plan=rollback_plan,
            scheduled_start=start_dt,
            scheduled_end=end_dt,
            release_manager=manager,
            created_by=request.user,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.ReleaseWindow', object_id=release.pk,
            object_repr=str(release),
            description=f'Created release window {release.release_number}: {title[:120]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Release {release.release_number} created.')
        return redirect('psa:release_detail', pk=release.pk)

    # GET
    org_choices = _release_org_choices(request)
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]
    return render(request, 'psa/release_form.html', {
        'release': release,
        'is_edit': is_edit,
        'org_choices': org_choices,
        'candidate_users': candidate_users,
    })


@login_required
@require_psa_enabled
def release_detail(request, pk):
    """Full release view with bundled changes + actions."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ChangeRequest
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_view')
    bundled_changes = release.changes.select_related(
        'organization', 'ticket', 'ticket__ticket_type', 'ticket__status',
    ).order_by('-created_at')
    # Candidate changes the user might add: same org, not already in this release.
    candidate_changes = ChangeRequest.objects.filter(
        organization=release.organization,
    ).exclude(release_windows=release).select_related('ticket')[:200]
    return render(request, 'psa/release_detail.html', {
        'release': release,
        'bundled_changes': bundled_changes,
        'candidate_changes': candidate_changes,
        'can_manage': user_has_perm(request.user, 'release_manage'),
        'can_freeze': user_has_perm(request.user, 'release_freeze'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_add_change(request, pk):
    """Add a ChangeRequest to this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ChangeRequest
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot add changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    change_id = (request.POST.get('change_id') or '').strip()
    if not change_id.isdigit():
        messages.error(request, 'Pick a change to bundle.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = ChangeRequest.objects.filter(
        pk=int(change_id), organization=release.organization,
    ).first()
    if not cr:
        messages.error(request, 'Change not found in this organization.')
        return redirect('psa:release_detail', pk=release.pk)
    # Validate: not already in another active (planned/frozen) release.
    other_active = cr.release_windows.exclude(pk=release.pk).filter(
        status__in=['planned', 'frozen']
    ).first()
    if other_active:
        messages.error(
            request,
            f'That change is already bundled into {other_active.release_number} '
            f'({other_active.get_status_display()}).',
        )
        return redirect('psa:release_detail', pk=release.pk)
    if release.changes.filter(pk=cr.pk).exists():
        messages.info(request, 'That change is already in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.add(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Bundled change {cr.ticket.ticket_number} into release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Bundled {cr.ticket.ticket_number} into {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_remove_change(request, pk, change_pk):
    """Remove a change from this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot remove changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = release.changes.filter(pk=change_pk).first()
    if not cr:
        messages.info(request, 'That change is not in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.remove(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Removed change {cr.ticket.ticket_number} from release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Removed {cr.ticket.ticket_number} from {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_freeze(request, pk):
    """Flip a release to frozen."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('frozen'):
        messages.error(
            request,
            'Cannot freeze: release needs at least one bundled change AND a rollback plan.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'frozen'
    release.is_frozen = True
    if not release.actual_start:
        release.actual_start = timezone.now()
    release.save(update_fields=['status', 'is_frozen', 'actual_start', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Froze release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} frozen.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_complete(request, pk):
    """Mark a release completed."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('completed'):
        messages.error(
            request,
            f'Cannot complete: release is {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'completed'
    release.actual_end = timezone.now()
    release.save(update_fields=['status', 'actual_end', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Completed release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked completed.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_rollback(request, pk):
    """Mark a release rolled-back with a reason."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(
            request,
            f'Cannot roll back: release is already {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    reason = (request.POST.get('rolled_back_reason') or '').strip()
    if not reason:
        messages.error(request, 'Rollback reason is required.')
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'rolled_back'
    release.rolled_back_at = timezone.now()
    release.rolled_back_reason = reason
    release.actual_end = release.actual_end or timezone.now()
    release.save(update_fields=[
        'status', 'rolled_back_at', 'rolled_back_reason', 'actual_end', 'updated_at',
    ])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Rolled back release {release.release_number}: {reason[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked rolled back.')
    return redirect('psa:release_detail', pk=release.pk)


# ---------------------------------------------------------------------------
# Service Catalog governance — propose / approve / reject ServiceCatalogChange
# ---------------------------------------------------------------------------


# The set of ServiceCatalogItem fields a propose-change form is allowed to
# modify. JSON-serializable so we can store before/after snapshots.
_CATALOG_GOVERNED_FIELDS = (
    'name', 'description', 'default_subject', 'default_body',
    'icon', 'is_active', 'sort_order',
)


def _catalog_snapshot(item):
    """Snapshot the governed fields of a ServiceCatalogItem to a dict.
    Includes the guided-request fields (form schema, portal settings,
    routing, availability) so proposals can change them too."""
    from . import catalog_editor
    snap = {f: getattr(item, f) for f in _CATALOG_GOVERNED_FIELDS}
    snap.update(catalog_editor.snapshot(item))
    return snap


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_propose_change(request, pk):
    """Propose a change to a ServiceCatalogItem.

    On GET: render a form pre-filled with the live item.
    On POST: create a ServiceCatalogChange row in `pending` state with
    before_snapshot=live values + after_snapshot=submitted values.
    """
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ServiceCatalogChange
    # The catalog is MSP-wide configuration (its editor is staff-only); a
    # customer role's catalog_* flags never reach it.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change'):
        raise PermissionDenied("You don't have the 'catalog_propose_change' permission.")
    item = _catalog_item_or_404(request, pk)

    if request.method == 'POST':
        before = _catalog_snapshot(item)
        after = dict(before)
        after['name'] = (request.POST.get('name') or item.name).strip()[:120]
        after['description'] = (request.POST.get('description') or '').strip()
        after['default_subject'] = (request.POST.get('default_subject') or '').strip()[:300]
        after['default_body'] = (request.POST.get('default_body') or '').strip()
        after['icon'] = (request.POST.get('icon') or '').strip()[:80]
        after['is_active'] = request.POST.get('is_active') == 'on'
        try:
            after['sort_order'] = int(request.POST.get('sort_order') or 0)
        except ValueError:
            after['sort_order'] = item.sort_order
        from . import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item)
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)
        after.update(guided)
        reason = (request.POST.get('reason') or '').strip()

        # Discard fields with no diff to keep the snapshot tight.
        after_diff = {k: v for k, v in after.items() if before.get(k) != v}
        if not after_diff:
            messages.info(request, 'No changes detected — nothing to propose.')
            return redirect('psa:service_catalog')

        change = ServiceCatalogChange.objects.create(
            catalog_item=item,
            proposed_by=request.user,
            before_snapshot={k: before[k] for k in after_diff.keys()},
            after_snapshot=after_diff,
            reason=reason,
        )
        AuditLog.log(
            user=request.user, action='create',
            object_type='psa.ServiceCatalogChange', object_id=change.pk,
            object_repr=str(change),
            description=f'Proposed change to catalog item "{item.name}" '
                        f'(fields: {", ".join(after_diff.keys())})',
            ip_address=_client_ip(request), path=request.path,
        )
        # Lightweight notification: email the proposer their proposal is in
        # the pending queue. (More robust notification flows live in
        # psa/notifications.py.)
        try:
            from psa.notifications import _send_email
            _send_email(
                request.user,
                f'Catalog change proposal pending: {item.name}',
                f'Your proposed change to "{item.name}" is awaiting approval.',
            )
        except Exception:
            # notifications are best-effort; never block the response.
            pass
        messages.success(
            request,
            f'Proposal submitted for "{item.name}" — pending approval.',
        )
        return redirect('psa:catalog_change_list')

    from . import catalog_editor
    return render(request, 'psa/catalog_propose_change.html', {
        'item': item,
        'queues': Queue.objects.filter(is_active=True).order_by('name'),
        'priorities': TicketPriority.objects.all().order_by('sort_order', 'code'),
        'types': TicketType.objects.filter(is_active=True).order_by('name'),
        **catalog_editor.editor_context(item),
    })


@login_required
@require_psa_enabled
def catalog_change_list(request):
    """Queue of pending ServiceCatalogChange proposals (and recent decisions)."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ServiceCatalogChange
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change') \
            and not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You need catalog_propose_change or catalog_approve_change.")
    status = (request.GET.get('status') or 'pending').strip()
    qs = ServiceCatalogChange.objects.select_related(
        'catalog_item', 'proposed_by', 'decided_by',
    )
    valid = {s for s, _ in ServiceCatalogChange.STATUS_CHOICES}
    if status in valid:
        qs = qs.filter(status=status)
    return render(request, 'psa/catalog_change_list.html', {
        'changes': qs[:300],
        'status_filter': status,
        'status_choices': ServiceCatalogChange.STATUS_CHOICES,
        'can_approve': user_has_perm(request.user, 'catalog_approve_change'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_change_decide(request, pk):
    """Approve or reject a pending ServiceCatalogChange."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from .models import ServiceCatalogChange
    # A customer Owner/Admin role grants catalog_approve_change, and this
    # publishes into the catalog every customer sees: MSP staff only.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You don't have the 'catalog_approve_change' permission.")
    change = get_object_or_404(
        ServiceCatalogChange.objects.select_related('catalog_item', 'proposed_by'),
        pk=pk,
    )
    if request.method == 'POST':
        if change.status != 'pending':
            messages.error(request, f'Already decided ({change.get_status_display()}).')
            return redirect('psa:catalog_change_list')
        action = (request.POST.get('action') or '').strip().lower()
        note = (request.POST.get('note') or '').strip()
        if (action == 'approve' and change.proposed_by_id == request.user.pk
                and not request.user.is_superuser):
            messages.error(request, 'You proposed this change, so someone else has to approve it.')
            return redirect('psa:catalog_change_list')
        if action == 'approve':
            change.decision_note = note
            change.apply(decided_by=request.user)
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Approved + applied catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Approved + applied change to "{change.catalog_item.name}".')
        elif action == 'reject':
            change.status = 'rejected'
            change.decided_by = request.user
            change.decided_at = timezone.now()
            change.decision_note = note
            change.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note'])
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Rejected catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Rejected change to "{change.catalog_item.name}".')
        else:
            messages.error(request, 'Pick approve or reject.')
            return redirect('psa:catalog_change_decide', pk=change.pk)
        return redirect('psa:catalog_change_list')

    # GET: render diff view.
    diff_rows = []
    for field in (change.after_snapshot or {}):
        diff_rows.append({
            'field': field,
            'before': (change.before_snapshot or {}).get(field, ''),
            'after': (change.after_snapshot or {}).get(field, ''),
        })
    return render(request, 'psa/catalog_change_decide.html', {
        'change': change,
        'diff_rows': diff_rows,
    })


# ---------------------------------------------------------------------------
# Phase 7 — Outsourcing: share-ticket-to-partner endpoint + inbound webhook
# ---------------------------------------------------------------------------

import hashlib as _phase7_hashlib
import hmac as _phase7_hmac
import json as _phase7_json
import logging as _phase7_logging
import time as _phase7_time

from django.http import HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt

_phase7_log = _phase7_logging.getLogger('psa.outsourcing')


def _phase7_sign(secret: str, body: bytes) -> str:
    """HMAC-SHA256 hex digest of the request body."""
    return _phase7_hmac.new(
        (secret or '').encode('utf-8'),
        body,
        _phase7_hashlib.sha256,
    ).hexdigest()


def _phase7_post_to_partner(share, payload: dict) -> dict:
    """Fire an HMAC-signed POST to the partner's webhook. Returns
    {'ok': bool, 'status': int, 'error': str}. Never raises."""
    partner = share.partner_org
    url = (partner.partner_endpoint_url or '').strip()
    if not url:
        return {'ok': False, 'status': 0, 'error': 'partner has no endpoint URL'}
    body = _phase7_json.dumps(payload).encode('utf-8')
    sig = _phase7_sign(partner.partner_secret, body)
    # v3.17.715: also sign "<ts>.<path>.<body>" so the receiver can refuse
    # stale or replayed posts and posts aimed at another share. The body-only
    # signature stays for partners on older versions.
    from urllib.parse import urlsplit
    from api_access.webhook_guard import signed_material
    ts = int(timezone.now().timestamp())
    sig_v2 = _phase7_sign(partner.partner_secret,
                          signed_material(ts, body, urlsplit(url).path or '/'))
    import requests as _requests
    from core.safe_http import configured_service_policy, guard_session
    # The endpoint URL is user-supplied: send through the SSRF guard.
    session = guard_session(_requests.Session(), configured_service_policy())
    session.trust_env = False
    try:
        resp = session.post(
            url, data=body, timeout=10, allow_redirects=False,
            headers={
                'Content-Type': 'application/json',
                'X-CST0R-Signature': sig,
                'X-CST0R-Timestamp': str(ts),
                'X-CST0R-Signature-V2': sig_v2,
                'X-CST0R-Share-Pk': str(share.pk),
                'X-CST0R-Partner-Id': str(partner.pk),
                'User-Agent': 'ClientSt0r-Outsourcing/1.0',
            },
        )
    except Exception as e:
        return {'ok': False, 'status': 0, 'error': str(e)[:200]}
    if 200 <= resp.status_code < 300:
        return {'ok': True, 'status': resp.status_code, 'error': ''}
    return {'ok': False, 'status': resp.status_code, 'error': f'HTTP {resp.status_code}'}


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_share(request, ticket_number):
    """Share a ticket with an outsourcing partner via HMAC-signed webhook.

    GET  -> render a pick-a-partner form (only orgs with is_outsourcing_partner=True).
    POST -> create TicketShare row + fire HMAC-signed POST to partner_endpoint_url.

    Permission: outsourcing_share_tickets.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from accounts.permission_utils import user_has_perm
    from core.models import Organization
    from .models import TicketShare

    if not (request.user.is_superuser or user_has_perm(request.user, 'outsourcing_share_tickets')):
        return HttpResponseForbidden('You do not have permission to share tickets to outsourcing partners.')

    ticket = _scoped_ticket_for_write(request, ticket_number)
    partners = Organization.objects.filter(is_outsourcing_partner=True, is_active=True).order_by('name')

    if request.method == 'POST':
        partner_id = request.POST.get('partner_org') or ''
        notes = (request.POST.get('notes') or '').strip()
        try:
            partner = partners.get(pk=partner_id)
        except Organization.DoesNotExist:
            messages.error(request, 'Pick a valid outsourcing partner.')
            return redirect_to_current_path(request)

        share, created = TicketShare.objects.get_or_create(
            ticket=ticket, partner_org=partner,
            defaults={
                'shared_by': request.user,
                'notes': notes,
                'status': 'pending',
            },
        )
        if not created:
            messages.warning(request, f'Already shared with {partner.name}.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))

        # Fire HMAC-signed POST to partner endpoint. Failures don't roll back
        # the share row -- the partner has the webhook ID and can re-pull.
        payload = {
            'event': 'ticket_shared',
            'ticket_number': ticket.ticket_number,
            'subject': ticket.subject,
            'description': ticket.description or '',
            'priority': ticket.priority.code if ticket.priority_id else '',
            # Never the shared secret itself: the X-CST0R-Signature header
            # (HMAC of this body under that secret) is the proof. The id
            # tells the partner which of its keys to verify with.
            'partner_id': partner.pk,
            'share_pk': share.pk,
            'notes': notes,
            'ts': int(_phase7_time.time()),
        }
        result = _phase7_post_to_partner(share, payload)
        share.last_synced_at = timezone.now()
        share.save(update_fields=['last_synced_at'])

        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='psa.TicketShare', object_id=share.pk,
            object_repr=str(share),
            description=f'Shared {ticket.ticket_number} with partner "{partner.name}"',
            ip_address=_client_ip(request), path=request.path,
            extra_data={
                'partner_id': partner.pk,
                'webhook_ok': result.get('ok'),
                'webhook_status': result.get('status'),
                'webhook_error': result.get('error', '')[:200],
            },
        )
        if result.get('ok'):
            messages.success(request, f'Shared with {partner.name}; partner notified.')
        else:
            messages.warning(
                request,
                f'Shared with {partner.name}, but partner webhook failed: '
                f'{result.get("error") or result.get("status")}.',
            )
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))

    # GET: render form
    existing = ticket.shares.select_related('partner_org').all()
    return render(request, 'psa/ticket_share.html', {
        'ticket': ticket,
        'partners': partners,
        'existing_shares': existing,
    })


@csrf_exempt
@require_http_methods(['POST'])
def ticket_partner_webhook(request, share_pk):
    """Public webhook: accepts comment / status updates from a partner.

    Validates HMAC signature in X-CST0R-Signature header against
    partner_org.partner_secret. Body: {event: 'comment'|'status', payload: {...}}.

      * On 'comment'  -> create a TicketComment with is_internal=False, source='partner'.
      * On 'status'   -> map partner status string to local TicketStatus
                         (best-effort match by slug; fall back to 'in_progress').
    """
    from .models import TicketShare

    share = TicketShare.objects.select_related('ticket', 'partner_org').filter(pk=share_pk).first()
    if share is None:
        return JsonResponse({'ok': False, 'error': 'unknown share'}, status=404)

    from api_access import webhook_guard as _wg
    try:
        raw_body = _wg.read_body(request, 128 * 1024)
        ts = _wg.timestamp(request)
    except _wg.Refused as exc:
        return exc.response()
    # A partner on v3.17.715+ also sends X-CST0R-Signature-V2 over
    # "<ts>.<path>.<body>": fresh, and bound to this share's URL. Older
    # partners sign the body only; replays of those are still refused for a day.
    sig_v2 = request.META.get('HTTP_X_CST0R_SIGNATURE_V2') or ''
    v2_required = share.partner_org.partner_signs_v2_since is not None
    if v2_required and not (ts is not None and sig_v2):
        AuditLog.log(
            user=None, action='access_denied', organization=share.ticket.organization,
            object_type='psa.TicketShare', object_id=share.pk, object_repr=str(share),
            description='Partner webhook rejected (share-bound signature required)',
            ip_address=_client_ip(request), path=request.path,
        )
        return HttpResponseForbidden('Share-bound signature required')
    if ts is not None and sig_v2:
        material = _wg.signed_material(ts, raw_body, request.path)
        sig_header = sig_v2
    else:
        ts = None
        material = raw_body
        sig_header = request.headers.get('X-CST0R-Signature') or request.META.get('HTTP_X_CST0R_SIGNATURE') or ''
    secret = share.partner_org.partner_secret or ''
    expected = _phase7_sign(secret, material)
    # No secret means no way to authenticate the partner: an HMAC keyed with
    # the empty string is one anybody can compute. A recalled or declined share is closed.
    if (not secret or share.status in ('recalled', 'declined')
            or not (sig_header and _phase7_hmac.compare_digest(sig_header, expected))):
        AuditLog.log(
            user=None, action='access_denied', organization=share.ticket.organization,
            object_type='psa.TicketShare', object_id=share.pk,
            object_repr=str(share),
            description='Partner webhook rejected (bad signature)',
            ip_address=_client_ip(request), path=request.path,
        )
        return HttpResponseForbidden('Invalid signature')

    if ts is not None and not v2_required:
        type(share.partner_org).objects.filter(pk=share.partner_org_id, partner_signs_v2_since__isnull=True) \
            .update(partner_signs_v2_since=timezone.now())
    receiver = f'ticket_partner:{share.pk}'
    if not _wg.claim(receiver, material, ts is not None):
        return _wg.duplicate_response()
    try:
        response = _ticket_partner_apply(request, share, raw_body)
    except Exception:
        _wg.release(receiver, material)
        raise
    if response.status_code >= 400:
        _wg.release(receiver, material)
    return response


def _ticket_partner_apply(request, share, raw_body):
    from .models import TicketComment, TicketStatus as _TS

    try:
        data = _phase7_json.loads(raw_body.decode('utf-8') or '{}')
    except Exception:
        return JsonResponse({'ok': False, 'error': 'bad json'}, status=400)

    event = (data.get('event') or '').lower()
    payload = data.get('payload') or {}

    if event == 'comment':
        body = (payload.get('body') or '').strip()
        if not body:
            return JsonResponse({'ok': False, 'error': 'empty comment'}, status=400)
        comment = TicketComment.objects.create(
            ticket=share.ticket,
            body=body,
            is_internal=False,
            is_system=False,
            author_name=(payload.get('author') or share.partner_org.name)[:200],
            author_email=(payload.get('author_email') or '')[:254],
            source='partner',
        )
        share.last_synced_at = timezone.now()
        share.save(update_fields=['last_synced_at'])
        AuditLog.log(
            user=None, action='create', organization=share.ticket.organization,
            object_type='psa.TicketComment', object_id=comment.pk,
            object_repr=f'partner comment on {share.ticket.ticket_number}',
            description=f'Inbound partner comment from {share.partner_org.name}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'share_pk': share.pk, 'partner_id': share.partner_org_id},
        )
        return JsonResponse({'ok': True, 'comment_id': comment.pk})

    if event == 'status':
        partner_status = (payload.get('status') or '').strip().lower()
        # Best-effort map partner status string to a local slug.
        # Recognised local share statuses get reflected on the share row;
        # any string is also looked up against TicketStatus.slug (case-insensitive).
        share_map = {
            'accepted': 'accepted',
            'declined': 'declined',
            'completed': 'completed',
            'recalled': 'recalled',
            'pending': 'pending',
        }
        if partner_status in share_map:
            now = timezone.now()
            share.status = share_map[partner_status]
            update_fields = ['status', 'last_synced_at']
            share.last_synced_at = now
            if share.status == 'accepted' and not share.accepted_at:
                share.accepted_at = now
                update_fields.append('accepted_at')
            if share.status == 'completed' and not share.completed_at:
                share.completed_at = now
                update_fields.append('completed_at')
            share.save(update_fields=update_fields)

        # Also try to map onto a local Ticket status. Best-effort -- fallback
        # to in_progress if no match. Skip if partner sent a share-only token.
        # A partner never closes or reopens the local ticket: terminal
        # statuses go through the local closeout rules (resolution,
        # checklist, sign-off, time), so a terminal match only leaves a note.
        local = None
        if partner_status and partner_status not in share_map:
            local = _TS.objects.filter(slug__iexact=partner_status).first()
        if local is not None and local.is_terminal:
            if not (share.ticket.status_id and share.ticket.status.is_terminal):
                TicketComment.objects.create(
                    ticket=share.ticket, is_internal=True, is_system=True,
                    body=(f'{share.partner_org.name} reported status "{local.name}". '
                          f'Close the ticket here once the closeout steps are done.'),
                )
            local = None
        elif local is None:
            local = _TS.objects.filter(slug__in=['in_progress', 'in-progress']).first()
        ticket_closed = bool(share.ticket.status_id and share.ticket.status.is_terminal)
        if local is not None and not ticket_closed and share.ticket.status_id != local.pk:
            share.ticket.status = local
            share.ticket.save(update_fields=['status', 'updated_at'])
        AuditLog.log(
            user=None, action='update', organization=share.ticket.organization,
            object_type='psa.TicketShare', object_id=share.pk,
            object_repr=str(share),
            description=f'Inbound partner status update from {share.partner_org.name}: {partner_status}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'share_pk': share.pk, 'partner_status': partner_status},
        )
        return JsonResponse({'ok': True, 'share_status': share.status})

    return JsonResponse({'ok': False, 'error': 'unknown event'}, status=400)


# ---------------------------------------------------------------------------
# Phase 12 v1 (v3.17.231) — Public CSAT response endpoint
# ---------------------------------------------------------------------------

@require_http_methods(['GET', 'POST'])
@throttled('psa.csat', '30/m', token_rate='30/h')
def csat_respond(request, token):
    """
    Public, token-authenticated CSAT response form. The token is the
    sole auth — recipient doesn't need an account. The latest answer counts:
    the page says when an answer already exists and that submitting again
    changes it. Changes are limited per survey (SR-12) and each change is
    counted on the survey.
    """
    from .models import TicketCSATSurvey
    # Submissions get a tighter limit than page views (the decorator's),
    # checked before the token lookup so a 429 never reveals a valid token.
    if request.method == 'POST' and limited(request, 'psa.csat_submit', '10/m', token, '10/h'):
        from core.public_throttle import too_many_response
        return too_many_response()
    survey = TicketCSATSurvey.lookup(token)
    if survey is None:
        raise Http404('No survey here')

    if request.method == 'POST':
        try:
            rating = int(request.POST.get('rating') or 0)
        except (TypeError, ValueError):
            rating = 0
        if rating < 1 or rating > 5:
            messages.error(request, 'Pick a rating from 1 to 5.')
            return render(request, 'psa/csat_respond.html', {'survey': survey})
        comment = (request.POST.get('comment') or '').strip()[:2000]
        if survey.responded_at and limited(request, 'psa.csat_change', '5/h', token, '5/d'):
            messages.error(request, 'This answer has been changed several times already. Try again later.')
            return render(request, 'psa/csat_respond.html', {'survey': survey}, status=429)
        survey.rating = rating
        survey.comment = comment
        survey.responded_at = timezone.now()
        survey.responded_ip = _client_ip(request)
        survey.save(update_fields=['rating', 'comment', 'responded_at',
                                    'responded_ip'])
        return render(request, 'psa/csat_thanks.html', {'survey': survey})

    return render(request, 'psa/csat_respond.html', {'survey': survey})


# ---------------------------------------------------------------------------
# Phase 25 v1 (v3.17.242) — Timesheet Approval Workflow
# ---------------------------------------------------------------------------

def _week_bounds(d):
    """Return (Monday, Sunday) of the week containing `d`."""
    from datetime import timedelta as _td
    monday = d - _td(days=d.weekday())
    sunday = monday + _td(days=6)
    return monday, sunday


@login_required
@require_psa_enabled
def my_timesheet(request, year=None, week=None):
    """
    Phase 25 (v3.17.242): show the requesting user's time entries for
    a given week and let them submit the bundle for approval.

    URL: /psa/timesheet/                    → current week
         /psa/timesheet/<year>/<week>/      → ISO year+week
    """
    from datetime import date as _date, timedelta as _td
    from .models import TimesheetSubmission, TicketTimeEntry
    if year is None or week is None:
        today = timezone.localdate()
        period_start, period_end = _week_bounds(today)
    else:
        try:
            period_start = _date.fromisocalendar(int(year), int(week), 1)
            period_end = period_start + _td(days=6)
        except (TypeError, ValueError):
            messages.error(request, 'Invalid week identifier.')
            return redirect('psa:my_timesheet')

    entries = (TicketTimeEntry.objects
               .filter(user=request.user,
                       started_at__date__gte=period_start,
                       started_at__date__lte=period_end)
               .select_related('ticket', 'ticket__priority', 'submission', 'rejected_by')
               .order_by('started_at'))

    # The week's latest revision. Revision 2+ exists only when entries were
    # returned from an approved week and then resubmitted.
    submission = (TimesheetSubmission.objects
                  .filter(user=request.user,
                          period_start=period_start, period_end=period_end)
                  .order_by('-revision').first())

    total_min = sum((e.duration_minutes or 0) for e in entries)
    billable_min = sum((e.duration_minutes or 0) for e in entries if e.is_billable)
    unsubmitted = [e for e in entries if not e.submission_id]
    returned = [e for e in unsubmitted if e.rejection_reason or e.rejected_at]

    if request.method == 'POST':
        if submission and submission.status == 'pending':
            messages.warning(request, 'Already submitted (pending).')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        if submission and submission.status == 'approved' and not unsubmitted:
            messages.warning(request, 'Already submitted (approved).')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        if not unsubmitted:
            messages.error(request, 'Nothing to submit — log some time first.')
            return redirect('psa:my_timesheet_iso', year=period_start.isocalendar()[0],
                            week=period_start.isocalendar()[1])
        notes = (request.POST.get('notes') or '').strip()[:5000]
        if submission and submission.status == 'rejected':
            submission.status = 'pending'
            submission.submitter_notes = notes
            submission.decided_by = None
            submission.decided_at = None
            submission.decision_notes = ''
            submission.save()
        elif submission and submission.status == 'approved':
            # Returned (or newly logged) entries in an approved week go up as
            # a new revision; the approved one stays approved and locked.
            submission = TimesheetSubmission.objects.create(
                user=request.user,
                period_start=period_start, period_end=period_end,
                status='pending', submitter_notes=notes,
                revision=submission.revision + 1,
            )
        else:
            submission = TimesheetSubmission.objects.create(
                user=request.user,
                period_start=period_start, period_end=period_end,
                status='pending', submitter_notes=notes,
            )
        TicketTimeEntry.objects.filter(pk__in=[e.pk for e in unsubmitted]).update(
            submission=submission, rejection_reason='', rejected_at=None,
            rejected_by=None)
        from .models import TimeEntryAuditEvent
        TimeEntryAuditEvent.record_for_entries(
            unsubmitted, action='submitted', actor=request.user, submission=submission,
            note=notes)
        messages.success(request,
            f'Submitted {len(unsubmitted)} entries for the week of {period_start}.')
        return redirect('psa:my_timesheet_iso',
                        year=period_start.isocalendar()[0],
                        week=period_start.isocalendar()[1])

    iso_year, iso_week, _iso_day = period_start.isocalendar()
    return render(request, 'psa/my_timesheet.html', {
        'period_start': period_start,
        'period_end': period_end,
        'iso_year': iso_year,
        'iso_week': iso_week,
        'entries': entries,
        'total_minutes': total_min,
        'billable_minutes': billable_min,
        'submission': submission,
        'unsubmitted_count': len(unsubmitted),
        'returned_entries': returned,
    })


@login_required
@require_psa_enabled
def timesheet_approval_queue(request):
    """Staff queue of pending TimesheetSubmissions to approve/reject."""
    from .models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff/superuser can review timesheets.')
        return redirect('core:dashboard')
    pending = (TimesheetSubmission.objects.filter(status='pending')
               .select_related('user').order_by('-submitted_at')
               .prefetch_related('entries__ticket', 'entries__audit_events__actor'))
    decided = (TimesheetSubmission.objects
               .exclude(status__in=['pending', 'draft'])
               .select_related('user', 'decided_by').prefetch_related('entry_events')
               .order_by('-decided_at'))
    # Technician / decision filters (saved views:
    # core.workspace SAVED_VIEW_LISTS['timesheets']).
    from django.contrib.auth import get_user_model
    tech_ids = set(TimesheetSubmission.objects.exclude(status='draft')
                   .values_list('user_id', flat=True).distinct())
    tech = request.GET.get('tech') or ''
    if tech.isdigit() and int(tech) in tech_ids:
        pending = pending.filter(user_id=int(tech))
        decided = decided.filter(user_id=int(tech))
    else:
        tech = ''
    decision = request.GET.get('decision') or ''
    if decision in ('approved', 'rejected'):
        decided = decided.filter(status=decision)
    else:
        decision = ''
    return render(request, 'psa/timesheet_approval_queue.html', {
        'pending': pending,
        'decided': decided[:50],
        'technicians': get_user_model().objects.filter(pk__in=tech_ids).order_by('username'),
        'tech_filter': tech,
        'decision_filter': decision,
        'has_filters': bool(tech or decision),
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def timesheet_decide(request, pk):
    """Staff approve / reject a TimesheetSubmission."""
    from .models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff can decide timesheets.')
        return redirect('core:dashboard')
    submission = get_object_or_404(TimesheetSubmission, pk=pk, status='pending')
    if submission.user_id == request.user.pk and not request.user.is_superuser:
        messages.error(request, 'Your own timesheet has to be decided by someone else.')
        return redirect('psa:timesheet_approval_queue')
    decision = request.POST.get('decision') or ''
    notes = (request.POST.get('notes') or '').strip()[:5000]
    # Per-entry returns: `return_entry_ids` (multi) with `return_reason_<id>`
    # each; the decision notes stand in for a blank reason.
    returns = {}
    entry_ids = set(submission.entries.values_list('pk', flat=True))
    for raw in request.POST.getlist('return_entry_ids'):
        try:
            entry_id = int(raw)
        except (TypeError, ValueError):
            continue
        if entry_id in entry_ids:
            returns[entry_id] = ((request.POST.get(f'return_reason_{entry_id}') or '').strip()
                                 or notes)[:5000]
    if returns and decision == 'approve':
        if not all(returns.values()):
            messages.error(request, 'Give a reason for each entry you send back.')
            return redirect('psa:timesheet_approval_queue')
        outcome = submission.decide_with_returns(returns, user=request.user, notes=notes)
        if outcome == 'approved':
            messages.success(request,
                f'Approved {submission.user.username}\'s week of {submission.period_start}; '
                f'{len(returns)} entr{"y" if len(returns) == 1 else "ies"} sent back to fix '
                f'and resubmit.')
        else:
            messages.success(request,
                f'Every entry was sent back, so {submission.user.username}\'s week of '
                f'{submission.period_start} is rejected.')
    elif decision == 'approve':
        submission.approve(user=request.user, notes=notes)
        messages.success(request,
            f'Approved {submission.user.username}\'s week of {submission.period_start}.')
    elif decision == 'reject':
        submission.reject(user=request.user, notes=notes)
        messages.success(request,
            f'Rejected {submission.user.username}\'s week of {submission.period_start}; '
            f'their entries are detached so they can fix and re-submit.')
    else:
        messages.error(request, 'Pick approve or reject.')
    return redirect('psa:timesheet_approval_queue')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def timesheet_bulk_decide(request):
    """
    Phase 25 v2 (v3.17.249): bulk approve / reject TimesheetSubmissions
    by pk. POST `submission_ids` (multi-value) and `decision` (approve | reject).
    Staff/superuser only.
    """
    from .models import TimesheetSubmission
    if not _may_approve_timesheets(request):
        messages.error(request, 'Only staff can decide timesheets.')
        return redirect('core:dashboard')
    decision = request.POST.get('decision') or ''
    if decision not in ('approve', 'reject'):
        messages.error(request, 'Pick approve or reject.')
        return redirect('psa:timesheet_approval_queue')
    ids = request.POST.getlist('submission_ids')
    qs = TimesheetSubmission.objects.filter(pk__in=ids, status='pending')
    if not request.user.is_superuser:
        qs = qs.exclude(user=request.user)  # never your own (see timesheet_decide)
    notes = (request.POST.get('notes') or '').strip()[:5000]
    from core.bulk_preview import render_preview, wants_preview
    if wants_preview(request):
        # 113.11: the submissions this decision would change, before it runs.
        from django.urls import reverse
        affected = list(qs.select_related('user').order_by('period_start', 'user__username'))
        verb = 'Approve' if decision == 'approve' else 'Reject'
        return render_preview(
            request, title=f'{verb} timesheets', action_label=verb, danger=decision == 'reject',
            rows=[{'label': f'{sub.user.username}, week of {sub.period_start}',
                   'detail': f'{sub.total_minutes} min, {sub.total_billable_minutes} billable'}
                  for sub in affected],
            skipped=len([i for i in ids if str(i).isdigit()]) - len(affected),
            note=('Rejected weeks have their entries detached so the technician can fix and '
                  're-submit them.') if decision == 'reject' else '',
            columns=('Timesheet', 'Time'),
            cancel_url=reverse('psa:timesheet_approval_queue'))
    n = 0
    for sub in qs:
        if decision == 'approve':
            sub.approve(user=request.user, notes=notes)
        else:
            sub.reject(user=request.user, notes=notes)
        n += 1
    if n:
        verb = 'approved' if decision == 'approve' else 'rejected'
        messages.success(request, f'{verb.capitalize()} {n} timesheet{"s" if n != 1 else ""}.')
    else:
        messages.info(request, 'No pending submissions matched.')
    return redirect('psa:timesheet_approval_queue')


def _may_approve_timesheets(request):
    """Timesheet review: superusers, and MSP staff whose role holds
    timesheets_approve everywhere (64.8; derived from resourcing_approve_leave,
    the flag that gated it before, for existing roles). Staff without a
    global role keep the access they had."""
    if request.user.is_superuser:
        return True
    if not getattr(request, 'is_staff_user', False):
        return False
    from accounts.permission_utils import orgs_with_perm
    return orgs_with_perm(request.user, 'timesheets_approve') is None


def _can_see_time_entry_history(user, entry, request):
    """The entry's own technician, or staff who can see its ticket (117.49:
    any staff member read any customer's entry by pk)."""
    if user.is_superuser or entry.user_id == user.pk:
        return True
    if not getattr(request, 'is_staff_user', False):
        return False
    return _scoped_ticket_qs(request).filter(pk=entry.ticket_id).exists()


@login_required
@require_psa_enabled
def time_entry_history(request, pk):
    """Phase 25: one time entry's approval trail — submitted, approved or
    rejected (by whom, when, with what note) and any change after approval.
    Staff, superusers and the entry's own technician."""
    from .models import TicketTimeEntry, TimeEntryAuditEvent
    entry = TicketTimeEntry.objects.select_related('ticket', 'user', 'submission').filter(pk=pk).first()
    events = TimeEntryAuditEvent.objects.filter(entry_ref=pk).select_related('actor', 'submission')
    if entry is None:
        # Deleted: the trail remains, for staff who see every customer's
        # tickets only (the ticket, and so its customer, is gone: 117.49).
        from accounts.permission_utils import orgs_with_perm
        if not (request.user.is_superuser or (getattr(request, 'is_staff_user', False)
                                              and orgs_with_perm(request.user, 'tickets_view') is None)) \
                or not events.exists():
            raise Http404
    elif not _can_see_time_entry_history(request.user, entry, request):
        raise Http404
    locked = bool(entry and entry.submission_id and entry.submission.status == 'approved')
    return render(request, 'psa/time_entry_history.html', {
        'entry': entry, 'entry_ref': pk, 'events': events, 'locked': locked,
        'can_correct': locked and request.user.is_superuser,
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_correct(request, pk):
    """Phase 25: a superuser changes an entry after its timesheet was
    approved. A reason is required and the change is recorded field by
    field on the entry's trail (and in the audit log)."""
    from .models import TicketTimeEntry
    if not request.user.is_superuser:
        raise Http404
    entry = get_object_or_404(TicketTimeEntry.objects.select_related('submission', 'ticket'), pk=pk)
    back = redirect('psa:time_entry_history', pk=pk)
    if not (entry.submission_id and entry.submission.status == 'approved'):
        messages.info(request, 'This entry is not locked by an approved timesheet.')
        return back
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'Give a reason for changing an approved entry.')
        return back
    try:
        minutes = int(request.POST.get('duration_minutes') or entry.duration_minutes)
        if minutes < 0:
            raise ValueError
    except ValueError:
        messages.error(request, 'Minutes must be a whole number, zero or more.')
        return back
    entry.duration_minutes = minutes
    entry.is_billable = (request.POST.get('is_billable') or '') in ('1', 'on', 'true')
    # Phase 101.5: a classification change on approved time goes through
    # here (save re-allocates the prepaid hours through the ledger), never
    # on time already on a live invoice.
    from .billing import ticket_charges as _tc
    cls = (request.POST.get('classification') or '').strip()
    if cls and cls in _tc.CLASSIFICATION_CODES and cls != entry.classification:
        if _tc.entry_on_invoice(entry):
            messages.error(request, 'This time is on an invoice. Void or credit the invoice before '
                                    'reclassifying it.')
            return back
        entry.classification = cls
    elif entry.classification and entry.is_billable != (
            entry.classification not in TicketTimeEntry.NO_CHARGE_CLASSIFICATIONS):
        # Only the billable box changed: keep the classification in step.
        entry.classification = 'billable' if entry.is_billable else 'non_billable'
    entry.notes = (request.POST.get('notes') if 'notes' in request.POST else entry.notes) or ''
    entry.save(_force_unlock=True, _audit_user=request.user, _audit_note=reason)
    AuditLog.log(
        user=request.user, action='update', organization=entry.ticket.organization,
        object_type='psa.TicketTimeEntry', object_id=entry.pk,
        object_repr=f'time entry {entry.pk} on {entry.ticket.ticket_number}',
        description=f'Changed approved time entry {entry.pk}: {reason[:200]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Entry changed; the change is on its approval trail.')
    return back


@login_required
@require_psa_enabled
@audited_export('timesheet_payroll_export', object_type='psa.TimesheetSubmission')
def timesheet_payroll_export(request):
    """
    Phase 25 v2 (v3.17.249): payroll CSV export. Returns approved
    TimesheetSubmission rows in a date range, one row per (tech, week)
    with total minutes + billable minutes. Tools like QuickBooks Time /
    Gusto can map this directly.

    Query params:
      ?start=YYYY-MM-DD&end=YYYY-MM-DD
        — period_start within the inclusive range. Defaults to last 30
          days.
    """
    from .models import TimesheetSubmission
    from datetime import date as _date, timedelta as _td
    from django.http import HttpResponse
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    if not (request.user.is_superuser or is_staff):
        messages.error(request, 'Only staff can export payroll.')
        return redirect('core:dashboard')
    # Every technician's hours: the team-view flag (MSP staff without a
    # global role keep it, as before).
    from accounts.permission_utils import orgs_with_perm
    if orgs_with_perm(request.user, 'resourcing_view_team') is not None:
        raise PermissionDenied("You don't have the 'resourcing_view_team' permission.")
    # Payroll data (64.8): also resourcing_view_payroll.
    from accounts.permission_utils import staff_holds_everywhere
    if not staff_holds_everywhere(request.user, 'resourcing_view_payroll'):
        raise PermissionDenied("You don't have the 'resourcing_view_payroll' permission.")

    today = _date.today()
    try:
        start = _date.fromisoformat(request.GET.get('start') or
                                     (today - _td(days=30)).isoformat())
        end = _date.fromisoformat(request.GET.get('end') or today.isoformat())
    except ValueError:
        messages.error(request, 'Invalid date range.')
        return redirect('psa:timesheet_approval_queue')

    qs = (TimesheetSubmission.objects
          .filter(status='approved',
                  period_start__gte=start, period_start__lte=end)
          .select_related('user', 'decided_by').order_by('user__username', 'period_start'))

    resp = HttpResponse(content_type='text/csv')
    resp['Content-Disposition'] = (
        f'attachment; filename="payroll-{start.isoformat()}-to-{end.isoformat()}.csv"'
    )
    w = csv_safe.writer(resp)
    w.writerow([
        'Username', 'Email', 'Period start', 'Period end',
        'Total minutes', 'Billable minutes', 'Approved at', 'Approved by',
    ])
    for sub in qs:
        w.writerow([
            sub.user.username,
            sub.user.email or '',
            sub.period_start.isoformat(),
            sub.period_end.isoformat(),
            sub.total_minutes,
            sub.total_billable_minutes,
            sub.decided_at.isoformat() if sub.decided_at else '',
            sub.decided_by.username if sub.decided_by_id else '',
        ])
    return resp


# ---------------------------------------------------------------------------
# Phase 46 (v3.17.533) — job kit: what the tech has to take to the job
# ---------------------------------------------------------------------------

def _kit_ticket(request, ticket_number):
    """Fetch a ticket for kit editing, scoped exactly as ticket_detail is.

    Reuses `_scoped_ticket_qs` plus the same cross-org refusal, so the kit
    endpoints cannot become a way to reach a ticket the detail page would hide.
    """
    org = get_request_organization(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request),
                               ticket_number=ticket_number)
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if ticket.organization_id != getattr(org, 'id', None):
            raise Http404('Ticket not found')
    return ticket


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_add(request, ticket_number):
    """Add one line to the kit list."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction
    from psa.models import TicketKitItem

    ticket = _kit_ticket(request, ticket_number)
    kind = request.POST.get('kind') or ''
    if kind not in dict(TicketKitItem.KIND_CHOICES):
        messages.error(request, 'Pick what kind of item this is.')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)

    try:
        quantity = max(1, int(request.POST.get('quantity') or 1))
    except (TypeError, ValueError):
        quantity = 1

    item = TicketKitItem(
        organization=ticket.organization, ticket=ticket, kind=kind,
        quantity=quantity,
        description=(request.POST.get('description') or '').strip()[:255],
        notes=(request.POST.get('notes') or '').strip()[:255],
    )

    # Resolve the referenced row within the ticket's own organization — a tool
    # id from another tenant must not attach here.
    if kind == TicketKitItem.KIND_TOOL:
        item.tool = Tool.objects.for_organization(
            ticket.organization).filter(pk=request.POST.get('tool') or 0).first()
    elif kind == TicketKitItem.KIND_INVENTORY:
        item.inventory_item = InventoryItem.objects.for_organization(
            ticket.organization).filter(
                pk=request.POST.get('inventory_item') or 0).first()

    try:
        item.full_clean(exclude=['organization', 'ticket'])
        # The save needs its own savepoint. Catching IntegrityError without one
        # leaves the surrounding transaction broken, so every later query in the
        # request — including rendering the redirect target — fails too. The
        # duplicate is an expected outcome here, not an exceptional one.
        with transaction.atomic():
            item.save()
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    except IntegrityError:
        messages.warning(
            request,
            'That is already on the list — change its quantity instead of '
            'adding a second line.')
    else:
        messages.success(request, f'Added {item.label} to the kit list.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_remove(request, ticket_number, pk):
    _staff_or_403(request)  # technician operation; customers use the portal
    ticket = _kit_ticket(request, ticket_number)
    removed = ticket.kit_items.filter(pk=pk).first()
    if removed:
        label = removed.label
        removed.delete()
        messages.success(request, f'Removed {label}.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_toggle_packed(request, ticket_number, pk):
    """Tick a line off while loading the van, or untick it."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.utils import timezone as _tz

    ticket = _kit_ticket(request, ticket_number)
    item = get_object_or_404(ticket.kit_items, pk=pk)
    item.packed = not item.packed
    item.packed_at = _tz.now() if item.packed else None
    item.packed_by = request.user if item.packed else None
    item.save(update_fields=['packed', 'packed_at', 'packed_by', 'updated_at'])

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'packed': item.packed})
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Phase 35.1 (v3.17.548) — project templates
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_template_list(request):
    from .models import ProjectTemplate
    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return render(request, 'psa/project_template_list.html', {
        'templates': qs.prefetch_related('template_tasks').order_by('name'),
    })


@login_required
@require_psa_enabled
def project_template_detail(request, pk):
    from .models import ProjectTemplate, ProjectTemplateTask

    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    template = get_object_or_404(qs, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action') or 'save'

        if action == 'add_task':
            title = (request.POST.get('title') or '').strip()[:300]
            if not title:
                messages.error(request, 'A task needs a title.')
                return redirect('psa:project_template_detail', pk=template.pk)
            hours = request.POST.get('estimated_hours') or None
            offset = request.POST.get('due_offset_days')
            ProjectTemplateTask.objects.create(
                template=template,
                title=title,
                description=(request.POST.get('description') or '').strip(),
                is_milestone=request.POST.get('is_milestone') == 'on',
                estimated_hours=hours or None,
                # Written out rather than `or None`, which would read a
                # submitted 0 — "due on the start date" — as "no date".
                due_offset_days=(int(offset) if (offset or '').strip() else None),
                sort_order=template.template_tasks.count(),
            )
            messages.success(request, 'Task added to the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete_task':
            task = template.template_tasks.filter(
                pk=request.POST.get('task_id')).first()
            if task:
                task.delete()
                messages.success(request, 'Task removed from the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete':
            template.delete()
            messages.success(
                request,
                'Template deleted. Projects already built from it keep their '
                'tasks — they were copied, not linked.')
            return redirect('psa:project_template_list')

        template.name = (request.POST.get('name') or template.name).strip()[:200]
        template.description = (request.POST.get('description') or '').strip()
        template.is_active = request.POST.get('is_active') == 'on'
        template.save()
        messages.success(request, 'Template saved.')
        return redirect('psa:project_template_detail', pk=template.pk)

    return render(request, 'psa/project_template_detail.html', {
        'template': template,
        'tasks': template.template_tasks.order_by('sort_order', 'id'),
    })


@login_required
@require_psa_enabled
def project_template_create(request):
    from .models import ProjectTemplate

    org = get_request_organization(request)
    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()[:200]
        if not name:
            messages.error(request, 'A template needs a name.')
            return redirect('psa:project_template_list')
        if org is None:
            messages.error(
                request,
                'Pick an organization before creating a template — a template '
                'belongs to the MSP that owns it.')
            return redirect('psa:project_template_list')
        if ProjectTemplate.objects.filter(organization=org, name=name).exists():
            messages.error(request, 'A template with that name already exists.')
            return redirect('psa:project_template_list')
        template = ProjectTemplate.objects.create(
            organization=org, name=name,
            description=(request.POST.get('description') or '').strip(),
            created_by=request.user,
        )
        messages.success(request, 'Template created. Add its tasks below.')
        return redirect('psa:project_template_detail', pk=template.pk)
    return redirect('psa:project_template_list')


@login_required
@require_psa_enabled
def project_apply_template(request, pk):
    """Copy a template's tasks onto an existing project."""
    from .models import Project, ProjectTemplate

    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)

    template = ProjectTemplate.objects.filter(
        pk=request.POST.get('template'),
        organization=project.organization).first()
    if template is None:
        messages.error(request, 'That template is not available for this project.')
        return redirect('psa:project_detail', pk=project.pk)

    created = template.apply_to(project, created_by=request.user)
    messages.success(
        request,
        f'Added {len(created)} task(s) from "{template.name}". They are copies — '
        f'editing the template later will not change this project.')
    return redirect('psa:project_detail', pk=project.pk)


# ---------------------------------------------------------------------------
# Phase 35.4 (v3.17.550) — spawn a ticket from a project task
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_task_to_ticket(request, task_pk):
    """Create a ticket for a project task, and link the two.

    A task and a ticket are not the same thing and this does not try to merge
    them: the task stays the unit of project planning, the ticket becomes the
    unit of work with time, SLA and comments hanging off it. The link is the
    task's existing `related_ticket`.
    """
    from .models import ProjectTask, Queue, Ticket, TicketPriority, TicketStatus, TicketType

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project', 'assigned_to')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=task.project_id)
    _require_org_perm(request, task.project.organization_id, 'tickets_create')

    # One ticket per task. A second would split the time entries across two
    # records and quietly break the project's actual-hours figure.
    if task.related_ticket_id:
        messages.info(
            request,
            f'This task already has ticket {task.related_ticket.ticket_number}.')
        return redirect('psa:project_detail', pk=task.project_id)

    project = task.project
    status = (TicketStatus.objects.filter(slug='new').first()
              or TicketStatus.objects.first())
    queue = Queue.objects.first()
    priority = TicketPriority.objects.first()
    ticket_type = TicketType.objects.first()
    if not all([status, queue, priority, ticket_type]):
        messages.error(
            request,
            'Ticket defaults are missing — seed the PSA reference data first.')
        return redirect('psa:project_detail', pk=project.pk)

    ticket = Ticket.objects.create(
        organization=project.organization,
        subject=task.title[:300],
        description=task.description,
        project=project,
        status=status,
        queue=queue,
        priority=priority,
        ticket_type=ticket_type,
        assigned_to=task.assigned_to,
        source='manual',
    )
    # The ticket inherits the task's due date as its resolution target: a task
    # due Friday whose ticket has no date would drop off every SLA view.
    if task.due_date:
        from datetime import datetime, time as _time
        ticket.resolution_due_at = timezone.make_aware(
            datetime.combine(task.due_date, _time(17, 0)))
        ticket.save(update_fields=['resolution_due_at'])

    task.related_ticket = ticket
    task.save(update_fields=['related_ticket', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=f'Created from project task "{task.title}"',
        ip_address=_client_ip(request), path=request.path,
    )

    messages.success(
        request,
        f'Created {ticket.ticket_number} from "{task.title}". Time logged on it '
        f'counts towards this project\'s actuals.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Phase 35.5 (v3.17.554) — timeline / Gantt view
# ---------------------------------------------------------------------------

def _timeline_rows(project):
    """Task bars positioned as percentages across the project's date span.

    Percentages rather than pixels so the chart is responsive without
    JavaScript having to lay it out — the browser already knows how wide the
    container is and CSS can do the rest.
    """
    from datetime import timedelta

    tasks = list(
        project.tasks.select_related('assigned_to')
        .prefetch_related('depends_on')
        .order_by('sort_order', 'id')
    )
    scheduled = [t for t in tasks if t.is_scheduled]
    if not scheduled:
        return {'rows': [], 'unscheduled': tasks, 'start': None, 'end': None,
                'days': 0, 'months': []}

    start = min(t.bar_start for t in scheduled)
    end = max(t.bar_end for t in scheduled)
    # A project whose tasks all fall on one day would divide by zero; give it
    # a day of width so the bar has somewhere to sit.
    span_days = max((end - start).days + 1, 1)

    rows = []
    index_by_id = {}
    for position, task in enumerate(scheduled):
        offset = (task.bar_start - start).days
        width = max((task.bar_end - task.bar_start).days + 1, 1)
        index_by_id[task.pk] = position
        rows.append({
            'task': task,
            'left_percent': round(offset * 100.0 / span_days, 4),
            'width_percent': round(width * 100.0 / span_days, 4),
            'position': position,
            'is_blocked': task.is_blocked,
            'depends_on_ids': [d.pk for d in task.depends_on.all()],
        })

    # Dependency arrows, as (from_row, to_row) pairs the template can draw
    # between. Edges pointing at an unscheduled task are dropped rather than
    # drawn to nowhere.
    edges = []
    for row in rows:
        for dep_id in row['depends_on_ids']:
            if dep_id in index_by_id:
                edges.append({'from': index_by_id[dep_id], 'to': row['position']})

    # Month labels across the top.
    months = []
    cursor = start.replace(day=1)
    while cursor <= end:
        offset = max((cursor - start).days, 0)
        months.append({
            'label': cursor.strftime('%b %Y'),
            'left_percent': round(offset * 100.0 / span_days, 4),
        })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    return {
        'rows': rows,
        'edges': edges,
        'unscheduled': [t for t in tasks if not t.is_scheduled],
        'start': start,
        'end': end,
        'days': span_days,
        'months': months,
    }


@login_required
@require_psa_enabled
def project_timeline(request, pk):
    """Gantt-style plan for one project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    context = _timeline_rows(project)
    context['item'] = project
    return render(request, 'psa/project_timeline.html', context)


@login_required
@require_psa_enabled
def project_task_reschedule(request, task_pk):
    """Move a task's bar. Backs the drag handler and the date inputs alike."""
    from datetime import date as _date

    from .models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)

    def _parse(name):
        raw = (request.POST.get(name) or '').strip()
        if not raw:
            return None, False
        try:
            return _date.fromisoformat(raw), True
        except ValueError:
            return None, False

    start, start_ok = _parse('start_date')
    due, due_ok = _parse('due_date')

    if not start_ok and not due_ok:
        messages.error(request, 'Give the task a start date, a due date, or both.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if start and due and due < start:
        messages.error(request, 'A task cannot be due before it starts.')
        return redirect('psa:project_timeline', pk=task.project_id)

    task.start_date = start
    task.due_date = due
    task.save(update_fields=['start_date', 'due_date', 'updated_at'])

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        from django.http import JsonResponse
        return JsonResponse({
            'ok': True,
            'start_date': start.isoformat() if start else None,
            'due_date': due.isoformat() if due else None,
        })

    messages.success(request, f'Rescheduled "{task.title}".')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_task_dependency(request, task_pk):
    """Add or remove a "must finish first" edge between two tasks."""
    from .models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)

    other = ProjectTask.objects.filter(
        pk=request.POST.get('depends_on'), project=task.project).first()
    if other is None:
        messages.error(request, 'That task is not part of this project.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if request.POST.get('action') == 'remove':
        task.depends_on.remove(other)
        messages.success(request, 'Dependency removed.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if task.add_dependency(other):
        messages.success(
            request, f'"{task.title}" now waits for "{other.title}".')
    else:
        messages.error(
            request,
            'That would create a circular dependency — the two tasks would '
            'each be waiting for the other.')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_generate_invoice(request, pk):
    """Phase 35.6 (v3.17.555): raise a draft invoice from a project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(_for_customer(request, qs), pk=pk)
    _require_org_perm(request, project.client_org_id or project.organization_id, 'billing_send_invoices')

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)

    invoice, message = project.generate_invoice(created_by=request.user)
    if invoice is None:
        messages.error(request, message)
        return redirect('psa:project_detail', pk=project.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=f'Generated from project "{project.name}"',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{message} It is a draft — nothing has been sent.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


# ---------------------------------------------------------------------------
# My Work — technician workspace (/psa/my-work/)
# ---------------------------------------------------------------------------

MY_WORK_LIMIT = 25


def _my_work_approvals(request):
    """Pending approval queues this user can act on. MSP staff only.

    Each entry reuses the scoping of the page its link opens, so a count here
    matches what that page lists:
      * PSA approvals — approval_list (current customer if one is selected,
        else every customer for MSP staff), status pending.
      * Timesheets   — timesheet_approval_queue (superuser / Staff profile).
      * Change CAB   — pending_cab changes where this user is a required
        approver and has not voted yet (needs change_approve_cab). The linked
        list shows every pending_cab change, not only the ones awaiting you.
      * Invoices     — invoice_list scoping, requires_approval set; shown to
        whoever invoice_approve admits (require_admin: a superuser, MSP staff
        whose grants hold an admin permission, or an admin membership; 117.44:
        not the Django admin-site flag).
    """
    from accounts.permission_utils import user_has_perm
    from .models import Invoice, TimesheetSubmission

    org = get_request_organization(request)
    staff_flag = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    queues = []

    approvals = PSAApproval.objects.select_related('related_ticket', 'requested_by')
    if org is not None:
        approvals = approvals.filter(organization=org)
    elif not staff_flag:
        approvals = approvals.none()
    else:
        approvals = scope_staff_approvals(approvals, request.user)
    approvals = approvals.filter(status='pending').order_by('-requested_at')
    approvals_url = reverse('psa:approval_list') + '?status=pending'

    def _approval_rows(qs):
        return [{
            'title': a.object_repr or f'{a.get_kind_display()} #{a.pk}',
            'context': (a.get_kind_display()
                        + (' · customer sign-off' if a.is_client_approval else '')),
            'when': a.requested_at,
            'url': approvals_url,
        } for a in qs]
    queues.append({
        'key': 'psa', 'label': 'Approvals', 'icon': 'fa-circle-check',
        'count': approvals.count(),
        'url': approvals_url,
        'items': _approval_rows(approvals[:5]),
        # Phase 110.4: every record the count counts (the dashboard figure's
        # records page and CSV); evaluated only when asked for.
        'records': (lambda qs=approvals: _approval_rows(qs)),
    })

    if staff_flag:
        sheets = (TimesheetSubmission.objects.filter(status='pending')
                  .select_related('user').order_by('-submitted_at'))
        sheets_url = reverse('psa:timesheet_approval_queue')

        def _sheet_rows(qs):
            return [{
                'title': (f'{s.user.get_full_name() or s.user.username} '
                          f'— week of {s.period_start}'),
                'context': '', 'when': s.submitted_at, 'url': sheets_url,
            } for s in qs]
        queues.append({
            'key': 'timesheets', 'label': 'Timesheets', 'icon': 'fa-clock',
            'count': sheets.count(),
            'url': sheets_url,
            'items': _sheet_rows(sheets[:5]),
            'records': (lambda qs=sheets: _sheet_rows(qs)),
        })

    if user_has_perm(request.user, 'change_approve_cab'):
        changes = (_scoped_change_request_qs(request)
                   .filter(implementation_status='pending_cab',
                           required_approvers=request.user)
                   .exclude(cab_votes__user=request.user)
                   .distinct().order_by('-created_at'))
        def _change_rows(qs):
            return [{
                'title': f'{c.ticket.ticket_number} {c.ticket.subject}',
                'context': f'{c.get_risk_display()} risk', 'when': c.created_at,
                'url': reverse('psa:change_request_detail',
                               args=[c.ticket.ticket_number]),
            } for c in qs]
        queues.append({
            'key': 'cab', 'label': 'Change votes', 'icon': 'fa-code-branch',
            'count': changes.count(),
            'url': reverse('psa:change_request_list') + '?status=pending_cab',
            'items': _change_rows(changes[:5]),
            'records': (lambda qs=changes: _change_rows(qs)),
        })

    from core.decorators import passes_require_admin
    if passes_require_admin(request):
        invoices = Invoice.objects.select_related('client_org')
        if org is not None:
            invoices = invoices.filter(organization=org)
        elif not staff_flag:
            invoices = invoices.none()
        invoices = invoices.filter(requires_approval=True).order_by('-created_at')
        def _invoice_rows(qs):
            return [{
                'title': i.invoice_number,
                'context': (i.approval_reason
                            or (i.client_org.name if i.client_org_id else '')),
                'when': i.created_at,
                'url': reverse('psa:invoice_detail', args=[i.pk]),
            } for i in qs]
        queues.append({
            'key': 'invoices', 'label': 'Invoices on hold', 'icon': 'fa-file-invoice',
            'count': invoices.count(),
            'url': reverse('psa:invoice_list'),
            'items': _invoice_rows(invoices[:5]),
            'records': (lambda qs=invoices: _invoice_rows(qs)),
        })

    # RMM approvals (rmm_permissions.approvals): other technicians' requests
    # this user qualifies to approve now. Only the customer, the kind of
    # action and the requester are shown; the details stay on the page.
    try:
        from rmm_permissions import approvals as rmm_approvals
        from rmm_permissions import catalog as rmm_catalog
        from rmm_permissions.decision import is_technician
        if request.user.is_superuser or is_technician(request.user):
            waiting = [a for a in rmm_approvals.open_for(request.user).exclude(requester=request.user)[:50]
                       if not rmm_approvals.refusal(a, request.user)]
            if waiting:
                rmm_url = reverse('rmm_permissions:approvals')
                rmm_rows = [{
                    'title': (rmm_catalog.ACTIONS[a.action].label if a.action in rmm_catalog.ACTIONS
                              else a.action),
                    'context': f'{a.organization.name} · asked by {a.requester.get_username()}',
                    'when': a.created_at, 'url': rmm_url,
                } for a in waiting]
                queues.append({
                    'key': 'rmm', 'label': 'RMM approvals', 'icon': 'fa-user-shield',
                    'count': len(waiting), 'url': rmm_url,
                    'items': rmm_rows[:5],
                    'records': (lambda rows=rmm_rows: rows),
                })
    except Exception:  # noqa: BLE001 — a broken queue must not take My Work down
        logger.debug('My Work: RMM approvals unavailable', exc_info=True)
    return queues


def _my_work_appointments(user):
    """Scheduled tasks assigned to this user — the TaskAssignment rows the
    mobile dispatch board and calendar read. Still-open overdue tasks plus
    today and the next 7 days, soonest first."""
    from datetime import datetime, time, timedelta
    from scheduling.models import TaskAssignment
    now = timezone.now()
    today = timezone.localdate()
    today_start = timezone.make_aware(datetime.combine(today, time.min))
    window_end = today_start + timedelta(days=8)
    qs = (TaskAssignment.objects
          .filter(user=user,
                  task__status__in=['pending', 'in_progress', 'overdue'],
                  task__due_date__isnull=False,
                  task__due_date__lt=window_end)
          .select_related('task', 'task__organization')
          .order_by('task__due_date'))
    rows = []
    for a in qs[:50]:
        due = a.task.due_date
        local_day = timezone.localtime(due).date()
        if due < now:
            bucket = 'overdue'
        elif local_day == today:
            bucket = 'today'
        else:
            bucket = 'upcoming'
        rows.append({'assignment': a, 'task': a.task, 'due': due,
                     'bucket': bucket, 'is_today': local_day == today})
    return rows


@login_required
@require_psa_enabled
def my_work(request):
    """Technician workspace: everything waiting on the signed-in user.

    Queue definitions live in psa/my_work.py and are shared with the ticket
    list's ?queue= filters, so each count here equals the list it links to.
    Tickets come from `_scoped_ticket_qs`, so a customer user sees only
    `client_can_view` tickets, and the queues read public comments only.
    ?scope=all (MSP staff only) widens the two waiting queues to every ticket.
    """
    from .my_work import apply_work_queue, order_by_sla
    from .visibility import is_msp_staff

    staff = is_msp_staff(request.user)
    scope_all = staff and request.GET.get('scope') == 'all'
    tab = request.GET.get('tab')
    if tab not in ('waiting_us', 'waiting_customer'):
        tab = 'waiting_us'

    base = _scoped_ticket_qs(request)
    mine = base.filter(assigned_to=request.user)
    list_url = reverse('psa:ticket_list')

    def section(qs, queue, assigned_me=True):
        qs = order_by_sla(apply_work_queue(qs, queue))
        prefix = 'assigned=me&' if assigned_me else ''
        return {
            'count': qs.count(),
            'tickets': list(qs[:MY_WORK_LIMIT]),
            'url': f'{list_url}?{prefix}queue={queue}',
        }

    open_sec = section(mine, 'open')
    replied_sec = section(mine, 'customer_replied')
    wait_src = base if scope_all else mine
    waiting_us = section(wait_src, 'waiting_us', assigned_me=not scope_all)
    waiting_customer = section(wait_src, 'waiting_customer', assigned_me=not scope_all)

    now = timezone.now()
    timers = []
    for te in (TicketTimeEntry.objects
               .filter(user=request.user, ended_at__isnull=True,
                       ticket__in=base.values('pk'))
               .select_related('ticket', 'ticket__organization')
               .order_by('started_at')):
        secs = max(0, int((now - te.started_at).total_seconds()))
        timers.append({'entry': te, 'elapsed_seconds': secs,
                       'elapsed': f'{secs // 3600}:{(secs % 3600) // 60:02d}'})

    approvals = _my_work_approvals(request) if staff else []
    reminders = []
    if staff:
        from .reminders import reminders_for
        reminders = list(reminders_for(request.user, base).order_by('remind_at')[:MY_WORK_LIMIT])
    appointments = _my_work_appointments(request.user)
    # SLA risk, alerts, device health, maintenance, recent devices, remote
    # sessions, jobs to review and (OPTIONAL AI) suggestions — MSP staff
    # only, scoped to the technician's customers (core/workspace.py).
    from core.workspace import my_work_panels
    panels = my_work_panels(request, base, scope_all=scope_all)

    return render(request, 'psa/my_work.html', {
        'panels': panels,
        'is_staff_view': staff,
        'scope_all': scope_all,
        'tab': tab,
        'open_sec': open_sec,
        'replied_sec': replied_sec,
        'waiting_us': waiting_us,
        'waiting_customer': waiting_customer,
        'timers': timers,
        'approvals': approvals,
        'approvals_total': sum(q['count'] for q in approvals),
        'appointments': appointments,
        'reminders': reminders,
        'reminders_due': sum(1 for r in reminders if r.remind_at <= now),
        'appointments_today': sum(1 for a in appointments if a['is_today']),
        'limit': MY_WORK_LIMIT,
        'now': now,
    })


# ---------------------------------------------------------------------------
# Ticket workspace — drafts, presence, closeout checklist, KB draft
# ---------------------------------------------------------------------------

_DRAFT_MAX_CHARS = 100_000


def _display_name(user):
    return (user.get_full_name() or user.username) if user else ''


def _ticket_workspace_context(request, ticket, visible_comment_list=None, time_entry_page=None):
    """Extra ticket-page context: the user's own draft, concurrency marker,
    who else has the ticket open, and the closeout panel's state.
    `visible_comment_list`: the page's already-read visible_comments(ticket,
    user) rows, so the concurrency marker needs no second query.
    `time_entry_page`: the page's first 30 time entries; when there are fewer
    than 30 they are all of them, so "time logged" needs no query."""
    from django.db.models import Max
    from .models import TicketDraft, TicketPresence
    from .visibility import is_msp_staff

    staff = is_msp_staff(request.user)
    visible = visible_comments(ticket, request.user)
    if visible_comment_list is not None:
        last_comment_id = max((c.pk for c in visible_comment_list), default=0)
    else:
        last_comment_id = visible.aggregate(m=Max('pk'))['m'] or 0

    stale_ids = []
    stale_since = (request.GET.get('stale_since') or '').strip()
    if stale_since.isdigit():
        stale_ids = list(
            visible.filter(pk__gt=int(stale_since))
            .exclude(author=request.user).values_list('pk', flat=True)
        )

    draft = TicketDraft.objects.filter(user=request.user, ticket=ticket).first()
    if draft and draft.is_internal and not staff:
        draft.is_internal = False

    presence_others = []
    checklist_items = []
    kb_links = []
    if staff:
        presence_others = [
            {'name': _display_name(p.user), 'mode': p.mode}
            for p in TicketPresence.active_for(ticket, exclude_user=request.user)
        ]
        checklist_items = list(ticket.checklist_items.select_related('completed_by', 'depends_on'))
        kb_links = list(ticket.kb_links.select_related('article'))

    closeout_status_id = (request.GET.get('closeout') or '').strip()
    all_statuses = list(TicketStatus.objects.all())  # model ordering, as before
    terminal_statuses = [s for s in all_statuses if s.is_terminal]
    default_close = next((s for s in terminal_statuses if s.slug == 'closed'),
                         terminal_statuses[0] if terminal_statuses else None)
    prefill = request.session.pop(f'psa_closeout_prefill_{ticket.pk}', None) or {}

    # 115.11: after a refused close (?closeout=) list the unmet closure
    # requirements with links to fix them; a normal page load runs no query.
    si_closure_missing, si_closure_can_override = [], False
    if staff and closeout_status_id.isdigit():
        from service_intelligence import quality as si_quality
        si_closure_missing = si_quality.closure_problems(
            ticket, request.user, summary=prefill.get('resolution_summary') or None)
        si_closure_can_override = bool(si_closure_missing) and si_quality.can_override(request.user, ticket)

    return {
        'si_closure_missing': si_closure_missing,
        'si_closure_can_override': si_closure_can_override,
        'is_msp_staff': staff,
        'last_comment_id': last_comment_id,
        'stale_comment_ids': stale_ids,
        'stale_since': stale_since if stale_ids else '',
        'stale_flag': request.GET.get('stale') == '1',
        # 113.22: when the page was built; posted back as seen_rev.
        'ticket_rev': timezone.now().isoformat(),
        'draft': draft,
        'send_email_prefill': request.GET.get('send_email') == '1',
        'presence_others': presence_others,
        'presence_stale_after': TicketPresence.STALE_AFTER_SECONDS,
        'checklist_items': checklist_items,
        'checklist_outstanding': sum(1 for i in checklist_items if i.blocks_close),
        'checklist_progress': _checklist_progress(checklist_items),
        'kb_links': kb_links,
        'terminal_statuses': terminal_statuses,
        'all_statuses': all_statuses,
        'closeout_default_status_id': getattr(default_close, 'pk', ''),
        'closeout_open_status_id': closeout_status_id if closeout_status_id.isdigit() else '',
        'closeout_prefill': prefill,
        'closeout_require_time': _closeout_requires_time(),
        'has_time_logged': (
            any(e.ended_at is not None and (e.duration_minutes or 0) > 0 for e in time_entry_page)
            if time_entry_page is not None and len(time_entry_page) < 30
            else ticket.time_entries.filter(ended_at__isnull=False, duration_minutes__gt=0).exists()),
        'requires_signoff_statuses': [s.name for s in terminal_statuses if s.requires_signoff],
        # Read by static/js/psa_ticket_workspace.js (json_script, not executed).
        'workspace_config': {
            'isStaff': staff,
            'presenceUrl': (reverse('psa:ticket_presence',
                                    kwargs={'ticket_number': ticket.ticket_number})
                            if staff else ''),
            'heartbeatSeconds': 20,
        },
    }


def _checklist_progress(items):
    """Phase 115.7: "x of y" for the ticket page's checklist card (applicable
    steps only; no queries — `depends_on` is select_related)."""
    from service_intelligence.workflows import progress
    return progress(items) if items else None


def _staff_or_403(request):
    from django.core.exceptions import PermissionDenied
    from .visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('MSP staff only.')


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_draft(request, ticket_number):
    """The current user's unsent reply on this ticket (autosave target).

    GET  → {"body", "is_internal", "updated_at"} (empty body when none).
    POST → body, is_internal, action=save|discard. Saving an empty body
           discards. Always keyed on request.user, so nobody can read or
           overwrite another user's draft, and the ticket is resolved through
           the caller's ticket scope (404 outside it).
    """
    from .models import TicketDraft
    from .visibility import is_msp_staff

    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    if request.method == 'GET':
        draft = TicketDraft.objects.filter(user=request.user, ticket=ticket).first()
        return JsonResponse({
            'body': draft.body if draft else '',
            'is_internal': bool(draft and draft.is_internal and is_msp_staff(request.user)),
            'updated_at': draft.updated_at.isoformat() if draft else None,
        })

    action = request.POST.get('action') or 'save'
    body = request.POST.get('body') or ''
    if action == 'discard' or not body.strip():
        TicketDraft.objects.filter(user=request.user, ticket=ticket).delete()
        return JsonResponse({'ok': True, 'saved': False})
    if len(body) > _DRAFT_MAX_CHARS:
        return JsonResponse({'ok': False, 'error': 'Draft too long.'}, status=400)
    is_internal = ((request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
                   and is_msp_staff(request.user))
    draft, _ = TicketDraft.objects.update_or_create(
        user=request.user, ticket=ticket,
        defaults={'body': body, 'is_internal': is_internal},
    )
    return JsonResponse({'ok': True, 'saved': True, 'updated_at': draft.updated_at.isoformat()})


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_presence(request, ticket_number):
    """Heartbeat (~20s) from an open ticket page. MSP staff only.

    POST mode=viewing|replying records this user; mode=left removes them.
    Returns the other staff currently on the ticket.
    """
    from .models import TicketPresence
    from .visibility import is_msp_staff

    if not is_msp_staff(request.user):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    mode = request.POST.get('mode') or TicketPresence.MODE_VIEWING
    now = timezone.now()
    if mode == 'left':
        TicketPresence.objects.filter(user=request.user, ticket=ticket).delete()
    else:
        if mode not in dict(TicketPresence.MODE_CHOICES):
            mode = TicketPresence.MODE_VIEWING
        TicketPresence.objects.update_or_create(
            user=request.user, ticket=ticket,
            defaults={'mode': mode, 'last_seen': now},
        )
    # Lazy prune so the table stays small without a cron job.
    TicketPresence.objects.filter(
        ticket=ticket, last_seen__lt=now - timezone.timedelta(hours=1)).delete()
    others = [
        {'name': _display_name(p.user), 'mode': p.mode}
        for p in TicketPresence.active_for(ticket, exclude_user=request.user)
    ]
    return JsonResponse({'ok': True, 'others': others})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_add(request, ticket_number):
    """Add a closeout checklist item. MSP staff only."""
    from .models import TicketChecklistItem
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    label = (request.POST.get('label') or '').strip()[:300]
    if not label:
        messages.error(request, 'Checklist item needs a label.')
    else:
        is_required = (request.POST.get('is_required') or '').lower() in ('1', 'true', 'on', 'yes')
        nxt = (ticket.checklist_items.aggregate(m=models.Max('sort_order'))['m'] or 0) + 1
        item = TicketChecklistItem.objects.create(
            ticket=ticket, label=label, is_required=is_required, sort_order=nxt)
        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='psa.TicketChecklistItem', object_id=item.pk,
            object_repr=label[:100],
            description=f'Added checklist item to {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'is_required': is_required},
        )
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_toggle(request, ticket_number, item_pk):
    """Tick / untick a checklist item. MSP staff only.

    Phase 115.7: goes through the step rules (service_intelligence.workflows):
    a step whose dependency is open, that needs evidence, an acknowledgment or
    an approval, or that sits on a branch not taken is refused with a message;
    those steps are completed from the full checklist page."""
    from service_intelligence import workflows as wf
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    item = get_object_or_404(ticket.checklist_items, pk=item_pk)
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied('You may not change this checklist.')
    try:
        wf.set_step_status(item, 'pending' if item.is_completed else 'done',
                           user=request.user, request=request)
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_delete(request, ticket_number, item_pk):
    """Remove a checklist item. MSP staff only."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    item = get_object_or_404(ticket.checklist_items, pk=item_pk)
    from service_intelligence.workflows import delete_step
    delete_step(item, user=request.user, request=request)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_sign_off(request, ticket_number):
    """Record the operational sign-off (Ticket.sign_off). MSP staff only."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    note = (request.POST.get('note') or '').strip()
    if ticket.sign_off(by_user=request.user, note=note):
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Signed off by {_display_name(request.user)}.' + (f' Note: {note}' if note else ''),
            is_internal=True, is_system=True,
        )
        AuditLog.log(
            user=request.user, action='update', organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Signed off {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Ticket signed off.')
    else:
        messages.info(request, 'This ticket was already signed off.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


def _unique_document_slug(title):
    """Document slugs are unique per organization, but the docs views look
    articles up by slug alone, so keep KB-draft slugs globally unique."""
    from django.utils.text import slugify
    from docs.models import Document
    base = (slugify(title) or 'kb-draft')[:200]
    slug, n = base, 2
    while Document.objects.filter(slug=slug).exists():
        slug = f'{base}-{n}'
        n += 1
    return slug


def _kb_draft_body(ticket, include_internal):
    """Markdown body for a KB draft: the resolution plus the public
    conversation. Internal notes only when explicitly requested. Authors are
    labelled by role, not name, so no customer identities land in the KB."""
    from .visibility import is_msp_staff

    def role(c):
        return 'Technician' if (c.author and is_msp_staff(c.author)) else 'Requester'

    lines = [
        f'# {ticket.subject}', '',
        f'_Draft generated from ticket {ticket.ticket_number}. Review, edit and '
        f'submit through the KB approval queue before publishing._', '',
        '## Resolution', '',
        ticket.resolution_summary.strip() or '_No resolution summary recorded._', '',
    ]
    comments = (ticket.comments.filter(is_system=False)
                .select_related('author').order_by('created_at'))
    public = [c for c in comments if not c.is_internal]
    if public:
        lines += ['## Conversation', '']
        for c in public:
            lines += [f'**{role(c)}** — {c.created_at:%Y-%m-%d}', '', c.body.strip(), '']
    if include_internal:
        internal = [c for c in comments if c.is_internal]
        if internal:
            lines += ['## Internal notes', '']
            for c in internal:
                lines += [f'**Technician** — {c.created_at:%Y-%m-%d}', '', c.body.strip(), '']
    return '\n'.join(lines).strip() + '\n'


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_draft(request, ticket_number):
    """Draft a KB article from a resolved ticket. MSP staff only.

    Creates an unpublished docs.Document (is_draft=True, requires_approval)
    owned by the current user in the ticket's organization, links it to the
    ticket, and opens the editor. Publishing still goes through the KB
    approval queue (docs:kb_approve) — nothing is published here.
    """
    from docs.models import Document

    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    resolved = bool(ticket.resolved_at or ticket.closed_at
                    or (ticket.status_id and ticket.status.is_terminal))
    if not resolved or not (ticket.resolution_summary or '').strip():
        messages.error(request, 'Resolve the ticket with a resolution summary before drafting a KB article.')
        return redirect(detail_url)

    existing = (ticket.kb_links.select_related('article')
                .filter(article__is_draft=True, article__created_by=request.user).first())
    if existing:
        messages.info(request, 'You already have a KB draft from this ticket — opening it.')
        return redirect('docs:document_edit', slug=existing.article.slug)

    include_internal = (request.POST.get('include_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    title = (ticket.subject or ticket.ticket_number)[:255]
    doc = Document.objects.create(
        organization=ticket.organization,
        title=title,
        slug=_unique_document_slug(title),
        body=_kb_draft_body(ticket, include_internal),
        content_type='markdown',
        is_published=False,
        is_draft=True,
        requires_approval=True,
        is_client_visible=False,
        owner=request.user,
        created_by=request.user,
        last_modified_by=request.user,
    )
    TicketKBLink.objects.get_or_create(
        ticket=ticket, article=doc,
        defaults={'linked_by': request.user, 'note': 'KB draft created from resolution'},
    )
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='docs.Document', object_id=doc.pk, object_repr=doc.title,
        description=f'Drafted KB article from {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'include_internal': include_internal, 'ticket': ticket.ticket_number},
    )
    messages.success(request, 'KB draft created. Edit it, then submit it for review — it is not published.')
    return redirect('docs:document_edit', slug=doc.slug)


# ---------------------------------------------------------------------------
# Phase 12 — two-way secure messages (requester replies)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def secure_reply_reveal(request, ticket_number, pk):
    """Show one secure reply to a technician. POST-only, audit-logged, not cached."""
    from .models import TicketSecureReply
    if not is_msp_staff(request.user) and not request.user.is_superuser:
        raise Http404
    ticket = _scoped_ticket_for_write(request, ticket_number)
    reply = get_object_or_404(TicketSecureReply, pk=pk, ticket=ticket)
    content = None
    if reply.state in ('unread', 'read'):
        content = reply.get_body()
        now = timezone.now()
        fields = ['view_count']
        reply.view_count += 1
        if not reply.first_viewed_at:
            reply.first_viewed_at, reply.first_viewed_by = now, request.user
            fields += ['first_viewed_at', 'first_viewed_by']
        reply.save(update_fields=fields)
        AuditLog.log(
            user=request.user, action='read', organization=ticket.organization,
            object_type='psa.TicketSecureReply', object_id=reply.pk,
            object_repr=f'secure reply on {ticket.ticket_number}',
            description=f'Revealed a secure reply on {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'ticket_secure_reply_reveal', 'view': reply.view_count},
        )
    response = render(request, 'psa/secure_reply_reveal.html',
                      {'ticket': ticket, 'reply': reply, 'content': content})
    response['Cache-Control'] = 'no-store'
    return response


@require_http_methods(['POST'])
def secure_reply_submit(request, token):
    """The requester answers a secure message from its opened page.

    No login: the reply token is signed, handed out only when the message is
    opened, bound to that message's link and short-lived."""
    from django_ratelimit.core import is_ratelimited
    from .models import TicketSecureReply
    from .ticket_secure import MAX_SECURE_LENGTH, comment_for_note, create_secure_reply, note_for_reply_token, replies_left
    if is_ratelimited(request, group='psa.secure_reply', key='ip', rate='20/h', increment=True):
        return render(request, 'psa/secure_reply_sent.html', {'error': 'Too many replies from here. Try again later.'},
                      status=429)
    note = note_for_reply_token(token)
    comment = comment_for_note(note) if note else None
    if comment is None:
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': 'This reply link is no longer valid. Reply to the e-mail, or ask for a new secure message.'},
                      status=410)
    text = (request.POST.get('reply') or '').strip()
    if not text or len(text) > MAX_SECURE_LENGTH:
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': f'A secure reply must be between 1 and {MAX_SECURE_LENGTH} characters.'}, status=400)
    if not replies_left(note):
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': 'No more secure replies can be sent to this message.'}, status=410)
    ticket = comment.ticket
    create_secure_reply(ticket=ticket, text=text, via=TicketSecureReply.VIA_LINK,
                        author=request.user, author_email=ticket.requester_email, in_reply_to=note,
                        ip_address=_client_ip(request), path=request.path)
    return render(request, 'psa/secure_reply_sent.html', {'ticket_number': ticket.ticket_number})


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def doc_view_notices(request):
    """Quotes and invoices the signed-in user created that a customer has
    opened (psa.DocumentViewNotice, written by psa.doc_views.notify_owner).
    The bell counts the unread ones (cached for up to a minute); POST marks
    them all read. Each row links
    to the document's own page, which applies its usual access checks."""
    if not _is_msp_staff(request):
        raise PermissionDenied
    from .models import DocumentViewNotice
    mine = DocumentViewNotice.objects.filter(user=request.user)
    if request.method == 'POST':
        mine.filter(read_at__isnull=True).update(read_at=timezone.now())
        return redirect('psa:doc_view_notices')
    rows = list(mine.order_by('-created_at')[:100])
    for n in rows:
        n.url_name = 'psa:quote_detail' if n.doc_type == 'quote' else 'psa:invoice_detail'
    return render(request, 'psa/doc_view_notices.html', {
        'rows': rows, 'unread': sum(1 for n in rows if n.read_at is None)})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_invoice(request, pk):
    """Roadmap 70.2: review and create a draft invoice from an accepted,
    signed quote's one-off lines (psa.quote_invoicing). MSP staff with
    billing_send_invoices for the customer; one invoice per quote."""
    from accounts.permission_utils import has_perm_for_org
    from . import quote_invoicing as qi
    if not _is_msp_staff(request):
        raise PermissionDenied
    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)
    if not has_perm_for_org(request.user, quote.client_org_id, 'billing_send_invoices'):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    prior = qi.existing_invoice(quote)
    if prior is not None:
        messages.info(request, f'Invoice {prior.invoice_number} was already created from this quote.')
        return redirect('psa:invoice_detail', pk=prior.pk)
    if request.method == 'POST':
        try:
            inv, created = qi.create_invoice(quote, request.user, request.POST.getlist('line'))
        except qi.QuoteInvoiceError as exc:
            messages.error(request, str(exc))
            return redirect('psa:quote_invoice', pk=quote.pk)
        if created:
            messages.success(request, f'Draft invoice {inv.invoice_number} created from quote {quote.quote_number}. '
                                      'Review it before sending.')
        return redirect('psa:invoice_detail', pk=inv.pk)
    return render(request, 'psa/quote_invoice.html', {
        'quote': quote, 'rows': qi.line_rows(quote), 'refusal': qi.refusal(quote),
        'page_title': f'Create an invoice from quote {quote.quote_number}'})


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_contract(request, pk):
    """Roadmap 70.1: review and create a draft billing contract from an
    accepted, signed quote's recurring lines (psa.quote_contracting). MSP
    staff with billing_send_invoices for the customer; one per quote."""
    from datetime import date as _date
    from accounts.permission_utils import has_perm_for_org
    from .contract_terms import TERM_TYPES
    from . import quote_contracting as qc
    if not _is_msp_staff(request):
        raise PermissionDenied
    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)
    if not has_perm_for_org(request.user, quote.client_org_id, 'billing_send_invoices'):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    prior = qc.existing_contract(quote)
    if prior is not None:
        messages.info(request, f'Billing contract "{prior.name}" was already created from this quote.')
        return redirect('psa:contract_detail', pk=prior.pk)
    if request.method == 'POST':
        try:
            start = _date.fromisoformat(request.POST.get('start_date') or '')
        except ValueError:
            messages.error(request, 'Enter a start date.')
            return redirect('psa:quote_contract', pk=quote.pk)
        try:
            bc, created = qc.create_contract(
                quote, request.user, request.POST.getlist('line'), start_date=start,
                term_type=request.POST.get('term_type', ''), term_months=request.POST.get('term_months'),
                auto_renew=request.POST.get('auto_renew') == 'on', name=request.POST.get('name', ''))
        except qc.QuoteContractError as exc:
            messages.error(request, str(exc))
            return redirect('psa:quote_contract', pk=quote.pk)
        if created:
            messages.success(request, f'Draft billing contract "{bc.name}" created from quote {quote.quote_number}. '
                                      'Review it; activating it needs the signed contract document.')
        return redirect('psa:contract_detail', pk=bc.pk)
    return render(request, 'psa/quote_contract.html', {
        'quote': quote, 'rows': qc.line_rows(quote), 'refusal': qc.refusal(quote), 'term_types': TERM_TYPES,
        'today': timezone.localdate(), 'page_title': f'Create a billing contract from quote {quote.quote_number}'})
