"""ConnectWise PSA (Manage) as a migration source (95.3).

Built from ConnectWise's published REST API documentation (``v4_6_release``,
API 3.0): base URL ``https://<region host>/v4_6_release/apis/3.0``, HTTP Basic
authentication with ``<company id>+<public key>:<private key>`` plus the
``clientId`` header of the integration, list endpoints paged with ``page`` /
``pageSize`` and filtered with ``conditions``. It has NOT been run against a
real or sandbox ConnectWise account (see the roadmap, 95.3): a field that
differs in a real account shows up as a record without that value or an
endpoint listed as unavailable, never as data from another customer.

The API member should hold a read-only security role (view access to
Companies, Contacts, Configurations, Service Tickets, Time Entries and
Agreements). Only GET requests are made.

What one company brings over:

    company address       -> a location        (source type "customer")
    company sites         -> locations
    contacts              -> contacts
    configurations        -> assets            (source type "asset")
    service tickets       -> tickets
    ticket notes          -> ticket comments   (internal analysis stays internal)
    time entries          -> time entries      (excluded from billing, like every import)
    agreements            -> contracts         (drafts / expired / cancelled, never active)
    invoices + payments   -> imported invoice history (read-only, 95.8: never sent, reminded,
                             pushed to accounting or counted as revenue)
"""
from __future__ import annotations

import base64

from . import canon
from .canon import dig
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport, SourceUnavailable

DEFAULT_URL = 'https://api-na.myconnectwise.net/v4_6_release/apis/3.0'
PAGE_SIZE = 100
MAX_PAGES = 2000


def auth_headers(api_key, client_id):
    token = base64.b64encode(_s(api_key).encode()).decode()
    return {'Authorization': f'Basic {token}', 'clientId': _s(client_id), 'Accept': 'application/json'}


def client_id_of(job):
    return _s((job.field_mappings or {}).get('client_id'))


