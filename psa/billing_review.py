"""Phase 36: recurring agreement billing review.

One row per agreement for a billing cycle (a calendar month): the included
hours consumed in the cycle, the overage hours, and the draft invoice raised
for it. Approve and hold act on the invoice's existing pre-invoice approval
gate (`Invoice.requires_approval` / `approve()`, v3.17.228), so a held invoice
cannot be sent or pushed to accounting until someone approves it.

Phase 101.4: for a contract with prepaid hours the cycle's included and
overage hours come from the prepaid-hour ledger (approved time only; a
retainer billed per cycle has its own allowance each cycle). Contracts
without an allowance keep the rule below.

Consumption follows the contract's own rules — `Contract.qualifying_time_entries`
(billable, stopped, in the contract window, role gates). The allowance is the
contract's (`effective_total_minutes`, i.e. hours plus unexpired rollover),
consumed chronologically from the contract's start: an entry in this cycle is
included while the running total is inside the allowance and overage once it
is past it — the same split as the reconciliation detail page.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Q
from django.utils import timezone

HOLD_PREFIX = 'Held at billing review'


def parse_cycle(raw, today=None):
    """'YYYY-MM' -> (first day, first day of next month). Bad or missing
    input falls back to the current month."""
    today = today or timezone.localdate()
    try:
        y, m = (int(p) for p in (raw or '').split('-', 1))
        start = date(y, m, 1)
    except (TypeError, ValueError):
        start = today.replace(day=1)
    return start, start + relativedelta(months=1)


def _hours(minutes):
    return (Decimal(minutes) / Decimal(60)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


@dataclass
class ReviewRow:
    contract: object
    allowance_minutes: int = 0
    cycle_minutes: int = 0
    included_minutes: int = 0
    overage_minutes: int = 0
    to_date_minutes: int = 0
    remaining_override: object = None   # Decimal hours from the ledger (Phase 101.4)
    invoice: object = None
    other_invoices: list = field(default_factory=list)

    @property
    def unlimited(self):
        return self.allowance_minutes <= 0

    @property
    def cycle_hours(self):
        return _hours(self.cycle_minutes)

    @property
    def included_hours(self):
        return _hours(self.included_minutes)

    @property
    def overage_hours(self):
        return _hours(self.overage_minutes)

    @property
    def allowance_hours(self):
        return _hours(self.allowance_minutes)

    @property
    def remaining_hours(self):
        if self.unlimited:
            return None
        if self.remaining_override is not None:
            return Decimal(self.remaining_override).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return _hours(max(0, self.allowance_minutes - self.to_date_minutes))

    @property
    def overage_rate(self):
        c = self.contract
        return c.overage_rate if c.overage_rate else c.hourly_rate

    @property
    def overage_value(self):
        return (self.overage_hours * Decimal(str(self.overage_rate or 0))).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def state(self):
        """none | draft | held | approved | sent — the review state of the invoice."""
        inv = self.invoice
        if inv is None:
            return 'none'
        if inv.requires_approval:
            return 'held' if (inv.approval_reason or '').startswith(HOLD_PREFIX) else 'flagged'
        if inv.status != 'draft':
            return 'sent'
        if inv.approved_at:
            return 'approved'
        return 'draft'


def contracts_for_cycle(contracts, start, end):
    """Contracts whose window overlaps [start, end)."""
    return (contracts.filter(start_date__lt=end)
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=start))
            .exclude(status__in=['draft', 'cancelled'])
            .select_related('client_org', 'organization')
            .order_by('client_org__name', 'name'))


def build_rows(contracts, start, end):
    from datetime import timedelta

    from .billing import ledger

    contracts = list(contracts)
    # Read once for every agreement (the same rows and sums each one would
    # read): the ledger's cycle and to-date totals and summary, the invoices
    # of the cycle, and the qualifying time of the agreements without a ledger.
    cycles = ledger.totals_many(contracts, start=start, end=end)
    tracked = [c for c in contracts if cycles[c.pk] is not None]
    wholes = ledger.totals_many(tracked, end=end, known_tracked=True)
    summaries = ledger.summaries_many(tracked, {c.pk: max(c.start_date, min(end - timedelta(days=1),
                                                                            c.end_date or end))
                                                for c in tracked})
    invoices = _invoices_by_contract(contracts, start, end)
    earlier, entries = _qualifying_time([c for c in contracts if cycles[c.pk] is None], start, end)
    rows = []
    for c in contracts:
        row = ReviewRow(contract=c, allowance_minutes=c.effective_total_minutes())
        cycle = cycles[c.pk]
        if cycle is not None:
            # Phase 101.4: the prepaid-hour ledger (approved time; postings
            # dated by work date, reversals net out in the same cycle).
            row.included_minutes = ledger.minutes_of(cycle['consumed'])
            row.overage_minutes = ledger.minutes_of(cycle['overage'])
            row.cycle_minutes = row.included_minutes + row.overage_minutes
            s = summaries[c.pk]
            row.allowance_minutes = ledger.minutes_of(s.purchased + s.adjusted)
            row.remaining_override = s.remaining
            whole = wholes[c.pk]
            row.to_date_minutes = ledger.minutes_of(whole['consumed'] + whole['overage'])
            _attach_invoices(row, invoices[c.pk])
            rows.append(row)
            continue
        running = earlier[c.pk]
        for minutes in entries[c.pk]:
            before = running
            running += minutes
            row.cycle_minutes += minutes
            if row.unlimited:
                row.included_minutes += minutes
            else:
                covered = max(0, min(minutes, row.allowance_minutes - before))
                row.included_minutes += covered
                row.overage_minutes += minutes - covered
        row.to_date_minutes = running
        _attach_invoices(row, invoices[c.pk])
        rows.append(row)
    return rows


def _qualifying_time(contracts, start, end):
    """({pk: minutes before `start`}, {pk: [minutes of each entry in the cycle]})
    of each agreement's own `qualifying_time_entries()`. Earlier months only
    move the running total, so the database adds them up; the entries of the
    cycle come in (started_at, pk) order. One UNION ALL query of each kind per
    200 agreements instead of one per agreement."""
    from django.db.models import IntegerField, Sum, Value

    from .models import local_midnight
    earlier, entries = {c.pk: 0 for c in contracts}, {c.pk: [] for c in contracts}
    first, last = local_midnight(start), local_midnight(end)

    def union(parts):
        return parts[0].union(*parts[1:], all=True) if len(parts) > 1 else parts[0]

    for i in range(0, len(contracts), 200):
        own = [(c.qualifying_time_entries().order_by(), Value(c.pk, output_field=IntegerField()))
               for c in contracts[i:i + 200]]
        for cid, minutes in union([qs.filter(started_at__lt=first).values('ticket__organization_id')
                                   .annotate(review_cid=cid, minutes=Sum('duration_minutes'))
                                   .values_list('review_cid', 'minutes') for qs, cid in own]):
            earlier[cid] += int(minutes or 0)
        for cid, _at, _pk, minutes in sorted(union([
                qs.filter(started_at__gte=first, started_at__lt=last).annotate(review_cid=cid)
                .values_list('review_cid', 'started_at', 'pk', 'duration_minutes') for qs, cid in own])):
            entries[cid].append(int(minutes or 0))
    return earlier, entries


def _invoices_by_contract(contracts, start, end):
    """{contract pk: [Invoice]}: each agreement's invoices of the cycle (not
    void, not a credit memo), newest first."""
    from .models import Invoice
    out = {c.pk: [] for c in contracts}
    if not out:
        return out
    for inv in (Invoice.objects.filter(source_contract_id__in=list(out), is_credit_memo=False)
                .exclude(status='void')
                .filter(Q(billing_period_start__gte=start, billing_period_start__lt=end)
                        | Q(billing_period_start__isnull=True,
                            invoice_date__gte=start, invoice_date__lt=end))
                .select_related('approved_by')
                .order_by('-invoice_date', '-pk')):
        out[inv.source_contract_id].append(inv)
    return out


def _attach_invoices(row, invoices):
    if invoices:
        drafts = [i for i in invoices if i.status == 'draft']
        row.invoice = drafts[0] if drafts else invoices[0]
        row.other_invoices = [i for i in invoices if i.pk != row.invoice.pk]


def summary(rows):
    out = {'agreements': len(rows), 'with_invoice': 0, 'without_invoice': 0,
           'overage': 0, 'held': 0, 'flagged': 0, 'approved': 0, 'draft': 0, 'sent': 0,
           'overage_hours': Decimal('0.00'), 'draft_total': Decimal('0.00')}
    for r in rows:
        if r.invoice is None:
            out['without_invoice'] += 1
        else:
            out['with_invoice'] += 1
            out[r.state] = out.get(r.state, 0) + 1
            if r.invoice.status == 'draft':
                out['draft_total'] += Decimal(str(r.invoice.total or 0))
        if r.overage_minutes:
            out['overage'] += 1
            out['overage_hours'] += r.overage_hours
    return out


def hold(invoice, *, user, note=''):
    """Put the invoice on the pre-invoice approval gate."""
    reason = HOLD_PREFIX + (f': {note}' if note else '')
    invoice.requires_approval = True
    invoice.approval_reason = reason[:200]
    invoice.approved_by = None
    invoice.approved_at = None
    invoice.save(update_fields=['requires_approval', 'approval_reason',
                                'approved_by', 'approved_at', 'updated_at'])
    return reason


def approve(invoice, *, user):
    """Clear the gate (or record the review approval of an unflagged draft)."""
    invoice.approve(user=user)
