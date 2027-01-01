import io
import json
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import Membership, RoleTemplate
from audit.models import AuditLog
from crypto_security import plans, reports, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoReport,
    CryptoSecuritySettings,
    Estimate,
    Finding,
    MigrationPlan,
    ReportSchedule,
    ReportTemplate,
    ScopeSwitch,
    VendorProduct,
)
from crypto_security.reporting import build as builder
from crypto_security.reporting.base import DATASETS
from crypto_security.reporting.catalog import GROUPS, REPORTS
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

from .test_authorization import turn_on
from .test_views import PageTests


class CatalogTests(SimpleTestCase):
    def test_all_130_reports_exist_once_and_use_known_columns(self):
        self.assertEqual(sorted(r.number for r in REPORTS.values()), list(range(1, 131)))
        self.assertEqual({r.group for r in REPORTS.values()}, {key for key, _label in GROUPS})
        self.assertEqual(len({r.title for r in REPORTS.values()}), 130)
        for report in REPORTS.values():
            self.assertTrue(report.blocks or report.unavailable, report.title)
            for block in report.blocks:
                self.assertLessEqual(set(block.columns), set(DATASETS[block.dataset].columns), report.title)

    def test_no_two_reports_are_the_same(self):
        made = [r.blocks for r in REPORTS.values() if r.blocks]
        self.assertEqual(len(made), len(set(made)))

    def test_no_customer_report_needs_costs_or_the_audit_trail(self):
        for report in REPORTS.values():
            if report.customer:
                self.assertFalse(report.needs & {'costs', 'audit', 'install'}, report.title)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReportTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, reports_enabled=True, costs_enabled=True)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        for name, state, part in (('RSA-1024', 'enabled', '=1+1'), ('ML-KEM-768', 'observed', 'Portal'),
                                  ('Homemade', 'enabled', 'Tool')):
            store(self.org, [Fact('vpn', name, 'key_establishment', state, 'high', self.asset, part, vendor='Acme',
                                  protocol='IKEv2')], source='import')
        snapshots.assess(self.org)
        VendorProduct.objects.create(vendor='Acme', product='Portal', status='supported', source='x',
                                     verified_on=date(2026, 12, 1), roadmap='Later', required_hardware='New card')
        self.finding = Finding.objects.order_by('number').first()
        Estimate.objects.create(finding=self.finding, category='hardware', hours=Decimal(2), cost=Decimal(100), monthly=Decimal(3),
                                actual_cost=Decimal(120), actual_hours=Decimal(3))
        plans.approve(MigrationPlan.objects.create(organization=self.org, name='Move', hourly_rate=Decimal(50),
                                                   budget=Decimal(10)), self.root)

    def make(self, key='r1', **more):
        return reports.make(self.root, key, self.org, **more)

    def rows(self, key, **more):
        """{section title: rows} of a report."""
        return {s['title']: s['tables'][0]['rows'] for s in self.make(key, **more).content['sections'] if s.get('tables')}

    def test_every_report_can_be_made_for_a_customer_and_across_customers(self):
        for key, report in REPORTS.items():
            with self.subTest(report.title):
                if report.unavailable:
                    self.assertRaises(ValidationError, self.make, key)
                    continue
                made = [reports.make(self.root, key)] if report.portfolio else [self.make(key), reports.make(self.root, key)]
                for row in made:
                    json.dumps(row.content)
                    self.assertEqual(builder.digest(row.content), row.sha256)

    def test_a_report_across_customers_asks_about_permissions_once_not_per_customer(self):
        from crypto_security import access
        with mock.patch.object(access, 'has_perm', side_effect=AssertionError('asked per customer')):
            reports.make(self.root, 'r1')

    def test_permissions_for_all_customers_are_those_held_at_each(self):
        tech = self.technician('crypto_view_findings', 'crypto_view_portfolio', 'crypto_view_inventory')
        both = [self.org, self.other]
        each = reports.sees(tech, self.org) & reports.sees(tech, self.other)
        self.assertEqual(reports.sees_at_all(tech, both), each)
        self.assertEqual(reports.sees_at_all(tech, [self.org]), reports.sees(tech, self.org))

    def test_every_format(self):
        row = self.make('r23')
        for kind in ('pdf', 'xlsx', 'csv', 'json', 'cbom'):
            got = self.client.get(self.url('report_file', self.org.pk, row.pk, kind))
            self.assertEqual((got.status_code, got['Cache-Control']), (200, 'no-store, private'), kind)
            self.assertTrue(got.content)
        self.assertEqual(self.client.get(self.url('report_file', self.org.pk, row.pk, 'exe')).status_code, 404)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='crypto_report_downloaded').count(), 5)

    def test_no_file_leaves_without_its_audit_entry(self):
        row = self.make()
        pages = [self.url('report_file', self.org.pk, row.pk, 'csv'), self.url('export', self.org.pk),
                 self.url('health_export')]
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200, page)
        with mock.patch('audit.guard._store', side_effect=DatabaseError('disk')):
            for page in pages:
                self.assertEqual(self.client.get(page).status_code, 503, page)

    def test_spreadsheets_never_hold_a_formula(self):
        row = self.make('r11')
        self.assertIn("'=1+1", builder.to_csv(row.content).decode('utf-8-sig'))
        book = load_workbook(io.BytesIO(builder.to_xlsx(row.content)))
        self.assertNotIn('f', {cell.data_type for sheet in book for line in sheet.iter_rows() for cell in line})

    def test_a_stored_report_does_not_change(self):
        row = self.make('r11')
        self.asset.delete()
        store(self.org, [Fact('vpn', 'RSA-1024', 'signature', 'enabled', 'high', None, 'Later')], source='import')
        row.refresh_from_db()
        self.assertEqual(builder.digest(row.content), row.sha256)
        CryptoReport.objects.filter(pk=row.pk).update(content={**row.content, 'sections': row.content['sections'][:1]})
        self.assertContains(self.client.get(self.url('report_detail', self.org.pk, row.pk)), 'no longer matches its checksum')

    def test_money_is_split_and_unknown_is_not_zero(self):
        capital, operating = (self.rows(key)['Forecast'] for key in ('r106', 'r107'))
        self.assertEqual((capital[0][1], operating[0][1:3]), ('100.00', ['100.00', '3.00']))
        self.assertIn('Unknown', [row[5] for row in self.rows('r99')['Costs']])
        self.assertEqual(self.rows('r108')['Planned and actual'][0][-1], '20.00')

    def test_customer_version_leaves_out_internal_columns(self):
        header = self.make('r94', audience='customer').content['sections'][1]['tables'][0]['header']
        self.assertFalse(set(header) & builder.INTERNAL_COLUMNS)
        with self.assertRaises(ValidationError):
            self.make('r126', audience='customer')

    def test_without_evidence_the_report_says_so(self):
        ScopeSwitch.objects.create(organization=self.other, enabled=True)
        text = json.dumps(reports.make(self.root, 'r1', self.other).content)
        self.assertIn('There is no evidence at all', text)

    def technician(self, *perms):
        user = User.objects.create_user('rita', password='x')
        _make_msp_tech(user, explicit_role=False)
        role = RoleTemplate.objects.create(organization=self.org, name='Rita', **dict.fromkeys(perms, True))
        Membership.objects.create(user=user, organization=self.org, role='readonly', role_template=role)
        return User.objects.get(pk=user.pk)

    def test_reading_needs_what_the_data_needs(self):
        user = self.technician('crypto_view', 'crypto_view_findings', 'crypto_generate_reports')
        costs, plain = self.make('r99'), self.make('r15')
        self.assertFalse(reports.can_read(user, costs))
        self.assertTrue(reports.can_read(user, plain))
        with self.assertRaises(PermissionDenied):
            reports.make(user, 'r11', self.org)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url('report_detail', self.org.pk, costs.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url('report_file', self.org.pk, plain.pk, 'csv')).status_code, 403)
        self.assertNotContains(self.client.get(self.url('report_center', self.org.pk)), 'Estimated migration costs')

    def test_across_customers_only_what_the_person_may_see(self):
        ScopeSwitch.objects.create(organization=self.other, enabled=True)
        user = self.technician('crypto_view', 'crypto_view_findings', 'crypto_generate_reports', 'crypto_view_portfolio')
        self.assertEqual(reports.make(user, 'r4').organizations, [self.org.pk])
        self.assertFalse(reports.can_read(user, reports.make(self.root, 'r4')))

    def test_publishing(self):
        inside, row = self.make('r1'), self.make('r1', audience='customer')
        with self.assertRaises(ValidationError):
            reports.publish(inside, self.root)
        self.assertFalse(reports.published(self.org).exists())
        self.client.post(self.url('report_publish', self.org.pk, row.pk), {'action': 'publish'})
        self.assertEqual(reports.published(self.org).get(), row)
        CryptoReport.objects.filter(pk=row.pk).update(available_until=timezone.localdate() - timedelta(days=1))
        self.assertFalse(reports.published(self.org).exists())
        self.client.post(self.url('report_publish', self.org.pk, row.pk), {'action': 'withdraw'})
        self.assertEqual(CryptoReport.objects.get(pk=row.pk).status, 'withdrawn')

    def test_own_template(self):
        url = self.url('template_new', self.org.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {'name': 'Mine'}).status_code, 200)
        self.client.post(url, {'name': 'Mine', 'intro': '<b>Hi</b> {{ x }}', 'use_distribution': 'on',
                               'columns_distribution': ['Name', 'Records'], 'limit_distribution': '1'})
        template = ReportTemplate.objects.get()
        row = self.make(template.key)
        table = row.content['sections'][1]['tables'][0]
        self.assertEqual((table['header'], len(table['rows'])), (['Name', 'Records'], 1))
        page = self.client.get(self.url('report_detail', self.org.pk, row.pk))
        self.assertContains(page, '&lt;b&gt;Hi&lt;/b&gt; {{ x }}')

    def test_schedule_runs_once_and_checks_the_owner_again(self):
        today = timezone.localdate()
        row = ReportSchedule.objects.create(organization=self.org, source_key='r1', every='monthly', next_on=today,
                                            audience='customer', owner=self.root)
        self.assertEqual((reports.run_schedules(), reports.run_schedules()), (1, 0))
        self.assertEqual(CryptoReport.objects.get().status, 'draft')
        ReportSchedule.objects.update(next_on=today, publish=True)
        reports.run_schedules()
        self.assertEqual(CryptoReport.objects.first().status, 'published')
        ReportSchedule.objects.update(next_on=today, owner=self.plain)
        self.assertEqual(reports.run_schedules(), 0)
        row.refresh_from_db()
        self.assertIn('Not made', row.last_result)
        self.assertGreater(row.next_on, today)

    def test_the_31st_comes_back_after_a_short_month(self):
        row = ReportSchedule(every='monthly', next_on=date(2027, 1, 31))
        self.assertEqual(reports._next(row, date(2027, 2, 28)), date(2027, 3, 31))

    def test_schedule_page(self):
        url = self.url('schedule_list', self.org.pk)
        data = {'source_key': 'r126', 'every': 'monthly', 'next_on': '2099-01-01', 'audience': 'customer'}
        self.assertContains(self.client.post(url, data), 'for your own team only')
        self.client.post(url, {**data, 'audience': 'internal'})
        self.client.post(self.url('schedule_switch', self.org.pk, ReportSchedule.objects.get().pk))
        self.assertFalse(ReportSchedule.objects.get().active)

    def test_pages_and_the_switch(self):
        row = self.make('r1')
        pages = [self.url('report_center', self.org.pk), self.url('report_center', 0), self.url('schedule_list', 0),
                 self.url('report_new', self.org.pk, 'r1'), self.url('report_new', self.org.pk, 'r54'),
                 self.url('report_detail', self.org.pk, row.pk), self.url('template_new', 0)]
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200, page)
        self.assertEqual(self.client.get(self.url('report_detail', self.other.pk, row.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url('report_new', self.org.pk, 'r999')).status_code, 404)
        CryptoSecuritySettings.objects.update(reports_enabled=False)
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 404, page)
