"""Quote to billing contract (roadmap 70.1, first part).

An accepted, signed quote's recurring lines become a draft billing contract
(psa.Contract) after a review:

* only after acceptance by the customer's e-signature, and only while the
  signature still matches the quote (Quote.esign_status);
* recurring lines are the lines of a recurring price-book item; the chosen lines
  must share one billing frequency that a billing contract supports (monthly,
  quarterly, yearly) - nothing is converted between frequencies;
* the per-period amount is the sum of the chosen lines at the accepted prices;
* one billing contract per quote and billing frequency (103.2, 2026-12-24):
  a quote with monthly and yearly lines becomes one monthly and one yearly
  contract (`create_contracts_by_frequency`), never one contract converting
  between frequencies; a retry or reopened page returns the contract already
  made for that frequency (any contract with ``source_quote`` and that
  frequency that is not cancelled). Before this a quote had one contract,
  and the lines of any other frequency could never be put on a contract;
* only the lines the customer chose (103.4, QuoteLineItem.is_selected) are
  offered or accepted;
* the chosen lines become the contract's bundled services, billed line by line
  on each recurring invoice (70.4), with their price-book links and the price
  snapshot taken when the quote was priced; the period amount is their sum;
* the terms signed with the quote (Quote.contract_terms, 70.1) are carried:
  service plan, included hours, hourly and overage rates, payment terms, SLA,
  inclusions and exclusions. One-time lines stay with the quote invoice
  (70.2) and are never put on the contract, so they cannot be billed twice;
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


def existing_contract(quote, frequency=None):
    from .models import Contract
    qs = Contract.objects.filter(source_quote=quote).exclude(status='cancelled')
    if frequency:
        qs = qs.filter(billing_frequency=frequency)
    return qs.order_by('pk').first()


def existing_contracts(quote):
    from .models import Contract
    return list(Contract.objects.filter(source_quote=quote).exclude(status='cancelled').order_by('pk'))


def open_frequencies(quote) -> list:
    """Supported frequencies of the chosen recurring lines without a contract yet."""
    done = {c.billing_frequency for c in existing_contracts(quote)}
    return sorted({r['frequency'] for r in line_rows(quote) if r['supported']} - done)


def line_rows(quote):
    """[{line, recurring, frequency, supported, total}] in quote order (chosen lines only)."""
    rows = []
    for li in (quote.line_items.filter(is_selected=True).select_related('price_book_item')
               .order_by('sort_order', 'pk')):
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
                                 'frequency: one contract is created per frequency.')
    prior = existing_contract(quote, next(iter(freqs)))
    if prior is not None:
        return prior, False
    if start_date is None:
        start_date = timezone.localdate()
    term_type, months = normalize(term_type, term_months)
    from .models import ContractBundleItem
    amount = sum((r['total'] for r in rows), Decimal('0')).quantize(Decimal('0.01'))
    lines_note = '\n'.join(f'- {r["line"].description}: {r["line"].quantity} × {r["line"].unit_price}' for r in rows)
    terms = quote.normalized_contract_terms()
    freq = freqs.pop()
    bc = Contract.objects.create(
        organization=quote.organization, client_org=quote.client_org,
        name=(name.strip() or quote.title)[:200], contract_type='managed_services', status='draft',
        start_date=start_date, billing_frequency=freq, next_billing_date=start_date,
        # The chosen lines are billed as bundled services (70.4); the period
        # amount is their sum (effective_recurring_amount), never added twice.
        recurring_amount=Decimal('0'), bill_bundle_items=True,
        term_type=term_type, term_months=months, auto_renew=bool(auto_renew), source_quote=quote,
        service_plan_id=quote.service_plan_id,
        total_hours=Decimal(terms.get('included_hours', '0')),
        hourly_rate=Decimal(terms.get('hourly_rate', '0')),
        overage_rate=Decimal(terms.get('overage_rate', '0')),
        payment_terms_days=terms.get('payment_terms_days'),
        sla_matrix=dict(terms.get('sla_matrix') or {}),
        inclusions=terms.get('inclusions', ''), exclusions=terms.get('exclusions', ''),
        notes=f'Created from accepted quote {quote.quote_number}. Recurring lines:\n{lines_note}')
    for i, r in enumerate(rows):
        li = r['line']
        b = ContractBundleItem(contract=bc, name=li.description[:200], quantity=li.quantity,
                               unit_label=(li.price_book_item.unit_of_measure or '')[:40],
                               unit_price=li.unit_price, recurring_period=freq, sort_order=i)
        from pricing.catalog import copy_snapshot
        copy_snapshot(li, b)
        b.save()
    if bc.effective_recurring_amount != amount:  # pragma: no cover - guards the arithmetic above
        raise QuoteContractError('The contract amount does not match the quote lines; nothing was created.')
    try:
        from audit.models import AuditLog
        AuditLog.log(user=user, action='create', organization=quote.organization, object_type='psa.Contract',
                     object_id=bc.pk, object_repr=bc.name,
                     description=f'Draft billing contract created from accepted quote {quote.quote_number} '
                                 f'({len(rows)} recurring line(s), {amount} {bc.billing_frequency})',
                     extra_data={'quote_id': quote.pk, 'quote_line_ids': sorted(wanted),
                                 'carried_terms': sorted(terms), 'service_plan_id': quote.service_plan_id})
    except Exception:  # noqa: BLE001 — the audit entry never blocks the contract
        pass
    return bc, True


def _wanted_ids(line_ids) -> set:
    try:
        return {int(x) for x in line_ids}
    except (TypeError, ValueError):
        raise QuoteContractError('Choose the recurring lines to bill.') from None


def create_contracts_by_frequency(quote, user, line_ids, **kwargs):
    """[(contract, created)]: one draft contract per billing frequency of the
    chosen lines (103.2). Each frequency goes through create_contract, so its
    rules (signature, supported frequencies, one per frequency) apply."""
    wanted = _wanted_ids(line_ids)
    by_freq = {}
    for r in line_rows(quote):
        if r['line'].pk in wanted:
            by_freq.setdefault(r['frequency'], []).append(r['line'].pk)
    if not by_freq or sum(len(v) for v in by_freq.values()) != len(wanted):
        raise QuoteContractError('Choose one or more recurring lines of this quote.')
    name = kwargs.pop('name', '')
    out = []
    with transaction.atomic():
        for freq, ids in sorted(by_freq.items()):
            label = f'{name or quote.title} ({freq})' if len(by_freq) > 1 else name
            out.append(create_contract(quote, user, ids, name=label, **kwargs))
    return out
