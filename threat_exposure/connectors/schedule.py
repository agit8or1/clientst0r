"""119.21 Scheduled synchronization, run lifecycle and delivery of connector
records (spec 5 "scheduled synchronization", "scheduled imports").

Scheduling (`ti_connectors`, 119.2 task, 15 min; idle while the module,
"Threat intelligence" or "Integration adapters" is off):

* only enabled REST and RSS / Atom connectors run (`connectors.rss_pull`;
  `ConnectorDefinition.enabled` defaults off:
  enabling one is the consent to its outbound traffic);
* due when never run, when `schedule_minutes` has passed since the last run
  (failures back off: interval x 2^failures, at most 24 h), or when an
  administrator asked for a run ("Run at the next scheduler pass": pages
  never call out themselves); a connector without a schedule runs only on
  request; a 429 / token-bucket wait holds it until `rate_limited_until`;
* a run is claimed with a conditional update of `last_run_at`, so two
  scheduler workers never run the same connector twice.

Every run is an `ImportRun` (kind rest or webhook) with counts, the dry-run flag
and a redacted error; the connector keeps last run / last success / last error
and its consecutive failures, so its state is shown from stored fields and a
failing connector never looks current. A failed pull writes nothing, so the
last good data stays (labelled with its last successful sync).

Delivery (`deliver`): records -> 119.20 field mapping -> adapter SDK.

* Mapping is data: `connectors.mapping.map_record` (fixed JSON paths plus
  the fixed safe transforms of the import builder; no code is evaluated).
* The mapped values go through `connectors.sdk.deliver`, the one delivery
  path of every connector (119.22): the `inventory` target writes through the
  119.5 writer (`write_inventory`, adapter key `connector:<pk>`; a complete
  REST pull is a snapshot, a webhook delivery or a truncated pull is
  incremental: facts of records it does not mention are carried forward);
  `advisory`, `news` and `threat` targets write to the advisory store
  (119.9), the news store (119.8) and the non-CVE threat records under the
  connector's own intelligence source (MSP-wide connectors only).
* Customer (inventory): a customer connector writes only to its customer. An
  MSP-wide connector resolves each record's `customer` value through explicit
  rules (`customer_mapping = {"values": {"<value>": <customer id>},
  "match_names": false}`; with `match_names` an exact, case-insensitive
  customer name or slug); an unresolved record is skipped with a row error,
  never guessed. Asset: an exact host name / asset name or serial number
  match inside that customer only.
* Scanner findings are not delivered by REST / webhook connectors (119.23 is
  a file import).

API
  is_due(connector, now=None) -> bool
  request_run(connector, user) -> None
  run_connector(connector, trigger='scheduler', user=None, dry_run=False, now=None) -> ImportRun | None
  run_due(write=None, now=None) -> {'ran', 'failed', 'skipped'}
  run(write, **options) -> str                     jobs.TI_RUNNERS['ti_connectors']
  deliver(connector, records, run, *, full_sync, now=None, dry_run=False) -> dict
  finish_run(run, connector, *, error='', success=True)
  write_inventory(org_id, adapter_key, items, *, full_sync, now=None) -> dict
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

log = logging.getLogger(__name__)

MAX_BACKOFF_MINUTES = 24 * 60
MAX_ROW_ERRORS = 200
INVENTORY_FIELDS = ('record_id', 'customer', 'hostname', 'serial', 'kind', 'vendor', 'product', 'version',
                    'edition', 'build', 'observed_at')
SUPPORTED_TARGETS = ('inventory', 'advisory', 'news', 'threat')
DEFAULT_KIND = 'software'
WEBHOOK_FRESH_DAYS = 7
PULL_KINDS = ('rest', 'rss', 'alerts')


class ConnectorError(Exception):
    """A run cannot proceed (message is shown to administrators; no secret)."""


# --- scheduling ---------------------------------------------------------------------------------------

def _rate_limited_until(connector):
    value = (connector.checkpoint or {}).get('rate_limited_until')
    return parse_datetime(value) if isinstance(value, str) else None


def next_due(connector):
    if connector.last_run_at is None or not connector.schedule_minutes:
        return None
    minutes = connector.schedule_minutes
    if connector.consecutive_failures:
        minutes = min(minutes * (2 ** min(connector.consecutive_failures, 8)), MAX_BACKOFF_MINUTES)
    return connector.last_run_at + timedelta(minutes=minutes)


def is_due(connector, now=None):
    now = now or timezone.now()
    if not connector.enabled or connector.kind not in PULL_KINDS:
        return False
    until = _rate_limited_until(connector)
    if until and until > now:
        return False
    if (connector.checkpoint or {}).get('run_requested'):
        return True
    if not connector.schedule_minutes:
        return False
    nd = next_due(connector)
    return nd is None or nd <= now


def request_run(connector, user):
    """Ask the scheduler to run `connector` at its next pass (pages never
    make the outbound call themselves)."""
    cp = dict(connector.checkpoint or {})
    cp['run_requested'] = True
    cp['run_requested_by'] = getattr(user, 'pk', None)
    connector.checkpoint = cp
    connector.save(update_fields=['checkpoint', 'updated_at'])


def _claim(connector, now):
    from ..models import ConnectorDefinition
    qs = ConnectorDefinition.objects.filter(pk=connector.pk, enabled=True)
    qs = qs.filter(last_run_at__isnull=True) if connector.last_run_at is None \
        else qs.filter(last_run_at=connector.last_run_at)
    if not qs.update(last_run_at=now):
        return False
    connector.last_run_at = now
    return True


def _final_status(run, error, success):
    if not success:
        return 'failed'
    if run.rows_failed or run.rows_skipped or error:
        return 'partial'
    return 'succeeded'


def finish_run(run, connector, *, error='', success=True):
    from ..models import ConnectorDefinition
    now = timezone.now()
    run.finished_at = now
    run.error = (error or '')[:2000]
    run.status = _final_status(run, error, success)
    run.save()
    updates = {'last_error': run.error if not success or error else ''}
    if success:
        updates['last_success_at'] = now
        updates['consecutive_failures'] = 0
    else:
        updates['consecutive_failures'] = (connector.consecutive_failures or 0) + 1
    ConnectorDefinition.objects.filter(pk=connector.pk).update(**updates)
    for k, v in updates.items():
        setattr(connector, k, v)


def _clear_run_flags(connector):
    cp = {k: v for k, v in (connector.checkpoint or {}).items()
          if k not in ('run_requested', 'run_requested_by', 'rate_limited_until')}
    connector.checkpoint = cp
    connector.save(update_fields=['checkpoint', 'updated_at'])
    return cp


def _pull_connector(connector):
    """The REST or RSS pull client for `connector`; ConnectorError when its target is not deliverable."""
    from .rest import RestConnector
    from .rss_pull import TARGETS as RSS_TARGETS
    from .rss_pull import RssPullConnector
    if connector.target not in SUPPORTED_TARGETS:
        raise ConnectorError(f'The "{connector.get_target_display()}" target is not delivered by REST '
                             f'connectors (scanner findings come from scanner export files).')
    if connector.kind == 'rss' and connector.target not in RSS_TARGETS:
        raise ConnectorError('An RSS / Atom feed delivers install-wide news, advisories or threat records, '
                             'never customer inventory.')
    return RssPullConnector(connector) if connector.kind == 'rss' else RestConnector(connector)


def _note_rate_limit(connector, cp, exc, now):
    wait = int(exc.retry_after or 60)
    cp['rate_limited_until'] = (now + timedelta(seconds=min(max(wait, 1), 86400))).isoformat()
    connector.checkpoint = cp
    connector.save(update_fields=['checkpoint', 'updated_at'])


def _pull_note(rc, result):
    note = ''
    if rc.truncated:
        cap = rc.options.get('max_records', rc.options.get('max_items'))
        note = (f'Stopped after {rc.pages} page(s) / {cap} records: written as an '
                f'incremental update (nothing retired). Raise the limits for a complete snapshot.')
    if result.errors:
        note = (note + ' ' + '; '.join(result.errors[:3])).strip()
    return note


def _complete_pull(run, connector, rc, result, cp, ctx, secrets):
    from .. import http as ti_http
    trigger, now, dry_run = ctx
    run.rows_failed += result.failed
    if connector.kind == 'rss':
        # Conditional GET validators (ETag / Last-Modified) for the next pull.
        connector.checkpoint = dict(cp, http=(result.checkpoint or {}).get('http') or {})
        connector.save(update_fields=['checkpoint', 'updated_at'])
    if getattr(result, 'not_modified', False):
        run.checkpoint = {'trigger': trigger, 'pages': rc.pages, 'not_modified': True,
                          'http_status': result.http_status}
        finish_run(run, connector, error='', success=True)
        return run
    try:
        summary = deliver(connector, result.records, run, full_sync=not rc.truncated, now=now, dry_run=dry_run)
    except Exception as exc:
        log.exception('threat intel connector %s delivery failed', connector.key)
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}', secrets), success=False)
        return run
    run.checkpoint = {'trigger': trigger, 'pages': rc.pages, 'truncated': rc.truncated,
                      'http_status': result.http_status, 'written': summary.get('written', {})}
    finish_run(run, connector, error=_pull_note(rc, result), success=True)
    return run


def run_connector(connector, trigger='scheduler', user=None, dry_run=False, now=None):
    """One REST or RSS / Atom pull and delivery. None when another worker
    holds the run."""
    from core import safe_http

    from .. import http as ti_http
    from ..models import ImportRun

    now = now or timezone.now()
    if connector.kind not in PULL_KINDS:
        raise ConnectorError('Only REST and RSS / Atom connectors are pulled; webhooks receive deliveries.')
    if not _claim(connector, now):
        return None
    cp = _clear_run_flags(connector)
    if connector.kind == 'alerts':
        return _run_alerts(connector, trigger, user, dry_run, now)
    run = ImportRun.objects.create(connector=connector, organization=connector.organization, kind=connector.kind,
                                   dry_run=dry_run, status='running', started_at=now, user=user,
                                   file_name=f'{trigger} pull', checkpoint={'trigger': trigger})
    secrets = ti_http.secrets_of(connector)
    try:
        rc = _pull_connector(connector)
        result = rc.fetch(connector, cp)
    except safe_http.RateLimitedError as exc:
        _note_rate_limit(connector, cp, exc, now)
        finish_run(run, connector, error=ti_http.redact(f'Rate limited: {exc}', secrets), success=False)
        return run
    except (safe_http.UnsafeURLError, safe_http.FetchError, ti_http.NetworkRefused, ConnectorError,
            ValueError) as exc:
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}', secrets), success=False)
        return run
    return _complete_pull(run, connector, rc, result, cp, (trigger, now, dry_run), secrets)


def _alerts_delivery(connector, cp, run, now, dry_run):
    """Pull, map and deliver the stored alerts; (records, failed mappings, last id, truncated, result)."""
    from . import alerts_source, sdk
    if connector.target not in alerts_source.TARGETS:
        raise ConnectorError('Stored security alerts are customer data: they are delivered to the technology '
                             'inventory only.')
    records, customers, last, truncated = alerts_source.pull(connector, cp)
    values, failed = sdk.map_records(connector, records)
    for v, org in zip(values, customers):
        if v is not None:
            v['organization'] = org
    allowed = ({connector.organization_id} if connector.organization_id
               else set(_existing_orgs({c for c in customers if c})))

    def resolve(value):
        return value if isinstance(value, int) and value in allowed else None
    result = sdk.deliver(connector, 'inventory', values, run, full_sync=False, now=now, dry_run=dry_run,
                         resolve_customer=resolve)
    return records, failed, last, truncated, result


def _store_alert_rows(run, records, failed, result):
    from ..models import ImportRowError
    run.rows_total = len(records)
    run.rows_failed = result.failed + len(failed)
    run.rows_skipped, run.rows_duplicate = result.skipped, result.duplicate
    run.rows_created, run.rows_updated = result.created, result.updated
    row_errors = []
    for n, message in failed:
        _row_error(row_errors, run, n, 'mapping', message)
    for n, fld, message, value in result.errors:
        _row_error(row_errors, run, n, fld, message, value)
    if row_errors:
        ImportRowError.objects.bulk_create(sorted(row_errors, key=lambda e: e.row_number))


def _run_alerts(connector, trigger, user, dry_run, now):
    """An "alerts" connector: stored SIEM / security vendor alerts after the
    checkpoint -> mapping -> inventory (connectors.alerts_source). Local
    reads only; the checkpoint moves only after a delivery that was not a
    dry run."""
    from .. import http as ti_http
    from ..models import ImportRun
    from . import sdk
    cp = dict(connector.checkpoint or {})
    run = ImportRun.objects.create(connector=connector, organization=connector.organization, kind='alerts',
                                   dry_run=dry_run, status='running', started_at=now, user=user,
                                   file_name=f'{trigger} read of stored alerts', checkpoint={'trigger': trigger})
    try:
        records, failed, last, truncated, result = _alerts_delivery(connector, cp, run, now, dry_run)
    except (ConnectorError, ValueError, sdk.DeliveryError) as exc:
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}'), success=False)
        return run
    except Exception as exc:
        log.exception('threat intel connector %s delivery failed', connector.key)
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}'), success=False)
        return run
    _store_alert_rows(run, records, failed, result)
    if result.error:
        finish_run(run, connector, error=ti_http.redact(result.error), success=False)
        return run
    run.checkpoint = {'trigger': trigger, 'after_alert_id': last, 'truncated': truncated,
                      'written': {str(k): v for k, v in result.written.items()}}
    if not dry_run:
        from ..models import ConnectorDefinition
        cp['after_alert_id'] = last
        connector.checkpoint = cp
        ConnectorDefinition.objects.filter(pk=connector.pk).update(checkpoint=cp)
    note = 'More stored alerts wait for the next run.' if truncated else ''
    finish_run(run, connector, error=note, success=True)
    return run


def _existing_orgs(ids):
    from core.models import Organization
    return Organization.objects.filter(pk__in=ids).values_list('pk', flat=True)


def run_due(write=None, now=None):
    from ..models import ConnectorDefinition
    now = now or timezone.now()
    out = {'ran': 0, 'failed': 0, 'skipped': 0}
    for connector in ConnectorDefinition.objects.filter(enabled=True, kind__in=PULL_KINDS).select_related(
            'organization', 'mapping_template').order_by('pk'):
        if not is_due(connector, now):
            out['skipped'] += 1
            continue
        run = run_connector(connector, now=now)
        if run is None:
            out['skipped'] += 1
            continue
        out['ran'] += 1
        if run.status == 'failed':
            out['failed'] += 1
        if write:
            write(f'{connector.key}: {run.status} ({run.rows_total} records)')
    return out


def run(write, **options):
    """The `ti_connectors` runner (jobs.TI_RUNNERS)."""
    result = run_due(write)
    from ..api_ingest import prune
    pruned = prune()      # 119.22 idempotency records past their retention
    msg = (f'connectors: {result["ran"]} ran, {result["failed"]} failed, {result["skipped"]} not due'
           + (f', {pruned} idempotency records removed' if pruned else ''))
    write(msg)
    return msg


# --- mapping (interface to 119.20) --------------------------------------------------------------------

def effective_mapping(connector):
    """The connector's own mapping, else its template's, else the RSS news
    default (connectors.rss_pull.default_mapping); {} when none."""
    from . import alerts_source, rss_pull
    return (connector.mapping or (connector.mapping_template.mapping if connector.mapping_template_id else {})
            or rss_pull.default_mapping(connector) or alerts_source.default_mapping(connector))


def _mapping_for(connector):
    mapping = effective_mapping(connector)
    if not mapping:
        raise ConnectorError('The connector has no field mapping.')
    return mapping


# --- customer and asset resolution ------------------------------------------------------------------

def _customer_resolver(connector):
    if connector.organization_id:
        return lambda _value: connector.organization_id
    from core.models import Organization
    rules = connector.customer_mapping or {}
    explicit = {str(k).strip().casefold(): v for k, v in (rules.get('values') or {}).items()}
    valid = set(Organization.objects.filter(pk__in=[v for v in explicit.values() if str(v).isdigit()])
                .values_list('pk', flat=True))
    explicit = {k: int(v) for k, v in explicit.items() if str(v).isdigit() and int(v) in valid}
    names = {}
    if rules.get('match_names'):
        for pk, name, slug in Organization.objects.values_list('pk', 'name', 'slug'):
            for label in (name, slug):
                key = (label or '').strip().casefold()
                if key:
                    names.setdefault(key, set()).add(pk)

    def resolve(value):
        key = (value or '').strip().casefold()
        if not key:
            return None
        if key in explicit:
            return explicit[key]
        found = names.get(key) or set()
        return next(iter(found)) if len(found) == 1 else None   # ambiguous names never resolve
    return resolve


def _asset_index(org_id, hostnames, serials):
    """{casefolded host / asset name: pk}, {casefolded serial: pk} of the
    customer's assets matching the given values (one query)."""
    from django.db.models import Q
    from django.db.models.functions import Lower

    from assets.models import Asset
    names = {h.lower() for h in hostnames if h}
    sers = {s.lower() for s in serials if s}
    by_name, by_serial = {}, {}
    if not names and not sers:
        return by_name, by_serial
    qs = (Asset.objects.filter(organization_id=org_id)
          .annotate(_lh=Lower('hostname'), _ln=Lower('name'), _ls=Lower('serial_number'))
          .filter(Q(_lh__in=names) | Q(_ln__in=names) | Q(_ls__in=sers))
          .order_by('pk').values_list('pk', 'name', 'hostname', 'serial_number'))
    for pk, name, host, serial in qs:
        for label in (host, name):
            if label:
                by_name.setdefault(label.casefold(), pk)
        if serial:
            by_serial.setdefault(serial.casefold(), pk)
    return by_name, by_serial


