"""Durable outbound webhook delivery for vault events (roadmap 51.98).

Other webhook events are queued in memory after commit
(`core.webhook_events`), which is fine for an asset rename but loses a vault
event when the process restarts between the commit and the delivery. Vault
events — `password.*` and `vault.*` — go through a stored outbox instead:

* `enqueue()` writes one `WebhookOutbox` row per subscribed webhook inside the
  caller's transaction (a savepoint, so a failure here never breaks the
  change). The rows commit or roll back with the change itself.
* After commit the rows are tried once straight away (on the background
  worker, or inline with `WEBHOOK_DELIVERY_ASYNC = False`).
* The scheduler (`webhook_outbox` task, every minute: `manage.py
  webhook_outbox`) delivers every row that is due. A failed attempt is retried
  with exponential backoff; after `MAX_ATTEMPTS` the row is `dead` and kept for
  the administrator (Webhooks → delivery log shows each attempt).
* A row is claimed with a short lease before it is sent, so two workers never
  send it at the same time, and a worker that dies mid-send releases it when
  the lease runs out.
* Idempotency: every attempt of a row carries the same `event_id` (body and
  `X-Webhook-Event-Id` header) and the event's original timestamp, so a
  receiver that saw the first attempt can drop a retry.

Payloads are the same metadata-only dictionaries the events always carried
(`core.webhook_events.password_data`): never a secret value.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from django.conf import settings as django_settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

logger = logging.getLogger('core')

DURABLE_PREFIXES = ('password.', 'vault.')
LEASE = timedelta(minutes=5)
# Delay before attempt n+1 after n failed attempts: 1 min ... 24 h (about two days in all).
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15), timedelta(hours=1),
           timedelta(hours=3), timedelta(hours=6), timedelta(hours=12), timedelta(hours=24))
MAX_ATTEMPTS = len(BACKOFF) + 1
KEEP_DELIVERED = timedelta(days=30)
KEEP_DEAD = timedelta(days=90)
OUTBOX_JOB = '__webhook_outbox__'


def is_durable(event: str) -> bool:
    return event.startswith(DURABLE_PREFIXES)


def backoff(attempts: int) -> timedelta:
    return BACKOFF[min(max(attempts, 1), len(BACKOFF)) - 1]


def enqueue(event: str, org_id, data: dict) -> list:
    """Store `event` for each subscribed webhook of the organization, in the
    current transaction. Returns the row ids (empty when nobody subscribes).
    Never raises."""
    from core.models import WebhookOutbox
    from core.webhook_events import _subscribed_hook_ids
    try:
        with transaction.atomic():
            hook_ids = _subscribed_hook_ids(event, org_id)
            if not hook_ids:
                return []
            now = timezone.now()
            ids = [WebhookOutbox.objects.create(webhook_id=pk, event_type=event, data=dict(data),
                                                next_attempt_at=now).pk for pk in hook_ids]
    except Exception:
        logger.exception('Could not store webhook event %s', event)
        return []
    transaction.on_commit(lambda: _kick(ids))
    return ids


def _kick(ids):
    """First attempt right after commit; the scheduler covers anything this misses."""
    if not ids:
        return
    if not getattr(django_settings, 'WEBHOOK_DELIVERY_ASYNC', True):
        deliver_ids(ids)
        return
    from core import webhook_events
    webhook_events.queue_job((OUTBOX_JOB, list(ids), None))


def _claim(row_id, now) -> bool:
    from core.models import WebhookOutbox
    return WebhookOutbox.objects.filter(
        Q(claimed_until__isnull=True) | Q(claimed_until__lt=now),
        pk=row_id, status=WebhookOutbox.STATUS_PENDING, next_attempt_at__lte=now,
    ).update(claimed_until=now + LEASE, attempts=F('attempts') + 1) == 1


def deliver_one(row_id) -> str:
    """Attempt one due row. Returns its status afterwards ('' when it was not
    due or another worker holds it)."""
    from core.models import SystemSetting, WebhookDelivery, WebhookOutbox
    from core.webhook_sender import deliver_webhook
    now = timezone.now()
    if not _claim(row_id, now):
        return ''
    row = WebhookOutbox.objects.select_related('webhook', 'webhook__organization').get(pk=row_id)
    hook = row.webhook
    if not hook.is_active or not SystemSetting.get_settings().webhooks_enabled or row.event_type not in (
            hook.events or []):
        WebhookOutbox.objects.filter(pk=row.pk).update(status=WebhookOutbox.STATUS_CANCELLED, claimed_until=None,
                                                       last_error='Webhook switched off or unsubscribed.')
        return WebhookOutbox.STATUS_CANCELLED
    try:
        ok = deliver_webhook(hook, row.event_type, row.data, event_id=row.event_id,
                             timestamp=int(row.created_at.timestamp()))
    except Exception as exc:  # deliver_webhook records its own failures; this is a bug guard
        logger.exception('Webhook outbox row %s raised', row.pk)
        ok, error = False, f'Unexpected error ({type(exc).__name__})'
    else:
        error = ''
    done = timezone.now()
    if ok:
        WebhookOutbox.objects.filter(pk=row.pk).update(status=WebhookOutbox.STATUS_DELIVERED, delivered_at=done,
                                                       claimed_until=None, last_error='')
        return WebhookOutbox.STATUS_DELIVERED
    if not error:
        last = (WebhookDelivery.objects.filter(webhook=hook, event_type=row.event_type)
                .order_by('-delivered_at', '-pk').values_list('error_message', flat=True).first())
        error = (last or 'Delivery failed.')
    attempts = row.attempts
    if attempts >= MAX_ATTEMPTS:
        WebhookOutbox.objects.filter(pk=row.pk).update(status=WebhookOutbox.STATUS_DEAD, claimed_until=None,
                                                       last_error=error[:500])
        logger.warning('Webhook %s gave up on %s after %s attempts', hook.pk, row.event_type, attempts)
        return WebhookOutbox.STATUS_DEAD
    WebhookOutbox.objects.filter(pk=row.pk).update(next_attempt_at=done + backoff(attempts), claimed_until=None,
                                                   last_error=error[:500])
    return WebhookOutbox.STATUS_PENDING


def deliver_ids(ids) -> dict:
    out = {}
    for pk in ids:
        try:
            out[pk] = deliver_one(pk)
        except Exception:
            logger.exception('Webhook outbox row %s failed', pk)
    return out


def tick(limit=200, budget_seconds=40) -> dict:
    """Deliver due rows (oldest first) within a time budget, then prune."""
    from core.models import WebhookOutbox
    now = timezone.now()
    started = time.monotonic()
    due = list(WebhookOutbox.objects.filter(
        Q(claimed_until__isnull=True) | Q(claimed_until__lt=now),
        status=WebhookOutbox.STATUS_PENDING, next_attempt_at__lte=now,
    ).order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit])
    counts = {'due': len(due), 'delivered': 0, 'retrying': 0, 'dead': 0, 'cancelled': 0}
    for pk in due:
        if time.monotonic() - started > budget_seconds:
            break
        status = deliver_ids([pk]).get(pk)
        key = {'delivered': 'delivered', 'pending': 'retrying', 'dead': 'dead', 'cancelled': 'cancelled'}.get(status)
        if key:
            counts[key] += 1
    counts['pruned'] = prune(now)
    return counts


def prune(now=None) -> int:
    from core.models import WebhookOutbox
    now = now or timezone.now()
    n, _ = WebhookOutbox.objects.filter(
        Q(status__in=[WebhookOutbox.STATUS_DELIVERED, WebhookOutbox.STATUS_CANCELLED],
          created_at__lt=now - KEEP_DELIVERED)
        | Q(status=WebhookOutbox.STATUS_DEAD, created_at__lt=now - KEEP_DEAD)).delete()
    return n
