"""95.10: Atera and SuperOps as plan-based migration sources.

All payloads are SYNTHETIC, shaped after the vendors' published API
documentation (Atera REST v3 list envelopes, SuperOps GraphQL list queries).
No test talks to a real Atera or SuperOps account, and none of this proves
the sources against one: the roadmap keeps 95.10 not ready until a real or
sandbox run.
"""
from __future__ import annotations

import copy
import io
import shutil
import tempfile
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from assets.models import Asset, Contact
from core.models import Organization
from imports.migration.applier import apply_plan
from imports.migration.mapping import mapping_rows
from imports.migration.planner import build_plan, freeze, set_type_override
from imports.migration.sources import stager_for
from imports.migration.transport import RetryingTransport, SourceUnavailable
from imports.migration.undo import rollback_plan
from imports.migration.verification import verify
from imports.models import ImportJob, MigrationPlan
from imports.tests_rehearsal import FakeTransport
from locations.models import Location
from psa.models import BillingQueueDecision, Ticket, TicketComment, TicketTimeEntry

User = get_user_model()

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

ATERA_KEY = 'ATERA-KEY-synthetic-do-not-leak'
SUPEROPS_KEY = 'SUPEROPS-TOKEN-synthetic-do-not-leak'


# ---------------------------------------------------------------------------
# Synthetic Atera payloads (customer 501; customer 777 must never come over)
# ---------------------------------------------------------------------------

def _page(items, page=1, total_pages=1):
    nxt = f'https://app.atera.com/api/v3/x?page={page + 1}' if page < total_pages else ''
    return {'items': items, 'totalItemCount': len(items), 'page': page, 'itemsInPage': 50,
            'totalPages': total_pages, 'prevLink': '', 'nextLink': nxt}


def atera_routes(subject='Printer offline'):
    contacts_p1 = [
        {'EndUserID': 11, 'CustomerID': 501, 'CustomerName': 'Bluebird Dental', 'Firstname': 'Jane',
         'Lastname': 'Doe', 'Email': 'jane@bluebird.test', 'Phone': '555-0100', 'JobTitle': 'Office Manager'},
        {'EndUserID': 99, 'CustomerID': 777, 'CustomerName': 'Other Co', 'Firstname': 'Not',
         'Lastname': 'Ours', 'Email': 'x@other.test'},
    ]
    contacts_p2 = [
        {'EndUserID': 12, 'CustomerID': 501, 'Firstname': 'Bob', 'Lastname': 'Stone', 'Email': 'bob@bluebird.test'},
    ]
    tickets = [
        {'TicketID': 9001, 'TicketTitle': subject, 'TicketStatus': 'Open', 'TicketPriority': 'High',
         'TicketType': 'Incident', 'CustomerID': 501, 'EndUserID': 11, 'EndUserEmail': 'jane@bluebird.test',
         'TicketCreatedDate': '2026-11-02T09:15:00Z', 'TechnicianEmail': 'tech@msp.test',
         'FirstResponseDate': '2026-11-02T09:30:00Z'},
        {'TicketID': 9002, 'TicketTitle': 'Old request', 'TicketStatus': 'Closed', 'TicketPriority': 'Low',
         'TicketType': 'Request', 'CustomerID': 501, 'TicketCreatedDate': '2026-10-01T08:00:00',
         'TicketResolvedDate': '2026-10-02T08:00:00'},
        {'TicketID': 9100, 'TicketTitle': 'Other customer ticket', 'TicketStatus': 'Open', 'CustomerID': 777},
    ]
    return {
        '/api/v3/customers/501': {'CustomerID': 501, 'CustomerName': 'Bluebird Dental', 'Address': '1 Main St',
                                  'City': 'Springfield', 'State': 'IL', 'Zipcode': '62701',
                                  'Country': 'United States', 'Phone': '555-0000'},
        '/api/v3/contacts': lambda p: _page(contacts_p1, 1, 2) if p.get('page') == 1 else _page(contacts_p2, 2, 2),
        '/api/v3/agents/customer/501': _page([
            {'AgentID': 301, 'CustomerID': 501, 'MachineName': 'BB-FRONTDESK', 'OS': 'Windows 11 Pro',
             'OSType': 'Work Station', 'Vendor': 'Dell Inc.', 'VendorBrandModel': 'OptiPlex 7010',
             'VendorSerialNumber': 'SN-301', 'IpAddresses': ['10.1.0.21'], 'MacAddresses': ['00:11:22:33:44:55'],
             'DeviceGuid': 'guid-301'},
            {'AgentID': 302, 'CustomerID': 777, 'MachineName': 'OTHER-PC'},
        ]),
        '/api/v3/tickets': _page(tickets),
        '/api/v3/tickets/9001/comments': _page([
            {'Date': '2026-11-02T09:15:00Z', 'Comment': 'The front desk printer is offline.', 'EndUserID': 11,
             'FirstName': 'Jane', 'LastName': 'Doe', 'Email': 'jane@bluebird.test', 'IsInternal': False},
            {'Date': '2026-11-02T09:40:00Z', 'Comment': 'Driver reinstalled; check spooler.',
             'TechnicianEmail': 'tech@msp.test', 'IsInternal': True},
        ]),
        '/api/v3/tickets/9002/comments': _page([]),
        '/api/v3/tickets/9001/workhoursrecords': _page([
            {'WorkHoursID': 71, 'StartWorkHour': '2026-11-02T09:30:00Z', 'EndWorkHour': '2026-11-02T10:15:00Z',
             'TechnicianEmail': 'tech@msp.test', 'TechnicianFullName': 'Tess Tech', 'Billable': True},
        ]),
        '/api/v3/tickets/9002/workhoursrecords': _page([]),
    }