# --- delivery -----------------------------------------------------------------------------------------

def _row_error(errors, run, n, field, message, value=''):
    from .. import http as ti_http
    from ..models import ImportRowError
    if len(errors) < MAX_ROW_ERRORS:
        errors.append(ImportRowError(run=run, row_number=n, field=field[:120], message=message[:500],
                                     raw_excerpt=ti_http.redact(str(value or ''))[:120]))


def deliver(connector, records, run, *, full_sync, now=None, dry_run=False):
    """Map `records` through the connector's field mapping (119.20 engine,
    `mapping.map_record`) and deliver them through the adapter SDK
    (`sdk.deliver`: inventory, advisory, news or threat target); fills the
    run's counts and row errors."""
    from ..models import ImportRowError
    from . import sdk
    now = now or timezone.now()
    if connector.target not in SUPPORTED_TARGETS:
        raise ConnectorError(f'The "{connector.get_target_display()}" target is not delivered by REST or '
                             f'webhook connectors (scanner findings come from scanner export files).')
    _mapping_for(connector)
    try:
        values, failed = sdk.map_records(connector, records)
        result = sdk.deliver(connector, connector.target, values, run, full_sync=full_sync, now=now,
                             dry_run=dry_run)
    except sdk.DeliveryError as exc:
        raise ConnectorError(str(exc)) from None
    run.rows_total = len(records)
    run.rows_failed += result.failed + len(failed)
    run.rows_skipped += result.skipped
    run.rows_duplicate += result.duplicate
    run.rows_created = result.created
    run.rows_updated = result.updated
    row_errors = []
    for n, message in failed:
        _row_error(row_errors, run, n, 'mapping', message)
    for n, fld, message, value in result.errors:
        _row_error(row_errors, run, n, fld, message, value)
    if row_errors:
        ImportRowError.objects.bulk_create(sorted(row_errors, key=lambda e: e.row_number))
    if result.error:
        raise ConnectorError(result.error)
    return {'created': run.rows_created, 'updated': run.rows_updated, 'failed': run.rows_failed,
            'skipped': run.rows_skipped, 'written': {str(k): v for k, v in result.written.items()}}


