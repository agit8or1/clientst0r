"""Ticket list, ticket detail, ticket creation and the ticket page panels."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from ..visibility import is_msp_staff, can_see_internal, visible_comments, visible_attachments
from django.shortcuts import render, get_object_or_404, redirect
from ..models import (
    Ticket, TicketStatus, TicketPriority, Queue, TicketType, ServiceCatalogItem, Contract, TicketExpense, CannedReply,
    Project,
)
from django.utils import timezone
from core.permissions_policy import allow_browser_features
from core.middleware import get_request_organization
from ..sla import status_chip, hygiene_flags
from django.http import Http404, JsonResponse
from vault.models import Password
from inventory.models import InventoryItem, Tool
from django.db import models
from core.tenancy import is_cross_tenant_user
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from django.contrib import messages
from django.urls import reverse
from ._common import (
    ATTACHMENT_MAX_BYTES, _can_assign, _client_ip, _eligible_assignees, _org_perm, _require_org_perm,
    _scoped_ticket_qs, _staff_or_403, logger,
)
from .workspace import _ticket_workspace_context


def _ticket_list_params(GET):
    """The ticket list's own URL filters (the shared ones are
    psa.ticket_filters.parse), each reset to '' when its value is unknown so
    a bookmark never breaks the page."""
    from .. import attention as att
    from .. import ticket_workspace as tw
    from ..my_work import WORK_QUEUES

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
    from .. import attention as att
    from .. import ticket_filters as tf
    from ..my_work import open_q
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
        from ..my_work import due_today_q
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
    from ..my_work import order_by_sla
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
    from core.paging import page_by_pk
    return page_by_pk(ordered_qs, limit)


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
    from .. import ticket_workspace as tw
    from ..my_work import SLA_BUCKETS, sla_bucket_qs
    view = tw.view_for(request)
    lf = _ticket_list_filter(request, request.GET, view)
    qs, shared, att = lf['qs'], lf['shared'], lf['att']
    client_id, status_id, priority_id = lf['client_id'], lf['status_id'], lf['priority_id']
    assigned, sla, sort, attention, ascope, due = (lf['assigned'], lf['sla'], lf['sort'], lf['attention'],
                                                    lf['ascope'], lf['due'])
    queue_id, work_queue, search = lf['queue_id'], lf['work_queue'], lf['search']
    request_type, type_id, age = lf['request_type'], lf['type_id'], lf['age']
    from .. import ticket_filters as tf
    from ..my_work import WORK_QUEUES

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
    from ..activity import decorate
    from ..visibility import is_msp_staff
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
            from ..sla_forecast import decorate as decorate_forecast
            decorate_forecast(tickets)
        technicians = tw.decorate_assign(request, tickets)
        # OPTIONAL AI (56.10): newest customer sentiment per row (staff, switch on).
        from psa_ai.services.sentiment import decorate_tickets
        decorate_tickets(request.user, tickets)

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
    from ..bulk_tickets import ACTIONS as bulk_actions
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
    from .. import ticket_workspace as tw
    from ..my_work import WORK_QUEUES, annotate_activity, apply_work_queue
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
    from ..request_builder_views import can_edit_answers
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
    from ..sla import clock_info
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
    from ..conversation import build_conversation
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
        from ..ticket_secure import thread_for_ticket
        context['secure_thread'] = thread_for_ticket(ticket)
        # 116.11: the customer's critical instructions and the "requester is
        # not an authorized requestor" notice (one query; staff only).
        from customer360.policies import ticket_notice as _policy_notice
        context['c360_policy_notice'] = _policy_notice(ticket, request.user)
        # Roadmap 52.21: the technician's own reminders on this ticket.
        context['ticket_reminders'] = list(ticket.reminders.filter(
            user=request.user, completed_at__isnull=True))
        from ..followup import schedule_for
        context['followup'] = schedule_for(ticket)
        # Phase 115.1/115.3: reply-rule findings and the communication preference in the composer.
        if not is_closed:
            from service_intelligence.communication_views import composer_context
            context['si_comm'] = composer_context(request, ticket)
        from ..handoff import build_handoff, render_text
        _handoff = build_handoff(ticket, request.user)
        context['handoff'] = _handoff
        context['handoff_text'] = render_text(_handoff) if _handoff else ''
        # OPTIONAL AI (52.22): the latest AI wording, only while AI is on.
        if _handoff and context.get('ai_enabled'):
            from psa_ai.services.handoff_generator import latest_for
            context['handoff_ai'] = latest_for(ticket)
        # OPTIONAL AI (56.10): customer sentiment, staff only, while switched on.
        from psa_ai.services import sentiment as _sentiment
        if _sentiment.visible_to(request.user):
            context['customer_sentiment'] = _sentiment.ticket_summary(ticket)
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
    from ..billing import coverage
    from ..billing import ticket_charges as tc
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
    from ..billing import extra_work as _xw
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
    'customer_sentiment': None,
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
    from ..models import EmailMessage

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
        from ..field_views import clean_voice_meta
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
        from ..visibility import msp_staff_q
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


def _ticket_activity(request, ticket):
    """Last activity and whose move it is, for the ticket page header."""
    from ..activity import decorate
    from ..my_work import annotate_activity
    from ..visibility import can_see_internal
    rows = decorate(annotate_activity(Ticket.objects.filter(pk=ticket.pk)).select_related('status'),
                    include_internal=can_see_internal(request.user, ticket))
    return rows[0] if rows else None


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
