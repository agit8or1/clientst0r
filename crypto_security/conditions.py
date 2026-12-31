"""The conditions that raise an alert at one customer (158). Reads only.

A certificate that ends soon is reported by website monitoring and is not repeated here.
"""
from __future__ import annotations

from collections import namedtuple
from datetime import date, timedelta

from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone

from . import readiness, snapshots
from .models import (
    CollectionAuthorization,
    CryptoException,
    CryptoRecord,
    CustomerRequest,
    Estimate,
    Finding,
    ImportRun,
    MigrationPlan,
    PeerState,
    Snapshot,
)

Found = namedtuple('Found', 'code key severity text path')
SOON, RECENT = timedelta(days=30), timedelta(days=7)
DEADLINE = timedelta(days=90)
SERIOUS = ('critical', 'high')
LABELS = {
    'finding_new': 'New serious finding', 'finding_reopened': 'A settled finding is back', 'finding_verified': 'Finding resolved',
    'deadline': 'Policy date comes near', 'overdue': 'Policy date passed', 'exception_ends': 'Exception ends',
    'scope_ends': 'Authorization ends', 'stale': 'Evidence has expired', 'uncovered': 'Assets without evidence',
    'import_failed': 'Import failed', 'vendor_unsupported': 'Vendor does not support it', 'vendor_ends': 'Vendor support ends',
    'vendor_upgrade': 'Vendor offers an upgrade', 'plan_late': 'Plan is late', 'plan_budget': 'Budget exceeded',
    'customer_answer': 'Customer answered', 'changed': 'Configuration changed', 'standard_new': 'Standard was updated',
    'exports': 'Many downloads', 'application': 'Connected application has a problem',
}


def _url(name, org, *args):
    return reverse(f'crypto_security:{name}', args=[org.pk, *args])


def _findings(org, now):
    recent = now - RECENT
    for row in Finding.objects.filter(organization=org).filter(
            Q(status__in=('new', 'reopened'), level__in=SERIOUS) | Q(status='resolved', resolved_at__gte=recent)):
        path = _url('finding_detail', org, row.number)
        if row.status == 'resolved':
            yield Found('finding_verified', f'verified:{row.pk}:{row.resolved_at:%Y%m%d}', 'notice',
                        f'{row} was resolved, as current evidence shows.', path)
        else:
            code = 'finding_new' if row.status == 'new' else 'finding_reopened'
            yield Found(code, f'{code}:{row.pk}:{row.level}', 'urgent' if row.level == 'critical' else 'notice',
                        f'{row} ({row.get_level_display().lower()})', path)


def _deadlines(org, now):
    today = timezone.localdate(now)
    rows = Finding.objects.filter(organization=org, deadline__lte=today + DEADLINE).exclude(
        status__in=[*Finding.CLOSED, 'accepted_risk'])
    for row in rows:
        late = row.deadline < today
        yield Found('overdue' if late else 'deadline', f'{"overdue" if late else "deadline"}:{row.pk}:{row.deadline}',
                    'urgent' if late else 'notice',
                    f'{row}: the policy date {"was" if late else "is"} {row.deadline}.', _url('finding_detail', org, row.number))


def _endings(org, now):
    today = timezone.localdate(now)
    for row in CryptoException.objects.filter(organization=org, status=CryptoException.APPROVED,
                                              expires_on__lte=today + SOON).select_related('finding'):
        yield Found('exception_ends', f'exception:{row.pk}', 'notice', f'The exception for {row.finding} ends on {row.expires_on}.',
                    _url('finding_detail', org, row.finding.number))
    for row in CollectionAuthorization.objects.filter(organization=org, status=CollectionAuthorization.APPROVED,
                                                      expires_at__gt=now, expires_at__lte=now + SOON):
        yield Found('scope_ends', f'scope:{row.pk}', 'notice',
                    f'The authorization for {row.get_source_display()} ends on {timezone.localdate(row.expires_at)}.',
                    _url('scope_detail', org, row.pk))


def _evidence(org, now):
    count = CryptoRecord.objects.filter(organization=org, retired_at=None, current__fresh_until__lte=now).count()
    if count:
        yield Found('stale', 'stale', 'notice', f'The evidence of {count} record(s) has expired.', _url('inventory', org))
    for run in ImportRun.objects.filter(organization=org, status=ImportRun.FAILED, created_at__gte=now - RECENT):
        yield Found('import_failed', f'import:{run.pk}', 'notice', f'The import of {run.filename} failed.',
                    _url('import_run', org, run.pk))


