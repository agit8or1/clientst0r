"""119.22 Versioned threat intelligence ingestion API (v1).

Third-party tools push records into Threat & Exposure with an API key:

    GET  /api/threat-intel/v1/                                  version, limits, schema
    POST /api/threat-intel/v1/sources/<source key>/observations/  technology inventory (customer scoped)
    POST /api/threat-intel/v1/sources/<source key>/advisories/    advisories (install-wide)
    POST /api/threat-intel/v1/sources/<source key>/news/          security news metadata (install-wide)
    POST /api/threat-intel/v1/sources/<source key>/threats/       non-CVE threat records (install-wide)

A *source* is a connector of kind "Ingestion API" an administrator created
(Threat & Exposure -> Connectors; created disabled, enabled on purpose) with
the matching target. Every request must pass, in this order (fail closed):

* the API key rules of `api.authentication` (active key and owner, customer,
  network rules, Read-Only keys never write, audit entry before a write,
  concurrency); session sign-in is not accepted here;
* the key is limited to resources and holds "Threat intelligence ingestion"
  (`threat_intel`) with write access: an unrestricted key is refused;
* the module, "Threat intelligence" and "Integration adapters" switches are
  on (404 otherwise) and the source exists, is enabled and has the target of
  the endpoint (404 otherwise: other sources are not revealed);
* the key's owner holds "Manage integration adapters" for the source's
  customer; install-wide targets (advisories, news, threats) need it for
  every customer and an MSP-wide source; inventory records go only to
  customers that the key reaches AND where the owner holds the permission
  (and only to the source's customer when it has one);
* an `Idempotency-Key` header (1-100 visible characters): the same key with
  the same body returns the stored response (`Idempotent-Replayed: true`),
  with another body 409; kept for `IDEMPOTENCY_DAYS` days;
* rate limits: the per-key API throttle (`ti_ingest`, plus the key's own
  limit) and the per-source ingest limit shared with webhook receivers
  (`events.ingest_limits`, 429 with Retry-After);
* schema: a JSON object of at most `MAX_BODY_BYTES` with only the documented
  keys and at most `MAX_RECORDS` records, each an object with only the
  target's fields and scalar values (lists only for list fields). A
  structural error refuses the whole request (400, nothing written); a value
  error refuses only that record (reported in `errors`).

Every accepted request is an `ImportRun` (kind "api") with counts and row
errors on the source's page, and an audit entry; the body is never stored
or logged. Delivery goes through the adapter SDK (`connectors.sdk.deliver`),
the same path as file, REST and webhook connectors.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from api.authentication import APIKeyAuthentication

from . import access, audit
from .connectors import sdk

log = logging.getLogger(__name__)

API_VERSION = '1'
RESOURCE = 'threat_intel'
PERM = 'threat_manage_integrations'
SWITCH = 'integration_adapters_enabled'
MAX_BODY_BYTES = 1024 * 1024
MAX_RECORDS = 500
MAX_ERRORS_RETURNED = 50
IDEMPOTENCY_DAYS = 7
ENDPOINT_FOR_TARGET = {'inventory': 'observations', 'advisory': 'advisories', 'news': 'news', 'threat': 'threats'}
TARGET_FOR_ENDPOINT = {v: k for k, v in ENDPOINT_FOR_TARGET.items()}
TOP_LEVEL_KEYS = {'records', 'mode', 'organization'}
API_FIELDS = {   # the canonical fields an API client may send (sdk.FIELDS without file-import only fields)
    'inventory': tuple(f for f in sdk.INVENTORY_FIELDS if f != 'customer'),
    'advisory': sdk.ADVISORY_FIELDS, 'news': sdk.NEWS_FIELDS, 'threat': sdk.THREAT_FIELDS,
}
_IDEM = re.compile(r'^[\x21-\x7e]{1,100}$')


class IngestThrottle(SimpleRateThrottle):
    """Requests per API key to the ingestion API (`ti_ingest` rate)."""
    scope = 'ti_ingest'

    def get_cache_key(self, request, view):
        key = getattr(request, 'api_key', None)
        return self.cache_format % {'scope': self.scope, 'ident': f'key{key.pk}'} if key is not None else None


class _Refused(Exception):
    def __init__(self, status_code, message, **extra):
        super().__init__(message)
        self.status_code, self.message, self.extra = status_code, message, extra


def _error(status_code, message, **extra):
    return Response({'api_version': API_VERSION, 'ok': False, 'error': message, **extra}, status=status_code)


def _key_scoped(request):
    """The key is limited to resources and holds threat_intel (write for POST)."""
    scopes = getattr(request.api_key, 'resource_scopes', None)
    if not isinstance(scopes, dict) or scopes.get(RESOURCE) not in ('read', 'write'):
        raise _Refused(403, 'Use an API key limited to the "Threat intelligence ingestion" resource; '
                            'unrestricted keys are not accepted by this API.')
    if request.method == 'POST' and scopes.get(RESOURCE) != 'write':
        raise _Refused(403, 'This API key may not change Threat intelligence ingestion.')


class _Base(APIView):
    authentication_classes = [APIKeyAuthentication]
    permission_classes = [IsAuthenticated]
    api_resource = RESOURCE

    def get_throttles(self):
        return super().get_throttles() + [IngestThrottle()]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if getattr(request, 'api_key', None) is None:
            raise _Refused(401, 'An API key is required.')
        if not access.intel_feature_enabled(SWITCH):
            raise Http404('Not found.')
        _key_scoped(request)

    def handle_exception(self, exc):
        if isinstance(exc, _Refused):
            return _error(exc.status_code, exc.message, **exc.extra)
        return super().handle_exception(exc)


def schema():
    out = {}
    for target, endpoint in ENDPOINT_FOR_TARGET.items():
        out[endpoint] = {'target': target, 'fields': list(API_FIELDS[target]),
                         'list_fields': [f for f in API_FIELDS[target] if f in sdk.LIST_FIELDS],
                         'customer_scoped': target in sdk.CUSTOMER_TARGETS}
    return out


class IngestRootView(_Base):
    """GET: the API version, limits and the schema of every endpoint."""

    def get(self, request):
        return Response({'api_version': API_VERSION, 'max_records': MAX_RECORDS, 'max_body_bytes': MAX_BODY_BYTES,
                         'idempotency_days': IDEMPOTENCY_DAYS, 'endpoints': schema(),
                         'documentation': 'docs/threat_intel/INGESTION_API.md'})


def _connector(key, target):
    from .models import ConnectorDefinition
    c = (ConnectorDefinition.objects.select_related('organization')
         .filter(kind='api', key=key, enabled=True, target=target).first())
    if c is None:
        raise Http404('Not found.')
    return c


def _allowed_orgs(request, connector, target):
    """Customer ids records may go to (None = install-wide target)."""
    from api.scoping import accessible_org_ids
    user = request.user
    if target not in sdk.CUSTOMER_TARGETS:
        if connector.organization_id or not access.can_manage_install(user, PERM):
            raise _Refused(403, 'Advisories, news and threats are install-wide: the key owner needs "Manage '
                                'integration adapters" for every customer and an MSP-wide source.')
        return None
    reach = set(accessible_org_ids(request))
    if connector.organization_id:
        reach &= {connector.organization_id}
    allowed = {o for o in reach if access.has_perm(user, o, PERM)}
    if not allowed:
        raise _Refused(403, 'The key owner may not manage integration adapters for any customer this key reaches.')
    return allowed


def _validate(body, target):
    """(records, mode, default organization) or _Refused(400)."""
    if not isinstance(body, dict):
        raise _Refused(400, 'The body must be a JSON object with a "records" array.')
    unknown = sorted(set(body) - TOP_LEVEL_KEYS)
    if unknown:
        raise _Refused(400, f'Unknown keys: {", ".join(k[:40] for k in unknown[:10])}.')
    records = body.get('records')
    if not isinstance(records, list) or not records:
        raise _Refused(400, '"records" must be a non-empty array.')
    if len(records) > MAX_RECORDS:
        raise _Refused(413, f'At most {MAX_RECORDS} records per request.')
    mode = body.get('mode', 'incremental')
    if mode not in ('incremental', 'snapshot') or (mode == 'snapshot' and target != 'inventory'):
        raise _Refused(400, '"mode" is "incremental" or, for observations only, "snapshot".')
    default_org = body.get('organization')
    if default_org is not None and (not isinstance(default_org, int) or isinstance(default_org, bool)):
        raise _Refused(400, '"organization" must be a customer id (integer).')
    fields = set(API_FIELDS[target])
    problems = []
    for n, rec in enumerate(records, start=1):
        if not isinstance(rec, dict):
            problems.append({'record': n, 'error': 'not an object'})
            continue
        extra = sorted(set(rec) - fields)
        if extra:
            problems.append({'record': n, 'error': f'unknown fields: {", ".join(k[:40] for k in extra[:10])}'})
        for k, v in rec.items():
            if k not in fields:
                continue
            if k == 'organization':
                if not isinstance(v, int) or isinstance(v, bool):
                    problems.append({'record': n, 'error': 'organization must be an integer'})
            elif isinstance(v, list):
                if k not in sdk.LIST_FIELDS or len(v) > 500 or any(isinstance(x, (dict, list)) for x in v):
                    problems.append({'record': n, 'error': f'{k}: a list is not accepted here'})
            elif isinstance(v, dict):
                problems.append({'record': n, 'error': f'{k}: an object is not accepted'})
            elif isinstance(v, str) and len(v) > 20000:
                problems.append({'record': n, 'error': f'{k}: longer than 20000 characters'})
        if len(problems) >= MAX_ERRORS_RETURNED:
            break
    if problems:
        raise _Refused(400, 'The records do not match the schema; nothing was written.', problems=problems)
    if target == 'inventory' and default_org is not None:
        records = [dict({'organization': default_org}, **r) for r in records]
    return records, mode


def _replay(connector, idem, digest):
    from .models import IngestionRequest
    prior = IngestionRequest.objects.filter(connector=connector, idempotency_key=idem).first()
    if prior is None:
        return None
    if prior.body_sha256 != digest:
        return _error(409, 'This Idempotency-Key was used with a different body.')
    resp = Response(prior.response, status=prior.status_code)
    resp['Idempotent-Replayed'] = 'true'
    return resp


class IngestRecordsView(_Base):
    """POST records to an ingestion source."""

    def post(self, request, key, endpoint):
        from events.ingest_limits import allow

        from .connectors import schedule
        from .models import ImportRowError, ImportRun, IngestionRequest
        target = TARGET_FOR_ENDPOINT.get(endpoint)
        if target is None:
            raise Http404('Not found.')
        connector = _connector(key, target)
        allowed = _allowed_orgs(request, connector, target)
        idem = (request.headers.get('Idempotency-Key') or '').strip()
        if not _IDEM.match(idem):
            return _error(400, 'An Idempotency-Key header (1-100 visible characters) is required.')
        length = int(request.META.get('CONTENT_LENGTH') or 0)
        if length > MAX_BODY_BYTES:
            return _error(413, f'The body is larger than {MAX_BODY_BYTES} bytes.')
        raw = request.body
        if len(raw) > MAX_BODY_BYTES:
            return _error(413, f'The body is larger than {MAX_BODY_BYTES} bytes.')
        digest = hashlib.sha256(raw).hexdigest()
        replay = _replay(connector, idem, digest)
        if replay is not None:
            return replay
        ok, retry_after = allow(f'ti_api:{connector.pk}', label=f'Threat intelligence API: {connector.name}',
                                organization=connector.organization)
        if not ok:
            resp = _error(429, 'Too many deliveries to this source; retry later.')
            resp['Retry-After'] = str(retry_after)
            return resp
        try:
            body = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return _error(400, 'The body is not valid JSON (UTF-8).')
        records, mode = _validate(body, target)

        def resolve(value):
            try:
                org = int(value)
            except (TypeError, ValueError):
                org = connector.organization_id if value in (None, '') else None
            return org if org in (allowed or ()) else None

        now = timezone.now()
        run = ImportRun.objects.create(connector=connector, organization=connector.organization, kind='api',
                                       file_name=f'API {endpoint} ({len(records)} records)', file_sha256=digest,
                                       status='running', started_at=now, rows_total=len(records),
                                       user=request.user, checkpoint={'idempotency_key': idem, 'mode': mode})
        error, success, fail_code = '', True, 400
        try:
            result = sdk.deliver(connector, target, records, run, full_sync=(mode == 'snapshot'), now=now,
                                 resolve_customer=resolve if target == 'inventory' else None,
                                 adapter_key=f'api:{connector.pk}')
        except sdk.DeliveryError as exc:
            result, error, success = None, str(exc), False
        except Exception as exc:   # noqa: BLE001 - recorded (redacted); the client may retry with the same key
            from . import http as ti_http
            log.warning('threat intel ingestion %s failed: %s', connector.key, type(exc).__name__)
            result, error, success, fail_code = None, ti_http.redact(f'{type(exc).__name__}: {exc}')[:500], False, 500
        if result is not None:
            run.rows_failed, run.rows_skipped = result.failed, result.skipped
            run.rows_duplicate, run.rows_created, run.rows_updated = result.duplicate, result.created, result.updated
            error = result.error
            ImportRowError.objects.bulk_create([
                ImportRowError(run=run, row_number=n, field=f, message=m) for n, f, m, _v in result.errors])
        schedule.finish_run(run, connector, error=error, success=success)
        orgs = sorted(o for o in (result.written if result is not None else {}) if isinstance(o, int))
        audit.record(request.user, 'create', run,
                     f'Threat intelligence API: {len(records)} {endpoint} records for {connector.name} '
                     f'({run.status})', event='threat_intel_api_ingest', request=request,
                     organization=connector.organization,
                     extra={'source': connector.key, 'target': target, 'mode': mode, 'idempotency_key': idem,
                            'body_sha256': digest, 'api_key_prefix': request.api_key.key_prefix,
                            'customers': orgs, 'created': run.rows_created, 'updated': run.rows_updated,
                            'failed': run.rows_failed, 'skipped': run.rows_skipped})
        if not success:
            return _error(fail_code, error or 'The records could not be stored.', run=run.pk)
        payload = dict(result.as_dict(), api_version=API_VERSION, ok=True, run=run.pk, status=run.status)
        payload['errors'] = payload['errors'][:MAX_ERRORS_RETURNED]
        code = status.HTTP_200_OK
        try:
            with transaction.atomic():
                IngestionRequest.objects.create(connector=connector, api_key_id_ref=request.api_key.pk,
                                                idempotency_key=idem, body_sha256=digest, endpoint=endpoint,
                                                status_code=code, response=payload, run=run)
        except IntegrityError:   # a concurrent request with the same key finished first
            replay = _replay(connector, idem, digest)
            if replay is not None:
                return replay
        return Response(payload, status=code)


def prune(now=None, days=IDEMPOTENCY_DAYS):
    """Remove idempotency records older than `days` (ti_connectors runner)."""
    from datetime import timedelta

    from .models import IngestionRequest
    now = now or timezone.now()
    return IngestionRequest.objects.filter(created_at__lt=now - timedelta(days=days)).delete()[0]
