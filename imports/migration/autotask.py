"""Autotask PSA as a migration source (95.3).

Built from Autotask's published REST API documentation (``ATServicesRest``,
V1.0): the zone-specific base URL (``https://webservicesN.autotask.net/
ATServicesRest/V1.0``, found with the ``zoneInformation`` call - it is entered
as the source URL), the ``ApiIntegrationCode``, ``UserName`` and ``Secret``
headers of an API user, entity queries as ``GET /<Entity>/query?search=<json
filter>`` answered as ``{items, pageDetails: {nextPageUrl}}``, and picklist
values from ``/<Entity>/entityInformation/fields``. It has NOT been run
against a real or sandbox Autotask database (see the roadmap, 95.3); a field
that differs shows up as a record without that value or an endpoint listed as
unavailable, never as data from another company.

The API user should be an API-only security level with read access to the
entities below; only GET requests are made (the query endpoint is read-only).

What one company brings over:

    company address       -> a location        (source type "customer")
    company locations     -> locations
    contacts              -> contacts
    configuration items   -> assets
    tickets               -> tickets           (status / priority / type resolved from picklists)
    ticket notes          -> ticket comments   (only "All Autotask Users" notes are public)
    time entries          -> time entries      (excluded from billing, like every import)
    contracts             -> contracts         (drafts / expired / cancelled, never active)
    invoices              -> imported invoice history (read-only, 95.8: never sent, reminded,
                             pushed to accounting or counted as revenue; Autotask has no
                             payment entity, so "paid" comes from the invoice's paid date)
"""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlparse

from . import canon
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport, SourceUnavailable

MAX_RECORDS = 500
MAX_PAGES = 2000
CHUNK = 50


def auth_headers(api_key, integration_code):
    user, _, secret = _s(api_key).partition(':')
    return {'ApiIntegrationCode': _s(integration_code), 'UserName': user, 'Secret': secret,
            'Accept': 'application/json'}


def integration_code_of(job):
    return _s((job.field_mappings or {}).get('integration_code'))


def search(field, op, value):
    return json.dumps({'filter': [{'op': op, 'field': field, 'value': value}], 'MaxRecords': MAX_RECORDS})


