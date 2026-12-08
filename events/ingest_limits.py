"""Per-connection rate limits for push connectors (roadmap 82.3).

A webhook connection (one security vendor connection, one SIEM endpoint)
may deliver at most ``EventSettings.push_rate_limit_per_minute`` requests per
minute. A delivery over the limit is refused with 429 and ``Retry-After``
before anything is stored, and its replay claim is not taken, so the sender's
retry is accepted later: the data is deferred, not dropped. Senders that do
not retry lose that delivery; the refusal is counted on the connection and
shown on the ingestion page so it is visible.

The counter lives in the database (``IngestRate``), one row per connection,
because the default cache is per worker process. Each delivery costs one
short locked update; the check runs only after the connection's token and
signature were verified, so an unauthenticated flood cannot use up a real
connection's budget.
"""
import logging
from datetime import timedelta

from django.db import DatabaseError, transaction
from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60


def _window_start(now):
    return now.replace(second=0, microsecond=0)


def allow(key, label='', organization=None, now=None):
    """Count one delivery for ``key``. Returns (allowed, retry_after_seconds)."""
    from .models import EventSettings, IngestRate
    limit = EventSettings.get().push_rate_limit_per_minute
    if not limit:
        return True, 0
    now = now or timezone.now()
    start = _window_start(now)
    try:
        with transaction.atomic():
            row = IngestRate.objects.select_for_update().filter(key=key).first()
            if row is None:
                IngestRate.objects.create(key=key, label=label[:200], organization=organization,
                                          window_start=start, window_count=1, accepted_total=1)
                return True, 0
            if row.window_start != start:
                row.window_start, row.window_count = start, 0
            if row.window_count >= limit:
                row.throttled_total = F('throttled_total') + 1
                row.last_throttled_at = now
                row.save(update_fields=['window_start', 'window_count', 'throttled_total', 'last_throttled_at'])
                retry = max(1, int((start + timedelta(seconds=WINDOW_SECONDS) - now).total_seconds()) + 1)
                return False, retry
            row.window_count += 1
            row.accepted_total = F('accepted_total') + 1
            if label and row.label != label[:200]:
                row.label = label[:200]
            row.save(update_fields=['window_start', 'window_count', 'accepted_total', 'label'])
            return True, 0
    except DatabaseError:
        # Never turn a counter problem into lost alerts: let it through.
        logger.warning('events: rate counter for %s unavailable', key, exc_info=True)
        return True, 0


def throttled_response(retry_after):
    resp = JsonResponse({'ok': False, 'error': 'rate limited; retry later'}, status=429)
    resp['Retry-After'] = str(retry_after)
    return resp
