"""74.11 backup management: recovery points (PBS, Veeam, Comet; mocked HTTP),
retention compliance with stale labelling, restore requests (approval,
ticket, step-up, never a vendor call), restore test evidence and reminders,
the customer portal recovery report, customer isolation, and the invariant
that a successful backup never counts as a verified restore."""
import shutil
import tempfile
import time
from datetime import UTC, datetime, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.models import PSAApproval, Ticket
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed, grant_portal

from .alerts import evaluate_customers
from .models import (
    RR_APPROVED,
    RR_COMPLETED,
    RR_IN_PROGRESS,
    RR_PENDING,
    BackupAlert,
    BackupAlertPolicy,
    RecoveryPoint,
    RestoreRequest,
    RestoreTest,
)
from .providers import RecoveryPointInfo, RecoveryPointList
from .providers.comet import CometBackupProvider
from .providers.pbs import ProxmoxBackupServerProvider
from .providers.push import ResticProvider
from .providers.veeam import VeeamBackupProvider
from .recording import poll_connection, record_recovery_points
from .recovery import (
    last_verified_restore,
    points_summary,
    recovery_report,
    retention_check,
)
from .tests import (
    ROLE_MANAGE,
    ROLE_VIEW,
    make_job,
    make_pbs,
    make_push,
    make_staff,
    seed_psa,
)
from .tests_coverage import make_api_conn

NOW = int(time.time())


def fresh(conn):
    conn.last_poll_at, conn.last_poll_status = timezone.now(), 'ok'
    conn.save()
    return conn


def add_points(conn, system, job, ages_days, prefix='p'):
    now = timezone.now()
    for i, d in enumerate(ages_days):
        RecoveryPoint.objects.create(connection=conn, organization=system.customer, system=system, job=job,
                                     external_id=f'{prefix}{i}', point_at=now - timedelta(days=d), label=f'{prefix}{i}')


def login(user, fresh_auth=False):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if fresh_auth:
        from tech_access.protected import SESSION_KEY
        s[SESSION_KEY] = int(time.time())
    s.save()
    return c


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = Organization.objects.create(name='Rec A', slug='rec-a')
        cls.org_b = Organization.objects.create(name='Rec B', slug='rec-b')


# ---------------------------------------------------------------------------
# Providers (mocked HTTP)
# ---------------------------------------------------------------------------

