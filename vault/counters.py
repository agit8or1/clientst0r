"""
Worker-safe access counters (roadmap 151.2, WP-03; ARCHITECTURE.md 6.2/6.3).

Counts live in per-actor, per-metric, per-minute rows (vault.VaultAccessCounter)
and per-actor customer touches (vault.VaultCustomerTouch). No row is shared
between actors and nothing takes a global lock:

  increment   UPDATE ... SET count = count + n WHERE key; when no row was
              updated, INSERT; when the INSERT loses a race to another worker
              (IntegrityError on the unique key), UPDATE again. Exact under
              concurrent workers on SQLite (writes serialise on the database
              lock, IMMEDIATE transactions, busy timeout) and MySQL (row
              locks; the retried UPDATE is a current read).
  window_sum  SUM(count) over the buckets of the window (<= window/60 rows).
  customers   INSERT-or-ignore of (actor, customer, minute);
              COUNT(DISTINCT organization_id) over the window.

DoS resistance: every metric is registered with `suspendable`. Only metrics
that measure the actor's OWN actions (their successful disclosures, their own
failed host-proof unlocks and step-ups, their own TOTP use) are suspendable.
Attempts another person can drive (denied requests, unauthenticated
attempts) are counted against the attempting actor or source address and are
never suspendable, so suspendable_count() refuses them and
VaultSuspension.open_for_threshold() can only act on a user's own activity.
Automated use (server-side checks, integration sync, scheduled scans) and
extension autofill metadata have their own non-human metrics.

Counters store no secret and nothing derived from one: an actor id or source
address, a metric name, a minute and a number.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict

from django.db import DEFAULT_DB_ALIAS, IntegrityError, transaction
from django.db.models import F, Sum


@dataclass(frozen=True)
class Metric:
    key: str
    suspendable: bool
    human: bool
    description: str


METRICS: Dict[str, Metric] = {m.key: m for m in (
    Metric('human_disclosure', True, True, "The actor's own successful disclosure of a secret value."),
    Metric('extension_totp', True, False, "The actor's own TOTP code generation through the extension."),
    Metric('hp_unlock_failure', True, True, "The actor's own failed host-proof vault unlock."),
    Metric('stepup_failure', True, True, "The actor's own failed step-up (MFA / security key)."),
    Metric('denied_attempt', False, True,
           'A refused vault request, counted against whoever made it (never the owner of the target).'),
    Metric('unauthenticated_attempt', False, False, 'A refused request without a signed-in actor (by source).'),
    Metric('automated_use', False, False,
           'Server-side use of a secret (breach check, integration sync, scheduled scan).'),
    Metric('extension_autofill', False, False, 'Extension autofill metadata lookups.'),
    Metric('bulk_export_attempt', False, True, 'A bulk export attempt by the actor.'),
    Metric('copy_event', False, True,
           "A secret copied from a vault page, reported by the actor's own browser (alert only: a client "
           'report never suspends).'),
)}


def register_metric(key, *, suspendable, human, description):
    """Add a metric (for later packages). Registering an existing key with a
    different definition is refused, so a metric cannot become suspendable
    behind the registry's back."""
    metric = Metric(key, bool(suspendable), bool(human), description)
    existing = METRICS.get(key)
    if existing is not None and existing != metric:
        raise ValueError(f'metric {key!r} is already registered differently')
    METRICS[key] = metric
    return metric


def _check_metric(metric):
    if metric not in METRICS:
        raise ValueError(f'unknown vault counter metric {metric!r}')


