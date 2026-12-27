"""Agreement reconciliation and agreement profitability.

reports.views.agreements: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render, get_object_or_404
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import date, timedelta
from ..access import require_msp_wide_perm, scope_report_qs, viewer_client_scope
from .common import PROFITABILITY_LABEL, _csv_response, _financial_definitions, _fmt_money, _fmt_pct


# ---------------------------------------------------------------------------
# Phase 36 v1 — Agreement Reconciliation (v3.17.225)
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:agreement_reconciliation')
def agreement_reconciliation(request):
    """
    List every active MSP contract with its included-vs-consumed hours
    and an over/under-served alert. Sourced entirely from data already
    in the system — the prepaid-hour ledger's hours bought and approved time
    consumed (Phase 101.4; `hours_used_minutes` only without a ledger), and
    `overage_rate` for the cost-of-overage estimate.

    URL: /reports/agreement-reconciliation/
    Tenant ACL: superuser / staff sees all; org members see only their
    org's contracts.
    Output: HTML table with `?format=csv` export.
    """
    from psa.models import Contract
    from decimal import Decimal as D

    qs = Contract.objects.filter(status='active').select_related(
        'client_org', 'organization',
    )
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        # Staff: every customer in the viewer's client scope (Phase 36.3).
        scope = viewer_client_scope(request.user, request.msp_wide_perm)
        if scope is not None:
            qs = qs.filter(client_org_id__in=scope)
    else:
        ids = []
        if hasattr(request.user, 'memberships'):
            ids = list(request.user.memberships.filter(is_active=True)
                       .values_list('organization_id', flat=True))
        qs = qs.filter(client_org_id__in=ids)
    qs = qs.order_by('client_org__name', 'name')

    # Phase 36.3: recurring patterns over the last complete months, and the
    # viewer's unread over- / under-servicing alerts are now seen.
    from .. import agreement_usage as au
    contracts = list(qs)
    patterns = au.usage_patterns(contracts)
    pattern_by_id = {p.contract.pk: p for p in patterns if p.kind}
    au.mark_read(request.user, [c.pk for c in contracts])

    rows = []
    summary = {'under_served': 0, 'on_track': 0, 'over_served': 0, 'unlimited': 0}
    from psa.billing.reconciliation import summary_figures
    for c in contracts:
        # Phase 101.4: approved time from the prepaid-hour ledger (covered +
        # overage) against the hours bought; the old counter when the
        # contract has no ledger (no allowance). Same figures as the
        # drill-down (psa.billing.reconciliation).
        consumed_h, allowance, ledger_overage = summary_figures(c)
        if allowance <= 0:
            pct = None
            flag = 'unlimited'
        else:
            pct = round(float(consumed_h / allowance * 100), 1)
            if pct >= 110:
                flag = 'over_served'
            elif pct < 30:
                flag = 'under_served'
            else:
                flag = 'on_track'
        summary[flag] += 1

        overage_h = ledger_overage if allowance > 0 else D(0)
        rate = c.overage_rate if c.overage_rate else c.hourly_rate
        overage_cost = overage_h * (rate or D(0))

        rows.append({
            'contract': c,
            'consumed_hours': float(consumed_h.quantize(D('0.01'))),
            'allowance_hours': float(allowance),
            'pct': pct,
            'flag': flag,
            'overage_hours': float(overage_h.quantize(D('0.01'))),
            'overage_cost': float(overage_cost.quantize(D('0.01'))),
            'pattern': pattern_by_id.get(c.pk),
        })

    if (request.GET.get('format') or '').lower() == 'csv':
        import csv as _csv2
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = (
            'attachment; filename="agreement-reconciliation.csv"'
        )
        w = _csv2.writer(resp)
        w.writerow(['Client', 'Contract', 'Type', 'Period start', 'Period end',
                    'Allowance (h)', 'Consumed (h)', '% used', 'Status',
                    'Overage (h)', 'Overage cost', 'Recurring pattern'])
        for r in rows:
            c = r['contract']
            w.writerow([
                c.client_org.name, c.name, c.get_contract_type_display(),
                c.start_date.isoformat() if c.start_date else '',
                c.end_date.isoformat() if c.end_date else '',
                r['allowance_hours'], r['consumed_hours'],
                r['pct'] if r['pct'] is not None else '',
                r['flag'], r['overage_hours'], r['overage_cost'],
                r['pattern'].label if r['pattern'] else '',
            ])
        return resp

    from ..models import AgreementUsageAlert
    alert_qs = AgreementUsageAlert.objects.filter(contract__in=contracts).select_related(
        'contract', 'client_org')
    return render(request, 'reports/agreement_reconciliation.html', {
        'rows': rows,
        'summary': summary,
        'total_contracts': len(rows),
        'patterns': [p for p in patterns if p.kind],
        'pattern_window': au.complete_months(timezone.localdate(), au.PATTERN_MONTHS),
        'pattern_eligible': len(patterns),
        'under_pct': au.UNDER_PCT,
        'over_pct': au.OVER_PCT,
        'pattern_months': au.PATTERN_MONTHS,
        'recent_alerts': list(alert_qs[:20]),
    })


# ---------------------------------------------------------------------------
# Phase 36.4 — Agreement profitability (agreement-level P&L)
# ---------------------------------------------------------------------------

def _month_param(raw, fallback):
    """'YYYY-MM' -> first day of that month; fallback when missing or bad."""
    try:
        y, m = (int(p) for p in (raw or '').split('-', 1))
        return date(y, m, 1)
    except (TypeError, ValueError):
        return fallback


def _agreement_pnl_window(request):
    """(first day of the 'from' month, last day of the 'to' month): default
    the current month and the five before it; at most 36 months."""
    from dateutil.relativedelta import relativedelta
    this_month = timezone.localdate().replace(day=1)
    first = _month_param(request.GET.get('from'), this_month - relativedelta(months=5))
    last = _month_param(request.GET.get('to'), this_month)
    if last < first:
        first, last = last, first
    if (last.year - first.year) * 12 + (last.month - first.month) >= 36:
        first = last - relativedelta(months=35)
    return first, last + relativedelta(months=1) - timedelta(days=1)


def _pnl_summary(rows, totals):
    reasons = []
    for r in rows:
        for reason in r['partial_reasons']:
            if reason not in reasons:
                reasons.append(reason)
    return {'is_complete': not totals['cost_partial'], 'partial_reasons': reasons}


def _pnl_csv_row(label, extra, r):
    return [label, *extra, _fmt_money(r['recurring_fee']), _fmt_money(r['other_billed']),
            _fmt_money(r['billed_revenue']), _fmt_money(r['recognized_revenue']),
            _fmt_money(r['labour_cost']), _fmt_money(r['other_cost']), _fmt_money(r['direct_cost']),
            _fmt_money(r['gross_profit']), _fmt_pct(r['margin_pct']),
            _fmt_money(r['included_hours']), _fmt_money(r['used_hours']), _fmt_money(r['effective_rate']),
            'Partial' if r['cost_partial'] else 'Complete']


_PNL_CSV_HEADER = ['Recurring fee', 'Overage, extra work & credits', 'Billed revenue (excl. tax)',
                   'Recognized revenue', 'Labour cost', 'Other direct cost', 'Direct cost (known)',
                   'Gross profit', 'Margin %', 'Included hours', 'Used hours', 'Effective rate ($/h)',
                   'Cost status']


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:agreement_profitability')
def agreement_profitability(request):
    """Phase 36.4: P&L per agreement over a range of months (staff only;
    the viewer's customers only)."""
    from ..agreement_pnl import agreement_list
    start, end = _agreement_pnl_window(request)
    rows, totals = agreement_list(start, end, organization=viewer_client_scope(request.user, request.msp_wide_perm))
    if (request.GET.get('format') or '').lower() == 'csv':
        return _csv_response(
            f'agreement-profitability-{start:%Y-%m}-{end:%Y-%m}.csv',
            ['Customer', 'Agreement', *_PNL_CSV_HEADER],
            [_pnl_csv_row(r['client_name'], [r['contract_name']], r) for r in rows],
            totals_row=_pnl_csv_row('TOTAL', [''], totals),
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/agreement_profitability.html', {
        'rows': rows, 'totals': totals, 'start_date': start, 'end_date': end,
        'summary': _pnl_summary(rows, totals),
        'financial_definitions': _financial_definitions(),
        'profitability_label': PROFITABILITY_LABEL,
    })


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:agreement_profitability_detail')
def agreement_profitability_detail(request, pk):
    """Phase 36.4: month-by-month P&L for one agreement. 404 for an
    agreement of a customer outside the viewer's scope."""
    from psa.models import Contract
    from ..agreement_pnl import agreement_months
    qs = Contract.objects.exclude(status='draft').select_related('client_org')
    scope = viewer_client_scope(request.user, request.msp_wide_perm)
    if scope is not None:
        qs = qs.filter(client_org_id__in=scope)
    contract = get_object_or_404(qs, pk=pk)
    start, end = _agreement_pnl_window(request)
    rows, totals = agreement_months(contract, start, end)
    if (request.GET.get('format') or '').lower() == 'csv':
        return _csv_response(
            f'agreement-{contract.pk}-pnl-{start:%Y-%m}-{end:%Y-%m}.csv',
            ['Month', *_PNL_CSV_HEADER],
            [_pnl_csv_row(r['month'].strftime('%Y-%m'), [], r) for r in rows],
            totals_row=_pnl_csv_row('TOTAL', [], totals),
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/agreement_profitability_detail.html', {
        'contract': contract, 'rows': rows, 'totals': totals, 'start_date': start, 'end_date': end,
        'summary': _pnl_summary(rows, totals),
        'financial_definitions': _financial_definitions(),
        'profitability_label': PROFITABILITY_LABEL,
    })


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:agreement_reconciliation_detail')
def agreement_reconciliation_detail(request, pk):
    """
    Phase 36 v3 (v3.17.248): drill-down view that classifies a contract's
    time entries as `covered` (fit within the allowance) vs `overage`
    (past the allowance). Phase 101.4: read from the prepaid-hour ledger
    (psa.billing.reconciliation), the same figures as the summary row. Surfaces who logged
    the overage minutes so account managers know which tech to talk to.

    URL: /reports/agreement-reconciliation/<contract_pk>/
    Tenant ACL: same as the list view — staff sees all, members see
    only their org's contracts.
    """
    from psa.models import Contract
    from decimal import Decimal as D

    qs = Contract.objects.select_related('client_org', 'organization')
    # The agreement list's rule (client scope for MSP staff, memberships otherwise).
    qs = scope_report_qs(request, qs, 'client_org')
    contract = get_object_or_404(qs, pk=pk)

    # Phase 101.4: the prepaid-hour ledger decides (approved postings, in
    # the order hours were used); unapproved time is listed separately and
    # uses nothing. Same source as the summary row.
    from psa.billing.reconciliation import build as _build_reconciliation
    rec = _build_reconciliation(contract)
    rows = rec.rows
    allowance_min = rec.allowance_minutes
    covered_total = rec.covered_minutes
    overage_total = rec.overage_minutes
    cumulative = rec.used_minutes
    overage_by_user = {}
    for r in rows:
        if r['overage_minutes']:
            e = r['entry']
            uname = e.user.username if (e is not None and e.user_id) else 'unknown'
            overage_by_user[uname] = overage_by_user.get(uname, 0) + r['overage_minutes']

    rate = contract.overage_rate if contract.overage_rate else contract.hourly_rate
    overage_cost = float(D(overage_total) / D(60) * (rate or D(0)))

    # Limit render to most-recent 500 rows on the page; full series is
    # available via CSV.
    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = (
            f'attachment; filename="agreement-detail-{contract.pk}.csv"'
        )
        w = csv_safe.writer(resp)
        w.writerow(['Started', 'User', 'Ticket', 'Notes', 'Duration (min)',
                    'Cumulative (min)', 'Covered', 'Overage', 'Classification', 'Status'])
        for r in rows:
            e = r['entry']
            w.writerow([
                e.started_at.isoformat() if e is not None else '',
                e.user.username if e is not None and e.user_id else '',
                e.ticket.ticket_number if e is not None and e.ticket_id else '',
                (e.notes or '')[:200] if e is not None else f'deleted entry #{r["entry_ref"] or ""}',
                r['duration_minutes'],
                r['cumulative_minutes'],
                r['covered_minutes'],
                r['overage_minutes'],
                r['classification'],
                r['status'],
            ])
        for p in rec.pending:
            e = p['entry']
            w.writerow([e.started_at.isoformat(), e.user.username if e.user_id else '',
                        e.ticket.ticket_number if e.ticket_id else '', (e.notes or '')[:200],
                        p['minutes'], '', 0, 0, 'pending', p['reason']])
        return resp

    return render(request, 'reports/agreement_reconciliation_detail.html', {
        'contract': contract,
        'rows': rows[-500:] if len(rows) > 500 else rows,
        'truncated': len(rows) > 500,
        'covered_total': covered_total,
        'overage_total': overage_total,
        'allowance_minutes': allowance_min,
        'cumulative_minutes': cumulative,
        'overage_cost': overage_cost,
        'tracked': rec.tracked,
        'pending': rec.pending,
        'pending_minutes': rec.pending_minutes,
        'overage_by_user': sorted(
            overage_by_user.items(), key=lambda x: -x[1],
        ),
    })
