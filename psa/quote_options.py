"""Quote packages and options, totals, margin guardrails and the send gate
(roadmap 103.2, 103.4, 103.5, 103.6).

Options (103.4)
---------------
Lines sharing a group name form a group (QuoteLineItem.group_kind):

* package   - the customer picks exactly one line (Good / Better / Best);
* exclusive - at most one;
* bundle    - all lines in or out together; optional when any line of it
              is marked optional, otherwise always included;
* no group  - included, unless marked optional (then opted into).

`requires` makes a line depend on another: choosing it needs that one too.
`is_selected` holds the current choice. Defaults (set by `apply_defaults`)
are: included lines on, optional lines off, the first line of a package on.
The customer chooses on the sign page (portal), or staff record the choice
the customer gave them; either way the choice is validated here, written
before signing, and is part of the signed content (Quote.content_snapshot).
After signing it cannot change. Only selected lines count in the totals and
flow to contracts, invoices, purchase orders and projects (`selected_lines`).

Totals (103.2)
--------------
`totals(quote)` splits the selected lines into one-time and recurring (per
billing frequency of the price-book item), with tax and the grand total as
stored on the quote.

Margin (103.6)
--------------
Margin is staff-only and never part of a customer surface. A line's cost is
its unit_cost snapshot x quantity; lines without a cost are listed as
unknown, never counted as zero cost. When Settings -> Billing "Minimum quote
margin" is above 0, a quote with any line (selected or not, so every choice
the customer may make is covered) or the selected total below it needs an
internal approval before it is sent.

Send gate (103.5 / 103.6)
-------------------------
`send_reasons` lists why a quote needs approval: low margin, or it is a
revision of a quote that was signed. The approval (a PSAApproval chain,
Quote.send_approval) is bound to `fingerprint(quote)`: the content without
the customer's selection and totals, plus the costs. Any later change to
lines, prices or costs needs a new approval; the customer's choice does not.
Quote.save refuses the move to "sent", and the portal sign page refuses to
sign, while the gate is closed.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.money import line_total, money

HUNDRED = Decimal(100)
PCT = Decimal('0.01')
SEND_APPROVAL_TAG = '[send approval]'


class SelectionError(ValueError):
    """The customer's choice is not valid; the message is for the customer."""


# --- options -----------------------------------------------------------------

def lines(quote):
    return list(quote.line_items.select_related('price_book_item', 'requires').order_by('sort_order', 'pk'))


def has_options(quote, rows=None) -> bool:
    rows = rows if rows is not None else lines(quote)
    return any(li.group_name or li.is_optional for li in rows)


def groups(rows):
    """{group name: (kind, [lines])} in quote order."""
    out = {}
    for li in rows:
        if li.group_name:
            out.setdefault(li.group_name, (li.group_kind or 'bundle', []))[1].append(li)
    return out


def _bundle_optional(members) -> bool:
    return any(li.is_optional for li in members)


def default_selection(rows) -> set:
    """Line ids selected by default."""
    chosen = set()
    for li in rows:
        if not li.group_name and not li.is_optional:
            chosen.add(li.pk)
    for kind, members in groups(rows).values():
        if kind == 'package':
            chosen.add(members[0].pk)
        elif kind == 'bundle' and not _bundle_optional(members):
            chosen.update(li.pk for li in members)
    return chosen


def _bundle_problem(name, members, picked) -> list:
    if picked and len(picked) != len(members):
        return [f'"{name}" is a bundle: take all of it or none of it.']
    if not picked and not _bundle_optional(members):
        return [f'"{name}" is included and cannot be left out.']
    return []


def _group_problem(name, kind, members, chosen) -> list:
    picked = [li for li in members if li.pk in chosen]
    if kind == 'package':
        return [] if len(picked) == 1 else [f'Choose exactly one option of "{name}".']
    if kind == 'exclusive':
        return [] if len(picked) <= 1 else [f'Choose at most one option of "{name}".']
    return _bundle_problem(name, members, picked)


