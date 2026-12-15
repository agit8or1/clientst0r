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


# --- other targets (119.20 advisory / news / threat, 119.23 scanner findings) -------------------------------
# key -> (label, help, header aliases). The keys are the adapter SDK's canonical fields (connectors.sdk).
ADVISORY_TARGETS = {
    'record_id': ('Advisory id', 'The id in the source (a CVE id is used when empty); keeps re-imports stable.',
                  ('id', 'advisory_id', 'record_id', 'bulletin_id', 'reference_id', 'advisory')),
    'cve_ids': ('CVE ids', 'One or more CVE ids (a list, or split the cell).',
                ('cve', 'cve_id', 'cve_ids', 'cves', 'cve_list', 'cve_number')),
    'aliases': ('Other ids', 'Other identifiers of the same advisory.', ('aliases', 'alias', 'other_ids', 'ghsa_id')),
    'title': ('Title', '', ('title', 'name', 'advisory_title', 'vulnerability_name', 'subject')),
    'description': ('Description', '', ('description', 'details', 'summary', 'synopsis', 'overview')),
    'remediation': ('Remediation', '', ('remediation', 'solution', 'fix', 'workaround', 'recommendation')),
    'vendor': ('Vendor', '', ('vendor', 'manufacturer', 'publisher', 'vendor_name')),
    'product': ('Product', '', ('product', 'product_name', 'software', 'application', 'affected_product')),
    'affected_versions': ('Affected versions', 'Constraints such as ">=1.0, <1.4"; several ranges separated by ";".',
                          ('affected_versions', 'versions', 'affected_version', 'version_range', 'affected')),
    'fixed_version': ('Fixed version', '', ('fixed_version', 'fixed_in', 'patched_version', 'fixed', 'first_fixed')),
    'severity': ('Severity', 'critical, high, medium or low ("Map values" turns other words into these).',
                 ('severity', 'risk', 'priority', 'criticality', 'impact')),
    'cvss_score': ('CVSS score', '', ('cvss', 'cvss_score', 'cvss3', 'cvss_base_score', 'base_score', 'cvss_v3')),
    'cvss_vector': ('CVSS vector', '', ('cvss_vector', 'vector', 'cvss_vector_string')),
    'exploited': ('Known exploited', 'true or false.', ('exploited', 'known_exploited', 'kev', 'in_the_wild',
                                                       'actively_exploited')),
    'status': ('Status', 'published, revised, rejected or withdrawn (empty: published).', ('status', 'state')),
    'published_at': ('Published', 'A date ("Parse a date").', ('published', 'published_at', 'release_date',
                                                              'published_date', 'date', 'disclosed')),
    'modified_at': ('Updated', 'A date ("Parse a date").', ('modified', 'modified_at', 'updated', 'updated_at',
                                                           'last_modified', 'last_updated')),
    'references': ('References', 'http(s) links (a list, or split the cell).',
                   ('references', 'links', 'urls', 'reference', 'url', 'link', 'see_also')),
}
NEWS_TARGETS = {
    'record_id': ('Item id', 'Empty: the link identifies the item.', ('id', 'guid', 'item_id', 'record_id')),
    'url': ('Link', 'The article link (http or https).', ('url', 'link', 'article_url', 'href')),
    'headline': ('Headline', '', ('headline', 'title', 'subject', 'name')),
    'summary': ('Summary', 'Shortened to a summary; the article itself is never stored.',
                ('summary', 'description', 'abstract', 'teaser', 'excerpt')),
    'published_at': ('Published', 'A date ("Parse a date").', ('published', 'published_at', 'date', 'pub_date',
                                                              'pubdate')),
    'cve_ids': ('CVE ids', '', ('cve', 'cve_ids', 'cves')),
    'tags': ('Tags', 'A list (or split the cell).', ('tags', 'categories', 'category', 'keywords', 'labels')),
}
THREAT_TARGETS = {
    'record_id': ('Threat id', 'The id in the source; empty: the threat name.', ('id', 'record_id', 'threat_id')),
    'threat_name': ('Threat name', '', ('threat_name', 'name', 'title', 'campaign', 'threat')),
    'threat_kind': ('Threat type', 'campaign, phishing, bec, identity, supply_chain, vendor_compromise, '
                    'rmm_compromise, cloud_incident, vendor_breach, auth_provider_incident, browser_extension, eol, '
                    'update_withdrawn, update_defective, config_recommendation, industry, regional or outage '
                    '("Map values" turns other words into these).', ('threat_kind', 'kind', 'type', 'threat_type',
                                                                     'category')),
    'description': ('Description', '', ('description', 'details', 'summary')),
    'industries': ('Targeted industries', 'A list (or split the cell).', ('industries', 'industry', 'sectors',
                                                                         'sector')),
    'regions': ('Targeted regions', 'A list (or split the cell).', ('regions', 'region', 'countries', 'country',
                                                                   'geography')),
    'tags': ('Tags', '', ('tags', 'labels', 'keywords')),
    'references': ('References', 'http(s) links.', ('references', 'links', 'urls', 'url', 'link')),
    'vendor': ('Vendor', 'A vendor the threat concerns.', ('vendor', 'manufacturer')),
    'product': ('Product', 'A product the threat concerns.', ('product', 'product_name', 'software')),
    'severity': ('Severity', 'critical, high, medium or low; empty: unknown (never low).', ('severity', 'risk')),
    'published_at': ('Published', 'A date ("Parse a date").', ('published', 'published_at', 'date', 'first_seen')),
}
SCANNER_TARGETS = {
    'customer': TARGETS['customer'],
    'host': ('Host', 'Host name (or address) as the scanner reported it.',
             ('host', 'hostname', 'host_name', 'dns', 'dns_name', 'fqdn', 'netbios', 'netbios_name', 'asset_name',
              'asset', 'target', 'computer_name')),
    'ip_address': ('IP address', '', ('ip', 'ip_address', 'host_ip', 'asset_ip_address', 'ipv4', 'address')),
    'port': ('Port', '', ('port', 'service_port', 'port_protocol')),
    'check_id': ('Check id', 'Plugin id, QID, NVT OID or vulnerability id.',
                 ('plugin_id', 'plugin', 'qid', 'nvt_oid', 'oid', 'vulnerability_id', 'check_id', 'vuln_id', 'nasl')),
    'title': ('Finding', '', ('name', 'plugin_name', 'title', 'vulnerability_title', 'vulnerability', 'finding',
                              'nvt_name')),
    'severity': ('Severity', 'critical, high, medium, low or info; a number is read as a CVSS score ("Map values" '
                 'turns a scanner\'s own levels into these).', ('risk', 'severity', 'threat', 'risk_factor',
                                                                   'vulnerability_severity_level', 'severity_level')),
    'cvss_score': ('CVSS score', '', ('cvss', 'cvss_score', 'cvss_v3_base_score', 'cvss3_base_score',
                                      'cvss_v2_base_score', 'cvss_base_score', 'vulnerability_cvss_score',
                                      'cvss_base')),
    'cve_ids': ('CVE ids', 'A list, or split the cell.', ('cve', 'cve_id', 'cves', 'cve_ids',
                                                          'vulnerability_cve_ids')),
    'solution': ('Solution', '', ('solution', 'remediation', 'fix', 'vulnerability_solution')),
    'operating_system': ('Operating system', 'Also written to the technology inventory (one fact per host).',
                         ('os', 'operating_system', 'asset_os', 'asset_operating_system', 'os_name', 'host_os')),
    'observed_at': ('Last seen', 'A date ("Parse a date").', ('last_seen', 'last_detected', 'last_found',
                                                             'scan_end', 'timestamp', 'detected', 'date_found')),
}
TARGET_SETS = {'inventory': TARGETS, 'advisory': ADVISORY_TARGETS, 'news': NEWS_TARGETS,
               'threat': THREAT_TARGETS, 'scanner': SCANNER_TARGETS}
