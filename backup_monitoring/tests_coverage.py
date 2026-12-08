"""74.2 / 74.8 commercial providers (Comet, Veeam), 74.9 coverage and overview,
74.10 coverage alert kinds and ticket closure, 74.12 reports."""
import csv
import io
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE

from .alerts import evaluate_connection, evaluate_customers
from .coverage import overview_rows, suggest_matches
from .models import (AssetBackupCoverage, BackupAlert, BackupAlertPolicy, BackupConnection, BackupGroupMapping,
                     BackupJob, BackupReplication, BackupRepository, BackupRun, ProtectedSystem, RestoreTest)
from .providers import ProviderError, get_backup_provider
from .providers.comet import CometBackupProvider, job_status
from .providers.veeam import VeeamBackupProvider
from .recording import ensure_job, poll_connection, record_run
from .tests import ROLE_MANAGE, ROLE_VIEW, make_staff, seed_psa


class Resp:
    def __init__(self, body=None, status=200):
        self.body, self.status_code, self.headers = body, status, {}

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def make_api_conn(org, provider, name='api-1', base='https://backup.example.com'):
    conn = BackupConnection(organization=org, provider=provider, name=name, base_url=base)
    conn.set_credentials({'username': 'reader', 'password': 'pw-secret'})
    conn.save()
    return conn


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = Organization.objects.create(name='Cov A', slug='cov-a')
        cls.org_b = Organization.objects.create(name='Cov B', slug='cov-b')


# ---------------------------------------------------------------------------
# Comet
# ---------------------------------------------------------------------------

NOW = int(time.time())

COMET_USERS = {
    'acme': {
        'Devices': {'dev1': {'FriendlyName': 'ACME-SRV01'}, 'dev2': {'FriendlyName': 'acme-lap'}},
        'Sources': {
            'src1': {'Description': 'Files', 'OwnerDevice': 'dev1',
                     'Statistics': {'LastSuccessfulBackupJob': {'TotalSize': 4096}}},
            'src2': {'Description': 'Disk image', 'OwnerDevice': 'dev2', 'Statistics': {}},
        },
        'Destinations': {'vault1': {'Description': 'Cloud vault', 'StorageLimitEnabled': True,
                                    'StorageLimitBytes': 1000, 'Statistics': {'ClientProvidedSize': {'Size': 900}}}},
    },
}
COMET_JOBS = [
    {'GUID': 'j-ok', 'Username': 'acme', 'Classification': 4001, 'Status': 5000, 'StartTime': NOW - 7200,
     'EndTime': NOW - 7000, 'SourceGUID': 'src1', 'DeviceID': 'dev1', 'UploadSize': 123},
    {'GUID': 'j-fail', 'Username': 'acme', 'Classification': 4001, 'Status': 7002, 'StartTime': NOW - 3600,
     'EndTime': NOW - 3500, 'SourceGUID': 'src2', 'DeviceID': 'dev2'},
    {'GUID': 'j-run', 'Username': 'acme', 'Classification': 4001, 'Status': 6001, 'StartTime': NOW - 60,
     'EndTime': 0, 'SourceGUID': 'src1', 'DeviceID': 'dev1'},
    {'GUID': 'j-skip', 'Username': 'acme', 'Classification': 4001, 'Status': 7006, 'StartTime': NOW - 30,
     'EndTime': NOW - 29, 'SourceGUID': 'src1', 'DeviceID': 'dev1'},
    {'GUID': 'j-restore', 'Username': 'acme', 'Classification': 4002, 'Status': 5000, 'StartTime': NOW - 500,
     'EndTime': NOW - 400, 'SourceGUID': 'src1', 'DeviceID': 'dev1'},
]


