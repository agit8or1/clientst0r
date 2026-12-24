"""ITFlow export rows -> canonical records, and the value mappings.

Pure functions, like the rest of ``normalize``: the same staged row and the
same plan mappings (``plan.type_overrides``) always give the same canonical
record.

Value mappings (configurable per plan, with defaults shown on the mapping
page before anything is written):

    itflow_ticket_status    source status name -> TicketStatus slug
    itflow_ticket_priority  source priority    -> TicketPriority code
    itflow_ticket_type      source category    -> TicketType slug
    itflow_queue            "*"                -> Queue slug
    itflow_contract_type    source type        -> Contract.contract_type
    itflow_contract_status  source status      -> draft / expired / cancelled
                            (never active: activation needs an e-signature)
    itflow_archived         "*"                -> skip / import
"""
from __future__ import annotations

import datetime
import html
import re
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from .normalize import Canonical, _link, _s, asset_type_for, split_name
from django.utils import timezone

MAPPING_GROUPS = ('itflow_ticket_status', 'itflow_ticket_priority', 'itflow_ticket_type', 'itflow_queue',
                  'itflow_contract_type', 'itflow_contract_status', 'itflow_archived')

DEFAULT_STATUS = {
    'new': 'new', 'open': 'in-progress', 'in progress': 'in-progress', 'assigned': 'assigned',
    'on hold': 'waiting-on-client', 'pending': 'waiting-on-client', 'waiting': 'waiting-on-client',
    'waiting on client': 'waiting-on-client', 'waiting on vendor': 'waiting-on-vendor',
    'scheduled': 'scheduled', 'resolved': 'resolved', 'closed': 'closed', 'auto close': 'closed',
    'cancelled': 'cancelled', 'canceled': 'cancelled',
}
# ITFlow's built-in status ids, for exports that leave out ticket_statuses.
ITFLOW_BUILTIN_STATUSES = {'1': 'New', '2': 'Open', '3': 'On Hold', '4': 'Resolved', '5': 'Closed'}
DEFAULT_PRIORITY = {'critical': 'P1', 'urgent': 'P1', 'high': 'P2', 'medium': 'P3', 'normal': 'P3',
                    'low': 'P4'}
DEFAULT_TICKET_TYPE = 'incident'
DEFAULT_QUEUE = 'helpdesk'
CONTRACT_TYPE_WORDS = (('block', 'block_hours'), ('prepaid', 'block_hours'), ('retainer', 'retainer'),
                       ('managed', 'managed_services'), ('fixed', 'managed_services'),
                       ('incident', 'per_incident'), ('hourly', 'per_incident'))
CONTRACT_STATUSES = ('draft', 'expired', 'cancelled')


def _id(value):
    """Source id as text; '' for empty / 0 (ITFlow uses 0 for 'none')."""
    v = _s(value)
    return '' if v in ('', '0', 'None', 'NULL') else v


def is_archived(raw, prefix):
    return _s(raw.get(f'{prefix}_archived_at')) not in ('', 'NULL', 'None')


def parse_dt(value):
    """'2025-03-04 10:11:12' (ITFlow datetime) -> aware ISO string, or None."""
    v = _s(value)
    if not v or v.startswith('0000'):
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            # ITFlow keeps wall-clock times in the install's zone: made aware below.
            dt = datetime.datetime.strptime(v[:19], fmt)  # noqa: DTZ007 - made aware below (117.137)
            break
        except ValueError:
            continue
    else:
        return None
    # Stored in UTC form so the value written, read back and compared on a
    # rerun is the same string (an offset form would differ after a reload).
    from django.utils import timezone
    aware = timezone.make_aware(dt, timezone.get_default_timezone())
    return aware.astimezone(datetime.timezone.utc).isoformat()


def parse_date(value):
    v = _s(value)
    if not v or v.startswith('0000'):
        return None
    try:
        return datetime.date.fromisoformat(v[:10]).isoformat()
    except ValueError:
        return None


def money(value):
    try:
        return Decimal(_s(value) or '0').quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return Decimal('0.00')


