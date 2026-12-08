"""116.28: CSV import (staged, previewed, rolled back) and bulk edit for the
Customer 360 record types in customer360.record_types.

Import:  stage(...) parses the file into an ImportBatch, maps the columns to
         the record's form fields and validates every row with the record's
         own form (duplicates found by the type's natural key); the preview
         shows each row's outcome; commit(...) creates the valid rows (skipping
         or reporting duplicates) and remembers what it created; rollback(...)
         deletes those records again (soft delete: each one stays restorable).
Bulk:    bulk_apply(...) sets one simple field, archives, restores or deletes
         the chosen records, each change validated by the record's form.

Everything is done as the person (customer360.history.acting), so it is in the
change history with source ``import`` / ``bulk``, passes the customer's change
rules and fires the webhooks.
"""
from __future__ import annotations

import csv
import io

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import history, record_types

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000


class ImportError_(ValueError):
    pass


def parse_csv(raw: bytes):
    if len(raw) > MAX_BYTES:
        raise ImportError_('The file is larger than 2 MB.')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ImportError_('Save the file as UTF-8 CSV.')
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportError_('The file is empty.')
    columns = [h.strip() for h in header]
    if not any(columns):
        raise ImportError_('The first row must name the columns.')
    rows = []
    for raw_row in reader:
        if not any((c or '').strip() for c in raw_row):
            continue
        rows.append({columns[i]: (raw_row[i] if i < len(raw_row) else '').strip()
                     for i in range(len(columns)) if columns[i]})
        if len(rows) > MAX_ROWS:
            raise ImportError_(f'The file has more than {MAX_ROWS} rows; split it.')
    if not rows:
        raise ImportError_('The file has no data rows.')
    return columns, rows


def _norm(text):
    return ''.join(ch for ch in str(text).lower() if ch.isalnum())


def default_mapping(form, columns):
    fields = record_types.importable_fields(form)
    by_norm = {}
    for name in fields:
        by_norm.setdefault(_norm(name), name)
        by_norm.setdefault(_norm(form.fields[name].label or ''), name)
    return {c: by_norm.get(_norm(c), '') for c in columns if c}


def _row_data(form, mapping, row, base=None):
    data = dict(base or {})
    for column, field in mapping.items():
        if field and field in form.fields:
            value = row.get(column, '')
            if value == '':
                continue
            data[field] = record_types.coerce(form, field, value)
    return data


def find_duplicate(rt, org, data):
    if rt.dup_lookup is not None:
        return rt.dup_lookup(rt, org, data)
    filters = {}
    model = rt.model
    for name in rt.dup_fields:
        value = data.get(name)
        if value in (None, '', []):
            return None
        f = model._meta.get_field(name)
        if f.is_relation:
            filters[f'{name}_id'] = value
        else:
            filters[f'{name}__iexact'] = value
    try:
        qs = rt.queryset(org).filter(**filters)
        if rt.archive_field:
            qs = qs.filter(**{rt.archive_field: False})
        return qs.first()
    except (ValueError, TypeError):   # an unresolved related record: the form reports it
        return None


def _validate_rows(batch, rt, org, user):
    results = []
    blank = record_types.form_for(rt, org, user)
    base = record_types.defaults_data(rt, org, user)
    seen = set()
    for index, row in enumerate(batch.rows, start=1):
        data = _row_data(blank, batch.mapping, row, base)
        dup = find_duplicate(rt, org, data)
        key = tuple(str(data.get(n, '')).lower() for n in rt.dup_fields)
        form = record_types.form_for(rt, org, user, data=data)
        entry = {'row': index, 'errors': [], 'existing_id': None}
        if dup is not None:   # checked first: the form's own uniqueness check would call it an error
            entry['status'] = 'duplicate'
            entry['existing_id'] = dup.pk
        elif not form.is_valid():
            entry['status'] = 'error'
            entry['errors'] = [f'{form.fields[k].label if k in form.fields else k}: {" ".join(v)}'
                               for k, v in form.errors.items()]
        elif all(key) and key in seen:
            entry['status'] = 'duplicate'
            entry['errors'] = ['The same record appears earlier in the file.']
        else:
            entry['status'] = 'valid'
        if all(key):
            seen.add(key)
        results.append(entry)
    return results


def stage(rt, org, user, filename, raw, mapping=None, skip_duplicates=True):
    from .models import ImportBatch
    columns, rows = parse_csv(raw)
    blank = record_types.form_for(rt, org, user)
    if mapping is None:
        mapping = default_mapping(blank, columns)
    allowed = set(record_types.importable_fields(blank))
    mapping = {c: (f if f in allowed else '') for c, f in mapping.items() if c in columns}
    if not any(mapping.values()):
        raise ImportError_('None of the columns matches a field of this record; check the header row.')
    batch = ImportBatch(organization=org, record_type=rt.segment, filename=(filename or '')[:255],
                        columns=columns, mapping=mapping, rows=rows, skip_duplicates=skip_duplicates,
                        created_by=user)
    batch.results = _validate_rows(batch, rt, org, user)
    batch.save()
    return batch