def _product(org, product, today):
    path = reverse('crypto_security:vendor_detail', args=[product.pk])
    if product.available:
        yield Found('vendor_upgrade', f'upgrade:{product.pk}:{product.status}', 'notice',
                    f'{product}: post-quantum support is stated as "{product.get_status_display()}", and it is not in use yet.', path)
    elif product.status == 'unsupported':
        yield Found('vendor_unsupported', f'unsupported:{product.pk}', 'notice',
                    f'{product} does not support post-quantum algorithms, says the vendor.', path)
    if product.end_of_support and product.end_of_support <= today + DEADLINE:
        yield Found('vendor_ends', f'support:{product.pk}:{product.end_of_support}', 'notice',
                    f'{product}: vendor support ends on {product.end_of_support}.', path)


def _readiness(org, now):
    report = readiness.report(org, now)
    without = report['coverage']['without']
    if without:
        yield Found('uncovered', 'uncovered', 'notice', f'{without} asset(s) have no current evidence.', _url('readiness', org))
    products = {row['vendor'].pk: row['vendor'] for row in report['places'] if row['vendor'] and row['remaining']}
    for product in products.values():
        yield from _product(org, product, timezone.localdate(now))


def _late(plan, today):
    ids = [work['finding'] for phase in plan.approved_plan['phases'] for work in phase['work']
           if date.fromisoformat(work['on']) < today]
    return Finding.objects.filter(pk__in=ids).exclude(status__in=[*Finding.CLOSED, 'accepted_risk']).count()


def _planned(plan):
    return [work['finding'] for phase in plan.approved_plan['phases'] for work in phase['work']]


def _plans(org, now):
    for plan in MigrationPlan.objects.filter(organization=org, status=MigrationPlan.APPROVED).exclude(approved_plan=None):
        late, path = _late(plan, timezone.localdate(now)), _url('plan_detail', org, plan.pk)
        if late:
            yield Found('plan_late', f'late:{plan.pk}', 'notice', f'{plan.name}: {late} item(s) are past their planned date.', path)
        spent = Estimate.objects.filter(finding__in=_planned(plan)).aggregate(Sum('actual_cost'))['actual_cost__sum']
        if plan.budget is not None and spent is not None and spent > plan.budget:
            # No amounts: not everyone who gets alerts may see costs.
            yield Found('plan_budget', f'budget:{plan.pk}', 'notice', f'{plan.name}: the costs are above the budget.', path)


def _answers(org, now):
    for row in CustomerRequest.objects.filter(organization=org, answered_at__gte=now - RECENT):
        yield Found('customer_answer', f'answer:{row.pk}', 'notice', f'{row.title}: {row.get_status_display().lower()}.',
                    _url('request_list', org))


def _changes(org, now):
    last = list(Snapshot.objects.filter(organization=org).select_related('content')[:2])
    if len(last) == 2 and last[0].content_id != last[1].content_id and last[0].taken_at >= now - RECENT:
        count = len(snapshots.compare(last[1], last[0])['changed'])
        if count:
            yield Found('changed', f'changed:{last[0].pk}', 'notice', f'{count} record(s) changed since the assessment before.',
                        _url('history', org))


def _applications(org, now):
    for row in PeerState.objects.filter(organization=org).filter(
            Q(health__in=('degraded', 'failed')) | Q(collection__in=('partial', 'failed'))).select_related('connection'):
        yield Found('application', f'application:{row.pk}:{row.health}:{row.collection}', 'notice',
                    f'{row.connection.remote_display_name} reports a problem with collecting.', _url('peer_list', org))


CHECKS = (_findings, _deadlines, _endings, _evidence, _readiness, _plans, _answers, _changes, _applications)


def of_customer(org, now):
    for check in CHECKS:
        yield from check(org, now)


# --- the installation ----------------------------------------------------------------

MANY_DOWNLOADS = 25


def of_install(now):
    from audit.models import AuditLog

    from .models import StandardVersion
    for row in StandardVersion.objects.filter(status=StandardVersion.PROPOSED):
        yield Found('standard_new', f'standard:{row.pk}', 'notice', f'A new version of a policy waits for a decision: {row}.',
                    reverse('crypto_security:policy_detail', args=[row.pk]))
    busy = AuditLog.objects.filter(timestamp__gte=now - timedelta(days=1), extra_data__event__in=(
        'crypto_report_downloaded', 'crypto_inventory_exported')).values('username').annotate(n=Count('pk')).filter(
            n__gt=MANY_DOWNLOADS).order_by('username')
    for row in busy:
        yield Found('exports', f'exports:{row["username"]}:{timezone.localdate(now)}'[:120], 'urgent',
                    f'{row["username"]} downloaded more than {MANY_DOWNLOADS} files in 24 hours.', '')
