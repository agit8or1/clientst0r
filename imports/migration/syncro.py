"""Syncro as a migration source (95.3).

Built from Syncro's published REST API documentation: the account host
(``https://<subdomain>.syncromsp.com/api/v1``, entered as the source URL),
the API token in the ``Authorization`` header, list endpoints answered as
``{<resource>: [...], meta: {total_pages, page}}`` and paged with ``page``.
It has NOT been run against a real or sandbox Syncro account (see the
roadmap, 95.3): a field that differs shows up as a record without that value
or an endpoint listed as unavailable, never as data from another customer.

The token should belong to a role limited to viewing customers, contacts,
assets, tickets and contracts; only GET requests are made.

What one customer brings over:

    customer address      -> a location        (source type "customer")
    contacts              -> contacts
    assets                -> assets
    tickets               -> tickets
    ticket comments       -> ticket comments   (hidden comments stay internal)
    ticket timers         -> time entries      (excluded from billing, like every import)
    contracts             -> contracts         (drafts / expired / cancelled, never active)
    invoices              -> imported invoice history (read-only, 95.8: never sent, reminded,
                             pushed to accounting or counted as revenue)
"""
from __future__ import annotations

from . import canon
from .canon import dig
from .itflow import html_to_text
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport, SourceUnavailable

MAX_PAGES = 2000


def auth_headers(api_key):
    return {'Authorization': _s(api_key), 'Accept': 'application/json'}


def _total_pages(data):
    try:
        return int((data.get('meta') or {}).get('total_pages') or 0)
    except (TypeError, ValueError):
        return 0


class SyncroStager(Stager):
    source_system = 'syncro'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = RetryingTransport(job.source_url, auth_headers(job.source_api_key))
        super().__init__(plan, transport)

    def auth_headers(self):
        return auth_headers(self.job.source_api_key)

    def paged(self, path, key, params=None):
        for page in range(1, MAX_PAGES + 1):
            q = dict(params or {})
            q['page'] = page
            data = self.transport.get_json(path, q)
            data = data if isinstance(data, dict) else {}
            yield from data.get(key) or []
            if page >= _total_pages(data):
                return

    def ours(self, row):
        return _s(row.get('customer_id')) in ('', self.org_sid)

    def mine(self, path, key):
        return [r for r in self.paged(path, key, {'customer_id': self.org_sid}) if self.ours(r)]

    def list_customers(self):
        """Every customer, for the whole-MSP run (names and strong keys only)."""
        return [canon.customer_entry(r.get('id'), r.get('business_name') or ' '.join(filter(None, [
            _s(r.get('firstname')), _s(r.get('lastname'))])), r.get('website'))
            for r in self.paged('/customers', 'customers')]

    def customer(self):
        row = (self.transport.get_json(f'/customers/{self.org_sid}') or {}).get('customer') or {}
        if _s(row.get('id')) not in ('', self.org_sid):
            raise SourceUnavailable('error', 'the source returned a different customer')
        return row

    def fetch(self):
        customer = self.customer()
        name = _s(customer.get('business_name')) or ' '.join(filter(None, [
            _s(customer.get('firstname')), _s(customer.get('lastname'))]))
        if any(_s(customer.get(k)) for k in ('address', 'city', 'zip')):
            self.put('customer', dict(customer, id=self.org_sid, _name=name), name=f'{name} - main address')
        for stype, path, key in (('contact', '/contacts', 'contacts'), ('asset', '/customer_assets', 'assets'),
                                 ('contract', '/contracts', 'contracts')):
            for row in self.collect(stype, lambda p=path, k=key: self.mine(p, k)) or []:
                self.put(stype, dict(row, id=_s(row.get('id'))), name=row.get('name'))
        self.fetch_tickets()
        self.fetch_invoices()
        return name or f'Customer {self.org_sid}'

    def fetch_invoices(self):
        """95.8: invoices as read-only history."""
        for row in self.collect('invoice', lambda: self.mine('/invoices', 'invoices')) or []:
            self.put('invoice', dict(row, id=_s(row.get('id'))),
                     name=f"Invoice {_s(row.get('number')) or row.get('id')}")

    def fetch_tickets(self):
        tickets = self.collect('ticket', lambda: self.mine('/tickets', 'tickets')) or []
        for row in tickets:
            raw = dict(row, id=_s(row.get('id')))
            raw['_values'] = {'status': _s(row.get('status')), 'priority': _s(row.get('priority')),
                              'category': _s(row.get('problem_type')),
                              'closed': bool(_s(row.get('resolved_at')))}
            self.put('ticket', raw, name=f"#{_s(row.get('number')) or raw['id']} {_s(row.get('subject'))}")
        ids = sorted({_s(r.get('id')) for r in tickets})
        self.children(ids, 'ticket_comment', lambda t: (self.transport.get_json(f'/tickets/{t}') or {}).get(
            'ticket', {}).get('comments') or [], 'comment')
        self.children(ids, 'ticket_time', lambda t: list(self.paged('/ticket_timers', 'ticket_timers',
                                                                    {'ticket_id': t})), 'timer')

    def children(self, ids, stype, fetch, label):
        for tid in ids:
            rows = self.collect(stype, lambda t=tid: fetch(t))
            if rows is None:
                return  # one gap entry is enough
            for row in rows:
                if _s(row.get('ticket_id')) in ('', tid):
                    self.put(stype, dict(row, id=f"{tid}-{_s(row.get('id'))}", _ticket_id=tid),
                             name=f"{label} {row.get('id')}")