class AutotaskStager(Stager):
    source_system = 'autotask'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = RetryingTransport(job.source_url, auth_headers(job.source_api_key,
                                                                       integration_code_of(job)))
        super().__init__(plan, transport)
        self.picklists = {}
        self.resources = {}

    def auth_headers(self):
        return auth_headers(self.job.source_api_key, integration_code_of(self.job))

    def next_call(self, url):
        """(path, params) of a ``nextPageUrl`` on the API's own host; None for anything else."""
        base = urlparse(_s(self.job.source_url).rstrip('/'))
        nxt = urlparse(_s(url))
        if (nxt.scheme, nxt.hostname) != (base.scheme, base.hostname) or not nxt.path.startswith(base.path):
            return None
        return nxt.path[len(base.path):], dict(parse_qsl(nxt.query))

    def query(self, entity, field, op, value):
        path, params = f'/{entity}/query', {'search': search(field, op, value)}
        for _ in range(MAX_PAGES):
            data = self.transport.get_json(path, params) or {}
            yield from data.get('items') or []
            call = self.next_call((data.get('pageDetails') or {}).get('nextPageUrl'))
            if call is None:
                return
            path, params = call

    def mine(self, entity, field='companyID'):
        return [r for r in self.query(entity, field, 'eq', int(self.org_sid))
                if _s(r.get('companyID')) in ('', self.org_sid)]

    def load_picklists(self):
        for entity, names in (('Tickets', ('status', 'priority', 'ticketType')),
                              ('ConfigurationItems', ('configurationItemType',)),
                              ('Contracts', ('contractType', 'status'))):
            fields = self.collect(f'picklist {entity}', lambda e=entity: (
                self.transport.get_json(f'/{e}/entityInformation/fields') or {}).get('fields') or [])
            for f in fields or []:
                if f.get('name') in names:
                    self.picklists[(entity, f['name'])] = {
                        _s(v.get('value')): _s(v.get('label')) for v in f.get('picklistValues') or []}
        self.load_resources()

    def load_resources(self):
        resources = self.collect('resource', lambda: list(self.query('Resources', 'id', 'gte', 0)))
        self.resources = {_s(r.get('id')): r for r in resources or []}

    def label(self, entity, field, value):
        return self.picklists.get((entity, field), {}).get(_s(value)) or _s(value)

    def list_customers(self):
        """Every active company, for the whole-MSP run (names and strong keys only)."""
        return [canon.customer_entry(r.get('id'), r.get('companyName'), r.get('webAddress'), r.get('taxID'))
                for r in self.query('Companies', 'isActive', 'eq', True)]

    def company(self):
        row = (self.transport.get_json(f'/Companies/{self.org_sid}') or {}).get('item') or {}
        if _s(row.get('id')) not in ('', self.org_sid):
            raise SourceUnavailable('error', 'the source returned a different company')
        return row

    def fetch(self):
        company = self.company()
        name = _s(company.get('companyName'))
        self.load_picklists()
        if any(_s(company.get(k)) for k in ('address1', 'city', 'postalCode')):
            self.put('customer', dict(company, id=self.org_sid), name=f'{name} - main address')
        for stype, entity, idkey, namekey in (('location', 'CompanyLocations', 'id', 'name'),
                                              ('contact', 'Contacts', 'id', 'lastName'),
                                              ('asset', 'ConfigurationItems', 'id', 'referenceTitle')):
            for row in self.collect(stype, lambda e=entity: self.mine(e)) or []:
                raw = dict(row, id=_s(row.get(idkey)))
                if stype == 'asset':
                    raw['_type'] = self.label('ConfigurationItems', 'configurationItemType',
                                              row.get('configurationItemType'))
                self.put(stype, raw, name=row.get(namekey))
        for row in self.collect('contract', lambda: self.mine('Contracts')) or []:
            raw = dict(row, id=_s(row.get('id')), _type=self.label('Contracts', 'contractType',
                                                                   row.get('contractType')),
                       _status=self.label('Contracts', 'status', row.get('status')))
            self.put('contract', raw, name=row.get('contractName'))
        self.fetch_tickets()
        self.fetch_invoices()
        return name or f'Company {self.org_sid}'

    def fetch_invoices(self):
        """95.8: invoices as read-only history."""
        for row in self.collect('invoice', lambda: self.mine('Invoices')) or []:
            self.put('invoice', dict(row, id=_s(row.get('id'))),
                     name=f"Invoice {_s(row.get('invoiceNumber')) or row.get('id')}")

    def fetch_tickets(self):
        tickets = self.collect('ticket', lambda: self.mine('Tickets')) or []
        for row in tickets:
            raw = dict(row, id=_s(row.get('id')))
            values = {'status': self.label('Tickets', 'status', row.get('status')),
                      'priority': self.label('Tickets', 'priority', row.get('priority')),
                      'category': self.label('Tickets', 'ticketType', row.get('ticketType'))}
            values['closed'] = bool(_s(row.get('completedDate')))
            raw['_values'] = values
            self.put('ticket', raw, name=f"{_s(row.get('ticketNumber'))} {_s(row.get('title'))}")
        ids = sorted({_s(r.get('id')) for r in tickets})
        self.fetch_notes(ids)
        self.fetch_time(ids)

    def fetch_notes(self, ids):
        for tid in ids:
            rows = self.collect('ticket_comment', lambda t=tid: (self.transport.get_json(
                f'/Tickets/{t}/Notes') or {}).get('items') or [])
            if rows is None:
                return  # one gap entry is enough
            for row in rows:
                if _s(row.get('ticketID')) in ('', tid):
                    self.put('ticket_comment', dict(row, id=f"{tid}-{_s(row.get('id'))}", _ticket_id=tid),
                             name=f"note {row.get('id')}")

    def fetch_time(self, ids):
        wanted = set(ids)
        for n in range(0, len(ids), CHUNK):
            chunk = ids[n:n + CHUNK]
            rows = self.collect('ticket_time', lambda c=chunk: list(self.query(
                'TimeEntries', 'ticketID', 'in', [int(i) for i in c])))
            if rows is None:
                return
            for row in rows:
                tid = _s(row.get('ticketID'))
                if tid in wanted:
                    resource = self.resources.get(_s(row.get('resourceID'))) or {}
                    self.put('ticket_time', dict(row, id=f"{tid}-{_s(row.get('id'))}", _ticket_id=tid,
                                                 _tech=resource), name=f"time {row.get('id')}")


