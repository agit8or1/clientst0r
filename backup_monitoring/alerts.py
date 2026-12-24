"""Alert evaluation. Run after every poll / on every scheduler tick.

Rules (thresholds from BackupAlertPolicy, per customer or the default):
  missed             no completed backup within the threshold
  failed             the latest run failed
  repeated_failures  the last N runs all failed (critical)
  capacity           repository >= capacity_pct full
  repo_unavailable   the provider reports the repository unreachable
  no_job             a protected system has no backup job
  stale              the connection has no recent good contact
  rpo                newest completed backup older than the RPO (the
                     device's Customer 360 objective, else the policy's)
  replication_failed a replication copy (PBS sync job ...) failed
  replication_lag    a replication copy has not succeeded within the lag limit
  unprotected        (customer level) an asset an administrator confirmed no
                     backup covers; an unmatched asset is "unknown" and never
                     raises this
  restore_failed     (customer level) the latest restore test of a system failed
  restore_due        (customer level, off unless the policy turns reminders on)
                     a protected system was never restore-tested or its latest
                     test is older than the policy's restore test age

Tickets: an alert about a backup job that clears because a later backup
succeeded resolves its ticket (through the same automatic-close checks as
every other automatic close; a ticket people worked on stays open with a
note). Any other clearing leaves the ticket open with a note: it closes on a
technician's recorded decision.

While a connection is stale nothing else is concluded from its old data:
the single `stale` alert is raised, other live alerts are left as they are
(never auto-resolved on stale evidence), and no new job alerts are opened.

Dedup: one live alert per (connection, dedup_key); a re-evaluation updates it.
Resolved alerts are closed automatically when the condition clears.
"""
import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .health import age_text, connection_freshness
from .models import (ALERT_ACK, ALERT_OPEN, ALERT_RESOLVED, JOB_ALERT_KINDS, AssetBackupCoverage, BackupAlert,
                     BackupAlertPolicy, BackupConnection, RestoreTest)

logger = logging.getLogger('backup_monitoring')


def _desired_for_connection(conn, now):
    """{dedup_key: dict(alert fields)} for a connection with fresh data."""
    out = {}
    policies = {}

    def policy_for(org):
        key = org.pk if org is not None else None
        if key not in policies:
            policies[key] = BackupAlertPolicy.for_org(org)
        return policies[key]

    from .coverage import asset_rpo_hours, rpo_for
    jobs = list(conn.jobs.select_related('organization', 'system'))
    rpo_by_asset = asset_rpo_hours({j.system.asset_id for j in jobs if j.system_id and j.system.asset_id})
    for job in jobs:
        policy = policy_for(job.organization)
        base = dict(organization=job.organization, job=job, system=job.system)
        if job.last_run_at is None:
            continue
        threshold = job.expected_interval_hours or policy.missed_threshold_hours
        if job.last_success_at is None or now - job.last_success_at > timedelta(hours=threshold):
            since = age_text(job.last_success_at, now)
            out[f'missed:{job.external_id}'] = dict(
                base, kind='missed', severity='critical',
                title=f'No successful backup: {job.name}',
                detail=f'Last completed backup: {since if job.last_success_at else "none on record"}. '
                       f'Threshold: {threshold} h.')
        rpo, rpo_source = rpo_for(job, policy, rpo_by_asset)
        if rpo and (job.last_success_at is None or now - job.last_success_at > timedelta(hours=rpo)):
            out[f'rpo:{job.external_id}'] = dict(
                base, kind='rpo', severity='critical',
                title=f'Backup older than the RPO: {job.name}',
                detail=f'Newest completed backup: {age_text(job.last_success_at, now)}. '
                       f'RPO {rpo} h ({rpo_source}).')
        if job.last_status == 'failed':
            last = job.runs.order_by('-started_at').first()
            out[f'failed:{job.external_id}'] = dict(
                base, kind='failed', severity='warning', title=f'Backup failed: {job.name}',
                detail=(last.message if last else '') or 'The latest run failed.')
        n = policy.consecutive_failures
        if n and n >= 1:
            recent = list(job.runs.order_by('-started_at').values_list('status', flat=True)[:n])
            if len(recent) == n and all(s == 'failed' for s in recent):
                out[f'repeated:{job.external_id}'] = dict(
                    base, kind='repeated_failures', severity='critical',
                    title=f'{n} consecutive failed backups: {job.name}',
                    detail=f'The last {n} runs of this job all failed.')

    for repo in conn.repositories.select_related('organization'):
        policy = policy_for(repo.organization)
        base = dict(organization=repo.organization, repository=repo)
        if not repo.available:
            out[f'repo_unavailable:{repo.external_id}'] = dict(
                base, kind='repo_unavailable', severity='critical',
                title=f'Backup repository unavailable: {repo.name}', detail=repo.message or 'Reported unavailable.')
        pct = repo.used_pct
        if pct is not None and pct >= policy.capacity_pct:
            out[f'capacity:{repo.external_id}'] = dict(
                base, kind='capacity', severity='critical' if pct >= 95 else 'warning',
                title=f'Backup repository {pct:g}% full: {repo.name}',
                detail=f'Threshold {policy.capacity_pct}%.')

    for rep in conn.replications.select_related('organization'):
        policy = policy_for(rep.organization)
        base = dict(organization=rep.organization, replication=rep)
        if rep.state == 'failed':
            out[f'replication_failed:{rep.external_id}'] = dict(
                base, kind='replication_failed', severity='critical', title=f'Replication failed: {rep.name}',
                detail=rep.message or 'The last replication run failed.')
        elif rep.state != 'unknown' and rep.last_run_at is not None and (
                rep.last_success_at is None
                or now - rep.last_success_at > timedelta(hours=policy.replication_lag_hours)):
            out[f'replication_lag:{rep.external_id}'] = dict(
                base, kind='replication_lag', severity='warning', title=f'Replication lagging: {rep.name}',
                detail=f'Last successful copy {age_text(rep.last_success_at, now)}; '
                       f'limit {policy.replication_lag_hours} h.')

    for system in conn.systems.select_related('customer').filter(jobs__isnull=True):  # unmapped (customer NULL) uses the default policy
        if policy_for(system.customer).alert_missing_protected_device:
            out[f'no_job:{system.external_id}'] = dict(
                organization=system.customer, system=system, kind='no_job', severity='warning',
                title=f'No backup job protects {system.name}',
                detail='This system is registered for backup monitoring but no job reports on it.')
    return out