class ConnectWiseStager(Stager):
    source_system = 'connectwise'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = RetryingTransport(job.source_url or DEFAULT_URL,
                                          auth_headers(job.source_api_key, client_id_of(job)))
        super().__init__(plan, transport)

    def auth_headers(self):
        return auth_headers(self.job.source_api_key, client_id_of(self.job))

    def paged(self, path, params=None):
        for page in range(1, MAX_PAGES + 1):
            q = dict(params or {})
            q.update({'page': page, 'pageSize': PAGE_SIZE})
            rows = self.transport.get_json(path, q) or []
            if not isinstance(rows, list):
                return
            yield from rows
            if len(rows) < PAGE_SIZE:
                return

    def ours(self, row):
        company = dig(row, 'company', 'id')
        return company in ('', self.org_sid)

    def mine(self, path, extra=None):
        params = {'conditions': f'company/id={self.org_sid}'}
        params.update(extra or {})
        return [r for r in self.paged(path, params) if self.ours(r)]

    def list_customers(self):
        """Every active company, for the whole-MSP run (names and strong keys only)."""
        rows = self.paged('/company/companies', {'conditions': 'deletedFlag=false'})
        return [canon.customer_entry(r.get('id'), r.get('name'), r.get('website')) for r in rows]

    def company(self):
        row = self.transport.get_json(f'/company/companies/{self.org_sid}') or {}
        if _s(row.get('id')) not in ('', self.org_sid):
            raise SourceUnavailable('error', 'the source returned a different company')
        return row

    def fetch(self):
        company = self.company()
        name = _s(company.get('name'))
        if any(_s(company.get(k)) for k in ('addressLine1', 'city', 'zip')):
            self.put('customer', dict(company, id=self.org_sid), name=f'{name} - main address')
        self.fetch_records()
        self.fetch_tickets()
        self.fetch_invoices()
        return name or f'Company {self.org_sid}'

    def fetch_invoices(self):
        """95.8: invoices with their payments, as read-only history."""
        invoices = self.collect('invoice', lambda: self.mine('/finance/invoices')) or []
        for row in invoices:
            raw = dict(row, id=_s(row.get('id')))
            pays = self.collect('invoice_payment', lambda i=raw['id']: list(
                self.paged(f'/finance/invoices/{i}/payments')))
            if pays is None:
                pays = []
            raw['_payments'] = [p for p in pays if _s(dig(p, 'invoice', 'id')) in ('', raw['id'])]
            self.put('invoice', raw, name=f"Invoice {_s(row.get('invoiceNumber')) or raw['id']}")

    def fetch_records(self):
        sites = self.collect('location', lambda: list(self.paged(f'/company/companies/{self.org_sid}/sites')))
        for row in sites or []:
            self.put('location', dict(row, id=_s(row.get('id'))), name=row.get('name'))
        for stype, path, namer in (
                ('contact', '/company/contacts', lambda r: f"{_s(r.get('firstName'))} {_s(r.get('lastName'))}".strip()),
                ('asset', '/company/configurations', lambda r: r.get('name')),
                ('contract', '/finance/agreements', lambda r: r.get('name'))):
            for row in self.collect(stype, lambda p=path: self.mine(p)) or []:
                self.put(stype, dict(row, id=_s(row.get('id'))), name=namer(row))

    def fetch_tickets(self):
        tickets = self.collect('ticket', lambda: self.mine('/service/tickets')) or []
        for row in tickets:
            raw = dict(row, id=_s(row.get('id')))
            raw['_values'] = {'status': dig(row, 'status', 'name'), 'priority': dig(row, 'priority', 'name'),
                              'category': dig(row, 'type', 'name'), 'closed': bool(row.get('closedFlag'))}
            self.put('ticket', raw, name=f"#{raw['id']} {_s(row.get('summary'))}")
        ids = {_s(r.get('id')) for r in tickets}
        self.fetch_notes(sorted(ids))
        self.fetch_time(ids)

    def fetch_notes(self, ids):
        for tid in ids:
            rows = self.collect('ticket_comment', lambda t=tid: list(self.paged(f'/service/tickets/{t}/notes')))
            if rows is None:
                return  # one gap entry is enough
            for row in rows:
                sid = f"{tid}-{_s(row.get('id'))}"
                self.put('ticket_comment', dict(row, id=sid, _ticket_id=tid), name=f'note {sid}')

    def fetch_time(self, ids):
        entries = self.collect('ticket_time', lambda: self.mine('/time/entries', {
            'conditions': f'company/id={self.org_sid} and chargeToType="ServiceTicket"'})) or []
        for row in entries:
            tid = _s(row.get('chargeToId'))
            if tid in ids:
                self.put('ticket_time', dict(row, id=f"{tid}-{_s(row.get('id'))}", _ticket_id=tid),
                         name=f"time {row.get('id')}")


def _communication(raw, kind):
    """The default (else first) e-mail / phone of a ConnectWise contact."""
    items = [i for i in raw.get('communicationItems') or [] if isinstance(i, dict)
             and (dig(i, 'communicationType') == kind or dig(i, 'type', 'name').lower().startswith(kind.lower()))]
    items.sort(key=lambda i: not i.get('defaultFlag'))
    return _s(items[0].get('value')) if items else ''


def _cw_customer(sid, raw, overrides):
    return canon.location(sid, f"{_s(raw.get('name'))} - main address", street=raw.get('addressLine1'),
                          street2=raw.get('addressLine2'), city=raw.get('city'), state=raw.get('state'),
                          postal=raw.get('zip'), country=dig(raw, 'country', 'name'), phone=raw.get('phoneNumber'))


def _cw_site(sid, raw, overrides):
    return canon.location(sid, raw.get('name'), street=raw.get('addressLine1'), street2=raw.get('addressLine2'),
                          city=raw.get('city'), state=dig(raw, 'stateReference', 'name') or raw.get('state'),
                          postal=raw.get('zip'), country=dig(raw, 'country', 'name'), phone=raw.get('phoneNumber'))


def _cw_contact(sid, raw, overrides):
    return canon.contact(sid, raw.get('firstName'), raw.get('lastName'), email=_communication(raw, 'Email'),
                         phone=_communication(raw, 'Phone'), title=raw.get('title'),
                         location_id=dig(raw, 'site', 'id') or None)


