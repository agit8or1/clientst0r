"""Phase 36.4: agreement profitability (an agreement-level P&L).

Distinct from the per-contract profitability report (one billed-revenue /
direct-cost row per contract for a date range): this adds, per agreement and
per month, the recurring fee separated from overage and extra work,
recognized revenue, included vs used hours and the effective hourly rate,
with a month-by-month statement for one agreement.

Every money figure uses the shared definitions in `reports.financials`
(Phase 102.7) — nothing is re-derived here:

* billed revenue — `financials.billed_revenue(by='contract')`;
* recurring fee — the part of that billed revenue on agreement-period lines
  (`InvoiceLineItem.source='contract'`, the period fee line; metered usage
  lines are not the fixed fee); overage, extra work and credits = billed
  revenue − recurring fee, so the two always add up to billed revenue;
* recognized revenue — `financials.recognized_revenue(by='contract')`;
* direct cost — `financials.direct_cost(by='contract')`: labour at each
  technician's cost rate on the day, plus items, expenses and costed
  invoice lines ("other direct cost"); partial when any cost is unknown,
  in which case gross profit and margin are None, never a guess;
* gross profit / margin — `financials.gross_profit` / `margin_pct`.

Hours: included hours = the agreement's monthly included hours
(`reports.agreement_usage.monthly_included_hours`) for each month of the
period the agreement runs in (None when it has no monthly allowance); used
hours = approved ledger time or qualifying time
(`reports.agreement_usage.used_hours`). Effective hourly rate = billed
revenue ÷ used hours.

Cost figures are staff-only: the views require `view_profitability` across
customers and scope rows to the viewer's customers.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from . import financials
from .agreement_usage import covers_month, monthly_included_hours, months_between, next_month, used_hours

ZERO = Decimal('0')
CENT = Decimal('0.01')


def _q(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def recurring_fee_by_contract(start, end, organization=None):
    """{contract pk: Decimal} billed on agreement period-fee lines of issued
    (non credit-memo) invoices dated in [start, end]."""
    from psa.models import InvoiceLineItem
    out = {}
    lines = (InvoiceLineItem.objects
             .filter(invoice__in=financials.issued_invoices(start, end, organization),
                     invoice__is_credit_memo=False, invoice__source_contract__isnull=False,
                     source='contract')
             .exclude(source_id__startswith='meter:')
             .values_list('invoice__source_contract_id', 'quantity', 'unit_price'))
    for cid, qty, price in lines:
        out[cid] = out.get(cid, ZERO) + _q(Decimal(qty or 0) * Decimal(price or 0))
    return out


def agreements_in(start, end, organization=None):
    """Non-draft agreements whose dates overlap [start, end], scoped."""
    from psa.models import Contract

    from .queries import scope_to_organizations
    qs = (Contract.objects.exclude(status='draft').filter(start_date__lte=end)
          .filter(Q(end_date__isnull=True) | Q(end_date__gte=start))
          .select_related('client_org'))
    return scope_to_organizations(qs, 'client_org', organization)


def included_hours(contract, start, end):
    """Included hours over the months of [start, end] the agreement runs
    for the whole month, or None without a monthly allowance."""
    per_month = monthly_included_hours(contract)
    if per_month is None:
        return None
    months = [m for m in months_between(start, end) if covers_month(contract, m)]
    return _q(per_month * len(months))


def _row(contract_base, billed, recurring, recognized, cost, included, used):
    profit = financials.gross_profit(billed, cost)
    used = _q(used or ZERO)
    return {
        **contract_base,
        'billed_revenue': _q(billed),
        'recurring_fee': _q(recurring),
        'other_billed': _q(billed - recurring),
        'recognized_revenue': _q(recognized),
        'labour_cost': cost.labour,
        'other_cost': _q(cost.items + cost.expenses + cost.invoice_lines),
        'direct_cost': _q(cost.total),
        'labour_hours': _q(cost.hours),
        'cost_partial': cost.partial,
        'partial_reasons': cost.reasons,
        'gross_profit': profit,
        'margin_pct': financials.margin_pct(billed, profit),
        'included_hours': included,
        'used_hours': used,
        'used_pct': (used / included * 100).quantize(Decimal('0.1')) if included else None,
        'effective_rate': _q(billed / used) if used > 0 else None,
    }


def _base(c):
    return {'contract_id': c.pk, 'contract_name': c.name, 'client_id': c.client_org_id,
            'client_name': c.client_org.name if c.client_org_id else '', 'contract': c}


def period_figures(start, end, organization=None, contracts=None):
    """{contract pk: P&L row} for [start, end] (inclusive dates). `contracts`
    limits the rows (default: agreements overlapping the period plus any
    agreement with revenue or cost in it)."""
    billed = financials.billed_revenue(start, end, organization, by='contract')
    recognized = financials.recognized_revenue(start, end, organization, by='contract')
    costs = financials.direct_cost(start, end, organization, by='contract')
    recurring = recurring_fee_by_contract(start, end, organization)
    if contracts is None:
        from psa.models import Contract
        contracts = list(agreements_in(start, end, organization))
        extra = (set(billed.by) | set(costs)) - {c.pk for c in contracts}
        if extra:
            contracts += list(Contract.objects.filter(pk__in=extra).select_related('client_org'))
    contracts = list(contracts)
    usage = used_hours(contracts, start, end + timedelta(days=1))
    out = {}
    for c in contracts:
        out[c.pk] = _row(_base(c), billed.by.get(c.pk, ZERO), recurring.get(c.pk, ZERO),
                         recognized.by.get(c.pk, ZERO), costs.get(c.pk) or financials.CostRow(),
                         included_hours(c, start, end), usage.get(c.pk, ZERO))
    return out


TOTAL_KEYS = ('billed_revenue', 'recurring_fee', 'other_billed', 'recognized_revenue', 'labour_cost',
              'other_cost', 'direct_cost', 'used_hours', 'labour_hours')


def totals(rows):
    """Sum of the rows; gross profit / margin only when no row's cost is partial."""
    t = {k: sum((r[k] for r in rows), ZERO) for k in TOTAL_KEYS}
    inc = [r['included_hours'] for r in rows if r['included_hours'] is not None]
    t['included_hours'] = sum(inc, ZERO) if inc else None
    t['cost_partial'] = any(r['cost_partial'] for r in rows)
    t['gross_profit'] = None if t['cost_partial'] else _q(t['billed_revenue'] - t['direct_cost'])
    t['margin_pct'] = financials.margin_pct(t['billed_revenue'], t['gross_profit'])
    t['effective_rate'] = _q(t['billed_revenue'] / t['used_hours']) if t['used_hours'] > 0 else None
    return t


def agreement_list(start, end, organization=None):
    rows = sorted(period_figures(start, end, organization).values(),
                  key=lambda r: (-r['billed_revenue'], r['client_name'], r['contract_name']))
    return rows, totals(rows)


def agreement_months(contract, start, end):
    """Month-by-month P&L rows for one agreement over the months of
    [start, end] (the first and last month clipped to the range)."""
    rows = []
    for m in months_between(start, end):
        m_start = max(m, start)
        m_end = min(next_month(m) - timedelta(days=1), end)
        row = period_figures(m_start, m_end, contract.client_org_id, contracts=[contract])[contract.pk]
        row['month'] = m
        rows.append(row)
    return rows, totals(rows)
