"""Phase 102.12-102.16: Billing → Before posting (psa.billing.integrity).

GET billing/integrity/  the review list before charges are posted (draft
                        invoices with stale counts, quantity or price
                        changes, unusual changes in total, failed syncs or an
                        approval hold), device / seat counts going stale
                        before the next billing run, accounting sync failures
                        with a retry, and the month's reconciliation of
                        expected, invoiced and synced amounts
                        (?month=YYYY-MM; ?format=csv exports it).

Read-only. MSP staff with billing_view_invoices (data limited to the
customers they hold it for). The retry button posts to the invoice's own
push (psa:invoice_push_to_accounting), which checks billing_send_invoices,
the approval gate and duplicates again.
"""
from __future__ import annotations

from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from .feature_flags import require_psa_enabled
from audit.guard import audited_export


def _month(raw, today):
    try:
        y, m = (int(x) for x in (raw or '').split('-', 1))
        start = date(y, m, 1)
    except (TypeError, ValueError):
        start = today.replace(day=1)
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


@login_required
@require_psa_enabled
@audited_export('billing_reconciliation_export', object_type='psa.billing')
def billing_integrity(request):
    from .billing import integrity
    from .billing import queue as bq
    if not bq._is_staff(request.user) or not integrity.can_view(request.user):
        raise Http404
    today = timezone.localdate()
    start, end = _month(request.GET.get('month'), today)
    from accounts.permission_utils import can_export_reports
    can_export = can_export_reports(request.user, getattr(request, 'current_organization', None))
    if request.GET.get('format') == 'csv' and not can_export:
        raise PermissionDenied("Your role does not include the 'reports_export' permission.")
    recon, totals = integrity.reconciliation(request.user, start, end, today=today)
    if request.GET.get('format') == 'csv':
        return _recon_csv(recon, start)
    review = integrity.needs_review(request.user)
    meters, stale_days = integrity.stale_meters(request.user)
    failures = integrity.sync_failures(request.user)
    prev = date(start.year - (start.month == 1), (start.month - 2) % 12 + 1, 1)
    _d, pct = integrity.thresholds()
    return render(request, 'psa/billing_integrity.html', {
        'review': review, 'meters': meters, 'stale_days': stale_days, 'pct': pct, 'failures': failures,
        'recon': recon, 'totals': totals, 'recon_labels': integrity.RECON_LABELS,
        'count_sources': integrity.COUNT_SOURCE_LABELS,
        'month': f'{start:%Y-%m}', 'month_label': f'{start:%B %Y}', 'prev_month': f'{prev:%Y-%m}',
        'next_month': f'{end:%Y-%m}', 'now': timezone.now(), 'can_export': can_export,
    })


def _recon_csv(rows, start):
    import io

    from core import csv_safe
    from .billing import integrity
    buf = io.StringIO()
    w = csv_safe.writer(buf)
    w.writerow(['Customer', 'Agreement', 'Period', 'Expected', 'Invoice', 'Invoiced (before tax)',
                'Invoice total', 'Accounting total', 'Status', 'Note', 'Usage checked', 'Usage expected',
                'Usage invoiced'])
    for r in rows:
        inv = r.invoice
        w.writerow([r.contract.client_org.name if r.contract.client_org_id else '', r.contract.name,
                    r.period.isoformat() if r.period else '', '' if r.expected is None else r.expected,
                    inv.invoice_number if inv else '', r.invoiced if inv else '',
                    inv.total if inv else '', '' if r.synced is None else r.synced,
                    integrity.RECON_LABELS.get(r.status, r.status), r.note,
                    'yes' if r.usage_verified else f'no: {r.usage_note}',
                    '' if r.usage_expected is None else r.usage_expected, r.usage_invoiced])
    resp = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="billing-reconciliation-{start:%Y-%m}.csv"'
    resp['Cache-Control'] = 'no-store'
    return resp
