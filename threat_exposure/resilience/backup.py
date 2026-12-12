"""118.12 Backup and disaster recovery: critical systems and pre-fill.

`system_rows(org)` lists every critical system and application with what is
known about its backup and recovery, read from the records that hold it:

* candidates and backup coverage: customer360.backup_coverage (servers and
  storage, systems in a DR plan, assets a high or critical service depends
  on; plan + backup_monitoring job, stale when the monitoring connection
  stopped reporting);
* critical applications: assets.Service with high / critical criticality, or a
  mission / business critical CriticalityRating (118.4);
* restore tests: backup_monitoring.RestoreTest (with customer360's
  RestoreTestDetail asset link);
* RPO / RTO and procedures: customer360 DisasterRecoveryPlan / RecoveryObjective;
* the per-system answers nobody else holds: BackupSystemRecord.

A successful backup job and a successful restore test are separate columns
and separate controls: a green backup with no restore test stays untested.
A system nobody has assessed stays unknown; it is never counted as covered or
as unprotected.

`suggestions(org)` turns that into pre-fill values for the backup controls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional

from django.db.models import Q
from django.utils import timezone

from .capture import Suggestion

CRITICAL_RATINGS = ('mission_critical', 'business_critical')
CRITICAL_SERVICE_LEVELS = ('high', 'critical')
CONFIG_BACKUP_MAX_AGE_DAYS = 30
DR_TEST_MAX_AGE_DAYS = 365
FIREWALL_TYPES = ('firewall',)
NETWORK_DEVICE_TYPES = ('switch', 'router', 'wireless_controller', 'load_balancer')

# BackupSystemRecord tri-state field -> (control key, label)
TRI_STATE_CONTROLS = (
    ('encrypted', 'backup-backup-encryption', 'encrypted'),
    ('immutable', 'backup-immutable-backups', 'immutable'),
    ('offline', 'backup-offline-backups', 'offline'),
    ('offsite', 'backup-offsite-backups', 'offsite'),
    ('geographic_separation', 'backup-geographic-separation', 'geographically separated'),
    ('separate_credentials', 'backup-separate-backup-credentials', 'protected by separate credentials'),
    ('admin_mfa', 'backup-backup-administrative-mfa', 'administered with MFA'),
    ('network_isolated', 'backup-backup-network-isolation', 'network isolated'),
    ('alert_delivery', 'backup-backup-alert-delivery', 'delivering failure alerts'),
)
# BackupPlan field read when the system record leaves the answer unknown.
PLAN_FIELDS = {'encrypted': 'encrypted', 'immutable': 'immutable', 'offsite': 'offsite'}


@dataclass
class SystemRow:
    label: str
    kind: str                      # asset | application | other
    reasons: list = field(default_factory=list)
    asset: object = None
    application: object = None
    record: object = None
    coverage: object = None        # customer360.backup_coverage.CoverageRow
    plans: list = field(default_factory=list)
    job: object = None
    job_state: str = 'unknown'     # ok | failed | stale | missed | no_result | unknown
    last_success_at: object = None
    data_note: str = ''
    source_connected: Optional[bool] = None
    restore_test: object = None    # latest backup_monitoring.RestoreTest
    restore_on: object = None
    restore_result: str = 'unknown'
    restore_source: str = ''
    restore_overdue: bool = False
    rpo_minutes: Optional[int] = None
    rto_minutes: Optional[int] = None
    objective_source: str = ''
    procedure_documented: Optional[bool] = None
    coverage_state: str = 'unknown'   # covered | partial | not_covered | not_required | unknown
    coverage_source: str = ''
    recoverable: str = 'unknown'      # yes | no | unknown

    @property
    def backup_label(self):
        return {'ok': 'Succeeded', 'failed': 'Failed', 'stale': 'Stale data', 'missed': 'Missed',
                'no_result': 'No completed run', 'unknown': 'No data'}.get(self.job_state, 'No data')

    @property
    def restore_label(self):
        return {'passed': 'Passed', 'partial': 'Partial', 'failed': 'Failed', 'never': 'Never tested',
                'unknown': 'Unknown'}.get(self.restore_result, 'Unknown')


def _policy(org):
    from backup_monitoring.models import BackupAlertPolicy
    return BackupAlertPolicy.for_org(org)


def _critical_applications(org):
    from assets.models import Service
    from ..models import CriticalityRating
    rated = {r.service_id: r.criticality for r in CriticalityRating.objects.filter(
        organization=org, service__isnull=False)}
    ids = {sid for sid, level in rated.items() if level in CRITICAL_RATINGS}
    qs = Service.objects.filter(organization=org).filter(
        Q(criticality__in=CRITICAL_SERVICE_LEVELS) | Q(pk__in=ids)).order_by('name')
    return [s for s in qs if rated.get(s.pk, None) in (None, *CRITICAL_RATINGS)]


def _rated_assets(org):
    from ..models import CriticalityRating
    return list(CriticalityRating.objects.filter(organization=org, asset__isnull=False,
                                                 criticality__in=CRITICAL_RATINGS).select_related('asset'))


def _latest_restore_tests(org):
    """{asset_id: RestoreTest} and {protected_system_id: RestoreTest}, newest first."""
    from backup_monitoring.models import RestoreTest
    by_asset, by_system = {}, {}
    for t in (RestoreTest.objects.filter(organization=org).select_related('system')
              .order_by('-tested_on', '-pk')[:500]):
        aid = None
        try:
            aid = t.c360_detail.asset_id
        except Exception:
            aid = None
        if aid is None and t.system_id:
            aid = t.system.asset_id
        if aid is not None and aid not in by_asset:
            by_asset[aid] = t
        if t.system_id and t.system_id not in by_system:
            by_system[t.system_id] = t
    return by_asset, by_system


def _objectives(org):
    from customer360.models import RecoveryObjective
    out = {}
    for o in (RecoveryObjective.objects.filter(plan__organization=org, plan__is_active=True)
              .select_related('plan').order_by('recovery_order', 'pk')):
        out.setdefault(o.asset_id, o)
    return out


def _dr_procedure(org):
    from customer360.models import DisasterRecoveryPlan
    return DisasterRecoveryPlan.objects.filter(organization=org, is_active=True,
                                               procedure_document__isnull=False).first()


def _job_freshness(job, now):
    if job is None:
        return None
    from backup_monitoring.health import connection_freshness
    freshness, _contact = connection_freshness(job.connection, now)
    return freshness not in ('stale', 'inactive', 'never')


def _app_assets(org, app_ids):
    from assets.models import Relationship
    out = {}
    for sid, aid in Relationship.objects.filter(organization=org, source_type='service', relation_type='depends',
                                                target_type='asset', source_id__in=app_ids).values_list(
            'source_id', 'target_id'):
        out.setdefault(sid, set()).add(aid)
    return out


def system_rows(org, now=None):
    """(rows, truncated) for every critical system and application."""
    from backup_monitoring.models import AssetBackupCoverage
    from customer360.backup_coverage import coverage
    from ..models import BackupSystemRecord
    now = now or timezone.now()
    policy = _policy(org)
    cov_rows, truncated = coverage(org, now)
    records = list(BackupSystemRecord.objects.filter(organization=org).select_related(
        'asset', 'application', 'backup_plan', 'protected_system', 'procedure_document'))
    rec_by_asset = {r.asset_id: r for r in records if r.asset_id}
    rec_by_app = {r.application_id: r for r in records if r.application_id}
    decisions = {d.asset_id: d for d in AssetBackupCoverage.objects.filter(organization=org)}
    tests_by_asset, tests_by_system = _latest_restore_tests(org)
    objectives = _objectives(org)
    dr_plan = _dr_procedure(org)

    rows, seen_assets = [], set()
    for c in cov_rows:
        seen_assets.add(c.asset.pk)
        rows.append(SystemRow(label=str(c.asset), kind='asset', reasons=list(c.reasons), asset=c.asset,
                              coverage=c, plans=c.plans, job=c.job, record=rec_by_asset.get(c.asset.pk),
                              last_success_at=c.last_success_at, data_note=c.data_note))
    for rating in _rated_assets(org):
        if rating.asset_id in seen_assets:
            continue
        seen_assets.add(rating.asset_id)
        rows.append(SystemRow(label=str(rating.asset), kind='asset', reasons=[rating.get_criticality_display()],
                              asset=rating.asset, record=rec_by_asset.get(rating.asset_id)))
    for r in records:
        if r.asset_id and r.asset_id not in seen_assets:
            seen_assets.add(r.asset_id)
            rows.append(SystemRow(label=r.label, kind='asset', reasons=['Recorded by a technician'], asset=r.asset,
                                  record=r))
    apps = _critical_applications(org)
    app_assets = _app_assets(org, [a.pk for a in apps])
    app_ids = set()
    for app in apps:
        app_ids.add(app.pk)
        rows.append(SystemRow(label=str(app), kind='application', reasons=['Critical application'],
                              application=app, record=rec_by_app.get(app.pk)))
    for r in records:
        if r.application_id and r.application_id not in app_ids:
            rows.append(SystemRow(label=r.label, kind='application', reasons=['Recorded by a technician'],
                                  application=r.application, record=r))
        elif not r.asset_id and not r.application_id:
            rows.append(SystemRow(label=r.label, kind='other', reasons=['Recorded by a technician'], record=r))

    by_asset_row = {row.asset.pk: row for row in rows if row.asset is not None}
    for row in rows:
        rec = row.record
        # -- backup job state (monitoring), kept apart from restore tests
        if row.coverage is not None and row.job is not None:
            row.source_connected = _job_freshness(row.job, now)
            state = row.coverage.state
            row.job_state = {'covered_monitored': 'ok', 'monitored_no_plan': 'ok', 'failed': 'failed',
                             'stale': 'stale', 'no_result': 'no_result'}.get(state, 'unknown')
            if row.source_connected is False:
                row.job_state = 'stale'
        elif rec is not None and rec.manual_backup_state != 'unknown':
            row.job_state = {'success': 'ok', 'warning': 'ok', 'failed': 'failed', 'missed': 'missed'}[
                rec.manual_backup_state]
            row.last_success_at = rec.manual_last_backup_at
            row.data_note = 'Recorded by a technician.'
        # -- restore test
        test = None
        if row.asset is not None:
            test = tests_by_asset.get(row.asset.pk)
        if test is None and rec is not None and rec.protected_system_id:
            test = tests_by_system.get(rec.protected_system_id)
        if test is not None:
            row.restore_test = test
            row.restore_on = test.tested_on
            row.restore_result = test.result
            row.restore_source = 'Restore test record' if test.source == 'manual' else 'Imported restore test'
        elif rec is not None and rec.manual_restore_result != 'unknown':
            row.restore_on = rec.manual_restore_test_on
            row.restore_result = rec.manual_restore_result
            row.restore_source = 'Recorded by a technician'
        if row.restore_on and row.restore_result in ('passed', 'partial'):
            row.restore_overdue = (now.date() - row.restore_on).days > policy.restore_test_max_age_days
        # -- RPO / RTO and procedures
        obj = objectives.get(row.asset.pk) if row.asset is not None else None
        row.rpo_minutes = rec.rpo_minutes if rec is not None and rec.rpo_minutes is not None else (
            obj.rpo_minutes if obj else None)
        row.rto_minutes = rec.rto_minutes if rec is not None and rec.rto_minutes is not None else (
            obj.rto_minutes if obj else None)
        if obj is not None and (row.rpo_minutes is not None or row.rto_minutes is not None):
            row.objective_source = f'DR plan "{obj.plan.name}"'
        if rec is not None and rec.procedures_documented is not None:
            row.procedure_documented = rec.procedures_documented
        elif (obj is not None and obj.procedure_document_id) or (rec is not None and rec.procedure_document_id):
            row.procedure_documented = True
        elif dr_plan is not None and obj is not None:
            row.procedure_documented = True
        # -- coverage: a technician's decision, then the backup module's decision, then the observed state
        decision = decisions.get(row.asset.pk) if row.asset is not None else None
        if rec is not None and rec.coverage != 'unknown':
            row.coverage_state, row.coverage_source = rec.coverage, 'Technician'
        elif decision is not None:
            row.coverage_state = 'not_covered' if decision.decision == 'not_protected' else 'not_required'
            row.coverage_source = 'Backup monitoring decision'
        elif row.coverage is not None and row.coverage.covered and row.source_connected is not False:
            row.coverage_state, row.coverage_source = 'covered', row.coverage.label
        elif row.kind == 'application':
            linked = [by_asset_row.get(aid) for aid in app_assets.get(row.application.pk, ())]
            linked = [x for x in linked if x is not None]
            if linked and all(x.coverage is not None and x.coverage.covered and x.source_connected is not False
                              for x in linked):
                row.coverage_state, row.coverage_source = 'covered', 'Every asset it depends on is covered'
        # -- recoverable: covered and a passing, current restore test; or confirmed not
        if row.coverage_state == 'not_covered' or row.restore_result == 'failed':
            row.recoverable = 'no'
        elif row.coverage_state == 'covered' and row.restore_result == 'passed' and not row.restore_overdue:
            row.recoverable = 'yes'
    return rows, truncated


def gaps(rows):
    """Systems that are not confirmed covered and recoverable, with why."""
    out = []
    for row in rows:
        if row.coverage_state == 'not_required':
            continue
        reasons = []
        if row.coverage_state == 'not_covered':
            reasons.append('Not covered by any backup')
        elif row.coverage_state != 'covered':
            reasons.append('Backup coverage not confirmed')
        if row.job_state in ('failed', 'missed'):
            reasons.append(f'Backup job {row.backup_label.lower()}')
        if row.job_state == 'stale':
            reasons.append('Backup monitoring data is stale')
        if row.restore_result == 'failed':
            reasons.append('Latest restore test failed')
        elif row.restore_result in ('unknown', 'never'):
            reasons.append('No restore test on record')
        elif row.restore_overdue:
            reasons.append('Restore test overdue')
        if row.rpo_minutes is None or row.rto_minutes is None:
            reasons.append('RPO / RTO not defined')
        if row.record is not None and row.record.recovery_gap:
            reasons.append(row.record.recovery_gap)
        if reasons:
            out.append((row, reasons))
    return out


def _src(row):
    if row.asset is not None:
        return {'type': 'assets.Asset', 'id': row.asset.pk, 'label': row.label[:120]}
    if row.application is not None:
        return {'type': 'assets.Service', 'id': row.application.pk, 'label': row.label[:120]}
    return {'type': 'threat_exposure.BackupSystemRecord', 'id': row.record.pk, 'label': row.label[:120]}


def _ratio_state(good, total, *, any_failed=False, documented=False):
    if total == 0:
        return None
    if good == total:
        return 'enabled_unverified' if documented else 'verified_effective'
    if good > 0:
        return 'partially_implemented'
    return 'failed' if any_failed else 'missing'


def suggestions(org, rows=None, now=None):
    """Pre-fill values for the backup controls from the critical system rows,
    backup plans, DR plans and network configuration backups."""
    now = now or timezone.now()
    if rows is None:
        rows, _t = system_rows(org, now)
    out = []
    relevant = [r for r in rows if r.coverage_state != 'not_required']
    total = len(relevant)

    # Backup jobs (monitoring): success and failures, never read as restore tests.
    monitored = [r for r in relevant if r.job is not None]
    if monitored:
        connected = [r for r in monitored if r.source_connected is not False]
        contacts = [r.job.connection.last_poll_at for r in monitored if r.job.connection.last_poll_at]
        observed = max(contacts) if contacts else now
        sources = [_src(r) for r in monitored][:20]
        if not connected:
            out.append(Suggestion('backup-recent-successful-backup', 'enabled_unverified',
                                  'Backup monitoring has stopped reporting for every critical system; the last data '
                                  'is stale and is not counted as healthy.', 'integration_observed', sources,
                                  observed_at=observed, source_connected=False))
        else:
            ok = [r for r in connected if r.job_state == 'ok']
            failed = [r for r in connected if r.job_state == 'failed']
            state = _ratio_state(len(ok), len(connected), any_failed=bool(failed))
            out.append(Suggestion('backup-recent-successful-backup', state,
                                  f'{len(ok)} of {len(connected)} monitored critical systems have a recent '
                                  'successful backup job (backup monitoring). A backup job is not a restore test.',
                                  'integration_observed', sources, coverage_numerator=len(ok),
                                  coverage_denominator=len(connected), observed_at=observed, source_connected=True))
            state = 'verified_effective' if not failed else ('failed' if len(failed) == len(connected)
                                                              else 'partially_implemented')
            out.append(Suggestion('backup-no-failed-backups', state,
                                  f'{len(failed)} of {len(connected)} monitored critical systems have a failed '
                                  'latest backup job.', 'integration_observed', sources,
                                  coverage_numerator=len(connected) - len(failed),
                                  coverage_denominator=len(connected), observed_at=observed, source_connected=True))
        state = 'enabled_unverified' if len(monitored) == total else 'partially_implemented'
        out.append(Suggestion('backup-backup-monitoring', state,
                              f'{len(monitored)} of {total} critical systems report to backup monitoring.',
                              'integration_observed', sources, observed_at=observed,
                              source_connected=bool(connected)))

    # Coverage of critical systems and applications.
    known = [r for r in relevant if r.coverage_state in ('covered', 'not_covered', 'partial')]
    if known:
        covered = [r for r in relevant if r.coverage_state == 'covered']
        unknown = total - len(known)
        state = _ratio_state(len(covered), total, documented=True)
        summary = f'Backup coverage confirmed for {len(covered)} of {total} critical systems and applications'
        summary += f'; {unknown} not yet assessed.' if unknown else '.'
        out.append(Suggestion('backup-critical-application-coverage', state, summary, 'manual',
                              [_src(r) for r in known][:20], coverage_numerator=len(covered),
                              coverage_denominator=total))

    # Recoverable backups: one confirmed unrecoverable critical system is a confirmed failure
    # (critical override); unknown never is.
    no = [r for r in relevant if r.recoverable == 'no']
    yes = [r for r in relevant if r.recoverable == 'yes']
    if no:
        failed_restore = any(r.restore_result == 'failed' for r in no)
        names = ', '.join(r.label for r in no[:5])
        out.append(Suggestion('backup-recoverable-backups-for-critical-systems',
                              'failed' if failed_restore else 'missing',
                              f'No recoverable backup is confirmed for: {names} (not covered or the latest restore '
                              'test failed).', 'manual', [_src(r) for r in no][:20],
                              coverage_numerator=len(yes), coverage_denominator=total))
    elif yes:
        out.append(Suggestion('backup-recoverable-backups-for-critical-systems',
                              'verified_effective' if len(yes) == total else 'partially_implemented',
                              f'{len(yes)} of {total} critical systems are covered and passed a current restore test.',
                              'manual', [_src(r) for r in yes][:20], coverage_numerator=len(yes),
                              coverage_denominator=total))

    # Restore tests (separate from backup success).
    tested = [r for r in relevant if r.restore_result in ('passed', 'partial', 'failed')]
    if tested:
        current = [r for r in tested if not r.restore_overdue and r.restore_result != 'failed']
        state = _ratio_state(len(current), total)
        out.append(Suggestion('backup-restore-tested-recently', state,
                              f'{len(current)} of {total} critical systems have a current restore test.',
                              'manual', [_src(r) for r in tested][:20]))
        passed = [r for r in tested if r.restore_result == 'passed']
        failed = [r for r in tested if r.restore_result == 'failed']
        state = 'verified_effective' if len(passed) == len(tested) else (
            'failed' if len(failed) == len(tested) else 'partially_implemented')
        out.append(Suggestion('backup-restore-test-succeeded', state,
                              f'Latest restore test: {len(passed)} passed, {len(failed)} failed, '
                              f'{len(tested) - len(passed) - len(failed)} partial.', 'manual',
                              [_src(r) for r in tested][:20]))

    # Objectives, procedures, DR tests and dependencies (documentation).
    for attr, key, label in (('rpo_minutes', 'backup-recovery-point-objective-defined', 'a recovery point objective'),
                             ('rto_minutes', 'backup-recovery-time-objective-defined', 'a recovery time objective')):
        with_obj = [r for r in relevant if getattr(r, attr) is not None]
        if with_obj:
            out.append(Suggestion(key, _ratio_state(len(with_obj), total, documented=True),
                                  f'{len(with_obj)} of {total} critical systems have {label}.', 'manual',
                                  [_src(r) for r in with_obj][:20]))
    docs = [r for r in relevant if r.procedure_documented is not None]
    if docs:
        good = [r for r in docs if r.procedure_documented]
        out.append(Suggestion('backup-documented-recovery-procedures',
                              _ratio_state(len(good), total, documented=True),
                              f'Recovery procedures are documented for {len(good)} of {total} critical systems.',
                              'manual', [_src(r) for r in docs][:20]))
    dr = [r for r in relevant if r.record is not None and r.record.dr_test_result in ('passed', 'partial', 'failed')
          and r.record.dr_test_on]
    if dr:
        cutoff = now.date() - timedelta(days=DR_TEST_MAX_AGE_DAYS)
        good = [r for r in dr if r.record.dr_test_result == 'passed' and r.record.dr_test_on >= cutoff]
        failed = any(r.record.dr_test_result == 'failed' for r in dr)
        out.append(Suggestion('backup-full-disaster-recovery-test',
                              _ratio_state(len(good), total, any_failed=failed, documented=True),
                              f'A full disaster recovery test passed within a year for {len(good)} of {total} '
                              'critical systems.', 'manual', [_src(r) for r in dr][:20]))
    deps = [r for r in relevant if r.record is not None and r.record.recovery_dependencies.strip()]
    if deps:
        out.append(Suggestion('backup-recovery-dependencies-documented',
                              _ratio_state(len(deps), total, documented=True),
                              f'Recovery dependencies are documented for {len(deps)} of {total} critical systems.',
                              'manual', [_src(r) for r in deps][:20]))
    owned = [r for r in relevant if r.record is not None and r.record.backup_product and
             r.record.backup_owner != 'unknown']
    plan_owned = [r for r in relevant if r not in owned and r.plans]
    if owned or plan_owned:
        n = len(owned) + len(plan_owned)
        out.append(Suggestion('backup-backup-product-and-ownership-documented',
                              _ratio_state(n, total, documented=True),
                              f'Backup product and owner are documented for {n} of {total} critical systems.',
                              'manual', [_src(r) for r in owned + plan_owned][:20]))

    # Per-system yes / no answers, falling back to the backup plan flags.
    plan_flags = _plan_flags(org)
    for attr, key, label in TRI_STATE_CONTROLS:
        yes_rows, no_rows = [], []
        for r in relevant:
            value = getattr(r.record, attr) if r.record is not None else None
            if value is None and attr in PLAN_FIELDS and r.asset is not None:
                value = plan_flags.get(r.asset.pk, {}).get(PLAN_FIELDS[attr])
            if value is True:
                yes_rows.append(r)
            elif value is False:
                no_rows.append(r)
        if not (yes_rows or no_rows):
            continue
        unknown = total - len(yes_rows) - len(no_rows)
        if not no_rows and not unknown:
            state = 'enabled_unverified'
        elif yes_rows:
            state = 'partially_implemented'
        else:
            state = 'missing'
        out.append(Suggestion(key, state,
                              f'Backups {label}: yes for {len(yes_rows)}, no for {len(no_rows)}, unknown for '
                              f'{unknown} of {total} critical systems.', 'manual',
                              [_src(r) for r in yes_rows + no_rows][:20]))

    out.extend(_config_backup_suggestions(org, now))
    return out


def _plan_flags(org):
    """{asset_id: {'encrypted': bool|None, 'immutable': ..., 'offsite': ...}} from active backup plans: True
    when every plan listing the asset says yes, False when one says no, None otherwise."""
    from customer360.models import BackupPlan
    out = {}
    through = BackupPlan.protected_assets.through
    for aid, enc, imm, off in through.objects.filter(backupplan__organization=org, backupplan__is_active=True) \
            .values_list('asset_id', 'backupplan__encrypted', 'backupplan__immutable', 'backupplan__offsite'):
        cur = out.setdefault(aid, {'encrypted': [], 'immutable': [], 'offsite': []})
        cur['encrypted'].append(enc)
        cur['immutable'].append(imm)
        cur['offsite'].append(off)
    flat = {}
    for aid, vals in out.items():
        flat[aid] = {}
        for k, values in vals.items():
            if any(v is False for v in values):
                flat[aid][k] = False
            elif values and all(v is True for v in values):
                flat[aid][k] = True
            else:
                flat[aid][k] = None
    return flat


def _config_backup_suggestions(org, now):
    from assets.models import Asset
    from netconfig.models import ConfigBackup
    out = []
    cutoff = now - timedelta(days=CONFIG_BACKUP_MAX_AGE_DAYS)
    for types, key, label in ((FIREWALL_TYPES, 'backup-firewall-configuration-backups', 'firewalls'),
                              (NETWORK_DEVICE_TYPES, 'backup-network-device-backups', 'network devices')):
        devices = list(Asset.objects.filter(organization=org, asset_type__in=types, replaced_by__isnull=True)
                       .values_list('pk', 'name')[:500])
        if not devices:
            continue
        ids = [pk for pk, _n in devices]
        latest = {}
        for aid, captured in ConfigBackup.objects.filter(organization=org, asset_id__in=ids).values_list(
                'asset_id', 'captured_at'):
            if captured and (aid not in latest or captured > latest[aid]):
                latest[aid] = captured
        if not latest:
            continue
        current = [aid for aid, at in latest.items() if at >= cutoff]
        state = _ratio_state(len(current), len(ids))
        out.append(Suggestion(key, state,
                              f'{len(current)} of {len(ids)} {label} have a configuration backup from the last '
                              f'{CONFIG_BACKUP_MAX_AGE_DAYS} days (network configuration backups).',
                              'integration_observed',
                              [{'type': 'assets.Asset', 'id': pk, 'label': n[:120]} for pk, n in devices
                               if pk in latest][:20],
                              coverage_numerator=len(current), coverage_denominator=len(ids),
                              observed_at=max(latest.values()), source_connected=True,
                              freshness_limit_days=CONFIG_BACKUP_MAX_AGE_DAYS))
    return out