class ProviderRecoveryPointTests(Base):
    def test_pbs_lists_each_snapshot_and_is_complete_only_when_every_store_was_read(self):
        conn = make_pbs(self.org_a)
        routes = {
            '/status/datastore-usage': [{'store': 'main', 'total': 10, 'used': 1}],
            '/admin/datastore/main/snapshots': [
                {'backup-type': 'vm', 'backup-id': '100', 'backup-time': NOW - 86400, 'size': 50,
                 'verification': {'state': 'ok'}, 'protected': True, 'comment': 'web01'},
                {'backup-type': 'vm', 'backup-id': '100', 'backup-time': NOW, 'size': 60}],
        }
        provider = ProxmoxBackupServerProvider(conn)
        with mock.patch.object(provider, '_get', side_effect=lambda path, params=None: routes[path]):
            listing = provider.list_recovery_points()
        self.assertTrue(listing.complete)
        self.assertEqual(len(listing.points), 2)
        first = next(p for p in listing.points if p.protected)
        self.assertEqual((first.job_external_id, first.system_external_id, first.verification_state, first.label),
                         ('main:vm/100', 'vm/100', 'ok', 'web01'))
        routes['/status/datastore-usage'].append({'store': 'gone', 'error': 'not mounted'})
        provider = ProxmoxBackupServerProvider(conn)
        with mock.patch.object(provider, '_get', side_effect=lambda path, params=None: routes[path]):
            self.assertFalse(provider.list_recovery_points().complete)

    def test_veeam_ties_points_to_jobs_through_backups(self):
        conn = make_api_conn(self.org_a, 'veeam')
        provider = VeeamBackupProvider(conn)
        pages = {
            '/api/v1/backups': {'data': [{'id': 'b1', 'jobId': 'job-1'}]},
            '/api/v1/restorePoints': {'data': [
                {'id': 'rp1', 'name': 'SRV01', 'platformName': 'VMware', 'creationTime': '2026-12-01T01:00:00Z',
                 'backupId': 'b1'},
                {'id': 'rp-bad', 'creationTime': None}]},
        }
        with mock.patch.object(provider, '_get', side_effect=lambda path, params=None: pages[path]):
            listing = provider.list_recovery_points()
        self.assertTrue(listing.complete)
        self.assertEqual([(p.external_id, p.job_external_id, p.label) for p in listing.points],
                         [('rp1', 'job-1', 'SRV01 (VMware)')])

    def test_comet_points_come_from_job_history_and_are_never_complete(self):
        conn = make_api_conn(None, 'comet')
        provider = CometBackupProvider(conn)
        self.assertIsNone(provider.list_recovery_points())   # job history not read yet
        jobs = [
            {'GUID': 'j1', 'Username': 'acme', 'Classification': 4001, 'Status': 5000, 'StartTime': NOW - 100,
             'EndTime': NOW - 50, 'SourceGUID': 'src1', 'DeviceID': 'dev1', 'SnapshotID': 'snap-1',
             'DestinationGUID': 'vault1'},
            {'GUID': 'j2', 'Username': 'acme', 'Classification': 4001, 'Status': 7002, 'StartTime': NOW - 40,
             'EndTime': NOW - 30, 'SourceGUID': 'src1', 'DeviceID': 'dev1', 'SnapshotID': 'snap-x'},
            {'GUID': 'j3', 'Username': 'acme', 'Classification': 4002, 'Status': 5000, 'StartTime': NOW - 20,
             'EndTime': NOW - 10, 'SourceGUID': 'src1', 'SnapshotID': 'snap-r'},
        ]
        with mock.patch.object(provider, '_call', return_value=jobs):
            provider.list_runs()
        listing = provider.list_recovery_points()
        self.assertFalse(listing.complete)
        self.assertEqual(listing.source, 'job_history')
        self.assertEqual([(p.external_id, p.job_external_id, p.system_external_id) for p in listing.points],
                         [('acme:vault1:snap-1', 'acme:src1', 'acme:dev1')])

    def test_push_providers_do_not_report_points(self):
        conn, _ = make_push(self.org_a)
        self.assertIsNone(ResticProvider(conn).list_recovery_points())


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------

class RecordingTests(Base):
    def setUp(self):
        self.conn = fresh(make_pbs(self.org_a))
        self.job = make_job(self.conn, 'main:vm/100')
        self.system = self.job.system

    def _listing(self, ids, complete=True, source='inventory'):
        return RecoveryPointList(points=[RecoveryPointInfo(
            external_id=i, point_at=timezone.now() - timedelta(days=n), job_external_id='main:vm/100')
            for n, i in enumerate(ids)], complete=complete, source=source)

    def test_complete_listing_replaces_and_drops_pruned_points(self):
        record_recovery_points(self.conn, self._listing(['a', 'b', 'c']))
        self.assertEqual(RecoveryPoint.objects.filter(system=self.system, organization=self.org_a).count(), 3)
        stats = record_recovery_points(self.conn, self._listing(['b', 'c', 'd']))
        self.assertEqual(stats['removed'], 1)
        self.assertEqual(sorted(RecoveryPoint.objects.values_list('external_id', flat=True)), ['b', 'c', 'd'])

    def test_partial_or_history_listing_never_removes(self):
        record_recovery_points(self.conn, self._listing(['a', 'b']))
        record_recovery_points(self.conn, self._listing(['c'], complete=False))
        record_recovery_points(self.conn, self._listing(['d'], complete=False, source='job_history'))
        self.assertEqual(RecoveryPoint.objects.count(), 4)
        self.assertEqual(RecoveryPoint.objects.get(external_id='d').source, 'job_history')

    def test_poll_records_points_and_a_listing_failure_keeps_the_poll(self):
        from .providers import ProviderError
        provider = mock.Mock(push=False)
        provider.list_repositories.return_value = []
        provider.list_jobs.return_value = []
        provider.list_runs.return_value = []
        provider.list_replications.return_value = []
        provider.server_info.return_value = {}
        provider.list_recovery_points.return_value = self._listing(['x1', 'x2'])
        with mock.patch('backup_monitoring.providers.get_backup_provider', return_value=provider):
            self.assertTrue(poll_connection(self.conn)['ok'])
        self.assertEqual(RecoveryPoint.objects.count(), 2)
        provider.list_recovery_points.side_effect = ProviderError('Veeam refused the restore point list.')
        with mock.patch('backup_monitoring.providers.get_backup_provider', return_value=provider):
            self.assertTrue(poll_connection(self.conn)['ok'])
        self.conn.refresh_from_db()
        self.assertIn('refused', self.conn.capabilities['recovery_points_error'])
        self.assertEqual(RecoveryPoint.objects.count(), 2)   # nothing concluded from a failed listing


