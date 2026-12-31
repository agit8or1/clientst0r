from datetime import timedelta

from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from crypto_security import health, reports, retention, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoRecord,
    CryptoReport,
    CryptoSecuritySettings,
    Finding,
    ImportRun,
    Observation,
    ScopeSwitch,
    Snapshot,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

DAY = timedelta(days=1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CareTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, self.other)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        self.now = timezone.now()

    def seen(self, algorithm, day, state='enabled', component='VPN'):
        store(self.org, [Fact('vpn', algorithm, 'key_establishment', state, 'high', self.asset, component, observed_at=day)],
              source='import')

    def test_old_evidence_goes_but_what_counts_now_stays(self):
        self.seen('RSA-1024', self.now - 900 * DAY, 'supported')
        self.seen('RSA-1024', self.now)
        self.assertEqual(Observation.objects.count(), 2)
        self.assertEqual(retention.preview(self.now), [('Alder', {'Older evidence': 1})])
        self.assertEqual(Observation.objects.count(), 2)
        self.assertEqual(retention.clean(self.now), {'evidence': 1})
        self.assertEqual(CryptoRecord.objects.get().current, Observation.objects.get())

    def test_a_record_an_open_finding_rests_on_is_never_deleted(self):
        self.seen('RSA-1024', self.now - 900 * DAY)
        self.seen('AES-256', self.now - 900 * DAY, component='Other')
        snapshots.assess(self.org, self.now)
        kept = set(CryptoRecord.objects.filter(pk__in=Finding.objects.exclude(status__in=Finding.CLOSED).values('impacts__record')))
        retention.clean(self.now)
        self.assertEqual(set(CryptoRecord.objects.all()), kept)
        Finding.objects.update(status='not_applicable')
        retention.clean(self.now)
        self.assertFalse(CryptoRecord.objects.exists())

    def test_assessments_are_thinned_to_one_a_month(self):
        for age in (1, 2, 200, 201, 2000):
            snapshots.take(self.org, self.now - age * DAY)
        days = {row.taken_at.date() for row in Snapshot.objects.all()}
        self.assertEqual(len(days), 5)
        retention.clean(self.now)
        left = [(self.now - row.taken_at).days for row in Snapshot.objects.all()]
        self.assertEqual(left[:2], [1, 2])
        self.assertIn(200, left)
        self.assertNotIn(2000, left)

    def test_a_report_the_customer_can_still_open_stays(self):
        old, open_ = (reports.make(self.root, 'r1', self.org, audience='customer') for _ in range(2))
        reports.publish(open_, self.root)
        CryptoReport.objects.update(created_at=self.now - 2000 * DAY)
        ImportRun.objects.create(organization=self.org, source='import', filename='a', sha256='x', status='queued')
        ImportRun.objects.update(created_at=self.now - 2000 * DAY)
        self.assertEqual(retention.clean(self.now), {'reports': 1})
        self.assertEqual(CryptoReport.objects.get(), open_)
        self.assertNotEqual(old, open_)

    def test_it_runs_once_a_day_only_when_switched_on_and_never_on_hold(self):
        reports.make(self.root, 'r1', self.org)
        CryptoReport.objects.update(created_at=self.now - 2000 * DAY)
        self.assertEqual(retention.run(self.now), 0)
        CryptoSecuritySettings.objects.update(cleanup_enabled=True)
        ScopeSwitch.objects.filter(organization=self.org).update(on_hold=True)
        self.assertEqual((retention.preview(self.now), retention.run(self.now)), ([], 0))
        ScopeSwitch.objects.update(on_hold=False)
        self.assertEqual(retention.run(self.now), 0)
        self.assertEqual(retention.run(self.now + DAY), 1)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='crypto_retention_run').exists())

    def test_every_table_with_a_customer_is_covered(self):
        """A new model with a customer has to be added to the removal."""
        owned = {model for model in apps.get_app_config('crypto_security').get_models()
                 if any(field.name == 'organization' for field in model._meta.fields)}
        self.assertEqual(owned - {ScopeSwitch}, set(retention.OWNED))

    def delete(self, **data):
        return self.client.post(self.url('customer_data', self.org.pk), {'name': 'Alder', 'confirm_password': 'pw-root-1', **data})

    def test_removing_a_customer(self):
        self.seen('RSA-1024', self.now)
        snapshots.assess(self.org)
        reports.make(self.root, 'r1', self.org)
        shared, foreign = reports.make(self.root, 'r4'), reports.make(self.root, 'r1', self.other)
        self.assertIn(self.org.pk, shared.organizations)
        self.delete()
        with self.assertRaises(ValidationError):
            retention.remove_customer(self.org)
        ScopeSwitch.objects.filter(organization=self.org).update(enabled=False, on_hold=True)
        self.delete()
        ScopeSwitch.objects.filter(organization=self.org).update(on_hold=False)
        for wrong in ({'name': 'alder'}, {'confirm_password': 'x'}):
            self.delete(**wrong)
        self.assertTrue(CryptoRecord.objects.exists())
        self.delete()
        self.assertEqual(retention.owned(self.org), [])
        self.assertEqual(list(CryptoReport.objects.all()), [foreign])
        self.assertFalse(Observation.objects.exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='crypto_customer_data_deleted').exists())
        self.asset.refresh_from_db()

    def test_pages(self):
        for name, args in (('retention', ()), ('health', ()), ('customer_data', (self.org.pk,))):
            self.assertEqual(self.client.get(self.url(name, *args)).status_code, 200, name)
        got = self.client.get(self.url('health_export'))
        self.assertNotContains(got, 'Alder')
        self.assertEqual(set(health.report()), {'Features', 'Work', 'Data', 'Policies'})
        keep = {'keep_snapshots_days': 400, 'keep_findings_days': 400, 'keep_reports_days': 400, 'keep_imports_days': 40}
        self.client.post(self.url('retention'), {**keep, 'cleanup_enabled': 'on'})
        self.assertFalse(CryptoSecuritySettings.get().cleanup_enabled)
        self.client.post(self.url('retention'), {**keep, 'cleanup_enabled': 'on', 'confirm_password': 'pw-root-1'})
        self.assertEqual((CryptoSecuritySettings.get().cleanup_enabled, CryptoSecuritySettings.get().keep_imports_days), (True, 40))
        self.assertContains(self.client.post(self.url('retention'), {**keep, 'keep_imports_days': 1}), 'text-danger')
        hold = self.url('customer_hold', self.org.pk)
        self.client.post(hold, {'action': 'hold'})
        self.client.post(hold, {'action': 'hold', 'reason': 'Dispute'})
        self.client.logout()      # a new session: the password was not confirmed recently
        self.client.force_login(self.root)
        self.client.post(hold, {'action': 'end'})
        self.assertTrue(ScopeSwitch.objects.get(organization=self.org).on_hold)
        self.client.post(hold, {'action': 'end', 'confirm_password': 'pw-root-1'})
        self.assertFalse(ScopeSwitch.objects.get(organization=self.org).on_hold)
        self.client.force_login(self.plain)
        for name, args in (('retention', ()), ('health', ()), ('health_export', ()), ('customer_data', (self.org.pk,))):
            self.assertIn(self.client.get(self.url(name, *args)).status_code, (403, 404), name)