def validate_selection(rows, chosen: set) -> list:
    """Problems with `chosen` (line ids) as customer-readable messages."""
    problems = [f'"{li.description}" is part of every option and cannot be left out.'
                for li in rows if not li.group_name and not li.is_optional and li.pk not in chosen]
    for name, (kind, members) in groups(rows).items():
        problems += _group_problem(name, kind, members, chosen)
    problems += [f'"{li.description}" needs "{li.requires.description}".'
                 for li in rows if li.pk in chosen and li.requires_id and li.requires_id not in chosen]
    return problems


def _requires_problems(rows) -> list:
    by_pk = {li.pk: li for li in rows}
    problems = []
    for li in rows:
        if li.requires_id and li.requires_id not in by_pk:
            problems.append(f'"{li.description}" needs a line of another quote.')
        if li.requires_id == li.pk:
            problems.append(f'"{li.description}" cannot need itself.')
    return problems


def config_problems(rows) -> list:
    """Problems with how the options are set up (staff side)."""
    problems = []
    for name, (_kind, members) in groups(rows).items():
        kinds = {li.group_kind or 'bundle' for li in members}
        if len(kinds) > 1:
            problems.append(f'The lines of "{name}" have different group kinds.')
    problems += _requires_problems(rows)
    if not problems:
        problems += validate_selection(rows, default_selection(rows))
    return problems


def _write_selection(quote, rows, chosen):
    from .models import QuoteLineItem
    on = [li.pk for li in rows if li.pk in chosen and not li.is_selected]
    off = [li.pk for li in rows if li.pk not in chosen and li.is_selected]
    # Line-level save() checks the signature lock; the quote-level checks
    # below (apply_selection) run first, so update() is safe here.
    if on:
        QuoteLineItem.objects.filter(pk__in=on).update(is_selected=True)
    if off:
        QuoteLineItem.objects.filter(pk__in=off).update(is_selected=False)


def selection_refusal(quote) -> str:
    if quote.is_signature_locked or quote.frozen_content_hash:
        return 'This quote was signed or replaced by a revision; its options cannot change.'
    if quote.status not in ('draft', 'sent'):
        return 'Options can be chosen only on a quote that is still open.'
    return ''


@transaction.atomic
def apply_selection(quote, chosen_ids, *, recorded_by: str, user=None, via='portal'):
    """Validate and store the customer's choice. Returns the quote."""
    from audit.models import AuditLog

    from .models import Quote
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    why = selection_refusal(quote)
    if why:
        raise SelectionError(why)
    rows = lines(quote)
    try:
        chosen = {int(x) for x in chosen_ids}
    except (TypeError, ValueError):
        raise SelectionError('Choose the options again.')
    known = {li.pk for li in rows}
    if not chosen <= known:
        raise SelectionError('Choose the options again.')
    problems = validate_selection(rows, chosen)
    if problems:
        raise SelectionError(' '.join(problems))
    _write_selection(quote, rows, chosen)
    quote.selection_recorded_at = timezone.now()
    quote.selection_recorded_by = (recorded_by or '')[:255]
    quote.save(update_fields=['selection_recorded_at', 'selection_recorded_by', 'updated_at'])
    quote.recompute_totals()
    AuditLog.log(user=user if getattr(user, 'pk', None) else None, action='update',
                 organization=quote.organization, object_type='psa.Quote', object_id=quote.pk,
                 object_repr=quote.quote_number,
                 description=f'Options chosen on quote {quote.quote_number} ({via}) by {recorded_by}'[:500],
                 extra_data={'selected_line_ids': sorted(chosen), 'via': via})
    return quote


def apply_defaults(quote):
    """Reset the selection to the defaults (after staff change the options)."""
    rows = lines(quote)
    _write_selection(quote, rows, default_selection(rows))
    quote.recompute_totals()