# ---------------------------------------------------------------------------
# Synthetic SuperOps payloads (client 8001; client 8999 must never come over)
# ---------------------------------------------------------------------------

def superops_data(conversation='Email not syncing on the reception PC'):
    ours = {'accountId': '8001', 'name': 'Harbor Freight Lines'}
    other = {'accountId': '8999', 'name': 'Other'}
    return {
        'getClient': {'accountId': '8001', 'name': 'Harbor Freight Lines'},
        'getClientSiteList': {'sites': [
            {'id': 'S1', 'name': 'Harbor HQ', 'line1': '9 Dock Rd', 'city': 'Portland', 'stateCode': 'OR',
             'postalCode': '97201', 'countryCode': 'US', 'client': ours},
            {'id': 'S9', 'name': 'Other site', 'client': other}]},
        'getClientUserList': {'userList': [
            {'userId': 'U1', 'firstName': 'Ana', 'lastName': 'Reyes', 'email': 'ana@harbor.test',
             'contactNumber': '555-0200', 'site': {'id': 'S1', 'name': 'Harbor HQ'}, 'client': ours},
            {'userId': 'U9', 'firstName': 'Not', 'lastName': 'Ours', 'email': 'n@other.test', 'client': other}]},
        'getAssetList': {'assets': [
            {'assetId': 'A1', 'name': 'HF-RECEPTION', 'assetClass': 'Desktop', 'hostName': 'hf-reception',
             'platform': 'Windows 10', 'serialNumber': 'SN-A1', 'manufacturer': 'HP', 'model': 'EliteDesk',
             'privateIp': '10.2.0.5', 'macAddresses': ['AA:BB:CC:DD:EE:01'], 'client': ours,
             'site': {'id': 'S1'}, 'requester': {'userId': 'U1'}}]},
        'getTicketList': {'tickets': [
            {'ticketId': 'T1', 'displayId': 'TKT-101', 'subject': 'Outlook keeps asking for password',
             'status': 'In Progress', 'priority': 'Urgent', 'category': 'Email', 'client': ours,
             'site': {'id': 'S1'}, 'requester': {'userId': 'U1', 'email': 'ana@harbor.test'},
             'technician': {'userId': 'X', 'email': 'tech@msp.test'}, 'createdTime': '2026-12-01T10:00:00'},
            {'ticketId': 'T9', 'displayId': 'TKT-999', 'subject': 'Not ours', 'client': other}]},
        'getTicketConversationList': [
            {'conversationId': 'C1', 'content': f'<p>{conversation}</p>', 'time': '2026-12-01T10:00:00',
             'user': {'name': 'Ana Reyes', 'email': 'ana@harbor.test'}, 'type': 'REQ'}],
        'getTicketNoteList': [
            {'noteId': 'N1', 'content': 'Reset the profile', 'addedOn': '2026-12-01T11:00:00',
             'addedBy': {'name': 'Tess Tech'}, 'privacyType': 'PRIVATE'}],
    }