# ---------------------------------------------------------------------------
# Retention compliance and stale labelling
# ---------------------------------------------------------------------------

class RetentionTests(Base):
    def setUp(self):
        self.conn = fresh(make_pbs(self.org_a))
        self.job = make_job(self.conn, 'j1')
        self.system = self.job.system
        self.system.customer = self.org_a
        self.system.save()

    def test_no_policy_by_default_and_policy_fields_off(self):
        policy = BackupAlertPolicy.for_org(self.org_a)
        self.assertIsNone(policy.retention_min_points)
        self.assertFalse(policy.restore_test_reminders or policy.portal_recovery_report
                         or policy.portal_restore_requests)
        add_points(self.conn, self.system, self.job, [0, 1])
        self.assertEqual(points_summary(self.system, policy)['state'], 'no_policy')

    def test_request_form_offers_points_of_the_chosen_system_only(self):
        from django.test import RequestFactory

        from .views_recovery import points_for_form
        other = make_job(self.conn, 'j2')
        add_points(self.conn, self.system, self.job, [0, 1])
        add_points(self.conn, other.system, other, [0], prefix='q')
        rf = RequestFactory()
        allp = RecoveryPoint.objects.all()
        self.assertEqual(points_for_form(rf.get('/'), allp).count(), 0)
        self.assertEqual(points_for_form(rf.get('/'), allp, self.system.pk).count(), 2)
        self.assertEqual(points_for_form(rf.post('/', {'system': str(other.system.pk)}), allp).count(), 1)
        self.assertEqual(points_for_form(rf.post('/', {'system': 'x'}), allp).count(), 0)

    def test_compliant_short_and_no_points(self):
        policy = BackupAlertPolicy(retention_min_points=3, retention_min_days=5)
        now = timezone.now()
        pts = [RecoveryPoint(point_at=now - timedelta(days=d)) for d in (0, 3, 7)]
        self.assertEqual(retention_check(pts, policy, now)[0], 'compliant')
        self.assertEqual(retention_check(pts[:2], policy, now)[0], 'short')
        self.assertEqual(retention_check([], policy, now)[0], 'no_points')
        add_points(self.conn, self.system, self.job, [0, 3, 7])
        BackupAlertPolicy.objects.create(organization=self.org_a, retention_min_points=3, retention_min_days=5)
        self.assertEqual(points_summary(self.system, BackupAlertPolicy.for_org(self.org_a))['state'], 'compliant')

    def test_stale_connection_is_never_compliant(self):
        add_points(self.conn, self.system, self.job, [0, 3, 7])
        self.conn.last_poll_at = timezone.now() - timedelta(days=2)
        self.conn.save()
        s = points_summary(self.system, BackupAlertPolicy(retention_min_points=1))
        self.assertEqual((s['state'], s['stale'], s['label']), ('stale', True, 'Stale data'))

    def test_push_provider_is_not_reported_never_no_points(self):
        conn, _ = make_push(self.org_a)
        fresh(conn)
        job = make_job(conn, 'push-1')
        s = points_summary(job.system, BackupAlertPolicy(retention_min_points=1))
        self.assertEqual(s['state'], 'not_reported')