TARGET_LABELS = (('inventory', 'Technology inventory (devices, software, firmware, updates, protection)'),
                 ('advisory', 'Advisories (install-wide)'), ('news', 'Security news (install-wide)'),
                 ('threat', 'Threat records without a CVE (install-wide)'),
                 ('scanner', 'Vulnerability scanner findings'))
CUSTOMER_TARGETS = ('inventory', 'scanner')
LIST_FIELDS = ('cve_ids', 'aliases', 'references', 'tags', 'industries', 'regions')
REQUIRED = {   # target -> (any of these mapped, message)
    'advisory': ((('record_id', 'cve_ids'), 'Map the advisory id or the CVE ids.'),
                 (('title', 'cve_ids'), 'Map the title or the CVE ids.')),
    'news': ((('url',), 'Map the link.'), (('headline',), 'Map the headline.')),
    'threat': ((('threat_name',), 'Map the threat name.'), (('threat_kind',), 'Map the threat type.')),
    'scanner': ((('host', 'ip_address'), 'Map the host or the IP address.'),
                (('check_id', 'cve_ids'), 'Map the check id (plugin, QID, NVT) or the CVE ids.')),
}


def targets_for(target):
    return TARGET_SETS.get(target, TARGETS)


_NON = re.compile(r'[^a-z0-9]+')


def norm_header(text):
    return _NON.sub('_', str(text or '').lower()).strip('_')


