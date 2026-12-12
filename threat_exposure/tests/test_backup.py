"""118.12 Backup and disaster recovery: capture, pre-fill from backup
monitoring and Customer 360 (fresh, stale and disconnected sources), backup
job success kept apart from restore tests, recovery gaps, the
no-recoverable-backups override, unknown / not applicable rules, category
not applicable with approval, permissions and customer isolation."""
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, Service
from audit.models import AuditLog
from backup_monitoring.models import (AssetBackupCoverage, BackupConnection, BackupJob, ProtectedSystem,
                                      RestoreTest)
from customer360.models import BackupPlan
from threat_exposure import applicability
from threat_exposure.models import (BackupSystemRecord, CategoryApplicabilityDecision, ControlAssessment, Observation)
from threat_exposure.resilience import backup, capture, engine_applicability
from threat_exposure.scoring import constants as C

from .resilience_helpers import ResilienceBase, engine_result, make_tech, override_keys, set_system

RECOVERABLE = 'backup-recoverable-backups-for-critical-systems'


class _BackupBase(ResilienceBase):
    def setUp(self):
        super().setUp()
        self.server = Asset.objects.create(organization=self.a, name='SRV-1', asset_type='server')
        self.server_b = Asset.objects.create(organization=self.b, name='B-SRV', asset_type='server')

    def plan(self, *assets, hours=24, **kw):
        p = BackupPlan.objects.create(organization=self.a, name='Nightly', provider_name='restic',
                                      expected_frequency_hours=hours, **kw)
        p.protected_assets.set(assets)
        return p

    def job(self, asset, *, status='success', success_ago_h=1, conn=None):
        conn = conn or BackupConnection.objects.create(organization=self.a, provider='restic', name='restic',
                                                       last_poll_at=timezone.now())
        system = ProtectedSystem.objects.create(connection=conn, customer=self.a, asset=asset, name=asset.name,
                                                external_id=f'sys-{asset.pk}-{conn.pk}')
        now = timezone.now()
        return BackupJob.objects.create(connection=conn, organization=self.a, system=system,
                                        external_id=f'job-{asset.pk}-{conn.pk}', name=f'{asset.name} job',
                                        last_run_at=now - timedelta(minutes=30), last_status=status,
                                        last_success_at=now - timedelta(hours=success_ago_h))

    def suggestion(self, key, org=None):
        return next((s for s in backup.suggestions(org or self.a) if s.control_key == key), None)

    def row(self, asset):
        rows, _t = backup.system_rows(self.a)
        return next(r for r in rows if r.asset == asset)


class BackupJobVersusRestoreTestTests(_BackupBase):
    def test_successful_backup_job_is_not_a_restore_test(self):
        self.plan(self.server)
        self.job(self.server)
        row = self.row(self.server)
        self.assertEqual(row.job_state, 'ok')
        self.assertEqual(row.coverage_state, 'covered')
        self.assertEqual(row.restore_result, 'unknown')
        self.assertEqual(row.recoverable, 'unknown')
        self.assertEqual(self.suggestion('backup-recent-successful-backup').state, 'verified_effective')
        self.assertIsNone(self.suggestion('backup-restore-tested-recently'))
        self.assertIsNone(self.suggestion('backup-restore-test-succeeded'))
        self.assertIsNone(self.suggestion(RECOVERABLE))
        self.assertIn('No restore test on record', dict((r.asset.name, rs) for r, rs in backup.gaps([row]))['SRV-1'])

    def test_passing_restore_test_confirms_recoverable(self):
        self.plan(self.server)
        job = self.job(self.server)
        RestoreTest.objects.create(organization=self.a, system=job.system, tested_on=date.today(), result='passed')
        row = self.row(self.server)
        self.assertEqual((row.job_state, row.restore_result, row.recoverable), ('ok', 'passed', 'yes'))
        self.assertEqual(self.suggestion('backup-restore-test-succeeded').state, 'verified_effective')
        self.assertEqual(self.suggestion(RECOVERABLE).state, 'verified_effective')

    def test_failed_restore_with_green_backups_is_not_recoverable(self):
        self.plan(self.server)
        job = self.job(self.server)
        RestoreTest.objects.create(organization=self.a, system=job.system, tested_on=date.today(), result='failed')
        row = self.row(self.server)
        self.assertEqual(row.job_state, 'ok')
        self.assertEqual(row.recoverable, 'no')
        self.assertEqual(self.suggestion('backup-recent-successful-backup').state, 'verified_effective')
        self.assertEqual(self.suggestion(RECOVERABLE).state, 'failed')

    def test_overdue_restore_test(self):
        self.plan(self.server)
        job = self.job(self.server)
        RestoreTest.objects.create(organization=self.a, system=job.system,
                                   tested_on=date.today() - timedelta(days=400), result='passed')
        row = self.row(self.server)
        self.assertTrue(row.restore_overdue)
        self.assertEqual(row.recoverable, 'unknown')
        self.assertEqual(self.suggestion('backup-restore-tested-recently').state, 'missing')


