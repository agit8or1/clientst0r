"""119.29 Cached threat intelligence dashboard results.

The overview's aggregates (KPIs, severity and status distributions, actively
exploited threats, top products) are cached per viewer scope: the key holds
the exact set of customers the viewer may see (None = every customer), so a
cached result is never shown to someone with a narrower scope.

Bounded: results live at most `intel_dashboard_cache_seconds` (module
settings, default 300, 0 = no cache, at most 3600).

Invalidated on ingest: the key also holds the generation (a random token) of
the single IntelDataStamp row, which `bump()` replaces after every intelligence task run
(jobs.run_ti_task: feeds, news, inventory, correlation, reconciliation,
connectors, alerts, briefings, retention) and after each customer
correlation that changed matches (ti_impact). The Django cache is per worker
process; the generation lives in the database, so every worker drops its
copy at once.

    generation() -> int                              one primary-key read (the row is created once)
    bump(reason='')                                  one UPDATE
    cached(name, org_ids, compute, *parts)           compute() or the cached value
"""
from __future__ import annotations

import hashlib
import logging
import secrets

from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

PREFIX = 'ti-dash'
MAX_TTL = 3600


def ttl():
    try:
        from . import access
        return max(0, min(int(access.module_settings().intel_dashboard_cache_seconds or 0), MAX_TTL))
    except Exception:  # noqa: BLE001 - no setting, no cache
        return 0


def _token():
    # A random generation (not a counter): a row created again (a restored database, a fresh install) never
    # reuses the key of results cached before it.
    return secrets.randbits(62)


def generation():
    from .models import IntelDataStamp
    row = IntelDataStamp.objects.filter(pk=1).values_list('generation', flat=True).first()
    if row is None:
        row = IntelDataStamp.objects.get_or_create(pk=1, defaults={'generation': _token(),
                                                                   'bumped_at': timezone.now()})[0].generation
    return row


def bump(reason=''):
    """Drop every cached dashboard result (all worker processes)."""
    from .models import IntelDataStamp
    try:
        now = timezone.now()
        token = _token()
        n = IntelDataStamp.objects.filter(pk=1).update(generation=token, bumped_at=now, reason=str(reason)[:60])
        if not n:
            IntelDataStamp.objects.get_or_create(pk=1, defaults={'generation': token, 'bumped_at': now,
                                                                 'reason': str(reason)[:60]})
    except Exception:  # noqa: BLE001 - invalidation never breaks an ingest; the TTL still bounds staleness
        logger.exception('threat intelligence cache invalidation failed')


def scope_key(org_ids):
    if org_ids is None:
        return 'all'
    ids = ','.join(str(i) for i in sorted(org_ids))
    return hashlib.sha256(ids.encode()).hexdigest()[:24] + f'-{len(org_ids)}'


def cached(name, org_ids, compute, *parts):
    """compute() once per (name, viewer scope, parts, data generation) within the TTL."""
    seconds = ttl()
    if not seconds:
        return compute()
    key = ':'.join([PREFIX, str(generation()), name, scope_key(org_ids)] + [str(p) for p in parts])
    hit = cache.get(key)
    if hit is not None:
        return hit
    value = compute()
    try:
        cache.set(key, value, seconds)
    except Exception:  # noqa: BLE001 - an unpicklable value is simply not cached
        logger.debug('threat intelligence dashboard value %s not cached', name)
    return value
