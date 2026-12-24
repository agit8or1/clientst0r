"""HaloPSA as a migration source (95.3).

Built from HaloPSA's published API documentation: the tenant host
(``https://<tenant>.halopsa.com``), an OAuth2 client-credentials token from
``/auth/token`` (an application of type "Client ID and Secret (Services)"
limited to ``read:`` scopes), then ``/api/<Resource>`` calls with the bearer
token, list endpoints paged with ``pageinate=true&page_size=&page_no=`` and
filtered with ``client_id``. The client id and secret are entered as
``client_id:client_secret`` and stored encrypted. It has NOT been run against
a real or sandbox HaloPSA tenant (see the roadmap, 95.3): a field that
differs shows up as a record without that value or an endpoint listed as
unavailable, never as data from another client.

Only the token request is a POST; every data call is a GET.

What one client brings over:

    client address        -> a location        (source type "customer")
    sites                 -> locations
    users                 -> contacts
    assets                -> assets
    tickets               -> tickets           (status / priority / type names from /api/Status ...)
    ticket actions        -> ticket comments   (hidden-from-user actions stay internal)
    actions with time     -> time entries      (excluded from billing, like every import)
    client contracts      -> contracts         (drafts / expired / cancelled, never active)
    invoices              -> imported invoice history (read-only, 95.8: never sent, reminded,
                             pushed to accounting or counted as revenue)
"""
from __future__ import annotations

from . import canon
from .itflow import html_to_text
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport, SourceUnavailable

SCOPES = 'read:customers read:tickets read:assets read:contracts read:invoices'
PAGE_SIZE = 100
MAX_PAGES = 2000


class HaloTransport(RetryingTransport):
    """RetryingTransport that first obtains the bearer token."""

    def authenticate(self, client_id, client_secret):
        data = self.post_form('/auth/token', {'grant_type': 'client_credentials', 'client_id': client_id,
                                              'client_secret': client_secret, 'scope': SCOPES})
        token = _s((data or {}).get('access_token')) if isinstance(data, dict) else ''
        if not token:
            raise SourceUnavailable('permission', 'the token request returned no access token')
        self.headers['Authorization'] = f'Bearer {token}'


def credentials(api_key):
    client_id, _, secret = _s(api_key).partition(':')
    return client_id, secret


def rows_of(data, key):
    if isinstance(data, list):
        return data
    return (data or {}).get(key) or [] if isinstance(data, dict) else []


