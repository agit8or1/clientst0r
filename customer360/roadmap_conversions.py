"""116.20 roadmap item conversions beyond the draft quote and budget line:
a ticket, a project, a sales opportunity, a purchase requisition or a
customer approval.

Each target is created the way its own page creates it, with that page's
rules, and only on an explicit POST (customer360.views_finance):

* ticket       psa.Ticket — PSA on for the customer and ``tickets_create``
               there (psa.views.ticket_create); the default queue, the
               "new" status and the priority matching the item's (P1..P4),
               staff-only like every staff-created ticket; SLA due dates
               come from Ticket.save (93.3).
* project      psa.Project — PSA on for the customer, the Projects module on
               (Settings → Modules), status Planning, the user as owner
               (psa.views.project_form).
* opportunity  crm.Opportunity — the CRM module on and ``crm_manage_pipeline``
               at the customer (crm.views.opportunity_form); stage Discovery,
               estimated value = the item's estimate.
* requisition  psa.PurchaseRequisition — PSA on for the customer, the
               Procurement module on, ``procurement_create_pr`` at the
               customer (psa.views.requisition_form); a draft with one line
               at the estimate, numbered by the model.
* approval     psa.PSAApproval with is_client_approval — PSA on for the
               customer and Customer approvals on in the portal settings;
               the customer decides it in the portal (Approvals), and the
               decision moves a proposed item to Approved or Declined
               (on_approval_decided).

On top of the target's rule every conversion needs the roadmap edit rule
(customer360.access.can_edit). One target of each kind per item: a second
conversion leads to the existing record. The item keeps the target (the
``ticket``/``project``/``opportunity``/``requisition``/``approval`` field),
the target's ``c360_roadmap_items`` leads back, and the target's
description (the approval's object_type/object_id) names the item. Each
conversion writes two AuditLog entries: the item's and the target's.
"""
from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import access
from core.client_ip import get_client_ip

APPROVAL_OBJECT_TYPE = 'customer360.TechnologyRoadmapItem'
APPROVAL_KIND = 'change'

# Roadmap priority -> psa.TicketPriority code.
PRIORITY_CODES = {'critical': 'P1', 'high': 'P2', 'medium': 'P3', 'low': 'P4'}

KINDS = ('ticket', 'project', 'opportunity', 'requisition', 'approval')
LABELS = {'ticket': 'ticket', 'project': 'project', 'opportunity': 'opportunity',
          'requisition': 'purchase requisition', 'approval': 'customer approval'}


# -- permissions -------------------------------------------------------------------

def _memo(request):
    memo = getattr(request, '_c360_conv', None)
    if memo is None:
        memo = {}
        try:
            request._c360_conv = memo
        except AttributeError:
            pass
    return memo


def _psa_for(request, org):
    memo = _memo(request)
    key = ('psa', org.pk)
    if key not in memo:
        try:
            from psa.feature_flags import is_psa_enabled_for_client
            memo[key] = bool(is_psa_enabled_for_client(org))
        except Exception:  # noqa: BLE001 — fail closed
            memo[key] = False
    return memo[key]


def _org_perm(request, org, flag):
    try:
        from psa.views import _org_perm as psa_org_perm
        return bool(psa_org_perm(request, org, flag))
    except Exception:  # noqa: BLE001 — fail closed
        return False


def _module_on(field):
    from core.feature_gates import feature_on
    return feature_on(field)


def _setting(field):
    from core.models import SystemSetting
    try:
        return bool(getattr(SystemSetting.get_settings_for_request(), field, False))
    except Exception:  # noqa: BLE001 — fail closed
        return False


def can_convert(request, org, kind) -> bool:
    """May this user create a `kind` target for `org` from a roadmap item?
    The roadmap edit rule plus the target page's own rule."""
    if not access.can_edit(request, org):
        return False
    if kind == 'opportunity':
        return _setting('crm_enabled') and _org_perm(request, org, 'crm_manage_pipeline')
    if not _psa_for(request, org):
        return False
    if kind == 'ticket':
        return _org_perm(request, org, 'tickets_create')
    if kind == 'project':
        return _module_on('projects_enabled')
    if kind == 'requisition':
        return _module_on('procurement_enabled') and _org_perm(request, org, 'procurement_create_pr')
    if kind == 'approval':
        return _setting('psa_portal_customer_approvals_enabled')
    return False


def links(request, item):
    """{kind: url or ''} for the item's converted targets, each only when the
    target's page module is on (the page checks its own rule again)."""
    from core.workflow_links import _url
    out = {}
    if item.ticket_id:
        out['ticket'] = _url('psa:ticket_detail', item.ticket.ticket_number)
    if item.project_id:
        out['project'] = _url('psa:project_detail', item.project_id)
    if item.opportunity_id:
        out['opportunity'] = (_opportunity_url(request, item, _url('crm:opportunity_detail', item.opportunity_id))
                              if _setting('crm_enabled') else '')
    if item.requisition_id:
        out['requisition'] = _url('psa:requisition_detail', item.requisition_id)
    if item.approval_id:
        out['approval'] = _url('psa:approval_history', item.approval_id)
    return out


