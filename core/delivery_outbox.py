"""Durable background deliveries other than webhooks (roadmap 59.19).

Browser (web) push, mobile (Expo) push and vault security incident
notifications used to run in threads or in-memory queues of the web process
and were lost when that process or its host stopped between the change and
the send. They now follow the design of the webhook outbox (51.98,
`core.webhook_outbox`), with one table for every kind (`DeliveryOutbox`,
`kind` + `payload`) instead of one table per feature:

* `enqueue()` writes the row inside the caller's transaction (a savepoint, so
  a failure here never breaks the change). It commits or rolls back with the
  change itself; `transaction.on_commit` is used only for the immediate
  attempt, never as the record.
* Immediate attempt: after commit the row is handed to the background worker
  of `core.webhook_events` (inline when `DELIVERY_OUTBOX_ASYNC` is False).
  Pushes and security notifications are expected within seconds, so waiting
  for the next scheduler minute is not good enough on its own.
* Fallback: the scheduler (`delivery_outbox` task, every minute: `manage.py
  delivery_outbox`) delivers every row that is due.
* A row is claimed with a lease by a conditional UPDATE (works on SQLite,
  MariaDB and PostgreSQL alike) before it is sent, so the immediate attempt
  and the scheduler, or two scheduler hosts, never send it twice; a worker
  that dies mid-send releases it when the lease runs out.
* Failures retry with the webhook outbox's backoff (1 minute to 24 hours) and
  stop after `MAX_ATTEMPTS` (`dead`, kept 90 days, shown as a system warning
  and in Django admin). A row whose `expires_at` passed is `dead` instead of
  being sent late (a push has a 24-hour time to live).
* Idempotency: `event_id` is stable across attempts. Web push sends it as the
  `Topic` header (the push service replaces an undelivered message with the
  same topic), mobile push as `data.delivery_id`. Multi-step deliveries (vault
  incidents) record finished steps in `progress` so a retry does not repeat
  them.

Handlers live with their feature (`KINDS`) and are called with the claimed
row. They return normally on success and raise `Retry`, `GiveUp`, `Cancel` or
`Hold` otherwise; any other exception counts as a retryable failure.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from importlib import import_module

from django.conf import settings as django_settings
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import F, Q
from django.utils import timezone

from core.webhook_outbox import KEEP_DEAD, KEEP_DELIVERED, LEASE, MAX_ATTEMPTS, backoff

logger = logging.getLogger('core')

DELIVERY_JOB = '__delivery_outbox__'

# kind -> 'module.function' handler (imported lazily: core must not import apps at load).
KINDS = {
    'webpush': 'psa.webpush.deliver_outbox_row',
    'expo_push': 'api_mobile.push.deliver_outbox_row',
    'vault_incident': 'vault.notify.deliver_outbox_row',
    'operator_email': 'core.operator_alerts.deliver_outbox_row',
    'package_scan': 'core.operator_alerts.run_package_scan',
    # 158: alerts of Cryptographic Security, one message per person.
    'crypto_alerts': 'crypto_security.alerts.deliver_outbox_row',
    'crypto_report': 'crypto_security.distribution.deliver_outbox_row',
    # 103.5: quote expiry reminders to the customer (psa.quote_lifecycle).
    'quote_reminder': 'psa.quote_lifecycle.deliver_reminder_row',
    # 91.11: the workflow step "E-mail a technician".
    'workflow_email': 'psa.workflow_mail.deliver_outbox_row',
}
# Settings that switch the immediate attempt to inline per kind (tests); the
# generic switch is DELIVERY_OUTBOX_ASYNC, then WEBHOOK_DELIVERY_ASYNC.
ASYNC_SETTING = {'vault_incident': 'VAULT_NOTIFY_ASYNC'}


class Retry(Exception):
    """Temporary failure: try again after the backoff."""


class GiveUp(Exception):
    """Permanent failure: the row is dead now (the receiver refused it)."""


class Cancel(Exception):
    """Nothing to deliver any more (target removed or switched off)."""


class Hold(Exception):
    """Not now, by a decision of ours (an emergency stop). The row waits
    HOLD_FOR and is asked again, as often as needed: a hold is no failure, so
    it uses up no attempt."""


HOLD_FOR = timedelta(minutes=5)


def enqueue(kind, payload, *, using=None, expires_in=None, kick=True):
    """Store one delivery in the current transaction and return its id (None
    on failure). Never raises."""
    return (enqueue_many(kind, [payload], using=using, expires_in=expires_in, kick=kick) or [None])[0]


def enqueue_many(kind, payloads, *, using=None, expires_in=None, kick=True) -> list:
    from core.models import DeliveryOutbox
    if kind not in KINDS:
        raise ValueError(f'Unknown delivery kind {kind!r}')
    alias = using or DEFAULT_DB_ALIAS
    now = timezone.now()
    expires = now + expires_in if expires_in else None
    try:
        with transaction.atomic(using=alias):
            ids = [DeliveryOutbox.objects.using(alias).create(
                kind=kind, payload=dict(p), next_attempt_at=now, expires_at=expires).pk for p in payloads]
    except Exception:
        logger.exception('Could not store a %s delivery', kind)
        return []
    if ids and kick:
        transaction.on_commit(lambda: _kick(kind, ids, alias), using=alias)
    return ids


def _async(kind) -> bool:
    default = getattr(django_settings, 'DELIVERY_OUTBOX_ASYNC',
                      getattr(django_settings, 'WEBHOOK_DELIVERY_ASYNC', True))
    name = ASYNC_SETTING.get(kind)
    return bool(getattr(django_settings, name, default) if name else default)


def _kick(kind, ids, alias=DEFAULT_DB_ALIAS):
    """Immediate attempt after commit; the scheduler covers anything it misses."""
    if not _async(kind):
        deliver_ids(ids, using=alias)
        return
    from core import webhook_events
    webhook_events.queue_job((DELIVERY_JOB, list(ids), alias))


def _claim(row_id, now, using=DEFAULT_DB_ALIAS) -> bool:
    from core.models import DeliveryOutbox
    return DeliveryOutbox.objects.using(using).filter(
        Q(claimed_until__isnull=True) | Q(claimed_until__lt=now),
        pk=row_id, status=DeliveryOutbox.STATUS_PENDING, next_attempt_at__lte=now,
    ).update(claimed_until=now + LEASE, attempts=F('attempts') + 1) == 1


def handler_for(kind):
    path = KINDS[kind]
    module, _, name = path.rpartition('.')
    return getattr(import_module(module), name)


def _finish(row, status, error='', **extra):
    from core.models import DeliveryOutbox
    DeliveryOutbox.objects.using(row._state.db).filter(pk=row.pk).update(
        status=status, claimed_until=None, last_error=(error or '')[:500], **extra)
    return status


def deliver_one(row_id, using=None) -> str:
    """Attempt one due row. Returns its status afterwards ('' when it was not
    due or another worker holds it)."""
    from core.models import DeliveryOutbox
    alias = using or DEFAULT_DB_ALIAS
    now = timezone.now()
    if not _claim(row_id, now, alias):
        return ''
    row = DeliveryOutbox.objects.using(alias).get(pk=row_id)
    if row.expires_at and row.expires_at <= now:
        return _finish(row, DeliveryOutbox.STATUS_DEAD, 'Expired before it could be delivered.')
    try:
        handler_for(row.kind)(row)
    except Cancel as exc:
        return _finish(row, DeliveryOutbox.STATUS_CANCELLED, str(exc) or 'Target removed.')
    except GiveUp as exc:
        logger.warning('%s delivery %s refused: %s', row.kind, row.pk, exc)
        return _finish(row, DeliveryOutbox.STATUS_DEAD, str(exc) or 'Refused by the receiver.')
    except Hold as exc:
        return _finish(row, DeliveryOutbox.STATUS_PENDING, str(exc) or 'On hold.', attempts=max(row.attempts - 1, 0),
                       next_attempt_at=timezone.now() + HOLD_FOR)
    except Retry as exc:
        return _retry_or_die(row, str(exc) or 'Delivery failed.')
    except Exception as exc:  # a handler bug or the database: retry, never raise into the caller
        logger.exception('%s delivery %s raised', row.kind, row.pk)
        return _retry_or_die(row, f'Unexpected error ({type(exc).__name__})')
    return _finish(row, DeliveryOutbox.STATUS_DELIVERED, delivered_at=timezone.now())


def _retry_or_die(row, error) -> str:
    from core.models import DeliveryOutbox
    if row.attempts >= MAX_ATTEMPTS:
        logger.warning('%s delivery %s gave up after %s attempts', row.kind, row.pk, row.attempts)
        return _finish(row, DeliveryOutbox.STATUS_DEAD, error)
    return _finish(row, DeliveryOutbox.STATUS_PENDING, error, next_attempt_at=timezone.now() + backoff(row.attempts))


def save_progress(row, step, value=True):
    """Record that `step` of a multi-step delivery is done (in the caller's
    transaction, so a step and its mark commit together)."""
    from core.models import DeliveryOutbox
    row.progress = dict(row.progress or {}, **{step: value})
    DeliveryOutbox.objects.using(row._state.db).filter(pk=row.pk).update(progress=row.progress)


def deliver_ids(ids, using=None) -> dict:
    out = {}
    for pk in ids:
        try:
            out[pk] = deliver_one(pk, using=using)
        except Exception:
            logger.exception('Delivery outbox row %s failed', pk)
    return out


STATUS_COUNT_KEY = {'delivered': 'delivered', 'pending': 'retrying', 'dead': 'dead', 'cancelled': 'cancelled'}


def tick(limit=200, budget_seconds=40) -> dict:
    """Deliver due rows (oldest first) within a time budget, then prune."""
    from core.models import DeliveryOutbox
    now = timezone.now()
    started = time.monotonic()
    due = list(DeliveryOutbox.objects.filter(
        Q(claimed_until__isnull=True) | Q(claimed_until__lt=now),
        status=DeliveryOutbox.STATUS_PENDING, next_attempt_at__lte=now,
    ).order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit])
    counts = {'due': len(due), 'delivered': 0, 'retrying': 0, 'dead': 0, 'cancelled': 0}
    for pk in due:
        if time.monotonic() - started > budget_seconds:
            break
        key = STATUS_COUNT_KEY.get(deliver_ids([pk]).get(pk))
        if key:
            counts[key] += 1
    counts['pruned'] = prune(now)
    return counts


def prune(now=None) -> int:
    from core.models import DeliveryOutbox
    now = now or timezone.now()
    n, _ = DeliveryOutbox.objects.filter(
        Q(status__in=[DeliveryOutbox.STATUS_DELIVERED, DeliveryOutbox.STATUS_CANCELLED],
          created_at__lt=now - KEEP_DELIVERED)
        | Q(status=DeliveryOutbox.STATUS_DEAD, created_at__lt=now - KEEP_DEAD)).delete()
    return n


DEAD_WARNING_WINDOW = timedelta(days=7)


def system_warnings():
    """One warning while deliveries (webhooks included) gave up in the last
    seven days, linking to the Django admin lists."""
    from django.urls import reverse
    from core.models import DeliveryOutbox, WebhookOutbox
    since = timezone.now() - DEAD_WARNING_WINDOW
    dead_hooks = WebhookOutbox.objects.filter(status=WebhookOutbox.STATUS_DEAD, created_at__gte=since).count()
    dead_other = DeliveryOutbox.objects.filter(status=DeliveryOutbox.STATUS_DEAD, created_at__gte=since).count()
    if not (dead_hooks or dead_other):
        return []
    url = reverse('admin:core_deliveryoutbox_changelist') + '?status__exact=dead'
    if dead_hooks and not dead_other:
        url = reverse('admin:core_webhookoutbox_changelist') + '?status__exact=dead'
    return [{
        'id': f'delivery_outbox_dead:{dead_hooks}:{dead_other}',
        'severity': 'medium',
        'category': 'delivery_outbox',
        'title': 'Background deliveries gave up after retries',
        'detail': f'In the last 7 days: {dead_hooks} webhook event(s) and {dead_other} other notification(s) or '
                  f'background job(s) could not be delivered.',
        'action_url': url,
        'action_label': 'Delivery outbox',
        'source_date': None,
    }]
