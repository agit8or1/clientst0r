"""Per-key concurrency limits (roadmap 81.4).

A key with ``max_concurrent_requests`` set may have at most that many
requests in flight at once, across every application worker. The default
cache is per process (locmem), so a cache counter could not see the other
workers; the count lives in the database instead, as one ``APIKeyLease`` row
per in-flight request.

Trade-offs, chosen on purpose:

* Cost: a limited key costs one insert when the request starts and one delete
  when it ends. On SQLite every write takes the database write lock briefly,
  so the limit is meant for integration keys that need it, not for every
  key; keys without a limit never touch the table.
* Crashed workers: a worker killed mid-request cannot delete its row. Every
  lease therefore expires after ``LEASE_SECONDS`` (longer than the server's
  request timeout of 300 seconds); expired rows are ignored when counting and
  removed on the next acquire for that key. Until then a crashed request
  still counts against the key, which errs on the refusing side.
* Atomicity: the count and insert run in one transaction. On SQLite every
  transaction starts as BEGIN IMMEDIATE (config/settings.py), so acquirers
  queue on the write lock; on other databases the key row is locked with
  SELECT ... FOR UPDATE first. Either way two workers cannot both take the
  last slot.
"""
import logging
from datetime import timedelta

from django.db import DatabaseError, transaction
from django.utils import timezone

logger = logging.getLogger('api_access')

LEASE_SECONDS = 330          # > the 300-second request timeout
RETRY_AFTER_SECONDS = 2      # a refused caller should retry soon
MAX_CONCURRENT = 1000        # upper bound accepted in the key form

REQUEST_ATTR = '_api_key_lease_id'


def acquire(api_key):
    """Take a slot for ``api_key``. Returns the lease id, None when the key
    has no limit, or raises ``LimitReached`` when every slot is taken."""
    limit = getattr(api_key, 'max_concurrent_requests', None)
    if not limit:
        return None
    from api.models import APIKey, APIKeyLease
    now = timezone.now()
    with transaction.atomic():
        # Serialise acquirers for this key (a no-op on SQLite, where the
        # transaction already holds the write lock).
        APIKey.objects.select_for_update().filter(pk=api_key.pk).values_list('pk', flat=True).first()
        APIKeyLease.objects.filter(api_key_id=api_key.pk, expires_at__lte=now).delete()
        in_flight = APIKeyLease.objects.filter(api_key_id=api_key.pk, expires_at__gt=now).count()
        if in_flight >= limit:
            raise LimitReached(limit)
        lease = APIKeyLease.objects.create(api_key_id=api_key.pk, acquired_at=now,
                                           expires_at=now + timedelta(seconds=LEASE_SECONDS))
    return lease.pk


def release(lease_id):
    if not lease_id:
        return
    from api.models import APIKeyLease
    try:
        APIKeyLease.objects.filter(pk=lease_id).delete()
    except DatabaseError:
        # The row expires on its own after LEASE_SECONDS.
        logger.warning('could not release API key lease %s', lease_id, exc_info=True)


class LimitReached(Exception):
    def __init__(self, limit):
        super().__init__(f'over {limit} concurrent requests')
        self.limit = limit


def attach(request, lease_id):
    """Remember the lease on the Django request so the middleware frees it."""
    django_request = getattr(request, '_request', request)
    setattr(django_request, REQUEST_ATTR, lease_id)


class ApiKeyConcurrencyMiddleware:
    """Frees the request's lease when the response is produced or the view
    raised, and adds the legacy-key warning headers (51.92).
    Must sit outside every view (anywhere in MIDDLEWARE works)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            response = self.get_response(request)
            # Calls with an unrestricted key during the retirement warning
            # period carry Warning / Deprecation / Sunset headers (51.92).
            from api.legacy_keys import add_headers
            return add_headers(request, response)
        finally:
            lease_id = getattr(request, REQUEST_ATTR, None)
            if lease_id:
                setattr(request, REQUEST_ATTR, None)
                release(lease_id)
