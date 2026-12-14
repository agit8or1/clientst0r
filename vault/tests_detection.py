"""151.13 (WP-09): suspicious vault access detection, incidents, suspensions and notifications.

Real Django test client and the real SQLite engine; the concurrency and
snapshot tests use a separate file SQLite database with WAL and real threads
(as vault.tests_security_state does). Synthetic customers, users and secrets.
"""
import datetime
import os
import shutil
import tempfile
import threading
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connections, transaction
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault import counters, detection, notify, policy_state
from vault.disclosure import disclose
from vault.models import Password
from vault.models_detection import VaultDetectionRule, VaultDetectionSettings, VaultKnownDevice
from vault.models_security import (
    VaultAccessCounter, VaultCustomerTouch, VaultIncidentNote, VaultLockdown, VaultPolicyGeneration,
    VaultSecurityIncident as Incident, VaultSecuritySettings, VaultSuspension,
)
from vault.policy import AccessRequest, decide
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'detect-secret-151-13-Zq9'


def _login(client, user, org=None):
    """Signed in with 2FA prompted and, for members, a current customer
    (their first membership unless given): the web vault serves entries of
    the current customer only."""
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is None and not user.is_superuser:
        org = Organization.objects.filter(memberships__user=user).order_by('pk').first()
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()


