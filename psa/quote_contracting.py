"""Quote to billing contract (roadmap 70.1, first part).

An accepted, signed quote's recurring lines become a draft billing contract
(psa.Contract) after a review:

* only after acceptance by the customer's e-signature, and only while the
  signature still matches the quote (Quote.esign_status);
* recurring lines are the lines of a recurring price-book item; the chosen lines
  must share one billing frequency that a billing contract supports (monthly,
  quarterly, yearly) - nothing is converted between frequencies;
* the per-period amount is the sum of the chosen lines at the accepted prices;
* one billing contract per quote: a retry or reopened page returns the contract
  already made (any contract with ``source_quote`` that is not cancelled);
* the result is always a draft. Activating it keeps the e-signature rule of
  psa.contract_terms: the signed contract document (Phase 65) stays separate
  and is linked to this billing contract, not replaced by the quote.
"""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .quote_invoicing import is_recurring_line

SUPPORTED_FREQUENCIES = ('monthly', 'quarterly', 'yearly')


class QuoteContractError(Exception):
    """The quote cannot become a billing contract as asked; the message is for the user."""


def existing_contract(quote):
    from .models import Contract
    return (Contract.objects.filter(source_quote=quote).exclude(status='cancelled')
            .order_by('pk').first())


def line_rows(quote):
    """[{line, recurring, frequency, supported, total}] in quote order."""
    rows = []
    for li in quote.line_items.select_related('price_book_item').order_by('sort_order', 'pk'):
        recurring = is_recurring_line(li)
        freq = li.price_book_item.billing_frequency if recurring else ''
        rows.append({'line': li, 'recurring': recurring, 'frequency': freq,
                     'frequency_label': li.price_book_item.get_billing_frequency_display() if recurring else '',
                     'supported': recurring and freq in SUPPORTED_FREQUENCIES, 'total': li.line_total})
    return rows


def refusal(quote) -> str:
    """'' when the quote may become a billing contract now, else why not."""
    if quote.status != 'accepted':
        return 'Only an accepted quote can become a billing contract.'
    st = quote.esign_status()
    if not st['satisfied']:
        return st['message'] or 'The customer has not signed this quote.'
    if not any(r['supported'] for r in line_rows(quote)):
        return ('This quote has no recurring lines billed monthly, quarterly or yearly. Recurring lines come from '
                'recurring price-book items.')
    return ''


@transaction.atomic
def create_contract(quote, user, line_ids, *, start_date=None, term_type='', term_months=None,
                    auto_renew=False, name=''):
    """(contract, created). Creates a draft billing contract from the chosen
    recurring lines of `quote`, or returns the contract already made from it."""
    from .contract_terms import normalize
    from .models import Contract, Quote
    quote = Quote.objects.select_for_update().select_related('organization', 'client_org').get(pk=quote.pk)
    prior = existing_contract(quote)
    if prior is not None:
        return prior, False
    why = refusal(quote)
    if why:
        raise QuoteContractError(why)
    try:
        wanted = {int(x) for x in line_ids}
    except (TypeError, ValueError):
        raise QuoteContractError('Choose the recurring lines to bill.')
    rows = [r for r in line_rows(quote) if r['line'].pk in wanted]
    if not rows or len(rows) != len(wanted):
        raise QuoteContractError('Choose one or more recurring lines of this quote.')
    if not all(r['supported'] for r in rows):
        raise QuoteContractError('Only recurring lines billed monthly, quarterly or yearly can go on a billing '
                                 'contract; one-off lines are invoiced from the quote.')
    freqs = {r['frequency'] for r in rows}
    if len(freqs) != 1:
        raise QuoteContractError('The chosen lines are billed at different frequencies. A billing contract has one '
                                 'frequency: create it from lines that share one.')
    if start_date is None:
        start_date = timezone.localdate()
    term_type, months = normalize(term_type, term_months)
    amount = sum((r['total'] for r in rows), Decimal('0')).quantize(Decimal('0.01'))
    lines_note = '\n'.join(f'- {r["line"].description}: {r["line"].quantity} × {r["line"].unit_price}' for r in rows)
    bc = Contract.objects.create(
        organization=quote.organization, client_org=quote.client_org,
        name=(name.strip() or quote.title)[:200], contract_type='managed_services', status='draft',
        start_date=start_date, billing_frequency=freqs.pop(), recurring_amount=amount,
        term_type=term_type, term_months=months, auto_renew=bool(auto_renew), source_quote=quote,
        notes=f'Created from accepted quote {quote.quote_number}. Recurring lines:\n{lines_note}')
    try:
        from audit.models import AuditLog
        AuditLog.log(user=user, action='create', organization=quote.organization, object_type='psa.Contract',
                     object_id=bc.pk, object_repr=bc.name,
                     description=f'Draft billing contract created from accepted quote {quote.quote_number} '
                                 f'({len(rows)} recurring line(s), {amount} {bc.billing_frequency})',
                     extra_data={'quote_id': quote.pk, 'quote_line_ids': sorted(wanted)})
    except Exception:  # noqa: BLE001 — the audit entry never blocks the contract
        pass
    return bc, True