class CometProviderTests(Base):
    def setUp(self):
        self.conn = make_api_conn(None, 'comet')
        self.conn.allow_private_address = False
        self.conn.save()
        self.calls = []
        self.routes = {
            'meta/version': {'Version': '26.10.0', 'LicenseValidUntil': 1999999999},
            'meta/stats': {str(NOW - 100): {'Users': 1, 'Devices': 1}, str(NOW): {'Users': 4, 'Devices': 9}},
            'list-users-full': COMET_USERS,
            'get-jobs-for-date-range': COMET_JOBS,
        }

    def _request(self, method, url, headers=None, params=None, data=None, timeout=None, verify=None,
                 allow_redirects=None):
        path = url.split('/api/v1/admin/', 1)[1]
        self.calls.append((method, path, data, timeout, verify))
        return Resp(self.routes[path])

    def _patch(self):
        return mock.patch('backup_monitoring.providers._http.requests.Session.request', side_effect=self._request)

    def test_registry_and_auth_form(self):
        self.assertIsInstance(get_backup_provider(self.conn), CometBackupProvider)
        with self._patch():
            result = CometBackupProvider(self.conn).test_connection()
        self.assertTrue(result['ok'])
        self.assertIn('26.10.0', result['message'])
        method, path, data, timeout, verify = self.calls[0]
        self.assertEqual((method, path), ('POST', 'meta/version'))
        self.assertEqual((data['Username'], data['AuthType'], data['Password']), ('reader', 'Password', 'pw-secret'))
        self.assertTrue(timeout)
        self.assertIs(verify, True)

    def test_status_codes(self):
        self.assertEqual(job_status(5000), 'success')
        self.assertEqual(job_status(6004), 'running')
        self.assertEqual(job_status(7001), 'warning')
        self.assertEqual(job_status(7004), 'missed')
        self.assertEqual(job_status(7006), '')
        self.assertEqual(job_status(7002), 'failed')

    def test_inventory_mapping(self):
        with self._patch():
            p = CometBackupProvider(self.conn)
            jobs = {j.external_id: j for j in p.list_jobs()}
            repos = p.list_repositories()
            runs = {r.external_id: r for r in p.list_runs()}
        self.assertEqual(jobs['acme:src1'].system_external_id, 'acme:dev1')
        self.assertEqual(jobs['acme:src1'].system_group, 'acme')
        self.assertEqual(jobs['acme:src1'].system_hostname, 'ACME-SRV01')
        self.assertEqual(jobs['acme:src1'].protected_bytes, 4096)
        self.assertTrue(jobs['acme:src1'].console_path)
        self.assertEqual((repos[0].total_bytes, repos[0].used_bytes), (1000, 900))
        self.assertEqual(runs['j-ok'].status, 'success')
        self.assertEqual(runs['j-fail'].status, 'failed')
        self.assertEqual(runs['j-run'].status, 'running')
        self.assertNotIn('j-skip', runs)
        self.assertNotIn('j-restore', runs)       # restores are not backup runs

    def test_poll_records_systems_jobs_capabilities_idempotently(self):
        BackupGroupMapping.objects.create(connection=self.conn, group_name='acme', customer=self.org_a)
        with self._patch():
            r1 = poll_connection(self.conn)
            r2 = poll_connection(self.conn)
        self.assertTrue(r1['ok'], r1)
        self.assertEqual((r1['runs'], r2['runs']), (3, 0))
        self.assertEqual(ProtectedSystem.objects.filter(connection=self.conn).count(), 2)
        self.assertEqual(set(ProtectedSystem.objects.values_list('customer', flat=True)), {self.org_a.pk})
        self.assertEqual(BackupJob.objects.filter(connection=self.conn, organization=self.org_a).count(), 2)
        self.conn.refresh_from_db()
        caps = self.conn.capabilities
        self.assertEqual(caps['version'], '26.10.0')
        self.assertEqual(caps['licensing']['Devices'], 9)        # newest stats sample
        self.assertEqual(caps['counts']['protected_items'], 2)
        self.assertEqual(caps['restores']['count'], 1)
        self.assertNotIn('pw-secret', str(caps))

    def test_error_message_is_provider_error(self):
        self.routes['meta/version'] = {'Status': 403, 'Message': 'Invalid user'}
        with self._patch():
            self.assertFalse(CometBackupProvider(self.conn).test_connection()['ok'])
        with mock.patch('backup_monitoring.providers._http.requests.Session.request', return_value=Resp(None, 401)):
            with self.assertRaises(ProviderError):
                CometBackupProvider(self.conn).users()

    def test_private_address_refused_without_opt_in(self):
        self.conn.base_url = 'https://10.0.0.5'
        self.conn.save()
        with self.assertRaises(ProviderError):
            CometBackupProvider(self.conn).users()

    def test_missing_credentials(self):
        self.conn.set_credentials({})
        self.conn.save()
        self.assertFalse(CometBackupProvider(self.conn).test_connection()['ok'])


# ---------------------------------------------------------------------------
# Veeam
# ---------------------------------------------------------------------------

