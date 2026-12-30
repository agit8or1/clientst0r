"""Vault gates at the request level: approvals that end, audit rows of refused
and allowed reveals, cache headers, an unavailable audit store, and places a
secret value must never appear.

Synthetic customers and values only. Approval claims under concurrency are in
tests_reveal_race_117 and tests_s2_verify; attachments in tests_fin_151; the
permission matrix over the channels in tests_reveal_permissions.
"""
import logging
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from api.models import APIKey
from api_mobile.models import MobileAuthToken
from audit.models import AuditLog
from core.models import (
    Organization,
    SecureNote,
    SystemSetting,
    Webhook,
    WebhookDelivery,
)
from vault import policy_state
from vault.models import (
    Password,
    PersonalVault,
    VaultAccessGrant,
    WebExtensionAuthToken,
)
from vault.tests_approvals import _approved
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'made up value for these tests'
NOTES = 'made up note for these tests'
LICENSE = 'SYN-GATE-LIC-930'
SEED = 'JBSWY3DPEHPK3PXP'
VALUES = (SECRET, NOTES, LICENSE, SEED)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())
        if record.exc_info:
            self.lines.append(logging.Formatter().formatException(record.exc_info))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False,
                   HIBP_CHECK_ON_SAVE=False)
class _GateBase(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.addCleanup(policy_state.clear_snapshot_cache)
        self.org = Organization.objects.create(name='Gate Co', slug='gate-930')
        self.user = User.objects.create_user('gate-user', 'user@gate.example.test', 'pw-Gate-930!')
        self.approver = User.objects.create_user('gate-approver', 'appr@gate.example.test', 'pw-Gate-930!')
        for u in (self.user, self.approver):
            Membership.objects.create(user=u, organization=self.org, role=Role.OWNER, is_active=True,
                                      is_org_admin=u is self.approver)
        self.entry = self.make('Gate entry')
        self.gated = self.make('Gated entry', requires_reveal_approval=True)

    def make(self, title, **extra):
        p = Password(organization=self.org, title=title, username='admin', **extra)
        p.set_password(SECRET)
        p.set_secure_notes(NOTES)
        p.set_otp_secret(SEED)
        p.license_key = LICENSE
        p.save()
        return p

    def web(self, user=None):
        c = Client()
        c.force_login(user or self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def reveal(self, entry, client=None):
        return (client or self.web()).post(reverse('vault:password_reveal', args=[entry.pk]))

    def rest(self):
        _, key = APIKey.create_key(self.org, self.user, 'gate', role=Role.OWNER, resource_scopes=None)
        return Client(HTTP_AUTHORIZATION=f'Bearer {key}')

    def mobile(self):
        raw, _ = MobileAuthToken.issue(self.user)
        return Client(HTTP_AUTHORIZATION=f'Token {raw}')

    def extension(self):
        raw, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')

    def assert_no_value(self, text, where=''):
        for value in VALUES:
            self.assertNotIn(value, text, where)

    def assert_no_store(self, resp):
        self.assertIn('no-store', resp.get('Cache-Control', ''), resp.status_code)


class ApprovalEndTests(_GateBase):
    def test_an_approval_stops_working_when_it_expires(self):
        approval = _approved(self.gated, self.user, expires_at=timezone.now() - timedelta(seconds=1))
        resp = self.reveal(self.gated)
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(resp.json()['requires_approval'])
        self.assert_no_value(resp.content.decode())
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)
        # The same approval inside its time reveals.
        type(approval).objects.filter(pk=approval.pk).update(expires_at=timezone.now() + timedelta(minutes=5))
        self.assertEqual(self.reveal(self.gated).status_code, 200)

    def test_a_revoked_grant_is_refused_on_the_next_request(self):
        c = self.web()
        self.web(self.approver).post(
            reverse('vault:password_grant_create', args=[self.gated.pk]),
            {'user_id': self.user.pk, 'hours': '4', 'channels': ['web'], 'reason': 'on call for the core switch'})
        grant = VaultAccessGrant.objects.get(password=self.gated, user=self.user)
        self.assertEqual(self.reveal(self.gated, c).status_code, 200)
        self.web(self.approver).post(reverse('vault:grant_revoke', args=[grant.pk]))
        grant.refresh_from_db()
        self.assertIsNotNone(grant.revoked_at)
        resp = self.reveal(self.gated, c)
        self.assertEqual(resp.status_code, 403)
        self.assert_no_value(resp.content.decode())


class MachineIdentityApprovalTests(_GateBase):
    """An approval or grant given to a person is not usable by their API key,
    whether the entry's own flag or its classification asks for approval."""

    def test_policy_approval_is_not_usable_by_an_api_key(self):
        from vault.approvals import approval_needed, policy_for
        by_policy = self.make('Policy approval', policy_overrides={'approval_required': True})
        self.assertFalse(by_policy.requires_reveal_approval)
        self.assertTrue(approval_needed(by_policy, policy_for(by_policy)))
        rest = self.rest()
        for entry in (by_policy, self.gated):
            approval = _approved(entry, self.user, channel='any', action='any')
            for method, url in (('post', f'/api/passwords/{entry.pk}/reveal/'),
                                ('get', f'/api/passwords/{entry.pk}/?reveal=true'),
                                ('get', f'/api/passwords/{entry.pk}/otp/')):
                with self.subTest(entry=entry.title, url=url):
                    resp = getattr(rest, method)(url)
                    self.assertEqual(resp.status_code, 403, resp.content[:300])
                    self.assert_no_value(resp.content.decode())
            approval.refresh_from_db()
            self.assertIsNone(approval.revealed_at)

    def test_unreadable_policy_refuses(self):
        with patch('vault.approvals.policy_for', side_effect=RuntimeError('policy store down')):
            resp = self.rest().post(f'/api/passwords/{self.entry.pk}/reveal/')
        self.assertEqual(resp.status_code, 503)
        self.assert_no_value(resp.content.decode())


class AuditRowTests(_GateBase):
    def rows(self, entry):
        return AuditLog.objects.filter(object_type='password', object_id=entry.pk)

    def test_refused_reveal_leaves_a_failed_row_and_no_reveal_row(self):
        self.assertEqual(self.reveal(self.gated).status_code, 403)
        denied = self.rows(self.gated).get(action='reveal_blocked_no_approval')
        self.assertFalse(denied.success)
        self.assertEqual((denied.username, denied.organization_id), ('gate-user', self.org.pk))
        self.assertFalse(self.rows(self.gated).filter(action='reveal').exists())
        self.assert_no_value(f'{denied.description} {denied.extra_data}')

    def test_allowed_reveal_names_person_entry_customer_and_no_value(self):
        self.assertEqual(self.reveal(self.entry).status_code, 200)
        row = self.rows(self.entry).get(action='reveal')
        self.assertTrue(row.success)
        self.assertEqual((row.user_id, row.organization_id, row.object_repr),
                         (self.user.pk, self.org.pk, 'Gate entry'))
        self.assert_no_value(f'{row.description} {row.extra_data}')


class NoStoreAndAuditOutageTests(_GateBase):
    """Channels not covered by tests_disclosure_security / tests_s2_verify."""

    def test_answers_are_never_cached(self):
        self.assert_no_store(self.reveal(self.gated))  # a refusal
        otp = self.make('Gate code', password_type='otp')
        qr = self.web().get(f'/vault/{otp.pk}/qrcode/')
        self.assertEqual(qr.status_code, 200)
        self.assert_no_store(qr)
        self.assert_no_store(self.mobile().post(f'/api/mobile/v1/vault/{self.entry.pk}/reveal/'))
        self.assert_no_store(self.extension().get(f'/vault/api/extension/{self.entry.pk}/totp/'))
        self.assert_no_store(self.rest().get(f'/api/passwords/{self.entry.pk}/'))

    def test_portal_reveal_is_never_cached(self):
        from psa.models import ClientPSASettings
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        ClientPSASettings.objects.create(organization=self.org, portal_enabled=True)
        shared = self.make('Shared entry', client_visible=True, client_access_mode='all_org')
        customer = User.objects.create_user('gate-portal', password='pw-Gate-930!')
        Membership.objects.create(user=customer, organization=self.org, role=Role.READONLY, is_active=True)
        resp = self.web(customer).post(f'/portal/vault/{shared.pk}/reveal/')
        self.assertEqual(resp.json().get('password'), SECRET)
        self.assert_no_store(resp)

    def test_nothing_is_read_when_the_audit_table_refuses_writes(self):
        """The failure is raised by the AuditLog table itself, below every helper."""
        web, rest, mobile, ext = self.web(), self.rest(), self.mobile(), self.extension()
        otp = self.make('Gate code', password_type='otp')
        calls = {
            'web': lambda: self.reveal(self.entry, web),
            'web totp': lambda: web.get(f'/vault/{otp.pk}/otp/'),
            'web qr': lambda: web.get(f'/vault/{otp.pk}/qrcode/'),
            'api': lambda: rest.post(f'/api/passwords/{self.entry.pk}/reveal/'),
            'api totp': lambda: rest.get(f'/api/passwords/{otp.pk}/otp/'),
            'mobile': lambda: mobile.post(f'/api/mobile/v1/vault/{self.entry.pk}/reveal/'),
            'extension': lambda: ext.post(f'/vault/api/extension/{self.entry.pk}/reveal/'),
        }
        from django.db import DatabaseError
        for name, call in calls.items():
            with self.subTest(name), \
                    patch.object(AuditLog, 'save', side_effect=DatabaseError('audit table unavailable')), \
                    patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')) as pw, \
                    patch.object(Password, 'get_otp_secret', side_effect=AssertionError('decrypted')) as seed:
                resp = call()
                self.assertEqual(resp.status_code, 503, resp.content[:300])
                self.assert_no_value(resp.content.decode(errors='ignore'), name)
                pw.assert_not_called()
                seed.assert_not_called()


class NoValueOutsideRevealTests(_GateBase):
    """Metadata pages and feeds, scheduled jobs, webhooks, e-mail and logs."""

    def setUp(self):
        super().setUp()
        self.capture = _Capture()
        root = logging.getLogger()
        level = root.level
        root.addHandler(self.capture)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, self.capture)
        self.addCleanup(lambda: self.assert_no_value('\n'.join(self.capture.lines), 'log'))

    def test_metadata_responses(self):
        web, rest, mobile, ext = self.web(), self.rest(), self.mobile(), self.extension()
        pages = {
            'list': web.get(reverse('vault:password_list')),
            'detail': web.get(reverse('vault:password_detail', args=[self.entry.pk])),
            'edit': web.get(reverse('vault:password_edit', args=[self.entry.pk])),
            'api list': rest.get('/api/passwords/'),
            'api detail': rest.get(f'/api/passwords/{self.entry.pk}/'),
            'mobile list': mobile.get('/api/mobile/v1/vault/'),
            'mobile detail': mobile.get(f'/api/mobile/v1/vault/{self.entry.pk}/'),
            'graphql': web.post('/api/v2/graphql/', {'query': '{ passwords { id title } }'},
                                content_type='application/json'),
            'extension autofill': ext.get('/vault/api/extension/autofill/?url=https://gate.example.test'),
        }
        for name, resp in pages.items():
            with self.subTest(name):
                self.assertEqual(resp.status_code, 200, resp.content[:200])
                self.assert_no_value(resp.content.decode(), name)

    def test_export_holds_no_clear_value(self):
        root = User.objects.create_superuser('gate-root', 'root@gate.example.test', 'pw-Gate-930!')
        for fmt in ('json', 'csv'):
            resp = self.web(root).post('/core/settings/data-export/export/', {
                'type': 'passwords', 'format': fmt, 'confirm_password': 'pw-Gate-930!'})
            with self.subTest(fmt):
                self.assertEqual(resp.status_code, 200)
                self.assertIn('Gate entry', resp.content.decode())
                self.assert_no_value(resp.content.decode(), fmt)

    def test_webhooks_and_emails(self):
        User.objects.create_superuser('gate-notify', 'notify@gate.example.test', 'pw-Gate-930!')
        s = SystemSetting.get_settings()
        s.webhooks_enabled = True
        s.save()
        Webhook.objects.create(organization=self.org, name='gate', url='https://hooks.gate.example.test/x',
                               events=['password.accessed', 'password.created'], is_active=True)
        sent = []

        class Session:
            trust_env = True

            def post(self, url, data=None, headers=None, timeout=None):
                sent.append(data if isinstance(data, str) else data.decode())
                return type('R', (), {'status_code': 200, 'text': 'ok'})()

        with override_settings(WEBHOOK_DELIVERY_ASYNC=False), \
                patch('core.webhook_sender.guard_session', side_effect=lambda *a, **k: Session()), \
                self.captureOnCommitCallbacks(execute=True):
            self.make('Announced entry')
            self.assertEqual(self.reveal(self.entry).status_code, 200)
            self.web().post(reverse('vault:password_request_reveal', args=[self.gated.pk]),
                            {'justification': 'router replacement this evening'})
            self.web().post(reverse('vault:password_break_glass', args=[self.gated.pk]),
                            {'justification': 'Outage at the main site and no approver can be reached now.'})
        self.assertTrue(any('password.accessed' in body for body in sent), sent)
        self.assertTrue(any('password.created' in body for body in sent), sent)
        self.assert_no_value('\n'.join(sent), 'webhook')
        self.assert_no_value(str(list(WebhookDelivery.objects.values_list('payload', flat=True))), 'delivery log')
        self.assertTrue(mail.outbox)
        self.assert_no_value('\n'.join(f'{m.subject}\n{m.body}\n{m.alternatives}' for m in mail.outbox), 'e-mail')

    def test_scheduled_breach_scan(self):
        out = StringIO()
        with patch('vault.breach_checker.PasswordBreachChecker.check_password', return_value=(True, 7)):
            call_command('check_password_breaches', '--force', '-v', '3', stdout=out, stderr=out)
        self.assertIn('vault entry', out.getvalue())
        self.assert_no_value(out.getvalue(), 'job output')
        rows = AuditLog.objects.filter(extra_data__operation='vault_server_use')
        self.assertEqual(rows.count(), 1)
        self.assert_no_value(str(rows.values()), 'audit')


