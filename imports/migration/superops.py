"""SuperOps as a migration source (95.10).

Built from SuperOps' published GraphQL API documentation: one endpoint
(``https://api.superops.ai/msp``, or ``https://euapi.superops.ai/msp`` for EU
accounts), the API token as ``Authorization: Bearer``, the account's
subdomain in the ``CustomerSubDomain`` header, list queries taking
``ListInfoInput`` (page, pageSize, condition) and answering with
``listInfo { hasMore }``. It has NOT been run against a real or sandbox
SuperOps account yet (see the roadmap, 95.10): a query whose fields differ in
a real account comes back as a GraphQL error and the record type is listed
as unavailable with that reason, never imported half-read.

What one client brings over:

    client sites          -> locations (staged as source type "location")
    client users          -> contacts  (staged as source type "contact")
    assets                -> assets
    tickets               -> tickets
    ticket conversations  -> ticket comments (public)
    ticket notes          -> ticket comments (private notes stay internal)

Time entries (worklogs) are not read yet; the plan lists them as not
supported. Every record is checked against the chosen client on the client
side too.
"""
from __future__ import annotations

import hashlib

from . import canon
from .itflow import html_to_text
from .normalize import _s
from .sources import Stager
from .transport import RetryingTransport

DEFAULT_URL = 'https://api.superops.ai'
ENDPOINT = '/msp'
PAGE_SIZE = 100
MAX_PAGES = 1000

CLIENT = 'query getClient($input: ClientIdentifierInput!) { getClient(input: $input) { accountId name } }'
LISTS = {
    # source type: (query name, result key, selection, condition attribute)
    'location': ('getClientSiteList', 'sites',
             'id name line1 line2 city stateCode postalCode countryCode contactNumber client', 'client.accountId'),
    'contact': ('getClientUserList', 'userList',
             'userId firstName lastName name email contactNumber site client', 'client.accountId'),
    'asset': ('getAssetList', 'assets',
              'assetId name assetClass client site requester hostName platform serialNumber manufacturer model '
              'privateIp macAddresses', 'client.accountId'),
    'ticket': ('getTicketList', 'tickets',
               'ticketId displayId subject ticketType source client site requester technician status priority '
               'category subcategory createdTime updatedTime firstResponseTime resolutionTime', 'client.accountId'),
}
CONVERSATIONS = ('query getTicketConversationList($input: TicketIdentifierInput!) { '
                 'getTicketConversationList(input: $input) { conversationId content time user type } }')
NOTES = ('query getTicketNoteList($input: TicketIdentifierInput!) { '
         'getTicketNoteList(input: $input) { noteId addedBy addedOn content privacyType } }')


def auth_headers(api_key, subdomain):
    return {'Authorization': f'Bearer {api_key}', 'CustomerSubDomain': subdomain,
            'Content-Type': 'application/json', 'Accept': 'application/json'}


def list_query(name, key, selection):
    return (f'query {name}($input: ListInfoInput!) {{ {name}(input: $input) {{ {key} {{ {selection} }} '
            f'listInfo {{ page pageSize hasMore totalCount }} }} }}')


def _ref(value, key):
    """SuperOps returns linked objects as JSON ({accountId, name} ...)."""
    if isinstance(value, dict):
        return _s(value.get(key))
    return ''


def subdomain_of(job):
    return _s((job.field_mappings or {}).get('customer_subdomain'))


class SuperOpsStager(Stager):
    source_system = 'superops'

    def __init__(self, plan, transport=None):
        if transport is None:
            job = plan.import_job
            transport = RetryingTransport(job.source_url or DEFAULT_URL,
                                          auth_headers(job.source_api_key, subdomain_of(job)))
        super().__init__(plan, transport)

    def auth_headers(self):
        return auth_headers(self.job.source_api_key, subdomain_of(self.job))

    def query(self, query, variables):
        data = self.transport.post_json(ENDPOINT, {'query': query, 'variables': variables}) or {}
        return data.get('data') or {}

    def paged(self, source_type):
        name, key, selection, attribute = LISTS[source_type]
        q = list_query(name, key, selection)
        page = 1
        while page <= MAX_PAGES:
            result = self.query(q, {'input': {'page': page, 'pageSize': PAGE_SIZE, 'condition': {
                'attribute': attribute, 'operator': 'is', 'value': self.org_sid}}}).get(name) or {}
            rows = result.get(key) or []
            yield from rows
            if not rows or not (result.get('listInfo') or {}).get('hasMore'):
                return
            page += 1

    def mine(self, source_type):
        return [r for r in self.paged(source_type) if _ref(r.get('client'), 'accountId') == self.org_sid]

    def client(self):
        """The chosen client; SourceUnavailable when the source answers with a different one."""
        client = self.query(CLIENT, {'input': {'accountId': self.org_sid}}).get('getClient') or {}
        if _s(client.get('accountId')) not in ('', self.org_sid):
            from .transport import SourceUnavailable
            raise SourceUnavailable('error', 'the source returned a different client')
        return client

    def fetch(self):
        client = self.client()
        for stype, idkey, namekey in (('location', 'id', 'name'), ('contact', 'userId', 'name'),
                                      ('asset', 'assetId', 'name')):
            for row in self.collect(stype, lambda s=stype: self.mine(s)) or []:
                self.put(stype, dict(row, id=_s(row.get(idkey))), name=row.get(namekey))
        tickets = self.collect('ticket', lambda: self.mine('ticket')) or []
        for row in tickets:
            self.put_ticket(row)
        self.fetch_ticket_children([_s(r.get('ticketId')) for r in tickets])
        if tickets:
            self.gap('worklog', 'not_supported', 'time entries (worklogs) are not read from SuperOps yet')
        return _s(client.get('name')) or f'Client {self.org_sid}'

    def put_ticket(self, row):
        raw = dict(row, id=_s(row.get('ticketId')))
        raw['_values'] = {'status': _s(row.get('status')), 'priority': _s(row.get('priority')),
                          'category': _s(row.get('category')) or _s(row.get('ticketType')),
                          'closed': bool(_s(row.get('resolutionTime')))}
        self.put('ticket', raw, name=f"{_s(row.get('displayId')) or raw['id']} {_s(row.get('subject'))}")

    def fetch_ticket_children(self, ticket_ids):
        ok = {'conversation': True, 'note': True}
        for tid in ticket_ids:
            for kind, query, name, idkey in (('conversation', CONVERSATIONS, 'getTicketConversationList',
                                              'conversationId'),
                                             ('note', NOTES, 'getTicketNoteList', 'noteId')):
                if not ok[kind]:
                    continue
                rows = self.collect(f'ticket_{kind}', lambda q=query, n=name, t=tid: self.query(
                    q, {'input': {'ticketId': t}}).get(n) or [])
                ok[kind] = rows is not None  # one gap entry is enough
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    sid = _s(row.get(idkey)) or hashlib.sha256(
                        repr(sorted(row.items())).encode()).hexdigest()[:16]
                    self.put(f'ticket_{kind}', dict(row, id=f'{tid}-{sid}', _ticket_id=tid),
                             name=f'{kind} {sid}')


