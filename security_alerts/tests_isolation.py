"""86.2: endpoint isolation requests. Clientst0r requests and records; the
vendor executes. Vendor calls are mocked (Defender response shapes from the
published documentation); nothing reaches a real tenant.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.tests_access_groups import bare_role
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from security_alerts import isolation
from security_alerts.models import (
    EndpointIsolationRequest,
    RemediationPlaybook,
    RemediationPlaybookStep,
    SecurityAlert,
    SecurityIncident,
    SecurityVendorConnection,
    execute_playbook,
)
from security_alerts.tests_customer_scope import _staff
from security_alerts.tests_defender import (
    CREDS,
    FakeResponse,
    FakeVendor,
    defender_alert,
    patch_http,
)

ISOLATED = {'id': 'act-1', 'type': 'Isolate', 'status': 'Succeeded', 'machineId': 'm-1',
            'creationDateTimeUtc': '2099-01-01T00:00:00Z', 'lastUpdateDateTimeUtc': '2099-01-01T00:01:00Z'}


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.msp = Organization.objects.create(name='Iso MSP', slug='iso-msp')
        self.a = Organization.objects.create(name='Iso Alpha', slug='iso-a')
        self.b = Organization.objects.create(name='Iso Bravo', slug='iso-b')
        self.conn = SecurityVendorConnection.objects.create(
            organization=self.msp, client_org=self.a, name='Defender A', provider='defender', category='edr',
            credentials_encrypted=CREDS, endpoint_actions_enabled=True)
        self.incident = self._incident(self.a, self.conn)
        self.user = User.objects.create_user('iso-tech', 'iso@x.test', 'pw-Strong-123')

    def _incident(self, client, conn, machine='m-1', ext='al-1'):
        alert = SecurityAlert.objects.create(
            connection=conn, organization=self.msp, client_org=client, external_id=ext, severity='high',
            title='Malware', asset_hint='pc-1', raw_payload=defender_alert(ext, machine=machine))
        inc = SecurityIncident.objects.create(organization=self.msp, client_org=client, title='Malware on pc-1',
                                              severity='high', asset_hint='pc-1')
        inc.alerts.add(alert)
        return inc

    def _request(self, **kw):
        req, _ = isolation.create_request(self.incident, user=self.user, **kw)
        return req


class IsolationLifecycleTests(_Base):
    def test_request_waits_for_approval_and_sends_nothing(self):
        fake = FakeVendor()
        with patch_http(fake):
            req = self._request()
        self.assertEqual(req.state, 'requested')
        self.assertFalse(req.is_success)
        self.assertEqual(fake.calls, [])
        self.assertTrue(self.incident.events.filter(kind='endpoint_action', message__contains='awaiting approval')
                        .exists())

    def test_approval_sends_and_vendor_answer_is_only_acknowledged(self):
        req = self._request()
        fake = FakeVendor()
        with patch_http(fake):
            req = isolation.approve(req, self.user)
        self.assertEqual(req.state, 'acknowledged')
        self.assertFalse(req.is_success)
        self.assertEqual(req.vendor_action_id, 'act-1')
        post = fake.api_calls('/api/machines/m-1/isolate')[0]
        self.assertEqual(post[0], 'POST')
        self.assertEqual(post[2]['json']['IsolationType'], 'Full')
        self.assertEqual(req.decided_by, self.user)

    def test_confirmed_only_from_device_read_back(self):
        req = self._request()
        with patch_http(FakeVendor()):
            req = isolation.approve(req, self.user)
        pending = dict(ISOLATED, status='Pending')
        with patch_http(FakeVendor(actions=[pending])):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'acknowledged')
        with patch_http(FakeVendor(actions=[ISOLATED])):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'confirmed_isolated')
        self.assertTrue(req.is_success)
        self.assertIn('read-back', req.state_source)
        self.assertEqual(req.state_as_of.year, 2099)

    def test_an_earlier_isolation_never_confirms_a_new_request(self):
        req = self._request()
        with patch_http(FakeVendor()):
            req = isolation.approve(req, self.user)
        old = dict(ISOLATED, id='older', creationDateTimeUtc='2020-01-01T00:00:00Z')
        with patch_http(FakeVendor(actions=[old])):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'acknowledged')

    def test_vendor_failure_is_failed(self):
        req = self._request()
        with patch_http(FakeVendor()):
            req = isolation.approve(req, self.user)
        with patch_http(FakeVendor(actions=[dict(ISOLATED, status='TimeOut')])):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'failed')
        self.assertFalse(req.is_success)

    def test_refused_send_is_failed_and_ambiguous_send_is_only_sent(self):
        req = self._request()
        with patch_http(FakeVendor(post=FakeResponse(403))):
            req = isolation.approve(req, self.user)
        self.assertEqual(req.state, 'failed')
        req2 = isolation.create_request(self.incident, user=self.user)[0]
        with patch_http(FakeVendor(post=FakeResponse(503))):
            req2 = isolation.approve(req2, self.user)
        self.assertEqual(req2.state, 'sent')
        self.assertFalse(req2.is_success)

    def test_release_is_confirmed_only_by_read_back(self):
        req = self._request(action='release')
        with patch_http(FakeVendor(post=FakeResponse(201, {'id': 'rel-1', 'type': 'Unisolate',
                                                            'status': 'Pending'}))) as _:
            req = isolation.approve(req, self.user)
        self.assertEqual(req.state, 'acknowledged')
        done = {'id': 'rel-1', 'type': 'Unisolate', 'status': 'Succeeded',
                'creationDateTimeUtc': '2099-01-02T00:00:00Z'}
        with patch_http(FakeVendor(actions=[done])):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'released')

    def test_read_back_error_keeps_state_unconfirmed(self):
        req = self._request()
        with patch_http(FakeVendor()):
            req = isolation.approve(req, self.user)
        with patch_http(lambda m, u, **k: FakeResponse(500)):
            req = isolation.refresh(req)
        self.assertEqual(req.state, 'acknowledged')
        self.assertIn('unconfirmed', req.detail)

    def test_second_request_for_the_same_device_reuses_the_open_one(self):
        first = self._request()
        again, created = isolation.create_request(self.incident, user=self.user)
        self.assertFalse(created)
        self.assertEqual(first.pk, again.pk)

    def test_reject_sends_nothing_and_approve_after_reject_is_refused(self):
        req = self._request()
        fake = FakeVendor()
        with patch_http(fake):
            isolation.reject(req, self.user, 'not needed')
            with self.assertRaises(isolation.NotAllowed):
                isolation.approve(req, self.user)
        self.assertEqual(fake.calls, [])

    def test_every_change_is_audited_without_secrets(self):
        req = self._request()
        with patch_http(FakeVendor()):
            isolation.approve(req, self.user)
        logs = AuditLog.objects.filter(object_type='security_alerts.EndpointIsolationRequest', object_id=req.pk)
        events = {entry.extra_data['event'] for entry in logs}
        self.assertTrue({'endpoint_isolation_requested', 'endpoint_isolation_approved',
                         'endpoint_isolation_acknowledged'} <= events)
        self.assertFalse(any('very-secret-value' in entry.description for entry in logs))


class UnavailableIsNotSuccessTests(_Base):
    def test_endpoint_actions_switched_off_is_unavailable(self):
        self.conn.endpoint_actions_enabled = False
        self.conn.save()
        fake = FakeVendor()
        with patch_http(fake):
            req = self._request()
        self.assertEqual(req.state, 'unavailable')
        self.assertFalse(req.is_success)
        self.assertIn('switched off', req.detail)
        self.assertEqual(fake.calls, [])

    def test_webhook_only_vendor_is_unavailable(self):
        s1 = SecurityVendorConnection.objects.create(organization=self.msp, client_org=self.a, name='S1',
                                                     provider='sentinelone', category='edr',
                                                     endpoint_actions_enabled=True)
        inc = self._incident(self.a, s1, ext='s1-al')
        req, _ = isolation.create_request(inc, user=self.user)
        self.assertEqual(req.state, 'unavailable')
        self.assertFalse(req.is_success)

    def test_unknown_device_is_unavailable(self):
        inc = self._incident(self.a, self.conn, machine='', ext='nodev')
        req, _ = isolation.create_request(inc, user=self.user)
        self.assertEqual(req.state, 'unavailable')
        self.assertIn('device id', req.detail)

    def test_actions_switched_off_after_approval_sends_nothing(self):
        req = self._request()
        self.conn.endpoint_actions_enabled = False
        self.conn.save()
        fake = FakeVendor()
        with patch_http(fake):
            req = isolation.approve(req, self.user)
        self.assertEqual(req.state, 'unavailable')
        self.assertEqual(fake.calls, [])


class QuarantineTagIsNotIsolationTests(_Base):
    """Regression: the tag step used to report "ok … flagged for quarantine"."""

    def test_tag_step_reports_a_label_not_isolation(self):
        from assets.models import Asset
        Asset.objects.create(organization=self.msp, name='pc-1')
        pb = RemediationPlaybook.objects.create(organization=self.msp, name='Tag')
        RemediationPlaybookStep.objects.create(playbook=pb, order=10, action='quarantine_asset_flag')
        (_, status, msg), = execute_playbook(pb, self.incident, approved_by=self.user)
        self.assertEqual(status, 'tagged')
        self.assertNotEqual(status, 'ok')
        self.assertIn('not isolated', msg)
        self.assertNotIn('flagged for quarantine', msg)
        self.assertFalse(EndpointIsolationRequest.objects.exists())

    def test_isolation_step_only_records_a_request(self):
        pb = RemediationPlaybook.objects.create(organization=self.msp, name='Iso')
        RemediationPlaybookStep.objects.create(playbook=pb, order=10, action='request_isolation')
        fake = FakeVendor()
        with patch_http(fake):
            (_, status, msg), = execute_playbook(pb, self.incident, approved_by=self.user)
        self.assertEqual(status, 'requested')
        self.assertIn('awaiting approval', msg)
        req = EndpointIsolationRequest.objects.get()
        self.assertEqual((req.state, req.requested_via), ('requested', 'playbook'))
        self.assertEqual(fake.calls, [])

    def test_auto_run_playbook_never_approves_isolation(self):
        RemediationPlaybook.objects.create(organization=self.msp, name='Auto', auto_run=True)
        pb = RemediationPlaybook.objects.get(name='Auto')
        RemediationPlaybookStep.objects.create(playbook=pb, order=10, action='request_isolation')
        fake = FakeVendor()
        with patch_http(fake):
            execute_playbook(pb, self.incident)
        self.assertEqual(EndpointIsolationRequest.objects.get().state, 'requested')
        self.assertEqual(fake.calls, [])

    def test_unavailable_step_is_not_counted_ok(self):
        self.conn.endpoint_actions_enabled = False
        self.conn.save()
        pb = RemediationPlaybook.objects.create(organization=self.msp, name='Iso off')
        RemediationPlaybookStep.objects.create(playbook=pb, order=10, action='request_isolation')
        (_, status, _msg), = execute_playbook(pb, self.incident, approved_by=self.user)
        self.assertEqual(status, 'unavailable')


class ScheduledReadBackTests(_Base):
    def test_poller_reads_back_in_flight_requests(self):
        from django.core.management import call_command
        req = self._request()
        with patch_http(FakeVendor()):
            req = isolation.approve(req, self.user)
        EndpointIsolationRequest.objects.filter(pk=req.pk).update(
            last_checked_at=timezone.now() - isolation.REFRESH_EVERY * 2)
        with patch_http(FakeVendor(actions=[ISOLATED])):
            call_command('poll_security_alerts', stdout=mock.Mock())
        req.refresh_from_db()
        self.assertEqual(req.state, 'confirmed_isolated')


FLAGS = {'security_alerts_view': True, 'security_alerts_acknowledge': True}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IsolationViewTests(_Base):
    def setUp(self):
        super().setUp()
        self.tech_role = bare_role('Iso tech', **FLAGS)
        self.admin_role = bare_role('Iso admin', security_alerts_manage_connections=True, **FLAGS)
        self.tech = _staff('iso-v-tech', self.tech_role)
        self.admin = _staff('iso-v-admin', self.admin_role)
        self.admin_b = _staff('iso-v-admin-b', self.admin_role, 'selected', [self.b])

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.save()
        return c

    def test_tech_requests_but_cannot_approve(self):
        c = self.login(self.tech)
        c.post(reverse('security_alerts:incident_request_isolation', args=[self.incident.pk]),
               {'action': 'isolate', 'reason': 'ransomware'})
        req = EndpointIsolationRequest.objects.get()
        self.assertEqual(req.state, 'requested')
        fake = FakeVendor()
        with patch_http(fake):
            resp = c.post(reverse('security_alerts:isolation_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertIn(resp.status_code, (302, 403))
        req.refresh_from_db()
        self.assertEqual(req.state, 'requested')
        self.assertEqual(fake.calls, [])

    def test_admin_approves_and_page_shows_true_state(self):
        req = self._request()
        c = self.login(self.admin)
        with patch_http(FakeVendor()):
            c.post(reverse('security_alerts:isolation_decide', args=[req.pk]), {'decision': 'approve'})
        req.refresh_from_db()
        self.assertEqual(req.state, 'acknowledged')
        page = c.get(reverse('security_alerts:incident_detail', args=[self.incident.pk])).content.decode()
        self.assertIn('data-isolation-state="acknowledged"', page)
        self.assertIn('Vendor acknowledged — not confirmed', page)
        self.assertNotIn('bg-success">Confirmed isolated', page)

    def test_admin_of_another_customer_cannot_see_or_approve(self):
        req = self._request()
        c = self.login(self.admin_b)
        fake = FakeVendor()
        with patch_http(fake):
            resp = c.post(reverse('security_alerts:isolation_decide', args=[req.pk]), {'decision': 'approve'})
            refresh = c.post(reverse('security_alerts:isolation_refresh', args=[req.pk]))
            ask = c.post(reverse('security_alerts:incident_request_isolation', args=[self.incident.pk]),
                         {'action': 'isolate'})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(refresh.status_code, 404)
        self.assertEqual(ask.status_code, 404)
        req.refresh_from_db()
        self.assertEqual(req.state, 'requested')
        self.assertEqual(EndpointIsolationRequest.objects.count(), 1)
        self.assertEqual(fake.calls, [])

    def test_connection_of_another_customer_is_never_used(self):
        inc_b = SecurityIncident.objects.create(organization=self.msp, client_org=self.b, title='B',
                                                severity='high', asset_hint='pc-1')
        inc_b.alerts.add(SecurityAlert.objects.get(external_id='al-1'))   # A's alert, mis-linked
        req, _ = isolation.create_request(inc_b, user=self.user)
        self.assertEqual(req.state, 'unavailable')
        self.assertIsNone(req.connection)

    def test_get_is_refused(self):
        c = self.login(self.admin)
        self.assertEqual(c.get(reverse('security_alerts:incident_request_isolation',
                                       args=[self.incident.pk])).status_code, 405)