class HaloStager(Stager):
    source_system = 'halo'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = HaloTransport(job.source_url, self.auth_headers_for())
        super().__init__(plan, transport)
        self.names = {}
        self.agents = {}

    @staticmethod
    def auth_headers_for():
        return {'Accept': 'application/json'}

    def auth_headers(self):
        return self.auth_headers_for()

    def login(self):
        authenticate = getattr(self.transport, 'authenticate', None)
        if authenticate is not None:
            authenticate(*credentials(self.job.source_api_key))

    def paged(self, resource, key, params=None):
        for page in range(1, MAX_PAGES + 1):
            q = dict(params or {})
            q.update({'pageinate': 'true', 'page_size': PAGE_SIZE, 'page_no': page})
            rows = rows_of(self.transport.get_json(f'/api/{resource}', q), key)
            yield from rows
            if len(rows) < PAGE_SIZE:
                return

    def ours(self, row):
        return _s(row.get('client_id')) in ('', self.org_sid)

    def mine(self, resource, key):
        return [r for r in self.paged(resource, key, {'client_id': self.org_sid}) if self.ours(r)]

    def lookups(self):
        for group, resource in (('status', 'Status'), ('priority', 'Priority'), ('type', 'TicketType')):
            rows = self.collect(f'{group} names', lambda r=resource: rows_of(
                self.transport.get_json(f'/api/{r}'), r.lower()))
            self.names[group] = {_s(r.get('id')): _s(r.get('name')) for r in rows or []}
        agents = self.collect('agent', lambda: rows_of(self.transport.get_json('/api/Agent'), 'agents'))
        self.agents = {_s(a.get('id')): a for a in agents or []}

    def list_customers(self):
        """Every active client, for the whole-MSP run (names and strong keys only)."""
        self.login()
        rows = self.paged('Client', 'clients', {'includeinactive': 'false'})
        return [canon.customer_entry(r.get('id'), r.get('name'), r.get('website'), r.get('tax_number'))
                for r in rows]

    def client(self):
        row = self.transport.get_json(f'/api/Client/{self.org_sid}') or {}
        if _s(row.get('id')) not in ('', self.org_sid):
            raise SourceUnavailable('error', 'the source returned a different client')
        return row

    def fetch(self):
        self.login()
        client = self.client()
        name = _s(client.get('name'))
        self.lookups()
        if any(_s(client.get(k)) for k in ('address', 'city', 'postcode', 'main_site_address')):
            self.put('customer', dict(client, id=self.org_sid), name=f'{name} - main address')
        for stype, resource, key, namekey in (('location', 'Site', 'sites', 'name'),
                                              ('contact', 'Users', 'users', 'name'),
                                              ('asset', 'Asset', 'assets', 'inventory_number'),
                                              ('contract', 'ClientContract', 'contracts', 'ref')):
            for row in self.collect(stype, lambda r=resource, k=key: self.mine(r, k)) or []:
                self.put(stype, dict(row, id=_s(row.get('id'))), name=row.get(namekey))
        self.fetch_tickets()
        for row in self.collect('invoice', lambda: self.mine('Invoice', 'invoices')) or []:
            self.put('invoice', dict(row, id=_s(row.get('id'))), name=f"Invoice {_s(row.get('id'))}")
        return name or f'Client {self.org_sid}'

    def ticket_values(self, row):
        name = lambda field, group: (_s(row.get(f'{field}_name'))
                                     or self.names.get(group, {}).get(_s(row.get(f'{field}_id')), ''))
        return {'status': name('status', 'status'), 'priority': name('priority', 'priority'),
                'category': name('tickettype', 'type'), 'closed': bool(_s(row.get('dateclosed')))}

    def fetch_tickets(self):
        tickets = self.collect('ticket', lambda: self.mine('Tickets', 'tickets')) or []
        for row in tickets:
            raw = dict(row, id=_s(row.get('id')), _values=self.ticket_values(row),
                       _agent=self.agents.get(_s(row.get('agent_id'))) or {})
            self.put('ticket', raw, name=f"#{raw['id']} {_s(row.get('summary'))}")
        for tid in sorted({_s(r.get('id')) for r in tickets}):
            rows = self.collect('ticket_comment', lambda t=tid: list(self.paged(
                'Actions', 'actions', {'ticket_id': t, 'excludesys': 'true'})))
            if rows is None:
                return  # one gap entry is enough
            for row in rows:
                self.put_action(tid, row)

    def put_action(self, tid, row):
        if _s(row.get('ticket_id')) not in ('', tid):
            return
        raw = dict(row, id=f"{tid}-{_s(row.get('id'))}", _ticket_id=tid,
                   _agent=self.agents.get(_s(row.get('who_agentid') or row.get('agent_id'))) or {})
        self.put('ticket_comment', raw, name=f"action {row.get('id')}")
        if canon.hours_to_minutes(row.get('timetaken')):
            self.put('ticket_time', dict(raw), name=f"time on action {row.get('id')}")


def _ha_customer(sid, raw, overrides):
    return canon.location(sid, f"{_s(raw.get('name'))} - main address",
                          street=raw.get('address') or raw.get('main_site_address'), city=raw.get('city'),
                          state=raw.get('state'), postal=raw.get('postcode'), phone=raw.get('phone_number'))


def _ha_site(sid, raw, overrides):
    return canon.location(sid, raw.get('name'), street=raw.get('line1') or raw.get('address'),
                          street2=raw.get('line2'), city=raw.get('line3') or raw.get('city'),
                          state=raw.get('line4') or raw.get('state'), postal=raw.get('postcode'),
                          phone=raw.get('phonenumber'))


def _ha_user(sid, raw, overrides):
    return canon.contact(sid, raw.get('firstname') or raw.get('name'), raw.get('surname'),
                         email=raw.get('emailaddress'), phone=raw.get('phonenumber') or raw.get('mobilenumber'),
                         title=raw.get('jobtitle'), location_id=_s(raw.get('site_id')) or None)


