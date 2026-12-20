"""119.23 Vulnerability scanner export files.

Scanner exports enter through the import builder (119.20) with the
"Vulnerability scanner findings" target. CSV exports are read by the normal
CSV reader and mapped column by column (built-in templates for common CSV
layouts, migration 0019_ti_ingest_api); the two XML report formats below are
nested, so they have their own readers that turn every finding into one flat
record whose columns are already the scanner targets of the mapping
(`mapping.SCANNER_TARGETS`), and the mapping is then the identity.

* ``nessus`` -- the Nessus v2 file (``.nessus``; root ``NessusClientData_v2``,
  ``Report`` / ``ReportHost`` with ``HostProperties`` tags and ``ReportItem``
  elements carrying ``pluginID``, ``port``, ``severity`` 0-4 and child
  elements such as ``cve``, ``cvss3_base_score``, ``cvss_base_score``,
  ``risk_factor`` and ``solution``).
* ``greenbone`` -- a Greenbone / OpenVAS report in XML (``report`` with
  ``result`` elements carrying ``host`` (and ``hostname``), ``port``, ``nvt``
  (``oid``, ``name``, ``cvss_base``, ``refs/ref type="cve"``, ``solution``),
  ``threat`` and ``severity``; the host's ``best_os_txt`` detail when present).

The layouts were implemented from the vendors' public format documentation
and are tested with synthetic fixture files only (no real customer export,
no vendor account); field names a version of a product adds or renames are
ignored, never guessed. Parsing uses defusedxml (no DTD, entities or external
references) under the import builder's size, element and record caps.
Native scanner APIs are not built: they need vendor credentials (roadmap
119.23 blocker note).
"""
from __future__ import annotations

from .files import MAX_ROWS, MAX_XML_ELEMENTS, FileRefused

FORMATS = (('nessus', 'Nessus v2 (.nessus XML)'), ('greenbone', 'Greenbone / OpenVAS report (XML)'))
COLUMNS = ('host', 'ip_address', 'port', 'check_id', 'title', 'severity', 'cvss_score', 'cve_ids', 'solution',
           'operating_system', 'observed_at')
NESSUS_SEVERITY = {'0': 'info', '1': 'low', '2': 'medium', '3': 'high', '4': 'critical'}


def _local(tag):
    return str(tag).rsplit('}', 1)[-1]


def _root(data):
    from defusedxml import ElementTree as DET
    from defusedxml.common import DefusedXmlException
    try:
        root = DET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException:
        raise FileRefused('The XML declares a document type or entities, which are not accepted.') from None
    except Exception:   # noqa: BLE001 - ParseError and friends
        raise FileRefused('The file is not valid XML.') from None
    if sum(1 for _ in root.iter()) > MAX_XML_ELEMENTS:
        raise FileRefused('The XML has too many elements. Split the export.')
    return root


def _child_text(el, name):
    for ch in el:
        if _local(ch.tag) == name:
            return (ch.text or '').strip()
    return ''


def _children_text(el, name):
    return [(ch.text or '').strip() for ch in el if _local(ch.tag) == name and (ch.text or '').strip()]


def detect(filename, data):
    """'nessus', 'greenbone' or '' (a generic file) from the name and the
    first bytes; never parses the whole file."""
    name = (filename or '').lower()
    head = data[:4096].lstrip()
    if name.endswith('.nessus') or b'NessusClientData_v2' in head:
        return 'nessus'
    if (name.endswith('.xml') and b'<report' in head
            and (b'<results' in data[:200000] or b'<result ' in data[:200000])):
        return 'greenbone'
    return ''


def _nessus_time(text):
    """HOST_END ("Mon Dec 14 10:00:00 2026") as ISO (UTC), '' when unreadable.

    The value has no zone; it is read as UTC, as every zone-less import time
    is (connectors.transforms._date), so the ISO text carries +00:00 (117.137)."""
    from datetime import datetime, timezone as dt_timezone
    try:
        return datetime.strptime(' '.join(str(text or '').split()),
                                 '%a %b %d %H:%M:%S %Y').replace(tzinfo=dt_timezone.utc).isoformat()
    except ValueError:
        return ''


