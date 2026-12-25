"""95.3: ConnectWise PSA, Autotask, HaloPSA and Syncro as plan-based migration
sources, and 95.9 whole-MSP runs.

All payloads are SYNTHETIC (``psa_vendor_fixtures``), shaped after each
vendor's published API documentation. No test talks to a real account and
none of this proves a source against one: the roadmap marks every source
"built from vendor docs, sandbox run pending".
"""
from __future__ import annotations

import io
import shutil
import tempfile
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from assets.models import Asset, Contact
from core.models import Organization
from core.models.webhooks import DeliveryOutbox, WebhookOutbox
from imports.migration.applier import apply_plan
from imports.migration.planner import build_plan, freeze, set_type_override
from imports.migration.sources import stager_for
from imports.migration.transport import SourceUnavailable
from imports.migration.undo import rollback_plan
from imports.migration.verification import verify
from imports.models import ImportJob, MigrationPlan
from imports.psa_vendor_fixtures import (
    AT_BASE,
    at_routes,
    cw_routes,
    halo_routes,
    syncro_routes,
)
from imports.tests_psa_api_sources import _Resp, _Session
from imports.tests_rehearsal import FakeTransport
from locations.models import Location
from psa.models import (
    BillingQueueDecision,
    Contract,
    Invoice,
    PrepaidLedgerAccount,
    Ticket,
    TicketComment,
    TicketTimeEntry,
)

User = get_user_model()

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SECRET = 'VENDOR-SECRET-synthetic-do-not-leak'

# system: (source url, api key as entered, non-secret settings, routes factory)
SOURCES = {
    'connectwise': ('https://api-na.myconnectwise.net/v4_6_release/apis/3.0', f'acme+pub:{SECRET}',
                    {'client_id': 'client-guid-1'}, cw_routes),
    'autotask': (AT_BASE, f'api.user@msp.test:{SECRET}', {'integration_code': 'CODE123'}, at_routes),
    'halo': ('https://bluebird.halopsa.com', f'halo-client-id:{SECRET}', {}, halo_routes),
    'syncro': ('https://bluebird.syncromsp.com/api/v1', SECRET, {}, syncro_routes),
}
# (locations, contacts, assets, contracts, tickets, comments, time entries) for company 501.
EXPECT = {'connectwise': (2, 1, 1, 2, 2, 2, 1), 'autotask': (2, 2, 1, 2, 2, 2, 1),
          'halo': (2, 1, 1, 2, 2, 2, 1), 'syncro': (1, 1, 1, 2, 2, 2, 1)}
FOREIGN_TICKET = '9100'


