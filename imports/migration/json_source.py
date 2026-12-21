"""Generic JSON import as a plan source (95.11).

Stages ONE customer of a file in the Clientst0r import format
(``imports.services.json_import``, docs/importing-json.md) and turns its
records into canonical records. From there the file goes through exactly the
same plan (the dry run), value mapping, duplicate detection, apply, rollback
and verification as the other plan-based importers.

Each record is checked on its own: a record with a problem (no name, a bad
e-mail address or date, a value of the wrong type) becomes an "unavailable"
plan item whose reason names the problem, and appears in the error report;
the other records are not affected. Fields that are not part of the format
are listed as skipped on the record.
"""
from __future__ import annotations

import re

from django.core.validators import validate_email
from django.core.exceptions import ValidationError

from . import canon
from .normalize import Canonical, _s
from .sources import Stager

TYPES = {'contacts': 'contact', 'assets': 'asset', 'tickets': 'ticket', 'documents': 'document'}
SCALAR = (str, int, float, bool)
DATE_FIELDS = ('created_at', 'resolved_at', 'closed_at')
DOC_FORMATS = {'markdown': 'markdown', 'html': 'html'}


def _record_name(row):
    return (row.get('name') or row.get('subject') or row.get('title')
            or ' '.join(filter(None, [_s(row.get('first_name')), _s(row.get('last_name'))])))


class JSONStager(Stager):
    """No network: reads the uploaded file kept on the plan (never served,
    deleted once staged)."""
    source_system = 'json'

    def __init__(self, plan, transport=None, data=None):
        self.plan = plan
        self.job = plan.import_job
        self.org_sid = str(plan.source_organization_id)
        self.transport = None
        self.data = data
        self.unavailable = []
        self.records = {}
        self.staged_bytes = 0
        self.heartbeat = lambda message='': None

    def load(self):
        from imports.services.json_import import parse
        if not self.plan.source_bundle:
            from imports.services.json_import import JSONImportError
            raise JSONImportError('the uploaded file is no longer here; upload it again')
        with self.plan.source_bundle.open('rb') as fh:
            return parse(fh.read())

    def fetch(self):
        from imports.services.json_import import FIELDS, JSONImportError, _id
        data = self.data if self.data is not None else self.load()
        customer = next((c for c in data['customers'] if _id(c.get('id')) == self.org_sid), None)
        if customer is None:
            raise JSONImportError(f'customer {self.org_sid} is not in the file')
        self.heartbeat('reading the file')
        for collection, stype in TYPES.items():
            for row in data.get(collection) or []:
                if _id(row.get('customer_id')) == self.org_sid:
                    self.stage_row(collection, stype, row, FIELDS)
        return _s(customer.get('name')) or f'Customer {self.org_sid}'

    def stage_row(self, collection, stype, row, fields):
        """Stage one record of this customer (a ticket with its comments)."""
        from imports.services.json_import import _id
        rid = _id(row['id'])
        raw = {k: v for k, v in row.items() if k != 'comments'}
        raw['id'] = rid
        raw['_unknown'] = sorted(set(row) - fields[collection])
        if stype == 'ticket':
            raw['_values'] = {'status': _s(row.get('status')), 'priority': _s(row.get('priority')),
                              'category': _s(row.get('category')),
                              'closed': bool(_s(row.get('closed_at')) or _s(row.get('resolved_at')))}
            self.stage_comments(rid, row.get('comments') or [], fields['comments'])
        self.put(stype, raw, name=_record_name(row))

    def stage_comments(self, ticket_id, comments, allowed):
        from imports.services.json_import import _id
        for c in comments:
            raw = dict(c, id=f'{ticket_id}:{_id(c["id"])}', _ticket_id=ticket_id,
                       _unknown=sorted(set(c) - allowed))
            self.put('ticket_comment', raw, name=f'comment {raw["id"]}')

    def stage(self):
        plan = super().stage()
        plan.delete_bundle()  # the upload goes once its records are in the staging
        return plan


# ---------------------------------------------------------------------------
# Per-record validation
# ---------------------------------------------------------------------------

def _type_errors(raw):
    errors = []
    for key, value in raw.items():
        if key.startswith('_') or key == 'id':
            continue
        if value is not None and not isinstance(value, SCALAR):
            errors.append(f'{key} must be text, a number or true/false')
    return errors


def _email_error(value, field='email'):
    if not _s(value):
        return []
    try:
        validate_email(_s(value))
    except ValidationError:
        return [f'{field} "{_s(value)[:80]}" is not a valid e-mail address']
    return []


def _date_errors(raw, fields):
    return [f'{f} "{_s(raw.get(f))[:40]}" is not an ISO 8601 date-time' for f in fields
            if _s(raw.get(f)) and canon.parse_iso(raw.get(f)) is None]


