"""119.20 File connectors: read CSV, XLSX, JSON and XML exports safely,
stage them encrypted, and commit mapped facts to the technology inventory.

Reading (`read_upload`):

* strict caps before parsing: `MAX_BYTES` per file, `MAX_ROWS` records,
  `MAX_COLUMNS` columns, `MAX_CELL` characters per value (a longer value is
  cut and reported); a file over a cap is refused, never silently truncated;
* the name must carry one of `EXTENSIONS` and no executable part
  (`report.exe.csv` is refused); content must match its type
  (`files.upload_rules.check_magic` / `check_declared_type`);
* CSV and XLSX go through `imports.services.tabular.read_tabular` (the one
  tabular reader). XLSX: only `.xlsx` (macro-enabled `.xlsm` refused), the
  archive is checked first (members, uncompressed size, no `vbaProject.bin`,
  no macro content type, no external links), openpyxl reads the cached values
  (`data_only`: a formula is never evaluated);
* JSON: `json.loads` with a depth limit; records are the top-level array or
  the array at a dotted path; nested objects become dotted columns, arrays of
  scalars stay lists;
* XML: `defusedxml` (DTDs, entities and external references refused);
  records are the children of the root or the elements named by the option;
  attributes and child elements become columns.

Values are kept as text. Nothing is executed; a value that would be a
formula in a spreadsheet stays text here and is neutralised on any re-export
(`core.csv_safe` in the error report).

Staging (`stage` / `load_staged` / `discard`): the uploaded bytes are sealed
with the import staging key (`imports.staging_storage`, AES-GCM, 0600) under
`imports/staging/threat_intel/`; the existing import retention job removes an
unreferenced staged file after its grace period, and a commit removes it at
once.

Scanner reports (119.23): a ``.nessus`` file is read as XML; with the
``scanner_format`` option (``nessus`` / ``greenbone``) an XML report is read by
`connectors.scanners` into one flat record per finding.

Commit (`commit_inventory`): facts are grouped per customer and handed to the
119.5 inventory writer (`threat_exposure.inventory.writer.apply`), the single
writer of `InventoryObservation` rows, under the writer key
`import.<source key>`. Advisory, news, threat and scanner imports are
committed through the adapter SDK (`connectors.sdk`).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
from dataclasses import dataclass, field

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000
MAX_COLUMNS = 200
MAX_CELL = 4000
MAX_JSON_DEPTH = 8
MAX_XML_ELEMENTS = 500000
MAX_XLSX_MEMBERS = 2000
MAX_XLSX_UNCOMPRESSED = 100 * 1024 * 1024
EXTENSIONS = ('csv', 'xlsx', 'json', 'xml')
FORMATS = (('csv', 'CSV'), ('xlsx', 'Excel workbook (.xlsx)'), ('json', 'JSON'), ('xml', 'XML'))
DANGEROUS_PARTS = {'exe', 'bat', 'cmd', 'sh', 'php', 'jsp', 'asp', 'aspx', 'js', 'vbs', 'scr', 'ps1', 'msi',
                   'com', 'dll', 'jar', 'hta', 'xlsm', 'xlam', 'xltm', 'docm', 'pptm'}
STAGE_DIR = 'imports/staging/threat_intel'


class FileRefused(ValueError):
    """The file cannot be imported; the message is shown to the user."""


@dataclass
class ParsedFile:
    format: str
    headers: list
    rows: list
    sha256: str
    warnings: list = field(default_factory=list)


# --- checks -------------------------------------------------------------------------------------

def file_format(filename):
    name = os.path.basename(filename or '').lower()
    parts = name.split('.')
    if len(parts) >= 2 and parts[-1] == 'nessus':     # 119.23: a Nessus v2 file is XML
        if any(p in DANGEROUS_PARTS for p in parts[1:-1]):
            raise FileRefused('This file name contains an executable or macro extension.')
        return 'xml'
    if len(parts) < 2 or parts[-1] not in EXTENSIONS:
        if parts[-1] in ('xlsm', 'xls'):
            raise FileRefused('Only .xlsx workbooks without macros are accepted. Save the sheet as "Excel '
                              'Workbook (.xlsx)" or export it as CSV.')
        raise FileRefused('Upload a .csv, .xlsx, .json or .xml export.')
    if any(p in DANGEROUS_PARTS for p in parts[1:-1]):
        raise FileRefused('This file name contains an executable or macro extension.')
    return parts[-1]


def check_upload(filename, data: bytes, declared_type=''):
    """The format, or FileRefused. Reuses the attachment content checks."""
    from files import upload_rules
    fmt = file_format(filename)
    if len(data) > MAX_BYTES:
        raise FileRefused(f'The file is larger than {MAX_BYTES // (1024 * 1024)} MB. Split the export.')
    if not data.strip():
        raise FileRefused('The file is empty.')
    reason = upload_rules.check_declared_type(filename, declared_type) or upload_rules.check_magic(filename, data[:512])
    if reason:
        raise FileRefused(f'The file was refused: {reason}.')
    if fmt != 'xlsx' and data[:4] in (b'PK\x03\x04', b'\xd0\xcf\x11\xe0'):
        raise FileRefused('The file content does not match its extension.')
    return fmt


def check_xlsx_archive(data: bytes):
    """Refuse a workbook with macros, external links or an oversized archive."""
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_XLSX_MEMBERS or sum(max(i.file_size, 0) for i in infos) > MAX_XLSX_UNCOMPRESSED:
                raise FileRefused('The workbook is too large once decompressed.')
            names = [i.filename.lower() for i in infos]
            if any(n.endswith('vbaproject.bin') or n.endswith('.bin') and 'vba' in n for n in names):
                raise FileRefused('The workbook contains macros. Save it as "Excel Workbook (.xlsx)" without macros.')
            if any(n.startswith('xl/externallinks/') for n in names):
                raise FileRefused('The workbook links to other files. Remove the external links and try again.')
            if '[content_types].xml' not in names:
                raise FileRefused('The file is not a valid .xlsx workbook.')
            ct = zf.read(next(i for i in infos if i.filename.lower() == '[content_types].xml'))[:200000].lower()
            if b'macroenabled' in ct or b'vbaproject' in ct:
                raise FileRefused('The workbook contains macros. Save it as "Excel Workbook (.xlsx)" without macros.')
    except zipfile.BadZipFile:
        raise FileRefused('The file is not a valid .xlsx workbook.') from None


# --- readers ------------------------------------------------------------------------------------

def _cell(value, warnings):
    if isinstance(value, list):
        return [_cell(v, warnings) for v in value[:2000]]
    text = '' if value is None else (value if isinstance(value, str) else
                                      json.dumps(value, separators=(',', ':'))[:MAX_CELL]
                                      if isinstance(value, dict) else str(value))
    if isinstance(value, bool):
        text = 'true' if value else 'false'
    text = text.replace('\x00', '').strip()
    if len(text) > MAX_CELL:
        if 'cut' not in warnings:
            warnings.append('cut')
        text = text[:MAX_CELL]
    return text


def _finish(fmt, headers, rows, data, warnings):
    headers = [h for h in headers if h]
    if len(headers) > MAX_COLUMNS:
        raise FileRefused(f'The file has more than {MAX_COLUMNS} columns.')
    if len(set(headers)) != len(headers):
        raise FileRefused('Two columns have the same name. Rename one and upload again.')
    if not rows:
        raise FileRefused('No records were found in the file.')
    if len(rows) > MAX_ROWS:
        raise FileRefused(f'The file has more than {MAX_ROWS} records. Split the export.')
    clean = [{h: _cell(r.get(h), warnings) for h in headers} for r in rows]
    notes = []
    if 'cut' in warnings:
        notes.append(f'Some values were longer than {MAX_CELL} characters and were cut.')
    return ParsedFile(fmt, headers, clean, hashlib.sha256(data).hexdigest(), notes)


def _read_tabular(fmt, data):
    from imports.services.tabular import TabularError, read_tabular
    if fmt == 'xlsx':
        check_xlsx_archive(data)
    try:
        headers, rows = read_tabular(io.BytesIO(data), f'upload.{fmt}', max_rows=MAX_ROWS + 1)
    except TabularError as exc:
        raise FileRefused(str(exc)) from None
    except Exception:   # noqa: BLE001 - a malformed file never becomes a 500
        raise FileRefused('The file could not be read. Check it is a valid export.') from None
    if None in headers or any(None in r for r in rows):
        raise FileRefused('Some rows have more values than there are column headers.')
    return headers, rows


def _flatten(obj, prefix='', depth=0, out=None):
    out = {} if out is None else out
    if depth > MAX_JSON_DEPTH:
        raise FileRefused('The JSON is nested too deeply.')
    for k, v in obj.items():
        key = f'{prefix}{str(k)[:100]}'
        if isinstance(v, dict):
            _flatten(v, key + '.', depth + 1, out)
        elif isinstance(v, list):
            out[key] = [x if not isinstance(x, (dict, list)) else json.dumps(x, separators=(',', ':'))
                        for x in v]
        else:
            out[key] = v
    return out


def _depth_ok(text):
    depth = deepest = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in '[{':
            depth += 1
            deepest = max(deepest, depth)
            if deepest > MAX_JSON_DEPTH + 4:
                return False
        elif ch in ']}':
            depth -= 1
    return True


def _read_json(data, records_path=''):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise FileRefused('The JSON file must be UTF-8 text.') from None
    if not _depth_ok(text):
        raise FileRefused('The JSON is nested too deeply.')
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise FileRefused('The file is not valid JSON.') from None
    node = doc
    for part in [p for p in (records_path or '').split('.') if p]:
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise FileRefused(f'The records path "{records_path}" was not found in the JSON.')
    if isinstance(node, dict) and not records_path:
        lists = [k for k, v in node.items() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if len(lists) == 1:
            node = node[lists[0]]
        else:
            raise FileRefused('Name the records path: the array of records inside the JSON (for example '
                              '"data.devices").')
    if not isinstance(node, list):
        raise FileRefused('The records path must point to an array of records.')
    if len(node) > MAX_ROWS:
        raise FileRefused(f'The file has more than {MAX_ROWS} records. Split the export.')
    rows, headers = [], {}
    for rec in node:
        if not isinstance(rec, dict):
            raise FileRefused('Every record must be a JSON object.')
        flat = _flatten(rec)
        for k in flat:
            headers.setdefault(k, None)
            if len(headers) > MAX_COLUMNS:
                raise FileRefused(f'The file has more than {MAX_COLUMNS} columns.')
        rows.append(flat)
    return list(headers), rows


def _local(tag):
    return str(tag).rsplit('}', 1)[-1][:100]


def _xml_record(el, prefix='', out=None, depth=0):
    out = {} if out is None else out
    if depth > MAX_JSON_DEPTH:
        raise FileRefused('The XML is nested too deeply.')
    for k, v in el.attrib.items():
        out[f'{prefix}@{_local(k)}'] = v
    children = list(el)
    if not children:
        if prefix:
            out[prefix.rstrip('.')] = (el.text or '').strip()
        return out
    counts = {}
    for ch in children:
        counts[_local(ch.tag)] = counts.get(_local(ch.tag), 0) + 1
    for ch in children:
        name = _local(ch.tag)
        key = f'{prefix}{name}'
        if counts[name] > 1 and not list(ch) and not ch.attrib:
            out.setdefault(key, [])
            if isinstance(out[key], list):
                out[key].append((ch.text or '').strip())
        else:
            _xml_record(ch, key + '.', out, depth + 1)
    return out


def _read_xml(data, record_element=''):
    from defusedxml import ElementTree as DET
    from defusedxml.common import DefusedXmlException
    try:
        root = DET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException:
        raise FileRefused('The XML declares a document type or entities, which are not accepted.') from None
    except Exception:   # noqa: BLE001 - ParseError and friends
        raise FileRefused('The file is not valid XML.') from None
    count = sum(1 for _ in root.iter())
    if count > MAX_XML_ELEMENTS:
        raise FileRefused('The XML has too many elements. Split the export.')
    if record_element:
        records = [el for el in root.iter() if _local(el.tag) == record_element]
        if not records:
            raise FileRefused(f'No <{record_element}> elements were found.')
    else:
        records = list(root)
    if len(records) > MAX_ROWS:
        raise FileRefused(f'The file has more than {MAX_ROWS} records. Split the export.')
    rows, headers = [], {}
    for el in records:
        rec = _xml_record(el)
        if not rec and (el.text or '').strip():
            rec = {_local(el.tag): el.text.strip()}
        for k in rec:
            headers.setdefault(k, None)
            if len(headers) > MAX_COLUMNS:
                raise FileRefused(f'The file has more than {MAX_COLUMNS} columns.')
        rows.append(rec)
    return list(headers), rows


def read_upload(filename, data: bytes, options=None, declared_type=''):
    """ParsedFile for an uploaded export, or FileRefused."""
    options = options or {}
    fmt = check_upload(filename, data, declared_type)
    warnings = []
    scanner = str(options.get('scanner_format') or '')
    if fmt in ('csv', 'xlsx'):
        headers, rows = _read_tabular(fmt, data)
    elif fmt == 'xml' and scanner:      # 119.23: Nessus / Greenbone reports (connectors.scanners)
        from . import scanners
        if scanner not in scanners.PARSERS:
            raise FileRefused('Unknown scanner report format.')
        headers, rows = scanners.read(scanner, data)
    elif fmt == 'json':
        headers, rows = _read_json(data, str(options.get('records_path') or '')[:200])
    else:
        headers, rows = _read_xml(data, str(options.get('record_element') or '')[:100])
    return _finish(fmt, headers, rows, data, warnings)


# --- staging ------------------------------------------------------------------------------------

def stage(data: bytes) -> str:
    from django.core.files.base import ContentFile
    from imports.staging_storage import staging_storage
    return staging_storage().save(f'{STAGE_DIR}/{uuid.uuid4().hex}.bin', ContentFile(data))


def load_staged(name) -> bytes | None:
    """The staged bytes, or None when the file expired or cannot be read."""
    from imports.staging_storage import staging_storage
    if not name or not str(name).startswith(STAGE_DIR + '/') or '..' in str(name):
        return None
    storage = staging_storage()
    try:
        with storage.open(name, 'rb') as fh:
            return fh.read()
    except Exception:   # noqa: BLE001 - expired (retention), key rotated past, altered
        return None


def discard(name):
    from imports.staging_storage import staging_storage
    if name and str(name).startswith(STAGE_DIR + '/') and '..' not in str(name):
        try:
            staging_storage().delete(name)
        except Exception:   # noqa: BLE001 - already gone
            pass


# --- commit to the 119.5 inventory writer -------------------------------------------------------

class InventoryUnavailable(RuntimeError):
    """The 119.5 inventory writer is not installed on this build."""


def _inventory_writer():
    """`threat_exposure.inventory.writer` (119.5): the module with
    `apply(org_id, adapter_key, items, ...)`, `Item` and `fingerprint`
    (InventoryUnavailable only on a build where the package cannot load)."""
    try:
        from ..inventory import writer
    except ImportError as exc:
        raise InventoryUnavailable('The technology inventory (119.5) is not available on this build.') from exc
    return writer


def writer_key(connector):
    return f'import.{connector.key}'[:60]


def _items_for(writer, org_id, facts, now, label):
    """writer.Item per fact. Software and protection fingerprints follow the
    119.5 convention (vendor and name; plus the version when one record
    reports the same product twice)."""
    from datetime import datetime
    from ..inventory import fingerprints as FP
    legacy_fn = getattr(writer, 'legacy_fingerprint', None)   # SHA-1 keys of rows written before (transition)
    items, seen = [], set()
    for f in facts:
        kind = f['kind']
        lfp = ''
        if kind in ('software', 'protection'):
            parts = (f.get('vendor', ''), f.get('product', ''))
            fp = writer.fingerprint(*parts)
            if legacy_fn is not None:
                lfp = legacy_fn(*parts)
            if kind == 'protection':
                fp = FP.protection(fp)
                lfp = FP.legacy_protection(lfp) if lfp else ''
            if (f['record'], kind, fp) in seen:
                fp = FP.with_version(fp, f.get('version', ''))
                lfp = FP.legacy_with_version(lfp, f.get('version', '')) if lfp else ''
        elif kind in ('patch_installed', 'patch_missing'):
            fp = f'kb:{f.get("product", "")}'[:64]
        else:
            fp = kind
        seen.add((f['record'], kind, fp))
        extra = {'legacy_fingerprint': lfp} if lfp else {}
        observed = None
        if f.get('observed_at'):
            try:
                observed = datetime.fromisoformat(f['observed_at'])
            except ValueError:
                observed = None
        items.append(writer.Item(
            organization_id=org_id, kind=kind, source_record_id=f['record'], fingerprint=fp,
            vendor=f.get('vendor', ''), product=f.get('product', ''), version=f.get('version', ''),
            build=f.get('build', ''), asset_id=f.get('asset_id'), subject_label=f.get('subject', ''),
            source='import', observed_at=observed or now, last_sync_at=now, fresh_until=f['fresh_until'],
            confidence=60, evidence_reference=f.get('evidence', ''), source_label=label, **extra))
    return items


def commit_inventory(connector, facts_by_org, now, label=''):
    """Write each customer's facts through the inventory writer. Returns
    {org_id: writer summary}. Each customer is written in its own call (the
    writer never mixes customers); a failure stops the import there and is
    raised to the caller after the earlier customers were written."""
    writer = _inventory_writer()
    key = writer_key(connector)
    out = {}
    for org_id, facts in facts_by_org.items():
        out[org_id] = writer.apply(org_id, key, _items_for(writer, org_id, facts, now, label), now=now)
    return out