def _cw_config(sid, raw, overrides):
    return canon.asset('connectwise', sid, raw.get('name'), asset_type=dig(raw, 'type', 'name'),
                       serial=raw.get('serialNumber'), tag=raw.get('tagNumber'),
                       manufacturer=dig(raw, 'manufacturer', 'name'), model=raw.get('modelNumber'),
                       hostname=raw.get('deviceIdentifier') or raw.get('name'), ip=raw.get('ipAddress'),
                       mac=raw.get('macAddress'), os_name=raw.get('osType'),
                       custom={'config_type': dig(raw, 'type', 'name'), 'status': dig(raw, 'status', 'name')},
                       contact_id=dig(raw, 'contact', 'id') or None, location_id=dig(raw, 'site', 'id') or None)


def _cw_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    closed = _s(raw.get('closedDate'))
    return canon.ticket('connectwise', sid, overrides, reference=f'#{sid}', subject=raw.get('summary'),
                        description='Imported from ConnectWise PSA. The conversation is in the comments.',
                        status=values.get('status'), priority=values.get('priority'),
                        category=values.get('category'), created=dig(raw, '_info', 'dateEntered'),
                        resolved=closed or None, closed=closed or None,
                        assignee_email=dig(raw, 'owner', 'primaryEmail'),
                        contact_id=dig(raw, 'contact', 'id') or None, site_id=dig(raw, 'site', 'id') or None)


def _cw_note(sid, raw, overrides):
    who = dig(raw, 'member', 'name') or dig(raw, 'contact', 'name') or _s(raw.get('createdBy'))
    return canon.comment(sid, raw.get('_ticket_id'), raw.get('text'), internal=bool(raw.get('internalAnalysisFlag')),
                         author_name=who, created=raw.get('dateCreated') or dig(raw, '_info', 'lastUpdated'))


def _cw_time(sid, raw, overrides):
    return canon.time_entry('ConnectWise PSA', sid, raw.get('_ticket_id'), raw.get('timeStart'),
                            raw.get('timeEnd'), minutes=canon.hours_to_minutes(raw.get('actualHours')),
                            billable=_s(raw.get('billableOption')) == 'Billable',
                            technician_email=dig(raw, 'member', 'primaryEmail'),
                            technician_name=dig(raw, 'member', 'name') or dig(raw, 'member', 'identifier'))


def _cw_agreement(sid, raw, overrides):
    status = _s(raw.get('agreementStatus')) or ('Cancelled' if raw.get('cancelledFlag') else '')
    return canon.contract('ConnectWise PSA', sid, raw.get('name'), kind=dig(raw, 'type', 'name'),
                          status=status, start=raw.get('startDate'),
                          end=None if raw.get('noExpiration') else raw.get('endDate'))


def _cw_invoice(sid, raw, overrides):
    pays = [{'date': p.get('paymentDate'), 'amount': p.get('amount'), 'method': dig(p, 'type', 'name')
             or _s(p.get('type')), 'reference': p.get('transactionId') or p.get('id')}
            for p in raw.get('_payments') or [] if isinstance(p, dict)]
    return canon.invoice('connectwise', 'ConnectWise PSA', sid, number=raw.get('invoiceNumber'),
                         date=raw.get('date'), due=raw.get('dueDate'), total=raw.get('total'),
                         subtotal=raw.get('subtotal'), tax=raw.get('salesTax'),
                         paid=canon.paid_from_balance(raw.get('total'), raw.get('balance')),
                         currency=dig(raw, 'currency', 'isoCode') or dig(raw, 'currency', 'currencyCode'),
                         status=dig(raw, 'status', 'name'), payments=pays)


_BUILDERS = {'customer': _cw_customer, 'location': _cw_site, 'contact': _cw_contact,
             'asset': _cw_config, 'ticket': _cw_ticket, 'ticket_comment': _cw_note,
             'ticket_time': _cw_time, 'contract': _cw_agreement, 'invoice': _cw_invoice}


def connectwise_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown ConnectWise PSA record type {source_type}')
    return build(raw.get('id'), raw, overrides)