class BackupPrefillFreshnessTests(_BackupBase):
    def test_stale_connection_never_counts_as_healthy(self):
        conn = BackupConnection.objects.create(organization=self.a, provider='pbs', name='pbs',
                                               base_url='https://pbs.example.com:8007', last_poll_status='ok',
                                               last_poll_at=timezone.now() - timedelta(hours=6))
        self.plan(self.server)
        self.job(self.server, conn=conn)
        row = self.row(self.server)
        self.assertEqual(row.job_state, 'stale')
        self.assertNotEqual(row.coverage_state, 'covered')
        s = self.suggestion('backup-recent-successful-backup')
        self.assertFalse(s.source_connected)
        capture.apply_suggestions(self.su, self.a, backup.suggestions(self.a), area='backup')
        ca = ControlAssessment.objects.get(organization=self.a, control__key='backup-recent-successful-backup')
        self.assertEqual(ca.provenance, 'integration_observed')
        self.assertEqual(ca.display_state, 'stale')
        self.assertFalse(ca.to_control_result().source_connected)

    def test_disconnected_connection(self):
        conn = BackupConnection.objects.create(organization=self.a, provider='restic', name='off', active=False,
                                               last_poll_at=timezone.now())
        self.plan(self.server)
        self.job(self.server, conn=conn)
        self.assertFalse(self.suggestion('backup-recent-successful-backup').source_connected)
        self.assertEqual(self.row(self.server).job_state, 'stale')

    def test_failed_job(self):
        self.plan(self.server)
        self.job(self.server, status='failed', success_ago_h=60)
        self.assertEqual(self.suggestion('backup-no-failed-backups').state, 'failed')
        self.assertEqual(self.suggestion('backup-recent-successful-backup').state, 'failed')

    def test_nothing_known_stays_unknown(self):
        lonely = self.b
        self.assertEqual(backup.suggestions(lonely), [])
        rows, _t = backup.system_rows(lonely)
        self.assertEqual([r.coverage_state for r in rows], ['unknown'])
        self.assertEqual([r.recoverable for r in rows], ['unknown'])
        self.assertIsNone(self.suggestion(RECOVERABLE, lonely))

    def test_plan_flags_and_record_answers(self):
        self.plan(self.server, immutable=True, encrypted=False)
        s = self.suggestion('backup-immutable-backups')
        self.assertEqual(s.state, 'enabled_unverified')
        self.assertEqual(s.provenance, 'manual')
        self.assertEqual(self.suggestion('backup-backup-encryption').state, 'missing')
        BackupSystemRecord.objects.create(organization=self.a, asset=self.server, encrypted=True)
        self.assertEqual(self.suggestion('backup-backup-encryption').state, 'enabled_unverified')

    def test_apply_keeps_answers_a_person_entered(self):
        self.plan(self.server)
        self.job(self.server)
        ctl = self.control('backup-recent-successful-backup')
        capture.save_answer(self.su, self.a, ctl, 'customer', None,
                            {'state': 'partially_implemented', 'evidence_summary': 'checked'})
        written, skipped = capture.apply_suggestions(self.su, self.a, backup.suggestions(self.a), area='backup')
        self.assertIn('backup-recent-successful-backup', [s.control_key for s in skipped])
        ca = ControlAssessment.objects.get(organization=self.a, control=ctl)
        self.assertEqual((ca.state, ca.provenance), ('partially_implemented', 'manual'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_control_prefilled').exists())
        # Applying again rewrites only the rows the pre-fill wrote.
        written2, _s = capture.apply_suggestions(self.su, self.a, backup.suggestions(self.a), area='backup')
        self.assertEqual({c.pk for c in written}, {c.pk for c in written2})

    def test_application_coverage_from_dependent_assets(self):
        app = Service.objects.create(organization=self.a, name='ERP', criticality='critical')
        from assets.models import Relationship
        Relationship.objects.create(organization=self.a, source_type='service', source_id=app.pk,
                                    target_type='asset', target_id=self.server.pk, relation_type='depends')
        self.plan(self.server)
        self.job(self.server)
        rows, _t = backup.system_rows(self.a)
        app_row = next(r for r in rows if r.application == app)
        self.assertEqual(app_row.coverage_state, 'covered')


class RecoverableOverrideTests(_BackupBase):
    def test_confirmed_unprotected_critical_system_triggers_override(self):
        BackupSystemRecord.objects.create(organization=self.a, asset=self.server, coverage='not_covered',
                                          recovery_gap='No backup agent installed.')
        s = self.suggestion(RECOVERABLE)
        self.assertEqual(s.state, 'missing')
        capture.apply_suggestions(self.su, self.a, [s], area='backup')
        result = engine_result(self.a)
        self.assertIn(C.OVERRIDE_NO_RECOVERABLE_BACKUPS, override_keys(result))
        self.assertGreaterEqual(result.residual, 85)
        gaps = dict((r.asset.name, reasons) for r, reasons in backup.gaps(backup.system_rows(self.a)[0]))
        self.assertIn('No backup agent installed.', gaps['SRV-1'])

    def test_backup_module_decision_counts(self):
        AssetBackupCoverage.objects.create(asset=self.server, organization=self.a, decision='not_protected')
        self.assertEqual(self.suggestion(RECOVERABLE).state, 'missing')

    def test_unknown_never_triggers(self):
        ctl = self.control(RECOVERABLE)
        ControlAssessment.objects.create(organization=self.a, control=ctl, state='unknown')
        self.assertNotIn(C.OVERRIDE_NO_RECOVERABLE_BACKUPS, override_keys(engine_result(self.a)))

    def test_not_covered_needs_a_gap(self):
        from django.core.exceptions import ValidationError
        rec = BackupSystemRecord(organization=self.a, asset=self.server, coverage='not_covered')
        with self.assertRaises(ValidationError):
            rec.full_clean()


class BackupCaptureTests(_BackupBase):
    def url(self, key, org=None, scope='customer'):
        return reverse('threat_exposure:resilience_control_edit', args=[(org or self.a).pk, 'backup', key]) + \
            f'?scope={scope}'

    def test_capture_writes_answer_observation_and_audit(self):
        r = self.client.post(self.url('backup-immutable-backups'), {
            'state': 'enabled_unverified', 'evidence_source': 'technician', 'evidence_summary': 'Object lock on',
            'scope': 'customer'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        ca = ControlAssessment.objects.get(organization=self.a, control__key='backup-immutable-backups')
        self.assertEqual((ca.state, ca.provenance, ca.evidence_summary), ('enabled_unverified', 'manual',
                                                                         'Object lock on'))
        self.assertTrue(Observation.objects.filter(control_assessment=ca, source='manual').exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_control_answered').exists())

    def test_unknown_always_allowed(self):
        r = self.client.post(self.url('backup-offline-backups'), {'state': 'unknown', 'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 302)

    def test_not_applicable_needs_justification(self):
        r = self.client.post(self.url('backup-microsoft-365-backups'), {'state': 'not_applicable',
                                                                       'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())
        r = self.client.post(self.url('backup-microsoft-365-backups'), {
            'state': 'not_applicable', 'evidence_source': 'technician', 'justification': 'No Microsoft 365 tenant.'})
        self.assertEqual(r.status_code, 302)
        ca = ControlAssessment.objects.get(organization=self.a)
        self.assertEqual(ca.not_applicable_by, self.su)

    def test_coverage_numbers_validated(self):
        r = self.client.post(self.url('backup-critical-application-coverage'), {
            'state': 'partially_implemented', 'evidence_source': 'technician', 'coverage_numerator': 5,
            'coverage_denominator': 3})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())

    def test_verify_needs_permission(self):
        l1 = make_tech('res-l1', 'tech_l1')
        self.login(l1)
        self.client.post(self.url('backup-offsite-backups'), {'state': 'enabled_unverified',
                                                             'evidence_source': 'technician', 'verify': 'on'})
        self.assertEqual(ControlAssessment.objects.get(organization=self.a).provenance, 'manual')
        l2 = make_tech('res-l2', 'tech_l2')
        self.login(l2)
        self.client.post(self.url('backup-offsite-backups'), {'state': 'verified_effective',
                                                             'evidence_source': 'technician', 'verify': 'on'})
        ca = ControlAssessment.objects.get(organization=self.a)
        self.assertEqual((ca.provenance, ca.verified_by), ('technician_verified', l2))

    def test_reader_cannot_write(self):
        auditor = make_tech('res-aud', 'auditor')
        self.login(auditor)
        self.assertEqual(self.client.get(self.url('backup-offsite-backups')).status_code, 200)
        r = self.client.post(self.url('backup-offsite-backups'), {'state': 'missing', 'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 403)
        r = self.client.post(reverse('threat_exposure:resilience_prefill', args=[self.a.pk, 'backup']))
        self.assertEqual(r.status_code, 404)  # require_org_perm hides what the user may not change

    def test_control_of_another_area_is_404(self):
        r = self.client.get(reverse('threat_exposure:resilience_control_edit',
                                    args=[self.a.pk, 'backup', 'monitoring-siem']))
        self.assertEqual(r.status_code, 404)

    def test_system_record_form(self):
        r = self.client.post(reverse('threat_exposure:backup_system_new', args=[self.a.pk]), {
            'asset': self.server.pk, 'backup_owner': 'msp', 'backup_product': 'restic', 'criticality': '',
            'immutable': 'true', 'manual_backup_state': 'unknown', 'manual_restore_result': 'unknown',
            'dr_test_result': 'unknown', 'coverage': 'covered', 'rpo_minutes': 60, 'rto_minutes': 240})
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        rec = BackupSystemRecord.objects.get(organization=self.a)
        self.assertTrue(rec.immutable)
        self.assertEqual(rec.rpo_minutes, 60)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_backup_system_saved').exists())
        # Another customer's asset is refused.
        r = self.client.post(reverse('threat_exposure:backup_system_new', args=[self.a.pk]), {
            'asset': self.server_b.pk, 'backup_owner': 'msp', 'manual_backup_state': 'unknown',
            'manual_restore_result': 'unknown', 'dr_test_result': 'unknown', 'coverage': 'unknown'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(BackupSystemRecord.objects.count(), 1)

    def test_page_renders(self):
        self.plan(self.server)
        self.job(self.server)
        r = self.client.get(reverse('threat_exposure:backup_home', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'SRV-1')
        self.assertContains(r, 'Last restore test')
        self.assertContains(r, 'data-control="backup-recoverable-backups-for-critical-systems"')


class BackupIsolationTests(_BackupBase):
    def test_scoped_technician_never_sees_other_customer(self):
        tech = make_tech('res-scoped', 'tech_l2', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:backup_home', args=[self.a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('threat_exposure:backup_home', args=[self.b.pk])).status_code, 404)
        rec_b = BackupSystemRecord.objects.create(organization=self.b, asset=self.server_b)
        # Another customer's record through this customer's URL is a 404.
        r = self.client.get(reverse('threat_exposure:backup_system_edit', args=[self.a.pk, rec_b.pk]))
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse('threat_exposure:backup_system_edit', args=[self.b.pk, rec_b.pk]))
        self.assertEqual(r.status_code, 404)

    def test_other_customers_monitoring_never_counts(self):
        self.plan(self.server)
        conn = BackupConnection.objects.create(organization=self.b, provider='restic', name='b',
                                               last_poll_at=timezone.now())
        system = ProtectedSystem.objects.create(connection=conn, customer=self.b, asset=self.server, name='x',
                                                external_id='x')
        RestoreTest.objects.create(organization=self.b, system=system, tested_on=date.today(), result='failed')
        row = self.row(self.server)
        self.assertEqual(row.restore_result, 'unknown')

    def test_module_off_hides_pages(self):
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.client.get(reverse('threat_exposure:backup_home', args=[self.a.pk])).status_code, 404)


class CategoryNotApplicableTests(_BackupBase):
    def test_request_and_second_person_approval(self):
        l2 = make_tech('res-na-l2', 'tech_l2')
        mgr = make_tech('res-na-mgr', 'service_manager')
        with self.assertRaises(Exception):
            applicability.request_na(l2, self.a, 'physical', '   ')
        row = applicability.request_na(l2, self.a, 'physical', 'Fully remote company, no premises.')
        self.assertEqual(engine_applicability(self.a), ())
        from django.core.exceptions import PermissionDenied
        with self.assertRaises(PermissionDenied):
            applicability.decide(l2, row, 'approve')
        applicability.decide(mgr, row, 'approve')
        out = engine_applicability(self.a)
        self.assertEqual([(a.category, a.applicable) for a in out], [('physical', False)])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_category_na_approved').exists())
        applicability.decide(l2, row, 'revoke')
        self.assertEqual(engine_applicability(self.a), ())
        self.assertEqual(CategoryApplicabilityDecision.objects.count(), 1)

    def test_self_approval_refused(self):
        mgr = make_tech('res-na-self', 'service_manager')
        row = applicability.request_na(mgr, self.a, 'backup', 'No systems at all.')
        from django.core.exceptions import PermissionDenied
        with self.assertRaises(PermissionDenied):
            applicability.decide(mgr, row, 'approve')

    def test_page_request(self):
        r = self.client.post(reverse('threat_exposure:resilience_category_na', args=[self.a.pk, 'backup', 'backup']),
                             {'action': 'request', 'justification': 'Customer keeps no data on premises.'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CategoryApplicabilityDecision.objects.get(organization=self.a).status, 'pending')
        r = self.client.post(reverse('threat_exposure:resilience_category_na',
                                     args=[self.a.pk, 'backup', 'identity']), {'action': 'request',
                                                                               'justification': 'x'})
        self.assertEqual(r.status_code, 404)
