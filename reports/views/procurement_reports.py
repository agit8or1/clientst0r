"""Procurement summary and forecasting, vendor cost history, asset lifecycle and hardware margin reports.

reports.views.procurement_reports: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from ..access import require_msp_wide_perm, scope_report_qs
from django.utils import timezone


@login_required
@require_msp_wide_perm('procurement_view', legacy='staff')
@audited_export('report_export:procurement_summary')
def procurement_summary(request):
    """
    Phase 13 v3 (v3.17.258): procurement summary report. Aggregates
    PurchaseOrder data already in the system into per-vendor totals
    + a 12-month spend trend chart.

    Tenant ACL: superuser/staff sees all; org members are excluded
    (procurement is an MSP-internal ops view, not a client report).
    """
    from psa.models import PurchaseOrder
    from datetime import timedelta as _td
    from django.db.models import Count, Sum
    from collections import defaultdict

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Procurement reports are staff-only')

    # Last 12 months of PO data, status not draft/cancelled (so totals
    # reflect committed spend, not work-in-progress).
    cutoff = timezone.localdate() - _td(days=365)
    qs = (PurchaseOrder.objects
          .filter(created_at__date__gte=cutoff)
          .exclude(status__in=['draft', 'cancelled', 'void'])
          .select_related('vendor'))
    qs = scope_report_qs(request, qs, 'client_org', owner_field='organization')  # 117.4

    # Per-vendor aggregates
    by_vendor = (qs.values('vendor_name')
                   .annotate(
                       po_count=Count('id'),
                       total_spend=Sum('total'),
                   )
                   .order_by('-total_spend'))

    # Per-month trend
    monthly = defaultdict(float)
    for po in qs.values('created_at', 'total'):
        key = po['created_at'].strftime('%Y-%m')
        monthly[key] += float(po['total'] or 0)
    monthly_rows = sorted(monthly.items())

    summary = {
        'po_count': qs.count(),
        'total_spend': float(qs.aggregate(s=Sum('total'))['s'] or 0),
        'vendor_count': len({v['vendor_name'] for v in by_vendor}),
        'window_days': 365,
    }

    fmt = (request.GET.get('format') or '').lower()
    if fmt == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="procurement-summary.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Vendor', 'PO count', 'Total spend'])
        for v in by_vendor:
            w.writerow([v['vendor_name'], v['po_count'],
                        float(v['total_spend'] or 0)])
        return resp
    if fmt == 'pdf':
        # v3.17.326 — Phase 19 v8 PDF export.
        from ..pdf_export import render_pdf
        kpis = [
            {'label': 'PO COUNT', 'value': str(summary['po_count'])},
            {'label': 'TOTAL SPEND', 'value': f"${summary['total_spend']:,.2f}"},
            {'label': 'VENDORS', 'value': str(summary['vendor_count'])},
            {'label': 'WINDOW', 'value': f"{summary['window_days']}d"},
        ]
        tables = [
            {'heading': 'By vendor',
             'header_row': ['Vendor', 'PO count', 'Total spend'],
             'body_rows': [[v['vendor_name'], str(v['po_count']),
                            f"${float(v['total_spend'] or 0):,.2f}"]
                           for v in by_vendor],
             'align_right_cols': [1, 2]},
            {'heading': 'Monthly spend trend',
             'header_row': ['Month', 'Spend'],
             'body_rows': [[m, f"${a:,.2f}"] for m, a in monthly_rows],
             'align_right_cols': [1]},
        ]
        return render_pdf(
            title='Procurement Summary',
            subtitle='Last 365 days of committed POs (draft/cancelled/void excluded).',
            kpis=kpis, tables=tables,
            filename='procurement-summary.pdf')

    return render(request, 'reports/procurement_summary.html', {
        'by_vendor': by_vendor,
        'monthly_rows': monthly_rows,
        'summary': summary,
    })


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:vendor_cost_history')
def vendor_cost_history(request):
    """
    Phase 13 v5 (v3.17.262): vendor cost history. Aggregates
    PurchaseOrderLineItem rows per (vendor_name, sku, description) over
    the last 730 days so a buyer can see price-at-time-of-PO drift —
    "this Cisco SFP cost $40 in March, $52 in October."

    Tenant ACL: staff/superuser only — same gate as procurement_summary.
    Optional ?vendor= filter narrows to one vendor; ?format=csv exports.
    """
    from psa.models import PurchaseOrderLineItem
    from datetime import timedelta as _td
    from collections import defaultdict

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Procurement reports are staff-only')

    cutoff = timezone.localdate() - _td(days=730)
    qs = (PurchaseOrderLineItem.objects
          .filter(po__created_at__date__gte=cutoff)
          .exclude(po__status__in=['draft', 'cancelled', 'void'])
          .select_related('po'))
    qs = scope_report_qs(request, qs, 'po__client_org', owner_field='po__organization')  # 117.4

    vendor_filter = (request.GET.get('vendor') or '').strip()
    if vendor_filter:
        qs = qs.filter(po__vendor_name__iexact=vendor_filter)

    # Per (vendor_name, sku-or-desc) aggregates. Use sku when present,
    # else fall back to description so cross-PO matching still works
    # for vendors that don't supply SKUs.
    grouped = defaultdict(lambda: {
        'po_count': 0,
        'total_qty': 0.0,
        'min_price': None,
        'max_price': None,
        'sum_amount': 0.0,
        'last_price': None,
        'last_seen': None,
        'samples': 0,
    })
    for li in qs.values(
        'po__vendor_name', 'po__created_at',
        'sku', 'description', 'unit_price', 'quantity',
    ):
        vendor = li['po__vendor_name'] or '—'
        sku = li['sku'] or ''
        desc = li['description'] or ''
        key = (vendor, sku, desc)
        b = grouped[key]
        price = float(li['unit_price'] or 0)
        qty = float(li['quantity'] or 0)
        b['po_count'] += 1
        b['samples'] += 1
        b['total_qty'] += qty
        b['sum_amount'] += price * qty
        b['min_price'] = price if b['min_price'] is None else min(b['min_price'], price)
        b['max_price'] = price if b['max_price'] is None else max(b['max_price'], price)
        seen = li['po__created_at']
        if b['last_seen'] is None or seen > b['last_seen']:
            b['last_seen'] = seen
            b['last_price'] = price

    # Flatten + sort by total_amount desc.
    rows = []
    for (vendor, sku, desc), b in grouped.items():
        avg_price = (b['sum_amount'] / b['total_qty']) if b['total_qty'] else 0.0
        spread = ((b['max_price'] or 0) - (b['min_price'] or 0))
        rows.append({
            'vendor': vendor, 'sku': sku, 'description': desc,
            'po_count': b['po_count'],
            'total_qty': b['total_qty'],
            'min_price': b['min_price'] or 0,
            'max_price': b['max_price'] or 0,
            'avg_price': avg_price,
            'last_price': b['last_price'] or 0,
            'last_seen': b['last_seen'],
            'spread': spread,
        })
    rows.sort(key=lambda r: -float(r['po_count']))

    vendors = sorted({(li.get('po__vendor_name') or '') for li
                      in qs.values('po__vendor_name').distinct()
                      if li.get('po__vendor_name')})

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="vendor-cost-history.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Vendor', 'SKU', 'Description', 'PO count', 'Total qty',
                    'Min price', 'Max price', 'Avg price', 'Last price', 'Last seen'])
        for r in rows:
            w.writerow([
                r['vendor'], r['sku'], r['description'],
                r['po_count'], r['total_qty'],
                r['min_price'], r['max_price'], r['avg_price'],
                r['last_price'],
                r['last_seen'].isoformat() if r['last_seen'] else '',
            ])
        return resp

    return render(request, 'reports/vendor_cost_history.html', {
        'rows': rows,
        'vendor_filter': vendor_filter,
        'vendors': vendors,
        'window_days': 730,
        'total_lines': qs.count(),
    })


@login_required
@audited_export('report_export:asset_lifecycle_report')
def asset_lifecycle_report(request):
    """
    Phase 13 v6 (v3.17.263): asset lifecycle scoring. Computes a
    composite 0-100 replacement-priority score per asset (age × warranty
    × firmware) and lists top-scoring rows so a buyer can see what to
    refresh first.

    Tenant-scoped — `Asset.objects.for_organization(org)` for the active
    org; superuser/staff in global view sees everything.
    """
    from assets.models import Asset
    from core.middleware import get_request_organization

    try:
        threshold = min(10000, max(0, int(request.GET.get('threshold') or 50)))
    except (TypeError, ValueError):
        threshold = 50

    org = get_request_organization(request)
    if org is None:
        if request.user.is_superuser or getattr(request, 'is_staff_user', False):
            qs = Asset.objects.all()
        else:
            from django.http import Http404
            raise Http404('Pick an organization')
    else:
        qs = Asset.objects.for_organization(org)
    # Asset names are listed: same assets_view rule as /assets/.
    from accounts.permission_utils import filter_by_org_perm
    qs = filter_by_org_perm(qs, request.user, 'assets_view')

    # Limit candidate set to assets that COULD plausibly score — must
    # have at least one of purchase_date / warranty_expiry / firmware
    # mismatch. Skips fresh imports with empty lifecycle data.
    from django.db.models import Q
    qs = qs.filter(
        Q(purchase_date__isnull=False)
        | Q(warranty_expiry__isnull=False)
        | (Q(firmware_version__gt='') & Q(firmware_latest__gt=''))
    ).select_related('organization')[:5000]

    rows = []
    for a in qs:
        score = a.lifecycle_score()
        if score['total'] < threshold:
            continue
        rows.append({
            'asset': a,
            'score': score,
            'org_name': a.organization.name if a.organization else '',
        })
    rows.sort(key=lambda r: -r['score']['total'])

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="asset-lifecycle.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Asset', 'Type', 'Org', 'Total', 'Age', 'Warranty', 'Firmware',
                    'Purchase date', 'Warranty expiry'])
        for r in rows:
            a = r['asset']
            s = r['score']
            w.writerow([
                a.name, a.asset_type, r['org_name'],
                s['total'], s['age'], s['warranty'], s['firmware'],
                a.purchase_date.isoformat() if a.purchase_date else '',
                a.warranty_expiry.isoformat() if a.warranty_expiry else '',
            ])
        return resp

    return render(request, 'reports/asset_lifecycle.html', {
        'rows': rows[:500],
        'threshold': threshold,
        'total_count': len(rows),
    })


@login_required
@require_msp_wide_perm('procurement_view', legacy='staff')
@audited_export('report_export:procurement_forecasting')
def procurement_forecasting(request):
    """
    Phase 13 v8 (v3.17.268): procurement forecasting. Reads the last
    12 months of committed POs (excluding draft / cancelled / void)
    and projects the next 3 months of per-vendor spend using a
    3-month moving average, which is roughly what a buyer would
    eyeball anyway but consistent + exportable.

    Tenant ACL: staff/superuser only — same gate as procurement_summary.
    """
    from psa.models import PurchaseOrder
    from datetime import timedelta as _td
    from collections import defaultdict
    from dateutil.relativedelta import relativedelta as _rd

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Procurement reports are staff-only')

    # 12 months back so we have enough data for a 3-month MA per vendor.
    from django.utils import timezone as _tz
    local_today = _tz.localdate()
    cutoff = local_today - _td(days=365)
    qs = (PurchaseOrder.objects
          .filter(created_at__date__gte=cutoff)
          .exclude(status__in=['draft', 'cancelled', 'void']))
    qs = scope_report_qs(request, qs, 'client_org', owner_field='organization')  # 117.4

    # vendor → {YYYY-MM: spend}
    monthly_by_vendor = defaultdict(lambda: defaultdict(float))
    overall_monthly = defaultdict(float)
    for po in qs.values('vendor_name', 'created_at', 'total'):
        vendor = po['vendor_name'] or '—'
        # Bucket by the local month, the same calendar the window below uses.
        key = _tz.localtime(po['created_at']).strftime('%Y-%m')
        amt = float(po['total'] or 0)
        monthly_by_vendor[vendor][key] += amt
        overall_monthly[key] += amt

    # Last 6 months of keys, in chronological order
    today = local_today.replace(day=1)
    history_keys = []
    cur = today - _rd(months=5)
    for _ in range(6):
        history_keys.append(cur.strftime('%Y-%m'))
        cur += _rd(months=1)

    # Forecast keys: next 3 months
    forecast_keys = []
    cur = today + _rd(months=1)
    for _ in range(3):
        forecast_keys.append(cur.strftime('%Y-%m'))
        cur += _rd(months=1)

    # Per-vendor forecast: 3-month MA over the last 3 months of history.
    rows = []
    for vendor, months in monthly_by_vendor.items():
        history = [round(months.get(k, 0.0), 2) for k in history_keys]
        last_three = [months.get(k, 0.0) for k in history_keys[-3:]]
        forecast_per_month = sum(last_three) / 3.0 if last_three else 0.0
        rows.append({
            'vendor': vendor,
            'history': list(zip(history_keys, history)),
            'avg_3mo': round(forecast_per_month, 2),
            'forecast_total_3mo': round(forecast_per_month * 3, 2),
            'history_total': round(sum(history), 2),
        })
    rows.sort(key=lambda r: -r['forecast_total_3mo'])

    overall_history = [round(overall_monthly.get(k, 0.0), 2) for k in history_keys]
    overall_last_three = [overall_monthly.get(k, 0.0) for k in history_keys[-3:]]
    overall_forecast = round(
        (sum(overall_last_three) / 3.0) * 3 if overall_last_three else 0, 2,
    )

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="procurement-forecasting.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Vendor'] + [f'Hist {k}' for k in history_keys]
                   + ['3-mo avg', f'Forecast next 3-mo ({", ".join(forecast_keys)})'])
        for r in rows:
            w.writerow([r['vendor']] + [v for _k, v in r['history']]
                       + [r['avg_3mo'], r['forecast_total_3mo']])
        return resp

    return render(request, 'reports/procurement_forecasting.html', {
        'rows': rows,
        'history_keys': history_keys,
        'forecast_keys': forecast_keys,
        'overall_history': list(zip(history_keys, overall_history)),
        'overall_forecast': overall_forecast,
        'total_vendors': len(rows),
    })


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:hardware_margin_report')
def hardware_margin_report(request):
    """
    Phase 13 v9 (v3.17.271): hardware-resale margin analytics. For each
    quote that produced both a PurchaseOrder (cost) and an Invoice
    (revenue), compute the resale margin = invoice.total - po.total.

    Match key: shared `source_quote_id` on both rows. Quotes without
    both sides are skipped (the report only summarizes what the books
    can prove). Window defaults to last 365 days, configurable via
    `?days=`.

    Tenant ACL: staff/superuser only — same gate as procurement_summary.
    """
    from psa.models import PurchaseOrder, Invoice
    from datetime import timedelta as _td
    from decimal import Decimal as _D
    from collections import defaultdict

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Procurement reports are staff-only')

    try:
        days = min(3650, max(7, int(request.GET.get('days') or 365)))
    except (TypeError, ValueError):
        days = 365
    cutoff = timezone.localdate() - _td(days=days)

    pos = (PurchaseOrder.objects
           .filter(created_at__date__gte=cutoff,
                   source_quote__isnull=False)
           .exclude(status__in=['draft', 'cancelled', 'void']))
    invs = (Invoice.objects
            .filter(invoice_date__gte=cutoff,
                    source_quote__isnull=False)
            .exclude(status='void'))
    # 117.4: the viewer's customers only, on both sides of the match.
    pos = scope_report_qs(request, pos, 'client_org', owner_field='organization')
    invs = scope_report_qs(request, invs, 'client_org')

    # Group totals by source_quote
    po_total_by_quote = defaultdict(lambda: _D('0'))
    po_count_by_quote = defaultdict(int)
    po_vendor_by_quote = {}
    for po in pos.values('source_quote_id', 'vendor_name', 'total'):
        po_total_by_quote[po['source_quote_id']] += _D(str(po['total'] or 0))
        po_count_by_quote[po['source_quote_id']] += 1
        if po['source_quote_id'] not in po_vendor_by_quote and po['vendor_name']:
            po_vendor_by_quote[po['source_quote_id']] = po['vendor_name']

    inv_total_by_quote = defaultdict(lambda: _D('0'))
    inv_client_by_quote = {}
    for inv in invs.values('source_quote_id', 'client_org__name', 'total'):
        inv_total_by_quote[inv['source_quote_id']] += _D(str(inv['total'] or 0))
        if inv['source_quote_id'] not in inv_client_by_quote and inv['client_org__name']:
            inv_client_by_quote[inv['source_quote_id']] = inv['client_org__name']

    # Match: keep only quotes that appear on BOTH sides
    matched = set(po_total_by_quote.keys()) & set(inv_total_by_quote.keys())

    rows = []
    from psa.models import Quote
    quote_meta = {q.pk: q for q in
                   Quote.objects.filter(pk__in=matched).only(
                       'pk', 'quote_number', 'title')}
    for q_id in matched:
        cost = po_total_by_quote[q_id]
        revenue = inv_total_by_quote[q_id]
        margin = revenue - cost
        margin_pct = (float(margin) / float(revenue) * 100) if revenue else 0
        q = quote_meta.get(q_id)
        rows.append({
            'quote_id': q_id,
            'quote_number': q.quote_number if q else f'#{q_id}',
            'title': q.title if q else '',
            'client': inv_client_by_quote.get(q_id, ''),
            'vendor': po_vendor_by_quote.get(q_id, ''),
            'cost': cost,
            'revenue': revenue,
            'margin': margin,
            'margin_pct': round(margin_pct, 1),
            'po_count': po_count_by_quote[q_id],
        })
    rows.sort(key=lambda r: -float(r['margin']))

    totals = {
        'cost': sum(r['cost'] for r in rows),
        'revenue': sum(r['revenue'] for r in rows),
        'margin': sum(r['margin'] for r in rows),
        'count': len(rows),
    }
    blended_pct = (float(totals['margin']) / float(totals['revenue']) * 100
                    if totals['revenue'] else 0)
    totals['margin_pct'] = round(blended_pct, 1)

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="hardware-margin.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Quote', 'Title', 'Client', 'Vendor',
                    'Cost', 'Revenue', 'Margin', 'Margin %', 'POs'])
        for r in rows:
            w.writerow([r['quote_number'], r['title'], r['client'], r['vendor'],
                        str(r['cost']), str(r['revenue']), str(r['margin']),
                        r['margin_pct'], r['po_count']])
        w.writerow(['TOTAL', '', '', '',
                    str(totals['cost']), str(totals['revenue']),
                    str(totals['margin']), totals['margin_pct'], ''])
        return resp

    return render(request, 'reports/hardware_margin.html', {
        'rows': rows,
        'totals': totals,
        'days': days,
    })
