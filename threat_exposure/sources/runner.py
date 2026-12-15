"""Running intelligence sources (119.4): the fetch-run lifecycle around a
registered fetcher. Called by the feed jobs of 119.6 / 119.7 / 119.8 (their
task runners in jobs.TI_RUNNERS) and never while a page renders.

    run_source(source, trigger='scheduler', user=None, dry_run=False) -> IntelFetchRun | None
    due(source, now) -> bool
    run_due(kinds=None, now=None, write=None) -> {'ran': n, 'skipped': n, 'failed': n}

Rules: a disabled source never runs (consent to outbound traffic); a source
inside its `rate_limited_until` window waits; failures back off
exponentially (poll interval x 2^failures, at most 24 h); every run is an
`IntelFetchRun` with counts, HTTP status, checkpoint before / after and a
redacted error; the source keeps last attempt / last success / last error so
its health is computed from stored fields (health.py). A failed run never
advances the checkpoint and never touches stored records, so the last good
data stays, labelled with its last successful sync.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .. import http
from . import registry

log = logging.getLogger(__name__)

MAX_BACKOFF_MINUTES = 24 * 60
VULN_KINDS = ('vuln_catalog', 'exploitation', 'scoring', 'ecosystem', 'vendor', 'cert', 'lifecycle', 'custom')
NEWS_KINDS = ('news', 'taxii')


def next_due(source):
    if source.last_attempt_at is None:
        return None
    minutes = source.poll_interval_minutes
    if source.consecutive_failures:
        minutes = min(minutes * (2 ** min(source.consecutive_failures, 8)), MAX_BACKOFF_MINUTES)
    return source.last_attempt_at + timedelta(minutes=minutes)


def due(source, now=None):
    now = now or timezone.now()
    if not source.enabled:
        return False
    if source.rate_limited_until and source.rate_limited_until > now:
        return False
    nd = next_due(source)
    return nd is None or nd <= now


def _store(source, records, run):
    new = updated = failed = 0
    by_kind = {}
    for rec in records:
        by_kind.setdefault(rec.kind, []).append(rec)
    for kind, recs in by_kind.items():
        sink = registry.sink_for(kind)
        if sink is None:
            failed += len(recs)
            run.error = (run.error + f' No store is registered for {kind} records yet.').strip()[:2000]
            continue
        n, u, f = sink(source, recs, run)
        new, updated, failed = new + n, updated + u, failed + f
    return new, updated, failed


def run_source(source, *, trigger='scheduler', user=None, dry_run=False, now=None):
    """Fetch one source. Returns the IntelFetchRun (None for a dry run,
    which stores nothing but returns the FetchResult summary instead)."""
    from events.source_health import classify_exception

    from ..models import IntelFetchRun
    now = now or timezone.now()
    fetcher = registry.fetcher_for(source)
    if fetcher is None:
        raise LookupError(f'no fetcher is registered for source {source.key}')
    if not source.enabled and not dry_run:
        raise PermissionError(f'source {source.key} is disabled')
    before = dict(source.checkpoint or {})
    if dry_run:
        return fetcher.fetch(source, before)
    run = IntelFetchRun.objects.create(source=source, trigger=trigger, started_by=user, started_at=now,
                                       checkpoint_before=before)
    source.last_attempt_at = now
    secrets = http.secrets_of(source)
    try:
        result = fetcher.fetch(source, before)
    except Exception as exc:
        reason, retry_after = classify_exception(exc)
        msg = http.redact(f'{reason}: {exc.args[0] if exc.args else type(exc).__name__}', secrets)
        log.warning('threat intel source %s failed: %s', source.key, msg)
        run.ok = False
        run.error = msg
        run.http_status = getattr(exc, 'status_code', None)
        if reason == 'rate_limited':
            wait = retry_after if retry_after is not None else 15 * 60
            run.rate_limited_until = source.rate_limited_until = now + timedelta(seconds=max(wait, 60))
        run.finished_at = timezone.now()
        run.checkpoint_after = before
        run.save()
        source.consecutive_failures += 1
        source.last_error = msg
        source.save(update_fields=['last_attempt_at', 'consecutive_failures', 'last_error', 'rate_limited_until',
                                   'updated_at'])
        return run
    try:
        return _commit(source, run, result, before, now, secrets)
    except Exception as exc:  # noqa: BLE001 - 119.6: a store failure fails the run; nothing is half-stored
        msg = http.redact(f'store_failed: {exc.args[0] if exc.args else type(exc).__name__}', secrets)
        log.warning('threat intel source %s could not be stored: %s', source.key, msg)
        run.ok, run.error, run.finished_at, run.checkpoint_after = False, msg, timezone.now(), before
        run.records_in = len(result.records)
        run.records_new = run.records_updated = run.records_failed = 0
        run.save()
        source.refresh_from_db(fields=['checkpoint', 'last_success_at', 'consecutive_failures', 'rate_limited_until',
                                       'imported_count', 'updated_count', 'failed_count'])
        source.consecutive_failures += 1
        source.last_error = msg
        source.save(update_fields=['last_attempt_at', 'consecutive_failures', 'last_error', 'updated_at'])
        return run


def _commit(source, run, result, before, now, secrets):
    """Store the records and advance the checkpoint in one transaction."""
    with transaction.atomic():
        new, updated, failed = (0, 0, 0) if result.not_modified else _store(source, result.records, run)
        failed += result.failed
        run.records_in = len(result.records)
        run.records_new, run.records_updated, run.records_failed = new, updated, failed
        run.http_status = result.http_status
        if result.errors:
            run.error = http.redact((run.error + ' ' + '; '.join(result.errors)).strip(), secrets)
        run.rate_limited_until = result.rate_limited_until
        run.checkpoint_after = dict(result.checkpoint or before)
        run.ok = True
        run.finished_at = timezone.now()
        run.save()
        source.checkpoint = run.checkpoint_after
        source.last_success_at = now
        source.consecutive_failures = 0
        source.last_error = ''
        source.rate_limited_until = result.rate_limited_until
        source.imported_count += new
        source.updated_count += updated
        source.failed_count += failed
        source.save(update_fields=['checkpoint', 'last_attempt_at', 'last_success_at', 'consecutive_failures',
                                   'last_error', 'rate_limited_until', 'imported_count', 'updated_count',
                                   'failed_count', 'updated_at'])
    return run


def run_due(kinds=None, now=None, write=None):
    """Every enabled, due source of `kinds` (each isolated: one failure never
    stops the others). Returns counts."""
    from ..models import IntelSource
    now = now or timezone.now()
    qs = IntelSource.objects.filter(enabled=True).order_by('priority', 'pk')
    if kinds:
        qs = qs.filter(kind__in=kinds)
    # 119.7 / 8.17: vendor sources for vendors in customer inventories run first among their peers.
    from . import vendor_priority
    try:
        boosted = vendor_priority.boosted_sources()
    except Exception:   # noqa: BLE001 - the order is a preference; the inventory never blocks the feeds
        log.exception('vendor prioritisation unavailable')
        boosted = {}
    sources = sorted(qs, key=lambda s: (vendor_priority.effective_priority(s, boosted), s.key not in boosted, s.pk))
    out = {'ran': 0, 'skipped': 0, 'failed': 0}
    for source in sources:
        if not due(source, now) or registry.fetcher_for(source) is None:
            out['skipped'] += 1
            continue
        try:
            run = run_source(source, now=now)
        except Exception:   # pragma: no cover - run_source records its own failures
            log.exception('threat intel source %s crashed', source.key)
            out['failed'] += 1
            continue
        out['ran'] += 1
        if run is not None and run.ok is False:
            out['failed'] += 1
    if write is not None:
        write(f'{out["ran"]} source(s) fetched, {out["failed"]} failed, {out["skipped"]} not due or without a '
              f'fetcher.')
    return out
