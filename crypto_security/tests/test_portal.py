from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, RoleTemplate
from audit.models import AuditLog
from crypto_security import exceptions, plans, portal, reports, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoReport,
    CryptoSecuritySettings,
    CustomerRequest,
    Estimate,
    Finding,
    MigrationPlan,
)
from psa.models import ClientPSASettings
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, self.other)
        self.approved(all_assets=True)
        store(self.org, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', self.asset, 'secret-gateway')],
              source='import')
        snapshots.assess(self.org)
        self.finding = Finding.objects.get()
        for org in (self.org, self.other):
            ClientPSASettings.objects.update_or_create(organization=org, defaults={'portal_enabled': True})
        self.admin, self.reader = self.person('admin', org_manage_settings=True), self.person('reader')
        self.client.force_login(self.admin)

    def person(self, name, org=None, **perms):
        user = User.objects.create_user(name, password='x')
        role = RoleTemplate.objects.create(organization=org or self.org, name=name, crypto_view_executive=True, **perms)
        Membership.objects.create(user=user, organization=org or self.org, role='readonly', role_template=role)
        return user

    def page(self, name, *args):
        return self.client.get(reverse(f'portal:{name}', args=args))

    def ask(self, kind='question', **more):
        return portal.ask(self.root, self.org, kind, 'Your backups', 'Who keeps the keys?', **more)

    def send(self, row, **data):
        data = {'name': 'Ada Vos', 'seen': row.sha256, **data}
        self.client.post(reverse('portal:crypto_question_answer', args=[row.pk]), data)
        row.refresh_from_db()
        return row

    def test_home_shows_totals_only(self):
        got = self.page('crypto_home')
        self.assertContains(got, '1 of 1 places still use a method')
        self.assertContains(got, reverse('portal:crypto_home'))
        for hidden in ('secret-gateway', 'fw-1', 'RSA-1024', self.finding.title):
            self.assertNotContains(got, hidden)

    def test_closed_while_switched_off_or_without_the_permission(self):
        row = self.ask()
        pages = [('crypto_home',), ('crypto_question', row.pk)]
        self.client.force_login(self.person('stranger', self.other))
        self.assertEqual(self.page('crypto_question', row.pk).status_code, 404)
        self.client.force_login(self.admin)
        RoleTemplate.objects.filter(name='admin').update(crypto_view_executive=False)
        self.assertEqual([self.page(*page).status_code for page in pages], [404, 404])
        RoleTemplate.objects.filter(name='admin').update(crypto_view_executive=True)
        CryptoSecuritySettings.objects.update(portal_enabled=False)
        self.assertEqual([self.page(*page).status_code for page in pages], [404, 404])
        self.assertNotContains(self.page('home'), reverse('portal:crypto_home'))

    def test_only_published_reports_of_the_own_company(self):
        made = {name: reports.make(self.root, 'r1', org, audience=audience) for name, org, audience in (
            ('draft', self.org, 'customer'), ('inside', self.org, 'internal'), ('ok', self.org, 'customer'),
            ('foreign', self.other, 'customer'))}
        for name in ('ok', 'foreign'):
            reports.publish(made[name], self.root)
        self.assertEqual({name: self.page('crypto_report', row.pk).status_code for name, row in made.items()},
                         {'draft': 404, 'inside': 404, 'ok': 200, 'foreign': 404})
        got = self.page('crypto_report_pdf', made['ok'].pk)
        self.assertEqual((got.status_code, got['Content-Type'], got['Cache-Control']), (200, 'application/pdf', 'no-store, private'))
        self.assertEqual(self.page('crypto_report_pdf', made['draft'].pk).status_code, 404)
        self.assertTrue(AuditLog.objects.filter(user=self.admin, extra_data__event='crypto_report_downloaded').exists())
        CryptoReport.objects.update(available_until=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.page('crypto_report', made['ok'].pk).status_code, 404)

    def test_staff_pages_stay_closed_to_customers(self):
        for name in ('customer', 'request_list', 'report_center', 'finding_list'):
            got = self.client.get(self.url(name, self.org.pk))
            self.assertTrue(got.status_code in (403, 404) or got.headers.get('Location', '').startswith('/portal/'), name)

    def test_answer_a_question(self):
        row = self.ask()
        self.assertEqual(self.send(row).status, 'open')
        self.assertEqual(self.send(row, answer='We do', seen='old').status, 'open')
        self.assertEqual(self.send(row, answer='We do', name=' ').status, 'open')
        self.client.force_login(self.reader)
        self.assertContains(self.page('crypto_question', row.pk), 'An administrator of your company')
        self.assertEqual(self.send(row, answer='Hi').status, 'open')
        self.client.force_login(self.admin)
        row = self.send(row, answer='<b>We do</b>')
        self.assertEqual((row.status, row.answered_by, row.answered_text_sha256), ('answered', self.admin, row.sha256))
        self.assertEqual(self.send(row, answer='Changed').answer, '<b>We do</b>')
        self.assertContains(self.page('crypto_question', row.pk), '&lt;b&gt;We do&lt;/b&gt;')
        with self.assertRaises(ValidationError):
            portal.withdraw(row)

    def test_an_exception_waits_for_the_customer(self):
        row = exceptions.ask(self.finding, self.root, justification='x', risk_description='y', responsible_owner='z',
                             expires_on=timezone.localdate() + timedelta(days=30))
        asked = self.ask('exception', exception=row)
        with self.assertRaisesMessage(ValidationError, 'has not answered yet'):
            exceptions.decide(row, self.boss, True)
        self.send(asked, choice='declined')
        with self.assertRaisesMessage(ValidationError, 'The customer declined'):
            exceptions.decide(row, self.boss, True)
        self.send(self.ask('exception', exception=row), choice='accepted')
        row.refresh_from_db()
        self.assertEqual(row.status, 'pending')
        self.assertEqual(exceptions.decide(row, self.boss, True).status, 'approved')

    def test_a_plan_shows_prices_only_when_wanted_and_never_hours_or_the_rate(self):
        Estimate.objects.create(finding=self.finding, hours=Decimal(7), cost=Decimal(11))
        plan = MigrationPlan.objects.create(organization=self.org, name='Move', hourly_rate=Decimal(93))
        with self.assertRaises(ValidationError):
            self.ask('plan', plan=plan)
        plan = plans.approve(plan, self.root)
        plain, priced = self.ask('plan', plan=plan), self.ask('plan', plan=plan, with_costs=True)
        self.assertNotIn('662', str(plain.content))
        self.assertIn('662', str(priced.content))
        for row in (plain, priced):
            self.assertNotIn('hours', str(row.content))
            self.assertNotIn("'93", str(row.content))
            self.assertContains(self.page('crypto_question', row.pk), str(self.finding))
        self.assertContains(self.page('crypto_question', priced.pk), 'Known price: 662.00')

    def test_staff_ask_and_withdraw(self):
        self.client.force_login(self.root)
        url = self.url('request_new', self.org.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.post(url, {'kind': 'plan', 'title': 'A', 'text': 'B'}), 'Choose one.')
        self.client.post(url, {'kind': 'attestation', 'title': 'A', 'text': 'B'})
        row = CustomerRequest.objects.get()
        self.assertContains(self.client.get(self.url('request_list', self.org.pk)), 'Waiting for the customer')
        self.assertEqual(self.client.post(self.url('request_withdraw', self.other.pk, row.pk)).status_code, 404)
        self.client.post(self.url('request_withdraw', self.org.pk, row.pk))
        self.client.force_login(self.admin)
        self.assertEqual(self.page('crypto_question', row.pk).status_code, 404)
        with self.assertRaises(ValidationError):
            portal.ask(self.root, self.other, 'exception', 'A', 'B', exception=None)
