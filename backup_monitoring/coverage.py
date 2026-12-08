"""Protection coverage across every provider (74.9).

Compares the asset inventory with what the backup providers report.

Per asset, one coverage state:

  verified       a linked system has a completed backup within the RPO
  failed         a linked system's latest backup failed
  overdue        the newest completed backup is older than the RPO (or the
                 job's missed threshold when no RPO is set)
  not_protected  an administrator confirmed that no provider covers it
  not_required   an administrator decided it needs no backup
  unknown        no confirmed match yet, or the data is stale / missing —
                 never shown as "not protected"

Backup success, replication, restore verification and integrity
verification (recoverability as the provider checks it) are four separate
columns; none is derived from another.

Matching: a provider system is linked to an asset only by a technician
(confirm a suggestion or pick the asset). Suggestions come from the stable
details the provider sends: serial number first, then host name, then the
exact device name, within the system's own customer only. Once confirmed the
link is remembered by the provider's stable identifier.
"""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .health import BADGE as JOB_BADGE, age_text, connection_freshness, job_rows, worst
from .models import (MATCH_CONFIRMED, MATCH_REJECTED, MATCH_SUGGESTED, MATCH_UNMATCHED, AssetBackupCoverage,
                     BackupAlert, BackupAlertPolicy, BackupJob, BackupReplication, ProtectedSystem, RestoreTest)

# Asset types expected to be backed up. Others appear only when a provider
# reports them or a decision is recorded.
NEEDS_BACKUP_TYPES = ('server', 'workstation', 'desktop', 'laptop', 'nas', 'san')

STATES = ['verified', 'failed', 'overdue', 'not_protected', 'unknown', 'not_required']
LABEL = {'verified': 'Protected (verified)', 'failed': 'Failed', 'overdue': 'Overdue',
         'not_protected': 'Not protected', 'unknown': 'Unknown', 'not_required': 'Not required'}
BADGE = {'verified': 'success', 'failed': 'danger', 'overdue': 'warning', 'not_protected': 'danger',
         'unknown': 'secondary', 'not_required': 'light'}
RANK = {'failed': 5, 'not_protected': 4, 'overdue': 3, 'unknown': 2, 'verified': 1, 'not_required': 0}


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _norm(value):
    return (value or '').strip().lower()


def suggest_for(system):
    """(asset, reason) or (None, '') — a suggestion, never a match."""
    from assets.models import Asset
    if system.customer_id is None:
        return None, ''
    assets = Asset.objects.filter(organization_id=system.customer_id)
    if system.serial_number.strip():
        hit = list(assets.filter(serial_number__iexact=system.serial_number.strip())[:2])
        if len(hit) == 1:
            return hit[0], 'same serial number'
    for value, reason in ((system.hostname, 'same host name'), (system.name, 'same name')):
        v = _norm(value)
        if not v:
            continue
        short = v.split('.')[0]
        hit = list(assets.filter(Q(hostname__iexact=v) | Q(hostname__iexact=short) | Q(name__iexact=v)
                                 | Q(name__iexact=short))[:2])
        if len(hit) == 1:
            return hit[0], reason
    return None, ''


def suggest_matches(connection):
    """Fill suggestions for this connection's unmatched systems. Systems
    already linked, confirmed or whose suggestion was rejected are left alone."""
    n = 0
    for system in connection.systems.filter(asset__isnull=True, match_state=MATCH_UNMATCHED,
                                            customer__isnull=False):
        asset, reason = suggest_for(system)
        if asset is not None:
            system.suggested_asset, system.match_reason, system.match_state = asset, reason, MATCH_SUGGESTED
            system.save(update_fields=['suggested_asset', 'match_reason', 'match_state'])
            n += 1
    return n


