"""119.21 Scheduled synchronization, run lifecycle and delivery of connector
records (spec 5 "scheduled synchronization", "scheduled imports").

Scheduling (`ti_connectors`, 119.2 task, 15 min; idle while the module,
"Threat intelligence" or "Integration adapters" is off):

* only enabled REST connectors run (`ConnectorDefinition.enabled` defaults off:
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

Delivery (`deliver`): mapped records -> customer -> asset -> inventory facts.

* Mapping is data. INTERFACE TO 119.20 (PKG-B5, joined by the coordinator):
  when `connectors.mapping.map_record(mapping, record) -> (values, errors)`
  exists it maps each record (field paths plus the fixed safe transforms);
  until then the built-in fallback copies plain JSON paths only
  (`{"fields": {"product": "app.name", ...}}` or the flat form) and refuses a
  mapping entry that is not a path. No code is ever evaluated.
* Customer: a customer connector writes only to its customer. An MSP-wide
  connector resolves each record's `customer` value through explicit rules
  (`customer_mapping = {"values": {"<value>": <customer id>}, "match_names":
  false}`; with `match_names` an exact, case-insensitive customer name or
  slug); an unresolved record is skipped with a row error, never guessed.
* Asset: an exact case-insensitive host name / asset name or serial number
  match inside that customer only; otherwise the host name is kept as the
  subject label.
* Inventory: INTERFACE TO 119.5 (PKG-B1, `inventory.writer.apply`, not on
  this branch's base): `write_inventory` builds `writer.Item`s with adapter
  key `connector:<pk>` and source `import`. A complete REST pull is a
  snapshot (facts no longer reported are retired by the writer, never
  deleted); a webhook delivery or a truncated pull is incremental: the current
  facts of records it does not mention are carried forward unchanged.
* Only the `inventory` target is delivered by REST / webhook connectors so
  far; other targets fail the run with a clear message (planned).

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
from datetime import timezone as dt_timezone

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

log = logging.getLogger(__name__)

MAX_BACKOFF_MINUTES = 24 * 60
MAX_ROW_ERRORS = 200
INVENTORY_FIELDS = ('record_id', 'customer', 'hostname', 'serial', 'kind', 'vendor', 'product', 'version',
                    'edition', 'build', 'observed_at')
SUPPORTED_TARGETS = ('inventory',)
DEFAULT_KIND = 'software'
WEBHOOK_FRESH_DAYS = 7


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
    if not connector.enabled or connector.kind != 'rest':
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


def finish_run(run, connector, *, error='', success=True):
    from ..models import ConnectorDefinition
    now = timezone.now()
    run.finished_at = now
    run.error = (error or '')[:2000]
    if not success:
        run.status = 'failed'
    elif run.rows_failed or run.rows_skipped or error:
        run.status = 'partial'
    else:
        run.status = 'succeeded'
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


def run_connector(connector, trigger='scheduler', user=None, dry_run=False, now=None):
    """One REST pull and delivery. None when another worker holds the run."""
    from core import safe_http

    from .. import http as ti_http
    from ..models import ImportRun
    from .rest import RestConnector

    now = now or timezone.now()
    if connector.kind != 'rest':
        raise ConnectorError('Only REST connectors are pulled; webhooks receive deliveries.')
    if not _claim(connector, now):
        return None
    cp = {k: v for k, v in (connector.checkpoint or {}).items()
          if k not in ('run_requested', 'run_requested_by', 'rate_limited_until')}
    connector.checkpoint = cp
    connector.save(update_fields=['checkpoint', 'updated_at'])
    run = ImportRun.objects.create(connector=connector, organization=connector.organization, kind='rest',
                                   dry_run=dry_run, status='running', started_at=now, user=user,
                                   file_name=f'{trigger} pull', checkpoint={'trigger': trigger})
    secrets = ti_http.secrets_of(connector)
    try:
        if connector.target not in SUPPORTED_TARGETS:
            raise ConnectorError(f'The "{connector.get_target_display()}" target is not delivered by REST '
                                 f'connectors yet (planned).')
        rc = RestConnector(connector)
        result = rc.fetch(connector, cp)
    except safe_http.RateLimitedError as exc:
        wait = int(exc.retry_after or 60)
        cp['rate_limited_until'] = (now + timedelta(seconds=min(max(wait, 1), 86400))).isoformat()
        connector.checkpoint = cp
        connector.save(update_fields=['checkpoint', 'updated_at'])
        finish_run(run, connector, error=ti_http.redact(f'Rate limited: {exc}', secrets), success=False)
        return run
    except (safe_http.UnsafeURLError, safe_http.FetchError, ti_http.NetworkRefused, ConnectorError,
            ValueError) as exc:
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}', secrets), success=False)
        return run
    run.rows_failed += result.failed
    try:
        summary = deliver(connector, result.records, run, full_sync=not rc.truncated, now=now, dry_run=dry_run)
    except Exception as exc:
        log.exception('threat intel connector %s delivery failed', connector.key)
        finish_run(run, connector, error=ti_http.redact(f'{type(exc).__name__}: {exc}', secrets), success=False)
        return run
    run.checkpoint = {'trigger': trigger, 'pages': rc.pages, 'truncated': rc.truncated,
                      'http_status': result.http_status, 'written': summary.get('written', {})}
    note = ''
    if rc.truncated:
        note = (f'Stopped after {rc.pages} page(s) / {rc.options["max_records"]} records: written as an '
                f'incremental update (nothing retired). Raise the limits for a complete snapshot.')
    if result.errors:
        note = (note + ' ' + '; '.join(result.errors[:3])).strip()
    finish_run(run, connector, error=note, success=True)
    return run


def run_due(write=None, now=None):
    from ..models import ConnectorDefinition
    now = now or timezone.now()
    out = {'ran': 0, 'failed': 0, 'skipped': 0}
    for connector in ConnectorDefinition.objects.filter(enabled=True, kind='rest').select_related(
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
    msg = f'connectors: {result["ran"]} ran, {result["failed"]} failed, {result["skipped"]} not due'
    write(msg)
    return msg


# --- mapping (interface to 119.20) --------------------------------------------------------------------

def _mapping_for(connector):
    mapping = connector.mapping or (connector.mapping_template.mapping if connector.mapping_template_id else {})
    if not mapping:
        raise ConnectorError('The connector has no field mapping.')
    return mapping


def _builtin_map(mapping, record):
    """Fallback until 119.20's mapping engine is joined: plain JSON paths."""
    from .rest import json_first
    fields = mapping.get('fields', mapping) if isinstance(mapping, dict) else {}
    values, errors = {}, []
    for target, path in fields.items():
        if not isinstance(path, str):
            errors.append(f'{target}: transforms need the import builder mapping engine (119.20).')
            continue
        try:
            value = json_first(record, path)
        except ValueError as exc:
            errors.append(f'{target}: {exc}')
            continue
        if isinstance(value, (dict, list)):
            errors.append(f'{target}: the path selects an object, not a value.')
            continue
        values[target] = '' if value is None else str(value)
    return values, errors


