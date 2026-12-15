"""119.5 The `ti_inventory` task: refresh the technology inventory.

`run(write, **options)` is registered in `jobs.TI_RUNNERS`; `jobs.run_ti_task`
calls it only while the module, "Threat intelligence" and "Customer impact
assessment" (`intel_impact_enabled`) are on (otherwise the task says why it
is idle and changes nothing). Each run:

1. syncs the ownership review queue (`ownership.sync`);
2. computes every writer's stamp for every customer (one or two aggregate
   queries per writer) and skips a (customer, writer) whose stamp, the
   catalog stamp and the documentation freshness are unchanged since its
   last successful run (incremental by source sync time; `--full` ignores
   the stamps);
3. per customer with changes: collects the changed writers (all identity
   writers together when one changed, so consolidation sees every source),
   consolidates the asset identities, writes the observations
   (`writer.apply`), detects conflicts, and stores the outcome and the
   source health lines as `AdapterRun` rows (`inventory.<writer>`), the same
   health line the 118.24 adapters keep.

A writer switched off by an `AdapterSetting` row (`inventory.<writer>`)
writes nothing; its observations are kept and age into stale. A failing
writer never blocks the others (its own savepoint) and keeps its stamp, so
the next run retries. The inventory is never written during a page request:
the "Refresh now" button only queues the task (`request_refresh`).
"""
from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from . import collectors, conflicts, identity, ownership, writer

log = logging.getLogger(__name__)
TASK = 'ti_inventory'


def disabled_writers():
    from ..models import AdapterSetting
    keys = set(AdapterSetting.objects.filter(enabled=False, adapter_key__startswith='inventory.')
               .values_list('adapter_key', flat=True))
    return {w.key for w in collectors.WRITERS if collectors.setting_key(w.key) in keys}


def _context(now, index):
    from ..models import ThreatExposureSettings
    cache = {}

    def ct(app_label, model):
        if (app_label, model) not in cache:
            cache[(app_label, model)] = collectors._ct_id(app_label, model)
        return cache[(app_label, model)]
    days = int(ThreatExposureSettings.get().default_freshness_days or 180)
    return {'now': now, 'ct': ct, 'record': identity.record, 'doc_days': days, 'index': index}


def _identity_map(org_id):
    from ..models import AssetIdentityLink
    return {(a, r): i for a, r, i in AssetIdentityLink.objects.filter(organization_id=org_id, is_active=True)
            .values_list('adapter_key', 'source_record_id', 'identity_id')}


def run_org(org, writers, ctx, *, runs=None, stamps=None):
    """Collect and write `writers` (keys) for one customer. Returns {key: summary}."""
    from ..models import AdapterRun
    now, idx = ctx['now'], ctx['index']
    runs = runs or {}
    collected, errors = {}, {}
    for key in writers:
        try:
            collected[key] = collectors.BY_KEY[key].collect(org, ctx)
        except Exception as exc:   # one broken source never blocks the others
            log.exception('inventory writer %s failed to read for customer %s', key, org.pk)
            errors[key] = f'{type(exc).__name__}: {exc}'[:500]
    ident_writers = [k for k in collected if collectors.BY_KEY[k].identity]
    if ident_writers:
        records = [r for k in ident_writers for r in collected[k].identity_records]
        id_map = identity.consolidate(org.pk, records, now)
    else:
        id_map = _identity_map(org.pk)
    results = {}
    for key, col in collected.items():
        try:
            with transaction.atomic():
                results[key] = writer.apply(org.pk, key, col.items, now=now, hold_connections=col.hold, index=idx,
                                            identity_map=id_map)
        except Exception as exc:
            log.exception('inventory writer %s failed to write for customer %s', key, org.pk)
            errors[key] = f'{type(exc).__name__}: {exc}'[:500]
    found = conflicts.detect(org.pk, now, idx) if results else {'conflicts': 0, 'opened': 0, 'closed': 0}
    for key in writers:
        res = results.get(key, {})
        err = errors.get(key, '')
        prev = runs.get((org.pk, key))
        checkpoint = {'stamp': (stamps or {}).get(key)} if not err else (prev.checkpoint if prev else {})
        AdapterRun.objects.update_or_create(
            organization=org, adapter_key=collectors.setting_key(key),
            defaults={'ran_at': now, 'ok': not err, 'error': err,
                      'sources': collected[key].health if key in collected else [],
                      'proposals': res.get('facts', 0), 'updated': res.get('refreshed', 0) + res.get('superseded', 0),
                      'kept': res.get('held', 0), 'observations': res.get('created', 0) + res.get('superseded', 0),
                      'checkpoint': checkpoint})
        results.setdefault(key, {})['error'] = err
    results['conflicts'] = found
    return results