# ---------------------------------------------------------------------------
# Invariant: backup success is never a verified restore
# ---------------------------------------------------------------------------

class VerifiedRestoreInvariantTests(Base):
    def test_backups_points_and_completed_requests_are_not_verified_restores(self):
        conn = fresh(make_pbs(self.org_a))
        job = make_job(conn, 'inv', runs=5)
        system = job.system
        system.customer = self.org_a
        system.save()
        add_points(conn, system, job, [0, 1, 2])
        rr = RestoreRequest.objects.create(organization=self.org_a, system=system, system_name=system.name,
                                           details='x', status=RR_COMPLETED)
        self.assertIsNone(last_verified_restore(self.org_a))
        self.assertEqual(RestoreTest.objects.count(), 0)
        report = recovery_report(self.org_a)
        self.assertIsNone(report['last_verified_restore'])
        self.assertIsNone(report['rows'][0]['last_verified'])
        RestoreTest.objects.create(organization=self.org_a, system=system, tested_on=timezone.localdate(),
                                   result='failed', restore_request=rr)
        self.assertIsNone(last_verified_restore(self.org_a))     # a failed test is shown as failed, not verified
        self.assertEqual(recovery_report(self.org_a)['rows'][0]['latest_test'].result, 'failed')
        RestoreTest.objects.create(organization=self.org_a, system=system, tested_on=timezone.localdate(),
                                   result='passed')
        self.assertIsNotNone(last_verified_restore(self.org_a))


# ---------------------------------------------------------------------------
# Restore test reminders
# ---------------------------------------------------------------------------

class RestoreReminderTests(Base):
    def setUp(self):
        self.conn = fresh(make_pbs(self.org_a))
        self.job = make_job(self.conn, 'rem', runs=3)
        self.system = self.job.system
        self.system.customer = self.org_a
        self.system.save()

    def _due(self):
        return BackupAlert.objects.filter(kind='restore_due', status__in=['open', 'acknowledged'])

    def test_off_by_default(self):
        evaluate_customers()
        self.assertFalse(self._due().exists())

    def test_due_when_never_tested_even_with_good_backups_then_cleared_by_a_test(self):
        BackupAlertPolicy.objects.create(organization=self.org_a, restore_test_reminders=True,
                                         restore_test_max_age_days=90)
        evaluate_customers()
        alert = self._due().get()
        self.assertEqual((alert.organization, alert.system), (self.org_a, self.system))
        evaluate_customers()
        self.assertEqual(self._due().count(), 1)    # deduplicated
        RestoreTest.objects.create(organization=self.org_a, system=self.system, result='passed',
                                   tested_on=timezone.localdate() - timedelta(days=200))
        evaluate_customers()
        self.assertEqual(self._due().count(), 1)    # an old test is still due
        RestoreTest.objects.create(organization=self.org_a, system=self.system, result='passed',
                                   tested_on=timezone.localdate())
        evaluate_customers()
        self.assertFalse(self._due().exists())


# ---------------------------------------------------------------------------
# Restore requests (staff)
# ---------------------------------------------------------------------------