def _at_customer(sid, raw, overrides):
    return canon.location(sid, f"{_s(raw.get('companyName'))} - main address", street=raw.get('address1'),
                          street2=raw.get('address2'), city=raw.get('city'), state=raw.get('state'),
                          postal=raw.get('postalCode'), phone=raw.get('phone'))


def _at_location(sid, raw, overrides):
    return canon.location(sid, raw.get('name'), street=raw.get('address1'), street2=raw.get('address2'),
                          city=raw.get('city'), state=raw.get('state'), postal=raw.get('postalCode'),
                          phone=raw.get('phone'))


def _at_contact(sid, raw, overrides):
    return canon.contact(sid, raw.get('firstName'), raw.get('lastName'), email=raw.get('emailAddress'),
                         phone=raw.get('phone') or raw.get('mobilePhone'), title=raw.get('title'),
                         location_id=_s(raw.get('companyLocationID')) or None)


def _at_config(sid, raw, overrides):
    return canon.asset('autotask', sid, raw.get('referenceTitle'), asset_type=raw.get('_type'),
                       serial=raw.get('serialNumber'), tag=raw.get('referenceNumber'),
                       hostname=raw.get('rmmDeviceAuditHostname'), ip=raw.get('rmmDeviceAuditIPAddress'),
                       mac=raw.get('rmmDeviceAuditMacAddress'), custom={'config_type': _s(raw.get('_type'))},
                       contact_id=_s(raw.get('contactID')) or None,
                       location_id=_s(raw.get('companyLocationID')) or None)


def _at_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    done = raw.get('completedDate')
    return canon.ticket('autotask', sid, overrides, reference=_s(raw.get('ticketNumber')) or f'#{sid}',
                        subject=raw.get('title'), description=raw.get('description'),
                        status=values.get('status'), priority=values.get('priority'),
                        category=values.get('category'), created=raw.get('createDate'), resolved=done,
                        closed=done if _s(values.get('status')).lower() in ('complete', 'completed', 'closed')
                        else None, first_response=raw.get('firstResponseDateTime'),
                        contact_id=_s(raw.get('contactID')) or None,
                        asset_id=_s(raw.get('configurationItemID')) or None,
                        site_id=_s(raw.get('companyLocationID')) or None)


def _at_note(sid, raw, overrides):
    body = ' - '.join(filter(None, [_s(raw.get('title')), _s(raw.get('description'))])) or ''
    return canon.comment(sid, raw.get('_ticket_id'), body, internal=_s(raw.get('publish')) != '1',
                         created=raw.get('createDateTime'))


def _at_time(sid, raw, overrides):
    tech = raw.get('_tech') or {}
    return canon.time_entry('Autotask', sid, raw.get('_ticket_id'), raw.get('startDateTime'),
                            raw.get('endDateTime'), minutes=canon.hours_to_minutes(raw.get('hoursWorked')),
                            billable=not raw.get('isNonBillable'), technician_email=tech.get('email'),
                            technician_name=' '.join(filter(None, [_s(tech.get('firstName')),
                                                                   _s(tech.get('lastName'))])))


def _at_contract(sid, raw, overrides):
    return canon.contract('Autotask', sid, raw.get('contractName'), kind=raw.get('_type'),
                          status=raw.get('_status'), start=raw.get('startDate'), end=raw.get('endDate'),
                          notes=raw.get('description'))


def _at_invoice(sid, raw, overrides):
    total = raw.get('invoiceTotal')
    voided, paid_on = bool(raw.get('isVoided')), _s(raw.get('paidDate'))
    status = 'Voided' if voided else ('Paid' if paid_on else 'Open')
    payments = [{'date': paid_on, 'amount': total, 'method': '', 'reference': 'paid date'}] \
        if paid_on and not voided else []
    return canon.invoice('autotask', 'Autotask', sid, number=raw.get('invoiceNumber'),
                         date=raw.get('invoiceDateTime'), due=raw.get('dueDate'), total=total,
                         tax=raw.get('totalTaxValue'), paid=0, status=status, payments=payments)


_BUILDERS = {'customer': _at_customer, 'location': _at_location, 'contact': _at_contact,
             'asset': _at_config, 'ticket': _at_ticket, 'ticket_comment': _at_note,
             'ticket_time': _at_time, 'contract': _at_contract, 'invoice': _at_invoice}


def autotask_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown Autotask record type {source_type}')
    return build(raw.get('id'), raw, overrides)