def _rule(key, **values):
    VaultDetectionRule.objects.update_or_create(key=key, defaults=values)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.orgs = [Organization.objects.create(name=f'Detect {i}', slug=f'detect-151-13-{i}') for i in range(6)]
        cls.a, cls.b = cls.orgs[0], cls.orgs[1]
        cls.full = RoleTemplate.objects.create(
            name='detect full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True)
        cls.tech = User.objects.create_user('detect-tech', 'tech@example.test', 'pw')
        for org in cls.orgs:
            Membership.objects.create(user=cls.tech, organization=org, role=Role.ADMIN, role_template=cls.full)
        cls.outsider = User.objects.create_user('detect-outsider', password='pw')
        Membership.objects.create(user=cls.outsider, organization=cls.b, role=Role.ADMIN, role_template=cls.full)
        cls.admin = User.objects.create_superuser('detect-admin', 'admin@example.test', 'pw')
        cls.entries = []
        for org in cls.orgs:
            p = Password(organization=org, title=f'Router {org.pk}', username='admin')
            p.set_password(SECRET)
            p.save()
            cls.entries.append(p)
        cls.entry = cls.entries[0]

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def count(self, user, metric, n=1, org=None):
        for _ in range(n):
            counters.increment(metric, actor_id=user.pk)
            if org is not None:
                counters.touch_customer(user.pk, org.pk)

    def evaluate(self, user, metric='human_disclosure', **extra):
        with self.captureOnCommitCallbacks(execute=True):
            return detection.evaluate_metric_rules({'user_id': user.pk, 'metric': metric,
                                                    'at': timezone.now(), **extra})

    def reveal(self, entry):
        with self.captureOnCommitCallbacks(execute=True):
            return self.c.post(reverse('vault:password_reveal', args=[entry.pk]))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class RuleThresholdTests(_Base):
    def test_rules_seeded_in_monitor_mode(self):
        rows = {r.key: r for r in VaultDetectionRule.objects.all()}
        self.assertEqual(set(rows), set(detection.RULES))
        self.assertTrue(all(r.mode == 'monitor' for r in rows.values()))
        self.assertEqual((rows['reveal_burst_alert'].threshold, rows['reveal_burst_alert'].window_seconds), (10, 300))
        self.assertEqual((rows['reveal_burst_suspend'].threshold, rows['reveal_burst_suspend'].window_seconds,
                          rows['reveal_burst_suspend'].suspend_seconds), (25, 900, 900))
        self.assertEqual((rows['customer_spread'].threshold, rows['customer_spread'].window_seconds), (5, 300))
        self.assertEqual((rows['unlock_failures'].threshold, rows['unlock_failures'].window_seconds), (5, 600))

    def test_reveal_burst_alert_through_the_web_reveal_path(self):
        _login(self.c, self.tech)
        for _ in range(9):
            self.assertEqual(self.reveal(self.entry).status_code, 200)
        self.assertFalse(Incident.objects.filter(rule_key='reveal_burst_alert').exists())
        self.assertEqual(counters.window_sum('human_disclosure', actor_id=self.tech.pk, window_seconds=300), 9)
        self.assertEqual(self.reveal(self.entry).status_code, 200)
        incident = Incident.objects.get(rule_key='reveal_burst_alert')
        self.assertEqual((incident.actor_id, incident.severity, incident.organization_id),
                         (self.tech.pk, 'medium', None))
        self.assertNotIn(SECRET, incident.summary)
        # More disclosures continue the same incident (no new one, no new notification).
        with patch('vault.notify.incident_opened') as opened:
            self.reveal(self.entry)
        opened.assert_not_called()
        self.assertEqual(Incident.objects.filter(rule_key='reveal_burst_alert').count(), 1)
        self.assertEqual(Incident.objects.get(rule_key='reveal_burst_alert').occurrences, 2)

    def test_customer_spread_at_five_customers_not_four(self):
        for org in self.orgs[:4]:
            self.count(self.tech, 'human_disclosure', org=org)
        self.evaluate(self.tech)
        self.assertFalse(Incident.objects.filter(rule_key='customer_spread').exists())
        self.count(self.tech, 'human_disclosure', org=self.orgs[4])
        self.evaluate(self.tech)
        self.assertEqual(Incident.objects.get(rule_key='customer_spread').severity, 'high')

    def test_reveal_burst_suspend_monitor_mode_records_without_suspending(self):
        self.count(self.tech, 'human_disclosure', 24)
        self.evaluate(self.tech)
        self.assertFalse(Incident.objects.filter(rule_key='reveal_burst_suspend').exists())
        self.count(self.tech, 'human_disclosure')
        self.evaluate(self.tech)
        incident = Incident.objects.get(rule_key='reveal_burst_suspend')
        self.assertIn('Monitor mode', incident.summary)
        self.assertFalse(VaultSuspension.objects.exists())

    def test_reveal_burst_suspend_enforce_mode_suspends(self):
        _rule('reveal_burst_suspend', mode='enforce')
        self.count(self.tech, 'human_disclosure', 25)
        self.evaluate(self.tech)
        suspension = VaultSuspension.objects.get(user=self.tech)
        self.assertEqual(suspension.rule_key, 'reveal_burst_suspend')
        self.assertEqual(suspension.incident.rule_key, 'reveal_burst_suspend')
        self.assertAlmostEqual((suspension.expires_at - suspension.created_at).total_seconds(), 900, delta=1)
        self.assertTrue(policy_state.is_suspended(self.tech, 'web'))

    def test_unlock_failures_from_real_step_up_failures(self):
        from tech_access.protected import reauthenticate
        _rule('unlock_failures', mode='enforce')
        req = RequestFactory().post('/x/')
        req.user = self.tech
        from django.contrib.sessions.backends.db import SessionStore
        req.session = SessionStore()
        req.session.create()
        from vault.generation import session_generation
        before = session_generation(self.tech)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(4):
                self.assertTrue(reauthenticate(req, 'wrong-password'))
        self.assertFalse(Incident.objects.filter(rule_key='unlock_failures').exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(reauthenticate(req, 'wrong-password'))
        self.assertTrue(Incident.objects.filter(rule_key='unlock_failures', actor_id=self.tech.pk).exists())
        self.assertTrue(VaultSuspension.objects.filter(user=self.tech, rule_key='unlock_failures').exists())
        self.assertGreater(session_generation(self.tech), before)

    def test_extension_totp_metric_is_separate(self):
        self.assertEqual(detection.disclosure_metric(None, channel='extension', field='totp_code', action='read'),
                         'extension_totp')
        self.count(self.tech, 'extension_totp', 29)
        self.evaluate(self.tech, metric='extension_totp')
        self.assertFalse(Incident.objects.exists())  # not a reveal burst, below its own threshold
        self.count(self.tech, 'extension_totp')
        self.evaluate(self.tech, metric='extension_totp')
        self.assertEqual(list(Incident.objects.values_list('rule_key', flat=True)), ['extension_totp_volume'])

    def test_automated_server_use_is_not_counted(self):
        req = RequestFactory().post('/x/')
        req.user = self.tech
        access = AccessRequest(user=self.tech, request=req, channel='web', action='server_use',
                               credential=self.entry, purpose='automated')
        with self.captureOnCommitCallbacks(execute=True):
            disclose(req, self.entry, action='check', consume=False, channel='web', field='password',
                     description='breach check', access=access)
        self.assertEqual(counters.window_sum('human_disclosure', actor_id=self.tech.pk, window_seconds=900), 0)
        self.assertEqual(counters.window_sum('automated_use', actor_id=self.tech.pk, window_seconds=900), 1)
        self.assertFalse(VaultCustomerTouch.objects.exists())

    def test_disabled_rule_does_not_fire(self):
        _rule('reveal_burst_alert', enabled=False)
        self.count(self.tech, 'human_disclosure', 12)
        self.evaluate(self.tech)
        self.assertFalse(Incident.objects.filter(rule_key='reveal_burst_alert').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class DosAndSuspensionScopeTests(_Base):
    def test_other_users_failed_attempts_never_suspend_the_victim(self):
        _rule('reveal_burst_suspend', mode='enforce', threshold=3)
        _rule('denied_attempts', threshold=3)
        _login(self.c, self.outsider)
        for _ in range(5):
            resp = self.reveal(self.entry)  # customer A's entry: outsider is not a member
            self.assertIn(resp.status_code, (403, 404))
            self.assertNotIn(SECRET.encode(), resp.content)
        self.assertEqual(counters.window_sum('human_disclosure', actor_id=self.tech.pk, window_seconds=900), 0)
        self.assertFalse(VaultSuspension.objects.exists())
        self.assertFalse(policy_state.is_suspended(self.tech, 'web'))
        if counters.window_sum('denied_attempt', actor_id=self.outsider.pk, window_seconds=600) >= 3:
            self.assertEqual(Incident.objects.get(rule_key='denied_attempts').actor_id, self.outsider.pk)
        with self.assertRaises(ValueError):
            counters.suspendable_count(self.tech, 'denied_attempt', 900)

    def test_denied_attempts_counted_against_the_attempting_actor(self):
        req = RequestFactory().post('/x/')
        req.user = self.outsider
        access = AccessRequest(user=self.outsider, request=req, channel='web', action='reveal_password',
                               credential=self.entry)
        decision = decide(access)
        self.assertFalse(decision.allowed)
        from vault.policy import audit_denial
        with self.captureOnCommitCallbacks(execute=True):
            audit_denial(access, decision)
        self.assertEqual(counters.window_sum('denied_attempt', actor_id=self.outsider.pk, window_seconds=600), 1)
        self.assertEqual(VaultAccessCounter.objects.filter(actor_id=self.tech.pk).count(), 0)

    def test_suspension_blocks_disclosures_but_not_login_or_metadata(self):
        VaultSuspension.objects.create(user=self.tech, rule_key='reveal_burst_suspend', dedupe_key='t:1',
                                       expires_at=timezone.now() + datetime.timedelta(minutes=15))
        policy_state.clear_snapshot_cache()
        from django.contrib.auth import authenticate
        self.assertEqual(authenticate(RequestFactory().post('/login/'), username='detect-tech', password='pw'),
                         self.tech)  # sign-in works
        _login(self.c, self.tech)
        resp = self.reveal(self.entry)
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn(SECRET.encode(), resp.content)
        self.assertEqual(self.c.get(reverse('vault:password_detail', args=[self.entry.pk])).status_code, 200)
        self.assertEqual(self.c.get(reverse('vault:password_list')).status_code, 200)
        req = RequestFactory().get('/x/')
        req.user = self.tech
        for action in ('list', 'view_metadata', 'request_approval'):
            self.assertNotEqual(decide(AccessRequest(user=self.tech, request=req, channel='web', action=action,
                                                     credential=self.entry)).code, 'vault_suspended', action)
        self.assertEqual(decide(AccessRequest(user=self.tech, request=req, channel='web', action='totp_code',
                                              credential=self.entry)).code, 'vault_suspended')

    def test_lifting_a_suspension_allows_disclosures_again(self):
        _rule('reveal_burst_suspend', mode='enforce')
        self.count(self.tech, 'human_disclosure', 25)
        self.evaluate(self.tech)
        incident = Incident.objects.get(rule_key='reveal_burst_suspend')
        suspension = VaultSuspension.objects.get(user=self.tech)
        _login(self.c, self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.c.post(reverse('vault:security_incident_action', args=[incident.pk]),
                               {'action': 'lift', 'suspension': suspension.pk})
        self.assertEqual(resp.status_code, 302)
        suspension.refresh_from_db()
        self.assertIsNotNone(suspension.lifted_at)
        self.assertFalse(policy_state.is_suspended(self.tech, 'web'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class EventRuleTests(_Base):
    def test_business_hours_fixed(self):
        det = VaultDetectionSettings.get_solo()
        det.business_hours_source = 'fixed'
        det.business_days = [0, 1, 2, 3, 4]
        det.save()
        tz = timezone.get_current_timezone()
        monday_noon = timezone.make_aware(datetime.datetime(2026, 12, 14, 12, 0), tz)
        monday_night = timezone.make_aware(datetime.datetime(2026, 12, 14, 22, 0), tz)
        sunday_noon = timezone.make_aware(datetime.datetime(2026, 12, 13, 12, 0), tz)
        self.assertTrue(detection.in_business_hours(monday_noon))
        self.assertFalse(detection.in_business_hours(monday_night))
        self.assertFalse(detection.in_business_hours(sunday_noon))

    def test_critical_after_hours_notifies_and_not_in_hours(self):
        det = VaultDetectionSettings.get_solo()
        det.business_hours_source = 'fixed'
        det.business_days = []  # never business hours
        det.save()
        ctx = {'user_id': self.tech.pk, 'metric': 'human_disclosure', 'organization_id': self.a.pk,
               'password_id': self.entry.pk, 'classification': 'standard', 'device_id': '', 'channel': 'web',
               'at': timezone.now()}
        with self.captureOnCommitCallbacks(execute=True):
            detection.evaluate_disclosure(ctx)
        self.assertFalse(Incident.objects.exists())
        with patch('vault.notify.incident_opened') as opened, self.captureOnCommitCallbacks(execute=True):
            detection.evaluate_disclosure(dict(ctx, classification='critical'))
        incident = Incident.objects.get(rule_key='critical_after_hours')
        self.assertEqual((incident.organization_id, incident.severity), (self.a.pk, 'high'))
        opened.assert_called_once()
        det.business_days = list(range(7))
        det.business_start, det.business_end = datetime.time(0, 0), datetime.time(23, 59, 59)
        det.save()
        Incident.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            detection.evaluate_disclosure(dict(ctx, classification='critical',
                                               at=timezone.make_aware(datetime.datetime(2026, 12, 14, 12, 0))))
        self.assertFalse(Incident.objects.exists())

    def test_new_device_first_device_silent_second_alerts_once(self):
        ctx = {'user_id': self.tech.pk, 'metric': 'human_disclosure', 'organization_id': self.a.pk,
               'password_id': self.entry.pk, 'classification': '', 'channel': 'web', 'at': timezone.now()}
        with self.captureOnCommitCallbacks(execute=True):
            detection.evaluate_disclosure(dict(ctx, device_id='aaaa1111'))
            detection.evaluate_disclosure(dict(ctx, device_id='aaaa1111'))
        self.assertFalse(Incident.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            detection.evaluate_disclosure(dict(ctx, device_id='bbbb2222'))
            detection.evaluate_disclosure(dict(ctx, device_id='bbbb2222'))
        self.assertEqual(Incident.objects.filter(rule_key='new_device').count(), 1)
        self.assertEqual(VaultKnownDevice.objects.filter(user_id=self.tech.pk).count(), 2)

    def test_break_glass_is_an_emergency_incident(self):
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)
        _login(self.c, self.tech)
        with patch('vault.notify.incident_opened') as opened, self.captureOnCommitCallbacks(execute=True):
            resp = self.c.post(reverse('vault:password_break_glass', args=[self.entry.pk]),
                               {'justification': 'Production outage, the on-call admin is unreachable now.'})
        self.assertEqual(resp.status_code, 200, resp.content)
        incident = Incident.objects.get(rule_key='emergency_access')
        self.assertEqual((incident.severity, incident.organization_id, incident.actor_id),
                         ('critical', self.a.pk, self.tech.pk))
        opened.assert_called_once()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False, WEBHOOK_DELIVERY_ASYNC=False)
class NotificationTests(_Base):
    def _incident(self, org=None, severity='high', rule='customer_spread'):
        return Incident.objects.create(rule_key=rule, severity=severity, actor_id=self.tech.pk,
                                       organization=org, dedupe_key=f'{rule}:{org}:{severity}',
                                       summary='detect-tech: 5 customers in 5 minutes (threshold 5).')

    def test_messages_and_ticket_contain_no_secret(self):
        _login(self.c, self.tech)
        for _ in range(10):
            self.reveal(self.entry)
        incident = Incident.objects.get(rule_key='reveal_burst_alert')
        subject, body = notify.build_message(incident)
        t_subject, t_body = notify.ticket_text(incident)
        for text in (subject, body, t_subject, t_body, str(notify.webhook_payload(incident)), incident.summary):
            self.assertNotIn(SECRET, text)
            self.assertNotIn(self.entry.username + ':', text)

    def test_ticket_opened_once_for_configured_queue(self):
        from psa.models import Queue, TicketPriority, TicketStatus, TicketType
        queue = Queue.objects.filter(is_active=True).first() or Queue.objects.create(name='Security')
        if not (TicketPriority.objects.exists() and TicketStatus.objects.exists() and TicketType.objects.exists()):
            self.skipTest('service desk lookups not seeded in this database')
        sec = VaultSecuritySettings.get_solo()
        sec.ticket_queue = queue
        sec.ticket_min_severity = 'high'
        sec.save()
        incident = self._incident(org=self.a)
        result = notify.deliver('opened', incident.pk)
        incident.refresh_from_db()
        self.assertIsNotNone(result['ticket'])
        self.assertEqual(incident.ticket.organization_id, self.a.pk)
        self.assertEqual((incident.ticket.visibility, incident.ticket.client_can_view), ('staff', False))
        self.assertNotIn(SECRET, incident.ticket.description)
        self.assertIsNone(notify.deliver('opened', incident.pk)['ticket'])  # one ticket per incident
        low = self._incident(org=self.a, severity='low', rule='new_device')
        self.assertIsNone(notify.deliver('opened', low.pk)['ticket'])
        wide = self._incident(org=None)
        self.assertIsNone(notify.deliver('opened', wide.pk)['ticket'])  # no ticket customer configured

    def test_customer_webhooks_never_receive_install_wide_incidents(self):
        with patch('core.webhook_events.fire') as fire:
            notify.deliver('opened', self._incident(org=None).pk)
            fire.assert_not_called()
            scoped = self._incident(org=self.a, rule='critical_after_hours')
            notify.deliver('opened', scoped.pk)
        fire.assert_called_once()
        event, org, payload = fire.call_args[0]
        self.assertEqual((event, org.pk), ('vault.incident.opened', self.a.pk))
        self.assertEqual(set(payload), {'incident_id', 'rule', 'severity', 'status', 'occurrences',
                                        'first_seen', 'last_seen'})
        from core.webhook_events import SUPPORTED_EVENTS
        self.assertIn('vault.incident.opened', SUPPORTED_EVENTS)

    def test_email_goes_to_security_admins_only_for_high(self):
        recipients = notify.security_admins(None)
        self.assertIn(self.admin, recipients)
        self.assertNotIn(self.tech, recipients)
        with patch('vault.notify._send_email', return_value=1) as send:
            notify.deliver('opened', self._incident(severity='medium', rule='reveal_burst_alert').pk)
            send.assert_not_called()
            notify.deliver('opened', self._incident(severity='high').pk)
            send.assert_called_once()

    def test_system_warning_and_bell(self):
        self._incident(org=None, severity='critical', rule='emergency_access')
        warnings = detection.system_warnings()
        self.assertEqual(warnings[0]['category'], 'vault_security')
        self.assertNotIn(SECRET, str(warnings))
        self.assertEqual(detection.bell_count(self.admin), 1)
        self.assertIsNone(detection.bell_count(self.tech))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class IncidentViewTests(_Base):
    def setUp(self):
        super().setUp()
        self.wide = Incident.objects.create(rule_key='customer_spread', severity='high', actor_id=self.tech.pk,
                                            dedupe_key='v:wide', summary='spread')
        self.scoped = Incident.objects.create(rule_key='critical_after_hours', severity='high',
                                              actor_id=self.tech.pk, organization=self.a, dedupe_key='v:a',
                                              summary='after hours')

    def test_view_permission_required(self):
        _login(self.c, self.tech)
        self.assertEqual(self.c.get(reverse('vault:security_incidents')).status_code, 403)
        self.assertEqual(self.c.get(reverse('vault:security_incident_detail', args=[self.wide.pk])).status_code,
                         403)
        self.assertEqual(self.c.get(reverse('vault:security_detection')).status_code, 403)
        resp = self.c.post(reverse('vault:security_incident_action', args=[self.wide.pk]), {'action': 'acknowledge'})
        self.assertEqual(resp.status_code, 403)

    def test_customer_scoped_viewer_sees_only_their_customer(self):
        viewer = User.objects.create_user('detect-sec-viewer', password='pw')
        _make_msp_tech(viewer, explicit_role=False)
        template = RoleTemplate.objects.create(name='detect sec view', vault_view=True, vault_security_view=True)
        Membership.objects.create(user=viewer, organization=self.a, role=Role.READONLY, role_template=template)
        _login(self.c, viewer)
        resp = self.c.get(reverse('vault:security_incidents'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'href="{reverse("vault:security_incident_detail", args=[self.scoped.pk])}"')
        self.assertNotContains(resp, f'href="{reverse("vault:security_incident_detail", args=[self.wide.pk])}"')
        self.assertEqual(self.c.get(reverse('vault:security_incident_detail', args=[self.wide.pk])).status_code,
                         404)
        resp = self.c.post(reverse('vault:security_incident_action', args=[self.scoped.pk]),
                           {'action': 'acknowledge'})
        self.assertEqual(resp.status_code, 403)  # viewing is not acting

    def test_acknowledge_note_resolve_reopen(self):
        _login(self.c, self.admin)
        url = reverse('vault:security_incident_action', args=[self.wide.pk])
        self.assertEqual(self.c.get(reverse('vault:security_incidents')).status_code, 200)
        self.assertEqual(self.c.get(reverse('vault:security_incident_detail', args=[self.wide.pk])).status_code,
                         200)
        self.c.post(url, {'action': 'acknowledge'})
        self.wide.refresh_from_db()
        self.assertEqual((self.wide.status, self.wide.acknowledged_by_id), ('acknowledged', self.admin.pk))
        self.c.post(url, {'action': 'note', 'body': 'Asked the technician; reviewing the reveals.'})
        self.assertEqual(VaultIncidentNote.objects.get(incident=self.wide).author_id, self.admin.pk)
        self.c.post(url, {'action': 'resolve', 'resolution': ''})
        self.wide.refresh_from_db()
        self.assertEqual(self.wide.status, 'acknowledged')  # a resolution text is required
        with patch('vault.notify.incident_resolved') as resolved:
            self.c.post(url, {'action': 'resolve', 'resolution': 'Planned migration work, confirmed.'})
        resolved.assert_called_once()
        self.wide.refresh_from_db()
        self.assertEqual((self.wide.status, self.wide.resolved_by_id), ('resolved', self.admin.pk))
        self.c.post(url, {'action': 'reopen'})
        self.wide.refresh_from_db()
        self.assertEqual(self.wide.status, 'open')
        from audit.models import AuditLog
        ops = set(AuditLog.objects.filter(object_type='vault_security_incident', object_id=self.wide.pk)
                  .values_list('extra_data__operation', flat=True))
        self.assertTrue({'vault_incident_acknowledged', 'vault_incident_note', 'vault_incident_resolved',
                         'vault_incident_reopened'} <= ops)

    def test_detection_settings_need_confirmation_and_are_audited(self):
        _login(self.c, self.admin)
        self.assertEqual(self.c.get(reverse('vault:security_detection')).status_code, 200)
        data = {'business_hours_source': 'fixed', 'business_start': '07:00', 'business_end': '19:00',
                'business_days': ['0', '1', '2'], 'ticket_min_severity': 'high', 'notify_email': 'on'}
        for key, rule in detection.RULES.items():
            data.update({f'{key}-enabled': 'on', f'{key}-severity': rule.severity,
                         f'{key}-threshold': str(rule.threshold), f'{key}-window': str(rule.window_seconds // 60)})
            if rule.enforceable:
                data.update({f'{key}-mode': 'monitor', f'{key}-suspend': str(rule.suspend_seconds // 60)})
        data['reveal_burst_suspend-mode'] = 'enforce'
        data['reveal_burst_alert-threshold'] = '15'
        self.c.post(reverse('vault:security_detection'), data)  # no identity confirmation
        self.assertEqual(VaultDetectionRule.objects.get(key='reveal_burst_suspend').mode, 'monitor')
        self.c.post(reverse('vault:security_detection'), dict(data, confirm_password='pw'))
        self.assertEqual(VaultDetectionRule.objects.get(key='reveal_burst_suspend').mode, 'enforce')
        self.assertEqual(VaultDetectionRule.objects.get(key='reveal_burst_alert').threshold, 15)
        det = VaultDetectionSettings.get_solo()
        self.assertEqual((det.business_hours_source, det.business_days), ('fixed', [0, 1, 2]))
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_detection_settings_change').exists())
        bad = dict(data, confirm_password='pw')
        bad['reveal_burst_alert-threshold'] = '0'
        self.c.post(reverse('vault:security_detection'), bad)
        self.assertEqual(VaultDetectionRule.objects.get(key='reveal_burst_alert').threshold, 15)


class PruneTests(_Base):
    def test_prune_command_deletes_old_buckets_only(self):
        from django.core.management import call_command
        old = timezone.now() - datetime.timedelta(days=2)
        counters.increment('human_disclosure', actor_id=self.tech.pk, at=old)
        counters.increment('human_disclosure', actor_id=self.tech.pk)
        call_command('vault_detection_prune', stdout=open(os.devnull, 'w'))
        self.assertEqual(VaultAccessCounter.objects.count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False, WEBHOOK_DELIVERY_ASYNC=False)
class SecurityAlertsMirrorTests(_Base):
    def _incident(self, org=None, severity='high', rule='customer_spread', key=None):
        return Incident.objects.create(rule_key=rule, severity=severity, actor_id=self.tech.pk, organization=org,
                                       dedupe_key=key or f'm:{rule}:{org}:{severity}',
                                       summary=f'detect-tech touched Detect 2 and {SECRET}')

    def test_high_incident_mirrored_once_and_resolved_with_it(self):
        from security_alerts.models import SecurityIncident
        incident = self._incident(org=self.a)
        mirror_id = notify.deliver('opened', incident.pk)['mirror']
        mirror = SecurityIncident.objects.get(pk=mirror_id)
        self.assertEqual((mirror.organization_id, mirror.client_org_id, mirror.severity, mirror.status),
                         (self.a.pk, self.a.pk, 'high', 'open'))
        self.assertIn(reverse('vault:security_incident_detail', args=[incident.pk]), mirror.description)
        for text in (mirror.title, mirror.description, ' '.join(e.message for e in mirror.events.all())):
            self.assertNotIn(SECRET, text)  # the summary is never copied
        self.assertEqual(notify.deliver('opened', incident.pk)['mirror'], mirror_id)
        self.assertEqual(SecurityIncident.objects.filter(asset_hint=notify.mirror_hint(incident)).count(), 1)
        notify.deliver('resolved', incident.pk)
        mirror.refresh_from_db()
        self.assertEqual(mirror.status, 'resolved')

    def test_low_severity_module_off_and_install_wide_without_company_are_not_mirrored(self):
        from security_alerts.models import SecurityIncident
        self.assertIsNone(notify.deliver('opened', self._incident(org=self.a, severity='medium',
                                                                    rule='reveal_burst_alert').pk)['mirror'])
        self.assertIsNone(notify.deliver('opened', self._incident(org=None).pk)['mirror'])
        with patch('core.feature_gates.feature_on', return_value=False):
            self.assertIsNone(notify.deliver('opened', self._incident(org=self.b).pk)['mirror'])
        self.assertFalse(SecurityIncident.objects.filter(asset_hint__startswith='vault-incident-').exists())
        det = VaultDetectionSettings.get_solo()
        det.ticket_organization = self.orgs[5]
        det.save()
        wide = self._incident(org=None, severity='critical', rule='emergency_access')
        mirror = SecurityIncident.objects.get(pk=notify.deliver('opened', wide.pk)['mirror'])
        self.assertEqual((mirror.organization_id, mirror.client_org_id), (self.orgs[5].pk, None))
        self.assertIn('install-wide', mirror.title)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False, WEBHOOK_DELIVERY_ASYNC=False)
class DigestTests(_Base):
    def setUp(self):
        super().setUp()
        notify._last_digest_check = 0.0

    def test_repeats_notify_once_then_digest_at_most_every_15_minutes(self):
        _rule('reveal_burst_alert', threshold=2)
        self.count(self.tech, 'human_disclosure', 2)
        self.evaluate(self.tech)  # opens the incident and notifies once
        with patch('vault.notify.incident_opened') as opened, patch('vault.notify.send_digest') as digest:
            for _ in range(3):
                self.count(self.tech, 'human_disclosure')
                self.evaluate(self.tech)
                notify._last_digest_check = 0.0
        opened.assert_not_called()  # repeats never send another opening notification
        incident = Incident.objects.get(rule_key='reveal_burst_alert')
        self.assertEqual(incident.occurrences, 4)
        self.assertTrue(digest.called)  # repeats queue a digest check

        now = timezone.now()
        Incident.objects.filter(pk=incident.pk).update(first_seen=now - datetime.timedelta(minutes=5))
        with patch('vault.notify._send_email', return_value=1) as email:
            first = notify.send_digest(now=now)
        self.assertTrue(first['sent'])
        self.assertEqual(first['incidents'], 1)
        email.assert_not_called()  # medium incidents: push only
        self.assertFalse(notify.send_digest(now=now + datetime.timedelta(minutes=5))['sent'])  # too soon
        Incident.objects.filter(pk=incident.pk).update(last_seen=now + datetime.timedelta(minutes=10),
                                                       occurrences=9)
        self.assertFalse(notify.send_digest(now=now + datetime.timedelta(minutes=14))['sent'])
        later = notify.send_digest(now=now + datetime.timedelta(minutes=16))
        self.assertTrue(later['sent'])
        self.assertFalse(notify.send_digest(now=now + datetime.timedelta(minutes=40))['sent'])  # nothing new

    def test_digest_is_claimed_once_and_carries_no_secret(self):
        now = timezone.now()
        incident = Incident.objects.create(
            rule_key='customer_spread', severity='high', actor_id=self.tech.pk, organization=self.a,
            dedupe_key='d:1', summary=SECRET, occurrences=4, first_seen=now - datetime.timedelta(minutes=3),
            last_seen=now - datetime.timedelta(minutes=1))
        Incident.objects.create(rule_key='new_device', severity='low', actor_id=self.tech.pk, dedupe_key='d:2',
                                first_seen=now - datetime.timedelta(minutes=2),
                                last_seen=now - datetime.timedelta(minutes=2))  # single occurrence: no digest
        subject, body = notify.digest_message([incident], now)
        self.assertNotIn(SECRET, subject + body)
        self.assertIn(f'#{incident.pk}', body)
        with patch('vault.notify._send_email', return_value=1) as email:
            done = notify.send_digest(now=now)
            self.assertFalse(notify.send_digest(now=now)['sent'])  # the slot is taken
        self.assertEqual(done['incidents'], 1)
        self.assertEqual(email.call_count, 1)  # the superuser; the technician holds no security permission
        self.assertEqual(email.call_args[0][0], [self.admin])
        self.assertEqual(VaultDetectionSettings.get_solo().last_digest_at, now)

    def test_prune_command_sends_a_due_digest(self):
        from django.core.management import call_command
        now = timezone.now()
        Incident.objects.create(rule_key='customer_spread', severity='high', actor_id=self.tech.pk,
                                dedupe_key='d:p', occurrences=3, first_seen=now - datetime.timedelta(minutes=4),
                                last_seen=now - datetime.timedelta(minutes=1))
        with patch('vault.notify._send_email', return_value=1):
            call_command('vault_detection_prune', stdout=open(os.devnull, 'w'))
        self.assertIsNotNone(VaultDetectionSettings.get_solo().last_digest_at)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class Customer360CountTests(_Base):
    def setUp(self):
        super().setUp()
        Incident.objects.create(rule_key='critical_after_hours', severity='high', actor_id=self.tech.pk,
                                organization=self.a, dedupe_key='c:a1')
        Incident.objects.create(rule_key='customer_spread', severity='high', actor_id=self.tech.pk,
                                organization=self.a, dedupe_key='c:a2', status='resolved')
        Incident.objects.create(rule_key='customer_spread', severity='high', actor_id=self.tech.pk,
                                dedupe_key='c:wide')

    def test_count_only_for_vault_security_viewers_of_that_customer(self):
        info = detection.customer_open_incidents(self.admin, self.a)
        self.assertEqual(info['count'], 1)
        self.assertIn(f'org={self.a.pk}', info['url'])
        self.assertIsNone(detection.customer_open_incidents(self.tech, self.a))
        viewer = User.objects.create_user('detect-c360-viewer', password='pw')
        _make_msp_tech(viewer, explicit_role=False)
        template = RoleTemplate.objects.create(name='detect c360 view', vault_view=True, vault_security_view=True)
        Membership.objects.create(user=viewer, organization=self.a, role=Role.READONLY, role_template=template)
        self.assertEqual(detection.customer_open_incidents(viewer, self.a)['count'], 1)
        self.assertIsNone(detection.customer_open_incidents(viewer, self.b))

    def test_customer_page_security_section_shows_the_count(self):
        _login(self.c, self.admin)
        url = reverse('accounts:organization_detail', args=[self.a.pk]) + '?tab=security'
        resp = self.c.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-c360-vault-incidents="1"')
        self.assertContains(resp, f'?org={self.a.pk}&amp;status=open')


# --- real threads on a file database ------------------------------------------------

ALIAS = 'vault_wp09_file'
FILE_MODELS = (User, VaultPolicyGeneration, Incident, VaultIncidentNote, VaultLockdown, VaultSuspension,
               VaultAccessCounter, VaultCustomerTouch, VaultDetectionRule, VaultDetectionSettings, VaultKnownDevice)


class FileDatabaseTests(SimpleTestCase):
    """Separate connections per thread on a WAL file database (production options)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.mkdtemp(prefix='vault-wp09-')
        options = dict(connections.databases['default'].get('OPTIONS') or {})
        options.setdefault('timeout', 20)
        options.setdefault('transaction_mode', 'IMMEDIATE')
        options.setdefault('init_command', 'PRAGMA journal_mode=WAL;PRAGMA busy_timeout=20000')
        connections.databases[ALIAS] = dict(connections.databases['default'],
                                            NAME=os.path.join(cls.tmp, 'detect.sqlite3'), OPTIONS=options,
                                            TEST={}, CONN_MAX_AGE=0, ATOMIC_REQUESTS=False)
        cls.databases = frozenset({ALIAS})
        try:
            with connections[ALIAS].schema_editor() as editor:
                for model in FILE_MODELS:
                    editor.create_model(model)
            users = User.objects.db_manager(ALIAS)
            users.bulk_create([User(username='wp09-file-user', password='!')])
            cls.user = users.get(username='wp09-file-user')
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            connections[ALIAS].close()
        except Exception:
            pass
        connections.databases.pop(ALIAS, None)
        try:
            delattr(connections._connections, ALIAS)
        except AttributeError:
            pass
        policy_state.clear_snapshot_cache()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        policy_state.clear_snapshot_cache()
        for model in (Incident, VaultSuspension, VaultAccessCounter, VaultLockdown):
            model.objects.using(ALIAS).all().delete()

    def test_concurrent_disclosures_make_one_incident_and_one_notification(self):
        for _ in range(8):
            counters.increment('human_disclosure', actor_id=self.user.pk, using=ALIAS)
        barrier = threading.Barrier(2)
        errors, calls, lock = [], [], threading.Lock()

        def fake_opened(incident_id, using=None):
            with lock:
                calls.append(incident_id)

        def worker():
            try:
                with transaction.atomic(using=ALIAS):
                    counters.increment('human_disclosure', actor_id=self.user.pk, using=ALIAS)
                barrier.wait(30)
                detection.evaluate_metric_rules({'user_id': self.user.pk, 'metric': 'human_disclosure',
                                                 'at': timezone.now()}, using=ALIAS)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections[ALIAS].close()

        with patch('vault.notify.incident_opened', side_effect=fake_opened), patch('vault.notify.digest_due'):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        if errors:
            raise errors[0]
        incidents = list(Incident.objects.using(ALIAS).filter(rule_key='reveal_burst_alert'))
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0].occurrences, 2)
        self.assertEqual(calls, [incidents[0].pk])

    def test_rolled_back_snapshot_is_not_served_after_the_generation_is_reused(self):
        """Known finding fixed in 151.13: Django reuses one Atomic object for
        every call of an @transaction.atomic function, so a snapshot tied to
        that object survived a rollback and was served when a later committed
        change reused the same generation number."""

        class Rollback(Exception):
            pass

        @transaction.atomic(using=ALIAS)
        def change(make_lockdown):
            if make_lockdown:
                VaultLockdown.objects.using(ALIAS).create(scope='install', reason='rolled back')
                snap = policy_state.snapshot(using=ALIAS)
                self.assertEqual(len(snap.lockdowns), 1)  # the transaction sees its own change
                raise Rollback
            VaultSuspension.objects.using(ALIAS).create(user_id=self.user.pk, rule_key='t', dedupe_key='t:snap')
            return policy_state.snapshot(using=ALIAS)

        start = policy_state.policy_generation(using=ALIAS)
        with self.assertRaises(Rollback):
            change(True)
        inside = change(False)  # commits; reuses generation start + 1
        self.assertEqual(policy_state.policy_generation(using=ALIAS), start + 1)
        self.assertEqual((len(inside.lockdowns), len(inside.suspensions)), (0, 1))
        after = policy_state.snapshot(using=ALIAS)
        self.assertEqual((len(after.lockdowns), len(after.suspensions)), (0, 1))
        self.assertFalse(policy_state.is_locked_down(channel='web', using=ALIAS))
