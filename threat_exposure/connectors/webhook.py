"""119.21 Signed inbound webhook connectors (spec 5 "authenticated webhooks",
25 "secure webhook authentication" and "replay protection"; the webhook part
of roadmap 84.2).

A webhook connector (`ConnectorDefinition.kind == 'webhook'`) receives JSON
deliveries at `/threat-exposure/intel/connectors/hooks/<token>/`. It builds on
the shared receiver checks of `api_access.webhook_guard` and the per-connection
rate limit of `events.ingest_limits` (no new replay or rate code):

1. POST only; 404 while the module, "Threat intelligence" or "Integration
   adapters" is off, or the connector is disabled, unknown or not a webhook
   (an off receiver is indistinguishable from a missing one). The URL token
   is random (256 bits) and stored only as its SHA-256.
2. Size cap (`max_body_kb`, at most 5 MB) checked against the declared length
   before the body is read and against the bytes read (413).
3. Timestamp: `X-Cst0r-Timestamp` (Unix seconds, within 300 s); required by
   default (`require_timestamp`), so a captured request cannot be replayed.
4. Signature: HMAC-SHA256 with the connector's own secret (encrypted at rest,
   shown once) over `"<timestamp>." + body` (or the body alone when the
   timestamp is optional and absent), hex in `X-Cst0r-Signature` (`sha256=`
   prefix accepted), compared in constant time (`hmac.compare_digest`).
   A missing or wrong signature is 401 and counted on the connector.
5. Rate limit after authentication (`ingest_limits.allow`, 429 with
   Retry-After), so an unauthenticated flood cannot use up the budget.
6. Replay: `webhook_guard.claim` over the signed material; an identical
   delivery inside the window is acknowledged (2xx) and not processed.
   The claim is released when processing fails, so the sender's retry works.
7. The records (JSON path `records_path`, at most `max_records`) go through
   `schedule.deliver` as an incremental update (a delivery never retires
   facts it does not mention).

Audit trail: every accepted delivery is an `ImportRun` (kind webhook) with the
body's SHA-256, its size, the counts and a redacted error; refusals are
counted on the connector (`webhook_refused_total`, `webhook_last_refusal`:
time and reason). The payload is never logged or stored in full: log lines
carry the connector key, size and counts only, and row errors keep a short
redacted excerpt of one field.

API
  issue_credentials(connector) -> (token, secret)   new URL token and signing secret (shown once)
  token_hash(token) -> str
  sign(secret, body, ts=None) -> str                 what a sender puts in X-Cst0r-Signature
  verify(secret, body, signature, ts=None) -> bool
  clean_webhook_options(options) -> dict
  handle(request, token) -> HttpResponse
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets

from django.db.models import F
from django.http import Http404, JsonResponse
from django.utils import timezone

log = logging.getLogger(__name__)

SIGNATURE_HEADER = 'X-Cst0r-Signature'
TIMESTAMP_HEADER = 'X-Cst0r-Timestamp'
SWITCH = 'integration_adapters_enabled'
WEBHOOK_DEFAULTS = {'require_timestamp': True, 'max_body_kb': 1024, 'records_path': '', 'max_records': 1000}
MAX_BODY_KB = 5 * 1024
MAX_RECORDS = 5000


def token_hash(token: str) -> str:
    # Keyed like every other issued-token hash (vault.secret_fields.hash_token),
    # registered in HASHED_SECRET_FIELDS for the secret-storage check.
    from vault.secret_fields import hash_token
    return hash_token(token, 'ti-webhook-receiver')


def issue_credentials(connector):
    """A new receiver token and signing secret. The token is stored only as
    its hash, the secret encrypted; both are returned once for display."""
    token = secrets.token_urlsafe(32)
    secret = secrets.token_urlsafe(32)
    connector.webhook_token_hash = token_hash(token)
    connector.webhook_secret = secret
    connector.save(update_fields=['webhook_token_hash', 'webhook_secret', 'updated_at'])
    return token, secret


def _material(body: bytes, ts):
    from api_access import webhook_guard as G
    return G.signed_material(ts, body)


def sign(secret: str, body: bytes, ts=None) -> str:
    return hmac.new((secret or '').encode('utf-8'), _material(body, ts), hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, signature: str, ts=None) -> bool:
    """Constant-time comparison of the expected HMAC-SHA256 with the header."""
    if not secret or not signature:
        return False
    sig = signature.strip().lower()
    if sig.startswith('sha256='):
        sig = sig[len('sha256='):]
    return hmac.compare_digest(sign(secret, body, ts).encode('ascii'), sig.encode('ascii', 'replace'))


def clean_webhook_options(options):
    from .rest import validate_path
    raw = dict(options or {})
    out = dict(WEBHOOK_DEFAULTS)
    for key in WEBHOOK_DEFAULTS:
        if key in raw and raw[key] not in (None, ''):
            out[key] = raw[key]
    out['require_timestamp'] = out['require_timestamp'] not in (False, 'false', '0', 0, 'off')
    for key, hi in (('max_body_kb', MAX_BODY_KB), ('max_records', MAX_RECORDS)):
        try:
            out[key] = int(out[key])
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number.') from None
        if not 1 <= out[key] <= hi:
            raise ValueError(f'{key} must be between 1 and {hi}.')
    out['records_path'] = validate_path(str(out['records_path']))
    return out


def _refuse(connector, status, reason):
    """Count a refused delivery on the connector (time and reason only)."""
    from ..models import ConnectorDefinition
    now = timezone.now()
    ConnectorDefinition.objects.filter(pk=connector.pk).update(
        webhook_refused_total=F('webhook_refused_total') + 1,
        webhook_last_refusal=f'{now:%Y-%m-%d %H:%M:%S} {reason}'[:200])
    log.info('threat intel webhook %s refused: %s', connector.key, reason)
    return JsonResponse({'ok': False, 'error': reason}, status=status)


def _lookup(token):
    from .. import access
    from ..models import ConnectorDefinition
    if not access.intel_feature_enabled(SWITCH):
        raise Http404('Unknown receiver.')
    if not token or len(token) > 100:
        raise Http404('Unknown receiver.')
    connector = (ConnectorDefinition.objects.select_related('organization', 'mapping_template')
                 .filter(kind='webhook', enabled=True, webhook_token_hash=token_hash(token)).first())
    if connector is None:
        raise Http404('Unknown receiver.')
    return connector


def handle(request, token):
    from api_access import webhook_guard as G
    from events.ingest_limits import allow, throttled_response

    from .. import http as ti_http
    from . import schedule

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST only'}, status=405)
    connector = _lookup(token)
    try:
        opts = clean_webhook_options(connector.options)
    except ValueError:
        return _refuse(connector, 503, 'receiver settings are invalid')
    if not connector.webhook_secret:
        return _refuse(connector, 401, 'no signing secret configured')
    try:
        body = G.read_body(request, opts['max_body_kb'] * 1024)
        ts = G.parse_timestamp(request.headers.get(TIMESTAMP_HEADER))
    except G.Refused as exc:
        return _refuse(connector, exc.status, exc.message)
    if ts is None and opts['require_timestamp']:
        return _refuse(connector, 401, 'missing timestamp')
    if not verify(connector.webhook_secret, body, request.headers.get(SIGNATURE_HEADER, ''), ts):
        return _refuse(connector, 401, 'missing or invalid signature')
    receiver = f'ti_connector:{connector.pk}'
    ok, retry_after = allow(receiver, label=f'Threat intelligence connector: {connector.name}',
                            organization=connector.organization)
    if not ok:
        _refuse(connector, 429, 'rate limited')
        return throttled_response(retry_after)
    material = _material(body, ts)
    if not G.claim(receiver, material, ts is not None):
        return G.duplicate_response()

    from ..models import ConnectorDefinition, ImportRun
    now = timezone.now()
    run = ImportRun.objects.create(connector=connector, organization=connector.organization, kind='webhook',
                                   file_name=f'delivery ({len(body)} bytes)',
                                   file_sha256=hashlib.sha256(body).hexdigest(), status='running', started_at=now)
    ConnectorDefinition.objects.filter(pk=connector.pk).update(
        webhook_received_total=F('webhook_received_total') + 1, webhook_last_received_at=now)
    try:
        try:
            payload = json.loads(body.decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError):
            schedule.finish_run(run, connector, error='The body is not valid JSON.', success=False)
            G.release(receiver, material)
            return JsonResponse({'ok': False, 'error': 'invalid JSON', 'run': run.pk}, status=400)
        from .rest import records_from
        records = records_from(payload, opts['records_path'])
        truncated = len(records) > opts['max_records']
        records = records[:opts['max_records']]
        summary = schedule.deliver(connector, records, run, full_sync=False, now=now)
        error = f'Only the first {opts["max_records"]} records were read.' if truncated else ''
        schedule.finish_run(run, connector, error=error, success=True)
    except Exception as exc:   # processing failed: the sender may retry
        G.release(receiver, material)
        msg = ti_http.redact(f'{type(exc).__name__}: {exc}', ti_http.secrets_of(connector))
        schedule.finish_run(run, connector, error=msg, success=False)
        # The type only: an exception text may quote record values (the redacted text is on the run).
        log.warning('threat intel webhook %s delivery failed: %s', connector.key, type(exc).__name__)
        return JsonResponse({'ok': False, 'error': 'processing failed', 'run': run.pk}, status=500)
    log.info('threat intel webhook %s: %d bytes, %d records, %s', connector.key, len(body), len(records),
             {k: summary.get(k) for k in ('created', 'updated', 'failed', 'skipped')})
    return JsonResponse({'ok': True, 'run': run.pk, 'received': len(records), 'status': run.status})
