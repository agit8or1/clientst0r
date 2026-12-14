"""151.4 (WP-02a): customer portal vault paths through vault.policy.decide().

The portal list and reveal decide each entry with channel 'portal' (sharing
rule, lockdown, suspension, policy outage), refusals carry a stable `code`
and are audited, and nothing secret leaves on any refusal.
"""
from unittest.mock import patch

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.models import ClientPSASettings
from vault import policy, policy_state
from vault.models import Password
from vault.models_security import VaultLockdown, VaultSuspension

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SHARED = 'portal-shared-secret-151-4'
HIDDEN = 'portal-hidden-secret-151-4'
OTHER = 'portal-other-secret-151-4'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalVaultPolicyTests(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.org = Organization.objects.create(name='PortalPol', slug='portal-pol-151-4')
        self.org2 = Organization.objects.create(name='PortalPol2', slug='portal-pol2-151-4')
        for org in (self.org, self.org2):
            ClientPSASettings.objects.create(organization=org, portal_enabled=True)
        self.user = User.objects.create_user('portal-pol-user', 'pp@x.example.com', 'pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.READONLY, is_active=True)
        self.shared = self._pwd(self.org, 'Shared Wi-Fi', SHARED, client_visible=True, client_access_mode='all_org')
        self.hidden = self._pwd(self.org, 'Staff only', HIDDEN, client_visible=False)
        self.other = self._pwd(self.org2, 'Other customer', OTHER, client_visible=True,
                               client_access_mode='all_org')
        self.client.force_login(self.user)
        sess = self.client.session
        sess['2fa_prompted'] = True
        sess.save()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    @staticmethod
    def _pwd(org, title, secret, **kw):
        p = Password(organization=org, title=title, **kw)
        p.set_password(secret)
        p.save()
        return p

    def _reveal(self, pwd):
        return self.client.post(f'/portal/vault/{pwd.pk}/reveal/')

    def test_list_and_reveal_follow_the_sharing_rule(self):
        r = self.client.get('/portal/vault/')
        self.assertContains(r, 'Shared Wi-Fi')
        self.assertNotContains(r, 'Staff only')
        self.assertNotContains(r, 'Other customer')
        ok = self._reveal(self.shared)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()['password'], SHARED)
        for pwd, secret in ((self.hidden, HIDDEN), (self.other, OTHER)):
            resp = self._reveal(pwd)
            self.assertEqual(resp.status_code, 404)
            self.assertNotIn(secret.encode(), resp.content)

    def test_unshared_entry_refused_by_decide_with_code_and_audit(self):
        self.shared.client_access_mode = 'specific_users'
        self.shared.save(update_fields=['client_access_mode'])
        resp = self._reveal(self.shared)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'reveal_denied')
        self.assertNotIn(SHARED.encode(), resp.content)
        self.assertTrue(AuditLog.objects.filter(action='vault_access_denied', object_id=self.shared.pk,
                                                extra_data__channel='portal').exists())
        self.assertNotContains(self.client.get('/portal/vault/'), 'Shared Wi-Fi')

    def test_lockdown_hides_list_and_refuses_reveal(self):
        VaultLockdown.objects.create(scope='customer', organization=self.org)
        resp = self._reveal(self.shared)
        self.assertEqual(resp.status_code, 423)
        self.assertEqual(resp.json()['code'], 'lockdown_active')
        self.assertEqual(resp.json()['error'], policy.LOCKDOWN_MESSAGE)
        self.assertNotIn(SHARED.encode(), resp.content)
        r = self.client.get('/portal/vault/')
        self.assertNotContains(r, 'Shared Wi-Fi')

    def test_suspension_refuses_reveal(self):
        VaultSuspension.objects.create(user=self.user, rule_key='manual', dedupe_key='manual:portal-151-4')
        resp = self._reveal(self.shared)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()['code'], 'vault_suspended')
        self.assertNotIn(SHARED.encode(), resp.content)

    def test_policy_outage_is_503(self):
        with patch('vault.policy_state.lockdowns_for_request', side_effect=RuntimeError('db gone')):
            resp = self._reveal(self.shared)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()['code'], 'policy_unavailable')
        self.assertNotIn(SHARED.encode(), resp.content)

    def test_inactive_membership_is_refused(self):
        Membership.objects.filter(user=self.user).update(is_active=False)
        resp = self._reveal(self.shared)
        self.assertNotEqual(resp.status_code, 200)
        self.assertNotIn(SHARED.encode(), resp.content)

    def test_personal_entry_never_reaches_the_portal(self):
        personal = self._pwd(self.org, 'Personal', 'portal-personal-151-4', client_visible=True,
                             client_access_mode='all_org', is_personal=True, personal_owner=self.user)
        resp = self._reveal(personal)
        self.assertEqual(resp.status_code, 404)
        req = type('R', (), {'session': None, 'path': '/'})()
        decision = policy.decide(policy.AccessRequest(user=self.user, request=req, channel='portal',
                                                      action='reveal_password', credential=personal))
        self.assertFalse(decision.allowed)