def _site_id(raw):
    return _ref(raw.get('site'), 'id') or None


def _first_mac(raw):
    macs = raw.get('macAddresses')
    return (macs or [''])[0] if isinstance(macs, list) else macs


def _so_location(sid, raw, overrides):  # a client site
    return canon.location(sid, raw.get('name'), street=raw.get('line1'), street2=raw.get('line2'),
                          city=raw.get('city'), state=raw.get('stateCode'), postal=raw.get('postalCode'),
                          country=raw.get('countryCode'), phone=raw.get('contactNumber'))


def _so_contact(sid, raw, overrides):  # a client user
    return canon.contact(sid, raw.get('firstName'), raw.get('lastName'), full=raw.get('name'),
                         email=raw.get('email'), phone=raw.get('contactNumber'), location_id=_site_id(raw))


def _so_asset(sid, raw, overrides):
    return canon.asset('superops', sid, raw.get('name'), asset_type=raw.get('assetClass'),
                       serial=raw.get('serialNumber'), manufacturer=raw.get('manufacturer'),
                       model=raw.get('model'), hostname=raw.get('hostName'), ip=raw.get('privateIp'),
                       mac=_first_mac(raw),
                       os_name=raw.get('platform'),
                       custom={'asset_class': _s(raw.get('assetClass'))},
                       contact_id=_ref(raw.get('requester'), 'userId') or None,
                       location_id=_site_id(raw))


def _so_ticket(sid, raw, overrides):
    values = raw.get('_values') or {}
    resolved = raw.get('resolutionTime')
    return canon.ticket('superops', sid, overrides, reference=_s(raw.get('displayId')) or f'#{sid}',
                        subject=raw.get('subject'), status=values.get('status'),
                        description='Imported from SuperOps. The conversation is in the comments.',
                        priority=values.get('priority'), category=values.get('category'),
                        created=raw.get('createdTime'), resolved=resolved,
                        closed=resolved if _s(values.get('status')).lower() == 'closed' else None,
                        first_response=raw.get('firstResponseTime'),
                        assignee_email=_ref(raw.get('technician'), 'email'),
                        contact_id=_ref(raw.get('requester'), 'userId') or None,
                        asset_id=None, site_id=_site_id(raw))


def _dict_field(raw, key):
    return raw.get(key) if isinstance(raw.get(key), dict) else {}


def _so_conversation(sid, raw, overrides):
    user = _dict_field(raw, 'user')
    return canon.comment(sid, raw.get('_ticket_id'), html_to_text(raw.get('content')), internal=False,
                         author_name=_s(user.get('name')), author_email=_s(user.get('email')),
                         created=raw.get('time'))


def _so_note(sid, raw, overrides):
    user = _dict_field(raw, 'addedBy')
    return canon.comment(sid, raw.get('_ticket_id'), html_to_text(raw.get('content')),
                         internal=_s(raw.get('privacyType')).upper() != 'PUBLIC',
                         author_name=_s(user.get('name')), author_email=_s(user.get('email')),
                         created=raw.get('addedOn'))


_BUILDERS = {'location': _so_location, 'contact': _so_contact, 'asset': _so_asset, 'ticket': _so_ticket,
             'ticket_conversation': _so_conversation, 'ticket_note': _so_note}


def superops_canonical(source_type, raw, secrets, overrides):
    build = _BUILDERS.get(source_type)
    if build is None:
        raise ValueError(f'unknown SuperOps record type {source_type}')
    return build(raw.get('id'), raw, overrides)
