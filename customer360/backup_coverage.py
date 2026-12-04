"""116.18 backup coverage: which servers and critical systems lack confirmed backup.

Candidates are the customer's assets that are

* servers or storage (asset types in SERVER_TYPES),
* systems listed in an active DR plan (they are critical by declaration), or
* assets a high or critical `assets.Service` depends on
  (assets.Relationship service -> asset, "depends"),

excluding assets that were replaced (`replaced_by` set).

An asset's backup coverage is **confirmed** only when an active BackupPlan
lists it AND, where backup_monitoring holds a job for it, the latest job
(by last run) succeeded within the plan's expected frequency on data that is
still fresh. Monitoring data older than the plan's frequency, or from a
connection that stopped reporting, is **stale** — never covered. A plan with
no monitoring data for the asset is confirmed by the plan alone and says so.
backup_monitoring is optional: with the module switched off or without
connections, only plans count. St0r is not required (74.7 is planned).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

SERVER_TYPES = ('server', 'nas', 'san')
CANDIDATE_LIMIT = 500

# state -> (label, tone, covered?)
STATES = {
    'covered_monitored': ('Covered — plan and recent successful backup', 'done', True),
    'covered_plan_only': ('Covered by plan — no monitoring data', 'open', True),
    'stale': ('Stale — no successful backup within the plan frequency', 'warn', False),
    'failed': ('Latest backup failed', 'danger', False),
    'no_result': ('In a plan — monitoring has no completed run', 'warn', False),
    'monitored_no_plan': ('Backed up per monitoring — not in a backup plan', 'warn', False),
    'not_covered': ('Not in a backup plan, no recent successful backup', 'danger', False),
}


@dataclass
class CoverageRow:
    asset: object
    reasons: list
    state: str
    plans: list
    job: object = None
    last_success_at: object = None
    data_note: str = ''

    @property
    def label(self):
        return STATES[self.state][0]

    @property
    def tone(self):
        return STATES[self.state][1]

    @property
    def covered(self):
        return STATES[self.state][2]


def _monitoring_on():
    from core.feature_gates import feature_on
    return feature_on('backup_monitoring_enabled')


def candidate_assets(org):
    from assets.models import Asset, Relationship, Service
    from .models import RecoveryObjective
    dr_ids = set(RecoveryObjective.objects.filter(plan__organization=org, plan__is_active=True)
                 .values_list('asset_id', flat=True))
    critical_services = Service.objects.filter(organization=org, criticality__in=('high', 'critical'))
    svc_ids = set(Relationship.objects.filter(organization=org, source_type='service', relation_type='depends',
                                              target_type='asset',
                                              source_id__in=critical_services.values('pk'))
                  .values_list('target_id', flat=True))
    q = Q(asset_type__in=SERVER_TYPES) | Q(pk__in=dr_ids) | Q(pk__in=svc_ids)
    assets = list(Asset.objects.filter(organization=org, replaced_by__isnull=True).filter(q)
                  .only('id', 'name', 'asset_type', 'organization_id').order_by('name')[:CANDIDATE_LIMIT + 1])
    truncated = len(assets) > CANDIDATE_LIMIT
    assets = assets[:CANDIDATE_LIMIT]
    out = []
    for a in assets:
        reasons = []
        if a.asset_type in SERVER_TYPES:
            reasons.append(a.get_asset_type_display())
        if a.pk in dr_ids:
            reasons.append('In a DR plan')
        if a.pk in svc_ids:
            reasons.append('Critical service depends on it')
        out.append((a, reasons))
    return out, truncated


def coverage(org, now=None):
    """(rows, truncated): a CoverageRow for every candidate asset."""
    from .models import BackupPlan
    now = now or timezone.now()
    candidates, truncated = candidate_assets(org)
    if not candidates:
        return [], truncated
    ids = [a.pk for a, _r in candidates]

    plans_by_asset: dict = {}
    through = BackupPlan.protected_assets.through
    for asset_id, plan_id, name, freq in (through.objects.filter(
            backupplan__organization=org, backupplan__is_active=True, asset_id__in=ids)
            .values_list('asset_id', 'backupplan_id', 'backupplan__name', 'backupplan__expected_frequency_hours')):
        plans_by_asset.setdefault(asset_id, []).append({'id': plan_id, 'name': name, 'hours': freq})

    jobs_by_asset: dict = {}
    if _monitoring_on():
        from backup_monitoring.models import BackupJob
        for job in (BackupJob.objects.filter(organization=org, system__asset_id__in=ids)
                    .select_related('connection', 'system')):
            aid = job.system.asset_id
            cur = jobs_by_asset.get(aid)
            if cur is None or (job.last_run_at or job.created_at) > (cur.last_run_at or cur.created_at):
                jobs_by_asset[aid] = job

    from backup_monitoring.health import age_text, connection_freshness
    fresh_cache = {}
    rows = []
    for asset, reasons in candidates:
        plans = plans_by_asset.get(asset.pk, [])
        job = jobs_by_asset.get(asset.pk)
        job_state, note = None, ''
        if job is not None:
            conn = job.connection
            if conn.pk not in fresh_cache:
                fresh_cache[conn.pk] = connection_freshness(conn, now)
            freshness, contact = fresh_cache[conn.pk]
            if freshness in ('stale', 'inactive'):
                job_state = 'stale'
                note = f'{conn.name}: no data since {age_text(contact, now)}.'
            elif job.last_run_at is None:
                job_state = 'no_result'
                note = f'Job "{job.name}" has not reported a run.'
            elif job.last_status == 'failed':
                job_state = 'failed'
                note = f'Job "{job.name}" failed {age_text(job.last_run_at, now)}.'
            else:
                # The most lenient frequency of the plans listing the asset; the
                # job's own expected interval when no plan lists it.
                hours = max((p['hours'] for p in plans), default=None) or job.expected_interval_hours or 26
                if job.last_success_at is None or now - job.last_success_at > timedelta(hours=hours):
                    job_state = 'stale'
                    note = (f'Job "{job.name}": last success {age_text(job.last_success_at, now)}, '
                            f'expected within {hours} h.')
                else:
                    job_state = 'ok'
                    note = f'Job "{job.name}": last success {age_text(job.last_success_at, now)}.'
        if plans:
            if job is None:
                state = 'covered_plan_only'
            elif job_state == 'ok':
                state = 'covered_monitored'
            else:
                state = job_state
        else:
            state = 'monitored_no_plan' if job_state == 'ok' else 'not_covered'
        rows.append(CoverageRow(asset=asset, reasons=reasons, state=state, plans=plans, job=job,
                                last_success_at=getattr(job, 'last_success_at', None), data_note=note))
    return rows, truncated


def gaps(rows):
    return [r for r in rows if not r.covered]