def _forbid_vendor(*args, **kwargs):
    raise AssertionError('a restore request must never call the backup product')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RestoreRequestFlowTests(Base):
    def setUp(self):
        seed_psa()
        self.conn_a = fresh(make_pbs(self.org_a, 'ra'))
        self.conn_b = fresh(make_pbs(self.org_b, 'rb'))
        self.job_a = make_job(self.conn_a, 'ja')
        self.job_b = make_job(self.conn_b, 'jb')
        self.sys_a, self.sys_b = self.job_a.system, self.job_b.system
        add_points(self.conn_a, self.sys_a, self.job_a, [0, 1], prefix='a')
        add_points(self.conn_b, self.sys_b, self.job_b, [0], prefix='b')
        self.point_a = RecoveryPoint.objects.get(external_id='a1')
        self.point_b = RecoveryPoint.objects.get(external_id='b0')
        self.tech = make_staff('rr-tech', 'rr tech', scope_orgs=[self.org_a], **ROLE_VIEW)
        self.manager = make_staff('rr-mgr', 'rr mgr', scope_orgs=[self.org_a], **ROLE_MANAGE)
        self.approver = make_staff('rr-appr', 'rr appr', scope_orgs=[self.org_a], approve_backup_restore=True,
                                   **ROLE_MANAGE)
        self.approver_b = make_staff('rr-appr-b', 'rr appr b', scope_orgs=[self.org_b], approve_backup_restore=True,
                                     **ROLE_MANAGE)
        self.vendor_patches = [mock.patch('requests.Session.request', side_effect=_forbid_vendor),
                               mock.patch('backup_monitoring.providers._http.request', side_effect=_forbid_vendor),
                               mock.patch('backup_monitoring.providers.get_backup_provider',
                                          side_effect=_forbid_vendor)]
        for p in self.vendor_patches:
            p.start()
            self.addCleanup(p.stop)

    def _create(self, user=None, **extra):
        data = {'system': self.sys_a.pk, 'recovery_point': self.point_a.pk, 'scope': 'files', 'target': 'alternate',
                'details': 'Restore D:\\Shares\\Finance from yesterday'}
        data.update(extra)
        return login(user or self.tech).post(reverse('backup_monitoring:restore_request_create'), data)

    def test_full_flow_records_approves_and_never_calls_the_vendor(self):
        r = self._create()
        self.assertEqual(r.status_code, 302)
        rr = RestoreRequest.objects.get()
        self.assertEqual((rr.organization, rr.system, rr.recovery_point, rr.status, rr.requested_via),
                         (self.org_a, self.sys_a, self.point_a, RR_PENDING, 'staff'))
        self.assertIsNotNone(rr.ticket)
        self.assertEqual(rr.ticket.organization, self.org_a)
        approval = PSAApproval.objects.get(object_type='backup_monitoring.RestoreRequest', object_id=rr.pk)
        self.assertEqual((approval.status, approval.related_ticket_id), ('pending', rr.ticket_id))
        decide = reverse('backup_monitoring:restore_request_decide', args=[rr.pk])
        # Without step-up the decision is refused.
        login(self.approver).post(decide, {'decision': 'approve'})
        rr.refresh_from_db()
        self.assertEqual(rr.status, RR_PENDING)
        login(self.approver, fresh_auth=True).post(decide, {'decision': 'approve', 'note': 'ok'})
        rr.refresh_from_db()
        approval.refresh_from_db()
        self.assertEqual((rr.status, rr.decided_by, approval.status), (RR_APPROVED, self.approver, 'approved'))
        progress = reverse('backup_monitoring:restore_request_advance', args=[rr.pk])
        self.assertEqual(login(self.tech).post(progress, {'action': 'start'}).status_code, 403)
        c = login(self.manager)
        c.post(progress, {'action': 'start'})
        rr.refresh_from_db()
        self.assertEqual(rr.status, RR_IN_PROGRESS)
        c.post(progress, {'action': 'complete'})        # notes required
        rr.refresh_from_db()
        self.assertEqual(rr.status, RR_IN_PROGRESS)
        c.post(progress, {'action': 'complete', 'notes': 'Folder restored to D:\\Restore'})
        rr.refresh_from_db()
        self.assertEqual(rr.status, RR_COMPLETED)
        self.assertEqual(RestoreTest.objects.count(), 0)   # a completed request is not a verified restore
        events = set(AuditLog.objects.filter(object_type='backup_monitoring.RestoreRequest', object_id=rr.pk)
                     .values_list('extra_data__event', flat=True))
        self.assertTrue({'backup_restore_request_created', 'backup_restore_request_decided',
                         'backup_restore_request_progress'} <= events)

    def test_requester_permissionless_and_other_customer_approvers_cannot_decide(self):
        self._create(user=self.approver)
        rr = RestoreRequest.objects.get()
        decide = reverse('backup_monitoring:restore_request_decide', args=[rr.pk])
        self.assertEqual(login(self.approver, True).post(decide, {'decision': 'approve'}).status_code, 403)
        self.assertEqual(login(self.manager, True).post(decide, {'decision': 'approve'}).status_code, 403)
        self.assertEqual(login(self.approver_b, True).post(decide, {'decision': 'approve'}).status_code, 404)
        rr.refresh_from_db()
        self.assertEqual(rr.status, RR_PENDING)

    def test_psa_approvals_page_does_not_decide_restores(self):
        self._create()
        rr = RestoreRequest.objects.get()
        admin = User.objects.create_superuser('rr-root', 'root@x.test', 'pw')
        login(admin).post(reverse('psa:approval_decide', args=[rr.approval_id]), {'decision': 'approve'})
        rr.refresh_from_db()
        rr.approval.refresh_from_db()
        self.assertEqual((rr.status, rr.approval.status), (RR_PENDING, 'pending'))

    def test_cross_customer_system_or_point_is_refused(self):
        self.assertEqual(self._create(system=self.sys_b.pk, recovery_point='').status_code, 200)
        self.assertEqual(self._create(recovery_point=self.point_b.pk).status_code, 200)
        self.assertFalse(RestoreRequest.objects.exists())

    def test_pages_are_customer_scoped(self):
        rr_b = RestoreRequest.objects.create(organization=self.org_b, system=self.sys_b, system_name='b-secret-sys',
                                             details='x')
        c = login(self.tech)
        self.assertEqual(c.get(reverse('backup_monitoring:restore_request_detail', args=[rr_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('backup_monitoring:system_detail', args=[self.sys_b.pk])).status_code, 404)
        self.assertNotContains(c.get(reverse('backup_monitoring:restore_request_list') + '?show=all'),
                               'b-secret-sys')
        r = c.get(reverse('backup_monitoring:system_detail', args=[self.sys_a.pk]))
        self.assertContains(r, 'Recovery points')
        self.assertContains(r, 'a1')


# ---------------------------------------------------------------------------
# Restore test evidence
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RestoreEvidenceTests(Base):
    def setUp(self):
        media = tempfile.mkdtemp(prefix='bm-evidence-')
        self.addCleanup(shutil.rmtree, media, True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.conn = fresh(make_pbs(self.org_a))
        self.system = make_job(self.conn, 'ev').system
        self.manager = make_staff('ev-mgr', 'ev mgr', scope_orgs=[self.org_a], **ROLE_MANAGE)
        self.other = make_staff('ev-other', 'ev other', scope_orgs=[self.org_b], **ROLE_MANAGE)

    def _post(self, **extra):
        data = {'organization': self.org_a.pk, 'system': self.system.pk, 'tested_on': timezone.localdate().isoformat(),
                'result': 'passed'}
        data.update(extra)
        return login(self.manager).post(reverse('backup_monitoring:restore_test_create'), data)

    def test_notes_or_file_required(self):
        self.assertEqual(self._post().status_code, 200)
        self.assertFalse(RestoreTest.objects.exists())

    def test_evidence_file_is_stored_privately_and_customer_scoped(self):
        upload = SimpleUploadedFile('restore-log.txt', b'restored 42 files, checksums match', 'text/plain')
        self.assertEqual(self._post(evidence=upload).status_code, 302)
        test = RestoreTest.objects.get()
        att = test.evidence_files().get()
        self.assertEqual((att.organization, att.original_filename), (self.org_a, 'restore-log.txt'))
        url = reverse('backup_monitoring:restore_test_evidence', args=[test.pk, att.pk])
        r = login(self.manager).get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b''.join(r.streaming_content), b'restored 42 files, checksums match')
        self.assertEqual(login(self.other).get(url).status_code, 404)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='backup_restore_test_recorded').exists())

    def test_dangerous_file_refused(self):
        upload = SimpleUploadedFile('run.exe', b'MZ...', 'application/octet-stream')
        self.assertEqual(self._post(notes='x', evidence=upload).status_code, 200)
        self.assertFalse(RestoreTest.objects.exists())


