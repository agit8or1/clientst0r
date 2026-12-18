"""Software compliance, ticket aging, SLA forecast, quote conversion, KPI, operational, workflow and trend reports.

reports.views.operations_reports: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from ..access import require_msp_wide_perm, has_msp_wide_perm, report_scope_ids, scope_report_qs


@login_required
@require_msp_wide_perm('assets_view', legacy='staff')
def software_compliance_report(request):
    """
    Phase 17 v3 (v3.17.305): software compliance audit. Joins
    `assets.SoftwarePolicy` rows against `integrations.RMMSoftware`
    inventory to surface:
      - **Deny violations**: software that matches a `deny` policy.
      - **Require gaps**: devices missing software required by a
        `require` policy.

    Tenant-scoped — staff sees all; org members see only their tree.
    """
    from assets.models import SoftwarePolicy
    from integrations.models import RMMSoftware, RMMDevice
    from collections import defaultdict

    # The RMM data rule (integrations.rmm_visibility): settled devices of
    # the customers this technician may see, minus denies and containment;
    # software is scoped by its device's customer. Until this release every
    # MSP staff member saw every customer here, whatever their client scope.
    from integrations.rmm_visibility import rmm_scope
    scope = rmm_scope(request.user)
    sw_filter = scope.q('device__')
    device_filter = scope.q()

    # MSP-wide (org=None) policies + org-scoped ones
    policies = list(SoftwarePolicy.objects.filter(is_active=True))
    deny = [p for p in policies if p.action == 'deny']
    require = [p for p in policies if p.action == 'require']

    deny_violations = []
    if deny:
        sw_qs = RMMSoftware.objects.filter(sw_filter).select_related(
            'device', 'device__organization')[:5000]
        for sw in sw_qs:
            for p in deny:
                if p.organization_id and p.organization_id != sw.device.organization_id:
                    continue
                if p.matches(sw.name):
                    deny_violations.append({
                        'software': sw.name,
                        'version': sw.version,
                        'device': sw.device.device_name,
                        'org': sw.device.organization.name,
                        'policy': p.name,
                        'severity': p.severity,
                    })

    require_gaps = []
    if require:
        # For each device, see which require-policies have no matching software
        devices = RMMDevice.objects.filter(device_filter).select_related(
            'organization')[:2000]
        for d in devices:
            installed = list(RMMSoftware.objects.filter(
                device=d).values_list('name', flat=True))
            for p in require:
                if p.organization_id and p.organization_id != d.organization_id:
                    continue
                if not any(p.matches(name) for name in installed):
                    require_gaps.append({
                        'device': d.device_name,
                        'org': d.organization.name,
                        'policy': p.name,
                        'severity': p.severity,
                        'missing': p.pattern,
                    })

    # Summary by severity
    by_sev = defaultdict(int)
    for r in deny_violations + require_gaps:
        by_sev[r['severity']] += 1

    return render(request, 'reports/software_compliance.html', {
        'deny_violations': deny_violations[:500],
        'require_gaps': require_gaps[:500],
        'totals': {
            'deny_count': len(deny_violations),
            'require_count': len(require_gaps),
            'policy_count': len(policies),
            'by_severity': dict(by_sev),
            # Summed here: a template filter argument that does not resolve
            # (no critical rows) raises instead of defaulting.
            'high_critical': by_sev['high'] + by_sev['critical'],
        },
    })


@login_required
@require_msp_wide_perm('tickets_view', legacy='staff')
@audited_export('report_export:ticket_aging_report')
def ticket_aging_report(request):
    """
    Phase 19 v1 (v3.17.257): ticket aging analytics. Bucket open
    tickets by age (created_at) into 5 standard ranges, surface a
    per-priority breakdown so dispatchers see where the queue is
    aging out.

    Buckets: 0-24h / 24-72h / 3-7d / 7-30d / 30+d.
    Tenant ACL: superuser/staff sees all; org members see their orgs.
    """
    from psa.models import Ticket
    from datetime import timedelta as _td
    from django.utils import timezone as _tz

    qs = Ticket.objects.filter(status__is_terminal=False).select_related(
        'organization', 'priority', 'status', 'queue', 'assigned_to',
    )
    qs = scope_report_qs(request, qs, 'organization')  # 117.4: client scope for MSP staff

    now = _tz.now()
    buckets = [
        ('0-24h', now - _td(hours=24), now),
        ('24-72h', now - _td(hours=72), now - _td(hours=24)),
        ('3-7d', now - _td(days=7), now - _td(hours=72)),
        ('7-30d', now - _td(days=30), now - _td(days=7)),
        ('30+d', None, now - _td(days=30)),
    ]

    rows = []
    by_priority = {}  # priority code -> bucket -> count
    bucket_totals = {b[0]: 0 for b in buckets}
    total_open = 0
    # 153.13: the open tickets are read once (priority code and creation
    # time) and bucketed here; was a count, a priority list and a recount
    # of every open ticket per bucket (15 queries). Same half-open ranges.
    # values_list avoids loading the full Ticket row + the select_related
    # FK clash with .only().
    open_rows = list(qs.order_by().values_list('priority__code', 'created_at'))  # unordered: the order is unused (153.87)
    all_open = len(open_rows)
    for label, ge, lt in buckets:
        codes = [code for code, created in open_rows
                 if created < lt and (ge is None or created >= ge)]
        bucket_count = len(codes)
        bucket_totals[label] = bucket_count
        total_open += bucket_count

        # Per-priority within this bucket.
        for code in codes:
            key = code or '—'
            by_priority.setdefault(key, {b[0]: 0 for b in buckets})
            by_priority[key][label] += 1

        rows.append({
            'bucket': label,
            'count': bucket_count,
            'pct': round(100 * bucket_count / max(all_open, 1), 1),
        })

    aged_tickets = qs.filter(created_at__lt=now - _td(days=7)).order_by('created_at')[:200]

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="ticket-aging.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Bucket'] + [b[0] for b in buckets])
        for code in sorted(by_priority):
            w.writerow([code] + [by_priority[code][b[0]] for b in buckets])
        w.writerow(['TOTAL'] + [bucket_totals[b[0]] for b in buckets])
        return resp

    return render(request, 'reports/ticket_aging.html', {
        'rows': rows,
        'by_priority': sorted(by_priority.items()),
        'bucket_labels': [b[0] for b in buckets],
        'bucket_totals': bucket_totals,
        'total_open': total_open,
        'aged_tickets': aged_tickets,
        'aged_count': aged_tickets.count() if hasattr(aged_tickets, 'count') else len(aged_tickets),
    })


@login_required
@require_msp_wide_perm('reports_view_sla', legacy='staff')
@audited_export('report_export:sla_forecast_report')
def sla_forecast_report(request):
    """
    Phase 19 v2 (v3.17.320): SLA forecasting. Predicts breach risk on
    open tickets BEFORE they breach. For each open ticket with
    `resolution_due_at` set, compute % of the SLA window already
    elapsed (now - created_at) / (due - created_at), classify into:
        ok        — < 60% elapsed
        at_risk   — 60–84% elapsed
        critical  — 85–99% elapsed
        breached  — already past due (>= 100%)
    Sort by descending risk so dispatchers triage the riskiest tickets
    first.

    Tenant ACL: superuser/staff sees all; org members see only their orgs.
    Optional `?format=csv` exports.
    """
    from psa.models import Ticket
    from django.utils import timezone as _tz

    qs = (Ticket.objects
          .filter(status__is_terminal=False, resolution_due_at__isnull=False)
          .select_related('organization', 'priority', 'status', 'queue',
                          'assigned_to'))

    qs = scope_report_qs(request, qs, 'organization')  # 117.4: client scope for MSP staff

    now = _tz.now()
    rows = []
    bucket_counts = {'ok': 0, 'at_risk': 0, 'critical': 0, 'breached': 0}
    for t in qs:
        # Use the ticket's start time as the SLA window anchor.
        anchor = t.created_at
        due = t.resolution_due_at
        if not anchor or not due or due <= anchor:
            continue
        # Working time on the ticket's SLA calendar (93.2).
        from psa.sla import pct_elapsed
        pct = float(pct_elapsed(t, now=now))
        if pct >= 100:
            risk = 'breached'
        elif pct >= 85:
            risk = 'critical'
        elif pct >= 60:
            risk = 'at_risk'
        else:
            risk = 'ok'
        bucket_counts[risk] += 1
        rows.append({
            'ticket': t,
            'ticket_id': t.id,
            'subject': t.subject,
            'org_name': t.organization.name if t.organization else '',
            'priority': getattr(t.priority, 'code', '') or '',
            'status': getattr(t.status, 'name', '') or '',
            'assigned_to': (t.assigned_to.username
                            if t.assigned_to else '—'),
            'created_at': anchor,
            'resolution_due_at': due,
            'pct_elapsed': round(pct, 1),
            'risk': risk,
        })

    # Sort: breached first (highest pct), then critical, at_risk, ok.
    risk_rank = {'breached': 0, 'critical': 1, 'at_risk': 2, 'ok': 3}
    rows.sort(key=lambda r: (risk_rank[r['risk']], -r['pct_elapsed']))

    summary = {
        'total': len(rows),
        'breached': bucket_counts['breached'],
        'critical': bucket_counts['critical'],
        'at_risk': bucket_counts['at_risk'],
        'ok': bucket_counts['ok'],
        'risk_total': (bucket_counts['breached']
                       + bucket_counts['critical']
                       + bucket_counts['at_risk']),
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="sla-forecast.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Ticket', 'Subject', 'Client', 'Priority', 'Status',
                    'Assigned to', 'Created', 'Due', '% elapsed', 'Risk'])
        for r in rows:
            w.writerow([r['ticket_id'], r['subject'], r['org_name'],
                        r['priority'], r['status'], r['assigned_to'],
                        r['created_at'].isoformat() if r['created_at'] else '',
                        r['resolution_due_at'].isoformat() if r['resolution_due_at'] else '',
                        r['pct_elapsed'], r['risk']])
        return resp

    return render(request, 'reports/sla_forecast.html', {
        'rows': rows[:500],
        'summary': summary,
    })


@login_required
@require_msp_wide_perm('reports_view_financial', legacy='staff')
@audited_export('report_export:quote_conversion_report')
def quote_conversion_report(request):
    """
    Phase 19 v3 (v3.17.321): quote conversion tracking. For sales pipeline
    visibility — within a configurable window (default 90 days), show:
        * Total quotes created
        * Quotes accepted (status=accepted)
        * Quotes converted to invoice (linked via Invoice.source_quote)
        * Acceptance rate, conversion rate
        * Aggregated quoted-vs-invoiced dollars
        * Per-creator (sales rep / source_user_role proxy) breakdown via
          `created_by` user

    Tenant ACL: staff/superuser only — sales metric is MSP-internal.
    Window via `?days=N` (default 90, max 365). CSV export via `?format=csv`.
    """
    from psa.models import Quote, Invoice
    from datetime import timedelta as _td
    from decimal import Decimal as _D
    from django.utils import timezone as _tz
    from collections import defaultdict

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Quote conversion is staff-only')

    try:
        days = int(request.GET.get('days') or 90)
    except (TypeError, ValueError):
        days = 90
    days = max(1, min(days, 365))
    cutoff = _tz.now() - _td(days=days)

    qs = scope_report_qs(request, Quote.objects.filter(created_at__gte=cutoff)  # 117.4
                         .select_related('client_org', 'created_by'), 'client_org')

    # Quotes converted = those with at least one Invoice that points back
    # via Invoice.source_quote.
    converted_quote_ids = set(Invoice.objects
                              .filter(source_quote__created_at__gte=cutoff,
                                      source_quote__isnull=False,
                                      source_quote__in=qs)
                              .values_list('source_quote_id', flat=True))
    invoiced_total_by_quote = defaultdict(_D)
    for inv in (Invoice.objects.filter(source_quote_id__in=converted_quote_ids)
                .values('source_quote_id', 'total')):
        invoiced_total_by_quote[inv['source_quote_id']] += _D(str(inv['total'] or 0))

    # Per-creator breakdown.
    by_creator = defaultdict(lambda: {
        'creator': '',
        'quotes': 0,
        'accepted': 0,
        'converted': 0,
        'quoted_total': _D('0'),
        'invoiced_total': _D('0'),
    })

    total_quotes = 0
    total_accepted = 0
    total_converted = 0
    total_quoted_amount = _D('0')
    total_invoiced_amount = _D('0')

    for q in qs:
        creator_key = q.created_by.username if q.created_by else '—'
        bucket = by_creator[creator_key]
        bucket['creator'] = creator_key
        bucket['quotes'] += 1
        total_quotes += 1
        bucket['quoted_total'] += _D(str(q.total or 0))
        total_quoted_amount += _D(str(q.total or 0))
        if q.status == 'accepted':
            bucket['accepted'] += 1
            total_accepted += 1
        if q.id in converted_quote_ids:
            bucket['converted'] += 1
            total_converted += 1
            invoiced = invoiced_total_by_quote.get(q.id, _D('0'))
            bucket['invoiced_total'] += invoiced
            total_invoiced_amount += invoiced

    rows = []
    for c, b in by_creator.items():
        accept_pct = (100.0 * b['accepted'] / b['quotes']) if b['quotes'] else 0
        conv_pct = (100.0 * b['converted'] / b['quotes']) if b['quotes'] else 0
        rows.append({
            **b,
            'accept_pct': round(accept_pct, 1),
            'conversion_pct': round(conv_pct, 1),
        })
    rows.sort(key=lambda r: -r['quotes'])

    summary = {
        'days': days,
        'total_quotes': total_quotes,
        'total_accepted': total_accepted,
        'total_converted': total_converted,
        'total_quoted_amount': total_quoted_amount,
        'total_invoiced_amount': total_invoiced_amount,
        'accept_pct': round(
            100.0 * total_accepted / total_quotes, 1) if total_quotes else 0,
        'conversion_pct': round(
            100.0 * total_converted / total_quotes, 1) if total_quotes else 0,
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="quote-conversion.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Creator', 'Quotes', 'Accepted', 'Converted',
                    'Accept %', 'Conv %', 'Quoted total', 'Invoiced total'])
        for r in rows:
            w.writerow([r['creator'], r['quotes'], r['accepted'], r['converted'],
                        r['accept_pct'], r['conversion_pct'],
                        str(r['quoted_total']), str(r['invoiced_total'])])
        w.writerow(['TOTAL', summary['total_quotes'], summary['total_accepted'],
                    summary['total_converted'], summary['accept_pct'],
                    summary['conversion_pct'],
                    str(summary['total_quoted_amount']),
                    str(summary['total_invoiced_amount'])])
        return resp

    return render(request, 'reports/quote_conversion.html', {
        'rows': rows,
        'summary': summary,
    })


@login_required
@audited_export('report_export:kpi_dashboard')
def kpi_dashboard(request):
    """
    Phase 19 v4 (v3.17.322): KPI dashboard. A read-only single-page
    grid of widgets that pulls live numbers from existing model
    queries — no new model needed.

    Widgets surfaced:
        * open_ticket_count             — non-terminal ticket count
        * mean_open_ticket_age_hours    — avg(now - created_at) over open
        * weekly_closed_count           — tickets that became terminal
                                           in the last 7 days (via resolved_at)
        * sla_breach_count_30d          — tickets with sla_breached_resolution
                                           within last 30 days
        * mrr_total                     — same calc as mrr_forecast_report
        * arr_total                     — mrr * 12

    Tenant ACL: superuser/staff sees MSP-wide; org members get scoped to
    their orgs (MRR widgets are zeroed for non-staff because contracts
    are MSP-internal).
    """
    from psa.models import Ticket, Contract
    from datetime import timedelta as _td
    from decimal import Decimal as _D
    from django.utils import timezone as _tz

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))

    now = _tz.now()
    week_ago = now - _td(days=7)
    month_ago = now - _td(days=30)

    # Open tickets (non-terminal)
    open_qs = Ticket.objects.filter(status__is_terminal=False)
    open_qs = scope_report_qs(request, open_qs, 'organization')  # 117.4: client scope for MSP staff
    open_count = open_qs.count()

    # Mean open ticket age in hours
    if open_count:
        total_seconds = sum(
            (now - t).total_seconds()
            for t in open_qs.order_by().values_list('created_at', flat=True)  # unordered: the order is unused (153.87)
            if t is not None
        )
        mean_age_hours = round(total_seconds / open_count / 3600.0, 1)
    else:
        mean_age_hours = 0.0

    # Closed in the last 7 days (tickets that hit a terminal status)
    weekly_closed_qs = Ticket.objects.filter(
        status__is_terminal=True, resolved_at__gte=week_ago)
    weekly_closed_qs = scope_report_qs(request, weekly_closed_qs, 'organization')  # 117.4: client scope for MSP staff
    weekly_closed_count = weekly_closed_qs.count()

    # SLA breach count last 30 days (resolution breach flag set on tickets
    # touched in the window)
    breach_qs = Ticket.objects.filter(
        sla_breached_resolution=True, updated_at__gte=month_ago)
    breach_qs = scope_report_qs(request, breach_qs, 'organization')  # 117.4: client scope for MSP staff
    sla_breach_count = breach_qs.count()

    # MRR / ARR — staff only
    mrr_total = _D('0')
    arr_total = _D('0')
    contract_count = 0
    # Recurring revenue is a financial figure: the financial flag, not just
    # being MSP staff (a Level 1 technician's global role leaves it out).
    show_money = is_staff and has_msp_wide_perm(
        request.user, 'reports_view_financial', legacy='staff')
    if show_money:
        contracts = scope_report_qs(request, Contract.objects.filter(status='active')
                                    .exclude(billing_frequency='none'), 'client_org')  # 117.4
        for c in contracts:
            amount = c.effective_recurring_amount
            if amount <= 0:
                continue
            if c.billing_frequency == 'monthly':
                mrr_total += amount
            elif c.billing_frequency == 'quarterly':
                mrr_total += (amount / _D('3'))
            elif c.billing_frequency == 'yearly':
                mrr_total += (amount / _D('12'))
            contract_count += 1
        mrr_total = mrr_total.quantize(_D('0.01'))
        arr_total = (mrr_total * _D('12')).quantize(_D('0.01'))

    widgets = {
        'open_ticket_count': open_count,
        'mean_open_ticket_age_hours': mean_age_hours,
        'weekly_closed_count': weekly_closed_count,
        'sla_breach_count_30d': sla_breach_count,
        'mrr_total': mrr_total,
        'arr_total': arr_total,
        'contract_count': contract_count,
        'is_staff_view': show_money,  # gates the MRR/ARR cards and export rows
    }

    fmt = (request.GET.get('format') or '').lower()
    if fmt == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="kpi-dashboard.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Metric', 'Value'])
        for k, v in widgets.items():
            w.writerow([k, v])
        return resp
    if fmt == 'pdf':
        # v3.17.326 — Phase 19 v8 PDF export.
        from ..pdf_export import render_pdf
        kpis = [
            {'label': 'OPEN TICKETS', 'value': str(widgets['open_ticket_count'])},
            {'label': 'MEAN OPEN AGE',
             'value': f"{widgets['mean_open_ticket_age_hours']}h"},
            {'label': 'CLOSED LAST 7d',
             'value': str(widgets['weekly_closed_count'])},
            {'label': 'SLA BREACHES (30d)',
             'value': str(widgets['sla_breach_count_30d'])},
        ]
        if widgets['is_staff_view']:
            kpis += [
                {'label': 'MRR', 'value': f"${float(widgets['mrr_total']):,.0f}"},
                {'label': 'ARR', 'value': f"${float(widgets['arr_total']):,.0f}"},
            ]
        return render_pdf(
            title='KPI Dashboard',
            subtitle='Live operational metrics snapshot.',
            kpis=kpis, tables=[],
            filename='kpi-dashboard.pdf')

    return render(request, 'reports/kpi_dashboard.html', {
        'widgets': widgets,
    })


@login_required
@require_msp_wide_perm('reports_view_capacity', legacy='staff')
@audited_export('report_export:operational_metrics_report')
def operational_metrics_report(request):
    """
    Phase 19 v5 (v3.17.323): operational metrics. Per-window aggregates
    that drive ops-team performance reviews:

      * Mean time to first response — avg of (first_response_at - created_at)
        on tickets that received their first response within the window
      * Mean time to resolution — avg of (resolved_at - created_at) on
        tickets resolved within the window
      * First-touch resolution rate — % of resolved-this-window tickets
        whose ONLY non-system comment was the resolution itself (i.e.
        no back-and-forth)
      * Queue depth distribution — current open count per queue
      * Age distribution — same buckets as ticket-aging report

    Tenant ACL: superuser/staff sees all; org members see only their orgs.
    Window via `?days=N` (default 30, capped 1–365).
    """
    from psa.models import Ticket, TicketComment
    from datetime import timedelta as _td
    from django.utils import timezone as _tz
    from django.db.models import Count, Q

    try:
        days = int(request.GET.get('days') or 30)
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(days, 365))

    now = _tz.now()
    cutoff = now - _td(days=days)

    # 117.4: the viewer's customers (client scope for MSP staff).
    _scope_ids = report_scope_ids(request)
    org_filter = Q() if _scope_ids is None else Q(organization_id__in=_scope_ids)

    # Mean time to first response
    fr_qs = Ticket.objects.filter(org_filter, first_response_at__isnull=False,
                                   first_response_at__gte=cutoff)
    total_fr_seconds = 0
    fr_count = 0
    for created, fr in fr_qs.order_by().values_list('created_at', 'first_response_at'):  # unordered: the order is unused (153.87)
        if created and fr and fr >= created:
            total_fr_seconds += (fr - created).total_seconds()
            fr_count += 1
    mttr_response_hours = round(total_fr_seconds / fr_count / 3600.0, 2) if fr_count else 0

    # Mean time to resolution
    res_qs = Ticket.objects.filter(org_filter, resolved_at__isnull=False,
                                    resolved_at__gte=cutoff)
    total_res_seconds = 0
    res_count = 0
    res_ticket_ids = []
    for tid, created, res in res_qs.order_by().values_list('id', 'created_at', 'resolved_at'):  # unordered: the order is unused (153.87)
        if created and res and res >= created:
            total_res_seconds += (res - created).total_seconds()
            res_count += 1
            res_ticket_ids.append(tid)
    mttr_resolution_hours = round(total_res_seconds / res_count / 3600.0, 2) if res_count else 0

    # First-touch resolution: of tickets resolved in the window, those that
    # had at most ONE non-system, non-internal "outbound" comment (the
    # resolution comment itself). Approximate by counting non-system
    # comments per resolved ticket — <=1 = first-touch.
    ftr_count = 0
    if res_ticket_ids:
        comment_counts = (TicketComment.objects
                          .filter(ticket_id__in=res_ticket_ids, is_system=False)
                          .values('ticket_id')
                          .annotate(c=Count('id')))
        # Map ticket_id -> count
        cmap = {row['ticket_id']: row['c'] for row in comment_counts}
        for tid in res_ticket_ids:
            # 0 or 1 non-system comments = first-touch
            if cmap.get(tid, 0) <= 1:
                ftr_count += 1
    ftr_pct = round(100.0 * ftr_count / res_count, 1) if res_count else 0

    # Queue depth distribution (current open)
    qdepth = (Ticket.objects.filter(org_filter, status__is_terminal=False)
              .values('queue__name')
              .annotate(c=Count('id')).order_by('-c'))
    queue_rows = [{'queue': r['queue__name'] or '—', 'open': r['c']}
                  for r in qdepth]

    # Age distribution buckets (current open)
    open_qs = Ticket.objects.filter(org_filter, status__is_terminal=False)
    age_buckets = {'0-24h': 0, '24-72h': 0, '3-7d': 0, '7-30d': 0, '30+d': 0}
    for ct in open_qs.order_by().values_list('created_at', flat=True):  # unordered: the order is unused (153.87)
        if not ct:
            continue
        age_h = (now - ct).total_seconds() / 3600.0
        if age_h < 24:
            age_buckets['0-24h'] += 1
        elif age_h < 72:
            age_buckets['24-72h'] += 1
        elif age_h < 24 * 7:
            age_buckets['3-7d'] += 1
        elif age_h < 24 * 30:
            age_buckets['7-30d'] += 1
        else:
            age_buckets['30+d'] += 1

    summary = {
        'days': days,
        'mttr_response_hours': mttr_response_hours,
        'mttr_resolution_hours': mttr_resolution_hours,
        'fr_count': fr_count,
        'res_count': res_count,
        'ftr_count': ftr_count,
        'ftr_pct': ftr_pct,
        'open_count': sum(age_buckets.values()),
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="operational-metrics.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Metric', 'Value'])
        w.writerow(['Window days', days])
        w.writerow(['Mean time to first response (h)', mttr_response_hours])
        w.writerow(['Mean time to resolution (h)', mttr_resolution_hours])
        w.writerow(['First responses counted', fr_count])
        w.writerow(['Resolutions counted', res_count])
        w.writerow(['First-touch resolution count', ftr_count])
        w.writerow(['First-touch resolution %', ftr_pct])
        w.writerow([])
        w.writerow(['Queue', 'Open'])
        for q in queue_rows:
            w.writerow([q['queue'], q['open']])
        w.writerow([])
        w.writerow(['Age bucket', 'Open'])
        for k, v in age_buckets.items():
            w.writerow([k, v])
        return resp

    return render(request, 'reports/operational_metrics.html', {
        'summary': summary,
        'queue_rows': queue_rows,
        'age_buckets': age_buckets,
    })


@login_required
@require_msp_wide_perm('reports_view_dashboards', legacy='staff')
@audited_export('report_export:workflow_performance_report')
def workflow_performance_report(request):
    """
    Phase 19 v6 (v3.17.324): workflow performance analytics. Rolls up
    every active `WorkflowRule` with its `fire_count`, `last_fired_at`,
    `last_error` to surface:
        * Top-firing rules (potentially overactive — review for noise)
        * Rules with errors (broken / mis-configured)
        * Distribution by trigger type
        * Distribution by organization (rules can be MSP-wide or per-org)

    Tenant ACL: staff/superuser only — workflow administration is an
    MSP-internal concern. Optional `?format=csv`.
    """
    from psa.models import WorkflowRule
    from collections import defaultdict

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Workflow analytics is staff-only')

    from psa.workflow_access import visible_rules
    # A technician with a narrowed client scope sees only their customers'
    # rules and the MSP-wide ones (roadmap 51.23).
    qs = visible_rules(WorkflowRule.objects.filter(is_active=True)
                       .select_related('organization'), request.user)

    rows = []
    by_trigger = defaultdict(lambda: {'count': 0, 'fires': 0, 'errors': 0})
    total_fires = 0
    error_count = 0
    org_count_seen = set()

    for r in qs:
        has_error = bool(r.last_error)
        rows.append({
            'id': r.id,
            'name': r.name,
            'trigger': r.trigger,
            'trigger_display': r.get_trigger_display(),
            'organization': r.organization.name if r.organization else 'MSP-wide',
            'fire_count': r.fire_count,
            'last_fired_at': r.last_fired_at,
            'last_error': r.last_error or '',
            'has_error': has_error,
            'fire_once_per_ticket': r.fire_once_per_ticket,
        })
        total_fires += r.fire_count
        if has_error:
            error_count += 1
        bt = by_trigger[r.trigger]
        bt['count'] += 1
        bt['fires'] += r.fire_count
        if has_error:
            bt['errors'] += 1
        org_count_seen.add(r.organization_id)

    # Sort: highest fire_count first; rules with errors break ties to the top.
    rows.sort(key=lambda r: (-r['fire_count'], not r['has_error']))

    # By-trigger distribution sorted by fires descending
    trigger_rows = []
    for trig, b in by_trigger.items():
        trigger_rows.append({
            'trigger': trig,
            'count': b['count'],
            'fires': b['fires'],
            'errors': b['errors'],
        })
    trigger_rows.sort(key=lambda r: -r['fires'])

    summary = {
        'rule_count': len(rows),
        'total_fires': total_fires,
        'error_count': error_count,
        'error_pct': round(100.0 * error_count / len(rows), 1) if rows else 0,
        'org_count': len([o for o in org_count_seen if o is not None]),
        'msp_wide_count': sum(1 for r in rows if r['organization'] == 'MSP-wide'),
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="workflow-performance.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['Rule', 'Trigger', 'Organization', 'Fires',
                    'Last fired', 'Has error', 'Error message'])
        for r in rows:
            w.writerow([r['name'], r['trigger'], r['organization'],
                        r['fire_count'],
                        r['last_fired_at'].isoformat() if r['last_fired_at'] else '',
                        'yes' if r['has_error'] else 'no',
                        r['last_error']])
        return resp

    return render(request, 'reports/workflow_performance.html', {
        'rows': rows,
        'trigger_rows': trigger_rows,
        'summary': summary,
    })


@login_required
@require_msp_wide_perm('reports_view_dashboards', legacy='staff')
@audited_export('report_export:trends_report')
def trends_report(request):
    """
    Phase 19 v7 (v3.17.325): trend analysis + capacity forecasting.
    Combines two sub-bullets:

      Trends section — month-by-month time series for the last 12 months:
        * Tickets opened (count by created_at month)
        * Tickets resolved (count by resolved_at month)
        * MRR added (sum of new active contracts' monthly equivalent)

      Capacity section — per-tech load vs target:
        * Open ticket count assigned to each user
        * Configured `BillableTarget.target_hours_per_week`
        * Utilization proxy: open_count / target_hours (load ratio)

    Tenant ACL: staff/superuser only — capacity + MRR data is MSP-internal.
    """
    from psa.models import Ticket, Contract
    from resourcing.models import BillableTarget
    from datetime import date as _date
    from decimal import Decimal as _D
    from collections import defaultdict
    from django.db.models import Count
    from dateutil.relativedelta import relativedelta as _rd

    is_staff = (request.user.is_superuser
                or getattr(request, 'is_staff_user', False))
    if not is_staff:
        from django.http import Http404
        raise Http404('Trends + capacity report is staff-only')

    today = _date.today().replace(day=1)
    months = []
    for i in range(11, -1, -1):  # 12 months oldest first
        m = today - _rd(months=i)
        months.append(m)

    # Per-month opened/resolved counts
    opened_by_month = defaultdict(int)
    resolved_by_month = defaultdict(int)
    cutoff = months[0]
    cutoff_dt = cutoff
    # 117.4: the viewer's customers only (client scope for MSP staff).
    scoped_tickets = scope_report_qs(request, Ticket.objects.all(), 'organization')
    for ct in scoped_tickets.filter(created_at__date__gte=cutoff_dt).values_list(
            'created_at', flat=True):
        if ct:
            key = timezone.localtime(ct).strftime('%Y-%m')
            opened_by_month[key] += 1
    for rt in scoped_tickets.filter(resolved_at__date__gte=cutoff_dt).values_list(
            'resolved_at', flat=True):
        if rt:
            key = timezone.localtime(rt).strftime('%Y-%m')
            resolved_by_month[key] += 1

    # MRR added per month — sum of new active contracts' monthly equiv
    mrr_added_by_month = defaultdict(lambda: _D('0'))
    contracts = scope_report_qs(request, Contract.objects.filter(status='active',
                                                                 start_date__gte=cutoff_dt)
                                .exclude(billing_frequency='none'), 'client_org')
    for c in contracts:
        amount = c.effective_recurring_amount
        if amount <= 0:
            continue
        if c.billing_frequency == 'monthly':
            mrr = amount
        elif c.billing_frequency == 'quarterly':
            mrr = (amount / _D('3'))
        elif c.billing_frequency == 'yearly':
            mrr = (amount / _D('12'))
        else:
            continue
        key = c.start_date.strftime('%Y-%m')
        mrr_added_by_month[key] += mrr

    trend_rows = []
    for m in months:
        key = m.strftime('%Y-%m')
        trend_rows.append({
            'month': key,
            'opened': opened_by_month.get(key, 0),
            'resolved': resolved_by_month.get(key, 0),
            'mrr_added': mrr_added_by_month.get(key, _D('0')).quantize(_D('0.01')),
        })

    # Capacity section — per-assigned-tech open count vs BillableTarget
    open_assignments = (scoped_tickets.filter(
                            status__is_terminal=False,
                            assigned_to__isnull=False)
                        .values('assigned_to', 'assigned_to__username')
                        .annotate(open_count=Count('id'))
                        .order_by('-open_count'))

    targets_by_user = {bt.user_id: bt.target_hours_per_week
                       for bt in BillableTarget.objects.filter(is_active=True)}

    capacity_rows = []
    for row in open_assignments:
        target = targets_by_user.get(row['assigned_to'])
        load_ratio = None
        if target and target > 0:
            # rough proxy: 1 open ticket ≈ 2 hours work (industry rule of thumb)
            load_ratio = round(float(row['open_count']) * 2.0 / float(target) * 100, 1)
        capacity_rows.append({
            'username': row['assigned_to__username'],
            'open_count': row['open_count'],
            'target_hours': target,
            'load_ratio_pct': load_ratio,
            'over_target': bool(load_ratio and load_ratio > 100),
        })

    # Trend totals
    summary = {
        'total_opened_12m': sum(r['opened'] for r in trend_rows),
        'total_resolved_12m': sum(r['resolved'] for r in trend_rows),
        'total_mrr_added_12m': sum((r['mrr_added'] for r in trend_rows), _D('0')),
        'capacity_users': len(capacity_rows),
        'capacity_over_target': sum(1 for r in capacity_rows if r['over_target']),
    }

    if (request.GET.get('format') or '').lower() == 'csv':
        from django.http import HttpResponse as _HR
        resp = _HR(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="trends-capacity.csv"'
        w = csv_safe.writer(resp)
        w.writerow(['# Trends'])
        w.writerow(['Month', 'Opened', 'Resolved', 'MRR added'])
        for r in trend_rows:
            w.writerow([r['month'], r['opened'], r['resolved'], str(r['mrr_added'])])
        w.writerow([])
        w.writerow(['# Capacity'])
        w.writerow(['User', 'Open tickets', 'Target h/wk', 'Load %'])
        for r in capacity_rows:
            w.writerow([r['username'], r['open_count'],
                        r['target_hours'] if r['target_hours'] is not None else '',
                        r['load_ratio_pct'] if r['load_ratio_pct'] is not None else ''])
        return resp

    return render(request, 'reports/trends.html', {
        'trend_rows': trend_rows,
        'capacity_rows': capacity_rows,
        'summary': summary,
    })
