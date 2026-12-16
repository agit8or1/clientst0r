"""Emergency vault lockdown and console recovery (roadmap 151.14, WP-10).

What is proved here, with the real Django test client and the real database
engine (SQLite), synthetic users, customers and credentials:

* every scope refuses exactly its targets/channels on every channel
  (vault.policy.decide() matrix: web, portal, api, mobile, extension, system),
  and the web reveal / extension reveal endpoints answer accordingly;
* activation needs vault_security_admin for everything in scope, a confirmed
  identity within 60 s and the typed confirmation; a recovery code must exist;
* activation side effects: extension tokens revoked in scope, pending reveal
  requests cancelled, unused approvals expired, vault session stamps ended,
  critical incident, durable audit row, review list and rotation tasks;
* lockdown never deletes data;
* recovery only through the console command and only with the recovery code
  (hashed at rest, Argon2id; never in the audit log or output); it restores no
  tokens, approvals or sessions and signs the affected users out;
* a second worker PROCESS against the same file SQLite database honours a
  lockdown set by another process on its next request, without restart; a
  freshly started process honours it too (survives restart); a reveal loop
  racing an activation never discloses after the lockdown commit.

Not covered here: MySQL row locking (no MySQL instance), real SMTP delivery.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate, UserProfile
from audit.models import AuditLog
from core.models import Organization
from vault import lockdown as ld
from vault import policy_state
from vault.models import Password, PersonalVault, VaultRevealRequest, WebExtensionAuthToken
from vault.models_lockdown import VaultLockdownRecoveryCode, VaultRotationTask
from vault.models_security import VaultLockdown, VaultSecurityIncident
from vault.policy import AccessRequest, decide
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'lockdown-secret-151-14'
WORKTREE = str(django_settings.BASE_DIR)


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Lock A', slug='lock-151-14-a')
        cls.b = Organization.objects.create(name='Lock B', slug='lock-151-14-b')
        cls.full = RoleTemplate.objects.create(
            name='lock full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True, vault_approve_reveal=True, vault_extension_use=True)
        cls.tech = User.objects.create_user('lock-tech', 'lock-tech@example.test', 'pw-lock-151!')
        Membership.objects.create(user=cls.tech, organization=cls.a, role=Role.ADMIN, role_template=cls.full)
        Membership.objects.create(user=cls.tech, organization=cls.b, role=Role.ADMIN, role_template=cls.full)
        cls.peer = User.objects.create_user('lock-peer', 'lock-peer@example.test', 'pw-lock-151!')
        Membership.objects.create(user=cls.peer, organization=cls.a, role=Role.ADMIN, role_template=cls.full)
        cls.admin = User.objects.create_superuser('lock-admin', 'lock-admin@example.test', 'pw-lock-admin-151!')
        cls.pa = cls._pw(cls.a, 'A switch')
        cls.pa_crit = cls._pw(cls.a, 'A core', classification='sensitive')
        cls.pb = cls._pw(cls.b, 'B router')

    @staticmethod
    def _pw(org, title, **kw):
        p = Password(organization=org, title=title, username='admin', **kw)
        p.set_password(SECRET)
        p.save()
        return p

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.factory = RequestFactory()
        self.code = ld.set_recovery_code(via='console')

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def activate(self, scope, **kw):
        spec = ld.ScopeSpec(scope=scope, **kw)
        with self.captureOnCommitCallbacks(execute=True):
            lockdown = ld.activate(spec, actor=self.admin, reason='test lockdown for 151.14', via='console')
        policy_state.clear_snapshot_cache()
        return lockdown

    def recover(self, lockdown, code=None):
        path = os.path.join(tempfile.mkdtemp(prefix='wp10-code-'), 'code')
        with open(path, 'w') as fh:
            fh.write(code if code is not None else self.code)
        out = StringIO()
        try:
            with self.captureOnCommitCallbacks(execute=True):
                call_command('vault_lockdown', 'recover', '--id', str(lockdown.pk), '--confirm-recovery',
                             '--code-file', path, stdout=out)
        finally:
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        policy_state.clear_snapshot_cache()
        return out.getvalue()

    def request(self, user, channel):
        req = self.factory.post('/vault/x/')
        req.user = user
        if channel in ('api', 'mobile'):
            req.auth = SimpleNamespace(pk=1)
        elif channel == 'extension':
            req.extension_token = SimpleNamespace(pk=1)
        return req

    def locked(self, user, credential, channel, action='reveal_password'):
        if channel == 'system':
            req = AccessRequest(user=None, request=None, channel='system', action='server_use',
                                credential=credential, purpose='automated')
        else:
            req = AccessRequest(user=user, request=self.request(user, channel), channel=channel, action=action,
                                credential=credential)
        return decide(req).code == 'lockdown_active'


CHANNELS = ('web', 'api', 'mobile', 'extension', 'system')


class ScopeMatrixTests(_Base):
    """Every scope refuses exactly its targets / channels, on every channel."""

    def expected(self, scope, user, credential, channel):
        if scope == 'install':
            return True
        if scope == 'customer':
            return credential.organization_id == self.a.pk
        if scope == 'user':
            return channel != 'system' and user.pk == self.tech.pk
        if scope == 'credentials':
            return credential.pk == self.pa.pk
        if scope == 'classification':
            return credential.classification == 'sensitive'
        return channel == scope

    def test_every_scope_on_every_channel(self):
        specs = {
            'install': {}, 'customer': {'organization': self.a}, 'user': {'target_user': self.tech},
            'credentials': {'password_ids': (self.pa.pk,)}, 'classification': {'classification': 'sensitive'},
            'api': {}, 'extension': {}, 'mobile': {},
        }
        for scope, kw in specs.items():
            lockdown = self.activate(scope, **kw)
            for user in (self.tech, self.peer):
                for cred in (self.pa, self.pa_crit, self.pb):
                    for channel in CHANNELS:
                        if cred.organization_id == self.b.pk and user is self.peer:
                            continue  # peer has no reach in B (refused for another reason)
                        with self.subTest(scope=scope, user=user.username, cred=cred.title, channel=channel):
                            self.assertEqual(self.locked(user, cred, channel),
                                             self.expected(scope, user, cred, channel))
            # Every other action on the same target is refused too (metadata, export, approval ...).
            if scope == 'install':
                for action in ('view_metadata', 'edit', 'delete', 'export', 'share', 'request_approval',
                               'break_glass', 'totp_code'):
                    with self.subTest(action=action):
                        self.assertTrue(self.locked(self.tech, self.pa, 'web', action))
            VaultLockdown.objects.filter(pk=lockdown.pk).update(recovered_at=timezone.now())
            from vault.generation import bump_policy_generation
            bump_policy_generation()
            policy_state.clear_snapshot_cache()
            self.assertFalse(self.locked(self.tech, self.pa, 'web'))

    def test_personal_vault_follows_user_install_and_channel_scopes(self):
        item = PersonalVault(user=self.tech, title='mine')
        item.save()
        self.activate('customer', organization=self.a)
        req = AccessRequest(user=self.tech, request=self.request(self.tech, 'web'), channel='web',
                            action='reveal_secure_notes', credential=item)
        self.assertNotEqual(decide(req).code, 'lockdown_active')
        self.activate('user', target_user=self.tech)
        self.assertEqual(decide(req).code, 'lockdown_active')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class EndpointTests(_Base):
    def reveal(self, client, pw):
        return client.post(reverse('vault:password_reveal', args=[pw.pk]))

    def test_web_reveal_refused_423_and_no_secret(self):
        c = Client()
        _login(c, self.tech, self.a)
        self.assertEqual(self.reveal(c, self.pa).status_code, 200)
        self.activate('customer', organization=self.a)
        resp = self.reveal(c, self.pa)
        self.assertEqual(resp.status_code, 423)
        self.assertNotIn(SECRET.encode(), resp.content)
        self.assertEqual(resp.json().get('code'), 'lockdown_active')
        # The other customer is untouched.
        _login(c, self.tech, self.b)
        self.assertEqual(self.reveal(c, self.pb).status_code, 200)

    def test_channel_scope_leaves_web_alone(self):
        c = Client()
        _login(c, self.tech, self.a)
        self.activate('api')
        self.activate('mobile')
        self.assertEqual(self.reveal(c, self.pa).status_code, 200)

    def test_extension_scope_revokes_tokens_and_refuses_extension(self):
        secret, token = WebExtensionAuthToken.issue(user=self.tech, organization=self.a)
        c = Client()
        _login(c, self.tech, self.a)
        self.activate('extension')
        token.refresh_from_db()
        self.assertIsNotNone(token.revoked_at)
        self.assertEqual(token.revoked_reason[:8], 'lockdown')
        resp = Client().post(f'/vault/api/extension/{self.pa.pk}/reveal/', HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertIn(resp.status_code, (401, 403, 423))
        self.assertNotIn(SECRET.encode(), resp.content)
        self.assertEqual(self.reveal(c, self.pa).status_code, 200)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class ActivationUiTests(_Base):
    url = staticmethod(lambda: reverse('vault:lockdown_activate'))

    def post(self, user, **data):
        c = Client()
        _login(c, user)
        base = {'scope': 'install', 'reason': 'compromised technician account',
                'confirm_text': 'LOCK install', 'confirm_password': 'pw-lock-admin-151!'}
        base.update(data)
        return c, c.post(self.url(), base)

    def test_requires_vault_security_admin(self):
        _c, resp = self.post(self.tech, confirm_password='pw-lock-151!')
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(VaultLockdown.objects.exists())
        # A customer admin (vault_security_admin at A only) may lock A, not the install.
        UserProfile.objects.filter(user=self.peer).update(user_type='staff')
        tpl = RoleTemplate.objects.create(name='lock secadmin', vault_view=True, vault_security_admin=True)
        Membership.objects.filter(user=self.peer, organization=self.a).update(role_template=tpl)
        _c, resp = self.post(self.peer, confirm_password='pw-lock-151!')
        self.assertEqual(resp.status_code, 403)

    def test_requires_step_up_and_typed_confirmation(self):
        _c, resp = self.post(self.admin, confirm_password='wrong')
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(VaultLockdown.objects.exists())
        _c, resp = self.post(self.admin, confirm_password='')
        self.assertFalse(VaultLockdown.objects.exists())
        _c, resp = self.post(self.admin, confirm_text='lock')
        self.assertFalse(VaultLockdown.objects.exists())
        _c, resp = self.post(self.admin, confirm_text='LOCK customer')
        self.assertFalse(VaultLockdown.objects.exists())
        # A step-up older than 60 seconds is not enough.
        c = Client()
        _login(c, self.admin)
        s = c.session
        s['tech_access_reauth_at'] = int(timezone.now().timestamp()) - 120
        s.save()
        c.post(self.url(), {'scope': 'install', 'reason': 'compromised technician account',
                            'confirm_text': 'LOCK install'})
        self.assertFalse(VaultLockdown.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            _c, resp = self.post(self.admin)
        lockdown = VaultLockdown.objects.get()
        self.assertRedirects(resp, reverse('vault:lockdown_detail', args=[lockdown.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(lockdown.activated_by, self.admin)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_lockdown_activated',
                                                object_id=lockdown.pk).exists())

    def test_refused_without_recovery_code(self):
        VaultLockdownRecoveryCode.objects.all().delete()
        self.post(self.admin)
        self.assertFalse(VaultLockdown.objects.exists())
        with self.assertRaises(ld.LockdownError):
            ld.activate(ld.ScopeSpec(scope='install'), reason='no code configured here', via='console')

    def test_pages_render_and_no_recovery_button(self):
        lockdown = self.activate('credentials', password_ids=(self.pa.pk,))
        c = Client()
        _login(c, self.admin)
        page = c.get(reverse('vault:lockdown_overview'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'vault_lockdown recover')
        self.assertNotContains(page, 'name="action" value="recover"')
        detail = c.get(reverse('vault:lockdown_detail', args=[lockdown.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn(SECRET.encode(), detail.content)
        _login(c, self.tech)
        self.assertEqual(c.get(reverse('vault:lockdown_overview')).status_code, 403)
        self.assertEqual(c.get(reverse('vault:lockdown_detail', args=[lockdown.pk])).status_code, 403)

    def test_recovery_code_ui_shown_once_hashed_and_refused_during_lockdown(self):
        VaultLockdownRecoveryCode.objects.all().delete()
        c = Client()
        _login(c, self.admin)
        url = reverse('vault:lockdown_recovery_code')
        resp = c.post(url, {'confirm_text': 'NEW CODE', 'confirm_password': 'pw-lock-admin-151!'})
        self.assertEqual(resp.status_code, 200)
        code = resp.context['code']
        self.assertIn('no-store', resp['Cache-Control'])
        row = VaultLockdownRecoveryCode.objects.get()
        self.assertTrue(row.code_hash.startswith('$argon2id$'))
        self.assertNotIn(ld.normalize_code(code), row.code_hash)
        self.assertTrue(ld.verify_recovery_code(code))
        self.assertFalse(AuditLog.objects.filter(extra_data__icontains=ld.normalize_code(code)).exists())
        self.assertNotContains(c.get(reverse('vault:lockdown_overview')), code)
        # Replacing needs the current code.
        c.post(url, {'confirm_text': 'NEW CODE', 'confirm_password': 'pw-lock-admin-151!'})
        self.assertTrue(ld.verify_recovery_code(code))
        self.code = code
        self.activate('install')
        resp = c.post(url, {'confirm_text': 'NEW CODE', 'confirm_password': 'pw-lock-admin-151!',
                            'current_code': code})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ld.verify_recovery_code(code))


class SideEffectTests(_Base):
    def test_activation_side_effects_in_scope_only(self):
        _s1, tok_a = WebExtensionAuthToken.issue(user=self.tech, organization=self.a)
        _s2, tok_b = WebExtensionAuthToken.issue(user=self.tech, organization=self.b)
        pending = VaultRevealRequest.objects.create(password=self.pa, requester=self.peer, justification='need it')
        approved = VaultRevealRequest.objects.create(password=self.pa, requester=self.tech, justification='x')
        approved.approve(user=self.admin)
        other = VaultRevealRequest.objects.create(password=self.pb, requester=self.tech, justification='y')
        AuditLog.objects.create(user=self.peer, username='lock-peer', action='read', object_type='password',
                                object_id=self.pa.pk, organization=self.a,
                                extra_data={'operation': 'credential_disclosure', 'channel': 'web'})
        AuditLog.objects.create(user=self.tech, username='lock-tech', action='read', object_type='password',
                                object_id=self.pb.pk, organization=self.b,
                                extra_data={'operation': 'credential_disclosure', 'channel': 'web'})
        counts = (Password.objects.count(), VaultRevealRequest.objects.count(),
                  WebExtensionAuthToken.objects.count(), AuditLog.objects.count())

        lockdown = self.activate('customer', organization=self.a)

        tok_a.refresh_from_db(); tok_b.refresh_from_db()
        self.assertIsNotNone(tok_a.revoked_at)
        self.assertIsNone(tok_b.revoked_at)
        pending.refresh_from_db(); approved.refresh_from_db(); other.refresh_from_db()
        self.assertEqual(pending.status, 'cancelled')
        self.assertEqual(approved.status, 'expired')
        self.assertFalse(approved.is_currently_valid)
        self.assertEqual(other.status, 'pending')
        incident = VaultSecurityIncident.objects.get(lockdown=lockdown)
        self.assertEqual(incident.severity, 'critical')
        self.assertEqual(lockdown.incident_id, incident.pk)
        tasks = list(VaultRotationTask.objects.filter(lockdown=lockdown))
        self.assertEqual([t.password_id for t in tasks], [self.pa.pk])
        self.assertEqual(tasks[0].disclosure_count, 1)
        self.assertEqual(ld.review_list(lockdown)[0]['users'][0]['username'], 'lock-peer')
        # Nothing deleted.
        self.assertEqual(counts[:3], (Password.objects.count(), VaultRevealRequest.objects.count(),
                                      WebExtensionAuthToken.objects.count()))
        self.assertGreater(AuditLog.objects.count(), counts[3])
        self.assertTrue(VaultLockdown.objects.filter(pk=lockdown.pk).exists())

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_session_stamp_ended_by_lockdown(self):
        c = Client()
        _login(c, self.tech, self.a)
        self.assertIn(ld.SESSION_STAMP_KEY, c.session)
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 200)
        lockdown = self.activate('user', target_user=self.tech)
        VaultLockdown.objects.filter(pk=lockdown.pk).update(recovered_at=timezone.now())
        from vault.generation import bump_policy_generation
        bump_policy_generation()
        policy_state.clear_snapshot_cache()
        # The row is lifted by hand (not through recovery), yet the old session stays refused.
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 423)
        _login(c, self.tech, self.a)  # signing in again stamps the current generation
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 200)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_hostproof_state_stub(self):
        c = Client()
        _login(c, self.tech, self.a)
        url = reverse('vault:hostproof_state')
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['state'], 'unlocked')
        self.assertIn('no-store', r['Cache-Control'])
        # A customer lockdown elsewhere is decided per credential, not by the state endpoint.
        other = Organization.objects.create(name='Lock C', slug='lock-151-14-c')
        self.activate('customer', organization=other)
        self.assertEqual(c.get(url).json()['state'], 'unlocked')
        self.activate('user', target_user=self.tech)
        body = c.get(url).json()
        self.assertEqual(body['state'], 'locked')
        self.assertIn(body['reason'], ('session_ended', 'lockdown_active'))
        self.assertEqual(c.post(url).status_code, 405)
        self.assertIn(Client().get(url).status_code, (302, 401, 403))

    def test_recovery_refused_inside_the_web_server(self):
        lockdown = self.activate('user', target_user=self.peer)
        with mock.patch.dict(os.environ, {'SERVER_SOFTWARE': 'gunicorn/23'}):
            with self.assertRaises(CommandError):
                self.recover(lockdown)
            with self.assertRaises(ld.LockdownError):
                ld.recover(lockdown.pk, self.code, via='console')
        lockdown.refresh_from_db()
        self.assertIsNone(lockdown.recovered_at)

    def test_recovery_calls_the_detection_hook(self):
        lockdown = self.activate('user', target_user=self.peer)
        with mock.patch('vault.lockdown.report_emergency_access') as hook:
            self.recover(lockdown)
        hook.assert_called_once()
        self.assertEqual(hook.call_args.args[1], 'lockdown_recovery')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class ConsoleRecoveryTests(_Base):
    def test_recovery_needs_the_code(self):
        lockdown = self.activate('install')
        with self.assertRaises(CommandError):
            self.recover(lockdown, code='WRONG-CODE')
        lockdown.refresh_from_db()
        self.assertIsNone(lockdown.recovered_at)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_lockdown_recovery_refused').exists())
        with self.assertRaises(CommandError):
            call_command('vault_lockdown', 'recover', '--id', str(lockdown.pk), '--code-file', '/nonexistent')
        with self.assertRaises(ld.LockdownError):
            ld.recover(lockdown.pk, self.code, via='ui')
        # The code cannot be replaced while a lockdown is active without the current code.
        with self.assertRaises(ld.LockdownError):
            ld.set_recovery_code(via='console', replace_lost=True)
        with self.assertRaises(ld.LockdownError):
            ld.set_recovery_code(via='ui', current_code=self.code)
        out = self.recover(lockdown)
        self.assertNotIn(self.code, out)
        lockdown.refresh_from_db()
        self.assertIsNotNone(lockdown.recovered_at)
        self.assertEqual(lockdown.recovery_method, 'console')
        normalized = ld.normalize_code(self.code)
        for row in AuditLog.objects.all():
            self.assertNotIn(normalized, json.dumps(row.extra_data) + row.description)
        with self.assertRaises(CommandError):
            self.recover(lockdown)  # already recovered

    def test_recovery_restores_nothing_and_forces_sign_in(self):
        secret, token = WebExtensionAuthToken.issue(user=self.tech, organization=self.a)
        pending = VaultRevealRequest.objects.create(password=self.pa, requester=self.peer, justification='z')
        c = Client()
        _login(c, self.tech, self.a)
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 200)
        lockdown = self.activate('customer', organization=self.a)
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 423)
        self.recover(lockdown)
        token.refresh_from_db(); pending.refresh_from_db()
        self.assertIsNotNone(token.revoked_at)
        self.assertEqual(pending.status, 'cancelled')
        # The old browser session is signed out (session epoch) and its vault stamp is stale.
        resp = c.post(reverse('vault:password_reveal', args=[self.pa.pk]))
        self.assertNotEqual(resp.status_code, 200)
        self.assertNotIn(SECRET.encode(), resp.content)
        _login(c, self.tech, self.a)
        self.assertEqual(c.post(reverse('vault:password_reveal', args=[self.pa.pk])).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_lockdown_recovered').exists())

    def test_status_review_and_code_commands(self):
        lockdown = self.activate('credentials', password_ids=(self.pa.pk,))
        out = StringIO()
        call_command('vault_lockdown', 'status', stdout=out)
        self.assertIn(f'#{lockdown.pk}  ACTIVE', out.getvalue())
        out = StringIO()
        call_command('vault_lockdown', 'review', '--id', str(lockdown.pk), stdout=out)
        self.assertIn('Rotation tasks created', out.getvalue())
        self.recover(lockdown)
        out = StringIO()
        call_command('vault_lockdown', 'recovery-code', '--replace-lost', stdout=out)
        new_code = out.getvalue().strip().splitlines()[-1]
        self.assertTrue(ld.verify_recovery_code(new_code))
        self.assertFalse(ld.verify_recovery_code(self.code))
        with self.assertRaises(CommandError):
            call_command('vault_lockdown', 'activate', '--scope', 'install', '--reason', 'console test lockdown')
        call_command('vault_lockdown', 'activate', '--scope', 'install', '--reason', 'console test lockdown',
                     '--confirm-lockdown', stdout=StringIO())
        self.assertTrue(VaultLockdown.objects.filter(scope='install', recovered_at__isnull=True,
                                                     activated_by__isnull=True).exists())


# --- separate worker processes on one file SQLite database ---------------------------------

_WORKER = textwrap.dedent(r'''
    import json, os, sys
    sys.path.insert(0, os.environ['WP10_WORKTREE'])
    os.environ['DJANGO_SETTINGS_MODULE'] = 'wp10_worker_settings'
    sys.argv = ['manage.py', 'test']  # test-mode settings: no log files, per-process maintenance flag
    import django
    django.setup()
    from django.contrib.auth.models import User
    from django.test import Client
    from django.utils import timezone
    from accounts.models import Membership, Role, RoleTemplate
    from core.models import Organization
    from vault import lockdown as ld
    from vault.models import Password

    client = Client()
    state = {}

    def login():
        u = User.objects.get(username='wp10-worker')
        client.force_login(u)
        s = client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = Organization.objects.get(slug='wp10-worker').pk
        s.save()

    def reveal():
        pk = Password.objects.get(title='wp10 worker entry').pk
        r = client.post('/vault/%d/reveal/' % pk)
        return r.status_code, (os.environ['WP10_SECRET'].encode() in r.content)

    for line in sys.stdin:
        cmd = line.split()
        if not cmd:
            continue
        out = {}
        if cmd[0] == 'setup':
            org = Organization.objects.create(name='WP10 worker', slug='wp10-worker')
            tpl = RoleTemplate.objects.create(name='wp10 worker', vault_view=True, vault_view_password=True,
                                              vault_create=True, vault_edit=True, vault_delete=True)
            u = User.objects.create_user('wp10-worker', password='pw-wp10-worker!')
            Membership.objects.create(user=u, organization=org, role=Role.ADMIN, role_template=tpl)
            p = Password(organization=org, title='wp10 worker entry')
            p.set_password(os.environ['WP10_SECRET'])
            p.save()
            out['code'] = ld.set_recovery_code(via='console')
        elif cmd[0] == 'login':
            login()
        elif cmd[0] == 'reveal':
            out['status'], out['leak'] = reveal()
        elif cmd[0] == 'loop':
            results = []
            for i in range(int(cmd[1])):
                results.append(reveal()[0])
                if i == 2:
                    open(os.path.join(os.environ['WP10_TMP'], 'loop-started'), 'w').close()
            out['statuses'] = results
        elif cmd[0] == 'status':
            out['active'] = ld.any_active_lockdown()
        elif cmd[0] == 'activate':
            x = ld.activate(ld.ScopeSpec(scope='install'), reason='multi-worker test lockdown', via='console')
            out['id'] = x.pk
        elif cmd[0] == 'recover':
            ld.recover(int(cmd[1]), cmd[2], operator_label='test', via='console')
        print(json.dumps(out), flush=True)
''')

_SETTINGS = textwrap.dedent(r'''
    import os
    from config.settings import *  # noqa
    from config.settings import DATABASES, MIDDLEWARE
    DATABASES['default'] = dict(DATABASES['default'])
    DATABASES['default']['ENGINE'] = 'django.db.backends.sqlite3'
    DATABASES['default']['NAME'] = os.environ['WP10_DB']
    DATABASES['default'].pop('TEST', None)
    MIDDLEWARE = [m for m in MIDDLEWARE if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]
    SECURE_SSL_REDIRECT = False
    ALLOWED_HOSTS = ['testserver', 'localhost']
    HIBP_CHECK_ON_SAVE = False
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
    RATELIMIT_ENABLE = False  # the reveal limit (30/h) would cut the race loop short
    STORAGES = dict(STORAGES)
    STORAGES['staticfiles'] = {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}
''')


class _Worker:
    def __init__(self, env):
        self.proc = subprocess.Popen([sys.executable, env['WP10_SCRIPT']], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=open(env.get('WP10_STDERR', os.devnull), 'a'), text=True, env=env,
                                     cwd=env['WP10_TMP'])

    def ask(self, line, timeout=180):
        self.proc.stdin.write(line + '\n')
        self.proc.stdin.flush()
        result = {}

        def read():
            result['line'] = self.proc.stdout.readline()
        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(timeout)
        if not result.get('line'):
            self.close()
            raise AssertionError(f'worker gave no answer to {line!r}')
        return json.loads(result['line'])

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(30)
        except Exception:
            self.proc.kill()


class MultiProcessLockdownTests(SimpleTestCase):
    """Real separate processes (= gunicorn workers) on one file SQLite database
    with the production connection options (WAL, IMMEDIATE transactions). The
    database is a copy of the migrated test database (sqlite backup API)."""
    databases = {'default'}

    def setUp(self):
        if connections['default'].vendor != 'sqlite':
            # The workers share a copy of the migrated test database made with
            # the sqlite3 backup API and run with SQLite's production options;
            # on MariaDB every worker reads the same server, and the
            # cross-connection lockdown checks run in
            # tests_security_state.FileDatabaseConcurrencyTests.
            self.skipTest('multi-process copy of a SQLite file database (SQLite-specific)')
        self.tmp = tempfile.mkdtemp(prefix='wp10-workers-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        db = os.path.join(self.tmp, 'workers.sqlite3')
        conn = connections['default']
        conn.ensure_connection()
        dst = sqlite3.connect(db)
        conn.connection.backup(dst)
        dst.execute('PRAGMA journal_mode=WAL')
        dst.close()
        with open(os.path.join(self.tmp, 'wp10_worker_settings.py'), 'w') as fh:
            fh.write(_SETTINGS)
        script = os.path.join(self.tmp, 'worker.py')
        with open(script, 'w') as fh:
            fh.write(_WORKER)
        env = dict(os.environ)
        env.update({'WP10_DB': db, 'WP10_SCRIPT': script, 'WP10_TMP': self.tmp, 'WP10_WORKTREE': WORKTREE,
                    'WP10_SECRET': SECRET,
                    'PYTHONPATH': os.pathsep.join([self.tmp, WORKTREE] + [p for p in sys.path if p])})
        env.pop('DJANGO_SETTINGS_MODULE', None)
        self.env = env

    def test_other_worker_honours_lockdown_without_restart_and_after_restart(self):
        w1, w2 = _Worker(self.env), _Worker(self.env)
        w3 = None
        try:
            code = w1.ask('setup')['code']
            w1.ask('login')
            self.assertEqual(w1.ask('reveal'), {'status': 200, 'leak': True})
            lockdown_id = w2.ask('activate')['id']
            # Worker 1 was not restarted: its next request is refused.
            self.assertEqual(w1.ask('reveal'), {'status': 423, 'leak': False})
            # A freshly started worker (restart) is refused too.
            w3 = _Worker(self.env)
            w3.ask('login')
            self.assertEqual(w3.ask('reveal'), {'status': 423, 'leak': False})
            # Recovery in worker 2; worker 1's old session must sign in again.
            w2.ask(f'recover {lockdown_id} {code}')
            again = w1.ask('reveal')
            self.assertNotEqual(again['status'], 200)
            self.assertFalse(again['leak'])
            w1.ask('login')
            self.assertEqual(w1.ask('reveal'), {'status': 200, 'leak': True})
        finally:
            for w in (w1, w2, w3):
                if w is not None:
                    w.close()

    def test_reveal_racing_a_lockdown_never_discloses_after_the_lockdown_commit(self):
        w1, w2 = _Worker(self.env), _Worker(self.env)
        try:
            w1.ask('setup')
            w1.ask('login')
            w2.ask('status')  # worker 2 is up and connected before the race starts
            box = {}
            t = threading.Thread(target=lambda: box.update(w1.ask('loop 120')))
            t.start()
            marker = os.path.join(self.tmp, 'loop-started')
            deadline = time.monotonic() + 120
            while not os.path.exists(marker) and time.monotonic() < deadline:
                time.sleep(0.01)
            lockdown_id = w2.ask('activate')['id']
            t.join(300)
            statuses = box['statuses']
            self.assertTrue(set(statuses) <= {200, 423}, statuses)
            self.assertIn(200, statuses)  # the race really overlapped: reveals before ...
            self.assertIn(423, statuses)  # ... and refusals after the lockdown
            # Once refused, never allowed again (the lockdown is not lifted).
            first_refusal = statuses.index(423) if 423 in statuses else len(statuses)
            self.assertNotIn(200, statuses[first_refusal:])
            self.assertEqual(w1.ask('reveal')['status'], 423)
            db = sqlite3.connect(self.env['WP10_DB'])
            try:
                (lock_audit,) = db.execute(
                    "SELECT id FROM audit_logs WHERE object_type='vault_lockdown' AND object_id=? "
                    "AND json_extract(extra_data, '$.operation')='vault_lockdown_activated'",
                    (lockdown_id,)).fetchone()
                disclosures = db.execute(
                    "SELECT id, success, action, json_extract(extra_data, '$.result') FROM audit_logs WHERE json_extract(extra_data, '$.operation')="
                    "'credential_disclosure' AND object_id=(SELECT id FROM passwords WHERE "
                    "title='wp10 worker entry')").fetchall()
            finally:
                db.close()
            # Every disclosure was committed before the lockdown's own commit, and
            # every 200 has its audit row (disclose() writes it before decrypting).
            self.assertTrue(all(row[0] < lock_audit for row in disclosures), (lock_audit, disclosures, statuses))
            self.assertEqual(len(disclosures), statuses.count(200))
        finally:
            w1.close()
            w2.close()