def confirm_match(system, asset, user):
    if asset.organization_id != system.customer_id:
        raise ValueError('That asset belongs to a different customer.')
    system.asset, system.match_state = asset, MATCH_CONFIRMED
    system.suggested_asset, system.matched_by, system.matched_at = None, user, timezone.now()
    system.save(update_fields=['asset', 'match_state', 'suggested_asset', 'matched_by', 'matched_at'])


def reject_match(system, user):
    system.match_state, system.suggested_asset = MATCH_REJECTED, None
    system.matched_by, system.matched_at = user, timezone.now()
    system.save(update_fields=['match_state', 'suggested_asset', 'matched_by', 'matched_at'])


# ---------------------------------------------------------------------------
# RPO
# ---------------------------------------------------------------------------

def asset_rpo_hours(asset_ids):
    """{asset id: RPO hours} from Customer 360 recovery objectives (the
    strictest objective when an asset has several)."""
    if not asset_ids:
        return {}
    try:
        from customer360.models.backup_dr import RecoveryObjective
    except Exception:
        return {}
    out = {}
    for aid, minutes in RecoveryObjective.objects.filter(asset_id__in=asset_ids, rpo_minutes__isnull=False) \
            .values_list('asset_id', 'rpo_minutes'):
        hours = max(1, -(-minutes // 60))
        out[aid] = min(hours, out.get(aid, hours))
    return out


def rpo_for(job, policy, rpo_by_asset):
    asset_id = job.system.asset_id if job.system_id and job.system else None
    if asset_id and asset_id in rpo_by_asset:
        return rpo_by_asset[asset_id], 'device objective'
    if policy.rpo_hours:
        return policy.rpo_hours, 'customer policy'
    return None, ''


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def _restore_by_system(org_ids):
    """{system id: latest RestoreTest} and {asset id: latest} (Customer 360
    restore tests name the asset)."""
    by_system, by_asset = {}, {}
    qs = RestoreTest.objects.filter(organization_id__in=org_ids).order_by('-tested_on', '-pk')
    for t in qs.select_related('system'):
        if t.system_id and t.system_id not in by_system:
            by_system[t.system_id] = t
            if t.system.asset_id and t.system.asset_id not in by_asset:
                by_asset[t.system.asset_id] = t
    try:
        from customer360.models.backup_dr import RestoreTestDetail
        for d in RestoreTestDetail.objects.filter(restore_test__organization_id__in=org_ids, asset__isnull=False) \
                .select_related('restore_test').order_by('-restore_test__tested_on', '-restore_test__pk'):
            by_asset.setdefault(d.asset_id, d.restore_test)
    except Exception:
        pass
    return by_system, by_asset


def _restore_cell(test, policy, now):
    if test is None:
        return {'state': 'none', 'label': 'Never tested', 'badge': 'secondary'}
    days = (now.date() - test.tested_on).days
    if test.result == 'failed':
        return {'state': 'failed', 'label': f'Failed {days} d ago', 'badge': 'danger', 'test': test}
    if days > policy.restore_test_max_age_days:
        return {'state': 'overdue', 'label': f'Overdue ({days} d ago)', 'badge': 'warning', 'test': test}
    return {'state': 'ok', 'label': f'{test.get_result_display()} {days} d ago',
            'badge': 'success' if test.result == 'passed' else 'warning', 'test': test}


def _replication_cell(reps, policy, now):
    if not reps:
        return {'state': 'none', 'label': 'Not reported', 'badge': 'secondary'}
    worst_rep = None
    for r in reps:
        lagging = r.last_success_at is None or now - r.last_success_at > timedelta(hours=policy.replication_lag_hours)
        state = 'failed' if r.state == 'failed' else 'lagging' if (lagging and r.state != 'unknown') else \
            'unknown' if r.state == 'unknown' else 'ok'
        rank = {'failed': 3, 'lagging': 2, 'unknown': 1, 'ok': 0}[state]
        if worst_rep is None or rank > worst_rep[0]:
            worst_rep = (rank, state, r)
    _, state, r = worst_rep
    return {'state': state, 'badge': {'failed': 'danger', 'lagging': 'warning', 'unknown': 'secondary',
                                      'ok': 'success'}[state],
            'label': {'failed': 'Failed', 'lagging': f'Lagging (last OK {age_text(r.last_success_at, now)})',
                      'unknown': 'Not reported', 'ok': f'OK {age_text(r.last_success_at, now)}'}[state]}


def _verify_cell(jobs):
    states = [j.verification_state for j in jobs if j.verification_state]
    if not states:
        return {'state': 'none', 'label': 'Not reported', 'badge': 'secondary'}
    if 'failed' in states:
        return {'state': 'failed', 'label': 'Integrity check failed', 'badge': 'danger'}
    newest = max((j.verified_at for j in jobs if j.verified_at), default=None)
    return {'state': 'ok', 'label': f'Verified {age_text(newest)}' if newest else 'Verified', 'badge': 'success'}


def _backup_state(rows, policy, rpo_hours, now):
    """Coverage state of one system from its job rows."""
    if not rows:
        return 'unknown', None
    states = [r['state'] for r in rows]
    if any(s in ('stale', 'unknown') for s in states) and not any(s in ('ok', 'warning', 'failed', 'missed')
                                                                  for s in states):
        return 'unknown', None
    if 'failed' in states:
        return 'failed', None
    newest = max((r['job'].last_success_at for r in rows if r['job'].last_success_at), default=None)
    if rpo_hours and (newest is None or now - newest > timedelta(hours=rpo_hours)):
        return 'overdue', newest
    if 'missed' in states:
        return 'overdue', newest
    if any(s in ('stale', 'unknown') for s in states):
        return 'unknown', newest
    return 'verified', newest


def overview_rows(orgs, *, include_unmapped=False, now=None):
    """One row per provider system (plus one per asset with no system), for
    the overview page, the report and the coverage alerts."""
    from assets.models import Asset
    now = now or timezone.now()
    org_ids = list(orgs.values_list('pk', flat=True))
    sys_q = Q(customer_id__in=org_ids)
    if include_unmapped:
        sys_q |= Q(customer__isnull=True)
    systems = list(ProtectedSystem.objects.filter(sys_q).select_related('connection', 'customer', 'asset',
                                                                         'suggested_asset'))
    jobs_by_system = {}
    for job in BackupJob.objects.filter(system__in=systems).select_related('connection', 'organization', 'system'):
        jobs_by_system.setdefault(job.system_id, []).append(job)
    reps_by_conn = {}
    for r in BackupReplication.objects.filter(connection_id__in={s.connection_id for s in systems}):
        reps_by_conn.setdefault(r.connection_id, []).append(r)
    policies = {}

    def policy_for(org_id, org):
        if org_id not in policies:
            policies[org_id] = BackupAlertPolicy.for_org(org)
        return policies[org_id]

    restore_sys, restore_asset = _restore_by_system(org_ids)
    asset_ids = {s.asset_id for s in systems if s.asset_id}
    rpo_by_asset = asset_rpo_hours(asset_ids)
    alerts = {}
    alert_q = Q(organization_id__in=org_ids)
    if include_unmapped:
        alert_q |= Q(organization__isnull=True)
    for a in BackupAlert.objects.filter(alert_q, status__in=['open', 'acknowledged']).select_related('ticket', 'job'):
        sid = a.system_id or (a.job.system_id if a.job_id else None)
        alerts.setdefault(('s', sid) if sid else ('a', a.asset_id), []).append(a)

    rows = []
    for s in systems:
        policy = policy_for(s.customer_id, s.customer)
        jobs = jobs_by_system.get(s.pk, [])
        jr = job_rows(jobs, now)
        rpo = rpo_by_asset.get(s.asset_id) or policy.rpo_hours
        state, newest = _backup_state(jr, policy, rpo, now)
        fresh, contact = connection_freshness(s.connection, now)
        row_alerts = alerts.get(('s', s.pk), [])
        rows.append({
            'kind': 'system', 'system': s, 'asset': s.asset, 'customer': s.customer,
            'customer_name': s.customer.name if s.customer else 'Unmapped',
            'device': s.asset.name if s.asset else s.name, 'provider': s.connection.get_provider_display(),
            'provider_key': s.connection.provider, 'connection': s.connection, 'group': s.group_name,
            'match_state': s.match_state, 'state': state, 'label': LABEL[state], 'badge': BADGE[state],
            'job_state': worst(r['state'] for r in jr) if jr else 'unknown',
            'last_success': newest or max((j.last_success_at for j in jobs if j.last_success_at), default=None),
            'rpo_hours': rpo, 'data_age': age_text(contact, now), 'freshness': fresh,
            'replication': _replication_cell(reps_by_conn.get(s.connection_id, []), policy, now),
            'restore': _restore_cell(restore_sys.get(s.pk) or restore_asset.get(s.asset_id), policy, now),
            'verification': _verify_cell(jobs),
            'storage_bytes': sum(j.protected_bytes or 0 for j in jobs) or None,
            'alerts': row_alerts, 'tickets': [a.ticket for a in row_alerts if a.ticket_id],
            'console_link': s.console_link, 'jobs': jobs,
        })

    # Assets no provider reports.
    covered = {s.asset_id for s in systems if s.asset_id}
    decisions = {d.asset_id: d for d in AssetBackupCoverage.objects.filter(organization_id__in=org_ids)}
    assets = Asset.objects.filter(organization_id__in=org_ids).filter(
        Q(asset_type__in=NEEDS_BACKUP_TYPES) | Q(pk__in=list(decisions))).exclude(pk__in=covered) \
        .exclude(replaced_by__isnull=False).select_related('organization')
    for asset in assets:
        d = decisions.get(asset.pk)
        policy = policy_for(asset.organization_id, asset.organization)
        state = d.decision if d else 'unknown'
        row_alerts = alerts.get(('a', asset.pk), [])
        rows.append({
            'kind': 'asset', 'system': None, 'asset': asset, 'customer': asset.organization,
            'customer_name': asset.organization.name, 'device': asset.name, 'provider': '', 'provider_key': '',
            'connection': None, 'group': '', 'match_state': '', 'state': state, 'label': LABEL[state],
            'badge': BADGE[state], 'job_state': '', 'last_success': None, 'rpo_hours': None, 'data_age': '',
            'freshness': '', 'decision': d,
            'replication': {'state': 'none', 'label': '—', 'badge': 'secondary'},
            'restore': _restore_cell(restore_asset.get(asset.pk), policy, now),
            'verification': {'state': 'none', 'label': '—', 'badge': 'secondary'},
            'storage_bytes': None, 'alerts': row_alerts, 'tickets': [a.ticket for a in row_alerts if a.ticket_id],
            'console_link': '', 'jobs': [],
        })
    rows.sort(key=lambda r: (-RANK[r['state']], r['customer_name'].lower(), r['device'].lower()))
    return rows


def counts(rows):
    out = {s: 0 for s in STATES}
    for r in rows:
        out[r['state']] += 1
    return out


def review_queue(orgs, include_unmapped=False):
    q = Q(customer__in=orgs)
    if include_unmapped:
        q |= Q(customer__isnull=True)
    return ProtectedSystem.objects.filter(q, match_state=MATCH_SUGGESTED, asset__isnull=True) \
        .select_related('connection', 'customer', 'suggested_asset')


__all__ = ['overview_rows', 'counts', 'review_queue', 'suggest_matches', 'suggest_for', 'confirm_match',
           'reject_match', 'asset_rpo_hours', 'rpo_for', 'STATES', 'LABEL', 'BADGE', 'NEEDS_BACKUP_TYPES',
           'JOB_BADGE', 'MATCH_CONFIRMED', 'MATCH_REJECTED']