class VendorBase(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp(prefix='psa-vendor-media-')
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

    def make_plan(self, system, source_org='501', org=None):
        url, key, settings, _ = SOURCES[system]
        job = ImportJob.objects.create(source_type=system, source_url=url, source_api_key=key,
                                       target_organization=org or self.org, field_mappings=dict(settings),
                                       started_by=self.user, dry_run=True)
        return MigrationPlan.objects.create(import_job=job, source_account=f'{system}.test',
                                            source_organization_id=source_org)

    def stage(self, system, routes=None, plan=None, **kw):
        plan = plan or self.make_plan(system)
        transport = FakeTransport(routes or SOURCES[system][3](**kw))
        stager_for(plan, transport).stage()
        build_plan(plan)
        plan.refresh_from_db()
        return plan, transport

    def counts(self, org):
        return (Location.objects.filter(organization=org).count(), Contact.objects.filter(organization=org).count(),
                Asset.objects.filter(organization=org).count(),
                Contract.objects.filter(client_org=org).count(), Ticket.objects.filter(organization=org).count(),
                TicketComment.objects.filter(ticket__organization=org).count(),
                TicketTimeEntry.objects.filter(ticket__organization=org).count())

    def item(self, plan, source_type, source_id):
        return plan.items.get(source_type=source_type, source_id=str(source_id))


class VendorSourceTests(VendorBase):
    """The same guarantees for every source (one subTest per vendor)."""

    def each(self):
        for system in SOURCES:
            with self.subTest(system=system):
                yield system

    def test_dry_run_stages_one_customer_and_writes_nothing(self):
        for system in self.each():
            before = self.counts(self.org)
            plan, _ = self.stage(system)
            self.assertEqual(self.counts(self.org), before)
            self.assertEqual(plan.status, 'planned')
            staged = set(plan.staged.values_list('source_type', 'source_id'))
            self.assertFalse([s for s in staged if s[0] == 'ticket' and s[1] == FOREIGN_TICKET], staged)
            for stype, sid in staged:
                self.assertNotIn(sid, ('99', '302', '49', '8', '72', '9100'), (stype, sid))
            types = {s[0] for s in staged}
            self.assertTrue({'ticket', 'ticket_comment', 'ticket_time', 'contract', 'contact'} <= types, types)
            self.assertEqual(plan.unavailable, [])
            self.assertTrue(all(c == 'create' for c in plan.items.values_list('category', flat=True)))
            job = ImportJob.objects.get(pk=plan.import_job_id)
            self.assertTrue(job.dry_run)

    def test_apply_maps_records_and_rollback_removes_only_the_batch(self):
        for system in self.each():
            org = Organization.objects.create(name=f'Target {system}', slug=f'target-{system}')
            Contact.objects.create(organization=self.other, first_name='Jane', last_name='Doe',
                                   email='jane@bluebird.test')
            plan, _ = self.stage(system, plan=self.make_plan(system, org=org))
            freeze(plan, self.user)
            counts = apply_plan(plan, self.user)
            self.assertEqual(counts['failed'], 0, counts)
            self.assertEqual(self.counts(org), EXPECT[system])
            ticket = Ticket.objects.get(organization=org, custom_fields__source_id='9001')
            self.assertEqual((ticket.status.slug, ticket.priority.code, ticket.source), ('in-progress', 'P2', 'import'))
            self.assertEqual(ticket.custom_fields['imported_from'], system)
            self.assertIn(Ticket.objects.get(organization=org, custom_fields__source_id='9002').status.slug,
                          ('closed', 'resolved'))
            self.assertTrue(TicketComment.objects.filter(ticket=ticket, is_internal=True,
                                                         body__icontains='spooler').exists())
            self.assertTrue(TicketComment.objects.filter(ticket=ticket, is_internal=False).exists())
            self.assertEqual(TicketTimeEntry.objects.get(ticket__organization=org).duration_minutes, 45)
            self.assertEqual(Contract.objects.filter(client_org=org).exclude(status='active').count(), 2)
            self.assertEqual(verify(plan)['not_imported'], [])
            report = rollback_plan(plan, self.user)
            self.assertTrue(report['complete'], report['kept'])
            self.assertEqual(self.counts(org), (0,) * 7)
            self.assertEqual(Contact.objects.filter(organization=self.other).count(), 1)
            Contact.objects.filter(organization=self.other).delete()

    def test_imported_history_has_no_side_effects(self):
        """Billing, notifications, workflow rules, SLA clocks and accounting never run for imported history."""
        for system in self.each():
            org = Organization.objects.create(name=f'Quiet {system}', slug=f'quiet-{system}')
            plan, _ = self.stage(system, plan=self.make_plan(system, org=org))
            freeze(plan, self.user)
            outbox = (WebhookOutbox.objects.count(), DeliveryOutbox.objects.count())
            with mock.patch('psa.workflow_engine.fire') as fire, \
                    mock.patch('requests.Session.request', side_effect=AssertionError('network used')), \
                    mock.patch('django.core.mail.EmailMessage.send', side_effect=AssertionError('mail sent')):
                counts = apply_plan(plan, self.user)
            self.assertEqual(counts['failed'], 0, counts)
            fire.assert_not_called()
            self.assertEqual(mail.outbox, [])
            self.assertEqual((WebhookOutbox.objects.count(), DeliveryOutbox.objects.count()), outbox)
            self.assertEqual(Invoice.objects.filter(client_org=org).count(), 0)
            self.assertEqual(PrepaidLedgerAccount.objects.filter(contract__client_org=org).count(), 0)
            for t in Ticket.objects.filter(organization=org):
                self.assertFalse(t.sla_breached_response or t.sla_breached_resolution, t.pk)
                self.assertIsNone(t.resolution_due_at)
            for c in Contract.objects.filter(client_org=org):
                self.assertNotEqual(c.status, 'active')
                self.assertEqual(c.billing_frequency, 'none')
            # Billable source time is excluded from billing so it is never invoiced twice.
            states = set(BillingQueueDecision.objects.filter(client_org=org).values_list('state', flat=True))
            self.assertEqual(states, {'excluded'})

    def test_rerun_is_idempotent_and_source_change_is_an_update(self):
        for system in self.each():
            org = Organization.objects.create(name=f'Again {system}', slug=f'again-{system}')
            plan, _ = self.stage(system, plan=self.make_plan(system, org=org))
            freeze(plan, self.user)
            apply_plan(plan, self.user)
            before = self.counts(org)
            again, _ = self.stage(system, plan=self.make_plan(system, org=org))
            cats = set(again.items.values_list('category', flat=True))
            self.assertEqual(cats, {'unchanged'}, cats)
            freeze(again, self.user)
            self.assertEqual(apply_plan(again, self.user)['failed'], 0)
            self.assertEqual(self.counts(org), before)
            changed, _ = self.stage(system, plan=self.make_plan(system, org=org), subject='Printer offline (front)')
            self.assertEqual(self.item(changed, 'ticket', '9001').category, 'update')

    def test_resume_after_a_failed_record(self):
        from imports.migration.targets import TicketCommentSpec
        real = TicketCommentSpec.save_new
        for system in self.each():
            org = Organization.objects.create(name=f'Resume {system}', slug=f'resume-{system}')
            plan, _ = self.stage(system, plan=self.make_plan(system, org=org))
            freeze(plan, self.user)
            calls = {'n': 0}

            def flaky(spec, obj, staged, user, calls=calls):
                calls['n'] += 1
                if calls['n'] == 1:
                    raise RuntimeError('simulated write failure')
                return real(spec, obj, staged, user)
            with mock.patch.object(TicketCommentSpec, 'save_new', flaky):
                counts = apply_plan(plan, self.user)
            self.assertEqual(counts['failed'], 1)
            plan.refresh_from_db()
            self.assertEqual(plan.status, 'partially_applied')
            self.assertEqual(apply_plan(plan, self.user)['failed'], 0)  # resume writes only what is missing
            self.assertEqual(self.counts(org), EXPECT[system])

    def test_unreadable_endpoint_is_listed_and_the_rest_imports(self):
        routes = {'connectwise': ('/service/tickets', 'ticket'), 'autotask': ('/Tickets/query', 'ticket'),
                  'halo': ('/api/Tickets', 'ticket'), 'syncro': ('/tickets', 'ticket')}
        for system, (path, stype) in routes.items():
            with self.subTest(system=system):
                r = SOURCES[system][3]()
                r[path] = SourceUnavailable('permission', 'HTTP 403', status=403)
                plan, _ = self.stage(system, routes=r)
                self.assertIn({'source_type': stype, 'kind': 'permission', 'reason': 'HTTP 403'}, plan.unavailable)
                self.assertFalse(plan.staged.filter(source_type='ticket').exists())
                self.assertTrue(plan.staged.filter(source_type='contact').exists())

    def test_value_mapping_changes_the_plan_and_groups_are_per_source(self):
        from imports.migration.mapping import mapping_rows
        from imports.migration.planner import PlanError
        for system in self.each():
            plan, _ = self.stage(system)
            groups = {r['group'] for r in mapping_rows(plan)}
            self.assertEqual(groups, {f'{system}_ticket_status', f'{system}_ticket_priority',
                                      f'{system}_ticket_type', f'{system}_queue'})
            set_type_override(plan, f'{system}_ticket_status', 'In Progress', 'waiting-on-client')
            build_plan(plan)
            from imports.migration.planner import canonical
            self.assertEqual(canonical(plan, self.item(plan, 'ticket', '9001').staged).fields['_status'],
                             'waiting-on-client')
            with self.assertRaises(PlanError):
                set_type_override(plan, 'atera_ticket_status', 'Open', 'closed')

    def test_contracts_are_records_never_active_or_billing(self):
        for system in self.each():
            plan, _ = self.stage(system)
            for item in plan.items.filter(target_kind='contract'):
                self.assertNotEqual(item.proposed['status'], 'active', system)
                self.assertTrue(item.proposed['start_date'])
            statuses = sorted(i.proposed['status'] for i in plan.items.filter(target_kind='contract'))
            self.assertEqual(statuses, {'connectwise': ['cancelled', 'draft'], 'syncro': ['cancelled', 'draft'],
                                        'autotask': ['draft', 'expired'], 'halo': ['draft', 'expired']}[system])

    def test_credentials_are_encrypted_and_never_staged_or_shown(self):
        for system in self.each():
            plan, _ = self.stage(system)
            with connection.cursor() as cur:
                cur.execute('SELECT source_api_key FROM import_jobs WHERE id = %s', [plan.import_job_id])
                stored = cur.fetchone()[0]
            self.assertNotIn(SECRET, stored)
            self.assertEqual(plan.import_job.source_api_key, SOURCES[system][1])
            for rec in plan.staged.all():
                self.assertNotIn(SECRET, str(rec.raw))
            for item in plan.items.all():
                self.assertNotIn(SECRET, str(item.proposed))


class VendorInvoiceHistoryTests(VendorBase):
    """95.8 (owner decision 2026-12-24): invoices from every 95.3 source arrive as
    read-only history - never sent, reminded, pushed to accounting or counted."""

    PAID = (('1301', '312.50', '312.50'), ('1302', '1250.00', '0.00'))

    def each(self):
        for system in SOURCES:
            with self.subTest(system=system):
                yield system

    def apply(self, system, org, routes=None):
        plan, _ = self.stage(system, routes=routes, plan=self.make_plan(system, org=org))
        freeze(plan, self.user)
        return plan, apply_plan(plan, self.user)

    def test_invoices_arrive_as_quiet_read_only_history(self):
        from decimal import Decimal

        from integrations.models import AccountingSyncJob
        for system in self.each():
            org = Organization.objects.create(name=f'History {system}', slug=f'history-{system}')
            jobs = AccountingSyncJob.objects.count()
            with mock.patch('psa.workflow_engine.fire') as fire, \
                    mock.patch('requests.Session.request', side_effect=AssertionError('network used')), \
                    mock.patch('django.core.mail.EmailMessage.send', side_effect=AssertionError('mail sent')):
                plan, counts = self.apply(system, org)
            self.assertEqual(counts['failed'], 0, counts)
            fire.assert_not_called()
            self.assertEqual(AccountingSyncJob.objects.count(), jobs)
            self.assertFalse(Invoice.objects.filter(client_org=org).exists())  # billing never sees them
            history = {i.import_source_id: i for i in Invoice.history.filter(client_org=org)}
            self.assertEqual(set(history), {'1301', '1302'})                 # foreign 1399 never staged
            for sid, total, paid in self.PAID:
                inv = history[sid]
                self.assertEqual((inv.status, inv.origin, inv.import_source), ('imported', 'imported', system))
                self.assertEqual((inv.total, inv.amount_paid), (Decimal(total), Decimal(paid)), sid)
                self.assertTrue(inv.invoice_number.startswith('IMP-'))
                self.assertTrue(inv.import_source_number.endswith(sid[-1]), inv.import_source_number)
                self.assertIsNone(inv.sent_at)
                self.assertEqual(inv.accounting_external_id, '')
            self.assertEqual(verify(plan)['not_imported'], [])

    def test_replay_creates_no_duplicates_and_a_source_change_updates_quietly(self):
        from decimal import Decimal
        for system in self.each():
            org = Organization.objects.create(name=f'Replay {system}', slug=f'replay-{system}')
            self.apply(system, org)
            again, counts = self.apply(system, org)
            self.assertEqual(set(again.items.filter(target_kind='invoice').values_list('category', flat=True)),
                             {'unchanged'})
            self.assertEqual(Invoice.history.filter(client_org=org).count(), 2)
        routes = syncro_routes()
        listed = routes['/invoices']

        def paid_now(params):
            data = listed(params)
            for row in data['invoices']:
                if row['id'] == 1302:
                    row.update(is_paid=True, balance_due='0.0')
            return data
        routes['/invoices'] = paid_now
        org = Organization.objects.get(slug='replay-syncro')
        changed, counts = self.apply('syncro', org, routes=routes)
        item = self.item(changed, 'invoice', '1302')
        self.assertEqual(item.category, 'update')
        self.assertEqual(counts['failed'], 0, counts)
        inv = Invoice.history.get(client_org=org, import_source_id='1302')
        self.assertEqual((inv.amount_paid, inv.import_source_status, inv.status), (Decimal('1250.00'), 'Paid', 'imported'))
        self.assertEqual(Invoice.history.filter(client_org=org).count(), 2)

    def test_rollback_removes_the_history_and_isolation_holds(self):
        for system in self.each():
            org = Organization.objects.create(name=f'Undo {system}', slug=f'undo-{system}')
            plan, _ = self.apply(system, org)
            self.assertEqual(Invoice.history.filter(client_org=org).count(), 2)
            self.assertFalse(Invoice.history.filter(client_org=self.other).exists())
            report = rollback_plan(plan, self.user)
            self.assertTrue(report['complete'], report['kept'])
            self.assertFalse(Invoice.all_objects.filter(client_org=org).exists())

    def test_imported_history_cannot_be_edited_after_the_import(self):
        from psa.billing.imported import ImportedInvoiceError
        org = Organization.objects.create(name='Locked', slug='locked-history')
        self.apply('connectwise', org)
        inv = Invoice.history.get(client_org=org, import_source_id='1302')
        inv.status = 'void'
        with self.assertRaises(ImportedInvoiceError):
            inv.save()
        with self.assertRaises(ImportedInvoiceError):
            inv.create_credit_memo(reason='x')


class VendorTransportTests(VendorBase):

    def test_documented_auth_headers_and_read_only_calls(self):
        import base64

        from imports.migration.autotask import AutotaskStager
        from imports.migration.connectwise import ConnectWiseStager
        from imports.migration.halo import HaloStager
        from imports.migration.syncro import SyncroStager
        cw = ConnectWiseStager(self.make_plan('connectwise')).transport
        self.assertEqual(cw.headers['clientId'], 'client-guid-1')
        self.assertEqual(base64.b64decode(cw.headers['Authorization'].split()[1]).decode(), f'acme+pub:{SECRET}')
        at = AutotaskStager(self.make_plan('autotask')).transport
        self.assertEqual((at.headers['ApiIntegrationCode'], at.headers['UserName'], at.headers['Secret']),
                         ('CODE123', 'api.user@msp.test', SECRET))
        self.assertEqual(SyncroStager(self.make_plan('syncro')).transport.headers['Authorization'], SECRET)
        halo = HaloStager(self.make_plan('halo')).transport
        self.assertNotIn('Authorization', halo.headers)  # only after the token request

    def test_halo_token_request_uses_read_scopes_and_never_leaks_the_secret(self):
        from imports.migration.halo import SCOPES, HaloTransport
        t = HaloTransport('https://bluebird.halopsa.com', {}, sleep=lambda s: None)
        t.session = _Session([_Resp(200, {'access_token': 'tok-1'})])
        t.authenticate('halo-client-id', SECRET)
        method, url, kw = t.session.calls[0]
        self.assertEqual((method, url), ('POST', 'https://bluebird.halopsa.com/auth/token'))
        self.assertEqual(kw['data']['grant_type'], 'client_credentials')
        self.assertTrue(all(s.startswith('read:') for s in kw['data']['scope'].split()))
        self.assertEqual(kw['data']['scope'], SCOPES)
        self.assertEqual(t.headers['Authorization'], 'Bearer tok-1')
        t = HaloTransport('https://bluebird.halopsa.com', {}, sleep=lambda s: None)
        t.session = _Session([_Resp(401)])
        with self.assertRaises(SourceUnavailable) as ctx:
            t.authenticate('halo-client-id', SECRET)
        self.assertNotIn(SECRET, str(ctx.exception))
        # The stager logs in before reading, with the stored id and secret.
        plan = self.make_plan('halo')
        fake = FakeTransport(halo_routes())
        fake.authenticate = mock.Mock()
        stager_for(plan, fake).stage()
        fake.authenticate.assert_called_once_with('halo-client-id', SECRET)

    def test_every_source_only_reads(self):
        for system, (_, _, _, routes) in SOURCES.items():
            with self.subTest(system=system):
                plan = self.make_plan(system)
                transport = FakeTransport(routes())
                transport.post_json = mock.Mock(side_effect=AssertionError('write call'))
                stager_for(plan, transport).stage()
                self.assertTrue(all(c[0] == 'json' for c in transport.calls))
                transport.post_json.assert_not_called()

    def test_paging_parameters_follow_each_vendors_documentation(self):
        from imports.migration import connectwise, halo
        with mock.patch.object(connectwise, 'PAGE_SIZE', 1):
            plan, transport = self.stage('connectwise')
        pages = [c[2]['page'] for c in transport.calls if c[1] == '/company/contacts']
        self.assertEqual(pages, [1, 2])  # a full page asks for the next one
        self.assertTrue(all(c[2]['pageSize'] == 1 for c in transport.calls if c[1] == '/company/contacts'))
        with mock.patch.object(halo, 'PAGE_SIZE', 1):
            plan, transport = self.stage('halo')
        calls = [c[2] for c in transport.calls if c[1] == '/api/Users']
        self.assertEqual([(c['pageinate'], c['page_size'], c['page_no']) for c in calls],
                         [('true', 1, 1), ('true', 1, 2)])
        self.assertTrue(plan.staged.filter(source_type='contact', source_id='11').exists())
        plan, transport = self.stage('syncro')
        self.assertTrue(all(c[2]['customer_id'] == '501' for c in transport.calls if c[1] == '/contacts'))

    def test_autotask_follows_next_page_only_on_its_own_host(self):
        plan, transport = self.stage('autotask')
        # Contacts came in two pages through nextPageUrl.
        self.assertEqual({r.source_id for r in plan.staged.filter(source_type='contact')}, {'11', '12'})
        calls = [c for c in transport.calls if c[1] == '/Contacts/query']
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][2]['page'], '2')
        from imports.migration.autotask import AutotaskStager
        stager = AutotaskStager(self.make_plan('autotask'), FakeTransport({}))
        self.assertIsNone(stager.next_call('https://evil.example/ATServicesRest/V1.0/Contacts/query?page=2'))
        self.assertIsNone(stager.next_call(''))

    def test_autotask_picklists_resolve_labels_and_time_uses_resources(self):
        plan, _ = self.stage('autotask')
        raw = plan.staged.get(source_type='ticket', source_id='9001').raw
        self.assertEqual(raw['_values'], {'status': 'In Progress', 'priority': 'High', 'category': 'Incident',
                                          'closed': False})
        self.assertEqual(plan.staged.get(source_type='ticket_time').raw['_tech']['email'], 'tech@msp.test')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorViewTests(VendorBase):

    def test_create_rehearsals_with_each_sources_settings(self):
        c = Client()
        c.force_login(self.user)
        post = lambda **kw: c.post(reverse('imports:rehearsal_create'), dict({
            'source_api_key': SECRET, 'source_organization_id': '501', 'target_organization': self.org.pk}, **kw))
        self.assertEqual(post(source_type='connectwise').status_code, 200)  # clientId missing
        self.assertEqual(post(source_type='autotask', integration_code='C').status_code, 200)  # URL missing
        post(source_type='connectwise', client_id='guid-1')
        post(source_type='autotask', integration_code='CODE1', source_url=AT_BASE)
        post(source_type='halo', source_url='https://bluebird.halopsa.com')
        post(source_type='syncro', source_url='https://bluebird.syncromsp.com/api/v1')
        jobs = {j.source_type: j for j in ImportJob.objects.all()}
        self.assertEqual(set(jobs), {'connectwise', 'autotask', 'halo', 'syncro'})
        self.assertEqual(jobs['connectwise'].source_url, 'https://api-na.myconnectwise.net/v4_6_release/apis/3.0')
        self.assertEqual(jobs['connectwise'].field_mappings, {'client_id': 'guid-1'})
        self.assertEqual(jobs['autotask'].field_mappings, {'integration_code': 'CODE1'})
        plan = MigrationPlan.objects.get(import_job=jobs['halo'])
        self.assertNotContains(c.get(reverse('imports:rehearsal_detail', args=[plan.pk])), SECRET)

    def test_staff_cannot_create(self):
        from accounts.models import UserProfile
        staff = User.objects.create_user('tech', 't@example.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=staff)
        profile.user_type = 'staff'
        profile.save()
        c = Client()
        c.force_login(staff)
        resp = c.post(reverse('imports:rehearsal_create'), {
            'source_type': 'syncro', 'source_api_key': SECRET, 'source_organization_id': '501',
            'source_url': 'https://x.syncromsp.com/api/v1', 'target_organization': self.org.pk})
        self.assertNotEqual(resp.status_code, 200)
        self.assertFalse(MigrationPlan.objects.exists())
        self.assertNotEqual(c.get(reverse('imports:run_list')).status_code, 200)