def _mapper():
    try:
        from . import mapping as b5   # 119.20 (PKG-B5)
    except ImportError:
        return _builtin_map
    return getattr(b5, 'map_record', None) or _builtin_map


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
    """Map, resolve and write `records`; fills the run's counts."""
    from ..models import ImportRowError
    from ..models.inventory import OBSERVATION_KINDS
    now = now or timezone.now()
    if connector.target not in SUPPORTED_TARGETS:
        raise ConnectorError(f'The "{connector.get_target_display()}" target is not delivered by REST or '
                             f'webhook connectors yet (planned).')
    mapping = _mapping_for(connector)
    mapper = _mapper()
    resolve_customer = _customer_resolver(connector)
    kinds = {k for k, _l in OBSERVATION_KINDS}
    row_errors = []
    rows = {}            # org -> list of (n, values)
    run.rows_total = len(records)
    seen = set()
    for n, record in enumerate(records, start=1):
        try:
            values, errs = mapper(mapping, record)
        except Exception as exc:   # a bad record never stops the run
            values, errs = {}, [f'{type(exc).__name__}: {exc}']
        if errs:
            run.rows_failed += 1
            _row_error(row_errors, run, n, 'mapping', '; '.join(str(e) for e in errs))
            continue
        values = {k: str(v).strip() for k, v in (values or {}).items() if k in INVENTORY_FIELDS and v is not None}
        if not values.get('product'):
            run.rows_failed += 1
            _row_error(row_errors, run, n, 'product', 'No product value.')
            continue
        kind = values.get('kind') or DEFAULT_KIND
        if kind not in kinds:
            run.rows_failed += 1
            _row_error(row_errors, run, n, 'kind', 'Unknown kind (use os, software, firmware, hardware, '
                                                   'patch_installed, patch_missing, protection or service).', kind)
            continue
        values['kind'] = kind
        org_id = resolve_customer(values.get('customer', ''))
        if org_id is None:
            run.rows_skipped += 1
            _row_error(row_errors, run, n, 'customer', 'Customer not resolved by the mapping rules; skipped.',
                       values.get('customer', ''))
            continue
        record_id = values.get('record_id') or values.get('serial') or values.get('hostname')
        if not record_id:
            run.rows_failed += 1
            _row_error(row_errors, run, n, 'record_id', 'No record id, serial number or host name.')
            continue
        values['record_id'] = record_id
        dedup = (org_id, record_id, kind, values.get('vendor', '').casefold(), values['product'].casefold())
        if dedup in seen:
            run.rows_duplicate += 1
            continue
        seen.add(dedup)
        rows.setdefault(org_id, []).append((n, values))

    written = {}
    adapter_key = f'connector:{connector.pk}'
    fresh = now + (timedelta(minutes=connector.schedule_minutes * 3) if connector.kind == 'rest'
                   and connector.schedule_minutes else timedelta(days=WEBHOOK_FRESH_DAYS))
    for org_id, entries in rows.items():
        by_name, by_serial = _asset_index(org_id, {v.get('hostname', '') for _n, v in entries} - {''},
                                          {v.get('serial', '') for _n, v in entries} - {''})
        items = []
        for _n, v in entries:
            observed = parse_datetime(v['observed_at']) if v.get('observed_at') else None
            if observed is not None and timezone.is_naive(observed):
                observed = timezone.make_aware(observed, dt_timezone.utc)
            asset_id = by_serial.get(v.get('serial', '').casefold()) if v.get('serial') else None
            if asset_id is None and v.get('hostname'):
                asset_id = by_name.get(v['hostname'].casefold())
            items.append({
                'organization_id': org_id, 'kind': v['kind'], 'source_record_id': v['record_id'][:200],
                'fingerprint': '|'.join((v['kind'], v.get('vendor', ''), v['product'])).casefold(),
                'vendor': v.get('vendor', ''), 'product': v['product'], 'version': v.get('version', ''),
                'edition': v.get('edition', ''), 'build': v.get('build', ''), 'asset_id': asset_id,
                'subject_label': v.get('hostname', '') or v.get('serial', '') or v['record_id'],
                'source': 'import', 'observed_at': observed, 'last_sync_at': now, 'fresh_until': fresh,
                'confidence': 60, 'evidence_reference': f'{connector.get_kind_display()} connector "{connector.name}"',
                'source_label': connector.name,
            })
        if not dry_run:
            written[org_id] = write_inventory(org_id, adapter_key, items, full_sync=full_sync, now=now)
        else:
            written[org_id] = {'facts': len(items), 'dry_run': True}
    run.rows_created = sum(int(w.get('created', 0)) for w in written.values())
    run.rows_updated = sum(int(w.get('superseded', 0)) + int(w.get('refreshed', 0)) for w in written.values())
    if row_errors:
        ImportRowError.objects.bulk_create(row_errors)
    return {'created': run.rows_created, 'updated': run.rows_updated, 'failed': run.rows_failed,
            'skipped': run.rows_skipped, 'written': {str(k): v for k, v in written.items()}}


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
    objs = []
    for d in items:
        d = dict(d)
        if fp is not None:
            d['fingerprint'] = fp(*d['fingerprint'].split('|'))
        objs.append(writer.Item(**d))
    with transaction.atomic():
        if not full_sync:
            objs = _carry_forward(writer, org_id, adapter_key, objs) + objs
        return writer.apply(org_id, adapter_key, objs, now=now)