def selected_lines(quote):
    """The lines that flow to contracts, invoices, purchase orders, projects."""
    return quote.line_items.filter(is_selected=True)


# --- totals (103.2) ------------------------------------------------------------

def _frequency(li):
    item = getattr(li, 'price_book_item', None)
    if item is not None and item.is_recurring:
        return item.billing_frequency or 'monthly', item.get_billing_frequency_display()
    return '', ''


def totals(quote, rows=None) -> dict:
    """{one_time, recurring: [{frequency, label, amount}], recurring_total,
    subtotal, tax, total} over the selected lines."""
    rows = rows if rows is not None else lines(quote)
    one_time = Decimal('0.00')
    recurring = {}
    for li in rows:
        if not li.is_selected:
            continue
        freq, label = _frequency(li)
        if freq:
            entry = recurring.setdefault(freq, {'frequency': freq, 'label': label, 'amount': Decimal('0.00')})
            entry['amount'] += li.line_total
        else:
            one_time += li.line_total
    rec = list(recurring.values())
    return {'one_time': one_time, 'recurring': rec,
            'recurring_total': sum((r['amount'] for r in rec), Decimal('0.00')),
            'subtotal': money(quote.subtotal), 'tax': money(quote.tax_amount), 'total': money(quote.total),
            'has_recurring': bool(rec)}


# --- margin (103.6) -------------------------------------------------------------

def minimum_pct() -> Decimal:
    from core.models import SystemSetting
    try:
        return Decimal(str(SystemSetting.get_settings().quote_min_margin_pct or 0))
    except Exception:  # noqa: BLE001 — a missing settings row means "off"
        return Decimal(0)


def _pct(margin, revenue):
    if not revenue:
        return None
    return (margin / revenue * HUNDRED).quantize(PCT)


def line_margin(li) -> dict | None:
    """{revenue, cost, margin, pct} or None when the line has no cost."""
    if li.unit_cost is None:
        return None
    revenue = li.line_total
    cost = line_total(li.quantity, li.unit_cost)
    margin = revenue - cost
    return {'revenue': revenue, 'cost': cost, 'margin': margin, 'pct': _pct(margin, revenue)}


def _below(m, minimum) -> bool:
    return minimum > 0 and (m['pct'] is None or m['pct'] < minimum)


def _margin_sums(rows, per_line, minimum):
    """(revenue, cost, unknown lines, lines below the minimum)."""
    revenue = cost = Decimal('0.00')
    unknown, below = [], []
    for li in rows:
        m = per_line[li.pk]
        if m is None:
            unknown += [li] if li.is_selected else []
            continue
        below += [li] if _below(m, minimum) else []
        if li.is_selected:
            revenue += m['revenue']
            cost += m['cost']
    return revenue, cost, unknown, below


def quote_margin(quote, rows=None) -> dict:
    """Staff-only margin over the selected lines that have a cost, and the
    lines (any, selected or not) below the minimum."""
    rows = rows if rows is not None else lines(quote)
    minimum = minimum_pct()
    per_line = {li.pk: line_margin(li) for li in rows}
    revenue, cost, unknown, below = _margin_sums(rows, per_line, minimum)
    margin = revenue - cost
    pct = _pct(margin, revenue)
    total_below = bool(minimum > 0 and revenue and pct is not None and pct < minimum)
    return {'revenue': revenue, 'cost': cost, 'margin': margin, 'pct': pct, 'minimum': minimum,
            'unknown_lines': unknown, 'below_lines': below, 'total_below': total_below,
            'needs_approval': bool(minimum > 0 and (below or total_below)), 'per_line': per_line}


# --- send gate (103.5 / 103.6) --------------------------------------------------

