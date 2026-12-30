"""Who sees what of a ticket, surface by surface (docs/security/trust/CUSTOMER_VISIBILITY.md).

Two unrelated customers, each with a ticket full of technician working data;
a customer administrator and a co-managed IT user of the first, a customer
administrator of the second, and a delegated technician limited to the second.
Every check has a control: a reader who is meant to see the data gets it.
"""
import json
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend as LocmemBackend
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api_mobile.models import MobileAuthToken
from assets.models import Asset
from core.models import Organization, SystemSetting
from integrations.models import RMMConnection, RMMDevice
from portal.comanaged import ROLE_SEED_KEY
from portal.models import CoManagedAccess
from psa.models import (
    ClientPSASettings, Contract, Queue, Ticket, TicketAttachment, TicketComment, TicketExpense, TicketPriority,
    TicketStatus, TicketTimeEntry, TicketType, TicketWatcher,
)
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed

MOBILE = '/api/mobile/v1/'
NO_THROTTLE = dict(settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[])
# One marker per class of technician working data.
PRIVATE = {
    'internal note': 'INTERNAL-NOTE-MARK', 'time note': 'TIME-NOTE-MARK', 'expense': 'EXPENSE-MARK',
    'internal file': 'internal-file-mark', 'file on an internal note': 'note-file-mark',
    'AI summary': 'AI-NOTE-MARK', 'RMM device': 'RMM-DEVICE-MARK', 'agreement': 'AGREEMENT-MARK',
}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REST_FRAMEWORK=NO_THROTTLE)
class _Matrix(TestCase):
    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.alder, cls.birch = (Organization.objects.create(name=n, slug=n.lower(), organization_type='co_managed')
                                for n in ('Aldermark', 'Birchmark'))
        cls.tech = _make_msp_tech(User.objects.create_user('vm-tech', 'tech@msp.test', 'pw'))
        cls.a, cls.b = cls._world(cls.alder), cls._world(cls.birch)
        cls.owner_a, cls.owner_b = cls._customer('vm-owner-a', cls.alder), cls._customer('vm-owner-b', cls.birch)
        cls.it_a = cls._customer('vm-it-a', cls.alder, Role.READONLY)
        cls.it_a.memberships.get().additional_roles.add(
            RoleTemplate.objects.get(seed_key=ROLE_SEED_KEY, organization__isnull=True))
        CoManagedAccess.objects.create(organization=cls.alder, enabled=True, allow_asset_edit=True)
        role = RoleTemplate.objects.create(name='Delegated', is_system_template=False, tickets_view=True,
                                           tickets_view_all=True, tickets_view_internal=True, tickets_edit=True,
                                           assets_view=True, assets_create=True)
        cls.delegate = _make_msp_tech(User.objects.create_user('vm-delegate', 'd@msp.test', 'pw'), global_role=role)
        cls.delegate.profile.client_scope = 'selected'
        cls.delegate.profile.save()
        cls.delegate.profile.scope_organizations.set([cls.birch])
        cls.member_tech = _make_msp_tech(User.objects.create_user('vm-member', 'm@msp.test', 'pw'),
                                         explicit_role=False)
        Membership.objects.create(user=cls.member_tech, organization=cls.birch, role=Role.OWNER,
                                  role_template=role, is_active=True)

    @classmethod
    def _customer(cls, name, org, role=Role.OWNER):
        user = User.objects.create_user(name, f'{name}@customer.test', 'pw')
        Membership.objects.create(user=user, organization=org, role=role, is_active=True)
        return user

    @classmethod
    def _world(cls, org):
        """The customer's shared ticket with one of everything, and an unshared one."""
        ClientPSASettings.objects.update_or_create(organization=org,
                                                   defaults={'enabled': True, 'portal_enabled': True})
        asset = Asset.objects.create(organization=org, name=f'{org.name}-pc')
        base = dict(organization=org, queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.first(), status=TicketStatus.objects.get(slug='new'),
                    requester_email=f'vm-owner-{org.slug[0]}@customer.test')
        ticket = Ticket.objects.create(subject=f'{org.name} shared', client_can_view=True, visibility='client',
                                       related_asset=asset, assigned_to=cls.tech, **base)
        hidden = Ticket.objects.create(subject=f'{org.name} unshared', client_can_view=False, **base)
        TicketComment.objects.create(ticket=ticket, author=cls.tech, body='PUBLIC-REPLY-MARK')
        note = TicketComment.objects.create(ticket=ticket, author=cls.tech, is_internal=True,
                                            body=PRIVATE['internal note'])
        now = timezone.now()
        TicketTimeEntry.objects.create(ticket=ticket, user=cls.tech, started_at=now - timedelta(minutes=47),
                                       ended_at=now, duration_minutes=47, notes=PRIVATE['time note'])
        expense = TicketExpense.objects.create(
            ticket=ticket, user=cls.tech, amount=Decimal('42.00'), description=PRIVATE['expense'],
            incurred_on=now.date(), receipt_file=SimpleUploadedFile('receipt.txt', b'x'))
        files = {key: TicketAttachment.objects.create(ticket=ticket, filename=f'{name}.txt',
                                                      file=SimpleUploadedFile(f'{name}.txt', b'x'), **kw)
                 for key, name, kw in (('public', 'public-file-mark', {}),
                                       ('internal', PRIVATE['internal file'], {'is_internal': True}),
                                       ('note', PRIVATE['file on an internal note'], {'comment': note}))}
        from psa_ai.models import AISuggestion, CustomerSentiment
        AISuggestion.objects.create(organization=org, native_ticket=ticket, kind='triage', model_name='m',
                                    suggested_body=PRIVATE['AI summary'])
        CustomerSentiment.objects.create(organization=org, ticket=ticket, message_key=f't:{ticket.pk}',
                                         message_at=now, status='succeeded', label='angry', score=5,
                                         reason=PRIVATE['AI summary'])
        conn = RMMConnection.objects.create(organization=org, name=f'{org.name} rmm',
                                            provider_type='tactical_rmm', base_url='https://rmm.invalid')
        device = RMMDevice.objects.create(organization=org, connection=conn, external_id=f'x-{org.pk}',
                                          device_name=PRIVATE['RMM device'], linked_asset=asset)
        Contract.objects.create(organization=org, client_org=org, name=PRIVATE['agreement'],
                                contract_type='block_hours', status='active', total_hours=Decimal('10'),
                                start_date=now.date() - timedelta(days=5))
        from types import SimpleNamespace
        return SimpleNamespace(org=org, ticket=ticket, hidden=hidden, files=files, expense=expense,
                               asset=asset, device=device)

    def web(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        s.save()
        return c

    def api(self, user, path, method='get', data=None):
        raw, _row = MobileAuthToken.issue(user, device_label='t')
        body = {} if data is None else {'data': json.dumps(data), 'content_type': 'application/json'}
        return getattr(Client(), method)(MOBILE + path, HTTP_AUTHORIZATION=f'Token {raw}', **body)

    def assertNothingPrivate(self, text, where):
        for kind, marker in PRIVATE.items():
            self.assertNotIn(marker, text, f'{kind} in {where}')


class PortalTests(_Matrix):
    def test_customer_and_comanaged_user_get_the_public_conversation(self):
        for user in (self.owner_a, self.it_a):
            for path in ('/portal/', '/portal/', f'/portal/t/{self.a.ticket.ticket_number}/'):
                with self.subTest(user=user.username, path=path):
                    r = self.web(user, self.alder).get(path)
                    self.assertEqual(r.status_code, 200)
                    text = r.content.decode()
                    self.assertNothingPrivate(text, path)
                    self.assertNotIn('unshared', text)
                    self.assertNotIn('Birchmark', text)
        self.assertIn('PUBLIC-REPLY-MARK', text)
        self.assertIn('public-file-mark', text)

    def test_other_customer_and_unshared_tickets_are_not_found(self):
        for user in (self.owner_a, self.it_a):
            for ticket in (self.b.ticket, self.a.hidden):
                r = self.web(user, self.alder).get(f'/portal/t/{ticket.ticket_number}/')
                self.assertEqual(r.status_code, 404, (user.username, ticket.subject))

    def test_comanaged_asset_page_has_no_rmm_details(self):
        r = self.web(self.it_a, self.alder).get(reverse('portal:comanaged_asset_detail', args=[self.a.asset.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Aldermark-pc', r.content.decode())
        self.assertNothingPrivate(r.content.decode(), 'co-managed asset')


class StoredFileTests(_Matrix):
    def test_ticket_files_and_receipts(self):
        for user in (self.owner_a, self.it_a):
            c = self.web(user, self.alder)
            self.assertEqual(c.get(self.a.files['public'].file.url).status_code, 200, user.username)
            refused = [self.a.files['internal'].file, self.a.files['note'].file, self.a.expense.receipt_file,
                       self.b.files['public'].file, self.b.files['internal'].file, self.b.expense.receipt_file]
            for f in refused:
                self.assertIn(c.get(f.url).status_code, (403, 404), (user.username, f.name))

    def test_delegated_technician_gets_files_of_selected_customers(self):
        for user in (self.delegate, self.member_tech):
            c = self.web(user, self.birch)
            for f in (self.b.files['internal'].file, self.b.expense.receipt_file):
                self.assertEqual(c.get(f.url).status_code, 200, (user.username, f.name))
            for f in (self.a.files['public'].file, self.a.files['internal'].file, self.a.expense.receipt_file):
                self.assertIn(c.get(f.url).status_code, (403, 404), (user.username, f.name))


class StaffPageTests(_Matrix):
    def test_customer_without_the_portal_on_ticket_search_and_reports(self):
        ClientPSASettings.objects.filter(organization=self.alder).update(portal_enabled=False)
        c = self.web(self.owner_a, self.alder)
        r = c.get(reverse('psa:ticket_detail', args=[self.a.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('PUBLIC-REPLY-MARK', r.content.decode())
        self.assertNothingPrivate(r.content.decode(), 'staff ticket page')
        for name, args in (('psa:timesheet_payroll_export', ()), ('reports:psa_profitability_by_client', ()),
                           ('psa:ticket_conversation', (self.a.ticket.ticket_number,))):
            self.assertIn(c.get(reverse(name, args=args)).status_code, (302, 403, 404), name)

    def test_audit_entry_of_a_technician_reply(self):
        """A customer administrator without the portal reads their customer's audit log:
        who did what, without what the technician typed."""
        from audit.models import AuditLog
        ClientPSASettings.objects.filter(organization=self.birch).update(portal_enabled=False)
        posted = self.web(self.member_tech, self.birch).post(
            reverse('psa:ticket_post_comment', args=[self.b.ticket.ticket_number]),
            {'body': PRIVATE['internal note'], 'is_internal': 'on'})
        self.assertEqual(posted.status_code, 302)
        entry = AuditLog.objects.filter(organization=self.birch, user=self.member_tech, action='create',
                                        path__contains='/comment/').latest('pk')
        url = reverse('audit:audit_log_detail', args=[entry.pk])
        r = self.web(self.owner_b, self.birch).get(url)
        self.assertEqual(r.status_code, 200)
        self.assertNothingPrivate(r.content.decode(), 'audit entry')
        self.assertIn(self.member_tech.username, r.content.decode())
        self.assertEqual(self.web(self.owner_a, self.alder).get(url).status_code // 100 in (3, 4), True)
        root = User.objects.create_superuser('vm-root', 'r@msp.test', 'pw')
        self.assertIn(PRIVATE['internal note'], self.web(root, self.birch).get(url).content.decode())

    def test_search_finds_only_readable_tickets(self):
        ClientPSASettings.objects.filter(organization=self.alder).update(portal_enabled=False)
        found = {}
        for user, org in ((self.owner_a, self.alder), (self.delegate, self.birch), (self.member_tech, self.birch)):
            c = self.web(user, org)
            found[user] = c.get(reverse('core:search'), {'q': 'shared'}).content.decode()
            for marker in PRIVATE.values():
                r = c.get(reverse('core:search'), {'q': marker[:-5]})
                self.assertNotIn(self.a.ticket.ticket_number, r.content.decode(), (user.username, marker))
        self.assertIn(self.a.ticket.ticket_number, found[self.owner_a])
        self.assertNotIn(self.a.hidden.ticket_number, found[self.owner_a])
        self.assertNotIn(self.b.ticket.ticket_number, found[self.owner_a])
        for user in (self.delegate, self.member_tech):
            self.assertIn(self.b.hidden.ticket_number, found[user])
            self.assertNotIn(self.a.ticket.ticket_number, found[user])

    def test_delegated_technician_opens_selected_customers_only(self):
        for user in (self.delegate, self.member_tech):
            c = self.web(user, self.birch)
            r = c.get(reverse('psa:ticket_detail', args=[self.b.ticket.ticket_number]))
            self.assertIn(PRIVATE['internal note'], r.content.decode())
            r = c.get(reverse('psa:ticket_detail', args=[self.a.ticket.ticket_number]))
            self.assertEqual(r.status_code, 404, user.username)


class MobileTests(_Matrix):
    def test_customer_payload(self):
        for user in (self.owner_a, self.it_a):
            rows = self.api(user, 'tickets/').json()['results']
            self.assertEqual([r['id'] for r in rows], [self.a.ticket.pk], user.username)
            r = self.api(user, f'tickets/{self.a.ticket.pk}/')
            self.assertEqual(r.status_code, 200)
            self.assertIn('PUBLIC-REPLY-MARK', r.content.decode())
            self.assertNothingPrivate(r.content.decode(), 'mobile ticket')
            body = r.json()
            self.assertEqual((body['total_minutes'], body['billable_minutes'], body['non_billable_minutes'],
                              body['contract'], body['closure_category']), (0, 0, 0, None, ''))
            for ticket in (self.b.ticket, self.a.hidden):
                self.assertEqual(self.api(user, f'tickets/{ticket.pk}/').status_code, 404)

    def test_technician_payload_keeps_time_and_agreement(self):
        body = self.api(self.member_tech, f'tickets/{self.b.ticket.pk}/').json()
        self.assertEqual(body['total_minutes'], 47)
        self.assertEqual(body['contract']['name'], PRIVATE['agreement'])
        self.assertIn(PRIVATE['internal note'], [c['body'] for c in body['comments']])

    def test_customer_search_does_not_match_working_data(self):
        for marker in PRIVATE.values():
            self.assertEqual(self.api(self.owner_a, f'tickets/?search={marker}').json()['count'], 0, marker)

    def test_technician_endpoints_are_closed_to_customers(self):
        ClientPSASettings.objects.filter(organization=self.birch).update(portal_enabled=False)
        for user, world in ((self.owner_a, self.a), (self.it_a, self.a), (self.owner_b, self.b)):
            for tail in ('time/', 'billing/', 'checklist/'):
                r = self.api(user, f'tickets/{world.ticket.pk}/{tail}')
                self.assertIn(r.status_code, (403, 404), (user.username, tail))
            r = self.api(user, f'tickets/{world.ticket.pk}/policy-ack/', 'post', {})
            self.assertIn(r.status_code, (403, 404), user.username)

    def test_ticket_fields_are_changed_by_technicians(self):
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        low = TicketPriority.objects.exclude(pk=self.a.ticket.priority_id).first()
        for data in ({'status_id': closed.pk, 'resolution_summary': 'x', 'closure_category': 'fixed'},
                     {'priority_id': low.pk}, {'due_at': '2027-01-01T00:00:00Z'}):
            for user in (self.owner_a, self.it_a):
                r = self.api(user, f'tickets/{self.a.ticket.pk}/', 'patch', data)
                self.assertEqual(r.status_code, 403, (user.username, data))
        fresh = Ticket.objects.get(pk=self.a.ticket.pk)
        self.assertEqual((fresh.status_id, fresh.priority_id), (self.a.ticket.status_id, self.a.ticket.priority_id))
        r = self.api(self.member_tech, f'tickets/{self.b.ticket.pk}/', 'patch', {'priority_id': low.pk})
        self.assertEqual(r.status_code, 200)

    def test_delegated_technician_reach(self):
        for user in (self.delegate, self.member_tech):
            ids = {r['id'] for r in self.api(user, 'tickets/').json()['results']}
            self.assertEqual(ids, {self.b.ticket.pk, self.b.hidden.pk}, user.username)
            self.assertEqual(self.api(user, f'tickets/{self.b.ticket.pk}/').status_code, 200)
            self.assertEqual(self.api(user, f'tickets/{self.b.ticket.pk}/checklist/').status_code, 200)
            base = f'tickets/{self.a.ticket.pk}/'
            for path, method in ((base, 'get'), (base + 'checklist/', 'get'), (base + 'policy-ack/', 'post'),
                                 (base + 'time/', 'get'), (base + 'billing/', 'get')):
                r = self.api(user, path, method, {} if method == 'post' else None)
                self.assertEqual(r.status_code, 404, (user.username, path))
            r = self.api(user, base, 'patch', {'assigned_to_id': user.pk})
            self.assertEqual(r.status_code, 404)

    def test_membership_outside_the_client_scope(self):
        Membership.objects.create(user=self.delegate, organization=self.alder, role=Role.EDITOR, is_active=True)
        base = f'tickets/{self.a.ticket.pk}/'
        for path, method, data in ((base, 'get', None), (base + 'time/', 'get', None),
                                   (base + 'billing/', 'get', None), (base + 'comments/', 'post', {'body': 'x'})):
            self.assertEqual(self.api(self.delegate, path, method, data).status_code, 404, path)

    def test_customer_page_counts_shared_tickets(self):
        ClientPSASettings.objects.update(portal_enabled=False)
        r = self.api(self.owner_a, f'organizations/{self.alder.pk}/')
        self.assertEqual(r.json()['open_ticket_count'], 1)
        r = self.api(self.member_tech, f'organizations/{self.birch.pk}/')
        self.assertEqual(r.json()['open_ticket_count'], 2)


class ApiSurfaceTests(_Matrix):
    """REST and GraphQL offer none of these data classes at all."""

    def test_rest_resources(self):
        from api.urls import router
        prefixes = {prefix for prefix, _view, _name in router.registry}
        self.assertEqual({p for p in prefixes if '/' not in p},
                         {'organizations', 'assets', 'contacts', 'documents', 'passwords', 'tags'})
        self.assertEqual({p.split('/')[0] for p in prefixes if '/' in p}, {'hardware', 'customer360'})
        for word in ('ticket', 'time', 'expense', 'attachment', 'suggestion', 'sentiment', 'rmm', 'invoice'):
            self.assertEqual([p for p in prefixes if word in p], [], word)

    def test_customer_records_refuse_customer_users(self):
        ClientPSASettings.objects.filter(organization=self.alder).update(portal_enabled=False)
        self.assertEqual(self.web(self.owner_a, self.alder).get('/api/customer360/profiles/').status_code, 403)

    def test_graphql_types(self):
        from api.graphql.schema import schema
        names = [n.lower() for n in schema.graphql_schema.type_map if not n.startswith('__')]
        for word in ('ticket', 'timeentry', 'expense', 'attachment', 'suggestion', 'sentiment', 'rmm', 'invoice'):
            self.assertEqual([n for n in names if word in n], [], word)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class OutgoingMailTests(_Matrix):
    def setUp(self):
        super().setUp()
        s = SystemSetting.get_settings()
        s.smtp_enabled, s.smtp_host = True, 'smtp.test'
        s.save()
        # The views name the SMTP backend themselves; no mail server is contacted.
        patcher = mock.patch('django.core.mail.backends.smtp.EmailBackend',
                             LocmemBackend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, **data):
        mail.outbox.clear()
        # Sending needs a reply to be posted by a technician on the staff page.
        c = self.web(self.member_tech, self.birch)
        with self.captureOnCommitCallbacks(execute=True):
            r = c.post(reverse('psa:ticket_post_comment', args=[self.b.ticket.ticket_number]), data)
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000])
        return {a: m for m in mail.outbox for a in m.to + m.cc + m.bcc}

    def test_watching_customer_is_never_sent_an_internal_note(self):
        for user in (self.owner_b, self.owner_a, self.tech):
            TicketWatcher.objects.create(ticket=self.b.ticket, user=user)
        sent = self._post(body='FRESH-INTERNAL', is_internal='on', send_email='on')
        self.assertTrue(TicketComment.objects.filter(body='FRESH-INTERNAL', is_internal=True).exists())
        self.assertNotIn(self.owner_b.email, sent)
        self.assertNotIn(self.owner_a.email, sent)
        self.assertIn(self.tech.email, sent)
        sent = self._post(body='FRESH-PUBLIC')
        self.assertIn(self.owner_b.email, sent)
        self.assertNotIn(self.owner_a.email, sent)
        for m in mail.outbox:
            self.assertNothingPrivate(m.subject + m.body + ''.join(a[0] for a in m.alternatives), 'e-mail')


class InvoiceTests(_Matrix):
    def test_service_report_reads_no_internal_data(self):
        from psa.billing import presentation
        from psa.models import Invoice, InvoiceLineItem
        inv = Invoice.objects.create(invoice_date=date.today(), organization=self.alder, client_org=self.alder, source_ticket=self.a.ticket)
        entry = self.a.ticket.time_entries.get()
        InvoiceLineItem.objects.create(invoice=inv, description='Labour', quantity=1, unit_price=Decimal('10'),
                                       source='time', source_id=str(entry.pk))
        model = presentation.build(inv, 'service_report')
        self.assertIn(self.a.ticket.ticket_number, str(model['report']))
        self.assertNothingPrivate(str(model), 'service report')

    def test_time_note_is_the_text_of_an_automatic_invoice_line(self):
        """The one place a technician's time note reaches a customer: billed work is
        described by it."""
        from psa.billing.invoicing import _work
        self.assertEqual(_work(self.a.ticket.time_entries.get()), PRIVATE['time note'])
