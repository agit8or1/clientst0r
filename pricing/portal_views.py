"""Customer portal: the customer's plans, agreements and backup status
(roadmap 75.2). Mounted at /portal/billing/services/ (portal namespace).

Access: the portal's rules (portal_required: signed in, an active membership
in a portal-enabled customer, the customer switcher) plus the billing-contact
role flag, as the portal invoices (payments.portal_views.billing_required).
Everything is scoped to the active portal customer. Only customer-facing data
is rendered: plan names, the customer's own prices, customer-visible items and
entitlements, agreement terms, and backup job results. Never internal cost,
margin, notes, rate cards or another customer's rows (75.5).
"""
from __future__ import annotations

from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone

from payments.portal_views import billing_required

# A job whose last success is older than this is shown as overdue unless the
# job has its own expected interval.
DEFAULT_BACKUP_HOURS = 26


def _backup_rows(org):
    try:
        from backup_monitoring.models import BackupJob
    except Exception:  # noqa: BLE001 - app not installed
        return None
    now = timezone.now()
    rows = []
    for job in BackupJob.objects.filter(organization=org).select_related('connection').order_by('name')[:200]:
        hours = job.expected_interval_hours or DEFAULT_BACKUP_HOURS
        if job.last_success_at is None:
            state = 'never'
        elif job.last_status in ('failed', 'missed'):
            state = 'failed'
        elif job.last_success_at < now - timedelta(hours=hours):
            state = 'overdue'
        elif job.last_status == 'warning':
            state = 'warning'
        else:
            state = 'ok'
        rows.append({'name': job.name, 'schedule': job.schedule, 'last_run_at': job.last_run_at,
                     'last_success_at': job.last_success_at, 'last_status': job.last_status, 'state': state,
                     # When the backup data last arrived: shown so stale data is never read as current.
                     'synced_at': max([t for t in (job.connection.last_ingest_at, job.connection.last_poll_at)
                                       if t is not None], default=None)})
    return rows


@billing_required
def services(request):
    from pricing.models import ClientServicePlan
    from psa.models import Contract
    org = request.portal_membership.organization
    today = timezone.localdate()
    subs = list(ClientServicePlan.objects.filter(client_org=org, status__in=('pending', 'active'))
                .select_related('plan').order_by('role', 'plan__name'))
    plans = []
    for s in subs:
        plan = s.plan
        plans.append({
            'name': plan.name, 'is_addon': s.role == ClientServicePlan.ROLE_ADDON, 'status': s.get_status_display(),
            'start_date': s.start_date, 'end_date': s.end_date, 'currency': plan.currency,
            'monthly_price': s.effective('monthly_price'), 'per_user_price': s.effective('per_user_price'),
            'per_device_price': s.effective('per_device_price'), 'users': s.users, 'devices': s.devices,
            'included_hours': plan.included_support_hours,
            'items': [pi for pi in plan.plan_items.select_related('item').order_by('sort_order', 'pk')
                      if pi.item.customer_visible],
            'entitlements': list(plan.entitlements.filter(customer_visible=True).order_by('sort_order', 'pk')),
        })
    contracts = list(Contract.objects.filter(client_org=org, status='active').select_related('service_plan')
                     .order_by('name'))
    agreements = []
    for c in contracts:
        if c.end_date and c.end_date < today:
            continue
        agreements.append({
            'name': c.name, 'plan': c.service_plan.name if c.service_plan_id else '',
            'term': c.term_label, 'start_date': c.start_date, 'end_date': c.end_date,
            'frequency': c.get_billing_frequency_display() if c.billing_frequency != 'none' else '',
            'next_billing_date': c.next_billing_date if c.billing_frequency != 'none' else None,
            'amount': c.effective_recurring_amount if c.billing_frequency != 'none' else None,
            'included_hours': c.total_hours or None,
            'hours_remaining': c.effective_hours_remaining() if c.total_hours else None,
            'payment_terms_days': c.payment_terms_days,
            'inclusions': c.inclusions, 'exclusions': c.exclusions,
            'services': [b for b in c.bundle_items.all()] if c.bill_bundle_items else [],
        })
    return render(request, 'pricing/portal_services.html', {
        'organization': org, 'plans': plans, 'agreements': agreements, 'backups': _backup_rows(org),
    })
