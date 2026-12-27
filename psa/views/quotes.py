"""Quotes, quote acceptance and their conversion to invoices and contracts."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import Quote, QuoteLineItem, TicketPriority, TicketType, Queue, TicketStatus, QuoteSignature
from core.decorators import require_form_write, require_write
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.utils import timezone
from audit.models import AuditLog
from django.core.exceptions import PermissionDenied
from ._common import (
    _client_ip, _customer_orgs, _for_customer, _is_msp_staff, _quote_scope, _quotes_viewable, _require_org_perm,
    _new_targets, _require_perm_at, _require_quote_writer,
)
from .invoices import _parse_line_decimal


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


# 117.136: steps of quote_form, moved out of the view unchanged.

def _quote_apply_status(request, item, status_before):
    """A posted 'sent' is held as a draft until the send gate passes; returns
    whether sending was requested. 'accepted' needs the customer's e-signature."""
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
    return requested_sent


def _quote_posted_rows(request, f):
    """The posted line rows [(description, quantity, unit price, item ref,
    line id)], or None to leave the lines alone."""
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
            n = len(line_descs)
            rows = _quote_parse_rows(line_descs, line_qtys, line_prices, line_items_ref or [''] * n,
                                     line_ids or [''] * n, f)
    return rows


def _quote_parse_rows(line_descs, line_qtys, line_prices, refs, ids, f):
    from decimal import Decimal
    rows = []
    for d, q, p, ref, lid in zip(line_descs, line_qtys, line_prices, refs, ids):
        if not (d or '').strip():
            continue
        bad = []
        qd = _parse_line_decimal(q, Decimal('1'), bad, 'line quantity')
        pd = _parse_line_decimal(p, Decimal('0'), bad, 'line unit price')
        if bad:
            f.malformed.extend(bad)
            return None
        rows.append((d.strip()[:300], qd, pd, (ref or '').strip(), (lid or '').strip()))
    return rows


def _quote_replace_lines(request, item, rows, f, client_org):
    old_lines = {str(li.pk): li for li in item.line_items.all()}
    new_lines = []
    for i, (d, qd, pd, ref, lid) in enumerate(rows):
        li = QuoteLineItem(quote=item, sort_order=i, description=d, quantity=qd, unit_price=pd)
        prior = old_lines.get(lid)
        if prior is not None:
            # 103.4: the editor posts no option fields; a kept line keeps them.
            li.group_name, li.group_kind = prior.group_name, prior.group_kind
            li.is_optional, li.is_selected = prior.is_optional, prior.is_selected
        if ref:
            _quote_link_line(request, li, ref, prior, pd, f, client_org)
        new_lines.append((li, prior))
    item.line_items.all().delete()
    new_by_old = {}
    for li, prior in new_lines:
        li.save()
        if prior is not None:
            new_by_old[prior.pk] = li
    for li, prior in new_lines:
        if prior is not None and prior.requires_id in new_by_old:
            QuoteLineItem.objects.filter(pk=li.pk).update(requires=new_by_old[prior.requires_id])


def _quote_link_line(request, li, ref, prior, pd, f, client_org):
    from pricing import catalog as _catalog
    pbi = _catalog.item_for_client(ref, client_org)
    if pbi is None:
        f.malformed.append('price book item')
    elif prior is not None and prior.price_book_item_id == pbi.pk:
        _catalog.copy_snapshot(prior, li)   # never re-priced
    else:
        res = _catalog.link_line(li, pbi, client_org)
        if res.below_minimum or (res.minimum_price is not None and pd < res.minimum_price):
            messages.warning(request, f'{pbi.sku}: the price {pd} is below the item minimum '
                                      f'{res.minimum_price}; it needs discount approval.')


def _quote_send(request, item, gate_send):
    # 116.7: a category whose standard needs approval holds the quote
    # as a draft until the conflict is accepted (saving is not blocked).
    from customer360.standards import blocking_findings, blocking_message
    _blocking = blocking_findings('quote', item)
    if _blocking:
        messages.warning(request, blocking_message(_blocking))
        messages.warning(request, f'"{item.quote_number}" was saved as a draft.')
    elif _send_approval_missing(request, item):
        messages.warning(request, f'"{item.quote_number}" was saved as a draft.')
    elif gate_send(item, request):
        item.status = 'sent'
        item.sent_at = item.sent_at or timezone.now()
        item.save(update_fields=['status', 'sent_at', 'updated_at'])
    else:
        messages.warning(request, f'"{item.quote_number}" was saved as a draft.')


