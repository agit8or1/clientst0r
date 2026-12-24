"""Quote to invoice (roadmap 70.2).

An accepted, signed quote's one-off lines become a draft invoice:

* only after acceptance by the customer's e-signature, and only while the
  signature still matches the quote (Quote.esign_status), so the prices are the
  ones the customer accepted;
* one invoice per quote: a retry, a double click or a reopened page returns the
  invoice already made (any invoice with ``source_quote`` that is not void);
* lines tied to a recurring price-book item are never copied: recurring
  charges are billed through a billing contract (70.1), not up front;
* the person picks which one-off lines to bill now (e.g. hardware on delivery);
  each copied line keeps its quote line id (``source='quote_line'``) and its
  price-book item and price snapshot;
* the result is always a draft: approval, tax and sending gates apply as for
  any invoice.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone


class QuoteInvoiceError(Exception):
    """The quote cannot be invoiced as asked; the message is for the user."""


def is_recurring_line(line) -> bool:
    item = getattr(line, 'price_book_item', None)
    return bool(item is not None and item.is_recurring)


def existing_invoice(quote):
    from .models import Invoice
    return (Invoice.objects.filter(source_quote=quote, is_credit_memo=False)
            .exclude(status='void').order_by('pk').first())


def line_rows(quote):
    """[{line, recurring, total}] for the conversion review, in quote order:
    the lines the customer chose only (103.4)."""
    rows = []
    for li in (quote.line_items.filter(is_selected=True).select_related('price_book_item')
               .order_by('sort_order', 'pk')):
        rows.append({'line': li, 'recurring': is_recurring_line(li), 'total': li.line_total})
    return rows


def refusal(quote) -> str:
    """'' when the quote may be invoiced now, else why not."""
    if quote.status != 'accepted':
        return 'Only an accepted quote can be invoiced.'
    st = quote.esign_status()
    if not st['satisfied']:
        return st['message'] or 'The customer has not signed this quote.'
    if not any(not r['recurring'] for r in line_rows(quote)):
        return 'This quote has no one-off lines to invoice; recurring lines are billed through a contract.'
    return ''


@transaction.atomic
def create_invoice(quote, user, line_ids):
    """(invoice, created). Creates a draft invoice from the chosen one-off
    lines of `quote`, or returns the invoice already made from it."""
    from .models import Invoice, InvoiceLineItem, Quote
    quote = Quote.objects.select_for_update().select_related('organization', 'client_org').get(pk=quote.pk)
    prior = existing_invoice(quote)
    if prior is not None:
        return prior, False
    why = refusal(quote)
    if why:
        raise QuoteInvoiceError(why)
    try:
        wanted = {int(x) for x in line_ids}
    except (TypeError, ValueError):
        raise QuoteInvoiceError('Choose the lines to invoice.')
    rows = [r for r in line_rows(quote) if r['line'].pk in wanted]
    if not rows or len(rows) != len(wanted):
        raise QuoteInvoiceError('Choose one or more lines of this quote to invoice.')
    if any(r['recurring'] for r in rows):
        raise QuoteInvoiceError('Recurring lines are billed through a billing contract, not on this invoice.')
    inv = Invoice.objects.create(
        organization=quote.organization, client_org=quote.client_org,
        title=f'{quote.quote_number}: {quote.title}'[:300], description=quote.description or '',
        status='draft', invoice_date=timezone.localdate(), tax_rate=quote.tax_rate or 0,
        source_quote=quote, created_by=user if getattr(user, 'is_authenticated', False) else None)
    for pos, r in enumerate(rows):
        li = r['line']
        InvoiceLineItem.objects.create(
            invoice=inv, sort_order=pos, description=li.description, quantity=li.quantity,
            unit_price=li.unit_price, is_taxable=li.is_taxable, source='quote_line', source_id=str(li.pk),
            price_book_item=li.price_book_item, unit_cost=li.unit_cost,
            list_price_snapshot=li.list_price_snapshot, price_source='quote',
            price_resolved_at=quote.accepted_at or timezone.now())
    inv.recompute_totals()
    try:
        from audit.models import AuditLog
        AuditLog.log(user=user, action='create', organization=quote.organization, object_type='psa.Invoice',
                     object_id=inv.pk, object_repr=inv.invoice_number,
                     description=f'Draft invoice {inv.invoice_number} created from accepted quote '
                                 f'{quote.quote_number} ({len(rows)} line(s))',
                     extra_data={'quote_id': quote.pk, 'quote_line_ids': sorted(wanted)})
    except Exception:  # noqa: BLE001 — the audit entry never blocks the invoice
        pass
    return inv, True