# -- helpers ------------------------------------------------------------------------

def _opportunity_url(request, item, url):
    """CRM pages show the selected customer's records only, so with another
    customer selected the link selects this one first (the same switch link
    with ?next= the customer picker uses; the switch checks access again)."""
    from urllib.parse import quote

    from django.urls import reverse
    current = getattr(request, 'current_organization', None)
    if not url or request.user.is_superuser or getattr(current, 'pk', None) == item.organization_id:
        return url
    return f"{reverse('accounts:switch_organization', args=[item.organization_id])}?next={quote(url)}"


def detail_url(item):
    return reverse('customer360:roadmap_detail', args=[item.organization_id, item.pk])


def _provenance(item):
    return (f'From Customer 360 technology roadmap item #{item.pk} "{item.title}" '
            f'({detail_url(item)}).')


def _description(item):
    body = item.description.strip()
    return (f'{body}\n\n' if body else '') + _provenance(item)


def _target_date(item):
    """The item's date, else the last day of its target quarter or year."""
    if item.target_date:
        return item.target_date
    if not item.target_year:
        return None
    month = item.target_quarter * 3 if item.target_quarter else 12
    return date(item.target_year, month, calendar.monthrange(item.target_year, month)[1])


def _estimate(item):
    return item.estimated_cost if item.estimated_cost is not None else Decimal('0')


def _audit_target(request, org, object_type, obj, repr_, description, item):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action='create', organization=org, object_type=object_type, object_id=obj.pk,
        object_repr=str(repr_)[:255], description=description[:1000],
        ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data={'event': 'customer360_roadmap_conversion', 'roadmap_item_id': item.pk})


def _link(request, org, item, kind, obj, label):
    from . import finance
    setattr(item, kind, obj)
    setattr(item, f'converted_to_{kind}_at', timezone.now())
    item.updated_by = request.user
    item.save(update_fields=[kind, f'converted_to_{kind}_at', 'updated_by', 'updated_at'])
    finance.audit(request, 'update', org, 'roadmap_item', item,
                  f'Roadmap item converted to {LABELS[kind]} {label}: {item}',
                  extra={'conversion': kind, f'{kind}_id': obj.pk, 'target': str(label)[:100]})


# -- conversions ----------------------------------------------------------------------
# Each runs inside the caller's transaction with the item row locked, and
# returns (target, label).

def to_ticket(request, org, item):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    queue = Queue.objects.filter(is_active=True).first() or Queue.objects.first()
    status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
    priority = (TicketPriority.objects.filter(code=PRIORITY_CODES.get(item.priority, 'P3')).first()
                or TicketPriority.objects.first())
    ticket_type = TicketType.objects.filter(is_active=True).first() or TicketType.objects.first()
    if not all([queue, status, priority, ticket_type]):
        raise ValueError('Ticket defaults are missing; seed the PSA reference data first.')
    asset = item.source_asset if item.source_asset_id and item.source_asset.organization_id == org.pk else None
    project = item.project if item.project_id and item.project.organization_id == org.pk else None
    ticket = Ticket.objects.create(
        organization=org, subject=item.title[:300], description=_description(item),
        queue=queue, status=status, priority=priority, ticket_type=ticket_type, source='manual',
        created_by=request.user, updated_by=request.user, related_asset=asset, project=project,
        visibility='staff', client_can_view=False)
    # SLA due dates are set by Ticket.save on create (93.3).
    _audit_target(request, org, 'psa.Ticket', ticket, ticket.ticket_number,
                  f'Created PSA ticket {ticket.ticket_number} from roadmap item "{item}"', item)
    return ticket, ticket.ticket_number


def to_project(request, org, item):
    from psa.models import Project
    project = Project.objects.create(
        organization=org, client_org=org, name=item.title[:200], description=_description(item),
        status='planning', owner=request.user, due_date=_target_date(item),
        budget_amount=item.estimated_cost)
    _audit_target(request, org, 'psa.Project', project, project.name,
                  f'Created PSA project "{project.name}" from roadmap item "{item}"', item)
    return project, project.name


def to_opportunity(request, org, item):
    from crm.models import Opportunity
    opp = Opportunity.objects.create(
        organization=org, client_org=org, name=item.title[:200], description=_description(item),
        stage='discovery', estimated_value=_estimate(item), expected_close_date=_target_date(item),
        assigned_to=request.user, created_by=request.user, quote=item.quote if item.quote_id else None)
    _audit_target(request, org, 'Opportunity', opp, opp,
                  f'Created opportunity {opp.name} from roadmap item "{item}"', item)
    return opp, opp.name