def _sy_customer(sid, raw, overrides):
    return canon.location(sid, f"{_s(raw.get('_name'))} - main address", street=raw.get('address'),
                          street2=raw.get('address_2'), city=raw.get('city'), state=raw.get('state'),
                          postal=raw.get('zip'), phone=raw.get('phone'))


def _sy_contact(sid, raw, overrides):
    return canon.contact(sid, full=raw.get('name'), email=raw.get('email'),
                         phone=raw.get('phone') or raw.get('mobile'), title=raw.get('title'))


def _sy_asset(sid, raw, overrides):
    props = raw.get('properties') if isinstance(raw.get('properties'), dict) else {}
    return canon.asset('syncro', sid, raw.get('name'), asset_type=raw.get('asset_type'),
                       serial=raw.get('asset_serial'), manufacturer=props.get('manufacturer') or props.get('make'),
                       model=props.get('model'), hostname=raw.get('name'), ip=props.get('ip_address'),
                       os_name=props.get('os'), custom={'asset_type': _s(raw.get('asset_type'))},
                       contact_id=_s(raw.get('contact_id')) or None)


def _sy_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    resolved = raw.get('resolved_at')
    return canon.ticket('syncro', sid, overrides, reference=f"#{_s(raw.get('number')) or sid}",
                        subject=raw.get('subject'), description='Imported from Syncro. The conversation is in '
                        'the comments.', status=values.get('status'), priority=values.get('priority'),
                        category=values.get('category'), created=raw.get('created_at'), resolved=resolved,
                        closed=resolved if _s(values.get('status')).lower() == 'resolved' else None,
                        assignee_email=dig(raw, 'user', 'email'), contact_id=_s(raw.get('contact_id')) or None)


def _sy_comment(sid, raw, overrides):
    body = ' - '.join(filter(None, [_s(raw.get('subject')), html_to_text(raw.get('body'))]))
    return canon.comment(sid, raw.get('_ticket_id'), body, internal=bool(raw.get('hidden')),
                         author_name=raw.get('tech'), created=raw.get('created_at'))


def _sy_timer(sid, raw, overrides):
    seconds = raw.get('active_duration')
    minutes = round(float(seconds) / 60) if _s(seconds).replace('.', '', 1).isdigit() else None
    return canon.time_entry('Syncro', sid, raw.get('_ticket_id'), raw.get('start_at'), raw.get('end_at'),
                            minutes=minutes or None, billable=bool(raw.get('billable')),
                            technician_email=raw.get('user_email'), technician_name=raw.get('user_name'))


def _sy_contract(sid, raw, overrides):
    return canon.contract('Syncro', sid, raw.get('name'), kind=raw.get('contract_type'),
                          status=raw.get('status'), start=raw.get('start_date'), end=raw.get('end_date'),
                          notes=_s(raw.get('description')))


def _sy_invoice(sid, raw, overrides):
    total = raw.get('total')
    paid = canon.paid_from_balance(total, raw.get('balance_due'))
    if paid is None:
        paid = total if raw.get('is_paid') else 0
    lines = [{'description': canon.first(l, 'name', 'item'), 'quantity': l.get('quantity'),
              'unit_price': l.get('price'), 'total': None}
             for l in raw.get('line_items') or [] if isinstance(l, dict)]
    status = 'Paid' if raw.get('is_paid') else _s(raw.get('status')) or 'Open'
    return canon.invoice('syncro', 'Syncro', sid, number=raw.get('number'), date=raw.get('date'),
                         due=raw.get('due_date'), total=total, subtotal=raw.get('subtotal'), tax=raw.get('tax'),
                         paid=paid, status=status, lines=lines)


_BUILDERS = {'customer': _sy_customer, 'contact': _sy_contact, 'asset': _sy_asset, 'ticket': _sy_ticket,
             'ticket_comment': _sy_comment, 'ticket_time': _sy_timer, 'contract': _sy_contract,
             'invoice': _sy_invoice}


def syncro_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown Syncro record type {source_type}')
    return build(raw.get('id'), raw, overrides)
