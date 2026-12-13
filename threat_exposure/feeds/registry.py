"""The 119.6 feed registry: registers the core vulnerability feeds and the
advisory store, and runs the vulnerability feed job.

    register()                      idempotent; called from apps.ready()
    CORE_CONNECTORS                 CISA KEV, NVD, EPSS, Vulnrichment, CVE List
    custom_fetchers() -> [(key, label, kind)]
                                    fetchers an administrator may use for a custom source
                                    (a self-hosted mirror of the same format)
    request_run(source, user)       "Run now": queued for the next feed job pass
    run_vuln_feeds(write, **options) -> str
                                    the `ti_feeds_vuln` task (jobs.TI_RUNNERS)

Record stores: `advisory` and `threat_signal` records go to
intel.store.ingest (119.9). A store failure fails the run (sources.runner
then keeps the checkpoint, so nothing is skipped).

The feed job, after the switch checks of jobs.run_ti_task:
1. sources an administrator asked to run now (enabled, with a fetcher, not
   inside a rate-limit wait), trigger "Run now";
2. every due vulnerability source (sources.runner.run_due; each source its
   own interval and backoff);
3. sources with work left over (an NVD backfill, a CVE List queue) run again,
   trigger "Backfill", until the time budget is spent. Every pass is its own
   fetch run with its own checkpoint, so stopping anywhere loses nothing.
Never called while a page renders.
"""
from __future__ import annotations

import logging
import time

from ..sources import registry as sources_registry

log = logging.getLogger(__name__)

DEFAULT_BUDGET_SECONDS = 15 * 60
MAX_CONTINUATIONS = 50


def _connectors():
    from . import cvelist, epss, kev, nvd, vulnrichment
    return (kev.CONNECTOR, nvd.CONNECTOR, epss.CONNECTOR, vulnrichment.CONNECTOR, cvelist.CONNECTOR)


def _advisory_sink(source, records, run):
    from ..intel.store import ingest
    result = ingest(source, records, fetch_run=run)
    if not result.ok:
        raise RuntimeError(f'the advisory store stopped: {result.error}')
    if result.errors:
        run.error = (run.error + ' ' + '; '.join(result.errors[:10])).strip()[:2000]
    return result.new, result.updated, result.failed


def register():
    """Register the connectors and the advisory store sinks (idempotent:
    a key is simply registered again)."""
    for connector in _connectors():
        sources_registry.register_fetcher(connector)
    sources_registry.register_sink('advisory', _advisory_sink)
    sources_registry.register_sink('threat_signal', _advisory_sink)


def custom_fetchers():
    """Registered fetchers usable by a custom source (`custom_ok`), with the
    source kind they serve."""
    out = []
    for key, fetcher in sorted(sources_registry.fetchers().items()):
        if getattr(fetcher, 'custom_ok', False) and getattr(fetcher, 'kinds', ()):
            out.append((key, getattr(fetcher, 'label', '') or key, fetcher.kinds[0]))
    return out


def request_run(source, user=None):
    cp = dict(source.checkpoint or {})
    cp['run_requested'] = True
    cp['run_requested_by'] = getattr(user, 'pk', None)
    source.checkpoint = cp
    source.save(update_fields=['checkpoint', 'updated_at'])


def _has_more(source):
    fetcher = sources_registry.fetcher_for(source)
    check = getattr(fetcher, 'has_more', None)
    return bool(check and check(source.checkpoint or {}))


def _run(source, trigger, user=None):
    from ..sources import runner
    try:
        return runner.run_source(source, trigger=trigger, user=user)
    except Exception:   # noqa: BLE001 - one source never stops the others
        log.exception('threat intel source %s crashed', source.key)
        return None


def run_vuln_feeds(write, budget_seconds=None, now=None, **_options):
    from django.contrib.auth import get_user_model
    from django.utils import timezone

    from ..models import IntelSource
    from ..sources import runner
    register()
    budget = DEFAULT_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    deadline = time.monotonic() + budget
    now = now or timezone.now()
    sources = list(IntelSource.objects.filter(enabled=True, kind__in=runner.VULN_KINDS).order_by('priority', 'pk'))
    manual = 0
    for src in sources:
        cp = dict(src.checkpoint or {})
        if not cp.get('run_requested'):
            continue
        if sources_registry.fetcher_for(src) is None or (src.rate_limited_until and src.rate_limited_until > now):
            continue
        user = get_user_model().objects.filter(pk=cp.get('run_requested_by')).first() \
            if cp.get('run_requested_by') else None
        cp.pop('run_requested', None)
        cp.pop('run_requested_by', None)
        src.checkpoint = cp
        src.save(update_fields=['checkpoint', 'updated_at'])
        _run(src, 'manual', user)
        manual += 1
    due = runner.run_due(kinds=runner.VULN_KINDS, now=timezone.now())
    more = 0
    for src in sources:
        for _n in range(MAX_CONTINUATIONS):
            if time.monotonic() >= deadline:
                break
            src.refresh_from_db()
            if not src.enabled or src.consecutive_failures or not _has_more(src):
                break
            if src.rate_limited_until and src.rate_limited_until > timezone.now():
                break
            run = _run(src, 'backfill')
            more += 1
            if run is None or run.ok is False:
                break
    msg = (f'{manual} requested run(s); {due["ran"]} due source(s) fetched, {due["failed"]} failed, '
           f'{due["skipped"]} not due or without a fetcher; {more} continuation run(s).')
    write(msg)
    return msg