class FakeGraphQLTransport(FakeTransport):
    """Answers SuperOps queries by operation name from ``data``; a name mapped
    to an Exception raises it (an API gap or a permission error)."""

    def __init__(self, data):
        super().__init__({})
        self.data = data
        self.posts = []

    def post_json(self, path, payload):
        self.posts.append((path, copy.deepcopy(payload)))
        if path != '/msp':
            raise AssertionError(path)
        name = payload['query'].split('(')[0].split()[-1]
        answer = self.data.get(name)
        if isinstance(answer, Exception):
            raise answer
        if name in ('getClientSiteList', 'getClientUserList', 'getAssetList', 'getTicketList'):
            answer = dict(answer, listInfo={'page': 1, 'pageSize': 100, 'hasMore': False, 'totalCount': 1})
        return {'data': {name: copy.deepcopy(answer)}}


class APISourceBase(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp(prefix='psa-api-media-')
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        call_command('psa_seed_defaults', stdout=io.StringIO())
        self.user = User.objects.create_user('migrator', 'm@example.com', 'pw', is_superuser=True)
        self.org = Organization.objects.create(name='Bluebird Dental', slug='bluebird-dental')
        self.other = Organization.objects.create(name='Harbor Freight Lines', slug='harbor-freight')

    def make_plan(self, system, source_org, org=None, account=None):
        key = ATERA_KEY if system == 'atera' else SUPEROPS_KEY
        job = ImportJob.objects.create(source_type=system, source_url='https://app.atera.com'
                                       if system == 'atera' else 'https://api.superops.ai',
                                       source_api_key=key, target_organization=org or self.org,
                                       field_mappings={'customer_subdomain': 'harbormsp'}
                                       if system == 'superops' else {},
                                       started_by=self.user, dry_run=True)
        return MigrationPlan.objects.create(import_job=job, source_account=account or f'{system}.test',
                                            source_organization_id=source_org)

    def stage(self, plan, transport):
        stager_for(plan, transport).stage()
        build_plan(plan)
        plan.refresh_from_db()
        return plan

    def item(self, plan, source_type, source_id):
        return plan.items.get(source_type=source_type, source_id=str(source_id))

    def counts(self, org):
        return (Location.objects.filter(organization=org).count(), Contact.objects.filter(organization=org).count(),
                Asset.objects.filter(organization=org).count(), Ticket.objects.filter(organization=org).count(),
                TicketComment.objects.filter(ticket__organization=org).count(),
                TicketTimeEntry.objects.filter(ticket__organization=org).count())


class AteraSourceTests(APISourceBase):

    def atera_plan(self, **kw):
        return self.stage(self.make_plan('atera', '501'), FakeTransport(atera_routes(**kw)))

    def test_dry_run_stages_one_customer_and_writes_nothing(self):
        before = self.counts(self.org)
        transport = FakeTransport(atera_routes())
        plan = self.stage(self.make_plan('atera', '501'), transport)
        self.assertEqual(self.counts(self.org), before)
        self.assertEqual(plan.status, 'planned')
        staged = set(plan.staged.values_list('source_type', 'source_id'))
        self.assertIn(('contact', '12'), staged)  # second page was read
        for other in (('contact', '99'), ('agent', '302'), ('ticket', '9100')):
            self.assertNotIn(other, staged)
        self.assertEqual(self.item(plan, 'ticket', '9001').category, 'create')
        self.assertEqual(self.item(plan, 'customer', '501').target_kind, 'location')
        # The paging parameters of the documented API were sent.
        pages = [c[2] for c in transport.calls if c[0] == 'json' and c[1] == '/api/v3/contacts']
        self.assertEqual([p['page'] for p in pages], [1, 2])
        self.assertTrue(all(p['itemsInPage'] == 50 for p in pages))
        groups = {r['group'] for r in mapping_rows(plan)}
        self.assertEqual(groups, {'atera_ticket_status', 'atera_ticket_priority', 'atera_ticket_type', 'atera_queue'})

    def test_apply_maps_fields_and_rollback_removes_only_the_batch(self):
        Contact.objects.create(organization=self.other, first_name='Jane', last_name='Doe',
                               email='jane@bluebird.test')
        plan = self.atera_plan()
        freeze(plan, self.user)
        counts = apply_plan(plan, self.user)
        self.assertEqual(counts['failed'], 0, counts)
        asset = Asset.objects.get(organization=self.org, name='BB-FRONTDESK')
        self.assertEqual((asset.serial_number, asset.manufacturer, asset.asset_type, asset.ip_address),
                         ('SN-301', 'Dell Inc.', 'workstation', '10.1.0.21'))
        ticket = Ticket.objects.get(organization=self.org, subject='Printer offline')
        self.assertEqual((ticket.status.slug, ticket.priority.code), ('in-progress', 'P2'))
        self.assertEqual(ticket.contact.email, 'jane@bluebird.test')
        self.assertEqual(ticket.custom_fields['imported_from'], 'atera')
        internal = TicketComment.objects.get(ticket=ticket, is_internal=True)
        self.assertIn('spooler', internal.body)
        entry = TicketTimeEntry.objects.get(ticket=ticket)
        self.assertEqual(entry.duration_minutes, 45)
        # Imported time never reaches billing twice.
        self.assertTrue(BillingQueueDecision.objects.filter(source='time', source_id=str(entry.pk),
                                                            state='excluded').exists())
        closed = Ticket.objects.get(organization=self.org, subject='Old request')
        self.assertEqual(closed.status.slug, 'closed')
        # The other customer's same-address contact was not touched or matched.
        self.assertEqual(Contact.objects.filter(organization=self.other).count(), 1)
        self.assertEqual(verify(plan)['not_imported'], [])

        report = rollback_plan(plan, self.user)
        self.assertTrue(report['complete'], report['kept'])
        self.assertEqual(self.counts(self.org), (0, 0, 0, 0, 0, 0))
        self.assertEqual(Contact.objects.filter(organization=self.other).count(), 1)

    def test_rerun_is_idempotent_and_source_change_is_an_update(self):
        plan = self.atera_plan()
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        again = self.atera_plan()
        self.assertEqual(self.item(again, 'contact', '11').category, 'unchanged')
        self.assertEqual(self.item(again, 'agent', '301').category, 'unchanged')
        changed = self.atera_plan(subject='Printer offline (front desk)')
        self.assertEqual(self.item(changed, 'ticket', '9001').category, 'update')

    def test_existing_contact_and_asset_are_matched_not_duplicated(self):
        existing = Contact.objects.create(organization=self.org, first_name='Jane', last_name='D.',
                                          email='JANE@bluebird.test')
        asset = Asset.objects.create(organization=self.org, name='frontdesk', serial_number='SN-301')
        plan = self.atera_plan()
        self.assertEqual((self.item(plan, 'contact', '11').category, self.item(plan, 'contact', '11').target_id),
                         ('duplicate', existing.pk))
        self.assertEqual(self.item(plan, 'agent', '301').target_id, asset.pk)
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        self.assertEqual(Contact.objects.filter(organization=self.org, email__iexact='jane@bluebird.test').count(), 1)

    def test_unreadable_endpoint_is_listed_and_the_rest_imports(self):
        routes = atera_routes()
        routes['/api/v3/tickets'] = SourceUnavailable('permission', 'HTTP 403', status=403)
        plan = self.stage(self.make_plan('atera', '501'), FakeTransport(routes))
        self.assertIn({'source_type': 'ticket', 'kind': 'permission', 'reason': 'HTTP 403'}, plan.unavailable)
        self.assertFalse(plan.staged.filter(source_type='ticket').exists())
        self.assertTrue(plan.staged.filter(source_type='contact').exists())

    def test_value_mapping_changes_the_plan(self):
        plan = self.atera_plan()
        set_type_override(plan, 'atera_ticket_status', 'Open', 'waiting-on-client')
        build_plan(plan)
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        self.assertEqual(Ticket.objects.get(subject='Printer offline').status.slug, 'waiting-on-client')
        # Another source's group cannot be set on this plan.
        from imports.migration.planner import PlanError
        plan2 = self.atera_plan()
        with self.assertRaises(PlanError):
            set_type_override(plan2, 'superops_ticket_status', 'Open', 'closed')

    def test_api_key_is_encrypted_and_never_staged(self):
        plan = self.atera_plan()
        with connection.cursor() as cur:
            cur.execute('SELECT source_api_key FROM import_jobs WHERE id = %s', [plan.import_job_id])
            stored = cur.fetchone()[0]
        self.assertNotIn(ATERA_KEY, stored)
        for rec in plan.staged.all():
            self.assertNotIn(ATERA_KEY, str(rec.raw))
        self.assertEqual(plan.import_job.source_api_key, ATERA_KEY)


class SuperOpsSourceTests(APISourceBase):

    def superops_plan(self, data=None, org=None):
        transport = FakeGraphQLTransport(data or superops_data())
        plan = self.stage(self.make_plan('superops', '8001', org=org or self.other), transport)
        return plan, transport

    def test_dry_run_scoped_to_the_client(self):
        plan, transport = self.superops_plan()
        self.assertEqual(self.counts(self.other), (0, 0, 0, 0, 0, 0))
        staged = set(plan.staged.values_list('source_type', 'source_id'))
        for other in (('location', 'S9'), ('contact', 'U9'), ('ticket', 'T9')):
            self.assertNotIn(other, staged)
        # The client filter of the documented ListInfoInput was sent.
        listing = next(p for _, p in transport.posts if 'getTicketList' in p['query'])
        self.assertEqual(listing['variables']['input']['condition'],
                         {'attribute': 'client.accountId', 'operator': 'is', 'value': '8001'})
        self.assertIn({'source_type': 'worklog', 'kind': 'not_supported',
                       'reason': 'time entries (worklogs) are not read from SuperOps yet'}, plan.unavailable)

    def test_apply_and_rollback(self):
        plan, _ = self.superops_plan()
        freeze(plan, self.user)
        counts = apply_plan(plan, self.user)
        self.assertEqual(counts['failed'], 0, counts)
        site = Location.objects.get(organization=self.other, name='Harbor HQ')
        contact = Contact.objects.get(organization=self.other, email='ana@harbor.test')
        ticket = Ticket.objects.get(organization=self.other)
        self.assertEqual(ticket.custom_fields['source_reference'], 'TKT-101')
        self.assertEqual((ticket.priority.code, ticket.status.slug, ticket.contact_id, ticket.site_id),
                         ('P1', 'in-progress', contact.pk, site.pk))
        public = TicketComment.objects.get(ticket=ticket, is_internal=False)
        self.assertEqual(public.body, 'Email not syncing on the reception PC')  # HTML -> text
        self.assertTrue(TicketComment.objects.filter(ticket=ticket, is_internal=True,
                                                     body='Reset the profile').exists())
        asset = Asset.objects.get(organization=self.other, name='HF-RECEPTION')
        self.assertEqual((asset.primary_contact_id, asset.serial_number), (contact.pk, 'SN-A1'))
        report = rollback_plan(plan, self.user)
        self.assertTrue(report['complete'], report['kept'])
        self.assertEqual(self.counts(self.other), (0, 0, 0, 0, 0, 0))

    def test_query_error_is_an_unavailable_type_not_a_failure(self):
        data = superops_data()
        data['getAssetList'] = SourceUnavailable('api_gap', 'GraphQL error: Cannot query field "platform"')
        plan, _ = self.superops_plan(data)
        self.assertTrue(any(u['source_type'] == 'asset' and u['kind'] == 'api_gap' for u in plan.unavailable))
        self.assertTrue(plan.staged.filter(source_type='ticket').exists())

    def test_rerun_unchanged_and_ticket_reference_does_not_match_other_sources(self):
        plan, _ = self.superops_plan()
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        again, _ = self.superops_plan()
        self.assertEqual(self.item(again, 'ticket', 'T1').category, 'unchanged')
        # A JSON-imported ticket with the same reference is a different source: no match.
        t = Ticket.objects.get(organization=self.other)
        from imports.migration.targets import SPECS
        self.assertEqual(SPECS['ticket'].matches(self.other, {'custom_fields': {
            'imported_from': 'json', 'source_reference': 'TKT-101'}}), [])
        self.assertEqual(SPECS['ticket'].matches(self.other, {'custom_fields': {
            'imported_from': 'superops', 'source_reference': 'TKT-101'}}), [t])


class _Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class RetryingTransportTests(TestCase):

    def transport(self, responses):
        sleeps = []
        t = RetryingTransport('https://app.atera.com', {'X-API-KEY': ATERA_KEY}, sleep=sleeps.append)
        t.session = _Session(responses)
        return t, sleeps

    def test_rate_limit_is_retried_with_capped_retry_after(self):
        t, sleeps = self.transport([_Resp(429, headers={'Retry-After': '600'}), _Resp(503),
                                    _Resp(200, {'items': []})])
        self.assertEqual(t.get_json('/api/v3/contacts', {'page': 1}), {'items': []})
        self.assertEqual(sleeps, [30.0, 4.0])  # Retry-After capped at 30 s; then backoff 2 * 2**1
        method, url, kw = t.session.calls[0]
        self.assertEqual((method, url, kw['timeout'], kw['allow_redirects']),
                         ('GET', 'https://app.atera.com/api/v3/contacts', 30, False))

    def test_gives_up_after_bounded_attempts_without_leaking_the_key(self):
        import requests
        t, sleeps = self.transport([_Resp(429)] * 4)
        with self.assertRaises(SourceUnavailable) as ctx:
            t.get_json('/api/v3/tickets')
        self.assertEqual(ctx.exception.kind, 'rate_limited')
        self.assertEqual(len(sleeps), 3)
        t, _ = self.transport([requests.ConnectionError(f'boom {ATERA_KEY}')] * 4)
        with self.assertRaises(SourceUnavailable) as ctx:
            t.get_json('/api/v3/tickets')
        self.assertNotIn(ATERA_KEY, str(ctx.exception))
        t, _ = self.transport([_Resp(401)])
        with self.assertRaises(SourceUnavailable) as ctx:
            t.get_json('/api/v3/tickets')
        self.assertEqual(ctx.exception.kind, 'permission')

    def test_graphql_errors_are_raised(self):
        t, _ = self.transport([_Resp(200, {'errors': [{'message': 'Unauthorized access'}]}),
                               _Resp(200, {'errors': [{'message': 'Cannot query field "x"'}]}),
                               _Resp(200, {'data': {'getClient': {'accountId': '1'}}})])
        with self.assertRaises(SourceUnavailable) as ctx:
            t.post_json('/msp', {'query': 'q'})
        self.assertEqual(ctx.exception.kind, 'permission')
        with self.assertRaises(SourceUnavailable) as ctx:
            t.post_json('/msp', {'query': 'q'})
        self.assertEqual(ctx.exception.kind, 'api_gap')
        self.assertEqual(t.post_json('/msp', {'query': 'q'})['data']['getClient']['accountId'], '1')
        self.assertEqual(t.session.calls[0][2]['json'], {'query': 'q'})

    def test_stagers_send_the_documented_auth_headers(self):
        from imports.migration.atera import AteraStager
        from imports.migration.superops import SuperOpsStager
        user = User.objects.create_user('u', 'u@example.com', 'pw')
        org = Organization.objects.create(name='X', slug='x')
        a = ImportJob.objects.create(source_type='atera', source_url='https://app.atera.com',
                                     source_api_key=ATERA_KEY, target_organization=org, started_by=user)
        s = ImportJob.objects.create(source_type='superops', source_url='https://euapi.superops.ai',
                                     source_api_key=SUPEROPS_KEY, target_organization=org, started_by=user,
                                     field_mappings={'customer_subdomain': 'harbormsp'})
        pa = MigrationPlan.objects.create(import_job=a, source_account='a', source_organization_id='1')
        ps = MigrationPlan.objects.create(import_job=s, source_account='s', source_organization_id='1')
        ta, ts = AteraStager(pa).transport, SuperOpsStager(ps).transport
        self.assertEqual(ta.headers['X-API-KEY'], ATERA_KEY)
        self.assertEqual((ts.base_url, ts.headers['Authorization'], ts.headers['CustomerSubDomain']),
                         ('https://euapi.superops.ai', f'Bearer {SUPEROPS_KEY}', 'harbormsp'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class APISourceViewTests(APISourceBase):

    def test_create_atera_and_superops_rehearsals(self):
        c = Client()
        c.force_login(self.user)
        resp = c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'atera', 'source_api_key': ATERA_KEY, 'source_organization_id': '501',
            'target_organization': self.org.pk})
        plan = MigrationPlan.objects.get(import_job__source_type='atera')
        self.assertRedirects(resp, reverse('imports:rehearsal_detail', args=[plan.pk]), fetch_redirect_response=False)
        self.assertEqual((plan.import_job.source_url, plan.source_account), ('https://app.atera.com', 'app.atera.com'))
        # SuperOps needs the account subdomain.
        resp = c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'superops', 'source_api_key': SUPEROPS_KEY, 'source_organization_id': '8001',
            'target_organization': self.other.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(MigrationPlan.objects.filter(import_job__source_type='superops').exists())
        c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'superops', 'source_api_key': SUPEROPS_KEY, 'source_organization_id': '8001',
            'customer_subdomain': 'HarborMSP', 'target_organization': self.other.pk})
        plan = MigrationPlan.objects.get(import_job__source_type='superops')
        self.assertEqual((plan.import_job.field_mappings, plan.source_account),
                         ({'customer_subdomain': 'harbormsp'}, 'harbormsp'))
        detail = c.get(reverse('imports:rehearsal_detail', args=[plan.pk]))
        self.assertNotContains(detail, SUPEROPS_KEY)
        # IT Glue / Hudu still need their URL.
        resp = c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'hudu', 'source_api_key': 'k', 'source_organization_id': '1',
            'target_organization': self.org.pk})
        self.assertEqual(resp.status_code, 200)

    def test_staff_cannot_create_api_rehearsals(self):
        from accounts.models import UserProfile
        staff = User.objects.create_user('tech', 't@example.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=staff)
        profile.user_type = 'staff'
        profile.save()
        c = Client()
        c.force_login(staff)
        resp = c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'atera', 'source_api_key': ATERA_KEY, 'source_organization_id': '501',
            'target_organization': self.org.pk})
        self.assertNotEqual(resp.status_code, 200)
        self.assertFalse(MigrationPlan.objects.exists())

    def test_mapping_page_for_api_source(self):
        plan = self.stage(self.make_plan('atera', '501'), FakeTransport(atera_routes()))
        c = Client()
        c.force_login(self.user)
        page = c.get(reverse('imports:rehearsal_mapping', args=[plan.pk]))
        self.assertContains(page, 'Ticket status')
        self.assertContains(page, 'Open')
        with mock.patch('imports.migration.tasks.enqueue', return_value=True):
            c.post(reverse('imports:rehearsal_type_override', args=[plan.pk]), {
                'group': 'atera_ticket_status', 'name': 'Open', 'kind': 'new', 'next': 'mapping'})
        plan.refresh_from_db()
        self.assertEqual(plan.type_overrides['atera_ticket_status']['Open'], 'new')