def _live(conn, key, org=None):
    qs = BackupAlert.objects.filter(dedup_key=key, status__in=[ALERT_OPEN, ALERT_ACK])
    return qs.filter(connection=conn) if conn is not None else qs.filter(connection__isnull=True, organization=org)


def _upsert(conn, key, fields, now, user_ticket=True):
    live = _live(conn, key, fields.get('organization')).first()
    if live is not None:
        live.last_seen_at = now
        live.occurrences += 1
        live.title, live.detail, live.severity = fields['title'][:300], fields['detail'], fields['severity']
        live.save(update_fields=['last_seen_at', 'occurrences', 'title', 'detail', 'severity'])
        return live, False
    try:
        with transaction.atomic():
            alert = BackupAlert.objects.create(
                connection=conn, dedup_key=key, first_seen_at=now, last_seen_at=now,
                **dict(fields, title=fields['title'][:300]))
    except IntegrityError:  # concurrent evaluation created it first
        return _live(conn, key, fields.get('organization')).get(), False
    return alert, True


def _resolve(qs, now):
    """Resolve alerts whose condition cleared. A job alert cleared by a later
    successful backup closes its ticket (subject to the automatic-close
    checks); any other clearing leaves the ticket open with a note."""
    n = 0
    for alert in qs.select_related('job', 'ticket', 'ticket__status'):
        recovered = (alert.kind in JOB_ALERT_KINDS and alert.job_id and alert.job.last_success_at
                     and alert.job.last_success_at > alert.first_seen_at)
        alert.status, alert.resolved_at = ALERT_RESOLVED, now
        alert.resolution = 'backup_succeeded' if recovered else 'cleared'
        alert.save(update_fields=['status', 'resolved_at', 'resolution'])
        n += 1
        if alert.ticket_id:
            try:
                from .tickets import ticket_after_recovery
                ticket_after_recovery(alert, recovered, now)
            except Exception:
                logger.exception('ticket follow-up for backup alert %s failed', alert.pk)
    return n


def evaluate_connection(conn: BackupConnection, now=None) -> dict:
    now = now or timezone.now()
    stats = {'opened': 0, 'resolved': 0, 'live': 0}
    if not conn.active:
        return stats
    freshness, contact = connection_freshness(conn, now)
    if freshness == 'never':
        return stats          # nothing has ever been reported: nothing to conclude
    if freshness == 'stale':
        desired = {'stale': dict(
            organization=conn.default_customer, kind='stale', severity='warning',
            title=f'No recent data from {conn.name}',
            detail=f'Last good contact {age_text(contact, now)}. '
                   f'{conn.last_poll_error or "Backup health below is not current."}')}
        resolve_missing = False
    else:
        desired = _desired_for_connection(conn, now)
        resolve_missing = True

    new_alerts = []
    for key, fields in desired.items():
        alert, created = _upsert(conn, key, fields, now)
        stats['live'] += 1
        if created:
            stats['opened'] += 1
            new_alerts.append(alert)
    if resolve_missing:
        stale = BackupAlert.objects.filter(connection=conn, status__in=[ALERT_OPEN, ALERT_ACK]) \
            .exclude(dedup_key__in=list(desired))
        stats['resolved'] = _resolve(stale, now)
    for alert in new_alerts:
        _maybe_ticket(alert)
    return stats


