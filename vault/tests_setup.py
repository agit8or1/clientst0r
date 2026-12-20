"""Vault security setup guide (roadmap 151.22, WP-17).

The guide is read-only: it never performs a key operation, never saves a
setting and accepts no POST; each step reads its state from the database and
links to the page or console command that makes the change. Profiles only
compare. Install-wide vault security viewers only.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import HardwareKeySettings, Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault import policy_state
from vault.models import Password
from vault.models_detection import VaultDetectionRule
from vault.models_keystore import VaultCryptoState
from vault.models_lockdown import VaultLockdownRecoveryCode
from vault.models_security import VaultSecuritySettings
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.views_setup import build_steps

SECRET = 'setup-secret-151-22-value'
QUERY_CEILING = 60

STEP_KEYS = ['review', 'root_key', 'lockdown_code', 'mfa', 'classifications', 'approvals', 'detection',
             'notifications', 'hardware_keys', 'host_proof', 'verify', 'status']


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class SetupGuideTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Setup A', slug='setup-151-22-a')
        cls.admin = User.objects.create_superuser('setup-admin', 'setup-admin@example.test', 'setup-pw-151!')
        p = Password(organization=cls.org, title='Router', username='admin')
        p.set_password(SECRET)
        p.save()
        cls.pw = p

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()
        self.url = reverse('vault:security_setup')

    def get(self, profile=None, user=None):
        _login(self.c, user or self.admin, self.org)
        return self.c.get(self.url, {'profile': profile} if profile else {})

    def test_steps_in_order(self):
        resp = self.get()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([s['key'] for s in resp.context['steps']], STEP_KEYS)
        for key in STEP_KEYS:
            self.assertContains(resp, f'data-step="{key}"')
        self.assertNotContains(resp, SECRET)
        self.assertNotContains(resp, Password.objects.filter(pk=self.pw.pk)
                               .values_list('encrypted_password', flat=True).first())

    def test_read_only(self):
        # No POST handler; GET writes no setting, key state or audit row.
        before = (AuditLog.objects.count(), VaultCryptoState.objects.count(), VaultSecuritySettings.objects.count(),
                  HardwareKeySettings.objects.count(), VaultLockdownRecoveryCode.objects.count(),
                  VaultDetectionRule.objects.count())
        _login(self.c, self.admin, self.org)
        for profile in ('standard', 'enhanced', 'maximum', 'custom', 'nonsense'):
            self.assertEqual(self.c.get(self.url, {'profile': profile}).status_code, 200)
        after = (AuditLog.objects.count(), VaultCryptoState.objects.count(), VaultSecuritySettings.objects.count(),
                 HardwareKeySettings.objects.count(), VaultLockdownRecoveryCode.objects.count(),
                 VaultDetectionRule.objects.count())
        self.assertEqual(before, after)
        # A POST is refused (the audit middleware may record the attempt; nothing else changes).
        self.assertEqual(self.c.post(self.url, {'profile': 'maximum'}).status_code, 405)
        self.assertEqual(before[1:], (VaultCryptoState.objects.count(), VaultSecuritySettings.objects.count(),
                                      HardwareKeySettings.objects.count(), VaultLockdownRecoveryCode.objects.count(),
                                      VaultDetectionRule.objects.count()))
        self.assertEqual(HardwareKeySettings.objects.filter(pk=1).values_list('mode', flat=True).first() or
                         'disabled', 'disabled')

    def test_no_key_operation_offered_in_the_browser(self):
        import re
        body = self.get('maximum').content.decode()
        page = body[body.index('Vault security setup guide</h1>'):]
        # 151.22: the only forms are applying a profile, the validation run and the
        # lockdown recovery code (each with its own step-up); no key operation.
        allowed = {reverse('vault:security_setup_apply'), reverse('vault:security_setup_validate'),
                   reverse('vault:lockdown_recovery_code')}
        actions = set(re.findall(r'<form method="post" action="([^"]+)"', page))
        self.assertTrue(actions <= allowed, actions)
        self.assertEqual(page.lower().count('method="post"'), len(re.findall(r'<form method="post" action=', page)))
        self.assertIn('python manage.py vault_keys init', body)

    def test_profiles_compare_and_warn(self):
        steps = {s['key']: s for s in self.get('custom').context['steps']}
        self.assertTrue(all(s['gap'] is None for s in steps.values()))
        resp = self.get('maximum')
        steps = {s['key']: s for s in resp.context['steps']}
        self.assertTrue(steps['lockdown_code']['gap'])     # no recovery code in a fresh install
        self.assertTrue(steps['hardware_keys']['gap'])     # disabled < enforced by rules
        self.assertTrue(steps['detection']['gap'])         # every rule monitors by default
        self.assertTrue(steps['mfa']['gap'])               # the superuser has no second factor
        self.assertTrue(steps['root_key']['gap'])          # legacy mode
        self.assertIn('lock every vault security administrator out', steps['hardware_keys']['warning'])
        self.assertIn('API', steps['detection']['warning'])
        self.assertContains(resp, 'Compatibility:')
        self.assertGreater(resp.context['gaps'], 0)
        steps = {s['key']: s for s in self.get('standard').context['steps']}
        self.assertFalse(steps['root_key']['gap'])         # optional in Standard
        self.assertIsNone(steps['hardware_keys']['gap'])
        self.assertEqual(steps['host_proof']['status'], 'optional')  # 151.16: available, off by default

    def test_state_drives_status(self):
        from vault import lockdown as ld
        ld.set_recovery_code(via='console')
        steps = {s['key']: s for s in self.get('standard').context['steps']}
        self.assertEqual(steps['lockdown_code']['status'], 'done')
        self.assertFalse(steps['lockdown_code']['gap'])
        self.assertEqual(steps['notifications']['status'], 'done')   # on by default
        VaultSecuritySettings.objects.update_or_create(pk=1, defaults={'notify_email': False})
        steps = {s['key']: s for s in self.get('standard').context['steps']}
        self.assertEqual(steps['notifications']['status'], 'todo')

    def test_unknown_section_is_not_done(self):
        steps = {s['key']: s for s in build_steps({'keystore': {'unknown': True}, 'mfa': {'unknown': True}},
                                                  'maximum', self.admin)}
        self.assertEqual(steps['root_key']['status'], 'unknown')
        self.assertIsNone(steps['root_key']['gap'])
        self.assertEqual(steps['mfa']['status'], 'unknown')

    def test_customer_scoped_viewer_and_members_are_refused(self):
        viewer = User.objects.create_user('setup-scoped', password='setup-pw-151!')
        _make_msp_tech(viewer, explicit_role=False)
        tmpl = RoleTemplate.objects.create(name='setup scoped', vault_view=True, vault_security_view=True,
                                           vault_security_admin=True)
        Membership.objects.create(user=viewer, organization=self.org, role=Role.READONLY, role_template=tmpl)
        self.assertEqual(self.get(user=viewer).status_code, 403)
        member = User.objects.create_user('setup-member', password='setup-pw-151!')
        Membership.objects.create(user=member, organization=self.org, role=Role.ADMIN)
        self.assertEqual(self.get(user=member).status_code, 403)

    def test_query_budget_constant(self):
        _login(self.c, self.admin, self.org)
        self.c.get(self.url)
        with CaptureQueriesContext(connection) as ctx:
            self.c.get(self.url, {'profile': 'maximum'})
        base = len(ctx.captured_queries)
        for i in range(10):
            p = Password(organization=self.org, title=f'R{i}', username='u', classification='privileged')
            p.set_password(SECRET)
            p.save()
        with CaptureQueriesContext(connection) as ctx:
            self.c.get(self.url, {'profile': 'maximum'})
        self.assertEqual(len(ctx.captured_queries), base)
        self.assertLessEqual(base, QUERY_CEILING)
