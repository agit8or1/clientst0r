"""Canonical-record builders shared by the Atera, SuperOps and JSON sources
(95.10, 95.11).

Each source module turns its own field names into these few arguments; the
builders set the Clientst0r field names, the source reference kept on
imported tickets, and the links the planner resolves. Pure functions: same
input, same canonical record.
"""
from __future__ import annotations

import datetime

from . import itflow, psa_values
from .normalize import Canonical, _link, _s, asset_type_for, clean_ip, split_name


def parse_iso(value):
    """ISO 8601 date-time (with or without zone; 'Z' accepted) -> UTC ISO
    string, or None. A value without a zone is taken as UTC, which is what
    the source APIs return."""
    v = _s(value)
    if not v:
        return None
    if v.endswith('Z'):
        v = v[:-1] + '+00:00'
    try:
        dt = datetime.datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc).isoformat()


def location(sid, name, street='', street2='', city='', state='', postal='', country='', phone='', notes=''):
    name = _s(name) or f'Location {sid}'
    return Canonical('location', name, fields={
        'name': name, 'street_address': _s(street), 'street_address_2': _s(street2), 'city': _s(city),
        'state': _s(state), 'postal_code': _s(postal), 'country': _s(country) or 'United States',
        'phone': _s(phone), 'notes': _s(notes)})


def contact(sid, first='', last='', full='', email='', phone='', title='', notes='', location_id=None):
    first, last = _s(first), _s(last)
    if not first and not last:
        first, last = split_name(full)
    c = Canonical('contact', ' '.join(filter(None, [first, last])) or _s(email) or f'Contact {sid}', fields={
        'first_name': first or '(unknown)', 'last_name': last, 'email': _s(email), 'phone': _s(phone),
        'title': _s(title), 'notes': _s(notes)})
    c.links = [l for l in [_link('location', 'location', location_id)] if l]
    return c


def asset(system, sid, name, asset_type='', serial='', tag='', manufacturer='', model='', hostname='',
          ip='', mac='', os_name='', notes='', custom=None, contact_id=None, location_id=None):
    name = _s(name) or _s(hostname) or f'Asset {sid}'
    cf = {'imported_from': system, f'{system}_id': str(sid)}
    cf.update({k: v for k, v in (custom or {}).items() if v not in (None, '')})
    c = Canonical('asset', name, fields={
        'name': name, 'asset_type': asset_type_for(asset_type), 'serial_number': _s(serial),
        'asset_tag': _s(tag), 'manufacturer': _s(manufacturer), 'model': _s(model), 'hostname': _s(hostname),
        'ip_address': clean_ip(ip), 'mac_address': _s(mac)[:17], 'os_name': _s(os_name), 'notes': _s(notes),
        'custom_fields': cf})
    if _s(ip) and not clean_ip(ip):
        c.skipped_fields.append(f'ip_address ("{_s(ip)[:60]}" is not an IP address)')
    c.links = [l for l in [_link('primary_contact', 'contact', contact_id),
                           _link('location', 'location', location_id)] if l]
    return c


def ticket(system, sid, overrides, *, reference, subject, description='', status='', priority='',
           category='', created=None, resolved=None, closed=None, first_response=None, assignee_email='',
           contact_id=None, asset_id=None, site_id=None):
    reference = _s(reference) or f'#{sid}'
    subject = _s(subject) or f'Ticket {reference}'
    closed_at = parse_iso(closed)
    fields = {
        'subject': subject[:300], 'description': _s(description), 'source': 'import',
        'custom_fields': {'imported_from': system, 'source_reference': reference, 'source_id': str(sid),
                          'source_status': _s(status), 'source_priority': _s(priority),
                          'source_category': _s(category)},
        '_created_at': parse_iso(created), 'resolved_at': parse_iso(resolved), 'closed_at': closed_at,
        'first_response_at': parse_iso(first_response),
    }
    fields.update(psa_values.ticket_fields(system, status, bool(closed_at or resolved), priority, category,
                                           overrides))
    if _s(assignee_email):
        fields['_assignee_email'] = _s(assignee_email)[:254]
    c = Canonical('ticket', f'{reference} {subject}', fields=fields)
    c.links = [l for l in [_link('contact', 'contact', contact_id), _link('asset', 'asset', asset_id),
                           _link('site', 'location', site_id)] if l]
    return c