def remap(batch, rt, user, mapping):
    blank = record_types.form_for(rt, batch.organization, user)
    allowed = set(record_types.importable_fields(blank))
    batch.mapping = {c: (mapping.get(c) if mapping.get(c) in allowed else '') for c in batch.columns if c}
    batch.results = _validate_rows(batch, rt, batch.organization, user)
    batch.save(update_fields=['mapping', 'results'])
    return batch


def commit(batch, rt, user, request=None):
    """Create the valid rows (validated again). Returns the batch."""
    from .models import ImportBatch
    org = batch.organization
    if batch.status != ImportBatch.STATUS_STAGED:
        raise ValueError('This import has already been run.')
    results = _validate_rows(batch, rt, org, user)
    created = []
    blank = record_types.form_for(rt, org, user)
    base = record_types.defaults_data(rt, org, user)
    with history.acting(user, 'import', request), transaction.atomic():
        for entry, row in zip(results, batch.rows):
            if entry['status'] == 'duplicate' and batch.skip_duplicates:
                entry['status'] = 'skipped'
                continue
            if entry['status'] != 'valid':
                continue
            form = record_types.form_for(rt, org, user, data=_row_data(blank, batch.mapping, row, base))
            if not form.is_valid():
                entry['status'] = 'error'
                continue
            obj = record_types.save(rt, form, org, user)
            entry['status'] = 'created'
            entry['created_id'] = obj.pk
            created.append(obj.pk)
        batch.results = results
        batch.created_ids = created
        batch.status = ImportBatch.STATUS_COMMITTED
        batch.committed_at = timezone.now()
        batch.committed_by = user
        batch.save(update_fields=['results', 'created_ids', 'status', 'committed_at', 'committed_by'])
    return batch


def rollback(batch, rt, user, request=None):
    """Delete what the import created (each record stays restorable from the
    Deleted records page). Returns the number removed."""
    from .models import ImportBatch
    if batch.status != ImportBatch.STATUS_COMMITTED:
        raise ValueError('Only an import that ran can be rolled back.')
    removed = 0
    with history.acting(user, 'import', request), transaction.atomic():
        for obj in rt.queryset(batch.organization).filter(pk__in=batch.created_ids or []):
            obj.delete()
            removed += 1
        batch.status = ImportBatch.STATUS_ROLLED_BACK
        batch.rolled_back_at = timezone.now()
        batch.rolled_back_by = user
        batch.save(update_fields=['status', 'rolled_back_at', 'rolled_back_by'])
    return removed


def template_csv(rt, org, user):
    blank = record_types.form_for(rt, org, user)
    out = io.StringIO()
    csv.writer(out).writerow(record_types.importable_fields(blank))
    return out.getvalue()


# -- bulk edit ------------------------------------------------------------------------

BULK_OPS = ('set', 'archive', 'unarchive', 'delete')


def bulk_apply(rt, org, user, ids, op, field=None, value=None, request=None):
    """Apply one operation to the chosen records of `org`. Returns
    (changed, [(record, message)] failures). Each record is its own change, so
    one invalid record does not stop the others."""
    if op not in BULK_OPS:
        raise ValueError('Unknown bulk operation.')
    qs = rt.queryset(org).filter(pk__in=[int(i) for i in ids if str(i).isdigit()])
    blank = record_types.form_for(rt, org, user)
    if op == 'set':
        allowed = dict(record_types.bulk_fields(blank))
        if field not in allowed:
            raise ValueError('That field cannot be changed in bulk.')
    if op in ('archive', 'unarchive') and not rt.archive_field:
        raise ValueError(f'{rt.label} cannot be archived.')
    changed, failures = 0, []
    with history.acting(user, 'bulk', request):
        for obj in qs:
            try:
                with transaction.atomic():
                    if op == 'delete':
                        obj.delete()
                    elif op in ('archive', 'unarchive'):
                        record_types.archive(rt, obj, user, op == 'archive')
                    else:
                        unbound = record_types.form_for(rt, org, user, instance=obj)
                        data = record_types.instance_data(unbound)
                        data[field] = record_types.coerce(unbound, field, value)
                        form = record_types.form_for(rt, org, user, instance=obj, data=data)
                        if not form.is_valid():
                            failures.append((obj, ' '.join(e for errs in form.errors.values() for e in errs)))
                            continue
                        if not form.has_changed():
                            continue
                        record_types.save(rt, form, org, user)
                changed += 1
            except PermissionDenied as exc:
                failures.append((obj, str(exc)))
    return changed, failures
