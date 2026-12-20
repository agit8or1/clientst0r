"""151.13: unrecognised-device step-up (enforce mode) and the rapid-copy,
privilege, policy and key change monitors.

Real Django test client and SQLite; monitors run after commit, so every
change is made inside captureOnCommitCallbacks(execute=True). Synthetic users,
customers and secrets.
"""
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from vault import detection, policy_state
from vault.models_detection import VaultDetectionRule, VaultKnownDevice
from vault.models_keystore import VaultCryptoState, VaultRootKeyRef
from vault.models_rotation import VaultKeyRotationJob
from vault.models_security import VaultSecurityIncident as Incident, VaultSecuritySettings, VaultSuspension
from vault.tests_detection import SECRET, _Base, _login, _rule
from vault.tests_extension_gate import TEST_MIDDLEWARE

DEVICE_COOKIE = 'clientst0r_offline_device'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class NewDeviceStepUpTests(_Base):
    def setUp(self):
        super().setUp()
        _login(self.c, self.tech)

    def on_device(self, name):
        self.c.cookies[DEVICE_COOKIE] = name

    def confirm_identity(self):
        from tech_access.protected import SESSION_KEY, SESSION_VIA
        s = self.c.session
        s[SESSION_KEY] = int(timezone.now().timestamp())
        s[SESSION_VIA] = 'password'
        s.save()

    def forget_confirmation(self):
        from tech_access.protected import SESSION_KEY
        s = self.c.session
        s.pop(SESSION_KEY, None)
        s.save()

    def test_monitor_mode_only_notifies(self):
        self.on_device('laptop-a')
        self.assertEqual(self.reveal(self.entry).status_code, 200)
        self.on_device('laptop-b')
        resp = self.reveal(self.entry)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Incident.objects.filter(rule_key='new_device').count(), 1)

    def test_enforce_requires_step_up_on_an_unrecognised_device_then_recognises_it(self):
        self.on_device('laptop-a')
        self.assertEqual(self.reveal(self.entry).status_code, 200)  # first device: enrolled silently
        _rule('new_device', mode='enforce', enabled=True)
        self.assertEqual(self.reveal(self.entry).status_code, 200)  # known device: no step-up
        self.on_device('laptop-b')
        resp = self.reveal(self.entry)
        self.assertNotEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body.get('code'), 'step_up_required')
        self.assertIn('not recognised', body.get('error', '') + body.get('message', '') + str(body))
        self.assertNotIn(SECRET, resp.content.decode())
        self.assertFalse(VaultKnownDevice.objects.filter(user_id=self.tech.pk).count() > 1)
        self.confirm_identity()
        resp = self.reveal(self.entry)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(VaultKnownDevice.objects.filter(user_id=self.tech.pk).count(), 2)
        self.forget_confirmation()
        self.assertEqual(self.reveal(self.entry).status_code, 200)  # recognised from now on
        incident = Incident.objects.get(rule_key='new_device')
        self.assertIn('confirmed its identity', incident.summary)
        self.assertFalse(VaultSuspension.objects.exists())

    def test_enforce_without_a_device_id_is_unrecognised(self):
        self.on_device('laptop-a')
        self.reveal(self.entry)
        _rule('new_device', mode='enforce', enabled=True)
        del self.c.cookies[DEVICE_COOKIE]
        self.assertEqual(self.reveal(self.entry).json().get('code'), 'step_up_required')

    def test_enforce_first_device_ever_is_enrolled_silently(self):
        _rule('new_device', mode='enforce', enabled=True)
        self.on_device('laptop-a')
        self.assertEqual(self.reveal(self.entry).status_code, 200)

    def test_rule_off_never_steps_up(self):
        self.on_device('laptop-a')
        self.reveal(self.entry)
        _rule('new_device', mode='enforce', enabled=False)
        self.on_device('laptop-b')
        self.assertEqual(self.reveal(self.entry).status_code, 200)

    def test_bearer_channels_are_not_stepped_up(self):
        _rule('new_device', mode='enforce', enabled=True)
        VaultKnownDevice.objects.create(user_id=self.tech.pk, device_id='x' * 16)
        for channel in ('api', 'extension', 'mobile', 'system'):
            req = SimpleNamespace(channel=channel, user=self.tech, request=SimpleNamespace(COOKIES={}))
            self.assertFalse(policy_state.new_device_step_up_required(req), channel)

    def test_detection_page_offers_enforce_for_the_device_rule(self):
        _login(self.c, self.admin)
        resp = self.c.get(reverse('vault:security_detection'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="new_device-mode"')
        self.assertNotContains(resp, 'name="new_device-suspend"')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class RapidCopyTests(_Base):
    def copy(self, entry=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.c.post(reverse('vault:copy_event', args=[(entry or self.entry).pk]))

    def test_ten_copies_in_two_minutes_alert_never_suspend(self):
        _login(self.c, self.tech)
        for _ in range(9):
            self.assertEqual(self.copy().status_code, 204)
        self.assertFalse(Incident.objects.filter(rule_key='rapid_copy').exists())
        self.assertEqual(self.copy().status_code, 204)
        incident = Incident.objects.get(rule_key='rapid_copy')
        self.assertEqual(incident.actor_id, self.tech.pk)
        self.assertIn('copies', incident.summary)
        self.assertFalse(VaultSuspension.objects.exists())

    def test_no_access_is_404_and_counts_nothing(self):
        _login(self.c, self.outsider)
        self.assertEqual(self.copy(self.entry).status_code, 404)  # entry of a customer the outsider is not in
        from vault import counters
        self.assertEqual(counters.window_sum('copy_event', actor_id=self.outsider.pk, window_seconds=300), 0)

    def test_post_only_and_signed_in_only(self):
        self.assertEqual(self.c.post(reverse('vault:copy_event', args=[self.entry.pk])).status_code, 302)
        _login(self.c, self.tech)
        self.assertEqual(self.c.get(reverse('vault:copy_event', args=[self.entry.pk])).status_code, 405)

    def test_entry_page_reports_copies_without_a_value(self):
        _login(self.c, self.tech)
        resp = self.c.get(reverse('vault:password_detail', args=[self.entry.pk]))
        self.assertContains(resp, reverse('vault:copy_event', args=[self.entry.pk]))


class PrivilegeMonitorTests(_Base):
    def incidents(self):
        return list(Incident.objects.filter(rule_key='privilege_change'))

    def test_membership_granting_reveal_is_reported(self):
        user = User.objects.create_user('priv-new', password='pw')
        with self.captureOnCommitCallbacks(execute=True):
            Membership.objects.create(user=user, organization=self.a, role=Role.ADMIN, role_template=self.full)
        [incident] = self.incidents()
        self.assertIn('priv-new', incident.summary)
        self.assertIn('vault_view_password', incident.summary)
        self.assertEqual(incident.organization_id, self.a.pk)
        self.assertEqual(incident.severity, 'high')

    def test_membership_without_vault_privilege_is_not_reported(self):
        plain = RoleTemplate.objects.create(name='priv plain', vault_view=True)
        user = User.objects.create_user('priv-plain', password='pw')
        with self.captureOnCommitCallbacks(execute=True):
            Membership.objects.create(user=user, organization=self.a, role=Role.READONLY, role_template=plain)
        self.assertEqual(self.incidents(), [])

    def test_role_gaining_security_admin_is_reported(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.full.vault_security_admin = True
            self.full.save()
        [incident] = self.incidents()
        self.assertIn('vault_security_admin', incident.summary)
        self.assertIn('detect full', incident.summary)

    def test_superuser_promotion_is_reported(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.outsider.is_superuser = True
            self.outsider.save()
        [incident] = self.incidents()
        self.assertIn('superuser', incident.summary)

    def test_rolled_back_change_reports_nothing_and_rule_off_reports_nothing(self):
        from django.db import transaction
        try:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    self.full.vault_security_admin = True
                    self.full.save()
                    raise RuntimeError('roll back')
        except RuntimeError:
            pass
        self.assertEqual(self.incidents(), [])
        _rule('privilege_change', enabled=False)
        with self.captureOnCommitCallbacks(execute=True):
            self.full.vault_security_view = True
            self.full.save()
        self.assertEqual(self.incidents(), [])


class PolicyAndKeyMonitorTests(_Base):
    def test_security_settings_change_is_a_policy_change(self):
        sec = VaultSecuritySettings.get_solo()
        with self.captureOnCommitCallbacks(execute=True):
            sec.notify_email = not sec.notify_email
            sec.save()
        [incident] = Incident.objects.filter(rule_key='policy_change')
        self.assertIn('vault security settings', incident.summary)
        self.assertIn('notify_email', incident.summary)

    def test_settings_row_created_on_first_read_is_not_reported(self):
        from vault.models_detection import VaultDetectionSettings
        VaultDetectionSettings.objects.all().delete()
        VaultSecuritySettings.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            VaultDetectionSettings.get_solo()
            VaultSecuritySettings.get_solo()
        self.assertFalse(Incident.objects.filter(rule_key='policy_change').exists())

    def test_unchanged_save_is_not_reported(self):
        rule = VaultDetectionRule.objects.get(key='reveal_burst_alert')
        with self.captureOnCommitCallbacks(execute=True):
            rule.save()
        self.assertFalse(Incident.objects.filter(rule_key='policy_change').exists())

    def test_detection_mode_change_and_switching_the_monitor_off_are_reported(self):
        with self.captureOnCommitCallbacks(execute=True):
            _rule('reveal_burst_suspend', mode='enforce')
        self.assertEqual(Incident.objects.filter(rule_key='policy_change').count(), 1)
        with self.captureOnCommitCallbacks(execute=True):
            _rule('policy_change', enabled=False)
        self.assertEqual(Incident.objects.filter(rule_key='policy_change').count(), 2)
        with self.captureOnCommitCallbacks(execute=True):
            _rule('reveal_burst_alert', threshold=12)
        self.assertEqual(Incident.objects.filter(rule_key='policy_change').count(), 2)  # now off

    def test_key_changes_are_reported_and_dry_runs_are_not(self):
        with self.captureOnCommitCallbacks(execute=True):
            ref = VaultRootKeyRef.objects.create(kid='k-test-1', fingerprint='f' * 16)
        self.assertEqual(Incident.objects.filter(rule_key='key_change').count(), 1)
        with self.captureOnCommitCallbacks(execute=True):
            ref.status = 'decrypt_only'
            ref.save()
            state = VaultCryptoState.load()
            state.envelope_writes = True
            state.save()
        self.assertEqual(Incident.objects.filter(rule_key='key_change').count(), 3)
        with self.captureOnCommitCallbacks(execute=True):
            VaultKeyRotationJob.objects.create(kind='root_rewrap', dry_run=True)
        self.assertEqual(Incident.objects.filter(rule_key='key_change').count(), 3)
        with self.captureOnCommitCallbacks(execute=True):
            VaultKeyRotationJob.objects.create(kind='root_rewrap')
        self.assertEqual(Incident.objects.filter(rule_key='key_change').count(), 4)
        for incident in Incident.objects.filter(rule_key='key_change'):
            self.assertNotIn('f' * 16, incident.summary)
            self.assertEqual(incident.severity, 'high')

    def test_change_event_never_raises(self):
        self.assertIsNone(detection.change_event('no_such_rule', summary='x'))