class VeeamProviderTests(Base):
    def setUp(self):
        self.conn = make_api_conn(self.org_a, 'veeam', base='https://vbr.example.com:9419')
        self.calls = []
        now = timezone.now()
        self.routes = {
            '/api/oauth2/token': {'access_token': 'tok'},
            '/api/v1/serverInfo': {'name': 'VBR01', 'buildVersion': '12.1.2.172'},
            '/api/v1/jobs/states': {'data': [{'id': 'job-1', 'name': 'Nightly servers', 'nextRun': '2026-12-09T01:00:00Z'}]},
            '/api/v1/sessions': {'data': [
                {'id': 's1', 'jobId': 'job-1', 'name': 'Nightly servers', 'state': 'Stopped',
                 'creationTime': (now - timedelta(hours=3)).isoformat(), 'endTime': (now - timedelta(hours=2)).isoformat(),
                 'result': {'result': 'Success'}},
                {'id': 's2', 'jobId': 'job-1', 'state': 'Stopped', 'creationTime': (now - timedelta(hours=1)).isoformat(),
                 'endTime': now.isoformat(), 'result': {'result': 'Failed', 'message': 'Disk full'}},
                {'id': 's3', 'jobId': 'job-1', 'state': 'Working', 'creationTime': now.isoformat(),
                 'endTime': '0001-01-01T00:00:00Z', 'result': {'result': 'None'}}]},
            '/api/v1/backupInfrastructure/repositories/states': {'data': [
                {'id': 'repo-1', 'name': 'Repo', 'capacityGB': 100, 'usedSpaceGB': 90}]},
        }

    def _request(self, method, url, headers=None, params=None, data=None, timeout=None, verify=None,
                 allow_redirects=None):
        path = url.split(':9419', 1)[1]
        self.calls.append((method, path, headers, params, data))
        return Resp(self.routes[path])

    def test_token_then_bearer_and_mapping(self):
        with mock.patch('backup_monitoring.providers._http.requests.Session.request', side_effect=self._request):
            p = VeeamBackupProvider(self.conn)
            jobs = p.list_jobs()
            runs = {r.external_id: r for r in p.list_runs()}
            repos = p.list_repositories()
            info = p.server_info()
        self.assertEqual(self.calls[0][1], '/api/oauth2/token')
        self.assertEqual(self.calls[0][4]['grant_type'], 'password')
        self.assertEqual(self.calls[1][2]['Authorization'], 'Bearer tok')
        self.assertIn('x-api-version', self.calls[1][2])
        self.assertEqual(len([c for c in self.calls if c[1] == '/api/oauth2/token']), 1)
        self.assertEqual(jobs[0].external_id, 'job-1')
        self.assertEqual(runs['s1'].status, 'success')
        self.assertEqual(runs['s2'].status, 'failed')
        self.assertIn('Disk full', runs['s2'].message)
        self.assertEqual(runs['s3'].status, 'running')
        self.assertIsNone(runs['s3'].finished_at)
        self.assertEqual(round(100 * repos[0].used_bytes / repos[0].total_bytes), 90)
        self.assertEqual(info['version'], '12.1.2.172')

    def test_poll_and_bad_login(self):
        with mock.patch('backup_monitoring.providers._http.requests.Session.request', side_effect=self._request):
            self.assertTrue(poll_connection(self.conn)['ok'])
        self.assertEqual(BackupRun.objects.filter(connection=self.conn).count(), 3)
        self.assertEqual(BackupRepository.objects.filter(connection=self.conn).count(), 1)
        with mock.patch('backup_monitoring.providers._http.requests.Session.request', return_value=Resp({}, 400)):
            result = poll_connection(self.conn)
        self.assertFalse(result['ok'])
        self.assertIn('refused', result['message'])


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------

def fresh_push(org, name='push'):
    conn = BackupConnection(organization=org, provider='restic', name=name)
    conn.issue_ingest_secret()
    conn.last_poll_at, conn.last_poll_status = timezone.now(), 'ok'
    conn.save()
    return conn


def job_with_run(conn, ext, status='success', hours_ago=1, **system):
    job = ensure_job(conn, ext, ext, system_external_id=f'sys-{ext}', system_name=system.get('name', ext))
    started = timezone.now() - timedelta(hours=hours_ago)
    record_run(job, f'{ext}-r', started, status, started + timedelta(minutes=5))
    job.refresh_from_db()
    return job