def comment(sid, ticket_id, body, internal=False, author_name='', author_email='', created=None):
    c = Canonical('ticket_comment', f'Comment {sid} on ticket {ticket_id}', fields={
        'body': _s(body) or '(empty comment)', 'is_internal': bool(internal),
        'author_name': _s(author_name)[:200], 'author_email': _s(author_email)[:254], 'source': 'import',
        '_created_at': parse_iso(created)})
    c.links = [l for l in [_link('ticket', 'ticket', ticket_id)] if l]
    return c


def _worked_minutes(minutes, started, ended):
    """Whole minutes worked: the source's figure, else from start/end (rounded, at least 1); 0 when unknown."""
    if minutes in (None, '') and started and ended:
        seconds = (datetime.datetime.fromisoformat(ended) - datetime.datetime.fromisoformat(started)).total_seconds()
        minutes = max(1, int((seconds + 30) // 60)) if seconds > 0 else 0
    try:
        return max(0, int(minutes or 0))
    except (TypeError, ValueError):
        return 0


def _time_problem(started, minutes):
    if not started:
        return 'the time entry has no start time'
    if minutes <= 0:
        return 'the time entry has no worked time'
    return ''


def time_entry(system, sid, ticket_id, start, end=None, minutes=None, billable=False, technician_email='',
               technician_name=''):
    """Worked time. Minutes come from the source, or from start/end."""
    started, ended = parse_iso(start), parse_iso(end)
    minutes = _worked_minutes(minutes, started, ended)
    if started and not ended and minutes:
        ended = (datetime.datetime.fromisoformat(started) + datetime.timedelta(minutes=minutes)).isoformat()
    who = _s(technician_name) or _s(technician_email)
    c = Canonical('time_entry', f'{minutes} min on ticket {ticket_id}', fields={
        'started_at': started, 'ended_at': ended, 'duration_minutes': minutes, 'is_billable': bool(billable),
        'notes': f'Imported from {system} time record {sid}' + (f' by {who}' if who else '') + '.',
        '_user_email': _s(technician_email)[:254]})
    c.links = [l for l in [_link('ticket', 'ticket', ticket_id)] if l]
    problem = _time_problem(started, minutes)
    if problem:
        c.unavailable, c.unavailable_kind = problem, 'invalid'
    return c


def contract(system, sid, name, kind='', status='', start=None, end=None, notes='', hourly_rate=None,
             auto_renew=False):
    """An agreement / contract as a RECORD: always a draft, expired or
    cancelled contract, never active (activation needs an e-signature and
    starts billing), with no billing frequency. Dates are ``YYYY-MM-DD``."""
    name = _s(name) or f'Contract {sid}'
    start_d, end_d = itflow.parse_date(start), itflow.parse_date(end)
    lines = [f'Imported from {system} agreement #{sid}.']
    for label, value in (('Source status', status), ('Source type', kind)):
        if _s(value):
            lines.append(f'{label}: {_s(value)}')
    if _s(notes):
        lines.append(_s(notes))
    c = Canonical('contract', name, fields={
        'name': name[:200], 'contract_type': itflow.contract_type(kind, {}),
        'status': itflow.contract_status(status, end_d, {}), 'start_date': start_d, 'end_date': end_d,
        'hourly_rate': str(itflow.money(hourly_rate)), 'overage_rate': '0.00', 'total_hours': '0.00',
        'auto_renew': bool(auto_renew), 'notice_period_days': None, 'payment_terms_days': None,
        'notes': '\n'.join(lines)})
    if not start_d:
        c.unavailable, c.unavailable_kind = 'the contract has no start date', 'invalid'
    return c


def dig(value, *keys):
    """``dig(row, 'type', 'name')`` -> text of row['type']['name'], '' when any step is missing."""
    for key in keys:
        if not isinstance(value, dict):
            return ''
        value = value.get(key)
    return '' if value is None or isinstance(value, (dict, list)) else _s(value)


def hours_to_minutes(hours):
    """Decimal hours from a source (``0.75``) -> whole minutes; None when unreadable or zero."""
    try:
        minutes = int(round(float(hours) * 60))
    except (TypeError, ValueError):
        return None
    return minutes if minutes > 0 else None


def domain_of(value):
    """Host of a website or the domain of an e-mail address, lower case, no 'www.'; '' if there is none."""
    v = _s(value).lower()
    if not v:
        return ''
    v = v.rsplit('@', 1)[-1] if '@' in v else v.split('://', 1)[-1]
    host = v.split('/')[0].split('?')[0].split(':')[0].strip('.')
    host = host[4:] if host.startswith('www.') else host
    return host if '.' in host else ''


def customer_entry(sid, name, website='', tax_id=''):
    """One source customer for the whole-MSP run: id, name and the strong keys it offers."""
    keys = {}
    if domain_of(website):
        keys['website'] = domain_of(website)
    if _s(tax_id):
        keys['tax_id'] = ''.join(ch for ch in _s(tax_id).lower() if ch.isalnum())
    return {'id': _s(sid), 'name': _s(name), 'keys': keys}


MAX_INVOICE_ROWS = 500


def _invoice_lines(lines):
    out = []
    for line in list(lines or [])[:MAX_INVOICE_ROWS]:
        qty, price = itflow.money(line.get('quantity') or 1), itflow.money(line.get('unit_price'))
        total = line.get('total')
        out.append({'description': _s(line.get('description'))[:300], 'quantity': str(qty),
                    'unit_price': str(price),
                    'total': str(itflow.money(total if _s(total) else qty * price))})
    return out


def _invoice_payments(payments):
    return [{'date': itflow.parse_date(p.get('date')), 'amount': str(itflow.money(p.get('amount'))),
             'method': _s(p.get('method'))[:40], 'reference': _s(p.get('reference'))[:120]}
            for p in list(payments or [])[:MAX_INVOICE_ROWS]]


def invoice(system, label, sid, *, number='', date=None, due=None, total=None, subtotal=None, tax=None,
            paid=None, currency='', status='', lines=(), payments=()):
    """95.8: a past invoice as read-only history (psa.billing.imported).

    ``paid`` is used only when the source lists no payments. Lines and
    payments are kept on the invoice as the source reported them; nothing in
    Clientst0r turns them into billable lines or payments."""
    number = _s(number) or f'#{sid}'
    pays = _invoice_payments(payments)
    paid_total = (sum((itflow.money(p['amount']) for p in pays), itflow.money(0)) if pays
                  else itflow.money(paid))
    total_d, tax_d = itflow.money(total), itflow.money(tax)
    sub = itflow.money(subtotal) if _s(subtotal) else total_d - tax_d
    c = Canonical('invoice', f'Invoice {number}', fields={
        'title': f'Imported from {label}: invoice {number}'[:300],
        'invoice_date': itflow.parse_date(date), 'due_date': itflow.parse_date(due),
        'subtotal': str(sub), 'tax_amount': str(tax_d), 'total': str(total_d), 'amount_paid': str(paid_total),
        'currency': (_s(currency) or 'USD')[:8].upper(), 'import_source': system,
        'import_source_id': _s(sid)[:120], 'import_source_number': number[:80],
        'import_source_status': _s(status)[:80],
        'import_detail': {'lines': _invoice_lines(lines), 'payments': pays},
        '_amount': str(total_d), '_paid': str(paid_total)})
    if not c.fields['invoice_date']:
        c.unavailable, c.unavailable_kind = 'the invoice has no date', 'invalid'
    return c


def first(row, *keys):
    """The first of ``keys`` with a value in ``row`` (sources name a field differently across versions)."""
    for key in keys:
        value = row.get(key) if isinstance(row, dict) else None
        if value not in (None, '') and not isinstance(value, (dict, list)):
            return value
    return None


def paid_from_balance(total, balance):
    """Amount paid when a source reports only the open balance; None when it reports neither."""
    if _s(balance) == '':
        return None
    return itflow.money(total) - itflow.money(balance)
