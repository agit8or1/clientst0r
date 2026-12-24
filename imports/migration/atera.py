"""Atera as a migration source (95.10).

Built from Atera's published REST API (v3) documentation: base URL
``https://app.atera.com``, the API key in the ``X-API-KEY`` header, list
endpoints paged with ``page`` / ``itemsInPage`` (at most 50) and answered as
``{items, page, totalPages, nextLink}``. It has NOT been run against a real or
sandbox Atera account yet (see the roadmap, 95.10); field names that differ in
a real account show up as records without values or as an endpoint listed as
unavailable, never as data from another customer.

What one customer brings over:

    customer             its address -> a location (when it has one)
    contacts             -> contacts            (account-wide list, filtered by CustomerID)
    agents               -> assets              (/agents/customer/{id})
    tickets              -> tickets             (filtered by CustomerID on the client too)
    ticket comments      -> ticket comments     (internal stays internal)
    work hours records   -> time entries        (excluded from billing, like every import)

Every record is checked against the chosen customer on the client side, so
a filter the API ignores can never bring another customer's records in.
"""
from __future__ import annotations

import hashlib

from . import canon
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport

DEFAULT_URL = 'https://app.atera.com'
API = '/api/v3'
PAGE_SIZE = 50
MAX_PAGES = 2000


def auth_headers(api_key):
    return {'X-API-KEY': api_key, 'Accept': 'application/json'}


def _child_id(ticket_id, row, *keys):
    """Atera comments and work-hour rows may come without an id: a stable
    one is derived from the ticket and the row's own content."""
    for key in keys:
        if _s(row.get(key)):
            return f'{ticket_id}-{_s(row.get(key))}'
    basis = '|'.join(_s(row.get(k)) for k in sorted(row) if not k.startswith('_'))
    return f'{ticket_id}-{hashlib.sha256(basis.encode()).hexdigest()[:16]}'


class AteraStager(Stager):
    source_system = 'atera'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = RetryingTransport(job.source_url or DEFAULT_URL, auth_headers(job.source_api_key))
        super().__init__(plan, transport)

    def auth_headers(self):
        return auth_headers(self.job.source_api_key)

    def paged(self, path, params=None):
        page = 1
        while page <= MAX_PAGES:
            q = dict(params or {})
            q.update({'page': page, 'itemsInPage': PAGE_SIZE})
            data = self.transport.get_json(f'{API}{path}', q) or {}
            if not isinstance(data, dict):
                return
            items = data.get('items') or []
            yield from items
            if not items or not self.has_next(data, page):
                return
            page += 1

    @staticmethod
    def has_next(data, page):
        if data.get('nextLink'):
            return True
        try:
            return page < int(data.get('totalPages') or 0)
        except (TypeError, ValueError):
            return False

    def ours(self, row):
        return _s(row.get('CustomerID')) == self.org_sid

    def mine(self, path, params=None):
        return [r for r in self.paged(path, params) if self.ours(r)]

    def list_customers(self):
        """Every customer, for the whole-MSP run (names and strong keys only)."""
        return [canon.customer_entry(r.get('CustomerID'), r.get('CustomerName'), r.get('Domain'))
                for r in self.paged('/customers')]

    def customer(self):
        """The chosen customer; SourceUnavailable when the source answers with a different one."""
        customer = self.transport.get_json(f'{API}/customers/{self.org_sid}') or {}
        if _s(customer.get('CustomerID')) not in ('', self.org_sid):
            from .transport import SourceUnavailable
            raise SourceUnavailable('error', 'the source returned a different customer')
        return customer

    def fetch(self):
        customer = self.customer()
        name = _s(customer.get('CustomerName'))
        if any(_s(customer.get(k)) for k in ('Address', 'City', 'Zipcode')):
            raw = dict(customer, id=self.org_sid)
            self.put('customer', raw, name=f'{name} - main address')

        self.fetch_contacts_and_agents()
        tickets = self.collect('ticket', lambda: self.mine('/tickets', {'customerId': self.org_sid})) or []
        for row in tickets:
            self.put_ticket(row)
        self.fetch_ticket_children([_s(r.get('TicketID')) for r in tickets])
        return name or f'Customer {self.org_sid}'

    def fetch_contacts_and_agents(self):
        for row in self.collect('contact', lambda: self.mine('/contacts')) or []:
            self.put('contact', dict(row, id=_s(row.get('EndUserID'))),
                     name=' '.join(filter(None, [_s(row.get('Firstname')), _s(row.get('Lastname'))])))
        for row in self.collect('agent', lambda: self.mine(f'/agents/customer/{self.org_sid}')) or []:
            self.put('agent', dict(row, id=_s(row.get('AgentID'))),
                     name=row.get('MachineName') or row.get('AgentName'))

    def put_ticket(self, row):
        raw = dict(row, id=_s(row.get('TicketID')))
        raw['_values'] = {'status': _s(row.get('TicketStatus')), 'priority': _s(row.get('TicketPriority')),
                          'category': _s(row.get('TicketType')),
                          'closed': bool(_s(row.get('TicketResolvedDate')))}
        self.put('ticket', raw, name=f"#{raw['id']} {_s(row.get('TicketTitle'))}")

    def fetch_ticket_children(self, ticket_ids):
        comments_ok = hours_ok = True
        for tid in ticket_ids:
            if comments_ok:
                rows = self.collect('ticket_comment', lambda t=tid: list(self.paged(f'/tickets/{t}/comments')))
                comments_ok = rows is not None  # one gap entry is enough
                for n, row in enumerate(rows or []):
                    sid = _child_id(tid, row, 'CommentID', 'ID')
                    self.put('ticket_comment', dict(row, id=sid, _ticket_id=tid, _position=n), name=f'comment {sid}')
            if hours_ok:
                rows = self.collect('ticket_time', lambda t=tid: list(
                    self.paged(f'/tickets/{t}/workhoursrecords')))
                hours_ok = rows is not None
                for row in rows or []:
                    sid = _child_id(tid, row, 'WorkHoursID', 'ID')
                    self.put('ticket_time', dict(row, id=sid, _ticket_id=tid), name=f'time {sid}')


