"""119.20 Field mapping for file imports: targets, suggestions, validation,
customer and asset mapping, and the dry run.

A mapping is data (spec 5: "no arbitrary executable code"):

    {"version": 1,
     "fields": {"<target>": {"source": "<column>", "transforms": [{"op": "trim"}, ...]}, ...},
     "options": {"records_path": "", "record_element": "", "fresh_days": 30}}

Targets are the Clientst0r fields in `TARGETS`; transforms come from the
fixed table in `transforms.OPS`. Customer mapping is always explicit
(`customer_rules`): one fixed customer, or a column whose values are mapped
one by one to customers the importing user may manage. A value nobody mapped
is a row error, never a guess. Asset mapping links a row to an existing
documented asset of that customer only when exactly one asset has that
host name (or serial number); otherwise the row keeps its own label.

`evaluate(parsed, mapping, customer_rules, asset_rule, allowed_org_ids)` runs
the whole import without writing anything (the dry run) and returns the
facts per customer, validation errors, duplicates and counts; the commit
writes exactly what the dry run computed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import ValidationError

from . import transforms as T

MAPPING_VERSION = 1
MAX_ERRORS_KEPT = 500
PREVIEW_ROWS = 20
MAX_CUSTOMER_VALUES = 300

# key -> (label, help, header aliases used for suggestions)
TARGETS = {
    'customer': ('Customer', 'Used by customer mapping when customers are taken from a column.',
                 ('customer', 'customer_name', 'client', 'client_name', 'company', 'company_name', 'organization',
                  'organisation', 'org', 'tenant', 'tenant_name', 'account', 'account_name')),
    'record_id': ('Source record id', 'The device id in the other tool; keeps re-imports stable.',
                  ('id', 'device_id', 'record_id', 'agent_id', 'asset_id', 'uuid', 'guid', 'endpoint_id')),
    'asset_hostname': ('Asset hostname', '',
                       ('hostname', 'device_hostname', 'host_name', 'computer_name', 'computer', 'device_name',
                        'machine_name', 'host', 'device', 'endpoint', 'endpoint_name', 'system_name')),
    'asset_serial': ('Serial number', '', ('serial', 'serial_number', 'serialnumber', 'service_tag', 'sn')),
    'manufacturer': ('Manufacturer', '', ('manufacturer', 'vendor', 'make', 'brand', 'hardware_vendor')),
    'hardware_model': ('Hardware model', '', ('model', 'product_model', 'hardware_model', 'device_model',
                                              'system_model')),
    'firmware_version': ('Firmware version', '', ('firmware', 'firmware_version', 'bios_version', 'bios',
                                                  'fw_version')),
    'operating_system': ('Operating system', '', ('operating_system', 'os', 'os_name', 'platform',
                                                  'operatingsystem')),
    'os_version': ('OS version', '', ('os_version', 'osversion', 'operating_system_version', 'version')),
    'os_build': ('OS build', '', ('build_number', 'os_build', 'build', 'osbuild')),
    'software': ('Software inventory', 'A list (JSON array, or split a cell with the "Split" transform); '
                 'a version at the end of an entry is recognised.',
                 ('installed_apps', 'installed_software', 'software', 'applications', 'apps', 'programs')),
    'software_vendor': ('Software publisher', 'For exports with one row per installed product.',
                        ('publisher', 'software_vendor', 'software_publisher', 'app_vendor')),
    'software_name': ('Software name', 'For exports with one row per installed product.',
                      ('software_name', 'application', 'application_name', 'app_name', 'program', 'product_name')),
    'software_version': ('Software version', '', ('software_version', 'application_version', 'app_version',
                                                  'product_version')),
    'patches_installed': ('Installed updates', 'Update ids (KB numbers); a list or a separated cell.',
                          ('installed_updates', 'installed_patches', 'patches_installed', 'installed_kbs')),
    'patches_missing': ('Missing updates', 'Update ids (KB numbers); a list or a separated cell.',
                        ('missing_updates', 'missing_patches', 'patches_missing', 'missing_kbs', 'pending_patches')),
    'patch_status': ('Patch status', 'Kept as evidence on the operating system fact.',
                     ('patch_status', 'patching_status', 'update_status', 'patch_state')),
    'protection_product': ('Endpoint protection product', '',
                           ('antivirus', 'av_product', 'edr', 'edr_product', 'protection_product',
                            'security_product', 'endpoint_protection')),
    'protection_version': ('Endpoint protection version', '', ('av_version', 'edr_version', 'agent_version',
                                                               'protection_version')),
    'protection_state': ('Endpoint protection state', 'Kept as evidence on the protection fact.',
                         ('security_status', 'protection_status', 'av_status', 'edr_status', 'protection_state')),
    'observed_at': ('Last seen', 'A date; use the "Parse a date" transform.',
                    ('last_seen', 'last_contact', 'last_check_in', 'last_checkin', 'last_seen_at', 'last_sync',
                     'observed_at', 'last_reported')),
}
LIST_TARGETS = ('software', 'patches_installed', 'patches_missing')
KEY_TARGETS = ('record_id', 'asset_serial', 'asset_hostname')
FACT_TARGETS = ('hardware_model', 'firmware_version', 'operating_system', 'software', 'software_name',
                'patches_installed', 'patches_missing', 'protection_product')
ASSET_RULES = (('none', 'Do not link to documented assets'), ('hostname', 'Link by host name'),
               ('serial', 'Link by serial number'), ('hostname_or_serial', 'Serial number, then host name'))

_NON = re.compile(r'[^a-z0-9]+')


def norm_header(text):
    return _NON.sub('_', str(text or '').lower()).strip('_')


def suggest(headers):
    """{target: column} from header names: an exact alias first, then a
    header containing an alias word. Each column is suggested once; a
    suggestion is only a starting point the administrator confirms."""
    normed = {h: norm_header(h) for h in headers}
    out, used = {}, set()
    for exact in (True, False):
        for target, (_l, _h, aliases) in TARGETS.items():
            if target in out:
                continue
            for h, n in normed.items():
                if h in used:
                    continue
                hit = n in aliases if exact else any(len(a) > 3 and (n.startswith(a + '_') or n.endswith('_' + a))
                                                     for a in aliases)
                if hit:
                    out[target] = h
                    used.add(h)
                    break
    return out


# --- validation -----------------------------------------------------------------------------------

def validate(mapping, headers=None):
    """The cleaned mapping or ValidationError (unknown targets, columns not in
    the file, transforms outside the fixed list, no key column, no fact)."""
    if not isinstance(mapping, dict):
        raise ValidationError('The mapping is not valid.')
    fields_in = mapping.get('fields') or {}
    if not isinstance(fields_in, dict):
        raise ValidationError('The mapping is not valid.')
    out = {}
    for target, spec in fields_in.items():
        if target not in TARGETS:
            raise ValidationError(f'Unknown field "{str(target)[:40]}".')
        if not isinstance(spec, dict):
            raise ValidationError(f'{TARGETS[target][0]}: not valid.')
        source = str(spec.get('source') or '').strip()
        if not source:
            continue
        if len(source) > 200 or (headers is not None and source not in headers):
            raise ValidationError(f'{TARGETS[target][0]}: the column "{source[:60]}" is not in the file.')
        try:
            chain = T.validate_chain(spec.get('transforms'))
        except ValidationError as exc:
            raise ValidationError(f'{TARGETS[target][0]}: {"; ".join(exc.messages)}') from None
        out[target] = {'source': source, 'transforms': chain}
    if not any(t in out for t in KEY_TARGETS):
        raise ValidationError('Map at least one of: source record id, serial number or asset hostname.')
    if not any(t in out for t in FACT_TARGETS):
        raise ValidationError('Map at least one technology field (hardware model, firmware, operating system, '
                              'software, updates or endpoint protection).')
    opts = mapping.get('options') or {}
    try:
        fresh = int(opts.get('fresh_days') or 30)
    except (TypeError, ValueError):
        raise ValidationError('Fresh for: a number of days.') from None
    if not 1 <= fresh <= 365:
        raise ValidationError('Fresh for: between 1 and 365 days.')
    return {'version': MAPPING_VERSION, 'fields': out,
            'options': {'records_path': str(opts.get('records_path') or '')[:200],
                        'record_element': str(opts.get('record_element') or '')[:100],
                        'fresh_days': fresh}}


def customer_key(value):
    return ' '.join(str(value or '').split()).casefold()[:200]


def validate_customer_rules(rules, allowed_org_ids):
    """{'mode': 'fixed', 'organization_id': n} or {'mode': 'column',
    'values': {customer key: org id}}. Every customer must be one the user
    may manage; nothing is inferred."""
    from core.models import Organization
    if not isinstance(rules, dict) or rules.get('mode') not in ('fixed', 'column'):
        raise ValidationError('Choose how rows are assigned to customers.')

    def ok(pk):
        try:
            pk = int(pk)
        except (TypeError, ValueError):
            return None
        if allowed_org_ids is not None and pk not in allowed_org_ids:
            return None
        return pk
    if rules['mode'] == 'fixed':
        pk = ok(rules.get('organization_id'))
        if pk is None or not Organization.objects.filter(pk=pk).exists():
            raise ValidationError('Choose the customer these rows belong to.')
        return {'mode': 'fixed', 'organization_id': pk}
    values = {}
    for k, v in (rules.get('values') or {}).items():
        if v in (None, ''):
            continue
        pk = ok(v)
        if pk is None:
            raise ValidationError('A customer value is mapped to a customer you cannot manage.')
        values[customer_key(k)] = pk
    if values:
        existing = set(Organization.objects.filter(pk__in=set(values.values())).values_list('pk', flat=True))
        if set(values.values()) - existing:
            raise ValidationError('A mapped customer no longer exists.')
    return {'mode': 'column', 'values': values}


# --- evaluation (dry run) ---------------------------------------------------------------------------

@dataclass
class RowError:
    row: int
    field: str
    message: str
    excerpt: str = ''


@dataclass
class Evaluation:
    rows_total: int = 0
    rows_ok: int = 0
    rows_failed: int = 0
    rows_duplicate: int = 0
    rows_skipped: int = 0
    facts_by_org: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    error_count: int = 0
    preview: list = field(default_factory=list)
    per_org: dict = field(default_factory=dict)      # org id -> {'rows': n, 'facts': n, 'linked': n}
    catalog: dict = field(default_factory=dict)      # {'matched': n, 'unmatched': n}
    customer_values: list = field(default_factory=list)   # distinct values of the customer column
    asset_ambiguous: int = 0

    def add_error(self, row, fld, message, excerpt=''):
        self.error_count += 1
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(RowError(row, fld, message[:500], excerpt[:200]))

    def summary(self):
        return {'rows_total': self.rows_total, 'rows_ok': self.rows_ok, 'rows_failed': self.rows_failed,
                'rows_duplicate': self.rows_duplicate, 'rows_skipped': self.rows_skipped,
                'facts': sum(len(v) for v in self.facts_by_org.values()), 'errors': self.error_count,
                'per_org': {str(k): v for k, v in self.per_org.items()}, 'catalog': self.catalog,
                'asset_ambiguous': self.asset_ambiguous}


def distinct_customer_values(parsed, mapping):
    spec = (mapping.get('fields') or {}).get('customer')
    if not spec:
        return []
    seen = {}
    for r in parsed.rows:
        v = T.apply_chain(r.get(spec['source'], ''), spec.get('transforms'))
        v = ' '.join((v[0] if isinstance(v, list) and v else v if isinstance(v, str) else '').split())
        if v and customer_key(v) not in seen:
            seen[customer_key(v)] = v
            if len(seen) >= MAX_CUSTOMER_VALUES:
                break
    return sorted(seen.values(), key=str.casefold)


def _scalar(v):
    if isinstance(v, list):
        return ' '.join(str(x) for x in v if x)[:T.MAX_VALUE]
    return ' '.join(str(v or '').split())


def _as_list(v):
    if isinstance(v, list):
        return [' '.join(str(x).split()) for x in v if str(x).strip()]
    v = ' '.join(str(v or '').split())
    return [v] if v else []


def _asset_index(org_ids, rule):
    """{(org, 'h'|'s', value): asset id or None (ambiguous)} for the
    customers in the file, one query."""
    if rule == 'none' or not org_ids:
        return {}
    from assets.models import Asset
    idx = {}

    def put(key, pk):
        idx[key] = None if key in idx and idx[key] != pk else pk
    for pk, org, name, host, serial in Asset.objects.filter(organization_id__in=org_ids).values_list(
            'pk', 'organization_id', 'name', 'hostname', 'serial_number'):
        if rule in ('hostname', 'hostname_or_serial'):
            names = {n.strip().casefold() for n in (name or '', host or '') if n and n.strip()}
            if host and '.' in host:
                names.add(host.split('.', 1)[0].strip().casefold())
            for n in names:
                put((org, 'h', n), pk)
        if rule in ('serial', 'hostname_or_serial') and serial and serial.strip():
            put((org, 's', serial.strip().casefold()), pk)
    return idx


def evaluate(parsed, mapping, customer_rules, asset_rule, allowed_org_ids, *, now=None, with_catalog=True):
    """Run the import without writing. `mapping` and `customer_rules` must be
    validated. Rows for a customer outside `allowed_org_ids` fail."""
    from django.utils import timezone
    now = now or timezone.now()
    ev = Evaluation(rows_total=len(parsed.rows))
    fields = mapping['fields']
    fresh_days = mapping['options']['fresh_days']
    values = customer_rules.get('values', {}) if customer_rules.get('mode') == 'column' else {}
    resolved = []
    seen_keys = {}
    for i, raw in enumerate(parsed.rows, start=2 if parsed.format in ('csv', 'xlsx') else 1):
        row = {}
        for target, spec in fields.items():
            row[target] = T.apply_chain(raw.get(spec['source'], ''), spec['transforms'])
        # customer
        if customer_rules['mode'] == 'fixed':
            org_id = customer_rules['organization_id']
        else:
            cv = _scalar(row.get('customer', ''))
            if not cv:
                ev.rows_failed += 1
                ev.add_error(i, 'customer', 'No customer in this row.')
                continue
            org_id = values.get(customer_key(cv))
            if org_id is None:
                ev.rows_failed += 1
                ev.add_error(i, 'customer', f'The customer value "{cv[:80]}" is not mapped to a customer.', cv)
                continue
        if allowed_org_ids is not None and org_id not in allowed_org_ids:
            ev.rows_failed += 1
            ev.add_error(i, 'customer', 'This row belongs to a customer you cannot manage.')
            continue
        # key
        serial, host = _scalar(row.get('asset_serial', '')), _scalar(row.get('asset_hostname', ''))
        rec = _scalar(row.get('record_id', ''))
        record = (f'id:{rec}' if rec else f'serial:{serial.casefold()}' if serial else
                  f'host:{host.casefold()}' if host else '')[:200]
        if not record:
            ev.rows_failed += 1
            ev.add_error(i, 'record_id', 'No record id, serial number or host name in this row.')
            continue
        if (org_id, record) in seen_keys:
            ev.rows_duplicate += 1
            ev.add_error(i, 'record_id', f'Same record as row {seen_keys[(org_id, record)]}; skipped.', record)
            continue
        seen_keys[(org_id, record)] = i
        # date
        observed = ''
        if 'observed_at' in row and _scalar(row['observed_at']):
            observed = T._date(_scalar(row['observed_at']))
            if not observed:
                ev.add_error(i, 'observed_at', 'Last seen is not a date; the import time is used.',
                             _scalar(row['observed_at']))
        resolved.append((i, org_id, record, serial, host, observed, row))

    org_ids = {r[1] for r in resolved}
    assets = _asset_index(org_ids, asset_rule)
    for i, org_id, record, serial, host, observed, row in resolved:
        asset_id = None
        if asset_rule in ('serial', 'hostname_or_serial') and serial:
            asset_id = assets.get((org_id, 's', serial.casefold()))
            if asset_id is None and (org_id, 's', serial.casefold()) in assets:
                ev.asset_ambiguous += 1
        if asset_id is None and asset_rule in ('hostname', 'hostname_or_serial') and host:
            asset_id = assets.get((org_id, 'h', host.casefold()))
            if asset_id is None and (org_id, 'h', host.casefold()) in assets:
                ev.asset_ambiguous += 1
        facts = _facts(row, record, host or serial, asset_id, observed, now + timedelta(days=fresh_days))
        if not facts:
            ev.rows_skipped += 1
            ev.add_error(i, '', 'No technology value in this row; nothing to import.')
            continue
        ev.rows_ok += 1
        ev.facts_by_org.setdefault(org_id, []).extend(facts)
        st = ev.per_org.setdefault(org_id, {'rows': 0, 'facts': 0, 'linked': 0})
        st['rows'] += 1
        st['facts'] += len(facts)
        st['linked'] += 1 if asset_id else 0
        if len(ev.preview) < PREVIEW_ROWS:
            ev.preview.append({'row': i, 'organization_id': org_id, 'record': record, 'asset_id': asset_id,
                               'facts': [{k: v for k, v in f.items() if k not in ('fresh_until', 'record')}
                                         for f in facts[:12]],
                               'more': max(0, len(facts) - 12)})
    if with_catalog and ev.facts_by_org:
        ev.catalog = _catalog_counts(ev.facts_by_org)
    return ev


def _facts(row, record, subject, asset_id, observed, fresh_until):
    base = {'record': record, 'subject': subject[:200], 'asset_id': asset_id, 'observed_at': observed,
            'fresh_until': fresh_until}
    out = []
    vendor = _scalar(row.get('manufacturer', ''))
    model = _scalar(row.get('hardware_model', ''))
    if model:
        out.append(dict(base, kind='hardware', vendor=vendor, product=model))
    fw = _scalar(row.get('firmware_version', ''))
    if fw:
        out.append(dict(base, kind='firmware', vendor=vendor, product=model or 'Firmware', version=fw))
    os_name = _scalar(row.get('operating_system', ''))
    prot = _scalar(row.get('protection_product', ''))
    state = _scalar(row.get('protection_state', ''))
    if os_name:
        notes = []
        if _scalar(row.get('patch_status', '')):
            notes.append(f"Patch status: {_scalar(row.get('patch_status', ''))}")
        if state and not prot:     # protection state without a product name: evidence on the device
            notes.append(f'Endpoint protection: {state}')
        out.append(dict(base, kind='os', product=os_name, version=_scalar(row.get('os_version', '')),
                        build=_scalar(row.get('os_build', '')), evidence='; '.join(notes)[:500]))
    from ..catalog.normalize import extract_version
    for entry in _as_list(row.get('software', ''))[:T.MAX_LIST]:
        name, ver = extract_version(entry)
        name = ' '.join(name.split()) or entry
        out.append(dict(base, kind='software', product=name[:300], version=ver))
    sw = _scalar(row.get('software_name', ''))
    if sw:
        out.append(dict(base, kind='software', vendor=_scalar(row.get('software_vendor', '')), product=sw,
                        version=_scalar(row.get('software_version', ''))))
    from ..catalog.normalize import normalize_update_id
    for target, kind in (('patches_installed', 'patch_installed'), ('patches_missing', 'patch_missing')):
        for kb in _as_list(row.get(target, ''))[:T.MAX_LIST]:
            out.append(dict(base, kind=kind, product=normalize_update_id(kb)))
    if prot:
        out.append(dict(base, kind='protection', product=prot, version=_scalar(row.get('protection_version', '')),
                        evidence=f'State: {state}'[:500] if state else ''))
    return out


def _catalog_counts(facts_by_org):
    """How many product facts the catalog identifies (no write; review queue
    entries are only recorded by the writer at commit)."""
    from ..catalog import resolver
    items = [(f.get('vendor', ''), f.get('product', ''), f.get('version', ''))
             for facts in facts_by_org.values() for f in facts
             if f['kind'] not in ('patch_installed', 'patch_missing')]
    matched = sum(1 for m in resolver.resolve_many(items, suggest=False) if m.deterministic)
    return {'matched': matched, 'unmatched': len(items) - matched}