def to_requisition(request, org, item):
    from psa.models import PurchaseRequisition, PurchaseRequisitionLineItem
    pr = PurchaseRequisition.objects.create(
        organization=org, client_org=org, title=item.title[:200], description=_description(item),
        status='draft', requested_by=request.user, currency=(item.currency or 'USD')[:8],
        source_ticket=item.ticket if item.ticket_id and item.ticket.organization_id == org.pk else None,
        source_project=item.project if item.project_id and item.project.organization_id == org.pk else None)
    PurchaseRequisitionLineItem.objects.create(
        requisition=pr, description=item.title[:300], quantity=Decimal('1'), unit_price=_estimate(item),
        sort_order=0)
    pr.recompute_totals()
    pr.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])
    _audit_target(request, org, 'psa.PurchaseRequisition', pr, pr.pr_number,
                  f'Created requisition {pr.pr_number} from roadmap item "{item}"', item)
    return pr, pr.pr_number


def _approval_comment(item):
    from . import finance
    lines = [item.title]
    if item.description.strip():
        lines += ['', item.description.strip()]
    lines.append('')
    if item.target_label:
        lines.append(f'Planned for: {item.target_label}')
    if item.estimated_cost is not None:
        lines.append(f'Estimated cost: {finance.money(item.estimated_cost, item.currency)}')
    lines.append(f'Priority: {item.get_priority_display()}')
    return '\n'.join(lines)[:5000]


def to_approval(request, org, item):
    from psa.models import PSAApproval
    approval = PSAApproval.objects.create(
        organization=org, kind=APPROVAL_KIND, object_type=APPROVAL_OBJECT_TYPE, object_id=item.pk,
        object_repr=f'Technology roadmap: {item.title}'[:300], requested_by=request.user,
        request_comment=_approval_comment(item), is_client_approval=True)
    _audit_target(request, org, 'psa.PSAApproval', approval, approval,
                  f'Customer approval #{approval.pk} requested for roadmap item "{item}"', item)
    return approval, f'#{approval.pk}'


CONVERTERS = {'ticket': to_ticket, 'project': to_project, 'opportunity': to_opportunity,
              'requisition': to_requisition, 'approval': to_approval}


def replaceable(kind, target) -> bool:
    """A customer approval the customer denied, or that was cancelled, can be
    asked for again; the earlier request stays in the approval history. Every
    other conversion is made once."""
    return kind == 'approval' and target is not None and target.status in ('denied', 'cancelled')


def convert(request, org, item, kind):
    """(target, created). An item already converted to `kind` returns its
    existing target with created False; nothing is duplicated, except a
    denied or cancelled customer approval, which a new request replaces."""
    from .models import TechnologyRoadmapItem
    with transaction.atomic():
        locked = (TechnologyRoadmapItem.objects.select_for_update()
                  .select_related('source_asset', 'project', 'ticket', 'quote').get(pk=item.pk))
        existing = getattr(locked, kind)
        if existing is not None and not replaceable(kind, existing):
            return existing, False
        if existing is not None and locked.status == locked.STATUS_DECLINED:
            # Asking again after a refusal: the item is a proposal again, so
            # the customer's new decision can update it (on_approval_decided).
            locked.status = locked.STATUS_PROPOSED
            locked.save(update_fields=['status', 'updated_at'])
        obj, label = CONVERTERS[kind](request, org, locked)
        _link(request, org, locked, kind, obj, label)
    return obj, True


# -- the customer's decision ---------------------------------------------------------------

def on_approval_decided(approval, user, approved):
    """Called by the portal after a customer decides a roadmap approval: a
    still-proposed item becomes Approved or Declined (an item someone has
    already moved on is left alone). Audited."""
    if approval.object_type != APPROVAL_OBJECT_TYPE:
        return None
    from audit.models import AuditLog
    from .models import TechnologyRoadmapItem
    with transaction.atomic():
        item = (TechnologyRoadmapItem.objects.select_for_update()
                .filter(pk=approval.object_id, organization_id=approval.organization_id, approval=approval).first())
        if item is None:
            return None
        before = item.status
        changed = before == TechnologyRoadmapItem.STATUS_PROPOSED
        if changed:
            item.status = (TechnologyRoadmapItem.STATUS_APPROVED if approved
                           else TechnologyRoadmapItem.STATUS_DECLINED)
            item.save(update_fields=['status', 'updated_at'])
        verdict = 'approved' if approved else 'declined'
        AuditLog.log(
            user=user, action='update', organization=item.organization, object_type='roadmap_item',
            object_id=item.pk, object_repr=str(item)[:255],
            description=f'Customer {verdict} roadmap item "{item}" (approval #{approval.pk})',
            extra_data={'event': 'customer360_roadmap_item_update', 'customer_decision': verdict,
                        'approval_id': approval.pk, 'status_before': before, 'status_after': item.status})
    return item
