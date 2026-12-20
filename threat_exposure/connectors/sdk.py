"""119.22 Adapter SDK: the one delivery path every connector uses.

Every way data enters Threat & Exposure from outside ends here: the file
import builder (119.20), REST pull and signed webhook connectors (119.21),
the versioned ingestion API (119.22) and scanner file imports (119.23). A
connector produces *canonical records* (plain dicts with the field names
below); `deliver` validates them and hands them to the single writer of each
store:

=========  ==========================================  =====================================
target     canonical fields                            written by
=========  ==========================================  =====================================
inventory  INVENTORY_FIELDS (customer scoped)          inventory.writer.apply (119.5)
advisory   ADVISORY_FIELDS (install-wide)              intel.store.ingest (119.9)
news       NEWS_FIELDS (install-wide, metadata only)   feeds.rss.store_news (119.8)
threat     THREAT_FIELDS (install-wide, non-CVE)       intel.store.ingest + threats_noncve
scanner    SCANNER_FIELDS (customer scoped)            ScannerFinding rows (119.23)
=========  ==========================================  =====================================

Writing a new adapter (a Python class inside Clientst0r; third parties
without code access use the ingestion API instead, docs/threat_intel/
INGESTION_API.md):

    from threat_exposure.connectors import sdk

    class MyToolAdapter(sdk.Adapter):
        key = 'mytool'
        name = 'My tool export'
        targets = ('inventory',)
        mapped = False                 # records are already canonical

        def records(self, connector, checkpoint):
            for device in my_tool_devices():          # your read-only call
                yield {'record_id': device.id, 'hostname': device.name,
                       'kind': 'software', 'vendor': 'Mozilla', 'product': 'Firefox',
                       'version': device.firefox_version}

    MyToolAdapter().run(connector)      # -> Delivery (counts and row errors)

Rules an adapter follows (the same as every built-in connector):

* read-only: an adapter never changes anything in the other system;
* outbound HTTP only through `threat_exposure.http` (119.4 safe client) and
  never on the page-render path (the scheduler or an API call runs it);
* customer scoped data names its customer explicitly (`organization` id, or
  the connector's customer rules); nothing is guessed;
* no code in mappings: `mapped = True` adapters return raw records that go
  through the connector's field mapping (`mapping.map_record`, fixed paths and
  the fixed transform list).

API
  Adapter                         base class (records(), run())
  deliver(connector, target, values, run, *, full_sync, now, dry_run, resolve_customer, adapter_key) -> Delivery
  advisory_record(values) / news_record(values) / threat_record(values) -> FeedRecord (RecordError)
  scanner_finding(values) -> dict (RecordError)
  intel_source_for(connector) -> IntelSource
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

TARGETS = ('inventory', 'advisory', 'news', 'threat', 'scanner')
INTEL_TARGETS = ('advisory', 'news', 'threat')
CUSTOMER_TARGETS = ('inventory', 'scanner')

INVENTORY_FIELDS = ('record_id', 'customer', 'organization', 'hostname', 'serial', 'kind', 'vendor', 'product',
                    'version', 'edition', 'build', 'observed_at')
ADVISORY_FIELDS = ('record_id', 'cve_ids', 'aliases', 'title', 'description', 'remediation', 'vendor', 'product',
                   'affected_versions', 'fixed_version', 'severity', 'cvss_score', 'cvss_vector', 'exploited',
                   'status', 'published_at', 'modified_at', 'references')
NEWS_FIELDS = ('record_id', 'url', 'headline', 'summary', 'published_at', 'cve_ids', 'tags')
THREAT_FIELDS = ('record_id', 'threat_name', 'threat_kind', 'description', 'industries', 'regions', 'tags',
                 'references', 'vendor', 'product', 'severity', 'published_at')
SCANNER_FIELDS = ('customer', 'organization', 'host', 'ip_address', 'port', 'check_id', 'title', 'severity',
                  'cvss_score', 'cve_ids', 'solution', 'operating_system', 'observed_at')
FIELDS = {'inventory': INVENTORY_FIELDS, 'advisory': ADVISORY_FIELDS, 'news': NEWS_FIELDS,
          'threat': THREAT_FIELDS, 'scanner': SCANNER_FIELDS}
LIST_FIELDS = ('cve_ids', 'aliases', 'references', 'tags', 'industries', 'regions')
SEVERITIES = ('critical', 'high', 'medium', 'low')
FINDING_SEVERITY_WORDS = {'critical': 'critical', 'urgent': 'critical', 'high': 'high', 'serious': 'high',
                          'medium': 'medium', 'moderate': 'medium', 'low': 'low', 'minimal': 'low',
                          'info': 'info', 'informational': 'info', 'none': 'info', 'log': 'info', 'debug': 'info'}
MAX_ROW_ERRORS = 200
CVE_RE = re.compile(r'^CVE-\d{4}-\d{4,}$')
_SPLIT = re.compile(r'[;,\s]+')
_CONSTRAINT = re.compile(r'^(>=|<=|>|<|==|=)?\s*([0-9A-Za-z][0-9A-Za-z.\-+_:~]*)$')


class RecordError(ValueError):
    """One record is not valid; the message names the field (no secret)."""


class DeliveryError(Exception):
    """The delivery cannot proceed at all (message shown to administrators)."""


@dataclass
class Delivery:
    target: str
    received: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped: int = 0
    duplicate: int = 0
    errors: list = field(default_factory=list)     # [(n, field, message, value)], first MAX_ROW_ERRORS
    written: dict = field(default_factory=dict)    # per customer (inventory / scanner) or {'store': ...}
    error: str = ''                                # a store failure that stopped part of the delivery

    def add_error(self, n, fld, message, value=''):
        if len(self.errors) < MAX_ROW_ERRORS:
            self.errors.append((n, str(fld)[:120], str(message)[:500], str(value or '')[:120]))

    def as_dict(self):
        return {'target': self.target, 'received': self.received, 'created': self.created,
                'updated': self.updated, 'unchanged': self.unchanged, 'failed': self.failed,
                'skipped': self.skipped, 'duplicate': self.duplicate,
                'errors': [{'record': n, 'field': f, 'message': m} for n, f, m, _v in self.errors],
                'error': self.error}


# --- the adapter interface ----------------------------------------------------------------------------

class Adapter:
    """Base class of a connector adapter. Subclasses set `key`, `name` and
    `targets` and implement `records`; `run` delivers through `deliver`."""
    key = ''
    name = ''
    targets: tuple = ('inventory',)
    mapped = True       # True: raw records go through the connector's field mapping first

    def records(self, connector, checkpoint):   # pragma: no cover - interface
        """Yield the source's records (dicts). Read-only; raise DeliveryError
        when the source cannot be read."""
        raise NotImplementedError

    def run(self, connector, *, run=None, full_sync=True, now=None, dry_run=False):
        """Read the records and deliver them to the connector's target.
        Returns the Delivery; the caller records the run."""
        if connector.target not in self.targets:
            raise DeliveryError(f'{self.name or self.key} does not deliver "{connector.target}" records.')
        raw = list(self.records(connector, dict(connector.checkpoint or {})))
        if self.mapped:
            values, failed = map_records(connector, raw)
        else:
            values, failed = [dict(r) for r in raw], []
        out = deliver(connector, connector.target, values, run, full_sync=full_sync, now=now, dry_run=dry_run)
        for n, message in failed:
            out.failed += 1
            out.add_error(n, 'mapping', message)
        return out


def map_records(connector, records):
    """([values or None per record], [(n, error)]) through the connector's
    field mapping (fixed JSON paths and the fixed transform list). A record
    that fails mapping is None in the list (so record numbers stay stable)."""
    from .mapping import map_record
    from .schedule import effective_mapping
    mapping = effective_mapping(connector)
    if not mapping:
        raise DeliveryError('The connector has no field mapping.')
    out, failed = [], []
    for n, record in enumerate(records, start=1):
        try:
            values, errs = map_record(mapping, record)
        except Exception as exc:   # noqa: BLE001 - a bad record never stops the run
            values, errs = {}, [f'{type(exc).__name__}: {exc}']
        if errs:
            failed.append((n, '; '.join(str(e) for e in errs)))
            out.append(None)
        else:
            out.append(values)
    return out, failed


# --- value helpers ------------------------------------------------------------------------------------

def text(v, limit=300):
    if isinstance(v, list):
        v = ' '.join(str(x) for x in v if x not in (None, ''))
    return ' '.join(str('' if v is None else v).split())[:limit]


def as_list(v, limit=200, item_limit=300):
    if v in (None, ''):
        return []
    if isinstance(v, (list, tuple)):
        items = v
    else:
        items = [p for p in re.split(r'[;\n]+', str(v)) if p.strip()]
        if len(items) == 1 and ',' in items[0] and ' ' not in items[0].strip():
            items = items[0].split(',')
    out = []
    for i in items[:limit]:
        t = text(i, item_limit)
        if t and t not in out:
            out.append(t)
    return out


def cves(v):
    out = []
    for c in as_list(v, 500, 40) if not isinstance(v, str) else [p for p in _SPLIT.split(v) if p]:
        c = c.strip().upper()
        if CVE_RE.match(c) and c not in out:
            out.append(c)
    return out[:200]


def boolean(v, fld):
    if v in (None, ''):
        return None
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    if t in ('1', 'true', 'yes', 'y', 'on'):
        return True
    if t in ('0', 'false', 'no', 'n', 'off'):
        return False
    raise RecordError(f'{fld}: use true or false.')


def score(v, fld='cvss_score'):
    if v in (None, ''):
        return None
    try:
        d = Decimal(str(v).strip()).quantize(Decimal('0.1'))
    except (InvalidOperation, ValueError):
        raise RecordError(f'{fld}: not a number.') from None
    if not Decimal('0') <= d <= Decimal('10'):
        raise RecordError(f'{fld}: between 0 and 10.')
    return d


def when(v, fld):
    """An aware datetime from ISO / the import date formats, None when empty."""
    if v in (None, ''):
        return None
    from datetime import datetime

    from .transforms import _date
    iso = _date(text(v, 60))
    if not iso:
        raise RecordError(f'{fld}: not a date.')
    return datetime.fromisoformat(iso)


def parse_ranges(value):
    """Structured version ranges from text like ">=1.0, <1.4; >=2.0, <2.1"
    (ranges separated by ";", constraints by ","); "=1.2" or "1.2" is that
    one version; "*" is every version. RecordError on anything else."""
    t = text(value, 600)
    if not t:
        return []
    if t == '*':
        return [{'introduced': '0'}]
    out = []
    for part in t.split(';')[:50]:
        r = {}
        for con in [c.strip() for c in part.split(',') if c.strip()][:4]:
            m = _CONSTRAINT.match(con)
            if not m:
                raise RecordError(f'affected_versions: "{con[:40]}" is not a version constraint '
                                  f'(use >=, >, <=, < or = and a version).')
            op, ver = m.group(1) or '=', m.group(2)
            if op in ('>=', '>'):
                r['introduced'] = ver
            elif op == '<':
                r['fixed'] = ver
            elif op == '<=':
                r['last_affected'] = ver
            else:
                r['introduced'], r['last_affected'] = ver, ver
        if r:
            out.append(r)
    return out


# --- canonical records -> store records ---------------------------------------------------------------

def _record_id(values, *fallbacks):
    rid = text(values.get('record_id'), 200)
    for fb in fallbacks:
        if rid:
            break
        rid = text(fb, 200)
    return rid


def advisory_record(values):
    from ..feeds.base import FeedRecord
    cve_list = cves(values.get('cve_ids'))
    rid = _record_id(values, cve_list[0] if cve_list else '')
    if not rid:
        raise RecordError('record_id: an advisory needs an id or a CVE id.')
    title = text(values.get('title'), 300)
    if not title and not cve_list:
        raise RecordError('title: an advisory without a CVE id needs a title.')
    sev = text(values.get('severity'), 20).lower()
    if sev and sev not in SEVERITIES:
        raise RecordError('severity: use critical, high, medium or low.')
    status = text(values.get('status'), 20).lower() or 'published'
    if status not in ('published', 'revised', 'rejected', 'withdrawn'):
        raise RecordError('status: use published, revised, rejected or withdrawn.')
    published = when(values.get('published_at'), 'published_at')
    modified = when(values.get('modified_at'), 'modified_at')
    cvss = score(values.get('cvss_score'))
    affected = []
    vendor, product = text(values.get('vendor'), 200), text(values.get('product'), 300)
    if product:
        fixed = text(values.get('fixed_version'), 80)
        affected.append({'vendor': vendor, 'product': product,
                         'version_ranges': parse_ranges(values.get('affected_versions')),
                         'fixed_versions': [fixed] if fixed else []})
    elif text(values.get('affected_versions'), 10):
        raise RecordError('product: affected versions need the product they apply to.')
    payload = {'cve_ids': cve_list, 'aliases': as_list(values.get('aliases'), 100, 200), 'title': title,
               'description': text(values.get('description'), 10000),
               'remediation': text(values.get('remediation'), 4000), 'vendor': vendor, 'product': product,
               'severity': sev, 'cvss_score': str(cvss) if cvss is not None else '',
               'cvss_vector': text(values.get('cvss_vector'), 200), 'status': status,
               'exploited': bool(boolean(values.get('exploited'), 'exploited')),
               'published_at': published.isoformat() if published else '',
               'modified_at': modified.isoformat() if modified else '',
               'references': as_list(values.get('references'), 50, 1000), 'affected': affected}
    return FeedRecord('advisory', rid, payload)


def news_record(values):
    from ..feeds.base import FeedRecord
    from ..intel import sanitize
    url = sanitize.safe_url(text(values.get('url'), 1000))
    if not url:
        raise RecordError('url: an http(s) link is required.')
    headline = sanitize.to_text(values.get('headline'), 500)
    if not headline:
        raise RecordError('headline: required.')
    published = when(values.get('published_at'), 'published_at')
    payload = {'url': url, 'headline': headline, 'summary': sanitize.to_text(values.get('summary'), 600),
               'published_at': published.isoformat() if published else None,
               'cve_ids': cves(values.get('cve_ids')), 'tags': as_list(values.get('tags'), 20, 60)}
    return FeedRecord('news', _record_id(values, url), payload)


def threat_record(values):
    from ..feeds.base import FeedRecord
    from ..models.intel import THREAT_KINDS
    name = text(values.get('threat_name'), 300)
    if not name:
        raise RecordError('threat_name: required.')
    kind = text(values.get('threat_kind'), 40).lower()
    valid = {k for k, _l in THREAT_KINDS} - {'vulnerability'}
    if kind not in valid:
        raise RecordError('threat_kind: one of ' + ', '.join(sorted(valid)) + '.')
    sev = text(values.get('severity'), 20).lower()
    if sev and sev not in SEVERITIES:
        raise RecordError('severity: use critical, high, medium or low.')
    published = when(values.get('published_at'), 'published_at')
    rid = _record_id(values, f'threat:{name.casefold()}')
    vendor, product = text(values.get('vendor'), 200), text(values.get('product'), 300)
    payload = {'title': name, 'description': text(values.get('description'), 10000), 'severity': sev,
               'published_at': published.isoformat() if published else '',
               'references': as_list(values.get('references'), 50, 1000), 'vendor': vendor, 'product': product,
               'threat_kind': kind, 'threat_name': name, 'industries': as_list(values.get('industries'), 20, 60),
               'regions': as_list(values.get('regions'), 20, 60), 'tags': as_list(values.get('tags'), 20, 60),
               'affected': [{'vendor': vendor, 'product': product}] if product else []}
    return FeedRecord('advisory', rid, payload)


def finding_severity(value, cvss=None):
    t = text(value, 20).lower()
    if t in FINDING_SEVERITY_WORDS:
        return FINDING_SEVERITY_WORDS[t]
    if t:
        try:
            n = float(t)
        except ValueError:
            raise RecordError('severity: use critical, high, medium, low or info (or map the values).') from None
        cvss = Decimal(str(n)) if 0 <= n <= 10 else None
        if cvss is None:
            raise RecordError('severity: a number must be a CVSS score between 0 and 10.')
    if cvss is None:
        return 'info'
    return ('critical' if cvss >= 9 else 'high' if cvss >= 7 else 'medium' if cvss >= 4
            else 'low' if cvss > 0 else 'info')


def scanner_finding(values):
    host = text(values.get('host'), 255) or text(values.get('ip_address'), 64)
    if not host:
        raise RecordError('host: a host name or address is required.')
    cve_list = cves(values.get('cve_ids'))
    check = text(values.get('check_id'), 120) or (cve_list[0] if cve_list else '')
    if not check:
        raise RecordError('check_id: a check id (plugin, QID, NVT) or a CVE id is required.')
    title = text(values.get('title'), 500) or check
    cvss = score(values.get('cvss_score'))
    return {'host': host.casefold(), 'host_label': host, 'ip_address': text(values.get('ip_address'), 64),
            'port': text(values.get('port'), 40), 'check_id': check, 'title': title,
            'severity': finding_severity(values.get('severity'), cvss), 'cvss_score': cvss, 'cve_ids': cve_list,
            'solution': text(values.get('solution'), 4000), 'operating_system': text(values.get('operating_system'),
                                                                                       300),
            'observed_at': when(values.get('observed_at'), 'observed_at')}


# --- intelligence sources for connectors ---------------------------------------------------------------

def intel_source_for(connector):
    """The IntelSource the connector's advisories / news / threats are stored
    under (one per connector; created on first use, never fetched by the feed
    scheduler: it stays disabled and has no fetcher)."""
    from ..models import IntelSource
    key = f'conn-{connector.key}'[:60]
    kind = 'news' if connector.target == 'news' else 'custom'
    src, created = IntelSource.objects.get_or_create(key=key, defaults={
        'label': f'{connector.name} ({connector.get_kind_display()})'[:160], 'kind': kind, 'url': '',
        'enabled': False, 'trust_level': 'medium', 'priority': 150, 'poll_interval_minutes': 60 * 24 * 31,
        'note': f'Filled by the "{connector.name}" connector ({connector.get_kind_display()}); nothing is '
                f'downloaded for this source.'})
    return src


# --- delivery -----------------------------------------------------------------------------------------

def _clean(values, target):
    allowed = FIELDS[target]
    out = {}
    for k, v in (values or {}).items():
        if k not in allowed or v is None:
            continue
        out[k] = v if (k in LIST_FIELDS and isinstance(v, list)) or k == 'organization' else (
            v if isinstance(v, list) else str(v).strip())
    return out


def deliver(connector, target, values, run=None, *, full_sync, now=None, dry_run=False, resolve_customer=None,
            adapter_key=None):
    """Validate canonical `values` (a list of dicts; None entries count as
    already failed) and write them to `target`. Returns the Delivery."""
    now = now or timezone.now()
    if target not in TARGETS:
        raise DeliveryError(f'Unknown target "{target}".')
    if target == 'inventory':
        return _deliver_inventory(connector, values, run, full_sync=full_sync, now=now, dry_run=dry_run,
                                  resolve_customer=resolve_customer, adapter_key=adapter_key)
    if target == 'scanner':
        raise DeliveryError('Scanner findings are imported from scanner export files (119.23).')
    return deliver_intel(connector, target, values, now=now, dry_run=dry_run)


def deliver_intel(connector, target, values, *, now=None, dry_run=False):
    """Advisories, news and non-CVE threats (install-wide intelligence)."""
    from ..feeds import rss
    from ..intel import store, threats_noncve
    now = now or timezone.now()
    out = Delivery(target=target, received=len(values))
    if connector.organization_id:
        raise DeliveryError('Advisories, news and threats are install-wide: use an MSP-wide connector.')
    build = {'advisory': advisory_record, 'news': news_record, 'threat': threat_record}[target]
    records, seen = [], set()
    for n, v in enumerate(values, start=1):
        if v is None:
            continue
        try:
            rec = build(_clean(v, target))
        except RecordError as exc:
            out.failed += 1
            out.add_error(n, str(exc).split(':', 1)[0], str(exc))
            continue
        if rec.source_record_id in seen:
            out.duplicate += 1
            continue
        seen.add(rec.source_record_id)
        records.append(rec)
    if dry_run or not records:
        out.written = {'store': {'records': len(records), 'dry_run': dry_run}}
        return out
    source = intel_source_for(connector)
    if target == 'news':
        new, updated, failed = rss.store_news(source, records, now=now)
        out.created, out.updated, out.failed = new, updated, out.failed + failed
        out.unchanged = max(0, len(records) - new - updated - failed)
    else:
        res = store.ingest(source, records, now=now)
        out.created, out.updated, out.unchanged = res.new, res.updated, res.unchanged
        out.failed += res.failed
        out.skipped += res.skipped
        for e in res.errors[:20]:
            out.add_error(0, 'record', e)
        if not res.ok:
            out.error = res.error
        if target == 'threat' and res.committed:
            threats_noncve.apply_records(source, records, now=now)
    from ..models import IntelSource
    IntelSource.objects.filter(pk=source.pk).update(
        last_attempt_at=now, last_success_at=now if not out.error else source.last_success_at,
        last_error=out.error[:2000], imported_count=source.imported_count + out.created,
        updated_count=source.updated_count + out.updated)
    out.written = {'store': {'source': source.key, 'created': out.created, 'updated': out.updated}}
    return out


def _deliver_inventory(connector, values, run, *, full_sync, now, dry_run, resolve_customer, adapter_key):
    from datetime import timezone as dt_timezone

    from django.utils.dateparse import parse_datetime

    from ..models.inventory import OBSERVATION_KINDS
    from . import schedule
    out = Delivery(target='inventory', received=len(values))
    explicit_ids = resolve_customer is not None     # only the ingestion API passes customer ids
    resolve_customer = resolve_customer or schedule._customer_resolver(connector)
    kinds = {k for k, _l in OBSERVATION_KINDS}
    rows, seen = {}, set()
    for n, raw in enumerate(values, start=1):
        if raw is None:
            continue
        v = _clean(raw, 'inventory')
        if not explicit_ids:
            v.pop('organization', None)     # a mapped record never names a customer id directly
        v = {k: (text(x, 300) if k != 'organization' else x) for k, x in v.items()}
        if not v.get('product'):
            out.failed += 1
            out.add_error(n, 'product', 'No product value.')
            continue
        kind = v.get('kind') or schedule.DEFAULT_KIND
        if kind not in kinds:
            out.failed += 1
            out.add_error(n, 'kind', 'Unknown kind (use os, software, firmware, hardware, patch_installed, '
                                     'patch_missing, protection or service).', kind)
            continue
        v['kind'] = kind
        org_id = resolve_customer(v.get('organization') if 'organization' in v else v.get('customer', ''))
        if org_id is None:
            out.skipped += 1
            out.add_error(n, 'customer', 'Customer not resolved by the mapping rules; skipped.',
                          v.get('customer', '') or v.get('organization', ''))
            continue
        record_id = v.get('record_id') or v.get('serial') or v.get('hostname')
        if not record_id:
            out.failed += 1
            out.add_error(n, 'record_id', 'No record id, serial number or host name.')
            continue
        v['record_id'] = record_id
        dedup = (org_id, record_id, kind, v.get('vendor', '').casefold(), v['product'].casefold())
        if dedup in seen:
            out.duplicate += 1
            continue
        seen.add(dedup)
        rows.setdefault(org_id, []).append((n, v))

    adapter_key = adapter_key or f'connector:{connector.pk}'
    fresh = now + (timedelta(minutes=connector.schedule_minutes * 3) if connector.kind == 'rest'
                   and connector.schedule_minutes else timedelta(days=schedule.WEBHOOK_FRESH_DAYS))
    for org_id, entries in rows.items():
        by_name, by_serial = schedule._asset_index(org_id, {v.get('hostname', '') for _n, v in entries} - {''},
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
            out.written[org_id] = schedule.write_inventory(org_id, adapter_key, items, full_sync=full_sync, now=now)
        else:
            out.written[org_id] = {'facts': len(items), 'dry_run': True}
    out.created = sum(int(w.get('created', 0)) for w in out.written.values())
    out.updated = sum(int(w.get('superseded', 0)) + int(w.get('refreshed', 0)) for w in out.written.values())
    out.unchanged = sum(int(w.get('unchanged', 0)) for w in out.written.values())
    return out


# --- scanner findings (119.23) ------------------------------------------------------------------------

def scanner_key(connector):
    return f'scanner.{connector.key}'[:60]


@transaction.atomic
def write_scanner_findings(connector, org_id, findings, *, now=None, run=None, full_sync=True):
    """Upsert one customer's findings of one import source. A complete export
    (`full_sync`) marks the source's open findings it no longer contains as
    no longer reported (kept). Operating systems the scanner identified are
    written to the technology inventory through the 119.5 writer. Returns
    counts."""
    from ..models import ScannerFinding
    from . import schedule
    now = now or timezone.now()
    source = connector.key[:60]
    key_of = (lambda f: (f['host'], f['check_id'], f['port']))
    wanted = {}
    for f in findings:
        wanted[key_of(f)] = f
    existing = {(r.host, r.check_id, r.port): r for r in ScannerFinding.objects.filter(
        organization_id=org_id, source_key=source)}
    create, update = [], []
    counts = {'created': 0, 'updated': 0, 'unchanged': 0, 'resolved': 0, 'reopened': 0}
    fields = ('title', 'severity', 'cvss_score', 'cve_ids', 'solution', 'operating_system', 'ip_address', 'asset_id')
    for k, f in wanted.items():
        seen = f.get('observed_at') or now
        row = existing.pop(k, None)
        vals = {'title': f['title'], 'severity': f['severity'], 'cvss_score': f['cvss_score'],
                'cve_ids': f['cve_ids'], 'solution': f['solution'], 'operating_system': f['operating_system'],
                'ip_address': f['ip_address'], 'asset_id': f.get('asset_id')}
        if row is None:
            create.append(ScannerFinding(organization_id=org_id, connector=connector, source_key=source,
                                         scanner=f.get('scanner', '')[:40], host=f['host'][:255],
                                         check_id=f['check_id'], port=f['port'], first_seen_at=seen,
                                         last_seen_at=seen, state='open', run=run, **vals))
            continue
        changed = any(getattr(row, x) != vals[x] for x in fields) or row.state != 'open'
        if row.state != 'open':
            counts['reopened'] += 1
        for x, val in vals.items():
            setattr(row, x, val)
        row.state, row.resolved_at, row.last_seen_at, row.run = 'open', None, max(seen, row.last_seen_at), run
        update.append(row)
        counts['updated' if changed else 'unchanged'] += 1
    if create:
        ScannerFinding.objects.bulk_create(create, batch_size=500)
        counts['created'] = len(create)
    if update:
        ScannerFinding.objects.bulk_update(update, list(fields) + ['state', 'resolved_at', 'last_seen_at', 'run'],
                                           batch_size=500)
    if full_sync:
        gone = [r.pk for r in existing.values() if r.state == 'open']
        if gone:
            ScannerFinding.objects.filter(pk__in=gone).update(state='resolved', resolved_at=now)
        counts['resolved'] = len(gone)
    if create or update or counts.get('resolved'):
        # 119.23: open findings are correlation evidence (ti_impact): re-assess the customer after the commit.
        from django.db import transaction as _tx

        from .. import ti_reassess
        _tx.on_commit(lambda: ti_reassess.request_customer(org_id, 'scanner findings imported'))
    # The scanner's operating system per host feeds the inventory (one fact per host).
    items, hosts = [], set()
    for f in wanted.values():
        if f['operating_system'] and f['host'] not in hosts:
            hosts.add(f['host'])
            items.append({'organization_id': org_id, 'kind': 'os', 'source_record_id': f'host:{f["host"]}'[:200],
                          'fingerprint': f'os|{f["operating_system"]}'.casefold(), 'vendor': '',
                          'product': f['operating_system'], 'asset_id': f.get('asset_id'),
                          'subject_label': f.get('host_label', f['host']), 'source': 'import',
                          'observed_at': f.get('observed_at'), 'last_sync_at': now,
                          'fresh_until': now + timedelta(days=30), 'confidence': 50,
                          'evidence_reference': f'Scanner import "{connector.name}"', 'source_label': connector.name})
    if items or full_sync:
        counts['inventory'] = schedule.write_inventory(org_id, scanner_key(connector), items, full_sync=full_sync,
                                                       now=now)
    return counts
