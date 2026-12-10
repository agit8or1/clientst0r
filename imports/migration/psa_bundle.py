"""Read a PSA export bundle (ITFlow) without touching the network.

A bundle is a ZIP file holding the source's tables and, optionally, its
uploaded files:

    manifest.json                 optional: {"format": "itflow", "credentials": "plaintext"|"encrypted", ...}
    tables/<table>.json           a list of row objects, or the ITFlow API
                                  envelope {"success": "True", "count": N, "data": [...]}
    tables/<table>.csv            header row = column names
    tables/<table>.tsv            `mariadb --batch` output (tab separated,
                                  NULL for nulls, \\t \\n \\\\ escapes)
    uploads/...                   the ITFlow uploads folder, as it is on the
                                  server (uploads/clients/<id>/..., uploads/tickets/<id>/...)

Column names are the source database's own (client_id, ticket_subject, ...),
so a bundle made from a database export and one made from the API read the
same way. ``tables/`` may be left out (files at the top level are accepted).

Only the reader decides what a bundle may contain: member names are checked
(no absolute paths, no ``..``), sizes are capped before anything is read, and
uploads are looked up by their stored reference name only.
"""
from __future__ import annotations

import csv
import io
import json
import posixpath
import zipfile

from django.conf import settings

TABLE_EXTENSIONS = ('.json', '.csv', '.tsv')

# Tables the ITFlow importer reads. Anything else in the bundle is ignored.
ITFLOW_TABLES = (
    'clients', 'contacts', 'locations', 'assets', 'credentials', 'documents', 'contracts',
    'tickets', 'ticket_statuses', 'ticket_replies', 'ticket_attachments', 'files',
    'invoices', 'invoice_items', 'payments', 'users',
)


class BundleError(Exception):
    """The upload is not a readable export bundle."""


def max_bundle_bytes():
    return int(getattr(settings, 'IMPORT_BUNDLE_MAX_BYTES', 2 * 1024 * 1024 * 1024))


def max_table_bytes():
    return int(getattr(settings, 'IMPORT_BUNDLE_TABLE_MAX_BYTES', 512 * 1024 * 1024))


def _safe_member(name):
    if not name or name.startswith('/') or '\\' in name or '\x00' in name:
        return False
    parts = name.split('/')
    return '..' not in parts


def _unescape_tsv(value):
    if value == 'NULL':
        return None
    if '\\' not in value:
        return value
    out, i = [], 0
    table = {'t': '\t', 'n': '\n', 'r': '\r', '0': '\x00', '\\': '\\'}
    while i < len(value):
        ch = value[i]
        if ch == '\\' and i + 1 < len(value) and value[i + 1] in table:
            out.append(table[value[i + 1]])
            i += 2
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def parse_table(name, data):
    """bytes of one table file -> list of row dicts."""
    text = data.decode('utf-8-sig', errors='replace')
    if name.endswith('.json'):
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise BundleError(f'{name}: not valid JSON ({exc})')
        if isinstance(doc, dict):
            if str(doc.get('success', 'True')).lower() == 'false':
                raise BundleError(f'{name}: the source API reported an error')
            doc = doc.get('data', [])
        if not isinstance(doc, list) or not all(isinstance(r, dict) for r in doc):
            raise BundleError(f'{name}: expected a list of rows')
        return doc
    if name.endswith('.csv'):
        return [dict(r) for r in csv.DictReader(io.StringIO(text))]
    if name.endswith('.tsv'):
        lines = text.split('\n')
        if lines and lines[-1] == '':
            lines.pop()
        if not lines:
            return []
        header = [_unescape_tsv(h) for h in lines[0].rstrip('\r').split('\t')]
        rows = []
        for line in lines[1:]:
            cells = [_unescape_tsv(c) for c in line.rstrip('\r').split('\t')]
            rows.append(dict(zip(header, cells)))
        return rows
    raise BundleError(f'{name}: unsupported table format')


