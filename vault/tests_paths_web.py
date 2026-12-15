"""151.4 (WP-02a): web and personal vault paths through vault.policy.decide().

Every web endpoint that shows, uses or changes a vault entry refuses a missing
permission, an inactive user, another customer's entry, another user's
personal entry and Global View without the per-customer permission; the
server-side breach check is gated like a reveal (permission, approval) and
audited before the decrypt; lockdown (423), suspension (429) and a policy
outage (503) are answered with their own code and wording; personal vault
reads and changes are decided and audited without the note's title or text.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault import policy, policy_state
from vault.models import Password, PasswordBreachCheck, PersonalVault, VaultRevealRequest
from vault.models_security import VaultLockdown, VaultSuspension
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'web-path-secret-151-4'
OTHER_SECRET = 'other-customer-secret-151-4'
PERSONAL_SECRET = 'personal-secret-151-4'
NOTE_TEXT = 'my personal note text 151-4'
NOTE_TITLE = 'zz-personal-note-title-151-4'


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


class _Fixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Paths A', slug='paths-151-4-a')
        cls.b = Organization.objects.create(name='Paths B', slug='paths-151-4-b')
        cls.full = RoleTemplate.objects.create(
            name='paths full', vault_view=True, vault_view_password=True, vault_create=True,
            vault_edit=True, vault_delete=True, vault_approve_reveal=True)
        cls.view_only = RoleTemplate.objects.create(
            name='paths view only', vault_view=True, vault_view_password=False, vault_create=False,
            vault_edit=False, vault_delete=False)

        cls.tech = User.objects.create_user('paths-tech', password='pw')
        Membership.objects.create(user=cls.tech, organization=cls.a, role=Role.ADMIN, role_template=cls.full)
        cls.viewer = User.objects.create_user('paths-viewer', password='pw')
        Membership.objects.create(user=cls.viewer, organization=cls.a, role=Role.EDITOR,
                                  role_template=cls.view_only)
        cls.outsider = User.objects.create_user('paths-outsider', password='pw')
        Membership.objects.create(user=cls.outsider, organization=cls.b, role=Role.ADMIN,
                                  role_template=cls.full)
        cls.approver = User.objects.create_user('paths-approver', password='pw')
        Membership.objects.create(user=cls.approver, organization=cls.a, role=Role.OWNER,
                                  role_template=cls.full, is_org_admin=True)

        cls.entry = Password(organization=cls.a, title='Core switch', username='admin')
        cls.entry.set_password(SECRET)
        cls.entry.set_otp_secret('JBSWY3DPEHPK3PXP')
        cls.entry.save()
        cls.gated = Password(organization=cls.a, title='Gated', requires_reveal_approval=True)
        cls.gated.set_password(SECRET)
        cls.gated.save()
        cls.other = Password(organization=cls.b, title='B firewall')
        cls.other.set_password(OTHER_SECRET)
        cls.other.save()
        cls.personal = Password(organization=cls.a, title='Approver personal', is_personal=True,
                                personal_owner=cls.approver)
        cls.personal.set_password(PERSONAL_SECRET)
        cls.personal.save()

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    # endpoints that hand out or use a secret of `pk`
    @staticmethod
    def secret_paths(pk):
        return [
            ('post', reverse('vault:password_reveal', args=[pk])),
            ('post', reverse('vault:password_reveal', args=[pk]) + '?field=secure_notes'),
            ('post', reverse('vault:password_reveal', args=[pk]) + '?field=license_key'),
            ('get', reverse('vault:generate_otp', args=[pk])),
            ('get', reverse('vault:password_qrcode', args=[pk])),
            ('post', reverse('vault:password_test_breach', args=[pk])),
        ]

    @staticmethod
    def entry_paths(pk):
        return [
            ('get', reverse('vault:password_detail', args=[pk])),
            ('get', reverse('vault:password_edit', args=[pk])),
            ('get', reverse('vault:password_delete', args=[pk])),
            ('post', reverse('vault:password_request_reveal', args=[pk])),
            ('post', reverse('vault:password_break_glass', args=[pk])),
        ] + _Fixtures.secret_paths(pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class WebRefusalMatrixTests(_Fixtures):
    def _assert_refused(self, method, path, statuses=(403, 404), secret=SECRET):
        resp = getattr(self.c, method)(path)
        self.assertIn(resp.status_code, statuses, path)
        self.assertNotIn(secret.encode(), resp.content)
        return resp

    def test_missing_reveal_permission_refuses_every_secret_path(self):
        _login(self.c, self.viewer, self.a)
        for method, path in self.secret_paths(self.entry.pk):
            with self.subTest(path=path):
                resp = self._assert_refused(method, path, statuses=(403,))
                self.assertEqual(resp.json().get('code'), 'reveal_denied')
        for name in ('vault:password_request_reveal', 'vault:password_break_glass'):
            with self.subTest(name=name):
                self._assert_refused('post', reverse(name, args=[self.gated.pk]), statuses=(403,))
        self.assertFalse(VaultRevealRequest.objects.exists())
        self.assertFalse(PasswordBreachCheck.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action='vault_access_denied', user=self.viewer).exists())

    def test_missing_change_permissions_refuse_edit_delete_create(self):
        _login(self.c, self.viewer, self.a)
        self.assertEqual(self.c.get(reverse('vault:password_edit', args=[self.entry.pk])).status_code, 403)
        self.assertEqual(self.c.post(reverse('vault:password_delete', args=[self.entry.pk])).status_code, 403)
        self.assertTrue(Password.objects.filter(pk=self.entry.pk).exists())
        self.assertIn(self.c.get(reverse('vault:password_create')).status_code, (302, 403))

    def test_other_customer_entry_is_not_found(self):
        _login(self.c, self.outsider, self.b)
        for method, path in self.entry_paths(self.entry.pk):
            with self.subTest(path=path):
                self._assert_refused(method, path, statuses=(404,))

    def test_other_users_personal_entry_is_not_found(self):
        _login(self.c, self.tech, self.a)
        for method, path in self.entry_paths(self.personal.pk):
            with self.subTest(path=path):
                self._assert_refused(method, path, statuses=(404,), secret=PERSONAL_SECRET)

    def test_owner_reaches_own_personal_entry(self):
        _login(self.c, self.approver, self.a)
        resp = self.c.post(reverse('vault:password_reveal', args=[self.personal.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['password'], PERSONAL_SECRET)

    def test_inactive_user_is_refused(self):
        _login(self.c, self.tech, self.a)
        User.objects.filter(pk=self.tech.pk).update(is_active=False)
        for method, path in self.secret_paths(self.entry.pk):
            with self.subTest(path=path):
                resp = getattr(self.c, method)(path)
                self.assertNotEqual(resp.status_code, 200)
                self.assertNotIn(SECRET.encode(), resp.content)
        # and decide() itself refuses an inactive account on every channel
        self.tech.refresh_from_db()
        req = type('R', (), {'session': None, 'path': '/'})()
        for channel in ('web', 'portal', 'api'):
            decision = policy.decide(policy.AccessRequest(user=self.tech, request=req, channel=channel,
                                                          action='reveal_password', credential=self.entry))
            self.assertFalse(decision.allowed, channel)

    def test_allowed_reveal_still_works_and_is_audited(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_reveal', args=[self.entry.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['password'], SECRET)
        self.assertEqual(resp['Cache-Control'].split(',')[0], 'no-store')
        self.assertTrue(AuditLog.objects.filter(action='reveal', object_id=self.entry.pk,
                                                user=self.tech).exists())
        otp = self.c.get(reverse('vault:generate_otp', args=[self.entry.pk]))
        self.assertEqual(otp.status_code, 200)
        self.assertIn('otp', otp.json())

    def test_reveal_approval_answer_is_unchanged(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_reveal', args=[self.gated.pk]))
        self.assertEqual(resp.status_code, 403)
        body = resp.json()
        self.assertEqual(body['code'], 'approval_required')
        self.assertTrue(body['requires_approval'])
        self.assertTrue(AuditLog.objects.filter(action='reveal_blocked_no_approval',
                                                object_id=self.gated.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class GlobalViewTests(_Fixtures):
    """Global View (no customer selected): entries are found across customers,
    but decide() always checks the entry's own customer."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # MSP technician whose global role may see vault entries everywhere
        # but reveal none.
        cls.gv = User.objects.create_user('paths-gv-tech', password='pw')
        _make_msp_tech(cls.gv, global_role=cls.view_only)
        cls.su = User.objects.create_superuser('paths-gv-su', 'gv-su@x.test', 'pw')

    def _global_login(self, user):
        _login(self.c, user)
        s = self.c.session
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()

    def _spy(self):
        seen = []
        real = policy.decide

        def spy(req):
            seen.append(req)
            return real(req)
        return seen, patch('vault.views.decide', side_effect=spy)

    def test_decide_gets_the_entrys_customer_not_the_selection(self):
        self._global_login(self.su)
        seen, spy = self._spy()
        with spy:
            a = self.c.post(reverse('vault:password_reveal', args=[self.entry.pk]))
            b = self.c.post(reverse('vault:password_reveal', args=[self.other.pk]))
        self.assertEqual(a.status_code, 200, a.content)
        self.assertEqual(b.status_code, 200, b.content)
        self.assertEqual(b.json()['password'], OTHER_SECRET)
        self.assertEqual(sorted(r.credential.organization_id for r in seen), sorted([self.a.pk, self.b.pk]))
        self.assertTrue(all(r.organization_id is None and r.channel == 'web' for r in seen))

    def test_global_view_without_reveal_permission_refuses_every_secret_path(self):
        self._global_login(self.gv)
        detail = self.c.get(reverse('vault:password_detail', args=[self.other.pk]))
        self.assertEqual(detail.status_code, 200)  # found in Global View (vault_view)
        for pwd, secret in ((self.entry, SECRET), (self.other, OTHER_SECRET)):
            for method, path in self.secret_paths(pwd.pk):
                with self.subTest(path=path):
                    resp = getattr(self.c, method)(path)
                    self.assertEqual(resp.status_code, 403)
                    self.assertEqual(resp.json().get('code'), 'reveal_denied')
                    self.assertNotIn(secret.encode(), resp.content)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class BreachCheckTests(_Fixtures):
    """INVENTORY G-24: the breach check is a gated, audited server-side use."""

    def _check(self, pk):
        with patch('vault.views.PasswordBreachChecker.check_password', return_value=(False, 0)) as hibp:
            resp = self.c.post(reverse('vault:password_test_breach', args=[pk]))
        return resp, hibp

    def test_refused_without_approval_on_gated_entry(self):
        _login(self.c, self.tech, self.a)
        resp, hibp = self._check(self.gated.pk)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'approval_required')
        hibp.assert_not_called()
        self.assertFalse(PasswordBreachCheck.objects.filter(password=self.gated).exists())

    def test_allowed_with_approval_which_is_not_spent(self):
        approval = VaultRevealRequest.objects.create(
            password=self.gated, requester=self.tech, status='approved', justification='breach test',
            decided_by=self.approver, decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1))
        _login(self.c, self.tech, self.a)
        resp, hibp = self._check(self.gated.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        hibp.assert_called_once()
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)
        self.assertNotIn(SECRET.encode(), resp.content)

    def test_audited_before_decrypt_and_not_counted(self):
        _login(self.c, self.tech, self.a)
        resp, _hibp = self._check(self.entry.pk)
        self.assertEqual(resp.status_code, 200)
        row = AuditLog.objects.filter(action='check', object_id=self.entry.pk,
                                      extra_data__purpose='breach_check').first()
        self.assertIsNotNone(row)
        self.assertFalse(row.extra_data.get('counted'))
        decision = policy.decide(policy.AccessRequest(user=self.tech, request=None, channel='system',
                                                      action='server_use', credential=self.entry,
                                                      purpose='automated'))
        self.assertFalse(decision.counted)

    def test_no_decrypt_when_audit_cannot_be_written(self):
        _login(self.c, self.tech, self.a)
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit down')), \
                patch.object(Password, 'get_password') as get_password:
            resp, hibp = self._check(self.entry.pk)
        self.assertEqual(resp.status_code, 503)
        get_password.assert_not_called()
        hibp.assert_not_called()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class LockdownSuspensionWordingTests(_Fixtures):
    def test_lockdown_is_423_with_lockdown_wording(self):
        VaultLockdown.objects.create(scope='install', reason='incident')
        _login(self.c, self.tech, self.a)
        for method, path in self.secret_paths(self.entry.pk):
            with self.subTest(path=path):
                resp = getattr(self.c, method)(path)
                self.assertEqual(resp.status_code, 423)
                self.assertEqual(resp.json()['code'], 'lockdown_active')
                self.assertEqual(resp.json()['error'], policy.LOCKDOWN_MESSAGE)
                self.assertNotIn(SECRET.encode(), resp.content)
        detail = self.c.get(reverse('vault:password_detail', args=[self.entry.pk]))
        self.assertEqual(detail.status_code, 423)
        self.assertContains(detail, 'Vault locked down', status_code=423)
        self.assertEqual(self.c.post(reverse('vault:password_delete', args=[self.entry.pk])).status_code, 423)
        self.assertTrue(Password.objects.filter(pk=self.entry.pk).exists())
        # The classification page (151.7) loads the entry through the same decision.
        self.assertEqual(self.c.get(reverse('vault:password_classification', args=[self.entry.pk])).status_code, 423)
        bg = self.c.post(reverse('vault:password_break_glass', args=[self.gated.pk]),
                         {'justification': 'x' * 40})
        self.assertEqual(bg.status_code, 423)
        self.assertFalse(VaultRevealRequest.objects.exists())

    def test_suspension_is_429_with_suspension_wording(self):
        VaultSuspension.objects.create(user=self.tech, rule_key='manual', dedupe_key='manual:paths-151-4')
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_reveal', args=[self.entry.pk]))
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()['code'], 'vault_suspended')
        self.assertEqual(resp.json()['error'], policy.SUSPENDED_MESSAGE)
        self.assertNotIn(SECRET.encode(), resp.content)

    def test_suspended_approver_cannot_approve(self):
        req = VaultRevealRequest.objects.create(password=self.gated, requester=self.tech, justification='need it')
        VaultSuspension.objects.create(user=self.approver, rule_key='manual', dedupe_key='manual:appr-151-4')
        _login(self.c, self.approver, self.a)
        resp = self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 429)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')

    def test_policy_outage_is_503(self):
        _login(self.c, self.tech, self.a)
        with patch('vault.policy_state.lockdowns_for_request', side_effect=RuntimeError('db gone')):
            resp = self.c.post(reverse('vault:password_reveal', args=[self.entry.pk]))
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()['code'], 'policy_unavailable')
        self.assertEqual(resp.json()['error'], policy.POLICY_UNAVAILABLE_MESSAGE)
        self.assertNotIn(SECRET.encode(), resp.content)

    def test_rate_limits_on_request_and_break_glass(self):
        _login(self.c, self.tech, self.a)
        url = reverse('vault:password_break_glass', args=[self.gated.pk])
        codes = [self.c.post(url, {'justification': 'short'}).status_code for _ in range(11)]
        self.assertEqual(codes[:10], [400] * 10)
        self.assertEqual(codes[10], 429)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class PersonalVaultPathTests(_Fixtures):
    def setUp(self):
        super().setUp()
        self.item = PersonalVault(user=self.tech, title=NOTE_TITLE)
        self.item.set_content(NOTE_TEXT)
        self.item.save()

    def _rows(self):
        return AuditLog.objects.filter(object_type='personal_vault', object_id=self.item.pk)

    def test_reads_are_audited_without_title_or_content(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.get(reverse('vault:personal_vault_detail', args=[self.item.pk]))
        self.assertContains(resp, NOTE_TEXT)
        self.assertTrue(self._rows().filter(action='reveal').exists())
        edit = self.c.get(reverse('vault:personal_vault_edit', args=[self.item.pk]))
        self.assertContains(edit, NOTE_TEXT)
        self.assertEqual(self._rows().filter(action='reveal').count(), 2)
        # The rows this change writes (the request-audit middleware's generic
        # 'viewed' rows are not vault disclosure rows).
        own = self._rows().filter(extra_data__operation__startswith='personal_vault_')
        self.assertEqual(own.count(), 2)
        for row in own:
            self.assertNotIn(NOTE_TITLE, row.object_repr + row.description + str(row.extra_data))
        for row in AuditLog.objects.all():
            self.assertNotIn(NOTE_TEXT, row.object_repr + row.description + str(row.extra_data))

    def test_changes_are_audited(self):
        _login(self.c, self.tech, self.a)
        self.c.post(reverse('vault:personal_vault_edit', args=[self.item.pk]),
                    {'title': NOTE_TITLE, 'content': 'changed text'})
        self.assertTrue(self._rows().filter(action='update').exists())
        self.c.post(reverse('vault:personal_vault_create'), {'title': 'second', 'content': 'two'})
        created = PersonalVault.objects.get(user=self.tech, title='second')
        self.assertTrue(AuditLog.objects.filter(object_type='personal_vault', object_id=created.pk,
                                                action='create').exists())
        self.c.post(reverse('vault:personal_vault_delete', args=[self.item.pk]))
        self.assertFalse(PersonalVault.objects.filter(pk=self.item.pk).exists())
        self.assertTrue(self._rows().filter(action='delete').exists())

    def test_other_users_item_is_not_found(self):
        _login(self.c, self.approver, self.a)
        for name, method in (('vault:personal_vault_detail', 'get'), ('vault:personal_vault_edit', 'get'),
                             ('vault:personal_vault_edit', 'post'), ('vault:personal_vault_delete', 'post')):
            with self.subTest(name=name, method=method):
                resp = getattr(self.c, method)(reverse(name, args=[self.item.pk]), {'title': 'x', 'content': 'y'})
                self.assertEqual(resp.status_code, 404)
                self.assertNotIn(NOTE_TEXT.encode(), resp.content)
        self.assertTrue(PersonalVault.objects.filter(pk=self.item.pk, title=NOTE_TITLE).exists())
        # decide() itself: owner only, every channel
        req = type('R', (), {'session': None, 'path': '/'})()
        for channel in ('web', 'portal', 'api', 'mobile', 'extension'):
            decision = policy.decide(policy.AccessRequest(user=self.approver, request=req, channel=channel,
                                                          action='reveal_secure_notes', credential=self.item))
            self.assertFalse(decision.allowed, channel)

    def test_lockdown_hides_content(self):
        VaultLockdown.objects.create(scope='user', target_user=self.tech)
        _login(self.c, self.tech, self.a)
        resp = self.c.get(reverse('vault:personal_vault_detail', args=[self.item.pk]))
        self.assertEqual(resp.status_code, 423)
        self.assertNotIn(NOTE_TEXT.encode(), resp.content)
        self.assertFalse(self._rows().filter(action='reveal').exists())

    def test_no_content_when_audit_cannot_be_written(self):
        _login(self.c, self.tech, self.a)
        with patch('audit.guard._write', side_effect=RuntimeError('audit down')), \
                patch.object(PersonalVault, 'get_content') as get_content:
            resp = self.c.get(reverse('vault:personal_vault_detail', args=[self.item.pk]))
        self.assertEqual(resp.status_code, 503)
        get_content.assert_not_called()

    # 51.97: create, edit and delete write their audit row in the change's
    # transaction; without it the change does not happen.
    def test_changes_are_rolled_back_when_audit_cannot_be_written(self):
        _login(self.c, self.tech, self.a)
        with patch('audit.guard._write', side_effect=RuntimeError('audit down')):
            create = self.c.post(reverse('vault:personal_vault_create'),
                                 {'title': 'never-saved-51-97', 'content': 'secret 51-97'})
            edit = self.c.post(reverse('vault:personal_vault_edit', args=[self.item.pk]),
                               {'title': 'renamed-51-97', 'content': 'changed 51-97'})
            delete = self.c.post(reverse('vault:personal_vault_delete', args=[self.item.pk]))
        self.assertEqual((create.status_code, edit.status_code, delete.status_code), (503, 503, 503))
        self.assertFalse(PersonalVault.objects.filter(title='never-saved-51-97').exists())
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, NOTE_TITLE)
        self.assertEqual(self.item.get_content(), NOTE_TEXT)

    def test_change_rows_carry_names_never_values(self):
        _login(self.c, self.tech, self.a)
        self.c.post(reverse('vault:personal_vault_create'), {'title': 'third-51-97', 'content': 'value 51-97 xyz'})
        self.c.post(reverse('vault:personal_vault_edit', args=[self.item.pk]),
                    {'title': NOTE_TITLE, 'content': 'edited value 51-97 xyz'})
        self.c.post(reverse('vault:personal_vault_delete', args=[self.item.pk]))
        # The rows the change writes (not the request-audit middleware's generic rows).
        rows = AuditLog.objects.filter(object_type='personal_vault', action__in=['create', 'update', 'delete'],
                                       extra_data__operation__startswith='personal_vault_')
        self.assertEqual(rows.count(), 3)
        for row in rows:
            blob = row.object_repr + row.description + str(row.extra_data)
            self.assertNotIn('51-97 xyz', blob)
            self.assertNotIn(NOTE_TEXT, blob)
            self.assertEqual(row.user, self.tech)
        self.assertTrue(rows.get(action='update').extra_data.get('content_changed'))
