"""Intelligence health (119.29, spec 24.21-24.32): what the intelligence
health page shows, from stored rows only (never a call, never a fetch).

* per source: state (sources.health: disabled, never synchronized, current,
  stale, failing, rate limited, no fetcher), last successful and last
  attempted update, records imported, updated and failed, the last API
  error (already redacted when stored), rate limit state and the runs and
  failed runs of the last seven days;
* processing backlog: queued reassessments (oldest request), import runs
  pending or running, open unmatched products in the catalog review queue;
* the Phase 119 scheduled tasks (enabled, last run, last status);
* integration failures limited to the viewer's customers: inventory adapter
  runs that failed or whose source was disconnected or stale, and failing
  REST / file connectors (install-wide ones, or the viewer's customers');
* retention: the configured periods and what the next runs would prune.

A failed, stale, rate-limited or never-synchronized source is never shown as
current, and the page says that a source problem never means the customers
are unaffected (spec 24.32). The query count is fixed whatever the number of
sources, runs, customers or adapter runs (core/tests/test_page_budgets.py).
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Min, Q, Sum
from django.utils import timezone

from . import access
from .sources import health as H

RECENT_DAYS = 7
FAILED_RUNS = 10
ADAPTER_ROWS = 400
LIST_LIMIT = 50


def sources(now):
    from .models import IntelSource
    from .sources import registry
    since = now - timedelta(days=RECENT_DAYS)
    rows = list(IntelSource.objects.annotate(
        runs_recent=Count('runs', filter=Q(runs__started_at__gte=since)),
        runs_failed=Count('runs', filter=Q(runs__started_at__gte=since, runs__ok=False)),
        records_failed_recent=Sum('runs__records_failed', filter=Q(runs__started_at__gte=since)),
    ).order_by('-enabled', 'priority', 'label'))
    counts = {k: 0 for k in H.LABELS}
    for s in rows:
        s.health = H.source_health(s, now, has_fetcher=registry.fetcher_for(s) is not None)
        counts[s.health.state] += 1
    enabled = [s for s in rows if s.enabled]
    problems = [s for s in enabled if not s.health.healthy]
    return {'rows': rows, 'counts': counts, 'enabled': len(enabled), 'problems': problems,
            'healthy': sum(1 for s in enabled if s.health.healthy),
            'records_imported': sum(s.imported_count for s in rows),
            'records_updated': sum(s.updated_count for s in rows),
            'records_failed': sum(s.failed_count for s in rows)}


def failed_runs():
    from .models import IntelFetchRun
    return list(IntelFetchRun.objects.filter(ok=False).select_related('source')
                .order_by('-started_at', '-pk')[:FAILED_RUNS])


def backlog():
    from .models import ImpactReassessment, ImportRun, UnmatchedProduct
    re = ImpactReassessment.objects.aggregate(n=Count('pk'), oldest=Min('requested_at'),
                                              failing=Count('pk', filter=Q(attempts__gt=0)))
    return {'reassessments': re['n'], 'reassessments_oldest': re['oldest'], 'reassessments_retrying': re['failing'],
            'imports': ImportRun.objects.filter(status__in=('pending', 'running')).count(),
            'unmatched': UnmatchedProduct.objects.filter(status='open').count()}


def tasks():
    from core.models import ScheduledTask

    from .jobs import TI_TASKS
    found = {t.task_type: t for t in ScheduledTask.objects.filter(task_type__in=list(TI_TASKS))}
    labels = dict(ScheduledTask.TASK_TYPES)
    return [{'key': k, 'label': labels.get(k, k), 'owner': TI_TASKS[k][3], 'task': found.get(k)}
            for k in TI_TASKS]


def integration_failures(org_ids, now):
    """Inventory adapter runs that failed or report a disconnected or stale
    source, and failing connectors, limited to the viewer's customers."""
    from .models import AdapterRun, ConnectorDefinition
    qs = AdapterRun.objects.filter(adapter_key__startswith='inventory.').select_related('organization')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    rows, customers = [], set()
    for run in qs.order_by('-ran_at', '-pk')[:ADAPTER_ROWS]:
        bad = [s for s in (run.sources or []) if isinstance(s, dict)
               and (s.get('connected') is False or s.get('stale'))]
        if run.ok and not bad:
            continue
        customers.add(run.organization_id)
        if len(rows) < LIST_LIMIT:
            rows.append({'run': run, 'org': run.organization, 'error': run.error,
                         'sources': [{'label': str(s.get('label') or s.get('name') or s.get('key') or 'Source')[:120],
                                      'connected': s.get('connected', True), 'stale': bool(s.get('stale')),
                                      'synced': s.get('last_sync') or s.get('synced_at') or ''} for s in bad[:5]]})
    conns = ConnectorDefinition.objects.filter(enabled=True).filter(Q(consecutive_failures__gt=0) | ~Q(last_error=''))
    if org_ids is not None:
        conns = conns.filter(Q(organization__isnull=True) | Q(organization_id__in=org_ids))
    return {'rows': rows, 'customers': len(customers), 'connectors': list(conns.order_by('name')[:LIST_LIMIT])}


def retention(user):
    from . import ti_retention
    st = access.module_settings()
    out = {'periods': [(label, getattr(st, field)) for _k, field, label in ti_retention.SETTINGS],
           'can_manage': access.can_manage_install(user, 'threat_manage_scoring')}
    if out['can_manage']:
        eligible = ti_retention.eligible()
        out['eligible'] = [(label, eligible[k]) for k, _f, label in ti_retention.SETTINGS]
    return out


def summary(user, org_ids, now=None):
    now = now or timezone.now()
    src = sources(now)
    return {'now': now, 'sources': src, 'failed_runs': failed_runs(), 'backlog': backlog(), 'tasks': tasks(),
            'integrations': integration_failures(org_ids, now), 'retention': retention(user),
            'recent_days': RECENT_DAYS, 'labels': H.LABELS}
