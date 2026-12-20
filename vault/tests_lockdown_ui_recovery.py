"""151.14: optional web recovery of narrow lockdowns by a second
administrator (ARCHITECTURE §7.4) and the lockdown_recovery detection hook
(emergency-access incident, no mock).

Real Django test client and SQLite, synthetic users and credentials.
"""
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from vault import lockdown as ld
from vault import policy_state
from vault.models_security import VaultLockdown, VaultSecurityIncident, VaultSecuritySettings
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.tests_lockdown import _Base, _login


def _fresh(client):
    s = client.session
    s['tech_access_reauth_at'] = int(timezone.now().timestamp())
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   VAULT_NOTIFY_ASYNC=False)
class WebRecoveryTests(_Base):
    def setUp(self):
        super().setUp()
        self.admin2 = User.objects.create_superuser('lock-admin-2', 'lock-admin-2@example.test', 'pw-2nd-151!')

    def allow(self, on=True):
        sec = VaultSecuritySettings.get_solo()
        sec.ui_recovery_narrow = on
        sec.save()

    def activate_ui(self, scope='user', **kw):
        kw.setdefault('target_user', self.tech) if scope == 'user' else None
        spec = ld.ScopeSpec(scope=scope, **kw)
        with self.captureOnCommitCallbacks(execute=True):
            lockdown = ld.activate(spec, actor=self.admin, reason='test lockdown for 151.14', via='ui')
        policy_state.clear_snapshot_cache()
        return lockdown

    def post_recover(self, user, lockdown, **data):
        c = Client()
        _login(c, user)
        _fresh(c)
        base = {'confirm_text': f'RECOVER {lockdown.pk}', 'reason': 'false alarm, account verified by phone'}
        base.update(data)
        with self.captureOnCommitCallbacks(execute=True):
            resp = c.post(reverse('vault:lockdown_recover_ui', args=[lockdown.pk]), base)
        policy_state.clear_snapshot_cache()
        lockdown.refresh_from_db()
        return resp

    def test_off_by_default(self):
        self.assertFalse(VaultSecuritySettings.get_solo().ui_recovery_narrow)
        lockdown = self.activate_ui()
        resp = self.post_recover(self.admin2, lockdown)
        self.assertEqual(resp.status_code, 403)
        self.assertIsNone(lockdown.recovered_at)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_lockdown_recovery_refused',
                                                object_id=lockdown.pk).exists())

    def test_second_admin_lifts_a_user_lockdown(self):
        self.allow()
        lockdown = self.activate_ui()
        self.assertTrue(policy_state.is_locked_down(user=self.tech, channel='web'))
        resp = self.post_recover(self.admin2, lockdown)
        self.assertEqual(resp.status_code, 302)
        self.assertIsNotNone(lockdown.recovered_at)
        self.assertEqual((lockdown.recovery_method, lockdown.recovered_by_id), ('ui', self.admin2.pk))
        self.assertFalse(policy_state.is_locked_down(user=self.tech, channel='web'))
        row = AuditLog.objects.get(extra_data__operation='vault_lockdown_recovered', object_id=lockdown.pk)
        self.assertEqual(row.user_id, self.admin2.pk)
        self.assertEqual(row.extra_data.get('method'), 'ui')
        # Detection hook (no mock): an emergency-access incident naming the recovering administrator.
        incident = VaultSecurityIncident.objects.get(rule_key='emergency_access',
                                                     dedupe_key__contains=f'lockdown:{lockdown.pk}:lockdown_recovery')
        self.assertEqual(incident.actor_id, self.admin2.pk)

    def test_activator_cannot_lift_their_own_lockdown(self):
        self.allow()
        lockdown = self.activate_ui()
        self.assertEqual(self.post_recover(self.admin, lockdown).status_code, 403)
        self.assertIsNone(lockdown.recovered_at)

    def test_locked_user_cannot_lift_their_own_lockdown(self):
        self.allow()
        lockdown = self.activate_ui(target_user=self.admin2)
        self.assertEqual(self.post_recover(self.admin2, lockdown).status_code, 403)
        self.assertIsNone(lockdown.recovered_at)

    def test_install_customer_and_channel_scopes_stay_console_only(self):
        self.allow()
        for scope, kw in (('install', {}), ('customer', {'organization': self.a}), ('api', {}),
                          ('classification', {'classification': 'sensitive'})):
            lockdown = self.activate_ui(scope, **kw)
            self.assertEqual(self.post_recover(self.admin2, lockdown).status_code, 403, scope)
            self.assertIsNone(lockdown.recovered_at, scope)

    def test_console_activation_is_console_only(self):
        self.allow()
        lockdown = self.activate('user', target_user=self.tech)  # via console, activated_by=admin though
        VaultLockdown.objects.filter(pk=lockdown.pk).update(activated_by=None)
        self.assertEqual(self.post_recover(self.admin2, lockdown).status_code, 403)

    def test_needs_typed_confirmation_reason_and_fresh_identity(self):
        self.allow()
        lockdown = self.activate_ui()
        self.post_recover(self.admin2, lockdown, confirm_text='RECOVER')
        self.assertIsNone(lockdown.recovered_at)
        self.post_recover(self.admin2, lockdown, reason='short')
        self.assertIsNone(lockdown.recovered_at)
        c = Client()
        _login(c, self.admin2)  # no step-up
        c.post(reverse('vault:lockdown_recover_ui', args=[lockdown.pk]),
               {'confirm_text': f'RECOVER {lockdown.pk}', 'reason': 'false alarm, account verified by phone'})
        lockdown.refresh_from_db()
        self.assertIsNone(lockdown.recovered_at)

    def test_credentials_scope_needs_admin_at_the_customer(self):
        self.allow()
        lockdown = self.activate_ui('credentials', password_ids=(self.pa.pk,))
        self.assertEqual(self.post_recover(self.peer, lockdown).status_code, 403)  # no vault_security_admin
        self.assertIsNone(lockdown.recovered_at)
        self.assertEqual(self.post_recover(self.admin2, lockdown).status_code, 302)
        self.assertIsNotNone(lockdown.recovered_at)

    def test_setting_needs_install_admin_step_up_and_phrase_and_is_audited(self):
        c = Client()
        _login(c, self.tech)
        _fresh(c)
        self.assertEqual(c.post(reverse('vault:lockdown_ui_recovery_setting'),
                                {'confirm_text': 'ALLOW WEB RECOVERY'}).status_code, 403)
        c = Client()
        _login(c, self.admin)
        _fresh(c)
        c.post(reverse('vault:lockdown_ui_recovery_setting'), {'confirm_text': 'allow'})
        self.assertFalse(VaultSecuritySettings.get_solo().ui_recovery_narrow)
        c.post(reverse('vault:lockdown_ui_recovery_setting'), {'confirm_text': 'ALLOW WEB RECOVERY'})
        self.assertTrue(VaultSecuritySettings.get_solo().ui_recovery_narrow)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_lockdown_ui_recovery_setting').exists())
        resp = c.get(reverse('vault:lockdown_overview'))
        self.assertContains(resp, 'CONSOLE ONLY')
        c.post(reverse('vault:lockdown_ui_recovery_setting'), {'confirm_text': 'CONSOLE ONLY'})
        self.assertFalse(VaultSecuritySettings.get_solo().ui_recovery_narrow)

    def test_detail_page_shows_the_form_only_to_a_second_admin(self):
        self.allow()
        lockdown = self.activate_ui()
        c = Client()
        _login(c, self.admin2)
        self.assertContains(c.get(reverse('vault:lockdown_detail', args=[lockdown.pk])),
                            reverse('vault:lockdown_recover_ui', args=[lockdown.pk]))
        c = Client()
        _login(c, self.admin)
        resp = c.get(reverse('vault:lockdown_detail', args=[lockdown.pk]))
        self.assertNotContains(resp, reverse('vault:lockdown_recover_ui', args=[lockdown.pk]))
        self.assertContains(resp, 'other than the one who')


@override_settings(VAULT_NOTIFY_ASYNC=False)
class ConsoleRecoveryHookTests(_Base):
    def test_console_recovery_opens_an_emergency_access_incident(self):
        lockdown = self.activate('install')
        self.recover(lockdown)
        incident = VaultSecurityIncident.objects.get(rule_key='emergency_access')
        self.assertIn(f'lockdown:{lockdown.pk}:lockdown_recovery', incident.dedupe_key)
        self.assertEqual(incident.severity, 'critical')
