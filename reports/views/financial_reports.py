"""Accounting, A/R aging, bank, billing reconciliation, multi-location and MRR forecast reports.

reports.views.financial_reports: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render, redirect
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from ..access import report_scope_ids, require_msp_wide_perm, scope_report_qs
from django.utils import timezone


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:accounting_reconciliation')
def accounting_reconciliation(request):
    """
    Phase 27 v1 (v3.17.255) — accounting reconciliation report.

    Three sections:
      1. **Outstanding pushed invoices** — invoices that have been
         pushed to QBO/Xero (`pushed_to_accounting_at` is set) but
         aren't fully paid here. Useful for "did the customer pay over
         there but our copy still says unpaid?"
      2. **Push errors** — invoices where `last_push_error` is set;
         the integration couldn't write the row to the accounting
         system. These need manual intervention.
      3. **Duplicate external IDs** — multiple Invoice rows pointing at
         the same `accounting_external_id`. Catches double-pushes.

    Tenant ACL: superuser/staff sees all; org members see only their
    org's invoices.
    """
    from psa.models import Invoice
    from django.db.models import Count, F, Q

    qs = Invoice.objects.select_related('client_org', 'organization')
    qs = scope_report_qs(request, qs, 'client_org')  # 117.4: client scope for MSP staff

    pushed_unpaid = qs.filter(
        pushed_to_accounting_at__isnull=False,
    ).filter(
        ~Q(status='paid') & ~Q(status='void') & Q(amount_paid__lt=F('total')),
    ).order_by('-invoice_date')

    push_errors = qs.exclude(last_push_error='').order_by('-updated_at')

    # Group by external_id to find duplicates. Empty IDs are excluded
    # (an invoice with no external_id is not a duplicate of another no-id one).
    dup_ids = (
        qs.exclude(accounting_external_id='')
          .values('accounting_provider', 'accounting_external_id')
          .annotate(n=Count('id'))
          .filter(n__gt=1)
    )
    duplicate_groups = []
    for g in dup_ids:
        members = list(qs.filter(
            accounting_provider=g['accounting_provider'],
            accounting_external_id=g['accounting_external_id'],
        ).order_by('-invoice_date'))
        duplicate_groups.append({
            'provider': g['accounting_provider'],
            'external_id': g['accounting_external_id'],
            'invoices': members,
            'count': g['n'],
        })

    # Phase 27 v4 (v3.17.267): tax discrepancies — pushed invoices where
    # provider_tax_amount differs from local tax_amount by > 0.01.
    from decimal import Decimal as _D
    tax_discrepancies = []
    for inv in qs.filter(
        pushed_to_accounting_at__isnull=False,
        provider_tax_amount__isnull=False,
    ).order_by('-invoice_date')[:500]:
        local = _D(str(inv.tax_amount or 0))
        provider = _D(str(inv.provider_tax_amount or 0))
        delta = provider - local
        if abs(delta) > _D('0.01'):
            tax_discrepancies.append({
                'invoice': inv,
                'local': local,
                'provider': provider,
                'delta': delta,
            })

    summary = {
        'outstanding_count': pushed_unpaid.count(),
        'outstanding_balance': sum(
            float(inv.total) - float(inv.amount_paid) for inv in pushed_unpaid
        ),
        'error_count': push_errors.count(),
        'duplicate_groups': len(duplicate_groups),
        'tax_mismatch_count': len(tax_discrepancies),
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = (
            'attachment; filename="accounting-reconciliation.csv"'
        )
        w = csv_safe.writer(resp)
        w.writerow(['Section', 'Invoice', 'Client', 'Status', 'Total',
                    'Paid', 'Balance', 'External ID', 'Provider', 'Error'])
        for inv in pushed_unpaid:
            w.writerow([
                'outstanding', inv.invoice_number, inv.client_org.name,
                inv.status, str(inv.total), str(inv.amount_paid),
                str(float(inv.total) - float(inv.amount_paid)),
                inv.accounting_external_id, inv.accounting_provider, '',
            ])
        for inv in push_errors:
            w.writerow([
                'push_error', inv.invoice_number, inv.client_org.name,
                inv.status, str(inv.total), str(inv.amount_paid),
                str(float(inv.total) - float(inv.amount_paid)),
                inv.accounting_external_id, inv.accounting_provider,
                (inv.last_push_error or '')[:200],
            ])
        for g in duplicate_groups:
            for inv in g['invoices']:
                w.writerow([
                    'duplicate', inv.invoice_number, inv.client_org.name,
                    inv.status, str(inv.total), str(inv.amount_paid),
                    '', g['external_id'], g['provider'], '',
                ])
        for d in tax_discrepancies:
            inv = d['invoice']
            w.writerow([
                'tax_mismatch', inv.invoice_number, inv.client_org.name,
                inv.status, str(inv.total), str(inv.amount_paid),
                f'local={d["local"]} provider={d["provider"]} delta={d["delta"]}',
                inv.accounting_external_id, inv.accounting_provider, '',
            ])
        return resp

    return render(request, 'reports/accounting_reconciliation.html', {
        'pushed_unpaid': pushed_unpaid[:200],
        'push_errors': push_errors[:200],
        'duplicate_groups': duplicate_groups,
        'tax_discrepancies': tax_discrepancies[:200],
        'summary': summary,
    })


@login_required
@require_msp_wide_perm('billing_view_aging', legacy='staff')
@audited_export('report_export:ar_aging_report')
def ar_aging_report(request):
    """
    Phase 27 v5 (v3.17.269): AR aging tied to QBO. Buckets pushed-but-
    unpaid invoices into 0-30 / 31-60 / 61-90 / 90+ day age groups by
    client. Difference vs the existing `accounting_reconciliation`
    report: this view is per-client + bucketed for collections work,
    not invoice-by-invoice for diagnostics.

    Tenant ACL: superuser/staff sees all; org members see only their
    org's invoices.
    """
    from psa.models import Invoice
    from decimal import Decimal as _D
    from collections import defaultdict
    from django.db.models import F, Q

    qs = (Invoice.objects.select_related('client_org', 'organization')
          .filter(pushed_to_accounting_at__isnull=False)
          .filter(~Q(status='paid') & ~Q(status='void')
                  & Q(amount_paid__lt=F('total'))))

    qs = scope_report_qs(request, qs, 'client_org')  # 117.4: client scope for MSP staff

    today = timezone.localdate()
    # client_pk → {bucket -> total, total: total, oldest_days: int, name: str}
    by_client = defaultdict(lambda: {
        'name': '', 'b_0_30': _D('0'), 'b_31_60': _D('0'),
        'b_61_90': _D('0'), 'b_90_plus': _D('0'),
        'total_balance': _D('0'), 'oldest_days': 0,
        'invoice_count': 0, 'provider': '',
    })

    for inv in qs.values('client_org_id', 'client_org__name',
                          'invoice_date', 'due_date',
                          'total', 'amount_paid', 'accounting_provider'):
        balance = (_D(str(inv['total'] or 0)) - _D(str(inv['amount_paid'] or 0)))
        if balance <= 0:
            continue
        # Age from due_date when set, else invoice_date.
        ref = inv['due_date'] or inv['invoice_date']
        days = (today - ref).days
        bucket = 'b_0_30'
        if days > 90:
            bucket = 'b_90_plus'
        elif days > 60:
            bucket = 'b_61_90'
        elif days > 30:
            bucket = 'b_31_60'
        b = by_client[inv['client_org_id']]
        b['name'] = inv['client_org__name']
        b[bucket] += balance
        b['total_balance'] += balance
        b['invoice_count'] += 1
        b['oldest_days'] = max(b['oldest_days'], days)
        if not b['provider'] and inv['accounting_provider']:
            b['provider'] = inv['accounting_provider']

    rows = []
    for client_id, b in by_client.items():
        rows.append({'client_id': client_id, **b})
    rows.sort(key=lambda r: -r['total_balance'])

    totals = {
        'b_0_30': sum(r['b_0_30'] for r in rows),
        'b_31_60': sum(r['b_31_60'] for r in rows),
        'b_61_90': sum(r['b_61_90'] for r in rows),
        'b_90_plus': sum(r['b_90_plus'] for r in rows),
        'total_balance': sum(r['total_balance'] for r in rows),
        'invoice_count': sum(r['invoice_count'] for r in rows),
        'client_count': len(rows),
    }

    fmt = (request.GET.get('format') or '').lower()
    if fmt == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="ar-aging.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Client', 'Provider', 'Invoices', '0-30', '31-60',
                    '61-90', '90+', 'Total', 'Oldest days'])
        for r in rows:
            w.writerow([r['name'], r['provider'], r['invoice_count'],
                        r['b_0_30'], r['b_31_60'], r['b_61_90'],
                        r['b_90_plus'], r['total_balance'], r['oldest_days']])
        w.writerow(['TOTAL', '', totals['invoice_count'],
                    totals['b_0_30'], totals['b_31_60'],
                    totals['b_61_90'], totals['b_90_plus'],
                    totals['total_balance'], ''])
        return resp
    if fmt == 'pdf':
        # v3.17.326 — Phase 19 v8 PDF export.
        from ..pdf_export import render_pdf
        kpis = [
            {'label': 'CLIENTS', 'value': str(totals['client_count'])},
            {'label': 'INVOICES', 'value': str(totals['invoice_count'])},
            {'label': 'TOTAL OUTSTANDING', 'value': f"${float(totals['total_balance']):,.2f}"},
            {'label': '90+ DAYS', 'value': f"${float(totals['b_90_plus']):,.2f}"},
        ]
        body_rows = [[r['name'], r['provider'], str(r['invoice_count']),
                      f"${float(r['b_0_30']):,.2f}",
                      f"${float(r['b_31_60']):,.2f}",
                      f"${float(r['b_61_90']):,.2f}",
                      f"${float(r['b_90_plus']):,.2f}",
                      f"${float(r['total_balance']):,.2f}",
                      str(r['oldest_days'])]
                     for r in rows]
        body_rows.append(['TOTAL', '', str(totals['invoice_count']),
                          f"${float(totals['b_0_30']):,.2f}",
                          f"${float(totals['b_31_60']):,.2f}",
                          f"${float(totals['b_61_90']):,.2f}",
                          f"${float(totals['b_90_plus']):,.2f}",
                          f"${float(totals['total_balance']):,.2f}", ''])
        tables = [{'heading': 'AR aging by client',
                   'header_row': ['Client', 'Provider', 'Inv',
                                  '0-30', '31-60', '61-90', '90+',
                                  'Total', 'Oldest d'],
                   'body_rows': body_rows,
                   'align_right_cols': [2, 3, 4, 5, 6, 7, 8]}]
        return render_pdf(
            title='Accounts Receivable Aging',
            subtitle='Pushed-but-unpaid invoices, bucketed by age from due date.',
            kpis=kpis, tables=tables,
            filename='ar-aging.pdf')

    return render(request, 'reports/ar_aging.html', {
        'rows': rows,
        'totals': totals,
    })


@login_required
@require_msp_wide_perm('billing_record_payments', legacy='staff')
def bank_reconciliation_report(request):
    """
    Phase 27 v9 (v3.17.281): bank deposit reconciliation. Groups
    Payment rows by `bank_deposit_batch` so a buyer can confirm each
    batch against the bank statement and stamp `bank_reconciled_at`.

    Tenant ACL: superuser/staff sees all; org members see only their
    org's payments.
    """
    from psa.models import Payment
    from collections import defaultdict
    from decimal import Decimal as _D

    qs = (Payment.objects.select_related('invoice', 'invoice__client_org',
                                          'invoice__organization')
          .order_by('-paid_on'))
    qs = scope_report_qs(request, qs, 'invoice__client_org')  # 117.4: client scope for MSP staff

    # Three buckets:
    #   1. Untagged payments — need a batch assigned
    #   2. Tagged but unreconciled — batches awaiting confirmation
    #   3. Reconciled — read-only history (latest 50 batches)
    untagged = list(qs.filter(bank_deposit_batch=''))

    # Group tagged-but-unreconciled by batch
    tagged_unrec = defaultdict(lambda: {
        'batch': '', 'count': 0, 'total': _D('0'),
        'oldest': None, 'newest': None, 'payments': [],
    })
    for p in qs.exclude(bank_deposit_batch='').filter(bank_reconciled_at__isnull=True):
        b = tagged_unrec[p.bank_deposit_batch]
        b['batch'] = p.bank_deposit_batch
        b['count'] += 1
        b['total'] += _D(str(p.amount or 0))
        if b['oldest'] is None or p.paid_on < b['oldest']:
            b['oldest'] = p.paid_on
        if b['newest'] is None or p.paid_on > b['newest']:
            b['newest'] = p.paid_on
        b['payments'].append(p)
    unrec_groups = list(tagged_unrec.values())
    unrec_groups.sort(key=lambda g: -g['total'])

    # Group reconciled by batch (truncated history)
    reconciled = defaultdict(lambda: {
        'batch': '', 'count': 0, 'total': _D('0'),
        'reconciled_at': None,
    })
    for p in qs.exclude(bank_deposit_batch='').filter(bank_reconciled_at__isnull=False):
        b = reconciled[p.bank_deposit_batch]
        b['batch'] = p.bank_deposit_batch
        b['count'] += 1
        b['total'] += _D(str(p.amount or 0))
        if b['reconciled_at'] is None or p.bank_reconciled_at > b['reconciled_at']:
            b['reconciled_at'] = p.bank_reconciled_at
    rec_groups = list(reconciled.values())
    rec_groups.sort(key=lambda g: -(g['reconciled_at'].timestamp()
                                     if g['reconciled_at'] else 0))

    return render(request, 'reports/bank_reconciliation.html', {
        'untagged': untagged[:200],
        'unrec_groups': unrec_groups,
        'rec_groups': rec_groups[:50],
        'totals': {
            'untagged_count': len(untagged),
            'unrec_batch_count': len(unrec_groups),
            'unrec_total': sum(g['total'] for g in unrec_groups),
            'rec_batch_count': len(rec_groups),
        },
    })


@login_required
@require_msp_wide_perm('billing_record_payments', legacy='staff')
def bank_reconciliation_mark(request):
    """Phase 27 v9 (v3.17.281): bulk-mark a deposit batch reconciled
    (or reopen it). POST `batch=NAME` + `action=reconcile|reopen`."""
    from psa.models import Payment
    from django.utils import timezone as _tz
    from django.contrib import messages as _msgs

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Bank reconciliation is staff-only')
    if request.method != 'POST':
        return redirect('reports:bank_reconciliation_report')

    batch = (request.POST.get('batch') or '').strip()
    action = (request.POST.get('action') or '').strip()
    if not batch or action not in ('reconcile', 'reopen'):
        _msgs.error(request, 'Pick a batch + action (reconcile / reopen).')
        return redirect('reports:bank_reconciliation_report')

    # 117.4: only payments of customers in the viewer's client scope.
    qs = scope_report_qs(request, Payment.objects.filter(bank_deposit_batch=batch), 'invoice__client_org')
    if action == 'reconcile':
        n = qs.update(bank_reconciled_at=_tz.now())
        _msgs.success(request, f'Reconciled {n} payment(s) in batch "{batch}".')
    else:
        n = qs.update(bank_reconciled_at=None)
        _msgs.success(request, f'Reopened {n} payment(s) in batch "{batch}".')
    return redirect('reports:bank_reconciliation_report')


def _ids_with_perm(user, org_ids, perm_name):
    """The customers of `org_ids` where `user` holds `perm_name`."""
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, perm_name)
    return set(org_ids) if allowed is None else set(org_ids) & allowed


@login_required
def multi_location_report(request):
    """
    Phase 18 v8/v9/v10 (v3.17.283): multi-location operational report.
    Three sections:
      1. **By region** — top-level orgs grouped by `normalized_region`.
      2. **Per-parent rollup** — for each parent org with children,
         aggregate ticket counts, invoice balances, and asset counts
         across the parent + every descendant.
      3. **Shared services mapping** — assets flagged
         `is_shared_with_descendants=True` and the descendant orgs
         that see them via inheritance.

    Tenant ACL: superuser/staff sees all; org members see their org's
    parent tree (using `for_organization` semantics).
    """
    from core.models import Organization
    from psa.models import Ticket, Invoice
    from assets.models import Asset
    from collections import defaultdict
    from decimal import Decimal as _D
    from django.db.models import Q, F, Sum

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))

    # Visible org universe
    if is_staff:
        # A technician's own client scope, not every customer.
        org_qs = Organization.objects.filter(is_active=True)
        scope = report_scope_ids(request)
        if scope is not None:
            org_qs = org_qs.filter(pk__in=scope)
    else:
        ids = []
        if hasattr(request.user, 'memberships'):
            ids = list(request.user.memberships.filter(is_active=True)
                                  .values_list('organization_id', flat=True))
        # Include parents and descendants
        from core.utils import descendant_org_ids, ancestor_org_ids
        full_ids = set(ids)
        for oid in ids:
            try:
                o = Organization.objects.get(pk=oid)
            except Organization.DoesNotExist:
                continue
            full_ids.update(descendant_org_ids(o))
            full_ids.update(ancestor_org_ids(o))
        org_qs = Organization.objects.filter(pk__in=full_ids, is_active=True)

    # Section 1: by region (only for orgs that ARE top-level OR that
    # have a region tag — a child site can override its parent's region)
    by_region = defaultdict(list)
    for org in org_qs.order_by('name'):
        key = org.normalized_region or '(unassigned)'
        by_region[key].append(org)
    region_rows = sorted(by_region.items(), key=lambda kv: kv[0])

    # Section 2: per-parent rollup. Find every org with at least one child
    parents = (org_qs.filter(children__isnull=False).distinct()
               .order_by('name'))
    parent_rows = []
    for p in parents:
        from core.utils import descendant_org_ids
        tree_ids = set(descendant_org_ids(p))
        if is_staff and scope is not None:
            tree_ids &= scope
        # Each figure counts the customers where the viewer holds its
        # permission; None (shown as a dash) when that is none of them.
        ticket_ids = _ids_with_perm(request.user, tree_ids, 'tickets_view')
        invoice_ids = _ids_with_perm(request.user, tree_ids, 'billing_view_invoices')
        asset_ids = _ids_with_perm(request.user, tree_ids, 'assets_view')
        tickets_open = Ticket.objects.filter(
            organization_id__in=ticket_ids,
        ).filter(~Q(status__is_terminal=True)).count() if ticket_ids else None
        inv_balance = (Invoice.objects.filter(
            client_org_id__in=invoice_ids,
        ).exclude(status='void').aggregate(
            balance=Sum(F('total') - F('amount_paid')),
        )['balance'] or _D('0')) if invoice_ids else None
        asset_count = Asset.objects.filter(organization_id__in=asset_ids).count() if asset_ids else None
        parent_rows.append({
            'parent': p,
            'tree_size': len(tree_ids),
            'tickets_open': tickets_open,
            'invoice_balance': inv_balance,
            'asset_count': asset_count,
        })
    parent_rows.sort(key=lambda r: -r['tree_size'])

    # Section 3: shared services mapping
    from accounts.permission_utils import filter_by_org_perm
    shared_assets = (filter_by_org_perm(Asset.objects.filter(
        is_shared_with_descendants=True,
        organization__in=org_qs,
    ), request.user, 'assets_view').select_related('organization').order_by('organization__name', 'name'))
    shared_rows = []
    for a in shared_assets:
        from core.utils import descendant_org_ids
        descendants = list(Organization.objects.filter(
            pk__in=descendant_org_ids(a.organization)
        ).exclude(pk=a.organization_id).order_by('name'))
        shared_rows.append({
            'asset': a,
            'owner_org': a.organization,
            'visible_to': descendants,
        })

    return render(request, 'reports/multi_location.html', {
        'region_rows': region_rows,
        'parent_rows': parent_rows,
        'shared_rows': shared_rows,
        'totals': {
            'org_count': org_qs.count(),
            'region_count': len([k for k in by_region if k != '(unassigned)']),
            'parent_count': len(parent_rows),
            'shared_asset_count': len(shared_rows),
        },
    })


@login_required
@require_msp_wide_perm('billing_view_invoices', legacy='staff')
@audited_export('report_export:billing_reconciliation_report')
def billing_reconciliation_report(request):
    """
    Phase 15 v6 (v3.17.295): per-client invoiced-vs-paid summary for a
    window. Helps catch "we billed them $30k but only collected $22k"
    drift before it grows.

    Tenant ACL: superuser/staff sees all; org members see their own
    client_org's invoices.
    """
    from psa.models import Invoice
    from datetime import timedelta
    from decimal import Decimal as _D
    from collections import defaultdict

    try:
        days = min(3650, max(7, int(request.GET.get('days') or 90)))
    except (TypeError, ValueError):
        days = 90
    cutoff = timezone.localdate() - timedelta(days=days)

    # Issued invoices only (reports.financials.ISSUED_STATUSES): a draft has
    # not been billed, so it is neither invoiced nor outstanding. Amounts here
    # are receivables — totals including tax — not billed revenue.
    from ..financials import ISSUED_STATUSES
    qs = (Invoice.objects.select_related('client_org')
          .filter(invoice_date__gte=cutoff, status__in=ISSUED_STATUSES))

    qs = scope_report_qs(request, qs, 'client_org')  # 117.4: client scope for MSP staff

    # Per-client roll-up
    rows_by_client = defaultdict(lambda: {
        'name': '', 'invoiced': _D('0'), 'paid': _D('0'),
        'outstanding': _D('0'), 'invoice_count': 0,
    })
    for inv in qs.values('client_org_id', 'client_org__name',
                          'total', 'amount_paid'):
        b = rows_by_client[inv['client_org_id']]
        b['name'] = inv['client_org__name']
        total = _D(str(inv['total'] or 0))
        paid = _D(str(inv['amount_paid'] or 0))
        b['invoiced'] += total
        b['paid'] += paid
        b['outstanding'] += (total - paid)
        b['invoice_count'] += 1

    rows = []
    for client_id, b in rows_by_client.items():
        rows.append({
            'client_id': client_id,
            'collection_pct': (
                round(float(b['paid'] / b['invoiced'] * 100), 1)
                if b['invoiced'] > 0 else 0
            ),
            **b,
        })
    rows.sort(key=lambda r: -r['outstanding'])

    totals = {
        'invoiced': sum(r['invoiced'] for r in rows),
        'paid': sum(r['paid'] for r in rows),
        'outstanding': sum(r['outstanding'] for r in rows),
        'client_count': len(rows),
    }
    totals['collection_pct'] = (
        round(float(totals['paid'] / totals['invoiced'] * 100), 1)
        if totals['invoiced'] > 0 else 0
    )

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="billing-reconciliation.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Client', 'Invoices', 'Invoiced (incl. tax)', 'Paid', 'Outstanding',
                    'Collection %'])
        for r in rows:
            w.writerow([r['name'], r['invoice_count'],
                        r['invoiced'], r['paid'], r['outstanding'],
                        r['collection_pct']])
        w.writerow(['TOTAL', '',
                    totals['invoiced'], totals['paid'],
                    totals['outstanding'], totals['collection_pct']])
        return resp

    return render(request, 'reports/billing_reconciliation.html', {
        'rows': rows,
        'totals': totals,
        'days': days,
    })


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:mrr_forecast_report')
def mrr_forecast_report(request):
    """
    Phase 15 v9 (v3.17.295): monthly recurring revenue forecast.
    Reads active contracts with billing_frequency != none, normalizes
    each to a monthly equivalent, and projects the next 12 months.

    Tenant ACL: staff/superuser only — MRR is an MSP-internal metric.
    """
    from psa.models import Contract
    from decimal import Decimal as _D
    from dateutil.relativedelta import relativedelta as _rd

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('MRR forecast is staff-only')

    # Normalize each contract's recurring revenue to monthly $$.
    contracts = scope_report_qs(request, Contract.objects  # 117.4: client scope
                                .filter(status='active')
                                .exclude(billing_frequency='none')
                                .select_related('client_org'), 'client_org')

    monthly_by_contract = []
    from ..queries import monthly_amount
    for c in contracts:
        # One normalization rule for every MRR figure (reports.queries).
        mrr = monthly_amount(c)
        if mrr is None:
            continue
        monthly_by_contract.append({
            'contract': c,
            'client': c.client_org.name,
            'mrr': mrr,
            'frequency': c.billing_frequency,
            'next_billing_date': c.next_billing_date,
        })
    monthly_by_contract.sort(key=lambda r: -r['mrr'])

    total_mrr = sum(r['mrr'] for r in monthly_by_contract)
    arr = (total_mrr * _D('12')).quantize(_D('0.01'))

    # Forecast next 12 months — assume contracts with end_date past the
    # forecast month drop out.
    today = timezone.localdate().replace(day=1)
    forecast = []
    for i in range(12):
        target = today + _rd(months=i)
        active_total = _D('0')
        for r in monthly_by_contract:
            c = r['contract']
            if c.end_date and c.end_date < target:
                continue
            if c.start_date and c.start_date > (target + _rd(months=1)):
                continue
            active_total += r['mrr']
        forecast.append({'month': target.strftime('%Y-%m'),
                          'projected_mrr': active_total})

    fmt = (request.GET.get('format') or '').lower()
    if fmt == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="mrr-forecast.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Month', 'Projected MRR'])
        for f in forecast:
            w.writerow([f['month'], f['projected_mrr']])
        return resp
    if fmt == 'pdf':
        # v3.17.326 — Phase 19 v8 PDF export.
        from ..pdf_export import render_pdf
        kpis = [
            {'label': 'CURRENT MRR', 'value': f"${float(total_mrr):,.0f}"},
            {'label': 'CURRENT ARR', 'value': f"${float(arr):,.0f}"},
            {'label': 'CONTRACTS', 'value': str(len(monthly_by_contract))},
        ]
        contract_rows = [[r['client'], r['frequency'],
                           f"${float(r['mrr']):,.2f}",
                           r['next_billing_date'].isoformat()
                           if r['next_billing_date'] else '—']
                          for r in monthly_by_contract]
        forecast_rows = [[f['month'], f"${float(f['projected_mrr']):,.2f}"]
                          for f in forecast]
        tables = [
            {'heading': 'Active recurring contracts',
             'header_row': ['Client', 'Frequency', 'MRR equiv', 'Next billing'],
             'body_rows': contract_rows,
             'align_right_cols': [2]},
            {'heading': '12-month MRR projection',
             'header_row': ['Month', 'Projected MRR'],
             'body_rows': forecast_rows,
             'align_right_cols': [1]},
        ]
        return render_pdf(
            title='MRR Forecast',
            subtitle='Active contracts normalized to monthly recurring revenue.',
            kpis=kpis, tables=tables,
            filename='mrr-forecast.pdf')

    return render(request, 'reports/mrr_forecast.html', {
        'rows': monthly_by_contract,
        'forecast': forecast,
        'totals': {
            'mrr': total_mrr,
            'arr': arr,
            'contract_count': len(monthly_by_contract),
        },
    })
