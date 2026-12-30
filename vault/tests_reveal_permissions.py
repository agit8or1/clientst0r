"""Reveal permission checks moved from the offline `security_tests/` suite (51.89, REG-01).

The offline suite used test doubles and loaded handlers without their
decorators; the doubles went stale and the checks stopped running. These are
the same checks against real users, memberships, customers and views, so the
normal `manage.py test` run includes them.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault.models import Password
from vault.permissions import can_access_password
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 's3cret-reg01-value'
OTP_SEED = 'JBSWY3DPEHPK3PXP'


class _Customers(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Example Accounting', slug='reg01-acct')
        cls.b = Organization.objects.create(name='Example Clinic', slug='reg01-clinic')
        cls.a_branch = Organization.objects.create(name='Example Accounting North', slug='reg01-acct-n',
                                                   parent=cls.a)
        cls.see_only = RoleTemplate.objects.create(
            name='reg01 see only', vault_view=True, vault_view_password=False, vault_edit=False)
        cls.reveal = RoleTemplate.objects.create(
            name='reg01 reveal', vault_view=True, vault_view_password=True, vault_edit=False)
        cls.editor = RoleTemplate.objects.create(
            name='reg01 editor', vault_view=True, vault_view_password=True, vault_edit=True)

        cls.reader = User.objects.create_user('reg01-reader', password='pw')
        Membership.objects.create(user=cls.reader, organization=cls.a, role=Role.READONLY,
                                  role_template=cls.see_only, is_active=True)
        cls.revealer = User.objects.create_user('reg01-revealer', password='pw')
        Membership.objects.create(user=cls.revealer, organization=cls.a, role=Role.EDITOR,
                                  role_template=cls.reveal, is_active=True)

        cls.entry = Password.objects.create(organization=cls.a, title='Router', username='admin')
        cls.entry.set_password(SECRET)
        cls.entry.save()
        cls.otp = Password.objects.create(organization=cls.a, title='MFA seed', password_type='otp')
        cls.otp.set_otp_secret(OTP_SEED)
        cls.otp.save()

    def setUp(self):
        cache.clear()


class CanAccessPasswordTests(_Customers):
    """vault.permissions.can_access_password, the check every channel shares."""

    def test_readonly_cannot_reveal(self):
        self.assertFalse(can_access_password(self.reader, self.entry))
        self.assertTrue(can_access_password(self.revealer, self.entry))

    def test_other_customer_permission_cannot_authorize_target(self):
        mixed = User.objects.create_user('reg01-mixed', password='pw')
        Membership.objects.create(user=mixed, organization=self.a, role=Role.READONLY,
                                  role_template=self.reveal, is_active=True)
        Membership.objects.create(user=mixed, organization=self.b, role=Role.EDITOR,
                                  role_template=self.editor, is_active=True)
        self.assertFalse(can_access_password(mixed, self.entry, 'vault_edit'))

    def test_member_and_parent_permissions_work(self):
        branch_entry = Password.objects.create(organization=self.a_branch, title='Branch firewall')
        self.assertTrue(can_access_password(self.revealer, self.entry))
        self.assertTrue(can_access_password(self.revealer, branch_entry))
        # ...but a membership at the branch does not reach up to the parent.
        branch_only = User.objects.create_user('reg01-branch', password='pw')
        Membership.objects.create(user=branch_only, organization=self.a_branch, role=Role.EDITOR,
                                  role_template=self.reveal, is_active=True)
        self.assertTrue(can_access_password(branch_only, branch_entry))
        self.assertFalse(can_access_password(branch_only, self.entry))

    def test_personal_secret_requires_owner_even_for_admin(self):
        owner = User.objects.create_user('reg01-owner', password='pw')
        mine = Password.objects.create(organization=self.a, title='My bank', is_personal=True,
                                       personal_owner=owner)
        self.assertTrue(can_access_password(owner, mine))
        admin = User.objects.create_superuser('reg01-admin', 'admin@reg01.test', 'pw')
        self.assertFalse(can_access_password(admin, mine))
        self.assertFalse(can_access_password(self.revealer, mine))

    def test_disabled_admin_is_denied(self):
        # The last active superuser cannot be disabled (accounts.lockout).
        User.objects.create_superuser('reg01-keeper', 'keep@reg01.test', 'pw')
        admin = User.objects.create_superuser('reg01-disabled', 'off@reg01.test', 'pw')
        self.assertTrue(can_access_password(admin, self.entry))
        admin.is_active = False
        admin.save()
        self.assertFalse(can_access_password(admin, self.entry))

    def test_staff_status_does_not_bypass_global_vault_role(self):
        no_reveal = _make_msp_tech(User.objects.create_user('reg01-tech-no', password='pw'),
                                   global_role=self.see_only)
        self.assertFalse(can_access_password(no_reveal, self.entry))
        may_reveal = _make_msp_tech(User.objects.create_user('reg01-tech-yes', password='pw'),
                                    global_role=self.reveal)
        self.assertTrue(can_access_password(may_reveal, self.entry))


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.id
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebSecretPathsDenyReadonlyTests(_Customers):
    """Every browser path that can disclose a secret refuses a member without
    `vault_view_password` before anything is decrypted."""

    PATHS = [
        ('vault:password_reveal', 'post', 'entry', {}),
        ('vault:password_request_reveal', 'post', 'entry', {'justification': 'need it for the router'}),
        ('vault:password_break_glass', 'post', 'entry',
         {'justification': 'Production outage, the on-call admin is unreachable and the router is down.'}),
        ('vault:password_test_breach', 'post', 'entry', {}),
        ('vault:generate_otp', 'get', 'otp', {}),
        ('vault:password_qrcode', 'get', 'otp', {}),
    ]

    def test_all_browser_secret_paths_deny_readonly_before_decryption(self):
        c = Client()
        _login(c, self.reader, self.a)
        with patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')) as get_pw, \
                patch.object(Password, 'get_otp_secret', side_effect=AssertionError('decrypted')) as get_otp:
            for name, method, target, data in self.PATHS:
                with self.subTest(name=name):
                    url = reverse(name, args=[getattr(self, target).pk])
                    resp = getattr(c, method)(url, data)
                    self.assertEqual(resp.status_code, 403, resp.content[:300])
                    self.assertNotIn(SECRET.encode(), resp.content)
                    self.assertNotIn(OTP_SEED.encode(), resp.content)
        get_pw.assert_not_called()
        get_otp.assert_not_called()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebOtpAndQrHonorVaultPolicyTests(_Customers):
    """Web TOTP and QR follow VaultAccessRule like the reveal: a denial is 403,
    a policy outage is 503 (fail closed), for a member who may reveal."""

    def test_otp_and_qr_honor_vault_policy(self):
        c = Client()
        _login(c, self.revealer, self.a)
        cases = [({'return_value': {'allowed': False, 'reason': 'Outside hours'}}, 403),
                 ({'return_value': {}}, 403),
                 ({'side_effect': RuntimeError('policy unavailable')}, 503)]
        for name in ('vault:generate_otp', 'vault:password_qrcode'):
            for kwargs, code in cases:
                with self.subTest(name=name, code=code, kwargs=kwargs):
                    cache.clear()
                    with patch('vault.access_rules.evaluate', **kwargs):
                        resp = c.get(reverse(name, args=[self.otp.pk]))
                    self.assertEqual(resp.status_code, code, resp.content[:300])
                    self.assertNotIn(OTP_SEED.encode(), resp.content)
        # Without a policy problem the same member gets a code.
        resp = c.get(reverse('vault:generate_otp', args=[self.otp.pk]))
        self.assertEqual(resp.status_code, 200, resp.content[:300])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class ChannelRevealPermissionTests(_Customers):
    """The same people against the reveal endpoint of every staff channel: a
    refusal answers 401/403/404 without the value and without decrypting."""

    PW = 'reg01-Passw0rd!'

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Every role may use the API and the extension, so a refusal below is
        # about the reveal, not about the channel.
        for role in (cls.see_only, cls.reveal, cls.editor):
            role.api_access = role.vault_extension_use = True
            role.save()
        cls.owner = User.objects.create_user('reg01-ch-owner', password=cls.PW)
        Membership.objects.create(user=cls.owner, organization=cls.a, role=Role.EDITOR,
                                  role_template=cls.reveal, is_active=True)
        cls.personal = Password(organization=cls.a, title='My bank', is_personal=True, personal_owner=cls.owner)
        cls.personal.set_password(SECRET)
        cls.personal.save()
        cls.elsewhere = User.objects.create_user('reg01-ch-other', password=cls.PW)
        Membership.objects.create(user=cls.elsewhere, organization=cls.b, role=Role.OWNER,
                                  role_template=cls.editor, is_active=True)
        cls.branch_only = User.objects.create_user('reg01-ch-branch', password=cls.PW)
        Membership.objects.create(user=cls.branch_only, organization=cls.a_branch, role=Role.OWNER,
                                  role_template=cls.editor, is_active=True)
        cls.tech = _make_msp_tech(User.objects.create_user('reg01-ch-tech', password=cls.PW),
                                  global_role=cls.see_only)
        cls.tech.is_staff = True
        cls.tech.save()
        cls.root = User.objects.create_superuser('reg01-ch-root', 'root@reg01.test', cls.PW)
        cls.root2 = User.objects.create_superuser('reg01-ch-root2', 'root2@reg01.test', cls.PW)

    def _posts(self, user, entry, *, disable=False):
        """{channel: response} of one reveal through web, REST, mobile and the
        extension; credentials are issued before `disable` switches the user off."""
        from api.models import APIKey
        from api_mobile.models import MobileAuthToken
        from vault.models import WebExtensionAuthToken
        web = Client()
        _login(web, user, self.a)
        _, key = APIKey.create_key(self.a, user, 'reg01', role=Role.OWNER, resource_scopes=None)
        mobile, _ = MobileAuthToken.issue(user)
        ext, _ = WebExtensionAuthToken.issue(user=user, organization=self.a)
        if disable:
            user.is_active = False
            user.save()
        c = Client()
        return {
            'web': web.post(reverse('vault:password_reveal', args=[entry.pk])),
            'api': c.post(f'/api/passwords/{entry.pk}/reveal/', HTTP_AUTHORIZATION=f'Bearer {key}'),
            'mobile': c.post(f'/api/mobile/v1/vault/{entry.pk}/reveal/',
                             HTTP_AUTHORIZATION=f'Token {mobile}'),
            'extension': c.post(f'/vault/api/extension/{entry.pk}/reveal/', HTTP_AUTHORIZATION=f'Bearer {ext}'),
        }

    def assert_refused_everywhere(self, user, entry, **kw):
        with patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')) as reader:
            for channel, resp in self._posts(user, entry, **kw).items():
                with self.subTest(channel=channel):
                    # 302: a signed-out browser goes to the sign-in page.
                    self.assertIn(resp.status_code, (302, 401, 403, 404), resp.content[:300])
                    self.assertNotIn(SECRET.encode(), resp.content)
        reader.assert_not_called()

    def test_permitted_member_reveals_on_every_channel(self):
        for channel, resp in self._posts(self.revealer, self.entry).items():
            with self.subTest(channel=channel):
                self.assertEqual(resp.status_code, 200, resp.content[:300])
                self.assertIn(SECRET.encode(), resp.content)
                self.assertIn('no-store', resp.get('Cache-Control', ''))

    def test_read_only_member_is_refused(self):
        self.assert_refused_everywhere(self.reader, self.entry)

    def test_grant_at_another_customer_is_refused(self):
        self.assert_refused_everywhere(self.elsewhere, self.entry)

    def test_membership_at_the_child_does_not_reach_the_parent(self):
        self.assert_refused_everywhere(self.branch_only, self.entry)

    def test_personal_entry_is_refused_to_a_superuser(self):
        self.assert_refused_everywhere(self.root, self.personal)

    def test_disabled_administrator_is_refused(self):
        self.assert_refused_everywhere(self.root2, self.entry, disable=True)

    def test_staff_without_the_reveal_permission_is_refused(self):
        self.assert_refused_everywhere(self.tech, self.entry)