def suggest(headers, target='inventory'):
    """{target: column} from header names: an exact alias first, then a
    header containing an alias word. Each column is suggested once; a
    suggestion is only a starting point the administrator confirms."""
    normed = {h: norm_header(h) for h in headers}
    out, used = {}, set()
    for exact in (True, False):
        for key, (_l, _h, aliases) in targets_for(target).items():
            if key in out:
                continue
            for h, n in normed.items():
                if h in used:
                    continue
                hit = n in aliases if exact else any(len(a) > 3 and (n.startswith(a + '_') or n.endswith('_' + a))
                                                     for a in aliases)
                if hit:
                    out[key] = h
                    used.add(h)
                    break
    return out


# --- validation -----------------------------------------------------------------------------------

def validate(mapping, headers=None, target='inventory'):
    """The cleaned mapping or ValidationError (unknown targets, columns not in
    the file, transforms outside the fixed list, no key column, no fact)."""
    if not isinstance(mapping, dict):
        raise ValidationError('The mapping is not valid.')
    fields_in = mapping.get('fields') or {}
    if not isinstance(fields_in, dict):
        raise ValidationError('The mapping is not valid.')
    out = {}
    tset = targets_for(target)
    for key, spec in fields_in.items():
        if key not in tset:
            raise ValidationError(f'Unknown field "{str(key)[:40]}".')
        if not isinstance(spec, dict):
            raise ValidationError(f'{tset[key][0]}: not valid.')
        source = str(spec.get('source') or '').strip()
        if not source:
            continue
        if len(source) > 200 or (headers is not None and source not in headers):
            raise ValidationError(f'{tset[key][0]}: the column "{source[:60]}" is not in the file.')
        try:
            chain = T.validate_chain(spec.get('transforms'))
        except ValidationError as exc:
            raise ValidationError(f'{tset[key][0]}: {"; ".join(exc.messages)}') from None
        out[key] = {'source': source, 'transforms': chain}
    if target != 'inventory':
        for any_of, message in REQUIRED.get(target, ()):
            if not any(k in out for k in any_of):
                raise ValidationError(message)
    elif not any(t in out for t in KEY_TARGETS):
        raise ValidationError('Map at least one of: source record id, serial number or asset hostname.')
    if target == 'inventory' and not any(t in out for t in FACT_TARGETS):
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
    records: list = field(default_factory=list)       # advisory / news / threat imports: canonical records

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


# --- mapped records for the other targets (119.20 advisory / news / threat, 119.23 scanner) -----------------

def _row_values(raw, fields):
    out = {}
    for key, spec in fields.items():
        v = T.apply_chain(raw.get(spec['source'], ''), spec['transforms'])
        if key in LIST_FIELDS:
            out[key] = _as_list(v)
        else:
            out[key] = _scalar(v)
    return out


