"""Mobile vault paths through vault.policy.decide() (151.5, WP-02b).

G-11 reveal through the shared gate with stable codes (approval answers 403,
not 202), G-12 metadata audit and no-store, G-13 secret overwrite of an
approval-gated entry, G-14 asset links need vault_edit, S-06 inactive
customers, plus lockdown on the mobile channel.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api_mobile.tests import (NO_THROTTLE_REST, TEST_MIDDLEWARE, _auth_get, _auth_post,
                              _clear_throttle_cache, _post)
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization
from vault import policy_state
from vault.models import Password, PasswordRelation, VaultAccessRule, VaultRevealRequest

SECRET = 'synthetic-mobile-secret-151'
NEW_SECRET = 'synthetic-mobile-rotated-151'


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Example Clinic', slug='mvp-a')
        cls.user = User.objects.create_user('mvp-owner', password='hunter2')
        Membership.objects.create(user=cls.user, organization=cls.org, role=Role.OWNER, is_active=True)
        cls.entry = Password.objects.create(organization=cls.org, title='Router', username='admin')
        cls.entry.set_password(SECRET)
        cls.entry.save()

    def setUp(self):
        _clear_throttle_cache()
        policy_state.clear_snapshot_cache()
        self.client = Client()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def _token(self, username='mvp-owner'):
        resp = _post(self.client, '/api/mobile/v1/auth/login/', {'username': username, 'password': 'hunter2'})
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()['token']

    def _patch(self, path, token, payload):
        import json
        return self.client.patch(path, data=json.dumps(payload), content_type='application/json',
                                 HTTP_AUTHORIZATION=f'Token {token}')


class RevealGateTests(_Base):
    """G-11: the shared gate and its refusal codes."""

    def test_approval_required_is_403_with_code_and_request_url(self):
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)
        resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', self._token())
        self.assertEqual(resp.status_code, 403)
        body = resp.json()
        self.assertEqual(body['code'], 'approval_required')
        self.assertTrue(body['requires_approval'])
        self.assertIn(f'/{self.entry.pk}/request-reveal/', body['request_url'])
        self.assertNotIn(SECRET, resp.content.decode())

    def test_step_up_rule_refused_with_web_path(self):
        VaultAccessRule.objects.create(organization=self.org, name='Step up', effect='allow',
                                       scope='organization', require_reauth=True)
        resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', self._token())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'step_up_required')
        self.assertTrue(resp.json()['web_path'])

    def test_mobile_lockdown_refuses_with_423(self):
        from vault.models_security import VaultLockdown
        token = self._token()
        VaultLockdown.objects.create(scope='mobile')
        resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual(resp.status_code, 423)
        self.assertEqual(resp.json()['code'], 'lockdown_active')
        self.assertEqual(_auth_get(self.client, '/api/mobile/v1/vault/', token).json()['count'], 0)

    def test_allowed_reveal_still_returns_the_secret(self):
        resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', self._token())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['secret'], SECRET)
        self.assertIn('no-store', resp['Cache-Control'])


class MetadataTests(_Base):
    """G-12 and S-06."""

    def test_list_and_detail_are_audited_and_no_store(self):
        token = self._token()
        listing = _auth_get(self.client, '/api/mobile/v1/vault/', token)
        detail = _auth_get(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/', token)
        for resp in (listing, detail):
            self.assertEqual(resp.status_code, 200)
            self.assertIn('no-store', resp['Cache-Control'])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_metadata_list',
                                                extra_data__channel='mobile').exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_metadata_read',
                                                object_id=self.entry.pk).exists())

    def test_inactive_customer_is_out_of_reach(self):
        token = self._token()
        Organization.objects.filter(pk=self.org.pk).update(is_active=False)
        self.assertEqual(_auth_get(self.client, '/api/mobile/v1/vault/', token).json()['count'], 0)
        self.assertEqual(_auth_get(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/', token).status_code, 404)


class SecretOverwriteTests(_Base):
    """G-13: overwriting the secret of an approval-gated entry needs an approval."""

    def setUp(self):
        super().setUp()
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)

    def test_refused_without_approval(self):
        resp = self._patch(f'/api/mobile/v1/vault/{self.entry.pk}/', self._token(), {'password': NEW_SECRET})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'approval_required')
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.get_password(), SECRET)

    def test_allowed_with_approval_which_is_spent(self):
        approval = VaultRevealRequest.objects.create(
            password=self.entry, requester=self.user, justification='Synthetic rotation window',
            status='approved', decided_at=timezone.now(),
            # 151.12: bound to a channel, an action and an end time
            channel='mobile', action='edit_secret', expires_at=timezone.now() + timedelta(hours=1))
        resp = self._patch(f'/api/mobile/v1/vault/{self.entry.pk}/', self._token(), {'password': NEW_SECRET})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.get_password(), NEW_SECRET)
        approval.refresh_from_db()
        self.assertIsNotNone(approval.revealed_at)

    def test_metadata_edit_needs_no_approval(self):
        resp = self._patch(f'/api/mobile/v1/vault/{self.entry.pk}/', self._token(), {'title': 'Core router'})
        self.assertEqual(resp.status_code, 200)


class AssetLinkTests(_Base):
    """G-14: linking a credential to an asset needs vault_edit there."""

    def test_assets_edit_without_vault_edit_is_refused(self):
        role = RoleTemplate.objects.create(name='mvp assets only', vault_view=True, vault_edit=False,
                                           assets_view=True, assets_edit=True)
        tech = User.objects.create_user('mvp-assets', password='hunter2')
        Membership.objects.create(user=tech, organization=self.org, role=Role.EDITOR, role_template=role,
                                  is_active=True)
        asset = Asset.objects.create(organization=self.org, name='fw-1', asset_type='firewall')
        resp = _auth_post(self.client, f'/api/mobile/v1/assets/{asset.pk}/vault-links/',
                          self._token('mvp-assets'), {'password_id': self.entry.pk})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(PasswordRelation.objects.filter(password=self.entry, relation_id=asset.pk).exists())

    def test_owner_may_link(self):
        asset = Asset.objects.create(organization=self.org, name='fw-2', asset_type='firewall')
        resp = _auth_post(self.client, f'/api/mobile/v1/assets/{asset.pk}/vault-links/',
                          self._token(), {'password_id': self.entry.pk})
        self.assertIn(resp.status_code, (200, 201))
        self.assertTrue(PasswordRelation.objects.filter(password=self.entry, relation_id=asset.pk).exists())