# --- inventory writer adapter (interface to 119.5) ------------------------------------------------

def _writer():
    try:
        from ..inventory import writer   # 119.5 (PKG-B1)
    except ImportError:
        raise ConnectorError('The technology inventory writer (119.5) is not installed.') from None
    return writer


def _carry_forward(writer, org_id, adapter_key, items):
    """Items for the current facts of source records this delivery does not
    mention, so the writer's snapshot semantics retire nothing else."""
    from ..models import InventoryObservation as IO
    mentioned = {it.source_record_id for it in items}
    present = {f.attname for f in IO._meta.concrete_fields}
    # row column -> writer.Item field (source_label arrives with 119.5's migration)
    cols = {'source_record_id': 'source_record_id', 'kind': 'kind', 'fingerprint': 'fingerprint',
            'vendor_reported': 'vendor', 'product_reported': 'product', 'version_reported': 'version',
            'edition_reported': 'edition', 'build': 'build', 'asset_id': 'asset_id',
            'external_service_id': 'external_service_id', 'rmm_device_id': 'rmm_device_id',
            'mdm_device_id': 'mdm_device_id', 'subject_label': 'subject_label', 'source': 'source',
            'observed_at': 'observed_at', 'last_sync_at': 'last_sync_at', 'fresh_until': 'fresh_until',
            'confidence': 'confidence', 'evidence_reference': 'evidence_reference',
            'source_content_type_id': 'source_content_type_id', 'source_object_id': 'source_object_id',
            'source_label': 'source_label'}
    cols = {c: f for c, f in cols.items() if c in present}
    out = []
    for row in (IO.objects.filter(organization_id=org_id, adapter_key=adapter_key, is_current=True)
                .exclude(source_record_id__in=mentioned).values(*cols).iterator(chunk_size=2000)):
        out.append(writer.Item(organization_id=org_id, **{f: row[c] for c, f in cols.items()}))
    return out


def write_inventory(org_id, adapter_key, items, *, full_sync, now=None):
    """Write one customer's facts through `inventory.writer.apply`."""
    writer = _writer()
    fp = getattr(writer, 'fingerprint', None)
    legacy_fp = getattr(writer, 'legacy_fingerprint', None)   # SHA-1 -> SHA-256 transition (inventory.fingerprints)
    objs = []
    for d in items:
        d = dict(d)
        if fp is not None:
            parts = d['fingerprint'].split('|')
            d['fingerprint'] = fp(*parts)
            if legacy_fp is not None:
                d['legacy_fingerprint'] = legacy_fp(*parts)
        objs.append(writer.Item(**d))
    with transaction.atomic():
        if not full_sync:
            objs = _carry_forward(writer, org_id, adapter_key, objs) + objs
        return writer.apply(org_id, adapter_key, objs, now=now)