class CoverageTests(Base):
    def setUp(self):
        self.conn = fresh_push(self.org_a)
        self.srv = Asset.objects.create(organization=self.org_a, name='srv01', asset_type='server',
                                        serial_number='SN-1', hostname='srv01.acme.local')
        self.lap = Asset.objects.create(organization=self.org_a, name='lap01', asset_type='laptop')
        self.printer = Asset.objects.create(organization=self.org_a, name='prn', asset_type='printer')
        self.other = Asset.objects.create(organization=self.org_b, name='srv01', asset_type='server')

    def rows(self):
        return {r['device']: r for r in overview_rows(Organization.objects.filter(pk=self.org_a.pk))}

    def test_suggestion_never_matches_until_confirmed(self):
        job = job_with_run(self.conn, 'a', name='SRV01')
        sys_ = job.system
        sys_.hostname = 'srv01.acme.local'
        sys_.save()
        self.assertEqual(suggest_matches(self.conn), 1)
        sys_.refresh_from_db()
        self.assertEqual((sys_.match_state, sys_.suggested_asset, sys_.asset), ('suggested', self.srv, None))
        rows = self.rows()
        # Asset still unknown (not "not protected"); the system shows as its own row.
        self.assertEqual(rows['srv01']['state'], 'unknown')
        self.assertNotIn('prn', rows)                   # printers are not expected to be backed up

    def test_states(self):
        ok = job_with_run(self.conn, 'ok')
        ok.system.asset = self.srv
        ok.system.save()
        bad = job_with_run(self.conn, 'bad', status='failed')
        bad.system.asset = self.lap
        bad.system.save()
        rows = self.rows()
        self.assertEqual(rows['srv01']['state'], 'verified')
        self.assertEqual(rows['lap01']['state'], 'failed')
        # RPO tighter than the backup age -> overdue.
        BackupAlertPolicy.objects.create(organization=self.org_a, rpo_hours=1)
        ok.last_success_at = timezone.now() - timedelta(hours=5)
        ok.save()
        self.assertEqual(self.rows()['srv01']['state'], 'overdue')

    def test_unmatched_asset_is_unknown_and_decision_is_explicit(self):
        self.assertEqual(self.rows()['srv01']['state'], 'unknown')
        AssetBackupCoverage.objects.create(asset=self.srv, organization=self.org_a, decision='not_protected')
        AssetBackupCoverage.objects.create(asset=self.lap, organization=self.org_a, decision='not_required')
        rows = self.rows()
        self.assertEqual(rows['srv01']['state'], 'not_protected')
        self.assertEqual(rows['lap01']['state'], 'not_required')

    def test_stale_connection_is_unknown_not_verified(self):
        conn = make_api_conn(self.org_a, 'pbs', name='pbs-stale')
        conn.set_credentials({'api_token': 'x'})
        conn.last_poll_at, conn.last_poll_status = timezone.now() - timedelta(days=3), 'ok'
        conn.save()
        job = job_with_run(conn, 'old')
        job.system.asset = self.srv
        job.system.save()
        self.assertEqual(self.rows()['srv01']['state'], 'unknown')

    def test_separate_states_not_inferred(self):
        job = job_with_run(self.conn, 'ok')
        job.system.asset = self.srv
        job.system.save()
        row = self.rows()['srv01']
        self.assertEqual(row['state'], 'verified')
        self.assertEqual(row['restore']['state'], 'none')         # no restore test: not "verified"
        self.assertEqual(row['replication']['state'], 'none')
        self.assertEqual(row['verification']['state'], 'none')
        RestoreTest.objects.create(organization=self.org_a, system=job.system, tested_on=timezone.now().date(),
                                   result='passed')
        self.assertEqual(self.rows()['srv01']['restore']['state'], 'ok')

    def test_device_rpo_from_customer360_objective(self):
        from customer360.models.backup_dr import DisasterRecoveryPlan, RecoveryObjective
        plan = DisasterRecoveryPlan.objects.create(organization=self.org_a)
        RecoveryObjective.objects.create(plan=plan, asset=self.srv, rpo_minutes=60)
        job = job_with_run(self.conn, 'ok', hours_ago=3)
        job.system.asset = self.srv
        job.system.save()
        row = self.rows()['srv01']
        self.assertEqual((row['state'], row['rpo_hours']), ('overdue', 1))


# ---------------------------------------------------------------------------
# Alerts (74.10)
# ---------------------------------------------------------------------------

