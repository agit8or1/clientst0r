"""119.21 Existing SIEM and security vendor webhooks as connector sources
(`ConnectorDefinition.kind == 'alerts'`).

The SIEM receivers (`security_alerts.SIEMWebhookEndpoint`: CEF, JSON,
syslog) and the security vendor connections
(`security_alerts.SecurityVendorConnection`) already authenticate their
senders and store each event as a `SecurityAlert`. An "alerts" connector
reads those stored rows (local data: nothing is fetched, no new receiver is
opened) and delivers what they say about the reporting device through the
119.20 mapping and the 119.22 adapter SDK into the technology inventory.
CEF names the reporting product in its header (vendor, product, product
version), so a firewall or appliance that forwards to a SIEM receiver shows
its firmware or software version per host.

Rules:

* targets: the technology inventory only. Alerts are customer data; they
  never become install-wide advisories, news or threat records;
* customer: the alert's own customer (`client_org`, else the receiver's or
  connection's pinned customer), as the receivers resolved it; a customer
  connector reads only its customer's alerts; an alert without a customer is
  skipped with a row error, never guessed;
* incremental: the checkpoint keeps the last alert id read; at most
  `max_records` alerts per run; a delivery is never a snapshot, so facts of
  hosts that send no new alert are carried forward (and age into stale);
* options: `siem_endpoints` and `vendor_connections` (ids, at least one),
  `max_records` 1-5000 (default 2000);
* nothing of the alert payload is logged; a record carries at most
  RAW_MAX_BYTES of the stored payload for the mapping.

Each record (a dict) has the fields `alert_id`, `record_id` (the host, else
the alert id), `hostname`, `vendor`, `product`, `version`, `kind`
(`firmware` for a firewall connection, `protection` for an EDR / antivirus
connection, else `software`), `title`, `severity`, `observed_at`, `source`
(`siem` or `vendor`), `source_name` and `raw` (the stored payload, bounded).
Without its own mapping the connector uses `DEFAULT_MAPPING` (those fields
one to one); records without a product are refused by the inventory writer
as row errors.
"""
from __future__ import annotations

import json

DEFAULTS = {'siem_endpoints': [], 'vendor_connections': [], 'max_records': 2000}
MAX_RECORDS = (1, 5000)
MAX_IDS = 100
RAW_MAX_BYTES = 16 * 1024
TARGETS = ('inventory',)
DEFAULT_MAPPING = {'version': 1, 'fields': {
    'record_id': 'record_id', 'hostname': 'hostname', 'vendor': 'vendor', 'product': 'product',
    'version': 'version', 'kind': 'kind', 'observed_at': 'observed_at'}}
KIND_FOR_CATEGORY = {'firewall': 'firmware', 'edr': 'protection', 'av': 'protection'}


def _one_id(v, label):
    try:
        n = int(str(v).strip())
    except ValueError:
        raise ValueError(f'{label}: "{str(v)[:20]}" is not an id.') from None
    if n < 1:
        raise ValueError(f'{label}: "{n}" is not an id.')
    return n


def _ids(value, label):
    if value in (None, ''):
        return []
    if isinstance(value, str):
        value = [v for v in value.replace(';', ',').split(',') if v.strip()]
    if not isinstance(value, (list, tuple)) or len(value) > MAX_IDS:
        raise ValueError(f'{label}: a list of at most {MAX_IDS} ids.')
    out = []
    for v in value:
        n = _one_id(v, label)
        if n not in out:
            out.append(n)
    return out


def _check_exist(out, organization_id):
    from security_alerts.models import SecurityVendorConnection, SIEMWebhookEndpoint
    for ids, model, label in ((out['siem_endpoints'], SIEMWebhookEndpoint, 'SIEM receiver'),
                              (out['vendor_connections'], SecurityVendorConnection, 'security vendor connection')):
        qs = model.objects.filter(pk__in=ids)
        found = dict(qs.values_list('pk', 'client_org_id'))
        missing = [i for i in ids if i not in found]
        if missing:
            raise ValueError(f'No {label} with id {missing[0]}.')
        if organization_id is not None:
            other = [i for i in ids if found[i] not in (None, organization_id)]
            if other:
                raise ValueError(f'The {label} {other[0]} belongs to another customer.')