def fingerprint(quote) -> str:
    """What a send approval covers: the content without the customer's
    selection and totals, plus every line's cost."""
    snap = quote.content_snapshot()
    for k in ('subtotal', 'tax_amount', 'total'):
        snap.pop(k, None)
    rows = lines(quote)
    for row, li in zip(snap.get('lines', []), rows):
        row.pop('selected', None)
        row['unit_cost'] = '' if li.unit_cost is None else f'{money(li.unit_cost)}'
    raw = json.dumps(snap, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _signed_ancestor(quote) -> bool:
    prev = quote.previous_revision
    while prev is not None:
        if prev.signed_content_hash() or prev.status == 'accepted':
            return True
        prev = prev.previous_revision
    return False


def send_reasons(quote) -> list:
    reasons = []
    if quote.pk and quote_margin(quote)['needs_approval']:
        reasons.append(f'margin below the minimum of {minimum_pct()}%')
    if quote.previous_revision_id and _signed_ancestor(quote):
        reasons.append('revision of a signed quote')
    return reasons


def _chain_state(approval) -> str:
    """approved / pending / denied for the chain that starts at `approval`."""
    from .models import PSAApproval
    node = PSAApproval.objects.get(pk=approval.pk)
    chain = [node]
    while True:
        node = node.next_stages.order_by('stage_index', 'pk').first()
        if node is None:
            break
        chain.append(node)
    if any(s.status in ('denied', 'cancelled') for s in chain):
        return 'denied'
    if all(s.status == 'approved' for s in chain):
        return 'approved'
    return 'pending'


def send_state(quote) -> dict:
    """{reasons, state: not_needed | approved | pending | denied | missing,
    message}"""
    reasons = send_reasons(quote)
    if not reasons:
        return {'reasons': [], 'state': 'not_needed', 'message': ''}
    approval = quote.send_approval
    if approval is None or quote.send_approval_fingerprint != fingerprint(quote):
        return {'reasons': reasons, 'state': 'missing',
                'message': f'Needs internal approval before it is sent ({"; ".join(reasons)}).'}
    state = _chain_state(approval)
    msg = {'approved': '', 'pending': 'The internal approval for sending is still pending.',
           'denied': 'The internal approval for sending was denied; change the quote and ask again.'}[state]
    return {'reasons': reasons, 'state': state, 'message': msg}


def send_refusal(quote) -> str:
    st = send_state(quote)
    return '' if st['state'] in ('not_needed', 'approved') else st['message']


@transaction.atomic
def request_send_approval(quote, user):
    """Create the approval chain for the current content (one stage, or
    two when the total reaches the quote approval threshold). Returns the
    first stage, or the open one already covering this content."""
    from .models import PSAApproval, Quote
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    reasons = send_reasons(quote)
    if not reasons:
        return None
    fp = fingerprint(quote)
    if quote.send_approval_id and quote.send_approval_fingerprint == fp and \
            _chain_state(quote.send_approval) in ('pending', 'approved'):
        return quote.send_approval
    m = quote_margin(quote)
    comment = (f'{SEND_APPROVAL_TAG} {quote.quote_number} needs approval before sending: {"; ".join(reasons)}. '
               f'Margin {m["pct"] if m["pct"] is not None else "unknown"}% (minimum {m["minimum"]}%).')
    stages = [{'request_comment': comment}]
    from core.models import SystemSetting
    threshold = money(getattr(SystemSetting.get_settings(), 'quote_approval_threshold_total', 0) or 0)
    if threshold > 0 and money(quote.total) >= threshold:
        stages.append({'request_comment': f'{SEND_APPROVAL_TAG} Director sign-off for {quote.quote_number}'})
    chain = PSAApproval.create_chain(organization=quote.organization, kind='quote', object_type='psa.Quote',
                                     object_id=quote.pk, object_repr=f'{quote.quote_number} — {quote.title}'[:300],
                                     requested_by=user if getattr(user, 'pk', None) else None, stages=stages)
    Quote.objects.filter(pk=quote.pk).update(send_approval=chain[0], send_approval_fingerprint=fp)
    return chain[0]