class Bundle:
    """An opened bundle. Use as a context manager or call close()."""

    def __init__(self, fileobj):
        try:
            self.zip = zipfile.ZipFile(fileobj)
        except (zipfile.BadZipFile, OSError) as exc:
            raise BundleError(f'not a ZIP file ({exc})')
        total = 0
        self.tables = {}     # table name -> member name
        self.uploads = {}    # reference (base) name -> [member names]
        self.manifest = {}
        for info in self.zip.infolist():
            name = info.filename
            if info.is_dir():
                continue
            if not _safe_member(name):
                raise BundleError(f'unsafe path in bundle: {name!r}')
            total += info.file_size
            if total > max_bundle_bytes():
                raise BundleError('bundle is larger than the import limit')
            parts = name.split('/')
            if 'uploads' in parts[:-1]:
                self.uploads.setdefault(parts[-1], []).append(name)
                continue
            base = posixpath.basename(name)
            if base == 'manifest.json' and len(parts) <= 2:
                if info.file_size > 1024 * 1024:
                    raise BundleError('manifest.json is too large')
                try:
                    self.manifest = json.loads(self.zip.read(name).decode('utf-8-sig'))
                except ValueError as exc:
                    raise BundleError(f'manifest.json is not valid JSON ({exc})')
                if not isinstance(self.manifest, dict):
                    raise BundleError('manifest.json must be an object')
                continue
            stem, ext = posixpath.splitext(base)
            if ext.lower() in TABLE_EXTENSIONS and (len(parts) == 1 or parts[-2] == 'tables'):
                if stem in self.tables:
                    raise BundleError(f'table {stem} appears twice in the bundle')
                self.tables[stem] = name
        self._cache = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.zip.close()

    def has(self, table):
        return table in self.tables

    def rows(self, table):
        """Rows of a table ([] when the bundle does not have it)."""
        if table in self._cache:
            return self._cache[table]
        member = self.tables.get(table)
        if member is None:
            return []
        if self.zip.getinfo(member).file_size > max_table_bytes():
            raise BundleError(f'table {table} is larger than the import limit')
        rows = parse_table(member.lower(), self.zip.read(member))
        self._cache[table] = rows
        return rows

    def upload(self, reference_name, prefer=()):
        """(member, size) of an uploaded file by its stored reference name, or
        (None, 0). ``prefer``: path fragments that pick among same-named files."""
        if not reference_name or '/' in str(reference_name):
            return None, 0
        found = self.uploads.get(str(reference_name)) or []
        if not found:
            return None, 0
        for fragment in prefer:
            for m in found:
                if fragment in m:
                    return m, self.zip.getinfo(m).file_size
        return found[0], self.zip.getinfo(found[0]).file_size

    def read(self, member, max_bytes):
        info = self.zip.getinfo(member)
        if info.file_size > max_bytes:
            raise BundleError('file exceeds the size limit')
        with self.zip.open(member) as fh:
            data = fh.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise BundleError('file exceeds the size limit')
        return data

    def clients(self):
        """[(id, name, archived)] for the client picker."""
        out = []
        for r in self.rows('clients'):
            cid = str(r.get('client_id') or '').strip()
            if not cid:
                continue
            out.append((cid, str(r.get('client_name') or f'Client {cid}'),
                        bool(r.get('client_archived_at') not in (None, '', 'NULL'))))
        return sorted(out, key=lambda c: c[1].lower())

    def counts(self):
        return {t: len(self.rows(t)) for t in ITFLOW_TABLES if self.has(t)}


def open_bundle(field_file):
    """Open the bundle stored in a FileField."""
    if not field_file:
        raise BundleError('no export bundle is stored for this migration; upload it again')
    try:
        fh = field_file.open('rb')
    except (OSError, ValueError) as exc:
        raise BundleError(f'the stored export bundle cannot be read ({exc}); upload it again')
    return Bundle(fh)