def worked_seconds(value):
    """ITFlow TIME 'HH:MM:SS' -> seconds (0 when empty / invalid)."""
    v = _s(value)
    m = re.fullmatch(r'(-?)(\d+):(\d{1,2})(?::(\d{1,2}))?', v)
    if not m or m.group(1):
        return 0
    return int(m.group(2)) * 3600 + int(m.group(3)) * 60 + int(m.group(4) or 0)


def minutes_for(seconds):
    """Whole minutes for a worked duration: rounded, at least 1 for any time."""
    if seconds <= 0:
        return 0
    return max(1, int((seconds + 30) // 60))


class _Text(HTMLParser):
    BLOCK = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre',
             'table', 'ul', 'ol'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        elif tag == 'li':
            self.out.append('\n- ')
        elif tag in self.BLOCK:
            self.out.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(value):
    """Ticket details and replies are HTML in ITFlow; tickets here are text."""
    v = _s(value)
    if '<' not in v:
        return html.unescape(v)
    p = _Text()
    try:
        p.feed(v)
        p.close()
    except Exception:  # noqa: BLE001 - malformed markup: fall back to tag stripping
        return re.sub(r'<[^>]+>', '', html.unescape(v)).strip()
    text = ''.join(p.out).replace('\xa0', ' ')
    text = '\n'.join(line.rstrip() for line in text.split('\n'))
    return re.sub(r'\n{3,}', '\n\n', text).strip()


# ---------------------------------------------------------------------------
# Value mappings
# ---------------------------------------------------------------------------

def _override(overrides, group, value):
    return (overrides.get(group) or {}).get(_s(value))


def status_slug(name, closed, overrides):
    choice = _override(overrides, 'itflow_ticket_status', name)
    if choice:
        return choice
    found = DEFAULT_STATUS.get(_s(name).lower())
    if found:
        return found
    return 'closed' if closed else 'new'


def priority_code(name, overrides):
    return _override(overrides, 'itflow_ticket_priority', name) or DEFAULT_PRIORITY.get(_s(name).lower(), 'P3')


def ticket_type_slug(category, overrides):
    return _override(overrides, 'itflow_ticket_type', category) or DEFAULT_TICKET_TYPE


def queue_slug(overrides):
    return _override(overrides, 'itflow_queue', '*') or DEFAULT_QUEUE


def contract_type(value, overrides):
    choice = _override(overrides, 'itflow_contract_type', value)
    if choice:
        return choice
    lowered = _s(value).lower()
    for word, kind in CONTRACT_TYPE_WORDS:
        if word in lowered:
            return kind
    return 'block_hours'


def contract_status(value, end_date, overrides):
    choice = _override(overrides, 'itflow_contract_status', value)
    if choice in CONTRACT_STATUSES:
        return choice
    lowered = _s(value).lower()
    if lowered in ('cancelled', 'canceled', 'terminated'):
        return 'cancelled'
    if lowered == 'expired' or (end_date and end_date < timezone.localdate().isoformat()):
        return 'expired'
    return 'draft'


def import_archived(overrides):
    return _override(overrides, 'itflow_archived', '*') == 'import'


# ---------------------------------------------------------------------------
# Canonical records
# ---------------------------------------------------------------------------

ARCHIVE_PREFIX = {'location': 'location', 'contact': 'contact', 'asset': 'asset', 'credential': 'credential',
                  'document': 'document', 'contract': 'contract', 'ticket': 'ticket', 'invoice': 'invoice',
                  'ticket_reply': 'ticket_reply', 'ticket_time': 'ticket_reply', 'file': 'file'}


def itflow_canonical(source_type, raw, secrets, overrides):
    c = _canonical(source_type, raw, secrets, overrides)
    prefix = ARCHIVE_PREFIX.get(source_type)
    if prefix and is_archived(raw, prefix) and not c.unavailable and not import_archived(overrides):
        c.unavailable = 'archived in the source (switch "Archived records" to import on the mapping page)'
        c.unavailable_kind = 'archived'
    return c


def _canonical(source_type, raw, secrets, overrides):
    sid = raw.get('id')
    if source_type == 'location':
        name = _s(raw.get('location_name')) or f'Location {sid}'
        return Canonical('location', name, fields={
            'name': name, 'street_address': _s(raw.get('location_address')),
            'city': _s(raw.get('location_city')), 'state': _s(raw.get('location_state')),
            'postal_code': _s(raw.get('location_zip')),
            'country': _s(raw.get('location_country')) or 'United States',
            'phone': _s(raw.get('location_phone')),
            'notes': '\n\n'.join(filter(None, [_s(raw.get('location_description')),
                                               _s(raw.get('location_notes'))])),
            'is_primary': _s(raw.get('location_primary')) in ('1', 'True', 'true'),
        })
    if source_type == 'contact':
        first, last = split_name(raw.get('contact_name'))
        c = Canonical('contact', _s(raw.get('contact_name')) or f'Contact {sid}', fields={
            'first_name': first or '(unknown)', 'last_name': last,
            'email': _s(raw.get('contact_email')),
            'phone': _s(raw.get('contact_phone')) or _s(raw.get('contact_mobile')),
            'title': _s(raw.get('contact_title')),
            'notes': _s(raw.get('contact_notes')),
        })
        c.links = [l for l in [_link('location', 'location', _id(raw.get('contact_location_id')))] if l]
        if _s(raw.get('contact_mobile')) and _s(raw.get('contact_phone')):
            c.skipped_fields.append('contact_mobile (one phone number per contact)')
        return c
    if source_type == 'asset':
        name = _s(raw.get('asset_name')) or f'Asset {sid}'
        c = Canonical('asset', name, fields={
            'name': name, 'asset_type': asset_type_for(raw.get('asset_type')),
            'serial_number': _s(raw.get('asset_serial')), 'manufacturer': _s(raw.get('asset_make')),
            'model': _s(raw.get('asset_model')), 'os_name': _s(raw.get('asset_os')),
            'notes': '\n\n'.join(filter(None, [_s(raw.get('asset_description')), _s(raw.get('asset_notes'))])),
            'custom_fields': {'imported_from': 'itflow', 'itflow_id': str(sid),
                              'asset_type': _s(raw.get('asset_type')),
                              'status': _s(raw.get('asset_status')),
                              'purchase_date': parse_date(raw.get('asset_purchase_date')),
                              'warranty_expire': parse_date(raw.get('asset_warranty_expire'))},
        })
        c.links = [l for l in [
            _link('primary_contact', 'contact', _id(raw.get('asset_contact_id'))),
            _link('location', 'location', _id(raw.get('asset_location_id'))),
        ] if l]
        return c
    if source_type == 'credential':
        title = _s(raw.get('credential_name')) or f'Credential {sid}'
        c = Canonical('password', title, fields={
            'title': title, 'username': _s(raw.get('credential_username')),
            'url': _s(raw.get('credential_uri')),
            'notes': '\n\n'.join(filter(None, [_s(raw.get('credential_description')),
                                               _s(raw.get('credential_note'))])),
        }, secrets={k: v for k, v in (secrets or {}).items() if k in ('password', 'otp_secret')})
        c.links = [l for l in [
            _link('resource', 'asset', _id(raw.get('credential_asset_id'))),
            _link('resource', 'contact', _id(raw.get('credential_contact_id'))),
        ] if l]
        if raw.get('_value_unreadable'):
            c.unavailable = raw['_value_unreadable']
            c.unavailable_kind = 'permission'
        return c
    if source_type == 'document':
        title = _s(raw.get('document_name')) or f'Document {sid}'
        return Canonical('document', title, fields={
            'title': title[:255], 'content_type': 'html',
            'body': _s(raw.get('document_content')) or _s(raw.get('document_markdown')),
        })
    if source_type == 'contract':
        name = _s(raw.get('contract_name')) or f'Contract {sid}'
        start = parse_date(raw.get('contract_start_date')) or parse_date(raw.get('contract_created_at'))
        end = parse_date(raw.get('contract_end_date'))
        notes = [f'Imported from ITFlow contract #{sid}.']
        for label, key in (('Source status', 'contract_status'), ('Source type', 'contract_type'),
                           ('Support hours', 'contract_support_hours'), ('Details', 'contract_details'),
                           ('Notes', 'contract_notes')):
            if _s(raw.get(key)):
                notes.append(f'{label}: {html_to_text(raw.get(key))}')
        c = Canonical('contract', name, fields={
            'name': name[:200], 'contract_type': contract_type(raw.get('contract_type'), overrides),
            'status': contract_status(raw.get('contract_status'), end, overrides),
            'start_date': start, 'end_date': end,
            'hourly_rate': str(money(raw.get('contract_rate_standard'))),
            'overage_rate': str(money(raw.get('contract_rate_after_hours'))),
            'total_hours': str(money(raw.get('contract_monthly_hours'))),
            'auto_renew': _s(raw.get('contract_auto_renew')) in ('1', 'True', 'true'),
            'notice_period_days': _s(raw.get('contract_notice_days')) or None,
            'payment_terms_days': _s(raw.get('contract_net_terms')) or None,
            'notes': '\n'.join(notes),
        })
        if not start:
            c.unavailable = 'the contract has no start date'
            c.unavailable_kind = 'invalid'
        return c
    if source_type == 'ticket':
        number = f"{_s(raw.get('ticket_prefix'))}{_s(raw.get('ticket_number'))}" or f'#{sid}'
        subject = _s(raw.get('ticket_subject')) or f'Ticket {number}'
        closed = bool(parse_dt(raw.get('ticket_closed_at')))
        status_name = _s(raw.get('_status_name'))
        c = Canonical('ticket', f'{number} {subject}', fields={
            'subject': subject[:300],
            'description': html_to_text(raw.get('ticket_details')),
            '_status': status_slug(status_name, closed, overrides),
            '_priority': priority_code(raw.get('ticket_priority'), overrides),
            '_type': ticket_type_slug(raw.get('ticket_category'), overrides),
            '_queue': queue_slug(overrides),
            'source': 'import',
            'vendor_ticket_number': _s(raw.get('ticket_vendor_ticket_number'), 100),
            'custom_fields': {'imported_from': 'itflow', 'source_reference': number,
                              'source_id': str(sid), 'source_status': status_name,
                              'source_priority': _s(raw.get('ticket_priority')),
                              'source_category': _s(raw.get('ticket_category')),
                              'billable': _s(raw.get('ticket_billable')) in ('1', 'True', 'true')},
            '_created_at': parse_dt(raw.get('ticket_created_at')),
            'resolved_at': parse_dt(raw.get('ticket_resolved_at')),
            'closed_at': parse_dt(raw.get('ticket_closed_at')),
            'first_response_at': parse_dt(raw.get('ticket_first_response_at')),
        })
        c.links = [l for l in [
            _link('contact', 'contact', _id(raw.get('ticket_contact_id'))),
            _link('asset', 'asset', _id(raw.get('ticket_asset_id'))),
            _link('site', 'location', _id(raw.get('ticket_location_id'))),
        ] if l]
        if _id(raw.get('ticket_assigned_to')):
            email = _s(raw.get('_assignee_email'))
            if email:
                c.fields['_assignee_email'] = email[:254]
            else:
                c.skipped_fields.append('ticket_assigned_to (the export has no e-mail for this technician; '
                                        'left unassigned)')
        return c
    if source_type == 'ticket_reply':
        body = html_to_text(raw.get('ticket_reply')) or '(empty reply)'
        kind = _s(raw.get('ticket_reply_type')).lower()
        author = _s(raw.get('_by_name')) or _s(raw.get('ticket_reply_from_name'))
        c = Canonical('ticket_comment', f"Reply {sid} on ticket {raw.get('ticket_reply_ticket_id')}", fields={
            'body': body, 'is_internal': kind == 'internal',
            'author_name': author[:200],
            'author_email': _s(raw.get('ticket_reply_from_email'))[:254],
            'source': 'import',
            '_created_at': parse_dt(raw.get('ticket_reply_created_at')),
        })
        c.links = [l for l in [_link('ticket', 'ticket', _id(raw.get('ticket_reply_ticket_id')))] if l]
        return c
    if source_type == 'ticket_time':
        seconds = worked_seconds(raw.get('ticket_reply_time_worked'))
        minutes = minutes_for(seconds)
        start = parse_dt(raw.get('ticket_reply_work_start')) or parse_dt(raw.get('ticket_reply_created_at'))
        end = parse_dt(raw.get('ticket_reply_work_end'))
        if start and not end:
            end = (datetime.datetime.fromisoformat(start) + datetime.timedelta(seconds=seconds)).isoformat()
        who = _s(raw.get('_by_name'))
        c = Canonical('time_entry', f"{minutes} min on ticket {raw.get('ticket_reply_ticket_id')}", fields={
            'started_at': start, 'ended_at': end, 'duration_minutes': minutes,
            'is_billable': bool(raw.get('_ticket_billable')),
            'notes': (f'Imported from ITFlow reply #{sid}' + (f' by {who}' if who else '')
                      + f' ({_s(raw.get("ticket_reply_time_worked"))} worked).'),
            '_seconds': seconds,
            '_user_email': _s(raw.get('_by_email'))[:254],
        })
        c.links = [l for l in [_link('ticket', 'ticket', _id(raw.get('ticket_reply_ticket_id')))] if l]
        if not start:
            c.unavailable = 'the time entry has no date'
            c.unavailable_kind = 'invalid'
        return c
    if source_type == 'ticket_attachment':
        meta = raw.get('_file') or {}
        parent = raw.get('_parent') or {}
        c = Canonical('ticket_attachment', meta.get('file_name') or f'Attachment {sid}', fields={
            'filename': _s(meta.get('file_name'), 255),
            'content_type': _s(meta.get('content_type'), 100),
            'is_internal': bool(raw.get('_internal')),
            '_size': meta.get('size') or 0,
        })
        c.links = [l for l in [
            _link('ticket', 'ticket', parent.get('source_id')),
            _link('comment', 'ticket_reply', _id(raw.get('_reply_id'))),
        ] if l]
        if meta.get('rejected'):
            c.unavailable = meta['rejected']
            c.unavailable_kind = meta.get('rejected_kind') or 'invalid'
        return c
    if source_type == 'file':
        name = _s(raw.get('file_name')) or f'File {sid}'
        c = Canonical('attachment', name, fields={'original_filename': name[:255],
                                                  'description': _s(raw.get('file_description'))})
        c.unavailable = ('client-level file: Clientst0r keeps files on a record (asset, document, contact, '
                         'credential or ticket), and this file has none in the source')
        c.unavailable_kind = 'not_supported'
        return c
    if source_type == 'invoice':
        return _invoice(sid, raw)
    raise ValueError(f'unknown ITFlow record type {source_type}')


def _invoice(sid, raw):
    """95.8: imported read-only history (psa.billing.imported)."""
    from . import canon
    pays = [{'date': p.get('payment_date'), 'amount': p.get('payment_amount'), 'method': p.get('payment_method'),
             'reference': p.get('payment_reference')} for p in raw.get('_payments') or []]
    lines = [{'description': ' - '.join(filter(None, [_s(i.get('item_name')), _s(i.get('item_description'))])),
              'quantity': i.get('item_quantity'), 'unit_price': i.get('item_price'), 'total': i.get('item_total')}
             for i in raw.get('_items') or []]
    return canon.invoice('itflow', 'ITFlow', sid,
                         number=f"{_s(raw.get('invoice_prefix'))}{_s(raw.get('invoice_number'))}",
                         date=raw.get('invoice_date'), due=raw.get('invoice_due'), total=raw.get('invoice_amount'),
                         currency=raw.get('invoice_currency_code'), status=raw.get('invoice_status'),
                         lines=lines, payments=pays)