def parse_nessus(data):
    root = _root(data)
    if _local(root.tag) != 'NessusClientData_v2':
        raise FileRefused('This is not a Nessus v2 file (the root element must be NessusClientData_v2).')
    rows = []
    for host in root.iter():
        if _local(host.tag) != 'ReportHost':
            continue
        props = {}
        for el in host:
            if _local(el.tag) == 'HostProperties':
                props = {t.get('name'): (t.text or '').strip() for t in el if _local(t.tag) == 'tag'}
        name = props.get('host-fqdn') or props.get('hostname') or props.get('netbios-name') or host.get('name') or ''
        ip = props.get('host-ip') or ''
        for item in host:
            if _local(item.tag) != 'ReportItem':
                continue
            cvss = _child_text(item, 'cvss3_base_score') or _child_text(item, 'cvss_base_score')
            sev = NESSUS_SEVERITY.get(str(item.get('severity') or '').strip(), '') or \
                _child_text(item, 'risk_factor')
            rows.append({
                'host': name, 'ip_address': ip,
                'port': f"{item.get('port', '')}/{item.get('protocol', '')}".strip('/') if item.get('port') not in
                (None, '', '0') else '',
                'check_id': f"nessus:{item.get('pluginID', '')}" if item.get('pluginID') else '',
                'title': item.get('pluginName') or _child_text(item, 'synopsis'), 'severity': sev,
                'cvss_score': cvss, 'cve_ids': _children_text(item, 'cve'),
                'solution': _child_text(item, 'solution'), 'operating_system': props.get('operating-system', ''),
                'observed_at': _nessus_time(props.get('HOST_END', '')),
            })
            if len(rows) > MAX_ROWS:
                raise FileRefused(f'The file has more than {MAX_ROWS} findings. Split the export.')
    return rows


def parse_greenbone(data):
    root = _root(data)
    os_by_host = {}
    for host in root.iter():
        if _local(host.tag) != 'host' or not any(_local(c.tag) == 'detail' for c in host):
            continue
        ip = _child_text(host, 'ip')
        for d in host:
            if _local(d.tag) == 'detail' and _child_text(d, 'name') == 'best_os_txt':
                os_by_host[ip] = _child_text(d, 'value')
    rows = []
    for res in root.iter():
        if _local(res.tag) != 'result':
            continue
        nvt = next((c for c in res if _local(c.tag) == 'nvt'), None)
        host_el = next((c for c in res if _local(c.tag) == 'host'), None)
        if nvt is None or host_el is None:
            continue
        ip = (host_el.text or '').strip()
        hostname = _child_text(host_el, 'hostname')
        cves, refs = [], next((c for c in nvt if _local(c.tag) == 'refs'), None)
        if refs is not None:
            cves = [r.get('id', '') for r in refs if _local(r.tag) == 'ref' and (r.get('type') or '').lower() == 'cve']
        cve_el = _child_text(nvt, 'cve')        # older report format: comma separated
        if cve_el and cve_el.upper() != 'NOCVE':
            cves += [c.strip() for c in cve_el.split(',')]
        port = _child_text(res, 'port')
        rows.append({
            'host': hostname or ip, 'ip_address': ip,
            'port': '' if port.startswith('general/') else port,
            'check_id': f"nvt:{nvt.get('oid', '')}" if nvt.get('oid') else '',
            'title': _child_text(res, 'name') or _child_text(nvt, 'name'),
            'severity': _child_text(res, 'threat'), 'cvss_score': _child_text(res, 'severity') or
            _child_text(nvt, 'cvss_base'), 'cve_ids': cves, 'solution': _child_text(nvt, 'solution'),
            'operating_system': os_by_host.get(ip, ''), 'observed_at': _child_text(res, 'modification_time'),
        })
        if len(rows) > MAX_ROWS:
            raise FileRefused(f'The file has more than {MAX_ROWS} findings. Split the export.')
    if not rows:
        raise FileRefused('No scan results were found in the report.')
    return rows


PARSERS = {'nessus': parse_nessus, 'greenbone': parse_greenbone}


def read(fmt, data):
    """(headers, rows) of a scanner XML report, flat records with the
    scanner target names as columns. Log-level results stay (severity info)."""
    rows = PARSERS[fmt](data)
    if not rows:
        raise FileRefused('No findings were found in the file.')
    return list(COLUMNS), rows


def identity_mapping():
    """The mapping of a parsed scanner report: every column to its target."""
    fields = {c: {'source': c, 'transforms': []} for c in COLUMNS}
    return {'fields': fields, 'options': {}}
