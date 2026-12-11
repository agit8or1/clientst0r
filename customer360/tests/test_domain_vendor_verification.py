"""116.41 Domains and customer vendor accounts as verifiable records: the
registration (label, permission, frequency), the Verify action with each
module's own permission and customer scope, overdue (stale) state, the badge on
their pages, and their verification on the ticket's Customer 360 card."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Vendor
from audit.models import AuditLog
from core.models import Organization
from customer360 import completeness, doc_proposals, ticket_facts
from customer360 import verification as V
from customer360.models import CustomerDomain, CustomerVendorAccount, RecordVerification
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

DOMAIN_KEY = 'customer360.customerdomain'
VENDOR_KEY = 'customer360.customervendoraccount'


def _tech(username, orgs, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@msp.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    for org in orgs:
        profile.scope_organizations.add(org)
        Membership.objects.create(user=user, organization=org, role=role, is_active=True)
    return user


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Acme Verify', slug='acme-verify')
        cls.other = Organization.objects.create(name='Globex Verify', slug='globex-verify')
        _enable_psa_for(cls.org)
        _enable_psa_for(cls.other)
        cls.tech = _tech('v-tech', [cls.org])
        cls.reader = _tech('v-reader', [cls.org], role=Role.READONLY)
        cls.outsider = _tech('v-outsider', [cls.other])
        cls.customer = User.objects.create_user('v-cust', 'cust@acme.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER, is_active=True)
        cls.domain = CustomerDomain.objects.create(organization=cls.org, name='acme-verify.example',
                                                   registrar='Verify Registrar')
        cls.other_domain = CustomerDomain.objects.create(organization=cls.other, name='globex-verify.example')
        cls.vendor = Vendor.objects.create(name='VerifyNet', slug='verifynet', category='isp')
        cls.account = CustomerVendorAccount.objects.create(organization=cls.org, vendor=cls.vendor,
                                                           account_number='AC-1', support_phone='555-0100')
        cls.other_account = CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor)

    def verify_url(self, obj):
        return reverse('customer360:verify', args=[V.model_key(obj), obj.pk])


class RegistrationTests(Base):

    def test_both_kinds_are_registered(self):
        dom = V.registration_by_key(DOMAIN_KEY)
        acct = V.registration_by_key(VENDOR_KEY)
        self.assertEqual((dom.label, dom.edit_perm, dom.default_frequency_days), ('Domain', 'monitoring_edit', 365))
        self.assertEqual((acct.label, acct.edit_perm, acct.default_frequency_days),
                         ('Vendor account', 'assets_edit', 180))
        self.assertIsNone(dom.adapter)
        self.assertIsNotNone(dom.object_check)
        self.assertIsNotNone(acct.object_check)
        self.assertEqual(dom.organization_getter(self.domain), self.org)
        self.assertEqual(acct.organization_getter(self.account), self.org)
        # Readiness and health link the records to their own tabs.
        self.assertEqual(completeness.RECORD_TABS[DOMAIN_KEY], 'domains')
        self.assertEqual(completeness.RECORD_TABS[VENDOR_KEY], 'vendors')
        self.assertIn((DOMAIN_KEY, 'Domain'), completeness.verifiable_choices())
        self.assertEqual(doc_proposals.target_url(DOMAIN_KEY, self.domain),
                         reverse('customer360:domain_detail', args=[self.domain.pk]))

    def test_frequency_and_overdue_state(self):
        for obj, days in ((self.domain, 365), (self.account, 180)):
            info = V.verification_for(obj)
            self.assertEqual((info.status, info.frequency_days, info.stale), ('unknown', days, False))
            V.verify(obj, self.tech, when=timezone.now() - timedelta(days=days - 1))
            info = V.verification_for(obj)
            self.assertEqual(info.status, 'verified')
            self.assertFalse(info.stale)
            V.verify(obj, self.tech, when=timezone.now() - timedelta(days=days + 1))
            self.assertTrue(V.is_stale(obj))
            # A per-record frequency overrides the default.
            V.configure(obj, frequency_days=1000)
            self.assertFalse(V.is_stale(obj))
        states = {s.key: s.state for s in completeness.record_states([self.org.pk])[self.org.pk]}
        self.assertEqual(states[DOMAIN_KEY], completeness.VERIFIED)
        self.assertEqual(states[VENDOR_KEY], completeness.VERIFIED)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VerifyActionTests(Base):

    def test_staff_with_edit_permission_verifies_and_is_audited(self):
        self.client.force_login(self.tech)
        for obj, key in ((self.domain, DOMAIN_KEY), (self.account, VENDOR_KEY)):
            r = self.client.post(self.verify_url(obj), {'action': 'verify', 'source': 'manual', 'confidence': 'high'})
            self.assertEqual(r.status_code, 302, key)
            info = V.verification_for(obj)
            self.assertEqual((info.status, info.verified_by), ('verified', self.tech))
            log = AuditLog.objects.filter(object_type='verification', extra_data__record=key).get()
            self.assertEqual(log.organization, self.org)
            r = self.client.post(self.verify_url(obj), {'action': 'mark', 'status': 'not_applicable'})
            self.assertEqual(V.verification_for(obj).status, 'not_applicable')

    def test_read_only_role_is_refused(self):
        self.client.force_login(self.reader)
        for obj in (self.domain, self.account):
            self.assertEqual(self.client.post(self.verify_url(obj), {'action': 'verify'}).status_code, 403)
        self.assertFalse(RecordVerification.objects.exists())

    def test_other_customer_and_customer_users_get_404(self):
        self.client.force_login(self.tech)
        for obj in (self.other_domain, self.other_account):
            self.assertEqual(self.client.post(self.verify_url(obj), {'action': 'verify'}).status_code, 404)
        for user in (self.outsider, self.customer):
            self.client.force_login(user)
            for obj in (self.domain, self.account):
                self.assertEqual(self.client.post(self.verify_url(obj), {'action': 'verify'}).status_code, 404)
        self.assertFalse(RecordVerification.objects.exists())

    def test_module_rule_applies(self):
        # The domain register's and vendor accounts' own edit rule is checked for the record.
        self.client.force_login(self.tech)
        with mock.patch('customer360.domain_access.can_edit', return_value=False):
            self.assertEqual(self.client.post(self.verify_url(self.domain), {'action': 'verify'}).status_code, 403)
        with mock.patch('customer360.vendor_accounts.can_edit', return_value=False):
            self.assertEqual(self.client.post(self.verify_url(self.account), {'action': 'verify'}).status_code, 403)
        self.assertFalse(RecordVerification.objects.exists())

    def test_pages_show_badge_and_verify_button_only_to_editors(self):
        pages = [
            (reverse('customer360:domain_detail', args=[self.domain.pk]), self.domain),
            (reverse('customer360:vendor_account_detail', args=[self.org.pk, self.account.pk]), self.account),
        ]
        V.verify(self.domain, self.tech)
        self.client.force_login(self.tech)
        for url, obj in pages:
            html = self.client.get(url).content.decode()
            self.assertIn(f'data-verification="{V.model_key(obj)}:{obj.pk}"', html)
            self.assertIn(f'action="{self.verify_url(obj)}"', html)
        for url in (reverse('customer360:domain_list', args=[self.org.pk]),
                    reverse('customer360:vendor_account_list', args=[self.org.pk])):
            html = self.client.get(url).content.decode()
            self.assertIn('data-verification=', html)
            self.assertNotIn('action="' + reverse('customer360:verify', args=['x.y', 1]).split('x.y')[0], html)
        self.assertIn('data-status="verified"', self.client.get(pages[0][0]).content.decode())
        self.client.force_login(self.reader)
        for url, obj in pages:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            html = r.content.decode()
            self.assertIn(f'data-verification="{V.model_key(obj)}:{obj.pk}"', html)
            self.assertNotIn(f'action="{self.verify_url(obj)}"', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketCardTests(Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ticket = Ticket.objects.create(
            organization=cls.org, subject='Mail down', queue=Queue.objects.first(),
            status=TicketStatus.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first())

    def card(self, user=None):
        self.client.force_login(user or self.tech)
        r = self.client.get(reverse('customer360:ticket_facts', args=[self.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def _group(self, html, name):
        start = html.index(f'data-c360-group="{name}"')
        end = html.find('data-c360-group=', start + 10)
        return html[start:end if end != -1 else len(html)]

    def test_never_verified(self):
        html = self.card()
        for group in ('domains', 'vendors'):
            part = self._group(html, group)
            self.assertIn('data-fresh="not verified"', part, group)
            self.assertIn('never verified, last edited', part, group)
        self.assertIn('555-0100', self._group(html, 'vendors'))

    def test_verified(self):
        V.verify(self.domain, self.tech)
        V.verify(self.account, self.tech)
        html = self.card()
        for group in ('domains', 'vendors'):
            part = self._group(html, group)
            self.assertIn('data-fresh="verified"', part, group)
            self.assertNotIn('data-fresh="stale"', part, group)

    def test_overdue_is_stale(self):
        V.verify(self.domain, self.tech, when=timezone.now() - timedelta(days=400))
        V.verify(self.account, self.tech, when=timezone.now() - timedelta(days=200))
        html = self.card()
        for group in ('domains', 'vendors'):
            part = self._group(html, group)
            self.assertIn('data-fresh="stale"', part, group)
            self.assertIn('verification was due', part, group)
            self.assertNotIn('data-fresh="verified"', part, group)

    def test_renewals_carry_verification(self):
        today = timezone.localdate()
        CustomerDomain.objects.filter(pk=self.domain.pk).update(expires_on=today + timedelta(days=10))
        CustomerVendorAccount.objects.filter(pk=self.account.pk).update(contract_end=today + timedelta(days=20))
        V.verify(self.account, self.tech)
        part = self._group(self.card(), 'renewals')
        self.assertIn('data-fresh="verified"', part)
        self.assertIn('data-fresh="not verified"', part)

    def test_card_respects_module_permissions(self):
        req = type('R', (), {'user': self.tech})()
        with mock.patch('customer360.vendor_accounts.can_view', return_value=False):
            self.assertIsNone(ticket_facts._vendors(req, self.org))
        empty = Organization.objects.create(name='Empty Verify', slug='empty-verify')
        self.tech.profile.scope_organizations.add(empty)
        Membership.objects.create(user=self.tech, organization=empty, role=Role.OWNER, is_active=True)
        out = ticket_facts._vendors(req, empty)
        self.assertEqual(out['rows'], [])
        self.assertTrue(out['add_url'])
        self.assertNotIn('globex', self.card().lower())