OS_TYPES = {'work station': 'workstation', 'workstation': 'workstation', 'server': 'server',
            'domain controller': 'server', 'laptop': 'laptop'}


def _first(value):
    if isinstance(value, list):
        return _s(value[0]) if value else ''
    return _s(value).split(',')[0].strip()


def _at_customer(sid, raw, overrides):
    return canon.location(sid, f"{_s(raw.get('CustomerName'))} - main address", street=raw.get('Address'),
                          city=raw.get('City'), state=raw.get('State'), postal=raw.get('Zipcode'),
                          country=raw.get('Country'), phone=raw.get('Phone'), notes=raw.get('Notes'))


def _at_contact(sid, raw, overrides):
    return canon.contact(sid, raw.get('Firstname'), raw.get('Lastname'), email=raw.get('Email'),
                         phone=raw.get('Phone'), title=raw.get('JobTitle'))


def _at_agent(sid, raw, overrides):
    return canon.asset('atera', sid, raw.get('MachineName') or raw.get('AgentName'),
                       asset_type=OS_TYPES.get(_s(raw.get('OSType')).lower(), _s(raw.get('OSType'))),
                       serial=raw.get('VendorSerialNumber'), manufacturer=raw.get('Vendor'),
                       model=raw.get('VendorBrandModel'), hostname=raw.get('MachineName'),
                       ip=_first(raw.get('IpAddresses')), mac=_first(raw.get('MacAddresses')),
                       os_name=raw.get('OS'),
                       custom={'device_guid': _s(raw.get('DeviceGuid')), 'domain': _s(raw.get('Domain')),
                               'os_type': _s(raw.get('OSType'))})


def _at_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    return canon.ticket('atera', sid, overrides, reference=f'#{sid}', subject=raw.get('TicketTitle'),
                        description=('Imported from Atera. The conversation is in the comments.'),
                        status=values.get('status'), priority=values.get('priority'),
                        category=values.get('category'), created=raw.get('TicketCreatedDate'),
                        resolved=raw.get('TicketResolvedDate'),
                        closed=raw.get('TicketResolvedDate') if _s(raw.get('TicketStatus')).lower() == 'closed'
                        else None,
                        first_response=raw.get('FirstResponseDate'), assignee_email=raw.get('TechnicianEmail'),
                        contact_id=_s(raw.get('EndUserID')) or None)


def _at_comment(sid, raw, overrides):
    author = ' '.join(filter(None, [_s(raw.get('FirstName')), _s(raw.get('LastName'))]))
    return canon.comment(sid, raw.get('_ticket_id'), raw.get('Comment'), internal=bool(raw.get('IsInternal')),
                         author_name=author or _s(raw.get('TechnicianEmail')),
                         author_email=raw.get('Email') or raw.get('TechnicianEmail'), created=raw.get('Date'))


def _at_time(sid, raw, overrides):
    return canon.time_entry('Atera', sid, raw.get('_ticket_id'), raw.get('StartWorkHour'),
                            raw.get('EndWorkHour'), billable=bool(raw.get('Billable') or raw.get('IsBillable')),
                            technician_email=raw.get('TechnicianEmail'),
                            technician_name=raw.get('TechnicianFullName'))


_BUILDERS = {'customer': _at_customer, 'contact': _at_contact, 'agent': _at_agent, 'ticket': _at_ticket,
             'ticket_comment': _at_comment, 'ticket_time': _at_time}


def atera_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown Atera record type {source_type}')
    return build(raw.get('id'), raw, overrides)