# ---------------------------------------------------------------------------
# Customer portal
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalRecoveryTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import ClientPSASettings
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        for o in (cls.org_a, cls.org_b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.customer = User.objects.create_user('rec-cust', 'c@a.test', 'pw')
        grant_portal(Membership.objects.create(user=cls.customer, organization=cls.org_a, role=Role.READONLY),
                     'customer_ticket_contributor')

    def setUp(self):
        self.conn_a = fresh(make_pbs(self.org_a, 'pa'))
        self.conn_b = fresh(make_pbs(self.org_b, 'pb'))
        self.sys_a = make_job(self.conn_a, 'pja', name='a-job').system
        self.sys_b = make_job(self.conn_b, 'pjb', name='b-job').system
        self.sys_a.name, self.sys_b.name = 'ACME-FILESRV', 'OTHER-SECRET-SRV'
        self.sys_a.save()
        self.sys_b.save()
        add_points(self.conn_a, self.sys_a, self.sys_a.jobs.first(), [0, 1], prefix='pa')
        self.c = login(self.customer)

    def _enable(self, **flags):
        BackupAlertPolicy.objects.update_or_create(organization=self.org_a, defaults=flags)

    def test_off_by_default(self):
        self.assertEqual(self.c.get(reverse('portal:backup_recovery')).status_code, 404)
        self.assertEqual(self.c.get(reverse('portal:backup_restore_request')).status_code, 404)

    def test_report_shows_own_systems_only_and_labels_stale_data(self):
        self._enable(portal_recovery_report=True)
        r = self.c.get(reverse('portal:backup_recovery'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'ACME-FILESRV')
        self.assertNotContains(r, 'OTHER-SECRET-SRV')
        self.assertNotContains(r, 'pbs.example.com')          # no provider configuration
        self.assertNotContains(r, 'Stale data')
        self.conn_a.last_poll_at = timezone.now() - timedelta(days=3)
        self.conn_a.save()
        self.assertContains(self.c.get(reverse('portal:backup_recovery')), 'Stale data')

    def test_portal_restore_request_flow(self):
        self._enable(portal_restore_requests=True)
        url = reverse('portal:backup_restore_request')
        with mock.patch('requests.Session.request', side_effect=_forbid_vendor):
            r = self.c.post(url, {'system': self.sys_b.pk, 'scope': 'files', 'target': 'alternate',
                                  'details': 'x'})
            self.assertEqual(r.status_code, 200)              # another customer's system is not offered
            r = self.c.post(url, {'system': self.sys_a.pk, 'scope': 'files', 'target': 'alternate',
                                  'details': 'Please restore the Finance share'})
        self.assertEqual(r.status_code, 302)
        rr = RestoreRequest.objects.get()
        self.assertEqual((rr.organization, rr.requested_via, rr.status), (self.org_a, 'portal', RR_PENDING))
        self.assertTrue(PSAApproval.objects.filter(object_id=rr.pk, organization=self.org_a).exists())
        self.assertTrue(Ticket.objects.filter(pk=rr.ticket_id, organization=self.org_a).exists())

    def test_requests_need_the_ticket_permission(self):
        self._enable(portal_restore_requests=True)
        viewer = User.objects.create_user('rec-view', 'v@a.test', 'pw')
        Membership.objects.create(user=viewer, organization=self.org_a, role=Role.READONLY)
        self.assertEqual(login(viewer).get(reverse('portal:backup_restore_request')).status_code, 404)


class PointTimeTests(TestCase):
    def test_comet_timestamp_helper_rejects_zero(self):
        from .providers.comet import _ts
        self.assertIsNone(_ts(0))
        self.assertEqual(_ts(86400), datetime(1970, 1, 2, tzinfo=UTC))