def evaluate_records(parsed, mapping, target, *, customer_rules=None, asset_rule='none', allowed_org_ids=None,
                     now=None, scanner=''):
    """The dry run of a non-inventory import, writing nothing.

    advisory / news / threat: install-wide records, validated by the adapter
    SDK (`ev.records`, canonical dicts). scanner: customer-scoped findings
    (`ev.facts_by_org`, one dict per finding), customers assigned by the same
    explicit rules as the inventory and hosts linked to a documented asset
    only on a unique host name match inside that customer."""
    from django.utils import timezone

    from . import sdk
    now = now or timezone.now()
    ev = Evaluation(rows_total=len(parsed.rows))
    fields = mapping['fields']
    first = 2 if parsed.format in ('csv', 'xlsx') else 1
    if target in ('advisory', 'news', 'threat'):
        build = {'advisory': sdk.advisory_record, 'news': sdk.news_record, 'threat': sdk.threat_record}[target]
        seen = {}
        for i, raw in enumerate(parsed.rows, start=first):
            values = _row_values(raw, fields)
            try:
                rec = build(values)
            except sdk.RecordError as exc:
                ev.rows_failed += 1
                ev.add_error(i, str(exc).split(':', 1)[0], str(exc))
                continue
            if rec.source_record_id in seen:
                ev.rows_duplicate += 1
                ev.add_error(i, 'record_id', f'Same record as row {seen[rec.source_record_id]}; skipped.',
                             rec.source_record_id)
                continue
            seen[rec.source_record_id] = i
            ev.rows_ok += 1
            ev.records.append(values)
            if len(ev.preview) < PREVIEW_ROWS:
                ev.preview.append({'row': i, 'organization_id': None, 'record': rec.source_record_id,
                                   'asset_id': None, 'facts': [{'kind': target, 'product': rec.payload.get(
                                       'title') or rec.payload.get('headline') or '', 'version': ', '.join(
                                       rec.payload.get('cve_ids') or [])}], 'more': 0})
        return ev
    if target != 'scanner':
        raise ValueError(f'unknown target {target!r}')
    values_by_rule = customer_rules.get('values', {}) if customer_rules.get('mode') == 'column' else {}
    resolved, seen = [], {}
    for i, raw in enumerate(parsed.rows, start=first):
        values = _row_values(raw, fields)
        if customer_rules['mode'] == 'fixed':
            org_id = customer_rules['organization_id']
        else:
            cv = values.get('customer', '')
            org_id = values_by_rule.get(customer_key(cv)) if cv else None
            if org_id is None:
                ev.rows_failed += 1
                ev.add_error(i, 'customer', f'The customer value "{cv[:80]}" is not mapped to a customer.'
                             if cv else 'No customer in this row.', cv)
                continue
        if allowed_org_ids is not None and org_id not in allowed_org_ids:
            ev.rows_failed += 1
            ev.add_error(i, 'customer', 'This row belongs to a customer you cannot manage.')
            continue
        try:
            f = sdk.scanner_finding(values)
        except sdk.RecordError as exc:
            ev.rows_failed += 1
            ev.add_error(i, str(exc).split(':', 1)[0], str(exc))
            continue
        k = (org_id, f['host'], f['check_id'], f['port'])
        if k in seen:      # exports with one row per CVE of a finding: merged into the first row
            ev.rows_duplicate += 1
            first_f = seen[k]
            first_f['cve_ids'] = (first_f['cve_ids'] + [c for c in f['cve_ids'] if c not in first_f['cve_ids']])[:200]
            continue
        seen[k] = f
        f['scanner'] = scanner
        resolved.append((i, org_id, f))
    assets = _asset_index({o for _i, o, _f in resolved}, 'hostname' if asset_rule != 'none' else 'none')
    for i, org_id, f in resolved:
        asset_id = None
        if asset_rule != 'none':
            asset_id = assets.get((org_id, 'h', f['host']))
            if asset_id is None and '.' in f['host']:
                asset_id = assets.get((org_id, 'h', f['host'].split('.', 1)[0]))
            if asset_id is None and (org_id, 'h', f['host']) in assets:
                ev.asset_ambiguous += 1
        f['asset_id'] = asset_id
        ev.rows_ok += 1
        ev.facts_by_org.setdefault(org_id, []).append(f)
        st = ev.per_org.setdefault(org_id, {'rows': 0, 'facts': 0, 'linked': 0})
        st['rows'] += 1
        st['facts'] += 1
        st['linked'] += 1 if asset_id else 0
        if len(ev.preview) < PREVIEW_ROWS:
            ev.preview.append({'row': i, 'organization_id': org_id, 'record': f['host_label'], 'asset_id': asset_id,
                               'facts': [{'kind': f['severity'], 'product': f['title'][:200],
                                          'version': ', '.join(f['cve_ids'][:5]) or f['check_id']}], 'more': 0})
    return ev


# --- REST / webhook records (119.21 joined to this engine) -----------------------------------------------

def map_record(mapping, record):
    """(values, errors) for one JSON record of a REST or webhook connector.

    `mapping = {"fields": {"<target>": "<json path>" | {"source": "<json path>",
    "transforms": [...]}}}` (or the flat form without "fields"). Paths use the
    fixed syntax of `connectors.rest` (`$.a.b[0]`, `a.b`, `[*]`); transforms
    come from the fixed list `transforms.OPS`. Nothing is evaluated."""
    from .rest import json_path
    fields = mapping.get('fields', mapping) if isinstance(mapping, dict) else {}
    if not isinstance(fields, dict):
        return {}, ['The mapping is not valid.']
    values, errors = {}, []
    for target, spec in fields.items():
        if isinstance(spec, str):
            path, chain = spec, []
        elif isinstance(spec, dict) and isinstance(spec.get('source'), str):
            path = spec['source']
            try:
                chain = T.validate_chain(spec.get('transforms'))
            except ValidationError as exc:
                errors.append(f'{target}: {"; ".join(exc.messages)}')
                continue
        else:
            errors.append(f'{target}: use a JSON path or {{"source": <path>, "transforms": [...]}} '
                          f'(119.20 mapping).')
            continue
        try:
            found = json_path(record, path)
        except ValueError as exc:
            errors.append(f'{target}: {exc}')
            continue
        if len(found) > 1 or (found and isinstance(found[0], list)):
            items = found[0] if len(found) == 1 else found
            if any(isinstance(x, (dict, list)) for x in items):
                errors.append(f'{target}: the path selects objects, not values.')
                continue
            value = ['' if x is None else str(x) for x in items[:T.MAX_LIST]]
        elif found:
            if isinstance(found[0], dict):
                errors.append(f'{target}: the path selects an object, not a value.')
                continue
            value = '' if found[0] is None else (('true' if found[0] else 'false') if isinstance(found[0], bool)
                                                  else str(found[0]))
        else:
            value = ''
        value = T.apply_chain(value, chain)
        if isinstance(value, list) and target not in LIST_FIELDS:
            value = ', '.join(v for v in value if v)
        values[target] = value
    return values, errors
