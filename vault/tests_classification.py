"""Security classifications and policy resolution (roadmap 151.7, WP-06).

Real customers, users, memberships, roles, credentials, policy rows, OTP
devices and the Django test client on the test database. Nothing in
vault.classification, vault.policy or the views is patched.
"""
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault import classification as vc
from vault import policy
from vault.forms import PasswordForm
from vault.models import Password, VaultClassificationPolicy, VaultSecuritySettings
from vault.policy import AccessRequest, decide
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'wp06-synthetic-secret-value'


def _otp_device(user):
    from django_otp.plugins.otp_totp.models import TOTPDevice
    return TOTPDevice.objects.create(user=user, name='phone', confirmed=True)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Example Dental', slug='wp06-dental')
        cls.b = Organization.objects.create(name='Example Logistics', slug='wp06-logistics')
        cls.full = RoleTemplate.objects.create(
            name='wp06 full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True, vault_extension_use=True)
        cls.viewer = RoleTemplate.objects.create(name='wp06 viewer', vault_view=True, vault_view_password=True)

    def setUp(self):
        cache.clear()
        vc.clear_row_cache()
        self.factory = RequestFactory()
        self.entry = Password.objects.create(organization=self.a, title='Firewall admin', username='admin')
        self.entry.set_password(SECRET)
        self.entry.save()

    def member(self, name, org, template, password='wp06-pw!'):
        user = User.objects.create_user(name, f'{name}@example.test', password)
        Membership.objects.create(user=user, organization=org, role=Role.READONLY, role_template=template,
                                  is_active=True)
        return user

    def request(self, user, channel='web', verified=False):
        req = self.factory.post('/vault/x/')
        req.user = user
        from django.contrib.sessions.backends.db import SessionStore
        session = SessionStore()
        session.create()
        req.session = session
        if verified:
            user.is_verified = lambda: True
        if channel in ('api', 'mobile'):
            req.auth = SimpleNamespace(pk=1)
        elif channel == 'extension':
            req.extension_token = SimpleNamespace(pk=1)
        return req

    def decide(self, user, action, credential, channel='web', verified=False, fresh=False, **kw):
        req = self.request(user, channel, verified)
        if fresh:
            from tech_access.protected import mark_fresh_auth
            mark_fresh_auth(req, via='password')
        return decide(AccessRequest(user=user, request=req, channel=channel, action=action,
                                    credential=credential, **kw))

    def classify(self, credential, value, **overrides):
        Password.objects.filter(pk=credential.pk).update(classification=value, policy_overrides=overrides)
        return Password.objects.get(pk=credential.pk)


class DefaultTableTests(_Base):
    """ARCHITECTURE §4.2, the owner's table, field by field."""

    EXPECTED = {
        'standard': dict(auto_lock_seconds=900, mfa_required=False, fresh_auth_seconds=None,
                         bulk_export_allowed=True, export_allowed=True, api_allowed=True,
                         host_proof_default=False, hardware_key_required=False, notify_on_access=False,
                         notify_admins=False, single_use_authorization=False, approval_required=False,
                         approvers_required=0, reason_required=False, ticket_required=False,
                         break_glass_allowed=True),
        'sensitive': dict(auto_lock_seconds=300, mfa_required=True, fresh_auth_seconds=300,
                          bulk_export_allowed=False, export_allowed=True, api_allowed=True,
                          host_proof_default=False, hardware_key_required=False, notify_on_access=False,
                          notify_admins=False, single_use_authorization=False, approval_required=False,
                          approvers_required=0, reason_required=False, ticket_required=False,
                          break_glass_allowed=True),
        'privileged': dict(auto_lock_seconds=60, mfa_required=True, fresh_auth_seconds=60,
                           bulk_export_allowed=False, export_allowed=False, api_allowed=False,
                           host_proof_default=True, hardware_key_required=False, notify_on_access=True,
                           notify_admins=False, single_use_authorization=False, approval_required=False,
                           approvers_required=0, reason_required=False, ticket_required=False,
                           break_glass_allowed=True),
        'critical': dict(auto_lock_seconds=60, mfa_required=True, fresh_auth_seconds=0,
                         bulk_export_allowed=False, export_allowed=False, api_allowed=False,
                         host_proof_default=True, hardware_key_required=False, notify_on_access=True,
                         notify_admins=True, single_use_authorization=True, approval_required=True,
                         approvers_required=2, reason_required=True, ticket_required=False,
                         break_glass_allowed=False),
    }

    def test_defaults_match_the_owner_table(self):
        self.assertEqual(set(vc.DEFAULTS), set(self.EXPECTED))
        for name, expected in self.EXPECTED.items():
            for field, value in expected.items():
                with self.subTest(classification=name, field=field):
                    self.assertEqual(getattr(vc.DEFAULTS[name], field), value)
        self.assertEqual(vc.BUILTIN_MANDATORY['critical'], frozenset({'bulk_export_allowed', 'reason_required'}))

    def test_existing_rows_stay_standard_and_behave_as_before(self):
        field = Password._meta.get_field('classification')
        self.assertEqual(field.default, 'standard')
        self.assertEqual((self.entry.classification, self.entry.policy_overrides, self.entry.usage,
                          self.entry.protection), ('standard', {}, 'human', 'server'))
        self.assertEqual(vc.resolve_policy(self.entry), vc.DEFAULTS['standard'])
        # No derived policy check for an unclassified entry: the legacy path runs unchanged.
        from vault.disclosure import _classified_access
        user = self.member('wp06-legacy', self.a, self.full)
        self.assertIsNone(_classified_access(self.request(user), self.entry, 'web', 'password'))
        legacy = Password(organization=self.a, requires_reveal_approval=True)
        self.assertIsNone(_classified_access(self.request(user), legacy, 'web', 'password'))
        for channel in ('web', 'api', 'mobile', 'extension'):
            with self.subTest(channel=channel):
                self.assertTrue(self.decide(user, 'reveal_password', self.entry, channel=channel).allowed)


class ResolutionTests(_Base):
    def test_global_mandatory_cannot_be_relaxed_by_customer_or_credential(self):
        VaultClassificationPolicy.objects.create(classification='sensitive', settings={'api_allowed': False},
                                                 mandatory_fields=['api_allowed', 'mfa_required'])
        VaultClassificationPolicy.objects.create(organization=self.a, classification='sensitive',
                                                 settings={'api_allowed': True, 'mfa_required': False})
        entry = self.classify(self.entry, 'sensitive', api_allowed=True)
        p = vc.resolve_policy(entry)
        self.assertFalse(p.api_allowed)
        self.assertTrue(p.mfa_required)
        # The credential's override is applied (stricter-of), so it is listed as a source.
        self.assertEqual(p.sources, ('default', 'global', 'customer', 'credential'))

    def test_customer_can_relax_a_non_mandatory_default(self):
        VaultClassificationPolicy.objects.create(organization=self.a, classification='privileged',
                                                 settings={'api_allowed': True, 'fresh_auth_seconds': 300})
        p = vc.resolve_policy(self.classify(self.entry, 'privileged'))
        self.assertTrue(p.api_allowed)
        self.assertEqual(p.fresh_auth_seconds, 300)
        # Another customer keeps the defaults.
        other = Password.objects.create(organization=self.b, title='Other', classification='privileged')
        self.assertFalse(vc.resolve_policy(other).api_allowed)

    def test_credential_can_only_tighten(self):
        entry = self.classify(self.entry, 'sensitive', mfa_required=False, fresh_auth_seconds=900,
                              api_allowed=False)
        p = vc.resolve_policy(entry)
        self.assertTrue(p.mfa_required)
        self.assertEqual(p.fresh_auth_seconds, 300)
        self.assertFalse(p.api_allowed)
        self.assertEqual(vc.normalise_overrides({'mfa_required': False, 'api_allowed': True,
                                                 'fresh_auth_seconds': '60', 'notify_admins': True}),
                         {'fresh_auth_seconds': 60})
        self.assertEqual(vc.relaxes({'api_allowed': False, 'fresh_auth_seconds': 60},
                                    {'fresh_auth_seconds': 300}), ['api_allowed', 'fresh_auth_seconds'])

    def test_builtin_floor_survives_a_global_row(self):
        VaultClassificationPolicy.objects.create(classification='critical',
                                                 settings={'bulk_export_allowed': True, 'reason_required': False,
                                                           'api_allowed': True})
        VaultClassificationPolicy.objects.create(organization=self.a, classification='critical',
                                                 settings={'bulk_export_allowed': True, 'reason_required': False})
        p = vc.resolve_policy(self.classify(self.entry, 'critical'))
        self.assertFalse(p.bulk_export_allowed)
        self.assertTrue(p.reason_required)
        self.assertTrue(p.api_allowed)  # not a floor: the global row may change it

    def test_policy_change_applies_on_the_next_request_through_the_generation(self):
        from vault.generation import read_policy_generation
        user = self.member('wp06-gen', self.a, self.full)
        entry = self.classify(self.entry, 'privileged')
        before = read_policy_generation()
        self.assertEqual(self.decide(user, 'view_metadata', entry, channel='api').code,
                         policy.CODE_CHANNEL_NOT_ALLOWED)
        row = VaultClassificationPolicy.objects.create(organization=self.a, classification='privileged',
                                                       settings={'api_allowed': True})
        self.assertGreater(read_policy_generation(), before)
        self.assertTrue(self.decide(user, 'view_metadata', entry, channel='api').allowed)
        row.delete()
        self.assertEqual(self.decide(user, 'view_metadata', entry, channel='api').code,
                         policy.CODE_CHANNEL_NOT_ALLOWED)

    def test_single_admin_fallback(self):
        entry = self.classify(self.entry, 'critical')
        self.assertEqual(vc.resolve_policy(entry).approvers_required, 2)
        row = VaultSecuritySettings.get_solo()
        row.single_admin_mode = True
        row.save()
        p = vc.resolve_policy(entry)
        self.assertEqual((p.approvers_required, p.approval_required, p.reason_required, p.notify_admins,
                          p.single_admin_fallback, p.self_approval_delay_seconds),
                         (1, True, True, True, True, 15 * 60))
        self.assertIn('single_admin', p.sources)
        # Standard is untouched by the mode.
        self.assertEqual(vc.resolve_policy(self.entry), vc.DEFAULTS['standard'])
        # Overrides and rows can never switch the fallback on.
        self.assertNotIn('self_approval_delay_seconds', vc.POLICY_FIELDS)

    def test_policy_unavailable_fails_closed(self):
        from unittest.mock import patch
        from vault.generation import PolicyStateUnavailable
        user = self.member('wp06-down', self.a, self.full)
        with patch('vault.generation.read_policy_generation', side_effect=PolicyStateUnavailable('x')):
            d = self.decide(user, 'reveal_password', self.entry)
        self.assertEqual((d.code, d.status), (policy.CODE_POLICY_UNAVAILABLE, 503))


class RefusalCodeTests(_Base):
    """Each requirement gives its refusal code on each channel."""

    def setUp(self):
        super().setUp()
        self.user = self.member('wp06-codes', self.a, self.full)

    def test_sensitive_on_every_channel(self):
        entry = self.classify(self.entry, 'sensitive')
        self.assertEqual(self.decide(self.user, 'reveal_password', entry).code, policy.CODE_MFA_REQUIRED)
        self.assertEqual(self.decide(self.user, 'reveal_password', entry, verified=True).code,
                         policy.CODE_STEP_UP_REQUIRED)
        self.assertTrue(self.decide(self.user, 'reveal_password', entry, verified=True, fresh=True).allowed)
        for channel in ('api', 'mobile', 'extension'):
            with self.subTest(channel=channel):
                self.assertEqual(self.decide(self.user, 'reveal_password', entry, channel=channel).code,
                                 policy.CODE_MFA_REQUIRED)
        # Metadata is not a secret action: still visible.
        self.assertTrue(self.decide(self.user, 'view_metadata', entry).allowed)

    def test_privileged_blocks_the_api_and_needs_a_minute_old_step_up(self):
        entry = self.classify(self.entry, 'privileged')
        self.assertEqual(self.decide(self.user, 'reveal_password', entry, channel='api').code,
                         policy.CODE_CHANNEL_NOT_ALLOWED)
        self.assertEqual(self.decide(self.user, 'reveal_password', entry, channel='extension').code,
                         policy.CODE_MFA_REQUIRED)
        self.assertTrue(self.decide(self.user, 'reveal_password', entry, verified=True, fresh=True).allowed)

    def test_channel_overrides(self):
        for field, channel in (('api_allowed', 'api'), ('mobile_allowed', 'mobile'),
                               ('extension_allowed', 'extension')):
            with self.subTest(channel=channel):
                entry = self.classify(self.entry, 'standard', **{field: False})
                self.assertEqual(self.decide(self.user, 'reveal_password', entry, channel=channel).code,
                                 policy.CODE_CHANNEL_NOT_ALLOWED)
                self.assertTrue(self.decide(self.user, 'reveal_password', entry).allowed)

    def test_portal_override(self):
        entry = Password.objects.create(organization=self.a, title='Wi-Fi', client_visible=True,
                                        client_access_mode='all_org', policy_overrides={'portal_allowed': False})
        customer = self.member('wp06-portal', self.a, RoleTemplate.objects.create(name='wp06 none'))
        self.assertEqual(self.decide(customer, 'reveal_password', entry, channel='portal').code,
                         policy.CODE_CHANNEL_NOT_ALLOWED)

    def test_remaining_requirements(self):
        entry = self.classify(self.entry, 'standard', hardware_key_required=True)
        self.assertEqual(self.decide(self.user, 'reveal_password', entry, fresh=True).code,
                         policy.CODE_HARDWARE_KEY_REQUIRED)
        entry = self.classify(self.entry, 'standard', ticket_required=True)
        self.assertEqual(self.decide(self.user, 'reveal_password', entry).code, policy.CODE_TICKET_REQUIRED)
        entry = self.classify(self.entry, 'critical')
        self.assertEqual(self.decide(self.user, 'reveal_password', entry, verified=True, fresh=True).code,
                         policy.CODE_APPROVAL_REQUIRED)

    def test_sso_with_confirmed_mfa_counts_as_second_factor(self):
        from unittest.mock import patch
        entry = self.classify(self.entry, 'sensitive')
        with patch('accounts.sso_mfa.sso_counts_as_2fa', return_value=True):
            self.assertEqual(self.decide(self.user, 'reveal_password', entry).code, policy.CODE_STEP_UP_REQUIRED)


class LockoutTests(_Base):
    def test_unavailable_factors_and_missing_second_factor(self):
        self.member('wp06-lock', self.a, self.full)
        self.assertTrue(vc.assignable('sensitive', self.entry))       # nobody with a second factor
        critical = vc.assignable('critical', self.entry)
        # 151.12: two-person approval exists; it needs enough approvers in the customer.
        self.assertTrue(any('approval from 2 people' in p for p in critical))
        # 151.7: the web vault prompts for the reason, so it no longer blocks Critical.
        self.assertFalse(any('access reason' in p for p in critical))
        user = self.member('wp06-lock-mfa', self.a, self.full)
        _otp_device(user)
        self.assertEqual(vc.assignable('sensitive', self.entry), [])
        self.assertEqual(vc.assignable('privileged', self.entry), [])
        # A second factor in another customer does not count.
        other = Password.objects.create(organization=self.b, title='B')
        self.assertTrue(vc.assignable('sensitive', other))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(_Base):
    def login(self, user, org=None, verified_device=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = (org or self.a).id
        if verified_device is not None:
            s['otp_device_id'] = verified_device.persistent_id
        s.save()
        return c

    def test_web_reveal_enforces_the_classification(self):
        user = self.member('wp06-web', self.a, self.full)
        entry = self.classify(self.entry, 'sensitive')
        c = self.login(user)
        url = reverse('vault:password_reveal', args=[entry.pk])
        resp = c.post(url)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], policy.CODE_MFA_REQUIRED)
        self.assertNotIn(SECRET.encode(), resp.content)
        device = _otp_device(user)
        c = self.login(user, verified_device=device)
        resp = c.post(url)
        self.assertEqual((resp.status_code, resp.json()['code']), (403, policy.CODE_STEP_UP_REQUIRED))
        # Unclassified entries reveal exactly as before.
        plain = Password.objects.create(organization=self.a, title='Plain')
        plain.set_password(SECRET)
        plain.save()
        resp = self.login(user).post(reverse('vault:password_reveal', args=[plain.pk]))
        self.assertEqual(resp.json(), {'password': SECRET})

    def test_raising_is_vault_edit_lowering_needs_admin_and_identity(self):
        editor = self.member('wp06-editor', self.a, self.full)
        _otp_device(editor)
        c = self.login(editor)
        url = reverse('vault:password_classification', args=[self.entry.pk])
        self.assertEqual(c.get(url).status_code, 200)
        resp = c.post(url, {'classification': 'sensitive', 'o_api_allowed': 'block'})
        self.assertEqual(resp.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.classification, self.entry.policy_overrides),
                         ('sensitive', {'api_allowed': False}))
        row = AuditLog.objects.filter(object_id=self.entry.pk, action='update',
                                      extra_data__operation='vault_classification_change').latest('id')
        self.assertEqual((row.extra_data['from'], row.extra_data['to']), ('standard', 'sensitive'))
        # Lowering by a non-administrator is refused.
        c.post(url, {'classification': 'standard'})
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.classification, 'sensitive')
        # A superuser must still confirm their identity.
        admin = User.objects.create_superuser('wp06-admin', 'a@example.test', 'wp06-admin-pw')
        ca = self.login(admin)
        ca.post(url, {'classification': 'standard'})
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.classification, 'sensitive')
        ca.post(url, {'classification': 'standard', 'confirm_password': 'wp06-admin-pw'})
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.classification, self.entry.policy_overrides), ('standard', {}))

    def test_unsatisfiable_classification_is_refused(self):
        editor = self.member('wp06-editor2', self.a, self.full)
        _otp_device(editor)
        c = self.login(editor)
        url = reverse('vault:password_classification', args=[self.entry.pk])
        c.post(url, {'classification': 'critical'})
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.classification, 'standard')

    def test_viewer_cannot_change(self):
        viewer = self.member('wp06-viewer', self.a, self.viewer)
        c = self.login(viewer)
        url = reverse('vault:password_classification', args=[self.entry.pk])
        self.assertEqual(c.get(url).status_code, 200)
        self.assertEqual(c.post(url, {'classification': 'sensitive'}).status_code, 403)
        outsider = self.member('wp06-outsider', self.b, self.full)
        self.assertEqual(self.login(outsider, self.b).get(url).status_code, 404)

    def test_password_form_refuses_lowering(self):
        entry = self.classify(self.entry, 'sensitive')
        form = PasswordForm({'title': entry.title, 'password_type': 'website', 'classification': 'standard',
                             'hibp_scan_frequency': '24'}, instance=entry, organization=self.a)
        self.assertFalse(form.is_valid())
        self.assertIn('classification', form.errors)

    def test_policy_page_permissions_and_mandatory(self):
        member = self.member('wp06-pol-member', self.a, self.full)
        self.assertEqual(self.login(member).get(reverse('vault:classification_policy')).status_code, 403)
        admin = User.objects.create_superuser('wp06-pol-admin', 'p@example.test', 'wp06-admin-pw')
        c = self.login(admin)
        url = reverse('vault:classification_policy')
        page = c.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Sensitive')
        # Without identity confirmation nothing is saved.
        c.post(url, {'classification': 'sensitive', 'f_api_allowed': 'false', 'm_api_allowed': 'on'})
        self.assertFalse(VaultClassificationPolicy.objects.exists())
        c.post(url, {'classification': 'sensitive', 'f_api_allowed': 'false', 'm_api_allowed': 'on',
                     'confirm_password': 'wp06-admin-pw'})
        row = VaultClassificationPolicy.objects.get(organization=None, classification='sensitive')
        self.assertEqual((row.settings, row.mandatory_fields), ({'api_allowed': False}, ['api_allowed']))
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_classification_policy_change')
                        .exists())
        # A customer row may not relax the mandatory field, but may relax another one.
        resp = c.post(url, {'org': self.a.pk, 'classification': 'sensitive', 'f_api_allowed': 'true'})
        self.assertFalse(VaultClassificationPolicy.objects.filter(organization=self.a).exists())
        c.post(url, {'org': self.a.pk, 'classification': 'sensitive', 'f_mfa_required': 'false'})
        cust = VaultClassificationPolicy.objects.get(organization=self.a, classification='sensitive')
        self.assertEqual(cust.settings, {'mfa_required': False})
        self.assertEqual(resp.status_code, 302)

    def test_single_admin_mode_needs_typed_confirmation_and_warns(self):
        admin = User.objects.create_superuser('wp06-sa', 's@example.test', 'wp06-admin-pw')
        c = self.login(admin)
        url = reverse('vault:classification_policy')
        c.post(url, {'action': 'single_admin', 'single_admin_mode': 'on', 'confirm_password': 'wp06-admin-pw'})
        self.assertFalse(VaultSecuritySettings.get_solo().single_admin_mode)
        c.post(url, {'action': 'single_admin', 'single_admin_mode': 'on', 'confirm_text': 'single admin'})
        self.assertTrue(VaultSecuritySettings.get_solo().single_admin_mode)
        self.assertContains(c.get(url), 'Single-administrator mode is on')
        member = self.member('wp06-sa-member', self.a, self.full)
        resp = self.login(member).post(url, {'action': 'single_admin'})
        self.assertEqual(resp.status_code, 403)