def clean_options(options, organization_id=None, check_exists=True):
    """Validated options. ValueError when nothing is selected, a number is
    out of range, or (check_exists) an id names no receiver / connection, or
    one of another customer for a customer connector."""
    raw = dict(options or {})
    out = dict(DEFAULTS)
    out['siem_endpoints'] = _ids(raw.get('siem_endpoints'), 'SIEM receivers')
    out['vendor_connections'] = _ids(raw.get('vendor_connections'), 'Security vendor connections')
    if not out['siem_endpoints'] and not out['vendor_connections']:
        raise ValueError('Choose at least one SIEM receiver or security vendor connection.')
    if raw.get('max_records') not in (None, ''):
        try:
            out['max_records'] = int(raw['max_records'])
        except (TypeError, ValueError):
            raise ValueError('max_records must be a number.') from None
    lo, hi = MAX_RECORDS
    if not lo <= out['max_records'] <= hi:
        raise ValueError(f'max_records must be between {lo} and {hi}.')
    if check_exists:
        _check_exist(out, organization_id)
    return out


def _raw(payload):
    if not isinstance(payload, dict):
        return {}
    try:
        text = json.dumps(payload, default=str)
    except (TypeError, ValueError):
        return {}
    return payload if len(text.encode()) <= RAW_MAX_BYTES else {}


def _customer(alert):
    src = alert.siem_endpoint if alert.siem_endpoint_id else alert.connection
    return alert.client_org_id or getattr(src, 'client_org_id', None)


def _siem_identity(alert, raw):
    vendor = str(raw.get('vendor') or raw.get('vendor_name') or '')[:200]
    product = str(raw.get('product') or raw.get('product_name') or '')[:300]
    version = str(raw.get('product_version') or raw.get('version') or '')[:120]
    return vendor, product, version, 'software', 'siem', alert.siem_endpoint.name if alert.siem_endpoint else ''


def _vendor_identity(alert):
    conn = alert.connection
    label = conn.get_provider_display() if conn else ''
    vendor, product, version = label.split(' ', 1)[0] if label else '', label, ''
    kind = KIND_FOR_CATEGORY.get(getattr(conn, 'category', '') or '', 'software')
    return vendor, product, version, kind, 'vendor', conn.name if conn else ''


def to_record(alert):
    raw = _raw(alert.raw_payload)
    if alert.siem_endpoint_id:
        vendor, product, version, kind, source, name = _siem_identity(alert, raw)
    else:
        vendor, product, version, kind, source, name = _vendor_identity(alert)
    host = (alert.asset_hint or '').strip()[:200]
    return {'alert_id': alert.pk, 'record_id': host or f'alert-{alert.pk}', 'hostname': host,
            'vendor': vendor, 'product': product, 'version': version, 'kind': kind, 'title': alert.title[:300],
            'severity': alert.severity, 'observed_at': alert.seen_at.isoformat() if alert.seen_at else '',
            'source': source, 'source_name': name[:120], 'raw': raw}


def pull(connector, checkpoint):
    """(records, customer ids per record, last alert id read, truncated) of
    the alerts after the checkpoint (oldest first)."""
    from django.db.models import Q

    from security_alerts.models import SecurityAlert
    opts = clean_options(connector.options, connector.organization_id, check_exists=False)
    after = int((checkpoint or {}).get('after_alert_id') or 0)
    cond = Q()
    if opts['siem_endpoints']:
        cond |= Q(siem_endpoint_id__in=opts['siem_endpoints'])
    if opts['vendor_connections']:
        cond |= Q(connection_id__in=opts['vendor_connections'])
    qs = (SecurityAlert.objects.filter(cond, pk__gt=after)
          .select_related('siem_endpoint', 'connection').order_by('pk'))
    rows = list(qs[:opts['max_records'] + 1])
    truncated = len(rows) > opts['max_records']
    rows = rows[:opts['max_records']]
    records, customers = [], []
    for alert in rows:
        org = _customer(alert)
        if connector.organization_id and org != connector.organization_id:
            continue      # a customer connector never reads another customer's alerts
        records.append(to_record(alert))
        customers.append(org)
    last = rows[-1].pk if rows else after
    return records, customers, last, truncated


def default_mapping(connector):
    return DEFAULT_MAPPING if connector.kind == 'alerts' else {}