def _maybe_ticket(alert):
    if alert.organization_id is None or alert.ticket_id:
        return   # a ticket needs a customer
    if not BackupAlertPolicy.for_org(alert.organization).auto_ticket:
        return
    from .tickets import create_ticket_for_alert
    try:
        create_ticket_for_alert(alert)
    except Exception:
        logger.exception('auto-ticket for backup alert %s failed', alert.pk)


def _desired_for_customers(now):
    """{(organization id, dedup_key): fields} for customer-level alerts."""
    out = {}
    policies = {}

    def policy_for(org):
        if org.pk not in policies:
            policies[org.pk] = BackupAlertPolicy.for_org(org)
        return policies[org.pk]

    for d in AssetBackupCoverage.objects.filter(decision=AssetBackupCoverage.DECISION_NOT_PROTECTED) \
            .select_related('asset', 'organization'):
        if d.asset.organization_id != d.organization_id or d.asset.backup_systems.exists():
            continue    # a provider reports it now: coverage comes from the data
        if policy_for(d.organization).alert_unprotected_assets:
            out[(d.organization_id, f'unprotected:asset:{d.asset_id}')] = dict(
                organization=d.organization, asset=d.asset, kind='unprotected', severity='warning',
                title=f'Not protected by any backup: {d.asset.name}',
                detail=f'Confirmed by {d.decided_by or "an administrator"} on {d.decided_at:%Y-%m-%d}. '
                       f'{d.note}'.strip())
    seen = set()
    for t in RestoreTest.objects.select_related('organization', 'system').order_by('-tested_on', '-pk'):
        ident = (t.organization_id, f'sys:{t.system_id}' if t.system_id else f'name:{t.system_name.strip().lower()}')
        if ident in seen:
            continue
        seen.add(ident)
        if t.result == 'failed' and policy_for(t.organization).alert_restore_failures:
            out[(t.organization_id, f'restore_failed:{ident[1]}'[:300])] = dict(
                organization=t.organization, system=t.system, asset=t.system.asset if t.system_id else None,
                kind='restore_failed', severity='critical', title=f'Restore test failed: {t.label}',
                detail=f'Restore test on {t.tested_on} failed. {t.notes}'.strip()[:2000])
    out.update(_restore_due(now, policy_for))
    return out


def _restore_due(now, policy_for):
    """Scheduled restore test reminders: customers whose policy turns them on
    get one "restore test due" alert per protected system (with a backup job)
    that was never restore-tested or whose latest test is older than the
    policy's restore test age. A passed backup never satisfies it."""
    from .models import ProtectedSystem
    out = {}
    today = now.date()
    latest = {}
    for t in RestoreTest.objects.filter(system__isnull=False).order_by('-tested_on', '-pk') \
            .values('system_id', 'tested_on'):
        latest.setdefault(t['system_id'], t['tested_on'])
    for system in ProtectedSystem.objects.filter(customer__isnull=False, jobs__isnull=False).distinct() \
            .select_related('customer', 'asset'):
        policy = policy_for(system.customer)
        if not policy.restore_test_reminders:
            continue
        tested = latest.get(system.pk)
        if tested is not None and (today - tested).days <= policy.restore_test_max_age_days:
            continue
        detail = (f'Last restore test {tested} ({(today - tested).days} d ago)' if tested else
                  'No restore test on record') + (f'; policy: every {policy.restore_test_max_age_days} d. '
                                                  'A successful backup does not count as a tested restore.')
        out[(system.customer_id, f'restore_due:sys:{system.pk}')] = {
            'organization': system.customer, 'system': system, 'asset': system.asset, 'kind': 'restore_due',
            'severity': 'warning', 'title': f'Restore test due: {system.name}', 'detail': detail}
    return out


def evaluate_customers(now=None) -> dict:
    """Customer-level alerts (no single connection raises them)."""
    now = now or timezone.now()
    stats = {'opened': 0, 'resolved': 0, 'live': 0}
    desired = _desired_for_customers(now)
    new_alerts = []
    for (_org_id, key), fields in desired.items():
        alert, created = _upsert(None, key, fields, now)
        stats['live'] += 1
        if created:
            stats['opened'] += 1
            new_alerts.append(alert)
    live = BackupAlert.objects.filter(connection__isnull=True, status__in=[ALERT_OPEN, ALERT_ACK])
    gone = [a.pk for a in live.only('pk', 'organization_id', 'dedup_key')
            if (a.organization_id, a.dedup_key) not in desired]
    stats['resolved'] = _resolve(BackupAlert.objects.filter(pk__in=gone), now)
    for alert in new_alerts:
        _maybe_ticket(alert)
    return stats


def evaluate_all(now=None) -> dict:
    total = {'opened': 0, 'resolved': 0, 'live': 0}
    for conn in BackupConnection.objects.filter(active=True):
        try:
            s = evaluate_connection(conn, now)
        except Exception:
            logger.exception('backup alert evaluation failed for connection %s', conn.pk)
            continue
        for k in total:
            total[k] += s[k]
    try:
        s = evaluate_customers(now)
        for k in total:
            total[k] += s[k]
    except Exception:
        logger.exception('customer-level backup alert evaluation failed')
    return total
