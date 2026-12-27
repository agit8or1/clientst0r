"""PSA profitability, effective hourly rate, revenue leakage, SLA trends and margin analytics.

reports.views.profitability: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from datetime import timedelta
from ..access import require_msp_wide_perm, viewer_client_scope
from core.json_embed import jsonable
from .common import (
    PROFITABILITY_LABEL, _csv_response, _financial_definitions, _fmt_money, _fmt_pct, _parse_date,
)
from django.utils import timezone


def _margin_csv(r):
    """CSV margin cells: blank margin + a 'Partial — reasons' status when the
    cost is not fully known."""
    if r.get('margin') is None:
        return ['', '', _partial_status(r)]
    return [_fmt_money(r['margin']), _fmt_pct(r['margin_pct']), '']


def _partial_status(r):
    reasons = r.get('partial_reasons') or []
    return ('Partial — ' + '; '.join(reasons)) if reasons else 'incomplete'


def _profitability_context(rows, start_date, end_date, revenue_key='revenue', **extra):
    from ..costing import summarize
    ctx = {
        'rows': rows,
        'start_date': start_date,
        'end_date': end_date,
        'summary': summarize(rows, revenue_key=revenue_key),
        'profitability_label': PROFITABILITY_LABEL,
        'financial_definitions': _financial_definitions(),
        # 'billed': revenue is billed revenue and cost is direct cost;
        # 'attributed': revenue is hours x bill rate and cost is labour only.
        'revenue_basis': 'attributed' if revenue_key == 'attributed_revenue' else 'billed',
    }
    ctx.update(ctx['summary'])
    ctx.update(extra)
    return ctx


def _profitability_window(request):
    """Parse start/end query params → (start_date, end_date)."""
    today = timezone.localdate()
    default_start = today - timedelta(days=30)
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date
    return start_date, end_date


def _totals_margin(summary):
    if summary['total_margin'] is None:
        return ['', '', _partial_status(summary)]
    return [_fmt_money(summary['total_margin']), _fmt_pct(summary['blended_margin_pct']), '']


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_profitability_by_client')
def psa_profitability_by_client(request):
    """
    Per-client profitability report — revenue, cost, margin over a
    user-chosen window. CSV via ?format=csv. Pulls from the canonical
    `reports.queries` layer; costs from `reports.costing` (unknown when a
    technician has no cost rate — never a default).
    """
    from ..queries import profitability_by_client

    start_date, end_date = _profitability_window(request)
    rows = profitability_by_client(start_date, end_date,
                                   organization=viewer_client_scope(request.user, request.msp_wide_perm))
    ctx = _profitability_context(rows, start_date, end_date)

    if (request.GET.get('format') or 'html').lower() == 'csv':
        s = ctx['summary']
        return _csv_response(
            f'profitability-by-client-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Client', 'Hours', 'Billed revenue (excl. tax)', 'Direct cost (known)', 'Margin', 'Margin %', 'Status',
             'Hours without cost rate'],
            [[r['client_name'], f"{r['hours']:.2f}", _fmt_money(r['revenue']),
              _fmt_money(r['cost']), *_margin_csv(r), f"{r['unknown_cost_hours']:.2f}"]
             for r in rows],
            totals_row=['TOTAL', '', _fmt_money(s['total_revenue']), _fmt_money(s['total_cost']),
                        *_totals_margin(s), f"{s['unknown_cost_hours']:.2f}"],
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/psa_profitability_by_client.html', ctx)


# ---------------------------------------------------------------------------
# Phase 3.2 — Profitability by Tech / Contract / Project (PSA)
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_profitability_by_tech')
def psa_profitability_by_tech(request):
    """Per-tech profitability — hours / cost / attributed revenue / margin /
    utilization %. CSV export via ?format=csv."""
    from ..queries import profitability_by_tech

    start_date, end_date = _profitability_window(request)
    rows = profitability_by_tech(start_date, end_date,
                                 organization=viewer_client_scope(request.user, request.msp_wide_perm))
    ctx = _profitability_context(rows, start_date, end_date, revenue_key='attributed_revenue')

    if (request.GET.get('format') or 'html').lower() == 'csv':
        s = ctx['summary']
        return _csv_response(
            f'profitability-by-tech-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Tech', 'Hours', 'Cost (known)', 'Attributed Revenue (known)', 'Margin', 'Margin %',
             'Status', 'Hours without cost rate', 'Billable hours without bill rate',
             'Utilization %'],
            [[r['tech_username'], f"{r['hours']:.2f}", _fmt_money(r['cost']),
              _fmt_money(r['attributed_revenue']), *_margin_csv(r),
              f"{r['unknown_cost_hours']:.2f}", f"{r['unknown_bill_hours']:.2f}",
              _fmt_pct(r['utilization_pct'])] for r in rows],
            totals_row=['TOTAL', '', _fmt_money(s['total_cost']), _fmt_money(s['total_revenue']),
                        *_totals_margin(s), f"{s['unknown_cost_hours']:.2f}",
                        f"{s['unknown_bill_hours']:.2f}", ''],
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/psa_profitability_by_tech.html', ctx)


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_profitability_by_contract')
def psa_profitability_by_contract(request):
    """Per-contract profitability."""
    from ..queries import profitability_by_contract

    start_date, end_date = _profitability_window(request)
    rows = profitability_by_contract(start_date, end_date,
                                     organization=viewer_client_scope(request.user, request.msp_wide_perm))
    ctx = _profitability_context(rows, start_date, end_date)

    if (request.GET.get('format') or 'html').lower() == 'csv':
        s = ctx['summary']
        return _csv_response(
            f'profitability-by-contract-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Contract', 'Client', 'Hours', 'Billed revenue (excl. tax)', 'Direct cost (known)', 'Margin', 'Margin %',
             'Status', 'Hours without cost rate'],
            [[r['contract_name'], r['client_name'], f"{r['hours']:.2f}",
              _fmt_money(r['revenue']), _fmt_money(r['cost']), *_margin_csv(r),
              f"{r['unknown_cost_hours']:.2f}"] for r in rows],
            totals_row=['TOTAL', '', '', _fmt_money(s['total_revenue']), _fmt_money(s['total_cost']),
                        *_totals_margin(s), f"{s['unknown_cost_hours']:.2f}"],
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/psa_profitability_by_contract.html', ctx)


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_profitability_by_project')
def psa_profitability_by_project(request):
    """Per-project profitability."""
    from ..queries import profitability_by_project

    start_date, end_date = _profitability_window(request)
    rows = profitability_by_project(start_date, end_date,
                                    organization=viewer_client_scope(request.user, request.msp_wide_perm))
    ctx = _profitability_context(rows, start_date, end_date)

    if (request.GET.get('format') or 'html').lower() == 'csv':
        s = ctx['summary']
        return _csv_response(
            f'profitability-by-project-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Project', 'Client', 'Hours', 'Billed revenue (excl. tax)', 'Direct cost (known)', 'Margin', 'Margin %',
             'Status', 'Hours without cost rate'],
            [[r['project_name'], r['client_name'], f"{r['hours']:.2f}",
              _fmt_money(r['revenue']), _fmt_money(r['cost']), *_margin_csv(r),
              f"{r['unknown_cost_hours']:.2f}"] for r in rows],
            totals_row=['TOTAL', '', '', _fmt_money(s['total_revenue']), _fmt_money(s['total_cost']),
                        *_totals_margin(s), f"{s['unknown_cost_hours']:.2f}"],
            label=PROFITABILITY_LABEL,
        )
    return render(request, 'reports/psa_profitability_by_project.html', ctx)


# ---------------------------------------------------------------------------
# Phase 3.3 — Effective hourly rate + Revenue leakage (PSA)
# ---------------------------------------------------------------------------

def _median(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return float(s[mid])
    return float((s[mid - 1] + s[mid]) / 2.0)


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_effective_hourly_rate')
def psa_effective_hourly_rate(request):
    """
    Effective hourly rate report — `revenue ÷ billable_hours` per client
    (default tab) or per tech. Two tabs share the same date-range picker.
    CSV export per tab via `?format=csv&tab=client|tech`.
    """
    from ..queries import (
        effective_hourly_rate_by_client,
        effective_hourly_rate_by_tech,
    )

    today = timezone.localdate()
    default_start = today - timedelta(days=30)
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    tab = (request.GET.get('tab') or 'client').lower()
    if tab not in ('client', 'tech'):
        tab = 'client'

    scope = viewer_client_scope(request.user, request.msp_wide_perm)
    client_rows = effective_hourly_rate_by_client(start_date, end_date, organization=scope)
    tech_rows = effective_hourly_rate_by_tech(start_date, end_date, organization=scope)

    # Summary stats are computed on the active tab's rates (excluding
    # zero-rates from rows with no billable hours so they don't drag
    # avg/median to zero).
    active_rows = client_rows if tab == 'client' else tech_rows
    rate_vals = [r['effective_rate'] for r in active_rows
                 if r['effective_rate'] is not None and r['effective_rate'] > 0]
    from ..costing import summarize
    tech_summary = summarize(tech_rows, revenue_key='attributed_revenue')
    avg_rate = round(sum(rate_vals) / len(rate_vals), 2) if rate_vals else 0.0
    highest = max(rate_vals) if rate_vals else 0.0
    lowest = min(rate_vals) if rate_vals else 0.0
    median = round(_median(rate_vals), 2)

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        if tab == 'tech':
            return _csv_response(
                f'effective-rate-by-tech-{start_date.isoformat()}-{end_date.isoformat()}.csv',
                ['Tech', 'Billable Hours', 'Attributed Revenue',
                 'Effective Rate ($/hr)', 'Cost Rate ($/hr)', 'Realization %'],
                [[
                    r['tech_username'],
                    f"{r['billable_hours']:.2f}",
                    f"{r['attributed_revenue']:.2f}",
                    _fmt_money(r['effective_rate']),
                    _fmt_money(r['cost_rate']),
                    _fmt_pct(r['realization_pct']),
                ] for r in tech_rows],
                label=PROFITABILITY_LABEL,
            )
        return _csv_response(
            f'effective-rate-by-client-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Client', 'Billed Revenue (excl. tax)', 'Billable Hours', 'Non-billable Hours',
             'Effective Rate ($/hr)', 'Utilization Ratio'],
            [[
                r['client_name'],
                f"{r['revenue']:.2f}",
                f"{r['billable_hours']:.2f}",
                f"{r['nonbillable_hours']:.2f}",
                f"{r['effective_rate']:.2f}",
                f"{r['utilization_ratio']:.3f}",
            ] for r in client_rows],
        )

    return render(request, 'reports/psa_effective_hourly_rate.html', {
        'tab': tab,
        'client_rows': client_rows,
        'tech_rows': tech_rows,
        'summary': tech_summary,
        'profitability_label': PROFITABILITY_LABEL,
        'financial_definitions': _financial_definitions(),
        'revenue_basis': 'attributed' if tab == 'tech' else 'billed',
        'start_date': start_date,
        'end_date': end_date,
        'avg_rate': avg_rate,
        'highest': highest,
        'lowest': lowest,
        'median': median,
    })


@login_required
@require_msp_wide_perm('reports_view_financial')
@audited_export('report_export:psa_revenue_leakage')
def psa_revenue_leakage(request):
    """
    Revenue leakage report — three categories of "money you should have
    collected but didn't" on one page. Stale-days input + CSV export
    that combines all three sections with a section column.
    """
    from ..queries import revenue_leakage

    today = timezone.localdate()
    default_start = today - timedelta(days=180)
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    try:
        stale_days = max(1, int(request.GET.get('stale_days') or 30))
    except (TypeError, ValueError):
        stale_days = 30

    data = revenue_leakage(start_date, end_date, stale_days=stale_days,
                          organization=viewer_client_scope(request.user, request.msp_wide_perm))

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = (
            f'attachment; filename="revenue-leakage-'
            f'{start_date.isoformat()}-{end_date.isoformat()}.csv"'
        )
        writer = csv_safe.writer(response)
        writer.writerow([
            'Section', 'Client', 'Detail', 'Quantity', 'Amount',
        ])
        for r in data['stale_unbilled']:
            writer.writerow([
                'Stale Unbilled', r['client_name'],
                f"oldest {r['oldest_at']}, {r['entry_count']} entries",
                f"{r['hours_at_risk']:.2f} h",
                f"{r['amount_at_risk']:.2f}",
            ])
        for r in data['expired_blocks']:
            writer.writerow([
                'Expired Block', r['client_name'], r['contract_name'],
                f"{r['unused_hours']:.2f} h unused",
                _fmt_money(r['unused_value']) or 'unknown (no hourly rate)',
            ])
        for r in data['stuck_drafts']:
            writer.writerow([
                'Stuck Draft', r['client_name'], r['invoice_number'],
                f"{r['days_stuck']} days stuck",
                f"{r['amount']:.2f}",
            ])
        for r in data['unbilled_usage']:   # 92.3
            writer.writerow([
                'Counted Usage Not Billed', r['client_name'], f"{r['meter']} from {r['period_start']}",
                f"{r['units']:g} {r['unit']}", f"{r['amount']:.2f}",
            ])
        writer.writerow([
            'TOTAL', '', '', '',
            f"{data['totals']['grand_total']:.2f}",
        ])
        # Phase 36.6: unbilled time of any age, by age, technician and month.
        for b in data['aging']:
            writer.writerow(['Unbilled aging', '', b['label'],
                             f"{b['hours']:.2f} h ({b['entries']} entries)", f"{b['amount']:.2f}"])
        for t in data['by_technician']:
            writer.writerow(['Unbilled by technician', '', t['tech_name'],
                             f"{t['hours']:.2f} h ({t['entries']} entries)", f"{t['amount']:.2f}"])
        for r in data['trend']['rows']:
            for cell in r['cells']:
                writer.writerow(['Unbilled trend', r['client_name'], cell['month'].strftime('%Y-%m'),
                                 f"{cell['hours']:.2f} h", f"{cell['amount']:.2f}"])
        return response

    return render(request, 'reports/psa_revenue_leakage.html', {
        'data': data,
        'start_date': start_date,
        'end_date': end_date,
        'stale_days': stale_days,
    })


# ---------------------------------------------------------------------------
# Phase 3.4 — SLA trends + Margin analytics by service line
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('reports_view_sla')
@audited_export('report_export:psa_sla_trends')
def psa_sla_trends(request):
    """
    SLA breach trend report — per-priority response + resolution breach %
    over a bucketed window (day / week / month). Side panel lists the
    top-N clients by ticket volume with their breach %.
    CSV via ?format=csv&tab=summary|by_client.
    """
    from ..queries import sla_trend_by_priority, sla_trend_by_client

    today = timezone.localdate()
    default_start = today - timedelta(days=89)  # last 90 days inclusive
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    bucket = (request.GET.get('bucket') or 'week').lower()
    if bucket not in ('day', 'week', 'month'):
        bucket = 'week'

    # Only the customers in the viewer's client scope, as the other reports.
    scope = viewer_client_scope(request.user, request.msp_wide_perm)
    trend = sla_trend_by_priority(start_date, end_date, organization=scope, bucket=bucket)
    top_clients = sla_trend_by_client(start_date, end_date, organization=scope, top_n=10)

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        tab = (request.GET.get('tab') or 'summary').lower()
        if tab == 'by_client':
            return _csv_response(
                f'sla-trend-by-client-{start_date.isoformat()}-{end_date.isoformat()}.csv',
                ['Client', 'Tickets', 'Response Breaches', 'Resolution Breaches',
                 'Response %', 'Resolution %'],
                [[
                    r['client_name'], r['tickets'],
                    r['response_breaches'], r['resolution_breaches'],
                    f"{r['response_pct']:.1f}", f"{r['resolution_pct']:.1f}",
                ] for r in top_clients],
            )
        # Default: per-priority summary
        return _csv_response(
            f'sla-trend-summary-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Priority', 'Tickets', 'Response Breaches', 'Resolution Breaches',
             'Response %', 'Resolution %'],
            [[
                p,
                trend['totals_by_priority'][p]['tickets'],
                trend['totals_by_priority'][p]['response_breaches'],
                trend['totals_by_priority'][p]['resolution_breaches'],
                f"{trend['totals_by_priority'][p]['response_pct']:.1f}",
                f"{trend['totals_by_priority'][p]['resolution_pct']:.1f}",
            ] for p in trend['priorities']],
        )

    # Pre-encode chart payloads as JSON for safe embedding in <script>.
    response_chart = {
        'labels': trend['buckets'],
        'series': [
            {
                'name': p,
                'data': [row['response_pct'] for row in trend['series'][p]],
            }
            for p in trend['priorities']
        ],
    }
    resolution_chart = {
        'labels': trend['buckets'],
        'series': [
            {
                'name': p,
                'data': [row['resolution_pct'] for row in trend['series'][p]],
            }
            for p in trend['priorities']
        ],
    }


    # Build a totals list ordered by the priorities list for the template.
    totals_rows = [
        {
            'priority': p,
            **trend['totals_by_priority'][p],
        }
        for p in trend['priorities']
    ]

    return render(request, 'reports/psa_sla_trends.html', {
        'start_date': start_date,
        'end_date': end_date,
        'bucket': bucket,
        'priorities': trend['priorities'],
        'totals_rows': totals_rows,
        'top_clients': top_clients,
        'response_chart': jsonable(response_chart),
        'resolution_chart': jsonable(resolution_chart),
        'has_buckets': bool(trend['buckets']),
    })


@login_required
@require_msp_wide_perm('view_profitability')
@audited_export('report_export:psa_margin_analytics')
def psa_margin_analytics(request):
    """
    Margin grouped by service-line dimension — ticket_type / closure_category
    / queue. Bar chart + sortable table + CSV export.
    """
    from ..queries import margin_analytics_by_service_line

    today = timezone.localdate()
    default_start = today - timedelta(days=30)
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    dimension = (request.GET.get('dimension') or 'ticket_type').lower()
    if dimension not in ('ticket_type', 'closure_category', 'queue'):
        dimension = 'ticket_type'

    rows = margin_analytics_by_service_line(start_date, end_date,
                                            organization=viewer_client_scope(request.user, request.msp_wide_perm),
                                            dimension=dimension)

    from ..costing import summarize
    summary = summarize(rows)

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        return _csv_response(
            f'margin-analytics-{dimension}-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            [dimension.replace('_', ' ').title(), 'Tickets', 'Hours',
             'Attributed labour revenue (known)', 'Labour cost (known)', 'Margin', 'Margin %', 'Status',
             'Hours without cost rate', 'Billable hours without bill rate'],
            [[
                r['label'], r['tickets'], f"{r['hours']:.2f}",
                _fmt_money(r['revenue']), _fmt_money(r['cost']), *_margin_csv(r),
                f"{r['unknown_cost_hours']:.2f}", f"{r['unknown_bill_hours']:.2f}",
            ] for r in rows],
            totals_row=[
                'TOTAL', '', '',
                _fmt_money(summary['total_revenue']), _fmt_money(summary['total_cost']),
                *_totals_margin(summary), f"{summary['unknown_cost_hours']:.2f}",
                f"{summary['unknown_bill_hours']:.2f}",
            ],
            label=PROFITABILITY_LABEL,
        )

    chart_payload = {
        'labels': [r['label'] for r in rows],
        'series': [
            {'name': 'Attributed labour revenue', 'data': [r['revenue'] for r in rows]},
            {'name': 'Labour cost', 'data': [r['cost'] for r in rows]},
        ],
    }

    dimension_choices = [
        ('ticket_type', 'Ticket Type'),
        ('closure_category', 'Closure Category'),
        ('queue', 'Queue'),
    ]

    return render(request, 'reports/psa_margin_analytics.html', {
        'rows': rows,
        'start_date': start_date,
        'end_date': end_date,
        'dimension': dimension,
        'dimension_choices': dimension_choices,
        'chart_payload': jsonable(chart_payload),
        'summary': summary,
        'profitability_label': PROFITABILITY_LABEL,
        'financial_definitions': _financial_definitions(),
        'revenue_basis': 'attributed',
        **summary,
    })
