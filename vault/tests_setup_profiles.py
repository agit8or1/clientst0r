"""151.22: applying a vault security profile (shows exactly what changes,
typed confirmation, step-up, audited, only what differs is saved, refused
until recovery is ready), custom mode, the validation run and the lockdown
recovery code step in the setup guide. Real Django test client and SQLite.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import HardwareKeySettings
from audit.models import AuditLog
from core.models import Organization
from vault import lockdown as ld
from vault import policy_state, setup_profiles
from vault.models_detection import VaultDetectionRule
from vault.models_security import VaultSecuritySettings
from vault.tests_extension_gate import TEST_MIDDLEWARE

PW = 'profile-admin-pw-151!'


def _login(client, user, fresh=True):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if fresh:
        s['tech_access_reauth_at'] = int(timezone.now().timestamp())
    s.save()


def _modes():
    return dict(VaultDetectionRule.objects.values_list('key', 'mode'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class ProfileApplyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Prof A', slug='prof-151-22-a')
        cls.admin = User.objects.create_superuser('prof-admin', 'prof-admin@example.test', PW)

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()
        self.url = reverse('vault:security_setup')
        self.apply_url = reverse('vault:security_setup_apply')

    def ready(self):
        ld.set_recovery_code(via='console')

    def apply(self, profile, confirm=None, **extra):
        data = {'profile': profile, 'confirm_text': confirm if confirm is not None
                else setup_profiles.confirmation_phrase(profile)}
        data.update(extra)
        return self.c.post(self.apply_url, data, follow=True)

    def test_plan_lists_exactly_what_changes_and_get_saves_nothing(self):
        self.ready()
        before = _modes()
        _login(self.c, self.admin)
        resp = self.c.get(self.url, {'profile': 'maximum'})
        self.assertContains(resp, 'data-section="apply"')
        plan = setup_profiles.plan('maximum')
        self.assertEqual({c.key for c in plan.changes} >= {'rule:reveal_burst_suspend:mode', 'rule:unlock_failures:mode',
                                                           'rule:new_device:mode', 'hardware_mode'}, True)
        self.assertContains(resp, f'data-plan-changes="{len(plan.changes)}"')
        self.assertEqual(_modes(), before)

    def test_refused_until_recovery_is_ready(self):
        _login(self.c, self.admin)
        self.assertIn('recovery code', ' '.join(setup_profiles.plan('enhanced').gate_problems))
        resp = self.apply('enhanced')
        self.assertContains(resp, 'Recovery is not ready')
        self.assertEqual(_modes()['reveal_burst_suspend'], 'monitor')

    def test_apply_enhanced_needs_phrase_step_up_and_audits_changes(self):
        self.ready()
        _login(self.c, self.admin, fresh=False)
        self.apply('enhanced')
        self.assertEqual(_modes()['reveal_burst_suspend'], 'monitor')          # no identity confirmation
        _login(self.c, self.admin)
        self.apply('enhanced', confirm='APPLY')
        self.assertEqual(_modes()['reveal_burst_suspend'], 'monitor')          # wrong phrase
        resp = self.apply('enhanced')
        self.assertContains(resp, 'Enhanced applied')
        modes = _modes()
        self.assertEqual((modes['reveal_burst_suspend'], modes['unlock_failures'], modes['new_device']),
                         ('enforce', 'enforce', 'monitor'))
        self.assertEqual(HardwareKeySettings.objects.get(pk=1).mode, 'optional')
        row = AuditLog.objects.get(extra_data__operation='vault_security_profile_applied')
        whats = {c['what'] for c in row.extra_data['changes']}
        self.assertIn('rule:reveal_burst_suspend:mode', whats)
        self.assertIn('hardware_mode', whats)
        # Applying again changes nothing and says so.
        resp = self.apply('enhanced')
        self.assertContains(resp, 'Nothing to change')
        self.assertEqual(AuditLog.objects.filter(extra_data__operation='vault_security_profile_applied').count(), 1)

    def test_standard_returns_rules_to_monitor_and_keeps_hardware_mode(self):
        self.ready()
        _login(self.c, self.admin)
        self.apply('maximum')
        self.assertEqual(_modes()['new_device'], 'enforce')
        self.apply('standard')
        modes = _modes()
        self.assertTrue(all(modes[k] == 'monitor' for k in setup_profiles._enforceable_rules()))
        self.assertEqual(HardwareKeySettings.objects.get(pk=1).mode, 'enforced_by_rules')  # standard never lowers it

    def test_custom_saves_only_what_was_chosen(self):
        self.ready()
        VaultSecuritySettings.objects.update_or_create(pk=1, defaults={'notify_email': True})
        _login(self.c, self.admin)
        resp = self.c.get(self.url, {'profile': 'custom', 'mode-new_device': 'enforce'})
        self.assertContains(resp, 'data-plan-changes="1"')
        self.apply('custom', **{'mode-new_device': 'enforce'})
        modes = _modes()
        self.assertEqual(modes['new_device'], 'enforce')
        self.assertEqual(modes['reveal_burst_suspend'], 'monitor')
        self.assertTrue(VaultSecuritySettings.objects.get(pk=1).notify_email)
        self.assertEqual(HardwareKeySettings.objects.filter(pk=1).values_list('mode', flat=True).first() or 'disabled',
                         'disabled')

    def test_viewer_cannot_apply_or_validate(self):
        from accounts.models import Membership, Role, RoleTemplate
        from psa.tests._base import _make_msp_tech
        self.ready()
        viewer = User.objects.create_user('prof-viewer', password=PW)
        _make_msp_tech(viewer, explicit_role=False)
        tmpl = RoleTemplate.objects.create(name='prof view', vault_view=True, vault_security_view=True)
        for org in Organization.objects.all():
            Membership.objects.create(user=viewer, organization=org, role=Role.READONLY, role_template=tmpl)
        _login(self.c, viewer)
        self.assertEqual(self.c.post(self.apply_url, {'profile': 'enhanced', 'confirm_text': 'APPLY ENHANCED'})
                         .status_code, 403)
        self.assertEqual(self.c.post(reverse('vault:security_setup_validate')).status_code, 403)
        self.assertEqual(_modes()['reveal_burst_suspend'], 'monitor')

    def test_validation_run_is_recorded_and_shown(self):
        _login(self.c, self.admin)
        resp = self.c.post(reverse('vault:security_setup_validate'), follow=True)
        self.assertContains(resp, 'Validation run')
        row = AuditLog.objects.get(extra_data__operation='vault_security_validation_run')
        checks = {r['check']: r['ok'] for r in row.extra_data['results']}
        self.assertIs(checks['Policy service refuses unauthenticated access'], True)
        self.assertIs(checks['Lockdown recovery code'], False)
        self.assertContains(resp, 'Last run')

    def test_recovery_code_step_in_the_guide(self):
        _login(self.c, self.admin)
        resp = self.c.get(self.url)
        self.assertContains(resp, 'data-recovery-code-step')
        resp = self.c.post(reverse('vault:lockdown_recovery_code'), {'confirm_text': 'NEW CODE'})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(ld.recovery_code_configured())
        self.assertNotContains(self.c.get(self.url), 'data-recovery-code-step')