class CoverageAlertTests(Base):
    def setUp(self):
        self.conn = fresh_push(self.org_a)
        self.asset = Asset.objects.create(organization=self.org_a, name='srv01', asset_type='server')

    def kinds(self):
        return set(BackupAlert.objects.filter(status__in=['open', 'acknowledged']).values_list('kind', flat=True))

    def test_rpo_alert(self):
        BackupAlertPolicy.objects.create(organization=self.org_a, rpo_hours=2, missed_threshold_hours=100)
        job_with_run(self.conn, 'j', hours_ago=5)
        evaluate_connection(self.conn)
        self.assertEqual(self.kinds(), {'rpo'})

    def test_replication_failed_and_lag(self):
        now = timezone.now()
        BackupReplication.objects.create(connection=self.conn, organization=self.org_a, external_id='r1', name='r1',
                                         state='failed', last_run_at=now, message='refused')
        BackupReplication.objects.create(connection=self.conn, organization=self.org_a, external_id='r2', name='r2',
                                         state='ok', last_run_at=now, last_success_at=now - timedelta(days=3))
        BackupReplication.objects.create(connection=self.conn, organization=self.org_a, external_id='r3', name='r3',
                                         state='ok', last_run_at=now, last_success_at=now)
        job_with_run(self.conn, 'j')
        evaluate_connection(self.conn)
        self.assertEqual(self.kinds(), {'replication_failed', 'replication_lag'})

    def test_unprotected_only_after_confirmation_and_dedup(self):
        evaluate_customers()
        self.assertEqual(self.kinds(), set())                       # unknown never alerts
        AssetBackupCoverage.objects.create(asset=self.asset, organization=self.org_a, decision='not_protected')
        evaluate_customers()
        evaluate_customers()
        alerts = BackupAlert.objects.filter(kind='unprotected')
        self.assertEqual(alerts.count(), 1)
        self.assertEqual(alerts[0].occurrences, 2)
        self.assertIsNone(alerts[0].connection)
        self.assertEqual(alerts[0].asset, self.asset)
        AssetBackupCoverage.objects.filter(asset=self.asset).delete()
        evaluate_customers()
        self.assertEqual(BackupAlert.objects.get(kind='unprotected').status, 'resolved')

    def test_restore_failed_until_later_pass(self):
        RestoreTest.objects.create(organization=self.org_a, system_name='srv01', result='failed',
                                   tested_on=timezone.now().date() - timedelta(days=2))
        evaluate_customers()
        self.assertEqual(self.kinds(), {'restore_failed'})
        RestoreTest.objects.create(organization=self.org_a, system_name='SRV01', result='passed',
                                   tested_on=timezone.now().date())
        evaluate_customers()
        self.assertEqual(self.kinds(), set())

    def test_customer_alert_reaches_event_layer(self):
        from events.sources import BackupAlertAdapter
        AssetBackupCoverage.objects.create(asset=self.asset, organization=self.org_a, decision='not_protected')
        evaluate_customers()
        env = BackupAlertAdapter().envelope(BackupAlert.objects.get(kind='unprotected'))
        self.assertEqual((env['connection_label'], env['asset_id']), ('Backup coverage', self.asset.pk))
        self.assertEqual(env['organization_id'], self.org_a.pk)

    def test_ticket_closes_only_after_later_successful_backup(self):
        from psa.models import Ticket, TicketStatus
        seed_psa()
        TicketStatus.objects.get_or_create(slug='resolved', defaults={'name': 'Resolved', 'is_terminal': True})
        BackupAlertPolicy.objects.create(organization=self.org_a, auto_ticket=True)
        job = job_with_run(self.conn, 'j', status='failed')
        evaluate_connection(self.conn)
        alert = BackupAlert.objects.get(kind='failed')
        self.assertIsNotNone(alert.ticket)
        record_run(job, 'j-later', timezone.now(), 'success', timezone.now())
        evaluate_connection(self.conn)
        alert.refresh_from_db()
        self.assertEqual((alert.status, alert.resolution), ('resolved', 'backup_succeeded'))
        ticket = Ticket.objects.get(pk=alert.ticket_id)
        self.assertTrue(ticket.status.is_terminal)

    def test_ticket_stays_open_when_cleared_without_success(self):
        from psa.models import Ticket
        seed_psa()
        BackupAlertPolicy.objects.create(organization=self.org_a, auto_ticket=True)
        AssetBackupCoverage.objects.create(asset=self.asset, organization=self.org_a, decision='not_protected')
        evaluate_customers()
        alert = BackupAlert.objects.get(kind='unprotected')
        self.assertIsNotNone(alert.ticket)
        AssetBackupCoverage.objects.all().delete()
        evaluate_customers()
        alert.refresh_from_db()
        self.assertEqual((alert.status, alert.resolution), ('resolved', 'cleared'))
        ticket = Ticket.objects.get(pk=alert.ticket_id)
        self.assertFalse(ticket.status.is_terminal)
        self.assertTrue(ticket.comments.filter(body__icontains='technician').exists())


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CoverageViewTests(Base):
    def setUp(self):
        self.staff_a = make_staff('cov-staff-a', 'cov manage A', scope_orgs=[self.org_a], **ROLE_MANAGE)
        self.viewer_a = make_staff('cov-viewer-a', 'cov view A', scope_orgs=[self.org_a], **ROLE_VIEW)
        self.nobody = make_staff('cov-none', 'cov none', scope_orgs=[self.org_a])
        self.conn_a = fresh_push(self.org_a, 'push-a')
        self.conn_b = fresh_push(self.org_b, 'push-b')
        self.asset_a = Asset.objects.create(organization=self.org_a, name='a-server', asset_type='server')
        self.asset_b = Asset.objects.create(organization=self.org_b, name='b-secret-server', asset_type='server')
        job_with_run(self.conn_b, 'bjob', name='b-secret-sys')
        self.job_a = job_with_run(self.conn_a, 'ajob', name='a-server')
        self.job_a.system.suggested_asset, self.job_a.system.match_state = self.asset_a, 'suggested'
        self.job_a.system.save()
        bs = ProtectedSystem.objects.get(connection=self.conn_b)
        bs.suggested_asset, bs.match_state = self.asset_b, 'suggested'
        bs.save()
        self.sys_b = bs

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_permissions(self):
        c = self.client_for(self.nobody)
        for name in ('overview', 'coverage_review'):
            self.assertEqual(c.get(reverse(f'backup_monitoring:{name}')).status_code, 403)
        v = self.client_for(self.viewer_a)
        self.assertEqual(v.get(reverse('backup_monitoring:overview')).status_code, 200)
        self.assertEqual(v.get(reverse('backup_monitoring:coverage_review')).status_code, 403)
        r = v.post(reverse('backup_monitoring:asset_coverage', args=[self.asset_a.pk]), {'decision': 'not_required'})
        self.assertEqual(r.status_code, 403)

    def test_customer_portal_user_is_refused(self):
        from accounts.models import Membership, Role
        from accounts.models import RoleTemplate
        cust = User.objects.create_user('cov-cust', 'c@x.com', 'pw')
        role = RoleTemplate.objects.create(name='cov cust', **ROLE_MANAGE)
        Membership.objects.create(user=cust, organization=self.org_a, role=Role.OWNER, role_template=role)
        c = self.client_for(cust)
        self.assertEqual(c.get(reverse('backup_monitoring:overview')).status_code, 403)
        self.assertEqual(c.get(reverse('backup_monitoring:customer_report', args=[self.org_a.pk])).status_code, 403)

    def test_overview_isolated(self):
        r = self.client_for(self.staff_a).get(reverse('backup_monitoring:overview'))
        self.assertContains(r, 'a-server')
        self.assertNotContains(r, 'b-secret')

    def test_overview_filters(self):
        c = self.client_for(self.staff_a)
        r = c.get(reverse('backup_monitoring:overview'), {'state': 'not_protected'})
        self.assertNotContains(r, 'data-state="verified"')

    def test_review_confirm_and_boundary(self):
        c = self.client_for(self.staff_a)
        url = reverse('backup_monitoring:coverage_review')
        self.assertNotContains(c.get(url), 'b-secret')
        self.assertEqual(c.post(url, {'system': self.sys_b.pk, 'decision': 'confirm'}).status_code, 404)
        self.sys_b.refresh_from_db()
        self.assertIsNone(self.sys_b.asset)
        c.post(url, {'system': self.job_a.system.pk, 'decision': 'confirm'})
        s = ProtectedSystem.objects.get(pk=self.job_a.system.pk)
        self.assertEqual((s.asset, s.match_state, s.matched_by), (self.asset_a, 'confirmed', self.staff_a))

    def test_asset_decision_and_boundary(self):
        c = self.client_for(self.staff_a)
        r = c.post(reverse('backup_monitoring:asset_coverage', args=[self.asset_b.pk]), {'decision': 'not_protected'})
        self.assertEqual(r.status_code, 404)
        c.post(reverse('backup_monitoring:asset_coverage', args=[self.asset_a.pk]),
               {'decision': 'not_protected', 'note': 'no agent'})
        d = AssetBackupCoverage.objects.get(asset=self.asset_a)
        self.assertEqual((d.decision, d.decided_by), ('not_protected', self.staff_a))
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(extra_data__event='backup_coverage_decision').exists())

    def test_report_csv_pdf_and_boundary(self):
        c = self.client_for(self.viewer_a)
        url = reverse('backup_monitoring:customer_report', args=[self.org_a.pk])
        self.assertContains(c.get(url), 'a-server')
        r = c.get(url, {'format': 'csv'})
        self.assertEqual(r['Content-Type'], 'text/csv; charset=utf-8')
        rows = list(csv.reader(io.StringIO(r.content.decode())))
        self.assertIn('Coverage', rows[1])
        self.assertNotIn('b-secret', r.content.decode())
        r = c.get(url, {'format': 'pdf'})
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))
        other = reverse('backup_monitoring:customer_report', args=[self.org_b.pk])
        self.assertEqual(c.get(other).status_code, 404)

    def test_csv_neutralises_formulas(self):
        from .report import _safe
        self.assertEqual(_safe('=HYPERLINK(1)'), "'=HYPERLINK(1)")

    def test_evidence_pack_carries_coverage(self):
        from compliance.views import _section_backup_evidence
        section = _section_backup_evidence(self.org_a)
        self.assertIn('protection_coverage', section['summary'])
        self.assertTrue(any(r['device'] == 'a-server' for r in section['coverage_rows']))

    def test_group_mapping_view(self):
        comet = make_api_conn(None, 'comet', name='comet-msp')
        ProtectedSystem.objects.create(connection=comet, name='dev', external_id='acme:dev', group_name='acme')
        admin = User.objects.create_superuser('cov-root', 'r@x.com', 'pw')
        c = self.client_for(admin)
        url = reverse('backup_monitoring:connection_groups', args=[comet.pk])
        self.assertContains(c.get(url), 'acme')
        c.post(url, {'group_name': 'acme', 'customer': self.org_a.pk})
        self.assertEqual(ProtectedSystem.objects.get(external_id='acme:dev').customer, self.org_a)
        r = c.post(url, {'group_name': 'invented', 'customer': self.org_a.pk})
        self.assertEqual(BackupGroupMapping.objects.filter(group_name='invented').count(), 0)
        # A scoped technician cannot reach an MSP-wide connection.
        self.assertEqual(self.client_for(self.staff_a).get(url).status_code, 404)

    def test_connection_form_seals_comet_credentials(self):
        admin = User.objects.create_superuser('cov-root2', 'r2@x.com', 'pw')
        c = self.client_for(admin)
        r = c.post(reverse('backup_monitoring:connection_create'), {
            'name': 'Comet', 'provider': 'comet', 'organization': self.org_a.pk, 'base_url': 'https://comet.example.com',
            'verify_tls': 'on', 'active': 'on', 'username': 'reader', 'password': 'Sekr1t!'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        conn = BackupConnection.objects.get(name='Comet')
        self.assertEqual(conn.get_credentials(), {'username': 'reader', 'password': 'Sekr1t!'})
        raw = BackupConnection.objects.filter(pk=conn.pk).values_list('credentials', flat=True)[0]
        self.assertNotIn('Sekr1t', raw)
        # Missing password is refused.
        r = c.post(reverse('backup_monitoring:connection_create'), {
            'name': 'Comet2', 'provider': 'comet', 'organization': self.org_a.pk,
            'base_url': 'https://comet.example.com', 'username': 'reader'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(BackupConnection.objects.filter(name='Comet2').exists())

    def test_technician_resolution_is_recorded(self):
        alert = BackupAlert.objects.create(organization=self.org_a, connection=self.conn_a, kind='failed', title='x',
                                           dedup_key='x')
        self.client_for(self.staff_a).post(reverse('backup_monitoring:alert_decide', args=[alert.pk]),
                                           {'decision': 'resolve', 'note': 'replaced disk'})
        alert.refresh_from_db()
        self.assertEqual((alert.resolution, alert.resolved_by, alert.resolution_note),
                         ('technician', self.staff_a, 'replaced disk'))
