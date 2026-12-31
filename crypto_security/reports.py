"""Making, reading, publishing and scheduling reports (158).

A report is stored as it was made. Whoever opens it needs the permissions the
data in it needs, today, not only when it was made. A customer sees a report
only after someone published it.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from . import access, switches
from .models import CryptoReport, ReportSchedule, ScopeSwitch
from .reporting import build as builder
from .reporting.base import Scope, customers
from .reporting.catalog import REPORTS

log = logging.getLogger('crypto_security.reports')
READ, MAKE, PUBLISH, EXPORT, PORTFOLIO = ('crypto_view_findings', 'crypto_generate_reports', 'crypto_publish_reports',
                                          'crypto_export', 'crypto_view_portfolio')
GROUPS = {'inventory': 'crypto_view_inventory', 'authorizations': 'crypto_manage_authorization', 'costs': 'crypto_view_costs', 'audit': 'crypto_view_audit'}
AVAILABLE_DAYS = 365


def sees(user, organization):
    """Permission groups `user` holds at a customer."""
    groups = {name for name, perm in GROUPS.items() if access.has_perm(user, organization, perm)}
    if not switches.feature_enabled('costs_enabled'):
        groups.discard('costs')
    if access.can_manage_install(user, 'crypto_manage_standards'):
        groups.add('install')
    return frozenset(groups)


def sees_at_all(user, organizations):
    """Permission groups `user` holds at every one of these customers."""
    groups, wanted = set(), {org.pk for org in organizations}
    for name, perm in GROUPS.items():
        held = access.org_ids(user, perm)
        if held is None or wanted <= held:
            groups.add(name)
    if not switches.feature_enabled('costs_enabled'):
        groups.discard('costs')
    if access.can_manage_install(user, 'crypto_manage_standards'):
        groups.add('install')
    return frozenset(groups)


def _switched_on():
    return set(ScopeSwitch.objects.filter(site_key=0, enabled=True).values_list('organization_id', flat=True))


def portfolio(user, needs=frozenset()):
    """Customers a report across customers may hold for this person."""
    ids = _switched_on()
    for perm in (PORTFOLIO, READ, *(GROUPS[name] for name in needs if name in GROUPS)):
        held = access.org_ids(user, perm)
        ids = ids if held is None else ids & held
    return customers(ids)


def readable(user):
    """Customers with the module on whose findings this person may read."""
    ids, held = _switched_on(), access.org_ids(user, READ)
    return customers(ids if held is None else ids & held)


def _allow(user, plan, organization):
    if not switches.feature_enabled('reports_enabled'):
        raise PermissionDenied('Reports are switched off.')
    if organization is not None:
        if not switches.scope_enabled(organization.pk):
            raise PermissionDenied('The module is off for this customer.')
        if not (access.has_perm(user, organization, MAKE) and access.has_perm(user, organization, READ)):
            raise PermissionDenied('You can\'t make reports for this customer.')
    report = REPORTS.get(plan.key)
    if report and report.unavailable:
        raise ValidationError(report.unavailable)


def _scope(user, plan, organization, location, start, end):
    if organization is None:
        orgs = portfolio(user, plan.needs)
        held = sees_at_all(user, orgs) if orgs else frozenset()
    else:
        orgs, held = [organization], sees(user, organization)
    if not orgs:
        raise PermissionDenied('There is no customer you may include.')
    if not plan.needs <= held:
        raise PermissionDenied('This report needs more permissions than you hold.')
    ids = None
    if location is not None:
        from customer360.sites import site_asset_ids
        ids = set(site_asset_ids(organization, location))
    return Scope(orgs=orgs, sees=held, asset_ids=ids, start=start, end=end, whole=organization is None and 'install' in held)


def _needs(plan, scope):
    """Entries of the installation are for whoever may manage it, also when the report is read later."""
    return plan.needs | {'install'} if scope.whole and any(b.dataset == 'audit' for b in plan.blocks) else plan.needs


def make(user, key, organization=None, *, location=None, start=None, end=None, audience='internal', branding='msp'):
    plan = builder.plan_for(key, organization)
    if plan is None:
        raise ValidationError('There is no such report.')
    _allow(user, plan, organization)
    if audience == 'customer' and (organization is None or not (key[0] == 't' or REPORTS[key].customer)):
        raise ValidationError('This report is for your own team only.')
    scope = _scope(user, plan, organization, location, start, end)
    content = builder.build(plan, scope, audience=audience, site=location.name if location else '',
                            prepared_by='' if branding == 'white_label' else (user.get_full_name() or user.username))
    return CryptoReport.objects.create(
        organization=organization, organizations=[org.pk for org in scope.orgs], source_key=key, title=plan.title,
        audience=audience, branding=branding, needs=sorted(_needs(plan, scope)), content=content, sha256=builder.digest(content),
        created_by=user)


def can_read(user, report):
    needs = set(report.needs)
    if report.organization_id:
        return access.has_perm(user, report.organization, READ) and needs <= sees(user, report.organization)
    return set(report.organizations) <= {org.pk for org in portfolio(user, needs)} and (
        'install' not in needs or access.can_manage_install(user, 'crypto_manage_standards'))


def publish(report, user):
    with transaction.atomic():
        row = CryptoReport.objects.select_for_update().get(pk=report.pk)
        if row.audience != 'customer' or row.status != CryptoReport.DRAFT:
            raise ValidationError('Only a new report made for the customer can be published.')
        row.status, row.reviewed_by, row.published_at = CryptoReport.PUBLISHED, user, timezone.now()
        row.available_until = timezone.localdate() + timedelta(days=AVAILABLE_DAYS)
        row.save()
    return row


def withdraw(report):
    if report.status != CryptoReport.PUBLISHED:
        raise ValidationError('This report is not published.')
    report.status = CryptoReport.WITHDRAWN
    report.save(update_fields=['status'])
    return report


def published(organization):
    """What the customer may open in the portal."""
    return CryptoReport.objects.filter(organization=organization, audience='customer', status=CryptoReport.PUBLISHED,
                                       available_until__gte=timezone.localdate())


# --- schedules ---------------------------------------------------------------------

STEP = {'daily': relativedelta(days=1), 'weekly': relativedelta(weeks=1), 'monthly': relativedelta(months=1),
        'quarterly': relativedelta(months=3), 'yearly': relativedelta(years=1)}


def _next(row, today):
    """The next date after today; missed ones are not caught up. Counted from the
    planned date, so the 31st comes back after a short month."""
    n = 1
    while row.next_on + STEP[row.every] * n <= today:
        n += 1
    return row.next_on + STEP[row.every] * n


def _run_one(row, today):
    made = make(row.owner, row.source_key, row.organization, audience=row.audience, start=row.next_on - STEP[row.every],
                end=today - timedelta(days=1))
    if row.publish and row.audience == 'customer':
        if not access.has_perm(row.owner, row.organization, PUBLISH):
            raise PermissionDenied('The owner may no longer publish reports; it waits as a draft.')
        publish(made, row.owner)
    from . import distribution
    return f'Made report {made.pk}{distribution.after_schedule(row, made)}'


def run_schedules(today: date | None = None, limit=20):
    if not switches.feature_enabled('reports_enabled'):
        return 0
    today = today or timezone.localdate()
    rows = ReportSchedule.objects.filter(active=True, next_on__lte=today).select_related('organization', 'owner')
    done = 0
    for row in rows[:limit]:
        after = _next(row, today)
        # Claimed first: a report that can't be made is tried again next time, not every five minutes.
        if not ReportSchedule.objects.filter(pk=row.pk, next_on=row.next_on).update(next_on=after, last_run_at=timezone.now()):
            continue
        try:
            result, done = _run_one(row, today), done + 1
        except (PermissionDenied, ValidationError) as exc:
            result = f'Not made: {exc.messages[0] if isinstance(exc, ValidationError) else exc}'
        except Exception:
            log.exception('Scheduled cryptographic report %s failed', row.pk)
            result = 'Not made: an error occurred. See the application log.'
        ReportSchedule.objects.filter(pk=row.pk).update(last_result=result[:300])
    return done