class SecureNotePageTests(_GateBase):
    """Secure messages: the page that shows one is never cached, and a failure
    to decrypt says nothing about the reason."""

    BODY = 'synthetic-message-930'

    def note(self, **extra):
        n = SecureNote(sender=self.approver, organization=self.org, title='Gate note', **extra)
        n.set_content(self.BODY)
        if extra.get('link_only'):
            n.generate_access_token()
        n.save()
        if not extra.get('link_only'):
            n.recipients.add(self.user)
        return n

    def test_recipient_page_is_not_cached(self):
        resp = self.web().get(reverse('core:secure_note_detail', args=[self.note().pk]))
        self.assertContains(resp, self.BODY)
        self.assert_no_store(resp)

    def test_link_page_is_not_cached(self):
        n = self.note(link_only=True)
        resp = Client().get(n.get_share_url())
        self.assertContains(resp, self.BODY)
        self.assert_no_store(resp)

    def test_decrypt_failure_shows_no_reason(self):
        n = self.note()
        with patch.object(SecureNote, 'get_content', side_effect=ValueError('internal key detail')):
            resp = self.web().get(reverse('core:secure_note_detail', args=[n.pk]))
        self.assertNotContains(resp, 'internal key detail')
        self.assertContains(resp, 'could not be decrypted')


class PersonalVaultHeaderTests(_GateBase):
    def test_edit_page_with_the_content_is_not_cached(self):
        item = PersonalVault(user=self.user, title='Gate personal')
        item.set_content(NOTES)
        item.save()
        resp = self.web().get(reverse('vault:personal_vault_edit', args=[item.pk]))
        self.assertContains(resp, NOTES)
        self.assert_no_store(resp)
