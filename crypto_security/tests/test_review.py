"""Regression tests for the review of the whole module before its release (158)."""
import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from openpyxl import Workbook

from core.models import Organization
from crypto_security import (
    collect,
    distribution,
    exceptions,
    findings,
    importing,
    plans,
    policies,
    remediation,
    reports,
    retention,
    snapshots,
)
from crypto_security.engine.policy import evaluate
from crypto_security.engine.taxonomy import normalize
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoReport,
    CryptoSecuritySettings,
    Finding,
    ImportRun,
    MigrationPlan,
    ReportSchedule,
    ReportTemplate,
    ScopeSwitch,
)
from crypto_security.reporting import build as builder
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_reports import ReportTests
from .test_views import PageTests


class StaleNotInUse(SimpleTestCase):
    def test_old_evidence_of_not_in_use_says_so(self):
        profile = policies._loaded(policies._digest(policies._bundled('nist')), __import__('json').dumps(policies._bundled('nist')))
        day = timezone.localdate()
        self.assertEqual(evaluate(profile, normalize('RSA-1024'), 'signature', 'disabled', day).reason, 'inactive')
        self.assertEqual(evaluate(profile, normalize('RSA-1024'), 'signature', 'disabled', day, fresh=False).reason, 'not_in_use_then')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReviewTests(TestCase):
    draft, approved, url, technician = PageTests.draft, PageTests.approved, PageTests.url, ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, self.other, reports_enabled=True, costs_enabled=True, remediation_enabled=True)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        self.now = timezone.now()

    def seen(self, algorithm='RSA-1024', state='enabled', **more):
        return store(self.org, [Fact('vpn', algorithm, 'key_establishment', state, 'high', self.asset, 'VPN', **more)], source='import')

    def finding(self):
        self.seen()
        snapshots.assess(self.org)
        return Finding.objects.get()

    # --- reports ---

    def test_entries_of_the_installation_stay_out_of_a_customers_report(self):
        self.client.post(self.url('emergency_stop'), {'action': 'stop', 'reason': 'Drill'})
        one, every = reports.make(self.root, 'r126', self.org), reports.make(self.root, 'r126')
        self.assertNotIn('Whole installation', str(one.content))
        self.assertNotIn('Emergency stop used', str(one.content))
        self.assertIn('Emergency stop used', str(every.content))
        self.assertIn('install', every.needs)

    def test_a_template_of_another_customer_does_not_exist_here(self):
        row = ReportTemplate.objects.create(organization=self.other, name='Theirs', intro='Private', blocks=[{'dataset': 'findings'}])
        shared = ReportTemplate.objects.create(name='Ours', blocks=[{'dataset': 'findings'}])
        self.assertIsNone(builder.plan_for(f't{row.pk}', self.org))
        self.assertEqual(self.client.get(self.url('report_new', self.org.pk, f't{row.pk}')).status_code, 404)
        for org in (self.org, None):
            with self.assertRaises(ValidationError):
                reports.make(self.root, f't{row.pk}', org)
        self.assertTrue(reports.make(self.root, f't{row.pk}', self.other) and reports.make(self.root, f't{shared.pk}', self.org))

    def test_a_block_with_only_internal_columns_is_left_out_for_the_customer(self):
        self.finding()
        for columns in (['Assigned to'], ['Customer', 'Assigned to']):
            row = ReportTemplate.objects.create(organization=self.org, name='T', blocks=[{'dataset': 'findings', 'columns': columns}])
            made = reports.make(self.root, f't{row.pk}', self.org, audience='customer')
            self.assertFalse([s for s in made.content['sections'] if s.get('tables')])

    def test_nothing_is_made_or_sent_for_a_customer_that_is_switched_off(self):
        finding, made = self.finding(), reports.make(self.root, 'r1', self.org)
        schedule = ReportSchedule.objects.create(organization=self.org, owner=self.root, source_key='r1', every='monthly',
                                                 next_on=timezone.localdate())
        self.assertTrue(distribution.path_for(self.root, made))
        ScopeSwitch.objects.filter(organization=self.org).update(enabled=False)
        with self.assertRaises(PermissionDenied):
            reports.make(self.root, 'r1', self.org)
        reports.run_schedules()
        schedule.refresh_from_db()
        self.assertIn('off for this customer', schedule.last_result)
        self.assertEqual(CryptoReport.objects.count(), 1)
        self.assertEqual(distribution.path_for(self.root, made), '')
        with mock.patch.object(remediation, '_service_desk', return_value=True), self.assertRaises(PermissionDenied):
            remediation.make_ticket(self.org, [finding], self.root)

    def test_authorizations_in_a_report_need_their_own_permission(self):
        user = self.technician('crypto_view', 'crypto_view_findings', 'crypto_generate_reports')
        with self.assertRaises(PermissionDenied):
            reports.make(user, 'r121', self.org)

    def test_a_site_report_says_that_figures_cover_the_customer(self):
        from crypto_security.reporting.base import Scope, make_table
        self.assertIn('whole customer', make_table('figures', Scope([self.org], asset_ids=set())).text)
        self.assertEqual(make_table('figures', Scope([self.org])).text, '')

    # --- settings ---

    def form(self, **changes):
        from crypto_security.forms import SettingsForm
        conf = CryptoSecuritySettings.get()
        data = {name: getattr(conf, name) for name in SettingsForm.Meta.fields}
        return {k: v for k, v in {**data, 'escalate_to': '', **changes}.items() if v is not None and v is not False}

    def test_saving_settings_never_lifts_an_emergency_stop(self):
        from crypto_security import views, views_care
        for module, url, data in ((views, 'settings', self.form(max_exception_days=30)),
                                  (views_care, 'retention', {'keep_snapshots_days': 1000, 'keep_findings_days': 1000,
                                                             'keep_reports_days': 1000, 'keep_imports_days': 300})):
            CryptoSecuritySettings.objects.update(suspended_at=None)
            form_class = views.SettingsForm if module is views else views_care.RetentionForm
            valid = form_class.is_valid

            def stopped_meanwhile(form, valid=valid):
                CryptoSecuritySettings.objects.update(suspended_at=self.now)
                return valid(form)
            with self.subTest(url), mock.patch.object(form_class, 'is_valid', stopped_meanwhile):
                self.assertRedirects(self.client.post(self.url(url), data), self.url(url))
                self.assertIsNotNone(CryptoSecuritySettings.get().suspended_at)
        self.assertEqual(CryptoSecuritySettings.get().max_exception_days, 30)
        self.assertEqual(CryptoSecuritySettings.get().keep_imports_days, 300)

    def test_a_weaker_safeguard_needs_the_password(self):
        CryptoSecuritySettings.objects.update(two_person_approval=True, max_authorization_days=60)
        for changes in ({'two_person_approval': False}, {'max_authorization_days': 90}):
            self.client.logout()
            self.client.force_login(self.root)
            self.client.post(self.url('settings'), self.form(**changes))
            conf = CryptoSecuritySettings.get()
            self.assertEqual((conf.two_person_approval, conf.max_authorization_days), (True, 60))
        self.client.post(self.url('settings'), self.form(max_authorization_days=30))
        self.assertEqual(CryptoSecuritySettings.get().max_authorization_days, 30)
        self.client.post(self.url('settings'), {**self.form(two_person_approval=False), 'confirm_password': 'pw-root-1'})
        self.assertFalse(CryptoSecuritySettings.get().two_person_approval)

    # --- files ---

    def test_a_key_inside_a_spreadsheet_is_refused(self):
        book, out = Workbook(), io.BytesIO()
        book.active.append(['algorithm', 'category', 'component'])
        book.active.append(['RSA-2048', 'vpn', '-----BEGIN PRIVATE KEY----- MIIE'])
        book.save(out)
        self.assertNotIn(b'BEGIN PRIVATE', out.getvalue())
        with self.assertRaises(importing.FileRefused):
            importing.begin(self.org, self.root, 'x.xlsx', out.getvalue(), {})
        self.assertFalse(ImportRun.objects.exists())

    def test_a_running_import_cannot_be_discarded(self):
        run = importing.begin(self.org, self.root, 'x.csv', b'algorithm,category\nRSA-2048,vpn\n', {})
        ImportRun.objects.filter(pk=run.pk).update(status=ImportRun.RUNNING)
        self.assertFalse(importing.drop(run, ImportRun.DISCARDED))
        self.assertEqual(ImportRun.objects.get().status, ImportRun.RUNNING)
        self.assertTrue(importing.reopen(ImportRun.objects.get()))

    # --- evidence ---

    def test_silence_about_the_storage_ends_no_finding(self):
        from mdm.models import MdmConnection, MdmDevice
        phones = MdmConnection.objects.create(name='Phones')
        device = MdmDevice.objects.create(connection=phones, organization=self.org, provider_id='1', name='Phone', platform='ios',
                                          os_version='26.1', encrypted=False)
        scope = self.approved(source='mdm', all_assets=True, categories=['endpoints'])
        collect.collect(scope)
        snapshots.assess(self.org)
        row = Finding.objects.get(algorithm_name=collect.NONE)
        MdmDevice.objects.filter(pk=device.pk).update(encrypted=None)
        collect.collect(scope)
        snapshots.assess(self.org)
        row.refresh_from_db()
        self.assertTrue(row.is_open)

    def test_an_old_file_that_says_not_in_use_settles_nothing(self):
        row = self.finding()
        old = self.now - timedelta(days=700)
        record = row.impacts.get().record
        record.observations.update(state='disabled', last_seen_at=old, fresh_until=old)
        snapshots.assess(self.org)
        row.refresh_from_db()
        self.assertTrue(row.is_open)
        record.observations.update(fresh_until=self.now + timedelta(days=9))
        snapshots.assess(self.org)
        row.refresh_from_db()
        self.assertEqual(row.status, 'resolved')
        record.observations.update(fresh_until=old)
        snapshots.assess(self.org)
        row.refresh_from_db()
        self.assertEqual((row.status, Finding.objects.count()), ('resolved', 1))

    # --- findings, projects ---

    def test_assigning_keeps_an_exception_approved_meanwhile(self):
        before = self.finding()
        asker = User.objects.create_superuser('second-boss', password='x')
        day = timezone.localdate() + timedelta(days=30)
        exceptions.decide(exceptions.ask(before, asker, justification='x', risk_description='x', responsible_owner='x', expires_on=day),
                          self.root, True)
        findings.assign(before, self.root, self.root)      # read before the exception
        row = Finding.objects.get()
        self.assertEqual((row.status, row.assignee), ('accepted_risk', self.root))

    def test_a_budget_reaches_a_project_only_through_someone_who_may_see_it(self):
        self.finding()
        plan = MigrationPlan.objects.create(organization=self.org, name='Move', budget=Decimal(900))
        plans.approve(plan, self.root)
        with mock.patch.object(remediation, 'can_create', return_value=True):
            CryptoSecuritySettings.objects.update(costs_enabled=False)
            self.assertIsNone(remediation.make_project(plan, self.root)[0].budget_amount)

    def test_the_readiness_page_names_assets_only_with_the_inventory_permission(self):
        self.finding()
        page = self.url('readiness', self.org.pk)
        self.assertContains(self.client.get(page), self.asset.name)
        self.client.force_login(self.technician('crypto_view', 'crypto_view_findings'))
        self.assertNotContains(self.client.get(page), self.asset.name)

    # --- deleting ---

    def test_a_customer_with_evidence_can_be_deleted_and_one_on_hold_not(self):
        org = Organization.objects.create(name='Leaving', slug='leaving')
        turn_on(org)
        self.approved(organization=org, all_assets=True)
        store(org, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', None, 'VPN')], source='import')
        snapshots.assess(org)
        ScopeSwitch.objects.filter(organization=org).update(on_hold=True)
        with self.assertRaises(ProtectedError), transaction.atomic():
            org.delete()
        page = self.client.post(f'/accounts/organizations/{org.pk}/delete/', follow=True)
        self.assertContains(page, 'is on hold')
        ScopeSwitch.objects.filter(organization=org).update(on_hold=False)
        org.delete()
        self.assertFalse(Organization.objects.filter(slug='leaving').exists())

    def test_a_shared_report_with_a_customer_on_hold_is_kept(self):
        shared = reports.make(self.root, 'r4')
        ScopeSwitch.objects.filter(organization=self.other).update(on_hold=True)
        ScopeSwitch.objects.filter(organization=self.org).update(enabled=False)
        with self.assertRaises(ValidationError):
            retention.remove_customer(self.org)
        CryptoReport.objects.update(created_at=self.now - timedelta(days=3000))
        retention.clean(self.now)
        self.assertTrue(CryptoReport.objects.filter(pk=shared.pk).exists())
        ScopeSwitch.objects.filter(organization=self.other).update(on_hold=False)
        retention.remove_customer(self.org)
        self.assertFalse(CryptoReport.objects.filter(pk=shared.pk).exists())