def _contact_errors(raw):
    errors = []
    if not any(_s(raw.get(k)) for k in ('first_name', 'last_name', 'name', 'email')):
        errors.append('a contact needs a name or an e-mail address')
    return errors + _email_error(raw.get('email'))


def _asset_errors(raw):
    errors = []
    if not _s(raw.get('name')) and not _s(raw.get('hostname')):
        errors.append('an asset needs a name or a hostname')
    if _s(raw.get('mac_address')) and not re.fullmatch(r'[0-9A-Fa-f]{2}([:-]?[0-9A-Fa-f]{2}){5}',
                                                        _s(raw.get('mac_address'))):
        errors.append(f'mac_address "{_s(raw.get("mac_address"))[:40]}" is not a MAC address')
    return errors


def _ticket_errors(raw):
    errors = [] if _s(raw.get('subject')) else ['a ticket needs a subject']
    return errors + _date_errors(raw, DATE_FIELDS) + _email_error(raw.get('assignee_email'), 'assignee_email')


def _comment_errors(raw):
    errors = [] if _s(raw.get('body')) else ['a comment needs a body']
    return errors + _date_errors(raw, ('created_at',)) + _email_error(raw.get('author_email'), 'author_email')


def _document_errors(raw):
    errors = [] if _s(raw.get('title')) else ['a document needs a title']
    if _s(raw.get('format')) and _s(raw.get('format')).lower() not in DOC_FORMATS:
        errors.append('format must be "markdown" or "html"')
    return errors


RECORD_CHECKS = {'contact': _contact_errors, 'asset': _asset_errors, 'ticket': _ticket_errors,
                 'ticket_comment': _comment_errors, 'document': _document_errors}


def record_errors(source_type, raw):
    """Problems that keep one record out of the import (empty = fine)."""
    check = RECORD_CHECKS.get(source_type)
    return _type_errors(raw) + (check(raw) if check else [])

# ---------------------------------------------------------------------------
# Canonical records
# ---------------------------------------------------------------------------

def _build(source_type, raw, overrides):
    sid = raw.get('id')
    if source_type == 'contact':
        return canon.contact(sid, raw.get('first_name'), raw.get('last_name'), full=raw.get('name'),
                             email=raw.get('email'), phone=raw.get('phone'), title=raw.get('title'),
                             notes=raw.get('notes'))
    if source_type == 'asset':
        return canon.asset('json', sid, raw.get('name'), asset_type=raw.get('asset_type'),
                           serial=raw.get('serial_number'), tag=raw.get('asset_tag'),
                           manufacturer=raw.get('manufacturer'), model=raw.get('model'),
                           hostname=raw.get('hostname'), ip=raw.get('ip_address'), mac=raw.get('mac_address'),
                           os_name=raw.get('os_name'), notes=raw.get('notes'),
                           custom={'asset_type': _s(raw.get('asset_type'))}, contact_id=_s(raw.get('contact_id')))
    if source_type == 'ticket':
        return canon.ticket('json', sid, overrides, reference=_s(raw.get('reference')) or f'#{sid}',
                            subject=raw.get('subject'), description=raw.get('description'),
                            status=raw.get('status'), priority=raw.get('priority'), category=raw.get('category'),
                            created=raw.get('created_at'), resolved=raw.get('resolved_at'),
                            closed=raw.get('closed_at'), assignee_email=raw.get('assignee_email'),
                            contact_id=_s(raw.get('contact_id')), asset_id=_s(raw.get('asset_id')))
    if source_type == 'ticket_comment':
        return canon.comment(sid, raw.get('_ticket_id'), raw.get('body'), internal=bool(raw.get('internal')),
                             author_name=raw.get('author_name'), author_email=raw.get('author_email'),
                             created=raw.get('created_at'))
    if source_type == 'document':
        title = _s(raw.get('title')) or f'Document {sid}'
        return Canonical('document', title, fields={
            'title': title[:255], 'body': _s(raw.get('body')),
            'content_type': DOC_FORMATS.get(_s(raw.get('format')).lower(), 'markdown')})
    raise ValueError(f'unknown JSON import record type {source_type}')


def json_canonical(source_type, raw, secrets, overrides):
    errors = record_errors(source_type, raw)
    if errors:
        c = Canonical(source_type, _s(raw.get('id')))  # the JSON source types are the kinds
        c.unavailable, c.unavailable_kind = 'invalid record: ' + '; '.join(errors), 'invalid'
        return c
    c = _build(source_type, raw, overrides)
    c.skipped_fields += [f'{k} (not part of the import format)' for k in raw.get('_unknown') or []]
    return c
