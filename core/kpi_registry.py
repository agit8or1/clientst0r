"""Phase 110.4: one definition per dashboard figure.

Every KPI tile on the customer and Global View dashboards
(core.dashboard_widgets, zone 'kpi') has one `KpiDefinition` here. The
definition says, in plain words, what is counted, which dates and times
decide, and which customers and records the viewer's figure covers; and it
owns the one function that returns those records (`records(request, org)`).

The tile's number, the records page behind it (`core:kpi_records`) and its
CSV export (`?format=csv`) are all read from that function, so the three
always agree (core/tests/test_kpi_registry.py checks it for every tile).
The figures that share one aggregate query with a panel (the SLA buckets,
quote and contract-document figures) use the same filters here
(psa.my_work.sla_bucket_qs, due_today_q) and the same base queryset.

Access is the tile's own: the records page runs the widget's gate again,
and a definition never widens what a gate allows. A definition reads only
the selected customer (`org`), or for Global View tiles (`scope='global'`)
the customers the viewer reaches.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Optional

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

# A records page lists at most this many rows on screen; the CSV export
# carries every row (it is the same query, unsliced).
SCREEN_LIMIT = 1000


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: str = 'text'   # text | date | number | money


@dataclass(frozen=True)
class KpiDefinition:
    key: str
    title: str
    counts: str
    timestamps: str
    scope: str
    records: Callable            # (request, org) -> QuerySet | list[dict]
    columns: tuple = ()
    row: Optional[Callable] = None   # obj -> dict (None: records are dicts already)
    # The page where people work with these records (the ticket list with
    # the same filters, the quote list...). `exact_list` is True only where
    # a test proves that page lists exactly these records; the tile then
    # opens it directly, otherwise the tile opens the records page.
    work_url: Optional[Callable] = None
    work_label: str = ''
    exact_list: bool = False
    notes: tuple = field(default_factory=tuple)

    def definition(self):
        return {'counts': self.counts, 'timestamps': self.timestamps, 'scope': self.scope}


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _name(user):
    if user is None:
        return ''
    return user.get_full_name() or user.username


def _when(dt):
    if not dt:
        return ''
    try:
        return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M')
    except (ValueError, AttributeError):
        return dt.isoformat() if hasattr(dt, 'isoformat') else str(dt)


# ---------------------------------------------------------------------------
# Row builders (one per record type)
# ---------------------------------------------------------------------------

TICKET_COLUMNS = (Column('number', 'Ticket'), Column('subject', 'Subject'), Column('customer', 'Customer'),
                  Column('status', 'Status'), Column('priority', 'Priority'), Column('assigned', 'Assigned to'),
                  Column('created', 'Created', 'date'), Column('deadline', 'Next SLA deadline', 'date'))


def _ticket_row(t):
    due = getattr(t, 'dash_due', None)
    return {'number': t.ticket_number, 'subject': t.subject,
            'customer': t.organization.name if t.organization_id else '',
            'status': t.status.name if t.status_id else '',
            'priority': (t.priority.name if t.priority_id else ''),
            'assigned': _name(t.assigned_to), 'created': _when(t.created_at), 'deadline': _when(due),
            'url': _url('psa:ticket_detail', t.ticket_number)}


def _tickets(qs):
    from core.dashboard_widgets import _with_deadline
    return (_with_deadline(qs).select_related('organization', 'status', 'priority', 'assigned_to')
            .order_by('created_at', 'pk'))


# ---------------------------------------------------------------------------
# Records (customer dashboard)
# ---------------------------------------------------------------------------

def _dw():
    from core import dashboard_widgets
    return dashboard_widgets


def _dg():
    from core import dashboard_global
    return dashboard_global


def _sla_bucket(qs_fn, bucket):
    def records(request, org):
        from psa.my_work import sla_bucket_qs
        now = timezone.now()
        qs = _dw()._with_deadline(qs_fn(request, org))
        return _tickets(qs.filter(sla_bucket_qs('dash_due', now)[bucket]))
    return records


def _cust_open(request, org):
    return _dw()._open_tickets(request, org)


def r_my_open(request, org):
    return _tickets(_cust_open(request, org).filter(assigned_to=request.user))


def r_unassigned(request, org):
    return _tickets(_cust_open(request, org).filter(assigned_to__isnull=True))


def r_escalated(request, org):
    return _tickets(_cust_open(request, org).filter(escalated_at__isnull=False))


def r_due_today(request, org):
    from psa.my_work import due_today_q
    qs = _dw()._with_deadline(_cust_open(request, org))
    return _tickets(qs.filter(due_today_q('dash_due', timezone.now())))


def r_open_tickets(request, org):
    return _tickets(_cust_open(request, org))


def r_critical(request, org):
    return _tickets(_cust_open(request, org).filter(_dw().urgent_q()))


def r_monitors_down(request, org):
    return r_monitors(request, org).filter(status='down')


def r_approvals(request, org):
    rows = []
    for q in _dw()._approval_queues(request):
        recs = q.get('records')
        for rec in (recs() if callable(recs) else recs or []):
            rows.append({'queue': q['label'], **rec,
                         'when': _when(rec.get('when')) if hasattr(rec.get('when'), 'tzinfo') else rec.get('when')})
    return rows


def r_ready_to_invoice(request, org):
    from psa.billing import queue as bq
    out = []
    review = _url('psa:billing_review')
    for g in bq.build_queue(request.user):
        if not (g.draftable_tickets or g.charges_ready):
            continue
        out.append({'customer': g.client.name, 'tickets': len(g.draftable_tickets),
                    'charges': len(g.charges_ready), 'ready_total': g.ready_total,
                    'url': f'{review}?customer={g.client.pk}#ready-for-billing' if review else ''})
    return out


def r_crm_open(request, org):
    from crm.models import Opportunity
    return (_dw()._crm_scope(request, Opportunity.objects.filter(stage__in=_dw().OPEN_STAGES))
            .select_related('client_org', 'assigned_to').order_by('expected_close_date', 'pk'))


def _opp_row(o):
    return {'name': o.name, 'customer': o.client_org.name if o.client_org_id else '',
            'stage': o.get_stage_display(), 'value': o.estimated_value,
            'close': o.actual_close_date or o.expected_close_date or '',
            'owner': _name(o.assigned_to), 'url': _url('crm:opportunity_detail', o.pk)}


OPP_COLUMNS = (Column('name', 'Opportunity'), Column('customer', 'Customer'), Column('stage', 'Stage'),
               Column('value', 'Estimated value', 'money'), Column('close', 'Close date', 'date'),
               Column('owner', 'Owner'))


def r_crm_leads(request, org):
    from crm.models import Lead
    return (_dw()._crm_scope(request, Lead.objects.filter(status__in=('new', 'contacted', 'qualified')))
            .select_related('assigned_to').order_by('-created_at', 'pk'))


def _lead_row(lead):
    who = ' '.join(x for x in (lead.contact_first_name, lead.contact_last_name) if x)
    return {'company': lead.company_name, 'contact': who, 'status': lead.get_status_display(),
            'value': lead.estimated_value, 'owner': _name(lead.assigned_to),
            'created': _when(getattr(lead, 'created_at', None)), 'url': _url('crm:lead_detail', lead.pk)}


def r_crm_won(request, org):
    from crm.models import Opportunity
    since = timezone.localdate() - timedelta(days=_dw().WON_LOST_DAYS)
    return (_dw()._crm_scope(request, Opportunity.objects.filter(actual_close_date__gte=since, stage='closed_won'))
            .select_related('client_org', 'assigned_to').order_by('-actual_close_date', 'pk'))


QUOTE_COLUMNS = (Column('number', 'Quote'), Column('title', 'Title'), Column('customer', 'Customer'),
                 Column('status', 'Status'), Column('total', 'Total', 'money'), Column('sent', 'Sent', 'date'))


def _quote_row(q):
    return {'number': q.quote_number, 'title': q.title, 'customer': q.client_org.name if q.client_org_id else '',
            'status': q.get_status_display(), 'total': q.total, 'sent': _when(q.sent_at),
            'url': _url('psa:quote_detail', q.pk)}


def r_quotes_open(request, org):
    return (_dw()._quotes(request, org).filter(status__in=('draft', 'sent'))
            .select_related('client_org').order_by('created_at', 'pk'))


def r_quotes_waiting(request, org):
    return (_dw()._quotes(request, org).filter(status='sent')
            .select_related('client_org').order_by('sent_at', 'pk'))


def r_contracts_signing(request, org):
    from contracts.models import ContractDocument as D
    return (_dw()._contract_docs_base(request, org).filter(status__in=D.OPEN_FOR_SIGNING)
            .select_related('organization').order_by('sent_at', 'pk'))


def _cdoc_row(c):
    return {'title': c.title, 'reference': c.reference,
            'customer': c.organization.name if c.organization_id else c.organization_name,
            'status': c.get_status_display(), 'sent': _when(c.sent_at), 'url': _url('contracts:detail', c.pk)}


def r_contracts_expiring(request, org):
    today = timezone.localdate()
    days = _dw()._renewal_window()
    return (_dw()._psa_contracts(request, org)
            .filter(status='active', end_date__gte=today, end_date__lte=today + timedelta(days=days))
            .select_related('client_org').order_by('end_date', 'pk'))


def _contract_row(c):
    return {'name': c.name, 'customer': c.client_org.name if c.client_org_id else '',
            'end': c.end_date or '', 'auto_renew': 'Yes' if c.auto_renew else 'No',
            'url': _url('psa:contract_detail', c.pk)}


def r_assets(request, org):
    from accounts.permission_utils import filter_by_org_perm
    from assets.models import Asset
    return (filter_by_org_perm(Asset.objects.for_organization(org), request.user, 'assets_view')
            .select_related('organization').order_by('name', 'pk'))


def r_documents(request, org):
    """The document list's own rule (docs.views.document_list): published,
    this customer and the ones below it, no global KB articles or templates,
    and internal-only documents left out for customer users."""
    from accounts.permission_utils import filter_by_org_perm
    from docs.models import Document
    from docs.permissions import visible_documents
    qs = Document.objects.for_organization(org).published().filter(is_global=False, is_template=False)
    qs = visible_documents(filter_by_org_perm(qs, request.user, 'docs_view'), request.user)
    return qs.select_related('organization').order_by('title', 'pk')


def r_passwords(request, org):
    from vault.models import Password
    from vault.permissions import visible_passwords
    return (visible_passwords(request.user, Password.objects.for_organization(org))
            .select_related('organization').order_by('title', 'pk'))


def r_monitors(request, org):
    from accounts.permission_utils import filter_by_org_perm
    from monitoring.models import WebsiteMonitor
    return (filter_by_org_perm(WebsiteMonitor.objects.filter(organization=org), request.user, 'monitoring_view')
            .order_by('name', 'pk'))


def _monitor_row(m):
    return {'name': m.name, 'status': m.get_status_display() if hasattr(m, 'get_status_display') else m.status,
            'customer': m.organization.name if m.organization_id else '',
            'checked': _when(m.last_checked_at), 'url': _url('monitoring:website_monitor_detail', m.pk)}


def r_rmm_alerts(request, org):
    return _dw()._rmm_alerts_qs(request, org).select_related('device', 'organization').order_by('-triggered_at', 'pk')


def _alert_row(a):
    return {'device': getattr(a.device, 'hostname', '') or getattr(a.device, 'name', '') or str(a.device or ''),
            'customer': a.organization.name if a.organization_id else '',
            'type': a.alert_type, 'severity': a.severity, 'triggered': _when(a.triggered_at),
            'url': _url('integrations:rmm_alerts')}


def r_tasks(request, org):
    return _dw()._my_open_tasks(request, org).order_by('due_date', 'pk')


def _task_row(t):
    return {'title': t.title, 'status': t.get_status_display(), 'priority': t.get_priority_display(),
            'due': _when(t.due_date), 'url': _url('scheduling:task_detail', t.pk)}


def r_psa_companies(request, org):
    from accounts.permission_utils import filter_by_org_perm
    from integrations.models import PSACompany
    return (filter_by_org_perm(PSACompany.objects.for_organization(org), request.user, 'integrations_view')
            .order_by('name', 'pk'))


def r_psa_tickets(request, org):
    from accounts.permission_utils import filter_by_org_perm
    from integrations.models import PSATicket
    return (filter_by_org_perm(PSATicket.objects.for_organization(org), request.user, 'integrations_view')
            .filter(status__in=['new', 'in_progress']).order_by('-external_updated_at', 'pk'))


# ---------------------------------------------------------------------------
# Records (Global View)
# ---------------------------------------------------------------------------

def _g_open(request, org):
    return _dg().open_tickets(request)


def r_g_open(request, org):
    return _tickets(_g_open(request, org))


def r_g_unassigned(request, org):
    return _tickets(_g_open(request, org).filter(assigned_to__isnull=True))


def r_g_critical(request, org):
    return _tickets(_g_open(request, org).filter(_dw().urgent_q()))


def r_g_my_open(request, org):
    return _tickets(_g_open(request, org).filter(assigned_to=request.user))


def r_g_due_today(request, org):
    from psa.my_work import due_today_q
    qs = _dw()._with_deadline(_g_open(request, org))
    return _tickets(qs.filter(due_today_q('dash_due', timezone.now())))


def r_g_rmm(request, org):
    return _dg()._rmm_alerts(request).select_related('device', 'organization').order_by('-triggered_at', 'pk')


def r_g_monitors_down(request, org):
    return _dg()._monitors(request).filter(status='down').select_related('organization').order_by('name', 'pk')


def r_g_clients(request, org):
    return _dg()._clients(request).order_by('name', 'pk')


# ---------------------------------------------------------------------------
# Work links (the list page people act on)
# ---------------------------------------------------------------------------

def _ticket_list(**params):
    def link(request, org):
        from urllib.parse import urlencode
        p = dict(params)
        if org is not None:
            p = {'client': org.pk, **p}
        base = _url('psa:ticket_list')
        return f'{base}?{urlencode(p)}' if base else ''
    return link


def _plain(name, query=''):
    def link(request, org):
        u = _url(name)
        return f'{u}?{query}' if u and query else u
    return link


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

_OPEN = ('Open tickets: not closed and in a status that is not final (the same rule as My Work).')
_CUST_SCOPE = ('The selected customer only, limited to the tickets your role may see there '
               '(the View tickets permission; customer users see only their own or shared tickets).')
_G_SCOPE = ('Every customer you reach, the same scope as the ticket list (your client scope, '
            'access groups and the View tickets permission per customer).')
_SLA_TIME = ('The next SLA deadline: the first-response deadline while no first response has been '
             'sent, otherwise the resolution deadline. Compared with the time the figure was read; '
             'tickets in a status that pauses the SLA are left out.')

DEFINITIONS = (
    KpiDefinition('kpi_my_open', 'My open tickets',
                  _OPEN + ' Assigned to you.', 'None: every open ticket counts whatever its age.',
                  _CUST_SCOPE, r_my_open, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(assigned='me', queue='open'), 'Open in the ticket list', True),
    KpiDefinition('kpi_sla_risk', 'SLA at risk',
                  _OPEN + ' Whose next SLA deadline is due within the at-risk window (two hours).',
                  _SLA_TIME, _CUST_SCOPE, _sla_bucket(_cust_open, 'at_risk'), TICKET_COLUMNS, _ticket_row,
                  _ticket_list(view='sla', sla='at_risk'), 'Open in the ticket list', True),
    KpiDefinition('kpi_overdue', 'Overdue tickets',
                  _OPEN + ' Whose next SLA deadline has passed.', _SLA_TIME, _CUST_SCOPE,
                  _sla_bucket(_cust_open, 'breached'), TICKET_COLUMNS, _ticket_row,
                  _ticket_list(view='sla', sla='breached'), 'Open in the ticket list', True),
    KpiDefinition('kpi_unassigned', 'Unassigned tickets',
                  _OPEN + ' With no technician assigned.', 'None.', _CUST_SCOPE, r_unassigned,
                  TICKET_COLUMNS, _ticket_row, _ticket_list(view='unassigned'), 'Open in the ticket list', True),
    KpiDefinition('kpi_escalated', 'Escalated tickets',
                  _OPEN + ' Escalated to a higher tier (an escalation time is recorded).',
                  'The escalation time is set; its age does not matter.', _CUST_SCOPE, r_escalated,
                  TICKET_COLUMNS, _ticket_row, _ticket_list(view='escalated'), 'Open in the ticket list', True),
    KpiDefinition('kpi_due_today', 'Due today',
                  _OPEN + ' Whose next SLA deadline falls between now and midnight tonight.',
                  _SLA_TIME + ' "Today" ends at local midnight.', _CUST_SCOPE, r_due_today, TICKET_COLUMNS,
                  _ticket_row, _ticket_list(due='today'), 'Open in the ticket list', True),
    KpiDefinition('kpi_tickets', 'Open tickets',
                  _OPEN, 'None.', _CUST_SCOPE, r_open_tickets, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(queue='open'), 'Open in the ticket list', True),
    KpiDefinition('kpi_critical', 'Critical / high',
                  _OPEN + ' With a critical or high priority (P1 or P2, or a priority named Critical or High).', 'None: every open ticket counts whatever its age.',
                  _CUST_SCOPE, r_critical, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(queue='open'), 'Open in the ticket list', True),
    KpiDefinition('kpi_monitors_down', 'Monitors down',
                  'Website monitors of the selected customer whose state is down.',
                  'State at the last check.', 'The selected customer, where your role may view monitors.', r_monitors_down,
                  (Column('name', 'Monitor'), Column('status', 'State'), Column('customer', 'Customer'),
                   Column('checked', 'Last checked', 'date')),
                  _monitor_row, _plain('monitoring:website_monitor_list', 'status=down'), 'Open Monitoring',
                  True),
    KpiDefinition('kpi_approvals', 'Pending approvals',
                  'Approvals waiting for you: pending service-desk approvals, timesheets waiting for '
                  'approval, change votes you have not cast, invoices on hold for approval and RMM '
                  'requests you may approve now (the queues on My Work).',
                  'Pending now; the request time is shown, not filtered on.',
                  'The selected customer for service-desk approvals and invoices; timesheets, change '
                  'votes and RMM requests follow your own approval rights.',
                  r_approvals, (Column('queue', 'Queue'), Column('title', 'Item'), Column('context', 'Detail'),
                                Column('when', 'Requested', 'date')),
                  None, _plain('psa:my_work'), 'Open My Work'),
    KpiDefinition('kpi_ready_to_invoice', 'Ready to invoice',
                  'Customers with lines ready to draft on the Ready for Billing queue: tickets with '
                  'approved or ready lines, or account charges ready to bill.',
                  'Lines approved or ready now; held lines are counted only once their hold ends.',
                  'Every customer whose invoices you may view, the queue\'s first 100 customers.',
                  r_ready_to_invoice, (Column('customer', 'Customer'), Column('tickets', 'Tickets', 'number'),
                                       Column('charges', 'Account charges', 'number'),
                                       Column('ready_total', 'Ready before tax', 'money')),
                  None, _plain('psa:billing_review'), 'Open Billing Review'),
    KpiDefinition('kpi_crm_open', 'Open opportunities',
                  'Opportunities in an open stage (discovery, qualified, proposal, negotiation).',
                  'None: open deals count whatever their expected close date.',
                  'The selected tenant\'s CRM records (superusers: every tenant), where your role may view the CRM.',
                  r_crm_open, OPP_COLUMNS, _opp_row, _plain('crm:opportunity_list'), 'Open the opportunity list'),
    KpiDefinition('kpi_crm_leads', 'Active leads',
                  'Leads whose status is new, contacted or qualified.', 'None.',
                  'The selected tenant\'s CRM records (superusers: every tenant), where your role may view the CRM.',
                  r_crm_leads, (Column('company', 'Company'), Column('contact', 'Contact'), Column('status', 'Status'),
                                Column('value', 'Estimated value', 'money'), Column('owner', 'Owner'),
                                Column('created', 'Created', 'date')),
                  _lead_row, _plain('crm:lead_list'), 'Open the lead list'),
    KpiDefinition('kpi_crm_won', 'Deals won',
                  'Opportunities closed as won.',
                  'Actual close date within the last 90 days (local date).',
                  'The selected tenant\'s CRM records (superusers: every tenant), where your role may view the CRM.',
                  r_crm_won, OPP_COLUMNS, _opp_row, _plain('crm:opportunity_list', 'stage=closed_won'),
                  'Open the opportunity list'),
    KpiDefinition('kpi_quotes_open', 'Open quotes',
                  'Quotes in draft or sent (not accepted, rejected or expired).', 'None.',
                  'Quotes of the selected organization, where your role may view quotes.', r_quotes_open, QUOTE_COLUMNS,
                  _quote_row, _plain('psa:quote_list'), 'Open the quote list'),
    KpiDefinition('kpi_quotes_waiting', 'Quotes awaiting customer',
                  'Quotes sent to the customer and not yet accepted or rejected.', 'None; the sent time is shown.',
                  'Quotes of the selected organization, where your role may view quotes.', r_quotes_waiting, QUOTE_COLUMNS,
                  _quote_row, _plain('psa:quote_list', 'status=sent'), 'Open the quote list'),
    KpiDefinition('kpi_contracts_signing', 'Awaiting signature',
                  'Contract documents sent for signature and not fully signed yet.', 'None; the sent time is shown.',
                  'Contract documents of the selected customer and the customers below it that your contract '
                  'permissions cover.', r_contracts_signing,
                  (Column('title', 'Document'), Column('reference', 'Reference'), Column('customer', 'Customer'),
                   Column('status', 'Status'), Column('sent', 'Sent', 'date')),
                  _cdoc_row, _plain('contracts:dashboard', 'status=open'), 'Open Contracts'),
    KpiDefinition('kpi_contracts_expiring', 'Contracts ending',
                  'Active service agreements whose end date falls in the renewal window.',
                  'End date from today up to the renewal window (local date).',
                  'Agreements of the selected organization.', r_contracts_expiring,
                  (Column('name', 'Agreement'), Column('customer', 'Customer'), Column('end', 'Ends', 'date'),
                   Column('auto_renew', 'Renews automatically')),
                  _contract_row, _plain('psa:contract_list'), 'Open the agreement list'),
    KpiDefinition('kpi_assets', 'Assets',
                  'Assets of the selected customer.', 'None.',
                  'The selected customer and its sites, where your role may view assets.', r_assets,
                  (Column('name', 'Asset'), Column('type', 'Type'), Column('tag', 'Asset tag'),
                   Column('customer', 'Customer')),
                  lambda a: {'name': a.name, 'type': a.get_asset_type_display() if hasattr(a, 'get_asset_type_display')
                             else a.asset_type, 'tag': a.asset_tag,
                             'customer': a.organization.name if a.organization_id else '',
                             'url': _url('assets:asset_detail', a.pk)},
                  _plain('assets:asset_list'), 'Open the asset list'),
    KpiDefinition('kpi_documents', 'Documents',
                  'Published documents (not global knowledge-base articles or templates); customer users '
                  'never count internal-only documents.', 'None.',
                  'The selected customer and the customers below it, where your role may view documents.',
                  r_documents, (Column('title', 'Document'), Column('customer', 'Customer'),
                                Column('published', 'Published', 'date')),
                  lambda d: {'title': d.title, 'customer': d.organization.name if d.organization_id else '',
                             'published': _when(d.published_at), 'url': _url('docs:document_detail', d.slug)},
                  _plain('docs:document_list'), 'Open the document list'),
    KpiDefinition('kpi_passwords', 'Passwords',
                  'Vault entries (titles only; nothing is revealed).', 'None.',
                  'The selected customer, where your role may view passwords (the vault list\'s rule).',
                  r_passwords, (Column('title', 'Entry'), Column('customer', 'Customer')),
                  lambda p: {'title': p.title, 'customer': p.organization.name if p.organization_id else '',
                             'url': _url('vault:password_detail', p.pk)},
                  _plain('vault:password_list'), 'Open the vault'),
    KpiDefinition('kpi_monitors', 'Monitors',
                  'Website monitors of the selected customer, whatever their state (the second line shows '
                  'how many are down or warning).', 'The last check time is shown, not filtered on.',
                  'The selected customer, where your role may view monitors.', r_monitors,
                  (Column('name', 'Monitor'), Column('status', 'State'), Column('customer', 'Customer'),
                   Column('checked', 'Last checked', 'date')),
                  _monitor_row, _plain('monitoring:website_monitor_list'), 'Open Monitoring'),
    KpiDefinition('kpi_rmm_alerts', 'RMM alerts',
                  'Active RMM alerts on devices of the selected customer (and the customers below it).',
                  'Active now; the time the RMM raised the alert is shown.',
                  'Devices your RMM access rules let you see alerts for (the same rule as the RMM alert list).',
                  r_rmm_alerts, (Column('device', 'Device'), Column('customer', 'Customer'), Column('type', 'Alert'),
                                 Column('severity', 'Severity'), Column('triggered', 'Raised', 'date')),
                  _alert_row, _plain('integrations:rmm_alerts'), 'Open RMM alerts'),
    KpiDefinition('kpi_tasks', 'My open tasks',
                  'Scheduled tasks assigned to you that are not done or cancelled.',
                  'None; overdue (due date passed) is the second line.',
                  'The selected customer.', r_tasks,
                  (Column('title', 'Task'), Column('status', 'Status'), Column('priority', 'Priority'),
                   Column('due', 'Due', 'date')),
                  _task_row, _plain('scheduling:scheduling_dashboard'), 'Open Scheduling'),
    KpiDefinition('kpi_psa_companies', 'PSA companies',
                  'Companies imported from a connected PSA for the selected customer.',
                  'As of their last sync.', 'The selected customer, where your role may view integrations.', r_psa_companies,
                  (Column('name', 'Company'), Column('synced', 'Last synced', 'date')),
                  lambda c: {'name': c.name, 'synced': _when(c.last_synced_at),
                             'url': _url('integrations:psa_company_detail', c.pk)},
                  _plain('integrations:psa_companies'), 'Open PSA companies'),
    KpiDefinition('kpi_psa_tickets', 'Active PSA tickets',
                  'Tickets imported from a connected PSA whose status is new or in progress.',
                  'As of their last sync.', 'The selected customer, where your role may view integrations.', r_psa_tickets,
                  (Column('number', 'Ticket'), Column('subject', 'Subject'), Column('status', 'Status'),
                   Column('synced', 'Last synced', 'date')),
                  lambda t: {'number': t.ticket_number, 'subject': t.subject, 'status': t.status,
                             'synced': _when(t.last_synced_at), 'url': _url('integrations:psa_ticket_detail', t.pk)},
                  _plain('integrations:psa_tickets'), 'Open PSA tickets'),

    # Global View
    KpiDefinition('g_kpi_open', 'Open tickets (all clients)', _OPEN, 'None.', _G_SCOPE, r_g_open,
                  TICKET_COLUMNS, _ticket_row, _ticket_list(queue='open'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_unassigned', 'Unassigned tickets (all clients)', _OPEN + ' With no technician assigned.',
                  'None.', _G_SCOPE, r_g_unassigned, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(view='unassigned'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_sla_risk', 'SLA at risk (all clients)',
                  _OPEN + ' Whose next SLA deadline is due within the at-risk window (two hours).', _SLA_TIME,
                  _G_SCOPE, _sla_bucket(_g_open, 'at_risk'), TICKET_COLUMNS, _ticket_row,
                  _ticket_list(view='sla', sla='at_risk'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_breached', 'SLA breached (all clients)', _OPEN + ' Whose next SLA deadline has passed.',
                  _SLA_TIME, _G_SCOPE, _sla_bucket(_g_open, 'breached'), TICKET_COLUMNS, _ticket_row,
                  _ticket_list(view='sla', sla='breached'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_critical', 'Critical / high (all clients)',
                  _OPEN + ' With a critical or high priority (P1 or P2, or a priority named Critical or High).',
                  'None.', _G_SCOPE, r_g_critical, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(queue='open'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_my_open', 'Assigned to me (all clients)', _OPEN + ' Assigned to you.', 'None.',
                  _G_SCOPE, r_g_my_open, TICKET_COLUMNS, _ticket_row,
                  _ticket_list(assigned='me', queue='open'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_due_today', 'Due today (all clients)',
                  _OPEN + ' Whose next SLA deadline falls between now and midnight tonight.',
                  _SLA_TIME + ' "Today" ends at local midnight.', _G_SCOPE, r_g_due_today, TICKET_COLUMNS,
                  _ticket_row, _ticket_list(due='today'), 'Open in the ticket list', True),
    KpiDefinition('g_kpi_approvals', 'Pending approvals (all clients)',
                  'Approvals waiting for you: the queues on My Work (service-desk approvals, timesheets, '
                  'change votes, invoices on hold, RMM requests).',
                  'Pending now; the request time is shown, not filtered on.',
                  'Every customer you reach for service-desk approvals and invoices; the other queues follow '
                  'your own approval rights.',
                  r_approvals, (Column('queue', 'Queue'), Column('title', 'Item'), Column('context', 'Detail'),
                                Column('when', 'Requested', 'date')),
                  None, _plain('psa:my_work'), 'Open My Work'),
    KpiDefinition('g_kpi_rmm', 'Active RMM alerts (all clients)',
                  'Active RMM alerts on devices of active customers.', 'Active now; the raise time is shown.',
                  'Every customer you reach, narrowed by your RMM access rules.', r_g_rmm,
                  (Column('device', 'Device'), Column('customer', 'Customer'), Column('type', 'Alert'),
                   Column('severity', 'Severity'), Column('triggered', 'Raised', 'date')),
                  _alert_row, _plain('integrations:rmm_alerts'), 'Open RMM alerts'),
    KpiDefinition('g_kpi_monitors_down', 'Monitors down (all clients)',
                  'Website monitors whose state is down (the second line is every monitor).',
                  'State at the last check.', 'Active customers you reach, where your role may view monitors.',
                  r_g_monitors_down, (Column('name', 'Monitor'), Column('status', 'State'),
                                      Column('customer', 'Customer'), Column('checked', 'Last checked', 'date')),
                  _monitor_row, _plain('monitoring:website_monitor_list'), 'Open Monitoring'),
    KpiDefinition('g_kpi_clients', 'Active clients', 'Customers marked active.', 'None.',
                  'The customers you reach (your client scope).', r_g_clients,
                  (Column('name', 'Customer'),),
                  lambda o: {'name': o.name, 'url': _url('accounts:organization_detail', o.pk)},
                  _plain('accounts:organization_list'), 'Open the customer list'),
)

BY_KEY = {d.key: d for d in DEFINITIONS}


def get(key):
    return BY_KEY.get(key)


def records(defn, request, org):
    return defn.records(request, org)


def count(defn, request, org):
    recs = defn.records(request, org)
    if isinstance(recs, list):
        return len(recs)
    return recs.count()


def to_rows(defn, recs, limit=None):
    """Plain dict rows in the records' order (`limit` rows at most)."""
    out = []
    it = recs if isinstance(recs, list) else recs.iterator(chunk_size=500)
    for i, rec in enumerate(it):
        if limit is not None and i >= limit:
            break
        out.append(defn.row(rec) if defn.row else dict(rec))
    return out


def can_export(request, org):
    """CSV of a figure's records: MSP staff need reports_export (64.8, the
    rule report exports use: at the selected customer, or for every customer
    in the Global View); a customer user exports only what their own
    dashboard lists, which the records query has already limited."""
    user = request.user
    from psa.visibility import is_msp_staff
    if user.is_superuser or is_msp_staff(user):
        from accounts.permission_utils import can_export_reports
        return can_export_reports(user, org)
    return True


def records_url(key):
    return _url('core:kpi_records', key)


def work_url(defn, request, org):
    if defn.work_url is None:
        return ''
    try:
        return defn.work_url(request, org) or ''
    except Exception:  # noqa: BLE001 - a link never breaks the figure
        return ''
