"""Migration plans of a customer (158): the findings, the scenarios and the approval."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from . import vendors
from .engine import planning
from .models import Estimate, Finding, FindingImpact, MigrationPlan

NOT_ALLOWED = 'disallowed'
MAX_FINDINGS = 1000


def open_findings(plan):
    """What a plan covers: open findings without an exception, at its site if it has one."""
    rows = Finding.objects.filter(organization=plan.organization).exclude(
        status__in=[*Finding.CLOSED, 'accepted_risk'])
    if plan.location_id:
        from customer360.sites import site_asset_ids
        ids = site_asset_ids(plan.organization, plan.location)
        rows = rows.filter(pk__in=FindingImpact.objects.filter(
            cleared_at=None, record__asset_id__in=ids).values('finding_id'))
    return rows


def _impacts(findings, directory):
    """({finding id: not allowed today}, {finding id: VendorProduct or None})"""
    urgent, products = set(), {}
    for impact in FindingImpact.objects.filter(finding__in=findings, cleared_at=None).select_related('record'):
        if impact.outcome == NOT_ALLOWED:
            urgent.add(impact.finding_id)
        found = directory.find(impact.record.vendor, impact.record.component)
        products[impact.finding_id] = products.get(impact.finding_id) or found
    return urgent, products


def _vendor(product):
    if product is None or product.status == 'unknown':
        return 'unknown', None
    return ('available', product.end_of_support) if product.available else ('not_available', product.available_on)


def _item(finding, estimate, needs, urgent, product):
    state, day = _vendor(product)
    return planning.Item(
        id=finding.pk, title=str(finding), level=finding.level, urgent=urgent, deadline=finding.deadline,
        hours=estimate.hours, cost=estimate.cost, monthly=estimate.monthly, downtime=estimate.downtime_minutes,
        refresh_on=estimate.refresh_on, wanted_on=estimate.wanted_on, vendor=state, vendor_on=day, needs=needs)


def items(plan, directory=None):
    findings = list(open_findings(plan)[:MAX_FINDINGS])
    estimates = {e.finding_id: e for e in Estimate.objects.filter(finding__in=findings).prefetch_related('needs')}
    urgent, products = _impacts(findings, directory or vendors.Directory())
    made = []
    for finding in findings:
        estimate = estimates.get(finding.pk)
        needs = frozenset(need.pk for need in estimate.needs.all() if need.is_open) if estimate else frozenset()
        made.append(_item(finding, estimate or Estimate(), needs, finding.pk in urgent, products.get(finding.pk)))
    return made


def scenarios(plan, rows, today=None):
    """[(key, label, planning.Plan)] of every scenario, for comparing."""
    today = today or timezone.localdate()
    return [(key, label, planning.build(rows, key, today, plan.budget, plan.hourly_rate))
            for key, label in planning.SCENARIOS]


def _text(value):
    return None if value is None else str(value)


def freeze(plan, built, rate):
    """The chosen scenario as plain data."""
    return {
        'scenario': dict(planning.SCENARIOS)[built.scenario],
        'phases': [{'label': label, 'work': [{
            'finding': item.id, 'title': item.title, 'level': item.level, 'on': built.dates[item.id].isoformat(),
            'hours': _text(item.hours), 'price': _text(planning.price(item, rate)), 'other': _text(item.cost),
            'monthly': _text(item.monthly)} for item in rows]}
            for _key, label, rows in built.phases if rows],
        'totals': {key: str(value) for key, value in built.totals.items()},
        'unmet': [[item.title, why] for item, why in built.unmet],
        'blockers': [[item.title, why] for item, why in built.blockers],
        'remaining': [item.title for item in built.remaining], 'shortfall': _text(built.shortfall),
        'rate': _text(rate)}


def approve(plan, user):
    with transaction.atomic():
        row = MigrationPlan.objects.select_for_update().select_related('organization', 'location').get(pk=plan.pk)
        if row.status != MigrationPlan.DRAFT:
            raise ValidationError('This plan is not a draft any more.')
        rows = items(row)
        if not rows:
            raise ValidationError('There is nothing to plan: no open findings.')
        built = planning.build(rows, row.scenario, timezone.localdate(), row.budget, row.hourly_rate)
        row.approved_plan = freeze(row, built, row.hourly_rate)
        row.status, row.approved_by, row.approved_at = MigrationPlan.APPROVED, user, timezone.now()
        row.save()
    return row


def withdraw(plan):
    with transaction.atomic():
        row = MigrationPlan.objects.select_for_update().get(pk=plan.pk)
        if row.status == MigrationPlan.WITHDRAWN:
            raise ValidationError('This plan was already withdrawn.')
        row.status = MigrationPlan.WITHDRAWN
        row.save(update_fields=['status'])
    return row
