"""Generic JSON import (95.11): reading and checking a file in the documented
Clientst0r import format (docs/importing-json.md).

This module only reads and checks the file; records go through the same
plan, mapping, duplicate detection, dry run, apply and rollback as the other
plan-based importers (``imports.migration.json_source``).

The file is parsed with the standard ``json`` module (data only: nothing in
it is ever executed or evaluated), after a size check, as UTF-8, with
``NaN`` / ``Infinity`` refused. File-level problems refuse the whole upload
with a message; problems in one record (a missing name, a bad date) are
reported on that record in the plan and never stop the rest.
"""
from __future__ import annotations

import json
from collections import Counter

from django.conf import settings

FORMAT = 'clientst0r-import'
VERSIONS = (1,)
COLLECTIONS = ('contacts', 'assets', 'tickets', 'documents')
TOP_LEVEL = {'format', 'version', 'source', 'exported_at', 'customers'} | set(COLLECTIONS)
MAX_ID_LENGTH = 48

# Fields each record may carry (version 1). Anything else is reported as
# skipped on the record.
FIELDS = {
    'customers': {'id', 'name'},
    'contacts': {'id', 'customer_id', 'first_name', 'last_name', 'name', 'email', 'phone', 'title', 'notes'},
    'assets': {'id', 'customer_id', 'name', 'asset_type', 'serial_number', 'asset_tag', 'manufacturer', 'model',
               'hostname', 'ip_address', 'mac_address', 'os_name', 'notes', 'contact_id'},
    'tickets': {'id', 'customer_id', 'reference', 'subject', 'description', 'status', 'priority', 'category',
                'created_at', 'resolved_at', 'closed_at', 'contact_id', 'asset_id', 'assignee_email', 'comments'},
    'comments': {'id', 'body', 'internal', 'author_name', 'author_email', 'created_at'},
    'documents': {'id', 'customer_id', 'title', 'body', 'format'},
}


class JSONImportError(Exception):
    """The file cannot be imported at all (the message says why)."""


def max_bytes():
    return int(getattr(settings, 'IMPORT_JSON_MAX_BYTES', 50 * 1024 * 1024))


def max_records():
    return int(getattr(settings, 'IMPORT_JSON_MAX_RECORDS', 200_000))


def _refuse_constant(name):
    raise JSONImportError(f'the file contains {name}, which is not valid JSON')


def parse(content):
    """bytes -> the decoded document (a dict). Raises JSONImportError."""
    if len(content) > max_bytes():
        raise JSONImportError(f'the file is larger than the import limit ({max_bytes() // (1024 * 1024)} MB)')
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise JSONImportError('the file is not UTF-8 text') from exc
    try:
        data = json.loads(text, parse_constant=_refuse_constant)
    except JSONImportError:
        raise
    except RecursionError as exc:
        raise JSONImportError('the file is nested too deeply') from exc
    except ValueError as exc:
        raise JSONImportError(f'the file is not valid JSON ({exc.__class__.__name__}: line {getattr(exc, "lineno", "?")})') from exc
    validate(data)
    return data


def _id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text if text and len(text) <= MAX_ID_LENGTH else None


def _check_record(name, n, row, customers, problems):
    """The record's id, or None when it is not an object or has no usable id; problems are appended."""
    where = f'{name}[{n}]'
    if not isinstance(row, dict):
        problems.append(f'{where} is not an object')
        return None
    rid = _id(row.get('id'))
    if rid is None:
        problems.append(f'{where} has no id (text or number, at most {MAX_ID_LENGTH} characters)')
        return None
    if customers is not None and _id(row.get('customer_id')) not in customers:
        problems.append(f'{where} (id {rid}) names customer_id {row.get("customer_id")!r}, '
                        f'which is not in "customers"')
    return rid


def _check_records(name, rows, customers, problems):
    if not isinstance(rows, list):
        problems.append(f'"{name}" must be a list')
        return 0
    seen = Counter()
    count = 0
    for n, row in enumerate(rows):
        rid = _check_record(name, n, row, customers, problems)
        if rid is None:
            continue
        seen[rid] += 1
        count += 1
        if name == 'tickets' and 'comments' in row:
            count += _check_comments(f'{name}[{n}]', rid, row['comments'], problems)
    problems.extend(f'{name}: id {rid} appears {k} times' for rid, k in seen.items() if k > 1)
    return count


def _check_comments(where, ticket_id, comments, problems):
    if not isinstance(comments, list):
        problems.append(f'{where}.comments must be a list')
        return 0
    seen = Counter()
    for n, c in enumerate(comments):
        cid = _id(c.get('id')) if isinstance(c, dict) else None
        if cid is None:
            problems.append(f'{where}.comments[{n}] is not an object with an id')
            continue
        seen[cid] += 1
    problems.extend(f'{where}.comments: id {cid} appears {k} times' for cid, k in seen.items() if k > 1)
    return sum(seen.values())


def _check_header(data):
    """Raise JSONImportError unless the file is one object of this format and a supported version."""
    if not isinstance(data, dict):
        raise JSONImportError('the file must hold one JSON object (see the import format)')
    if data.get('format') != FORMAT:
        raise JSONImportError(f'"format" must be "{FORMAT}"')
    if data.get('version') not in VERSIONS or isinstance(data.get('version'), bool):
        raise JSONImportError('unsupported "version" (this Clientst0r reads version '
                              + ', '.join(str(v) for v in VERSIONS) + ')')


def _customer_ids(customers, problems):
    """The set of valid customer ids; problems with the customers list are appended."""
    if not isinstance(customers, list) or not customers:
        problems.append('"customers" must be a non-empty list')
        return set()
    _check_records('customers', customers, None, problems)
    return {_id(c.get('id')) for c in customers if isinstance(c, dict)} - {None}


def validate(data):
    """File-level checks. Raises JSONImportError listing the first problems."""
    _check_header(data)
    problems = [f'unknown top-level key "{k}"' for k in sorted(set(data) - TOP_LEVEL)]
    ids = _customer_ids(data.get('customers'), problems)
    total = len(ids)
    for name in COLLECTIONS:
        if name in data:
            total += _check_records(name, data[name], ids, problems)
    if total > max_records():
        problems.append(f'the file has {total} records; the limit is {max_records()}')
    if problems:
        more = f' (and {len(problems) - 10} more)' if len(problems) > 10 else ''
        raise JSONImportError('; '.join(problems[:10]) + more)
    return data


def customers(data):
    """[(id, name, counts)] for the customer chooser."""
    out = []
    for c in data.get('customers') or []:
        cid = _id(c.get('id'))
        counts = {name: sum(1 for r in data.get(name) or [] if _id(r.get('customer_id')) == cid)
                  for name in COLLECTIONS}
        out.append((cid, str(c.get('name') or f'Customer {cid}')[:255], counts))
    return out