def _send_approval_missing(request, item):
    """103.5 / 103.6: True (with a message) while the quote needs an internal
    approval of this content before it is sent; the approval is requested."""
    from .. import quote_options as qo
    why = qo.send_refusal(item)
    if not why:
        return False
    if qo.send_state(item)['state'] == 'missing':
        qo.request_send_approval(item, request.user)
        why += ' Approval has been requested.'
    messages.warning(request, why)
    return True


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
        if item.is_signature_locked or item.frozen_content_hash:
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
        for flag in ('crm_manage_pipeline', 'quotes_edit'):
            _require_perm_at(request, flag, *_new_targets(item, item_org, client_org))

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
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        status_before = item.status if pk else 'draft'
        item.status = f.choice('status', item.status or 'draft', dict(Quote.STATUS_CHOICES))
        # Sending is gated on tax (tax.document_hooks.gate_send, below): the
        # quote stays a draft until its tax is determined.
        requested_sent = _quote_apply_status(request, item, status_before)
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
        rows = _quote_posted_rows(request, f)
        if rows is not None:
            _quote_replace_lines(request, item, rows, f, client_org)
        item.recompute_totals()
        from tax.document_hooks import gate_send, on_document_saved
        on_document_saved(item, request)
        if requested_sent:
            _quote_send(request, item, gate_send)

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

    from core.money import money, parse_amount
    threshold = parse_amount(request.POST.get('threshold'))
    if threshold is None or threshold <= 0:
        # Fall back to SystemSetting.invoice_approval_threshold_total
        # which the org already configured for invoice gating.
        try:
            ss = SystemSetting.get_settings()
            threshold = money(ss.invoice_approval_threshold_total or 0) or None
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
@require_psa_enabled
def quote_detail(request, pk):
    from accounts.permission_utils import user_has_perm
    from .. import doc_views
    qs = Quote.objects.select_related('client_org', 'organization', 'created_by')
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = QuoteSignature.objects.filter(quote=item).first()
    from core import workflow_links
    from customer360.standards import document_context as _standards_context
    from ..quote_invoicing import existing_invoice
    from ..quote_contracting import existing_contract, existing_contracts
    line_items = list(item.line_items.select_related('price_book_item'))
    from ..quote_cash_views import quote_detail_context
    return render(request, 'psa/quote_detail.html', {
        **quote_detail_context(request, item, line_items),
        # 116.7: technology standards warnings for the quote's customer.
        **_standards_context(request, 'quote', item, line_items),
        'item': item,
        'quote_invoice': existing_invoice(item) if item.status == 'accepted' else None,
        'quote_contract': existing_contract(item) if item.status == 'accepted' else None,
        'quote_contracts': existing_contracts(item) if item.status == 'accepted' else [],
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
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_invoice(request, pk):
    """Roadmap 70.2: review and create a draft invoice from an accepted,
    signed quote's one-off lines (psa.quote_invoicing). MSP staff with
    billing_send_invoices for the customer; one invoice per quote."""
    from accounts.permission_utils import has_perm_for_org
    from .. import quote_invoicing as qi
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


def _quote_contract_post(request, quote):
    """POST of quote_contract: one draft contract per billing frequency."""
    from datetime import date as _date

    from .. import quote_contracting as qc
    try:
        start = _date.fromisoformat(request.POST.get('start_date') or '')
    except ValueError:
        messages.error(request, 'Enter a start date.')
        return redirect('psa:quote_contract', pk=quote.pk)
    try:
        made = qc.create_contracts_by_frequency(
            quote, request.user, request.POST.getlist('line'), start_date=start,
            term_type=request.POST.get('term_type', ''), term_months=request.POST.get('term_months'),
            auto_renew=request.POST.get('auto_renew') == 'on', name=request.POST.get('name', ''))
    except qc.QuoteContractError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_contract', pk=quote.pk)
    for bc, created in made:
        if created:
            messages.success(request, f'Draft {bc.billing_frequency} billing contract "{bc.name}" created from '
                                      f'quote {quote.quote_number}. Review it; activating it needs the signed '
                                      'contract document.')
    return redirect('psa:contract_detail', pk=made[0][0].pk)


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_contract(request, pk):
    """Roadmap 70.1: review and create a draft billing contract from an
    accepted, signed quote's recurring lines (psa.quote_contracting). MSP
    staff with billing_send_invoices for the customer; one per quote."""
    from accounts.permission_utils import has_perm_for_org
    from ..contract_terms import TERM_TYPES
    from .. import quote_contracting as qc
    if not _is_msp_staff(request):
        raise PermissionDenied
    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)
    if not has_perm_for_org(request.user, quote.client_org_id, 'billing_send_invoices'):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    prior = qc.existing_contract(quote)
    if prior is not None and not qc.open_frequencies(quote):
        messages.info(request, f'Billing contract "{prior.name}" was already created from this quote.')
        return redirect('psa:contract_detail', pk=prior.pk)
    if request.method == 'POST':
        return _quote_contract_post(request, quote)
    done = {c.billing_frequency for c in qc.existing_contracts(quote)}
    return render(request, 'psa/quote_contract.html', {
        'quote': quote, 'rows': [r for r in qc.line_rows(quote) if r['frequency'] not in done],
        'existing_contracts': qc.existing_contracts(quote), 'refusal': qc.refusal(quote), 'term_types': TERM_TYPES,
        'today': timezone.localdate(), 'page_title': f'Create a billing contract from quote {quote.quote_number}'})
