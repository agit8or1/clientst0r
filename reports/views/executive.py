"""Executive scorecard, client health, CRM sales funnel and security alert MTTA reports.

reports.views.executive: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.utils import timezone
from datetime import date, timedelta
from ..access import require_msp_wide_perm, has_msp_wide_perm, viewer_client_scope
from core.json_embed import jsonable
from .common import PROFITABILITY_LABEL, _csv_response, _parse_date


@login_required
@require_msp_wide_perm('reports_view_financial')
def exec_scorecard(request):
    """Rolling 30d executive scorecard for the owner.

    Single-page MSP KPI summary — hero cards + trend chart + top-clients
    / top-techs tables + service-line margin pie. Print-friendly.
    """
    from datetime import timedelta as _td
    from psa.models import Ticket
    from ..queries import (
        revenue_by_client, hours_minutes_by_client, hours_minutes_by_tech,
        sla_trend_by_priority, margin_analytics_by_service_line,
    )

    today = timezone.localdate()
    start_30 = today - _td(days=29)
    prior_start = today - _td(days=59)
    prior_end = start_30 - _td(days=1)

    # --- Hero KPIs ----------------------------------------------------------
    # Only the customers this viewer's client scope reaches.
    scope = viewer_client_scope(request.user, request.msp_wide_perm)
    rev_30 = sum(r['invoiced'] for r in revenue_by_client(start_30, today, scope))
    rev_prior = sum(r['invoiced'] for r in revenue_by_client(prior_start, prior_end, scope))
    rev_trend_pct = ((rev_30 - rev_prior) / rev_prior * 100) if rev_prior else 0.0

    hrs_rows = hours_minutes_by_client(start_30, today, scope)
    total_billable_min = sum(r['billable_minutes'] for r in hrs_rows)
    total_billable_hrs = total_billable_min / 60.0
    realized_rate = (rev_30 / total_billable_hrs) if total_billable_hrs else 0.0

    def _in_scope(qs):
        # The viewer's client scope (None = every customer), as above.
        return qs if scope is None else qs.filter(organization_id__in=scope)

    open_tickets = _in_scope(Ticket.objects.filter(status__is_terminal=False)).count()

    # SLA breach %
    sla = sla_trend_by_priority(start_30, today, scope, bucket='month')
    total_tix = sum(t['tickets'] for t in sla['totals_by_priority'].values())
    total_breach = sum(t['resolution_breaches']
                       for t in sla['totals_by_priority'].values())
    sla_breach_pct = (total_breach / total_tix * 100) if total_tix else 0.0

    # MTTR — avg close time over 30d
    closed = _in_scope(Ticket.objects.filter(
        closed_at__gte=timezone.now() - timedelta(days=30),
        status__is_terminal=True,
    )).exclude(closed_at__isnull=True)
    mttr_secs = 0
    cnt = 0
    for t in closed.order_by():  # unordered: the order is unused (153.87)
        mttr_secs += (t.closed_at - t.created_at).total_seconds()
        cnt += 1
    mttr_hours = (mttr_secs / cnt / 3600) if cnt else 0.0

    active_clients = (
        _in_scope(Ticket.objects)
        .filter(created_at__date__gte=start_30)
        .values('organization').distinct().count()
    )

    # Tech utilization: billable ÷ available hours (shifts / working hours /
    # billable target). Techs with none of those are not guessed at.
    from ..queries import utilization_summary, msp_metrics
    util = utilization_summary(start_30, today, scope)
    metrics = msp_metrics(today, organization=scope, window_days=30)

    kpis = [
        {'label': 'Billed revenue (30d)', 'value': f'${rev_30:,.0f}',
         'trend_pct': round(rev_trend_pct, 1), 'icon': 'fa-dollar-sign'},
        {'label': 'Billable Hours', 'value': f'{total_billable_hrs:,.0f}h',
         'trend_pct': None, 'icon': 'fa-clock'},
        {'label': 'Realized Rate', 'value': f'${realized_rate:,.0f}/hr',
         'trend_pct': None, 'icon': 'fa-tachometer-alt'},
        {'label': 'Open Tickets', 'value': str(open_tickets),
         'trend_pct': None, 'icon': 'fa-ticket'},
        {'label': 'SLA Breach %', 'value': f'{sla_breach_pct:.1f}%',
         'trend_pct': None, 'icon': 'fa-triangle-exclamation'},
        {'label': 'Avg MTTR', 'value': f'{mttr_hours:.1f}h',
         'trend_pct': None, 'icon': 'fa-stopwatch'},
        {'label': 'Active Clients', 'value': str(active_clients),
         'trend_pct': None, 'icon': 'fa-building'},
        {'label': 'Tech Utilization',
         'value': (f"{util['utilization_pct']:.0f}%" if util['utilization_pct'] is not None
                   else 'Unknown'),
         'trend_pct': None, 'icon': 'fa-users-gear',
         'incomplete': not util['is_complete'],
         'note': (f"{util['techs_without_basis']} tech(s) without shifts, working hours or a target"
                  if util['techs_without_basis'] else '')},
        {'label': 'MRR', 'value': f"${metrics['recurring']['mrr']:,.0f}",
         'trend_pct': metrics['mrr_trend']['mom_growth_pct'], 'icon': 'fa-rotate',
         'incomplete': not metrics['mrr_trend']['is_complete'], 'note': ''},
        {'label': 'ARR', 'value': f"${metrics['recurring']['arr']:,.0f}",
         'trend_pct': None, 'icon': 'fa-calendar-check', 'incomplete': False, 'note': ''},
        {'label': 'Churned MRR (30d)', 'value': f"${metrics['churn']['churned_mrr']:,.0f}",
         'trend_pct': None, 'icon': 'fa-user-minus',
         'incomplete': not metrics['churn']['is_complete'],
         'note': f"{metrics['churn']['churned_count']} contract(s) ended without renewal"},
        {'label': 'Unbilled Time (30d)', 'value': f"${metrics['unbilled']['amount']:,.0f}",
         'trend_pct': None, 'icon': 'fa-faucet-drip',
         'incomplete': not metrics['unbilled']['is_complete'],
         'note': (f"+ {metrics['unbilled']['hours_without_rate']:.1f} h without a bill rate"
                  if metrics['unbilled']['entries_without_rate'] else
                  f"{metrics['unbilled']['hours']:.1f} h")},
        {'label': 'Expiring ≤ 90d', 'value': str(metrics['expiring']['windows'][90]['count']),
         'trend_pct': None, 'icon': 'fa-hourglass-half', 'incomplete': False,
         'note': (f"30d: {metrics['expiring']['windows'][30]['count']} · "
                  f"60d: {metrics['expiring']['windows'][60]['count']}")},
    ]

    # Top 5 clients by revenue
    top_clients = sorted(
        revenue_by_client(start_30, today, scope),
        key=lambda r: r['invoiced'], reverse=True,
    )[:5]
    # Top 5 techs by billable hours
    top_techs = sorted(
        hours_minutes_by_tech(start_30, today, scope),
        key=lambda r: r['billable_minutes'], reverse=True,
    )[:5]
    for r in top_techs:
        r['billable_hours'] = round(r['billable_minutes'] / 60.0, 1)

    # Margin by service line — top 5 + Other. Only for viewers who may see
    # margins, and only service lines whose margin is fully known: a pie
    # slice built on a partial cost would overstate the margin.
    pie_data = []
    margin_incomplete = 0
    can_see_margin = has_msp_wide_perm(request.user, 'view_profitability')
    if can_see_margin:
        margin_rows = margin_analytics_by_service_line(
            start_30, today, organization=scope, dimension='ticket_type'
        )
        known = [r for r in margin_rows if r['margin'] is not None]
        margin_incomplete = len(margin_rows) - len(known)
        for r in known[:5]:
            pie_data.append({'label': r['label'], 'value': r['margin']})
        if len(known) > 5:
            pie_data.append({'label': 'Other', 'value': sum(r['margin'] for r in known[5:])})

    # 30d daily revenue + ticket counts for the dual-line chart
    days = [start_30 + timedelta(days=i) for i in range(30)]
    rev_by_day = {d: 0.0 for d in days}
    from ..financials import invoice_revenue, issued_invoices
    for inv in issued_invoices(start_30, today, scope):   # billed revenue, as the KPI above
        if inv.invoice_date in rev_by_day:
            rev_by_day[inv.invoice_date] += float(invoice_revenue(inv))
    tix_by_day = {d: 0 for d in days}
    # Creation times only, unordered (153.87): the full rows in created_at order
    # walked the created_at index and built every ticket just to count it.
    for created in _in_scope(Ticket.objects).filter(
        created_at__date__gte=start_30, created_at__date__lte=today,
    ).order_by().values_list('created_at', flat=True):
        d = timezone.localtime(created).date()
        if d in tix_by_day:
            tix_by_day[d] += 1

    chart = {
        'labels': [d.strftime('%m/%d') for d in days],
        'revenue': [round(rev_by_day[d], 2) for d in days],
        'tickets': [tix_by_day[d] for d in days],
    }

    return render(request, 'reports/exec_scorecard.html', {
        'kpis': kpis,
        'top_clients': top_clients,
        'top_techs': top_techs,
        'pie_data': pie_data,
        'pie_payload': jsonable(pie_data),
        'can_see_margin': can_see_margin,
        'margin_incomplete': margin_incomplete,
        'metrics': metrics,
        'profitability_label': PROFITABILITY_LABEL,
        'chart': chart,
        'chart_payload': jsonable(chart),
        'as_of': timezone.now(),
        'window_start': start_30,
        'window_end': today,
    })


# ---------------------------------------------------------------------------
# Phase 3.6 wave B — Client-health score report (v3.17.147)
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('reports_view_financial')
@audited_export('report_export:psa_client_health')
def psa_client_health(request):
    """Composite client-health score report. CSV via ?format=csv."""
    from ..queries import client_health_scores_all
    rows = client_health_scores_all(
        organization_filter=viewer_client_scope(request.user, request.msp_wide_perm))
    summary = {
        'healthy': sum(1 for r in rows if r['category'] == 'healthy'),
        'at_risk': sum(1 for r in rows if r['category'] == 'at_risk'),
        'trouble': sum(1 for r in rows if r['category'] == 'trouble'),
        'total': len(rows),
    }
    if (request.GET.get('format') or '').lower() == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="client_health.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Client', 'Score', 'Category',
                    'SLA', 'Velocity', 'Aging', 'Engagement', 'NPS',
                    'Tickets 30d', 'Over 60d ($)'])
        for r in rows:
            c = r['components']
            m = r['metrics']
            w.writerow([
                r['client_name'], r['score'], r['category'],
                c['sla'], c['velocity'], c['aging'], c['engagement'], c['nps'],
                m['total_tickets_30d'], m['over_60_days'],
            ])
        return resp
    return render(request, 'reports/psa_client_health.html', {
        'rows': rows, 'summary': summary,
    })


# ---------------------------------------------------------------------------
# Phase 5.2 — CRM sales funnel report
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('crm_view_forecast')
def crm_sales_funnel(request):
    """
    Visual funnel from Leads → Qualified → Opportunities → Proposal → Closed
    Won, with stage-to-stage conversion rates. Date-range selector via
    ?days=7|30|90|YTD; defaults to 30.
    """
    from ..queries import sales_funnel
    today = timezone.localdate()
    days_raw = (request.GET.get('days') or '30').strip()
    if days_raw.upper() == 'YTD':
        days_label = 'YTD'
        start = date(today.year, 1, 1)
        days = (today - start).days + 1
    else:
        try:
            days = max(1, int(days_raw))
        except (TypeError, ValueError):
            days = 30
        days_label = str(days)
        start = today - timedelta(days=days - 1)
    funnel = sales_funnel(start, today, organization=viewer_client_scope(request.user, request.msp_wide_perm))
    return render(request, 'reports/crm_sales_funnel.html', {
        'funnel': funnel,
        'days': days,
        'days_label': days_label,
        'start': start,
        'end': today,
    })


# ---------------------------------------------------------------------------
# Phase 9.4 — Security alert MTTA report
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('reports_view_sla')
@audited_export('report_export:security_alert_mtta_report')
def security_alert_mtta_report(request):
    """
    Mean Time To Acknowledge for security alerts in a date window,
    bucketed per (client × vendor). CSV via ?format=csv.
    """
    from ..queries import security_alert_mtta

    today = timezone.localdate()
    default_start = today - timedelta(days=29)
    start_date = _parse_date(request.GET.get('start'), default_start)
    end_date = _parse_date(request.GET.get('end'), today)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    rows = security_alert_mtta(start_date, end_date,
                               organization=viewer_client_scope(request.user, request.msp_wide_perm))

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        return _csv_response(
            f'security-alert-mtta-{start_date.isoformat()}-{end_date.isoformat()}.csv',
            ['Client', 'Vendor', 'Count', 'Avg MTTA (min)', 'Unacked'],
            [[
                r['client_name'], r['vendor'], r['count'],
                f"{r['avg_mtta_minutes']:.1f}" if r['avg_mtta_minutes'] is not None else '—',
                r['unack_count'],
            ] for r in rows],
        )

    return render(request, 'reports/security_alert_mtta.html', {
        'rows': rows,
        'start_date': start_date,
        'end_date': end_date,
    })
