"""Phase 101.5-101.7: Time & Charges, Add Item and the billing summary on a
ticket (logic in psa.billing.ticket_charges).

POST t/<n>/time/<id>/update/      classification, work type, notes, minutes (unapproved time)
POST t/<n>/time/<id>/agreement/   choose the agreement (billing_manage_charges)
POST t/<n>/items/add/             catalog item, stock item, one-off line or credit
POST t/<n>/items/<id>/used/       mark reserved stock used (deducted once)
POST t/<n>/items/<id>/remove/     remove a line not on an invoice (stock released)
POST t/<n>/billing/send/          Send to Billing (no invoice is created)
GET  t/<n>/charges/               Review Charges: the exact lines the invoice would have
GET  t/<n>/charges.json           the same as JSON (cost and margin only with permission)
GET  t/<n>/catalog.json?q=        catalog search for Add Item (cost only with permission)

MSP staff only; the ticket is reached through the same scoping as the
ticket page; writes need `tickets_edit` at the ticket's customer.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .billing import ledger
from .billing import ticket_charges as tc
from .feature_flags import require_psa_enabled


def _ticket(request, ticket_number, *, write=False):
    from . import views as v
    v._staff_or_403(request)
    ticket = v._kit_ticket(request, ticket_number)
    if write:
        v._require_ticket_perm(request, ticket, 'tickets_edit')
    return ticket


def _back(ticket, anchor='time-charges'):
    from django.urls import reverse
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + f'#{anchor}')


def _entry(ticket, entry_id):
    return get_object_or_404(ticket.time_entries.select_related('ticket', 'ticket__organization'), pk=entry_id)


def _minutes(raw):
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise tc.ChargeError('Minutes must be a whole number.')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_update(request, ticket_number, entry_id):
    ticket = _ticket(request, ticket_number, write=True)
    entry = _entry(ticket, entry_id)
    cls = request.POST.get('classification')
    work = request.POST.get('work_type')
    notes = request.POST.get('notes') if 'notes' in request.POST else None
    try:
        changed = tc.update_entry(entry, actor=request.user, classification=cls or None, work_type=work or None,
                                  notes=notes, minutes=_minutes(request.POST.get('minutes')))
    except tc.ChargeError as exc:
        messages.error(request, str(exc))
        return _back(ticket)
    if changed:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action='update', organization=ticket.organization,
                     object_type='psa.TicketTimeEntry', object_id=entry.pk,
                     object_repr=f'time entry {entry.pk} on {ticket.ticket_number}',
                     description=f'Changed {", ".join(changed)} of time entry {entry.pk}'
                                 f' (classification {entry.classification or "-"})')
        messages.success(request, f'Time entry updated ({", ".join(changed)}).')
    return _back(ticket)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def time_entry_agreement(request, ticket_number, entry_id):
    ticket = _ticket(request, ticket_number, write=True)
    entry = _entry(ticket, entry_id)
    if not tc.can_choose_agreement(request.user, ticket.organization):
        raise PermissionDenied(f"Your role does not include '{tc.CHOOSE_AGREEMENT}' for this customer.")
    if tc.entry_on_invoice(entry):
        messages.error(request, 'This time is on an invoice. Void or credit the invoice before changing it.')
        return _back(ticket)
    ok = {c.pk: c for c in tc.agreement_choices(entry)}
    raw = request.POST.get('contract_id') or ''
    contract = ok.get(int(raw)) if raw.isdigit() else None
    if contract is None:
        messages.error(request, 'That agreement does not cover this entry (customer, date or role code).')
        return _back(ticket)
    try:
        outcome = ledger.choose_agreement(entry, contract, actor=request.user)
    except ledger.LedgerError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Time entry billed against {contract.name}'
                                  + (' (prepaid hours re-allocated).' if outcome == 'posted' else '.'))
    return _back(ticket)


def _scoped_catalog_item(ticket, raw):
    if not (raw or '').isdigit():
        return None
    from django.db.models import Q
    from pricing.models import PriceBookItem
    item = (PriceBookItem.objects.filter(pk=int(raw), is_active=True)
            .filter(Q(price_book__organization__isnull=True) | Q(price_book__organization=ticket.organization_id))
            .select_related('price_book').first())
    if item is None:
        raise Http404('Catalog item not found')
    return item


def _scoped_stock(ticket, raw, request=None):
    """An inventory item the picker offers: the customer's own stock or
    (Phase 102.9) the MSP's stock (the organization the technician is
    working in)."""
    if not (raw or '').isdigit():
        return None
    from core.middleware import get_request_organization
    item = tc.stock_queryset(ticket, get_request_organization(request) if request is not None else None
                             ).filter(pk=int(raw)).first()
    if item is None:
        raise Http404('Inventory item not found')
    return item


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def item_add(request, ticket_number):
    ticket = _ticket(request, ticket_number, write=True)
    p = request.POST
    try:
        row, warnings = tc.add_item(
            ticket, request.user, category=p.get('category') or '', description=(p.get('description') or ''),
            quantity=p.get('quantity') or '1', unit_price=p.get('unit_price'), unit_cost=p.get('unit_cost'),
            price_book_item=_scoped_catalog_item(ticket, p.get('price_book_item')),
            inventory_item=_scoped_stock(ticket, p.get('inventory_item'), request),
            serial_number=p.get('serial_number') or '',
            is_billable=p.get('is_billable') in ('1', 'on', 'true'),
            is_taxable=p.get('is_taxable') in ('1', 'on', 'true'))
    except tc.ChargeError as exc:
        messages.error(request, str(exc))
        return _back(ticket, 'ticket-items')
    for w in warnings:
        messages.warning(request, w)
    raw = p.get('extra_work') or ''
    if raw.isdigit():
        # Phase 102.9: the line waits for the customer's approval.
        from .billing import extra_work as xw
        req = ticket.extra_work_requests.filter(pk=int(raw), status='pending').first()
        if req is None:
            messages.error(request, 'That extra work request is not waiting for the customer; the line bills '
                                    'as usual.')
        else:
            xw.link(req, request.user, item_ids=[row.pk])
            messages.info(request, f'{row.description} bills once the customer approves "{req.title}".')
    messages.success(request, f'Added {row.description}.')
    return _back(ticket, 'ticket-items')


def _item(ticket, pk):
    return get_object_or_404(ticket.expenses.select_related('ticket', 'ticket__organization'), pk=pk)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def item_used(request, ticket_number, pk):
    ticket = _ticket(request, ticket_number, write=True)
    row = _item(ticket, pk)
    if tc.consume(row, request.user):
        messages.success(request, f'{row.description}: stock deducted.')
    else:
        messages.info(request, f'{row.description} was already marked used (or holds no stock).')
    return _back(ticket, 'ticket-items')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def item_remove(request, ticket_number, pk):
    ticket = _ticket(request, ticket_number, write=True)
    row = _item(ticket, pk)
    try:
        state = tc.remove_item(row, request.user)
    except tc.ChargeError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Line removed' + {'released': '; stock reservation released.',
                                                     'returned': '; stock returned.'}.get(state, '.'))
    return _back(ticket, 'ticket-items')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def send_to_billing(request, ticket_number):
    ticket = _ticket(request, ticket_number, write=True)
    status, problems = tc.send_to_billing(ticket, request.user, note=(request.POST.get('note') or '')[:300])
    if status == 'ready':
        messages.success(request, f'{ticket.ticket_number} sent to billing for invoicing review. '
                                  f'No invoice was created.')
    else:
        messages.warning(request, f'{ticket.ticket_number} is flagged for billing review: ' + ' '.join(problems))
    return _back(ticket, 'billing-summary')


def _show_costs(request, ticket):
    return tc.can_view_costs(request.user, ticket.organization)


@login_required
@require_psa_enabled
def charges_review(request, ticket_number):
    from . import views as v
    ticket = _ticket(request, ticket_number)
    show = _show_costs(request, ticket)
    est = tc.ticket_estimate(ticket, show_costs=show)
    lines = []
    for ln in est.lines:
        row = {'description': ln['description'], 'quantity': ln['quantity'], 'unit_price': ln['unit_price'],
               'total': tc._line_total(ln), 'source': ln['source'], 'is_taxable': ln.get('is_taxable', True)}
        if show:
            row['unit_cost'] = ln.get('unit_cost')
        lines.append(row)
    return render(request, 'psa/ticket_charges_review.html', {
        'ticket': ticket, 'est': est, 'lines': lines,
        'can_invoice': v._org_perm(request, ticket.organization_id, 'billing_send_invoices'),
        'can_send': v._org_perm(request, ticket.organization_id, 'tickets_edit'),
    })


@login_required
@require_psa_enabled
def charges_json(request, ticket_number):
    ticket = _ticket(request, ticket_number)
    show = _show_costs(request, ticket)
    est = tc.ticket_estimate(ticket, show_costs=show)
    return JsonResponse(tc.estimate_payload(ticket, est, show_costs=show))


@login_required
@require_psa_enabled
def catalog_json(request, ticket_number):
    ticket = _ticket(request, ticket_number)
    items = tc.catalog_items(ticket, request.GET.get('q') or '', limit=50)
    return JsonResponse({'results': tc.catalog_payload(ticket, items, show_costs=_show_costs(request, ticket))})


# --- Phase 102.9: customer approval of extra work ---------------------------------

def _extra_work(ticket, pk):
    return get_object_or_404(ticket.extra_work_requests.select_related('ticket', 'client_org', 'approval'), pk=pk)


def _ids(request, name):
    return [i for i in request.POST.getlist(name) if str(i).isdigit()]


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def extra_work_request(request, ticket_number):
    from .billing import extra_work as xw
    ticket = _ticket(request, ticket_number, write=True)
    p = request.POST
    try:
        req = xw.request_approval(ticket, request.user, title=p.get('title') or '', details=p.get('details') or '',
                                  estimate_amount=p.get('estimate_amount'), estimate_hours=p.get('estimate_hours'),
                                  entry_ids=_ids(request, 'entry'), item_ids=_ids(request, 'item'))
    except xw.ExtraWorkError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Asked the customer to approve "{req.title}". The linked lines bill once '
                                  f'it is approved.')
    return _back(ticket, 'extra-work')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def extra_work_lines(request, ticket_number, pk):
    """Add (action=link) or remove (action=unlink) lines of a request."""
    from .billing import extra_work as xw
    ticket = _ticket(request, ticket_number, write=True)
    req = _extra_work(ticket, pk)
    try:
        if request.POST.get('action') == 'unlink':
            n = xw.unlink(req, request.user, entry_ids=_ids(request, 'entry'), item_ids=_ids(request, 'item'))
            messages.success(request, f'{n} line(s) no longer wait for "{req.title}".')
        else:
            xw.link(req, request.user, entry_ids=_ids(request, 'entry'), item_ids=_ids(request, 'item'))
            messages.success(request, f'Lines added to "{req.title}".')
    except xw.ExtraWorkError as exc:
        messages.error(request, str(exc))
    return _back(ticket, 'extra-work')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def extra_work_withdraw(request, ticket_number, pk):
    from .billing import extra_work as xw
    ticket = _ticket(request, ticket_number, write=True)
    req = _extra_work(ticket, pk)
    try:
        xw.withdraw(req, request.user, note=(request.POST.get('note') or '').strip())
    except xw.ExtraWorkError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Withdrew "{req.title}".')
    return _back(ticket, 'extra-work')


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def extra_work_record(request, ticket_number, pk):
    """Record a decision the customer gave outside the portal
    (billing_manage_charges, with a note)."""
    from .billing import extra_work as xw
    ticket = _ticket(request, ticket_number, write=True)
    req = _extra_work(ticket, pk)
    decision = request.POST.get('decision')
    if decision not in ('approve', 'decline'):
        messages.error(request, 'Pick approved or declined.')
        return _back(ticket, 'extra-work')
    try:
        xw.record_customer_decision(req, request.user, approved=decision == 'approve',
                                    note=request.POST.get('note') or '')
    except xw.ExtraWorkError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Recorded the customer\'s decision on "{req.title}".')
    return _back(ticket, 'extra-work')
