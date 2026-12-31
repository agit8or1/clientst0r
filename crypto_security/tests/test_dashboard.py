from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Organization
from crypto_security import dashboard, snapshots
from crypto_security.filters import Filters
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoSecuritySettings,
    Estimate,
    Finding,
    ScopeSwitch,
)
from monitoring.models import WebsiteMonitor
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_reports import ReportTests
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardTests(TestCase):
    draft, approved, url, technician = PageTests.draft, PageTests.approved, PageTests.url, ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, self.other)
        self.now = timezone.now()
        self.approved(all_assets=True)
        self.approved(organization=self.other, all_assets=True)
        self.client.force_login(self.root)
        store(self.org, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', self.asset, 'VPN'),
                         Fact('vpn', 'Homemade', 'key_establishment', 'enabled', 'high', self.asset, 'Tool'),
                         Fact('vpn', 'AES-256', 'bulk_encryption', 'enabled', 'high', self.asset, 'VPN')], source='import')
        snapshots.assess(self.org)

    def build(self, query='', orgs=None, **kwargs):
        return dashboard.build(Filters(QueryDict(query), orgs or [self.org, self.other]), **kwargs)

    def test_figures_come_from_the_records_and_a_customer_without_a_result_stays_unknown(self):
        found = self.build()
        self.assertEqual(found['totals'][0][:3], ('Customers assessed', 1, 2))
        self.assertEqual((found['records'], found['open']), (3, Finding.objects.count()))
        self.assertEqual(sum(row['value'] for row in found['levels']), found['open'])
        rows = {row['org']: row for row in found['customers']}
        self.assertIsNone(rows[self.other]['assessed'])
        self.assertContains(self.client.get(self.url('dashboard')), 'Unknown')

    def test_every_finding_is_in_exactly_one_period(self):
        today = timezone.localdate()
        first = Finding.objects.first()
        for days in (-1, 0, 90, 91, 365, 366, 2000, None):
            Finding.objects.create(organization=self.org, number=100 + Finding.objects.count(), group_key=f'k{days}',
                                   profile_key=first.profile_key, level='low', status='new', title='x', first_seen_at=self.now, last_seen_at=self.now,
                                   deadline=None if days is None else today + timedelta(days=days))
        found = self.build()
        self.assertEqual(sum(row['value'] for row in found['dates']), found['open'])

    def test_a_long_customer_list_is_cut_and_says_so(self):
        with mock.patch.object(dashboard, 'SHOWN_CUSTOMERS', 1):
            found = self.build()
            self.assertEqual([row['org'] for row in found['customers']], [self.org])
            self.assertContains(self.client.get(self.url('dashboard')), '1 more: choose a customer')

    def test_every_link_opens_exactly_the_findings_it_counts(self):
        found = self.build()
        seen = 0
        for part in ('levels', 'dates', 'purposes', 'policies', 'categories'):
            for row in found[part]:
                page = self.client.get(row['url'])
                self.assertEqual(page.context['page'].paginator.count, row['value'], (part, row['label']))
                seen += 1
        self.assertGreater(seen, 4)

    def test_filters(self):
        self.assertIsNone(self.build('purpose=key_establishment')['totals'])
        self.assertEqual(self.build('purpose=key_establishment')['records'], 2)
        self.assertEqual(self.build(f'customer={self.other.pk}')['open'], 0)
        for query in ('level=nonsense', 'owner=999999', 'due=1%27', 'customer=0', 'source=scan'):
            self.assertEqual(self.build(query)['open'], self.build()['open'], query)
        first = Finding.objects.first()
        first.assignee = self.root
        first.save()
        self.assertEqual(self.build(f'owner={self.root.pk}')['open'], 1)
        self.assertEqual(self.build('state=closed')['open'], 0)
        for page in ('dashboard', 'finding_search'):
            self.assertEqual(self.client.get(self.url(page) + '?q=RSA&due=late&source=import&category=vpn').status_code, 200)

    def test_the_trend_keeps_a_customer_that_was_not_assessed_again(self):
        snapshots.take(self.org, self.now - timedelta(days=70))
        snapshots.take(self.other, self.now - timedelta(days=35))
        points = self.build()['trend']['points']
        self.assertEqual([point['customers'] for point in points], [1, 2, 2])
        self.assertContains(self.client.get(self.url('dashboard')), 'Show as a table')

    def test_costs_only_with_the_permission_at_every_customer(self):
        Estimate.objects.create(finding=Finding.objects.first(), hours=Decimal(3), cost=Decimal('4321.00'), category='hardware')
        CryptoSecuritySettings.objects.update(costs_enabled=True)
        self.assertContains(self.client.get(self.url('dashboard')), '4321')
        self.client.force_login(self.technician('crypto_view', 'crypto_view_findings', 'crypto_view_portfolio'))
        self.assertNotContains(self.client.get(self.url('dashboard')), '4321')

    def test_a_person_sees_only_their_customers(self):
        store(self.other, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', component='Secret place')], source='import')
        snapshots.assess(self.other)
        self.client.force_login(self.technician('crypto_view', 'crypto_view_findings', 'crypto_view_portfolio'))
        for page in ('dashboard', 'finding_search'):
            got = self.client.get(self.url(page) + f'?customer={self.other.pk}')
            self.assertNotContains(got, self.other.name)
        self.assertEqual(self.client.get(self.url('customer_dashboard', self.other.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url('customer_dashboard', self.org.pk)).status_code, 200)
        self.client.force_login(self.plain)
        for page in ('dashboard', 'finding_search'):
            self.assertIn(self.client.get(self.url(page)).status_code, (302, 403, 404))

    def test_a_customer_that_is_switched_off_is_left_out(self):
        ScopeSwitch.objects.filter(organization=self.org).update(enabled=False)
        page = self.client.get(self.url('finding_search'))
        self.assertEqual((page.context['page'].paginator.count, page.context['filters'].organizations), (0, [self.other]))
        self.assertEqual(self.client.get(self.url('dashboard')).context['filters'].organizations, [self.other])

    def test_certificates(self):
        for days in (-1, 5, 60, 200):
            WebsiteMonitor.objects.create(organization=self.org, name='x', url='https://x.example', ssl_enabled=True,
                                          ssl_expires_at=self.now + timedelta(days=days))
        self.assertEqual([row['value'] for row in self.build(now=self.now)['certificates']], [1, 1, 1, 1])

    def test_more_customers_need_no_more_queries(self):
        def count():
            orgs = list(Organization.objects.all())
            with CaptureQueriesContext(connection, ) as seen:
                dashboard.build(Filters(QueryDict(''), orgs), costs=True)
            return len(seen)
        before = count()
        for number in range(8):
            org = Organization.objects.create(name=f'More {number}', slug=f'more-{number}')
            ScopeSwitch.objects.create(organization=org, enabled=True)
            snapshots.take(org, self.now)
        self.assertEqual(count(), before)
        self.assertLess(before, 32)