def _ha_asset(sid, raw, overrides):
    return canon.asset('halo', sid, raw.get('key_field') or raw.get('inventory_number'),
                       asset_type=raw.get('assettype_name'), serial=raw.get('serialnumber'),
                       tag=raw.get('inventory_number'), hostname=raw.get('key_field'),
                       ip=raw.get('ipaddress'), custom={'asset_type': _s(raw.get('assettype_name'))},
                       contact_id=_s(raw.get('user_id')) or None, location_id=_s(raw.get('site_id')) or None)


def _ha_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    closed = raw.get('dateclosed')
    return canon.ticket('halo', sid, overrides, reference=f'#{sid}', subject=raw.get('summary'),
                        description=html_to_text(raw.get('details')), status=values.get('status'),
                        priority=values.get('priority'), category=values.get('category'),
                        created=raw.get('dateoccurred'), resolved=closed, closed=closed,
                        assignee_email=(raw.get('_agent') or {}).get('email'),
                        contact_id=_s(raw.get('user_id')) or None, site_id=_s(raw.get('site_id')) or None,
                        asset_id=_s(raw.get('asset_id')) or None)


def _ha_action(sid, raw, overrides):
    agent = raw.get('_agent') or {}
    return canon.comment(sid, raw.get('_ticket_id'), html_to_text(raw.get('note')),
                         internal=bool(raw.get('hiddenfromuser')),
                         author_name=_s(raw.get('who')) or _s(agent.get('name')),
                         author_email=agent.get('email'), created=raw.get('datetime') or raw.get('actiondatecreated'))


def _ha_time(sid, raw, overrides):
    agent = raw.get('_agent') or {}
    return canon.time_entry('HaloPSA', sid, raw.get('_ticket_id'),
                            raw.get('startdate') or raw.get('datetime'), raw.get('enddate'),
                            minutes=canon.hours_to_minutes(raw.get('timetaken')),
                            billable=bool(raw.get('chargerate') or raw.get('billable')),
                            technician_email=agent.get('email'), technician_name=_s(raw.get('who')))


def _ha_contract(sid, raw, overrides):
    status = _s(raw.get('status_name')) or ('Active' if raw.get('active') else 'Inactive')
    return canon.contract('HaloPSA', sid, raw.get('ref'), kind=_s(raw.get('contract_type_name')),
                          status=status, start=raw.get('start_date'), end=raw.get('end_date'),
                          notes=html_to_text(raw.get('notes')))


def _ha_invoice(sid, raw, overrides):
    def f(*keys):  # field names vary between Halo versions
        return canon.first(raw, *keys)

    total = f('total', 'invoice_total', 'totalinctax')
    paid = f('amount_paid', 'amountpaid')
    if paid is None:
        paid = canon.paid_from_balance(total, f('amount_due', 'amountdue'))
    lines = [{'description': canon.first(l, 'item_shortdescription', 'description', 'item_description'),
              'quantity': canon.first(l, 'qty_order', 'quantity'), 'unit_price': canon.first(l, 'unit_price', 'price'),
              'total': canon.first(l, 'net_amount', 'total')} for l in raw.get('lines') or [] if isinstance(l, dict)]
    return canon.invoice('halo', 'HaloPSA', sid, number=f('invoicenumber', 'invoice_number', 'thirdpartyinvoicenumber'),
                         date=f('invoice_date', 'invoicedate', 'datecreated'), due=f('due_date', 'duedate'),
                         total=total, tax=f('total_tax', 'totaltax', 'tax_amount'), paid=paid,
                         currency=f('currency_code', 'currency'), status=f('status_name', 'status'), lines=lines)


_BUILDERS = {'customer': _ha_customer, 'location': _ha_site, 'contact': _ha_user, 'asset': _ha_asset,
             'ticket': _ha_ticket, 'ticket_comment': _ha_action, 'ticket_time': _ha_time,
             'contract': _ha_contract, 'invoice': _ha_invoice}


def halo_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown HaloPSA record type {source_type}')
    return build(raw.get('id'), raw, overrides)