def run(write=print, *, full=False, org_ids=None, now=None, **_options):
    """The scheduled run (see the module docstring). Returns the summary line."""
    from core.models import Organization

    from ..catalog import resolver
    from ..models import AdapterRun, InventoryObservation
    now = now or timezone.now()
    # 119.3: hardware models of the equipment catalog are catalog products before the writers resolve names.
    from ..catalog.hardware import sync_equipment_models
    try:
        hw = sync_equipment_models(now=now)
    except Exception:  # noqa: BLE001 - the inventory still refreshes with the catalog as it is
        log.exception('equipment model sync failed')
        hw = {}
    idx = resolver.get_index()
    ctx = _context(now, idx)
    own = ownership.sync(now)
    off = disabled_writers()
    active = [w for w in collectors.WRITERS if w.key not in off]
    stamps = {}
    for w in active:
        try:
            stamps[w.key] = w.stamps(now)
        except Exception:   # a missing table on a partial install never stops the others
            log.exception('inventory writer %s could not compute its stamps', w.key)
            stamps[w.key] = None
    org_set = set()
    for st in stamps.values():
        org_set.update(st or {})
    # Customers whose sources all disappeared still need their rows retired.
    org_set.update(InventoryObservation.objects.filter(is_current=True).exclude(adapter_key='')
                   .values_list('organization_id', flat=True).distinct())
    if org_ids is not None:
        org_set &= set(org_ids)
    runs = {(r.organization_id, r.adapter_key.split('.', 1)[1]): r for r in AdapterRun.objects.filter(
        adapter_key__startswith='inventory.', organization_id__in=org_set)}
    base = (str(idx.stamp), ctx['doc_days'])
    totals = {'customers': 0, 'created': 0, 'superseded': 0, 'retired': 0, 'held': 0, 'unmatched': 0,
              'conflicts': 0, 'errors': 0}
    orgs = {o.pk: o for o in Organization.objects.filter(pk__in=org_set)}
    for org_id in sorted(orgs):
        org = orgs[org_id]
        org_stamps = {}
        changed = []
        for w in active:
            if stamps[w.key] is None:
                continue
            org_stamps[w.key] = repr((base, stamps[w.key].get(org_id)))
            prev = runs.get((org_id, w.key))
            if full or prev is None or not prev.ok or (prev.checkpoint or {}).get('stamp') != org_stamps[w.key]:
                changed.append(w.key)
        if any(collectors.BY_KEY[k].identity for k in changed):
            changed = sorted(set(changed) | {k for k in collectors.IDENTITY_WRITERS if k in org_stamps})
        if not changed:
            continue
        res = run_org(org, changed, ctx, runs=runs, stamps=org_stamps)
        totals['customers'] += 1
        # 119.12: changed observations (software installed / removed, firmware, updates, a source synchronized
        # or disconnected) queue the customer's reassessment.
        if any(res.get(k, {}).get(f, 0) for k in changed for f in ('created', 'superseded', 'retired')) \
                or res['conflicts'].get('opened') or res['conflicts'].get('closed'):
            from .. import ti_reassess
            ti_reassess.request_customer(org, 'technology inventory changed', now=now)
        for key in changed:
            r = res.get(key, {})
            for f in ('created', 'superseded', 'retired', 'held', 'unmatched'):
                totals[f] += r.get(f, 0)
            totals['errors'] += bool(r.get('error'))
        totals['conflicts'] += res['conflicts']['conflicts']
    msg = (f'Technology inventory: {totals["customers"]} customer(s) refreshed; {totals["created"]} new, '
           f'{totals["superseded"]} changed, {totals["retired"]} no longer reported, {totals["held"]} kept from '
           f'disconnected sources, {totals["unmatched"]} sent to the catalog review queue, {totals["conflicts"]} '
           f'version conflict(s), {totals["errors"]} writer error(s); ownership reviews open {own["open"]} '
           f'(opened {own["opened"]}, closed {own["closed"]}).'
           + (f' Switched off: {", ".join(sorted(off))}.' if off else '')
           + (f' Equipment catalog: {hw.get("created", 0)} hardware model(s) added to the technology catalog.'
              if hw.get('created') else ''))
    write(msg)
    return msg


def request_refresh(user=None):
    """Queue the next `ti_inventory` run now (never runs in the request).
    Returns (queued, message)."""
    from core.models import ScheduledTask
    task = ScheduledTask.objects.filter(task_type=TASK).first()
    if task is None or not task.enabled:
        return False, ('The scheduled task "ti_inventory" is disabled. Enable it in Settings → Scheduler; '
                       'the inventory refreshes on its next run.')
    task.next_run_at = timezone.now()
    task.save(update_fields=['next_run_at'])
    return True, 'The technology inventory refresh is queued; it runs within a minute on the scheduler.'