def bucket_for(at=None) -> int:
    """Minutes since the Unix epoch (UTC) for `at` (a datetime or epoch
    seconds; default now)."""
    if at is None:
        seconds = time.time()
    elif hasattr(at, 'timestamp'):
        seconds = at.timestamp()
    else:
        seconds = float(at)
    return int(seconds // 60)


def _window_start(window_seconds, now=None) -> int:
    minutes = max(1, int(math.ceil(int(window_seconds) / 60)))
    return bucket_for(now) - minutes + 1


def _key(actor_id, source):
    actor_id = int(getattr(actor_id, 'pk', actor_id) or 0)
    source = (source or '')[:64]
    if not actor_id and not source:
        raise ValueError('a counter needs an actor id or a source')
    if actor_id and source:
        # One key kind per row: a signed-in actor's counters never mix with
        # a source address's (so nobody else's attempts land on the actor).
        raise ValueError('give an actor id or a source, not both')
    return actor_id, source


def increment(metric, *, actor_id=0, source='', amount=1, at=None, using=None) -> None:
    """Add `amount` to the actor's (or source's) bucket for `metric`."""
    from .models_security import VaultAccessCounter
    _check_metric(metric)
    actor_id, source = _key(actor_id, source)
    amount = int(amount)
    if amount <= 0:
        return
    alias = using or DEFAULT_DB_ALIAS
    bucket = bucket_for(at)
    manager = VaultAccessCounter.objects.db_manager(alias)
    key = dict(actor_id=actor_id, source=source, metric=metric, bucket=bucket)
    if manager.filter(**key).update(count=F('count') + amount):
        return
    try:
        with transaction.atomic(using=alias):
            manager.create(count=amount, **key)
        return
    except IntegrityError:
        pass  # another worker inserted the bucket first
    if not manager.filter(**key).update(count=F('count') + amount):  # pragma: no cover - row vanished
        raise RuntimeError('vault counter bucket disappeared during increment')


def window_sum(metric, *, actor_id=0, source='', window_seconds, now=None, using=None) -> int:
    from .models_security import VaultAccessCounter
    _check_metric(metric)
    actor_id, source = _key(actor_id, source)
    total = (VaultAccessCounter.objects.using(using or DEFAULT_DB_ALIAS)
             .filter(actor_id=actor_id, source=source, metric=metric,
                     bucket__gte=_window_start(window_seconds, now), bucket__lte=bucket_for(now))
             .aggregate(total=Sum('count'))['total'])
    return int(total or 0)


def suspendable_count(user, metric, window_seconds, *, now=None, using=None) -> int:
    """The user's OWN count of a suspendable metric in the window. Refuses a
    metric another person could drive (ValueError)."""
    _check_metric(metric)
    if not METRICS[metric].suspendable:
        raise ValueError(f'metric {metric!r} can be driven by other people and never suspends anyone')
    user_id = int(getattr(user, 'pk', user) or 0)
    if not user_id:
        raise ValueError('a suspension needs a signed-in user')
    return window_sum(metric, actor_id=user_id, window_seconds=window_seconds, now=now, using=using)


def touch_customer(actor_id, organization_id, *, at=None, using=None) -> None:
    """Record that the actor disclosed something from this customer in this
    minute (INSERT-or-ignore; concurrent duplicates are dropped)."""
    from .models_security import VaultCustomerTouch
    actor_id = int(getattr(actor_id, 'pk', actor_id) or 0)
    organization_id = int(getattr(organization_id, 'pk', organization_id) or 0)
    if not actor_id or not organization_id:
        return
    VaultCustomerTouch.objects.using(using or DEFAULT_DB_ALIAS).bulk_create(
        [VaultCustomerTouch(actor_id=actor_id, organization_id=organization_id, bucket=bucket_for(at))],
        ignore_conflicts=True)


def distinct_customers(actor_id, window_seconds, *, now=None, using=None) -> int:
    from .models_security import VaultCustomerTouch
    actor_id = int(getattr(actor_id, 'pk', actor_id) or 0)
    return (VaultCustomerTouch.objects.using(using or DEFAULT_DB_ALIAS)
            .filter(actor_id=actor_id, bucket__gte=_window_start(window_seconds, now),
                    bucket__lte=bucket_for(now))
            .values('organization_id').distinct().count())


def prune(older_than_seconds=86400, *, now=None, using=None):
    """Delete counter buckets and customer touches older than the cut-off.
    Returns (counters_deleted, touches_deleted)."""
    from .models_security import VaultAccessCounter, VaultCustomerTouch
    alias = using or DEFAULT_DB_ALIAS
    cutoff = bucket_for(now) - int(math.ceil(int(older_than_seconds) / 60))
    counters, _ = VaultAccessCounter.objects.using(alias).filter(bucket__lt=cutoff).delete()
    touches, _ = VaultCustomerTouch.objects.using(alias).filter(bucket__lt=cutoff).delete()
    return counters, touches
