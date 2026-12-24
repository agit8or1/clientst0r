"""Recovery points, retention compliance and the customer recovery report.

Rules:
  * Points are what the providers list, with an as-of time (when they were
    last listed). While the connection is stale, nothing is concluded from
    them: compliance is "stale", never "compliant".
  * A provider that does not expose points is "not reported", never "no
    points" (unknown is not the same as none).
  * Retention compliance is judged only against a policy someone set
    (BackupAlertPolicy.retention_min_points / retention_min_days).
  * A successful backup never counts as a verified restore: "last verified
    restore" comes only from a passed RestoreTest recorded by a person.
"""
from django.db.models import Q
from django.utils import timezone

from .health import age_text, connection_freshness
from .models import (
    POINT_SOURCE_HISTORY,
    RR_OPEN,
    BackupAlertPolicy,
    ProtectedSystem,
    RecoveryPoint,
    RestoreRequest,
    RestoreTest,
)
from .providers import BACKUP_PROVIDER_REGISTRY, BaseBackupProvider

COMPLIANCE_LABEL = {
    'compliant': 'Meets retention policy', 'short': 'Below retention policy', 'no_points': 'No recovery points',
    'no_policy': 'No retention policy set', 'stale': 'Stale data', 'not_reported': 'Not reported by provider',
}
COMPLIANCE_BADGE = {'compliant': 'success', 'short': 'danger', 'no_points': 'danger', 'no_policy': 'secondary',
                    'stale': 'warning', 'not_reported': 'secondary'}


def provider_lists_points(provider_key) -> bool:
    cls = BACKUP_PROVIDER_REGISTRY.get(provider_key)
    return bool(cls and cls.list_recovery_points is not BaseBackupProvider.list_recovery_points)


def points_for_system(system):
    """The system's points: its own and those of its jobs."""
    return RecoveryPoint.objects.filter(Q(system=system) | Q(job__system=system)).distinct().order_by('-point_at')


def retention_check(points, policy, now):
    """(state, reasons) for a fresh, supported list of points."""
    if policy.retention_min_points is None and policy.retention_min_days is None:
        return 'no_policy', []
    if not points:
        return 'no_points', ['no recovery points listed']
    reasons = []
    if policy.retention_min_points is not None and len(points) < policy.retention_min_points:
        reasons.append(f'{len(points)} of {policy.retention_min_points} points')
    oldest = min(p.point_at for p in points)
    span_days = (now - oldest).days
    if policy.retention_min_days is not None and span_days < policy.retention_min_days:
        reasons.append(f'oldest point {span_days} d old, policy {policy.retention_min_days} d')
    return ('short' if reasons else 'compliant'), reasons


def points_summary(system, policy, now=None, points=None):
    """Recovery points of one system with as-of time and compliance."""
    now = now or timezone.now()
    points = list(points_for_system(system)) if points is None else points
    freshness, contact = connection_freshness(system.connection, now)
    as_of = max((p.last_seen_at for p in points), default=None) or contact
    state, reasons = _compliance(system, points, policy, freshness, as_of, now)
    return {
        'system': system, 'points': points, 'count': len(points), 'newest': points[0] if points else None,
        'oldest': points[-1] if points else None, 'as_of': as_of, 'as_of_age': age_text(as_of, now),
        'freshness': freshness, 'stale': freshness != 'fresh', 'state': state,
        'label': COMPLIANCE_LABEL[state], 'badge': COMPLIANCE_BADGE[state], 'reasons': reasons,
        'from_history': any(p.source == POINT_SOURCE_HISTORY for p in points),
        'error': (system.connection.capabilities or {}).get('recovery_points_error', ''),
    }


def _compliance(system, points, policy, freshness, as_of, now):
    if not provider_lists_points(system.connection.provider):
        return 'not_reported', []
    if freshness != 'fresh':
        return 'stale', [f'data from {age_text(as_of, now)}']
    return retention_check(points, policy, now)


def last_verified_restore(org, system=None):
    """Newest *passed* restore test (a person recorded it). Never a backup."""
    qs = RestoreTest.objects.filter(organization=org, result=RestoreTest.RESULT_PASSED)
    if system is not None:
        qs = qs.filter(system=system)
    return qs.order_by('-tested_on', '-pk').first()


def _system_rows(org, policy, now):
    systems = list(ProtectedSystem.objects.filter(customer=org).select_related('connection', 'asset'))
    by_system = {}
    for p in RecoveryPoint.objects.filter(Q(system__in=systems) | Q(job__system__in=systems)) \
            .select_related('job').order_by('-point_at'):
        sid = p.system_id or (p.job.system_id if p.job_id else None)
        by_system.setdefault(sid, []).append(p)
    latest_test = {}
    for t in RestoreTest.objects.filter(organization=org, system__in=systems).order_by('-tested_on', '-pk'):
        latest_test.setdefault(t.system_id, t)
    passed = {}
    for t in RestoreTest.objects.filter(organization=org, system__in=systems, result=RestoreTest.RESULT_PASSED) \
            .order_by('-tested_on', '-pk'):
        passed.setdefault(t.system_id, t)
    return [(s, points_summary(s, policy, now, by_system.get(s.pk, [])), latest_test.get(s.pk), passed.get(s.pk))
            for s in systems]


def _coverage(cov_rows):
    """({system id: coverage row}, [assets no provider reports that are not
    confirmed protected]) from coverage.overview_rows."""
    by_system = {r['system'].pk: r for r in cov_rows if r['kind'] == 'system'}
    unprotected = [{'name': r['device'], 'label': r['label'], 'badge': r['badge']} for r in cov_rows
                   if r['kind'] == 'asset' and r['state'] in ('not_protected', 'unknown')]
    return by_system, unprotected


def _report_row(system, pts, latest_test, passed, cov):
    return {
        'name': system.asset.name if system.asset_id else system.name,
        'provider': system.connection.get_provider_display(),
        'coverage': cov.get('label', 'Unknown'), 'coverage_state': cov.get('state', 'unknown'),
        'coverage_badge': cov.get('badge', 'secondary'),
        'last_success': cov.get('last_success'), 'data_age': cov.get('data_age', ''),
        'stale': cov.get('freshness') not in ('fresh', None) or pts['stale'],
        'points': pts, 'latest_test': latest_test, 'last_verified': passed,
    }


def recovery_report(org, now=None):
    """The customer recovery report (portal and staff). Customer-scoped:
    every query filters on `org`; nothing from another customer is read.
    Shows no provider configuration (no addresses, accounts or console
    links)."""
    from core.models import Organization

    from .coverage import overview_rows
    now = now or timezone.now()
    policy = BackupAlertPolicy.for_org(org)
    coverage, unprotected = _coverage(overview_rows(Organization.objects.filter(pk=org.pk), now=now))
    rows = [_report_row(system, pts, latest_test, passed, coverage.get(system.pk) or {})
            for system, pts, latest_test, passed in _system_rows(org, policy, now)]
    protected = sum(1 for r in rows if r['coverage_state'] == 'verified')
    open_requests = list(RestoreRequest.objects.filter(organization=org, status__in=RR_OPEN)
                         .order_by('-created_at')[:50])
    return {
        'organization': org, 'generated_at': now, 'rows': rows, 'protected': protected,
        'not_verified': len(rows) - protected, 'unprotected_assets': unprotected,
        'attention': len(rows) - protected + len(unprotected),
        'last_verified_restore': last_verified_restore(org), 'open_requests': open_requests,
        'any_stale': any(r['stale'] for r in rows), 'policy': policy,
    }
