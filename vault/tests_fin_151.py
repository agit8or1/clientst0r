"""Finishing work on the vault hardening programme (151.4, 151.6, 151.7, 151.9, 151.15).

Real customers, users, memberships, entries, files on disk and the Django test
client on the test database. Patches are limited to forcing an audit write
failure (to prove fail-closed behaviour) and nothing in vault.policy is mocked.
"""
import base64
import os
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import connection
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault import classification as vc
from vault import policy, policy_state
from vault.models import Password, PersonalVault, VaultAccessRule, VaultRevealRequest
from vault.models_security import VaultLockdown
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'fin-151-synthetic-secret'
LICENSE = 'FIN151-LIC-AAAA-BBBB-CCCC'
FILE_BYTES = b'fin-151 attachment body: synthetic recovery sheet'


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
        cls.org = Organization.objects.create(name='Fin A', slug='fin-151-a')
        cls.org2 = Organization.objects.create(name='Fin B', slug='fin-151-b')
        cls.full = RoleTemplate.objects.create(
            name='fin full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True, files_view=True, files_upload=True, tickets_view=True)
        cls.tech = User.objects.create_user('fin-tech', password='pw-fin-151!')
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.ADMIN, role_template=cls.full)

    def setUp(self):
        cache.clear()
        vc.clear_row_cache()
        policy_state.clear_snapshot_cache()
        self.c = Client()
        _login(self.c, self.tech, self.org)

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def entry(self, title='Core switch', org=None, **kw):
        p = Password(organization=org or self.org, title=title, username='admin', **kw)
        p.set_password(SECRET)
        p.save()
        return p

    @staticmethod
    def classify(credential, value='standard', **overrides):
        Password.objects.filter(pk=credential.pk).update(classification=value, policy_overrides=overrides)
        vc.clear_row_cache()
        return Password.objects.get(pk=credential.pk)


# --- 151.4 ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebListDecisionTests(_Base):
    URL = '/vault/datatables/'

    def _rows(self):
        from django.urls import reverse
        r = self.c.get(reverse('vault:password_list_datatables'), {'length': 100})
        self.assertEqual(r.status_code, 200)
        return r.json()['data']

    def test_credential_lockdown_withholds_the_row_without_its_metadata(self):
        locked = self.entry('Locked firewall zz151')
        self.entry('Open switch zz151')
        lockdown = VaultLockdown.objects.create(scope='credentials')
        lockdown.targets.create(password=locked)
        policy_state.clear_snapshot_cache()
        rows = self._rows()
        text = str(rows)
        self.assertIn('Open switch zz151', text)
        self.assertNotIn('Locked firewall zz151', text)
        self.assertIn('Withheld', text)
        self.assertEqual(len(rows), 2)

    def test_list_rows_are_decided_with_bounded_queries(self):
        from django.urls import reverse
        url = reverse('vault:password_list_datatables')
        for i in range(3):
            self.entry(f'Seed {i}')
        self.c.get(url, {'length': 100})  # warm the per-process caches
        with CaptureQueriesContext(connection) as small:
            self.c.get(reverse('vault:password_list_datatables'), {'length': 100})
        for i in range(15):
            self.entry(f'More {i}')
        self.c.get(url, {'length': 100})
        with CaptureQueriesContext(connection) as large:
            self.c.get(reverse('vault:password_list_datatables'), {'length': 100})
        # Deciding each row adds no query per row. (Password.is_breached reads the
        # breach checks once per row; that per-row read predates the decision
        # and is left out of this count.)
        def decided(ctx):
            return [q for q in ctx.captured_queries if 'password_breach_checks' not in q['sql']]
        # Two queries of slack for request bookkeeping that runs now and then
        # (session save, lockout clean-up); 15 more rows would add 15+.
        self.assertLessEqual(len(decided(large)), len(decided(small)) + 2)

    def test_personal_vault_list_hidden_under_a_user_lockdown(self):
        item = PersonalVault(user=self.tech, title='zz-my-item-151')
        item.set_content('note')
        item.save()
        from django.urls import reverse
        self.assertContains(self.c.get(reverse('vault:personal_vault_list')), 'zz-my-item-151')
        VaultLockdown.objects.create(scope='user', target_user=self.tech)
        policy_state.clear_snapshot_cache()
        r = self.c.get(reverse('vault:personal_vault_list'))
        self.assertNotContains(r, 'zz-my-item-151')


# --- 151.6 ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LicenseKeyFormTests(_Base):
    """The edit form never echoes the stored license key (it used to render it
    in clear, an unaudited reveal) and writes through set_license_key()."""

    def _licensed(self):
        p = Password(organization=self.org, title='Licensed app', password_type='software_license')
        p.set_password(SECRET)
        p.set_license_key(LICENSE)
        p.save()
        return p

    def _post(self, entry, **extra):
        data = {'title': entry.title, 'password_type': 'software_license', 'hibp_scan_frequency': '24',
                'client_access_mode': 'none'}
        data.update(extra)
        with patch('vault.forms.PasswordBreachChecker'):
            return self.c.post(f'/vault/{entry.pk}/edit/', data)

    def test_edit_page_does_not_contain_the_license_key(self):
        entry = self._licensed()
        r = self.c.get(f'/vault/{entry.pk}/edit/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, LICENSE)
        self.assertNotContains(r, Password.objects.get(pk=entry.pk).license_key)
        self.assertContains(r, 'leave blank to keep it')

    def test_blank_keeps_new_value_replaces_clear_removes(self):
        entry = self._licensed()
        self.assertEqual(self._post(entry).status_code, 302)
        self.assertEqual(Password.objects.get(pk=entry.pk).get_license_key(), LICENSE)
        with patch.object(Password, 'set_license_key', autospec=True,
                          side_effect=Password.set_license_key) as setter:
            self.assertEqual(self._post(entry, license_key='NEW-KEY-151-6').status_code, 302)
        setter.assert_called()
        self.assertEqual(Password.objects.get(pk=entry.pk).get_license_key(), 'NEW-KEY-151-6')
        self.assertEqual(self._post(entry, clear_license_key='on').status_code, 302)
        self.assertEqual(Password.objects.get(pk=entry.pk).get_license_key(), '')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LicenseKeyFormV3Tests(_Base):
    def setUp(self):
        super().setUp()
        from vault.tests_server_use import LicenseKeyV3ChannelTests
        LicenseKeyV3ChannelTests._root_key(self)

    def test_v3_record_edit_page_shows_neither_ciphertext_nor_key_and_blank_keeps_it(self):
        from vault.crypto import is_v3
        p = Password(organization=self.org, title='V3 licensed', password_type='software_license')
        p.set_password(SECRET)
        p.license_key = LICENSE
        p.save()
        stored = Password.objects.get(pk=p.pk).license_key
        self.assertTrue(is_v3(stored))
        r = self.c.get(f'/vault/{p.pk}/edit/')
        self.assertNotContains(r, LICENSE)
        self.assertNotContains(r, stored)
        with patch('vault.forms.PasswordBreachChecker'):
            self.c.post(f'/vault/{p.pk}/edit/', {'title': 'V3 licensed', 'password_type': 'software_license',
                                                  'hibp_scan_frequency': '24', 'client_access_mode': 'none'})
        fresh = Password.objects.get(pk=p.pk)
        self.assertEqual(fresh.get_license_key(), LICENSE)
        self.assertTrue(is_v3(fresh.license_key))


# --- 151.7 ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReasonTicketPromptTests(_Base):
    def _reveal(self, entry, **headers):
        return self.c.post(f'/vault/{entry.pk}/reveal/', **headers)

    def test_reason_required_is_asked_for_and_recorded(self):
        entry = self.classify(self.entry(), reason_required=True)
        r = self._reveal(entry)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'reason_required')
        self.assertTrue(r.json()['reason_required'])
        self.assertNotIn(SECRET.encode(), r.content)
        short = self._reveal(entry, HTTP_X_VAULT_REASON='too short')
        self.assertEqual(short.json()['code'], 'reason_required')
        ok = self._reveal(entry, HTTP_X_VAULT_REASON='Restoring%20the%20core%20switch%20%C3%BC')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['password'], SECRET)
        row = AuditLog.objects.filter(object_id=entry.pk, action='reveal').latest('id')
        self.assertIn('Restoring the core switch', row.extra_data.get('reason', ''))

    def test_reason_as_post_field_and_on_totp_code(self):
        entry = self.entry('TOTP entry')
        entry.set_otp_secret('JBSWY3DPEHPK3PXP')
        entry.save()
        entry = self.classify(entry, reason_required=True)
        r = self.c.post(f'/vault/{entry.pk}/reveal/', {'access_reason': 'Ticket work on the firewall'})
        self.assertEqual(r.status_code, 200, r.content)
        from django.urls import reverse
        url = reverse('vault:generate_otp', args=[entry.pk])
        self.assertEqual(self.c.get(url).json()['code'], 'reason_required')
        ok = self.c.get(url, HTTP_X_VAULT_REASON='Signing in for the customer')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertIn('otp', ok.json())

    def test_ticket_required_accepts_a_ticket_of_the_customer_only(self):
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        entry = self.classify(self.entry(), ticket_required=True)
        refs = dict(queue=Queue.objects.create(name='fin-queue', slug='fin-queue'),
                    priority=TicketPriority.objects.create(code='FINP', name='Fin P'),
                    ticket_type=TicketType.objects.create(name='Fin type', slug='fin-type'),
                    status=TicketStatus.objects.create(name='Fin new', slug='fin-new'))

        def ticket(org):
            return Ticket.objects.create(organization=org, subject='Switch down', **refs)
        own, other = ticket(self.org), ticket(self.org2)
        r = self._reveal(entry)
        self.assertEqual(r.json()['code'], 'ticket_required')
        self.assertTrue(r.json()['ticket_required'])
        self.assertEqual(self._reveal(entry, HTTP_X_VAULT_TICKET=other.ticket_number).json()['code'],
                         'ticket_required')
        ok = self._reveal(entry, HTTP_X_VAULT_TICKET=own.ticket_number)
        self.assertEqual(ok.status_code, 200, ok.content)
        row = AuditLog.objects.filter(object_id=entry.pk, action='reveal').latest('id')
        self.assertEqual(row.extra_data.get('ticket_id'), own.pk)

    def test_critical_is_no_longer_blocked_by_missing_prompts(self):
        problems = vc.assignable('critical', self.entry())
        self.assertFalse(any('reason' in p or 'ticket prompt' in p for p in problems), problems)
        self.assertTrue(vc.FACTOR_AVAILABLE['reason'])
        self.assertTrue(vc.FACTOR_AVAILABLE['ticket'])

    def test_bearer_channels_without_a_prompt_refuse(self):
        entry = self.classify(self.entry(), reason_required=True)
        req = RequestFactory().post('/vault/api/extension/x/')
        req.user = self.tech
        from types import SimpleNamespace
        req.extension_token = SimpleNamespace(pk=1, mfa_verified=True)
        decision = policy.decide(policy.AccessRequest(user=self.tech, request=req, channel='extension',
                                                      action='reveal_password', credential=entry))
        self.assertEqual(decision.code, 'reason_required')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobileTokenMfaTests(_Base):
    def test_token_records_mfa_only_after_the_second_factor(self):
        from api_mobile.models import MobileAuthToken
        _raw, plain = MobileAuthToken.issue(self.tech)
        self.assertFalse(plain.mfa_verified)
        _raw, verified = MobileAuthToken.issue(self.tech, mfa_verified=True)
        self.assertTrue(verified.mfa_verified)

    def test_mfa_sign_in_and_refresh(self):
        from api_mobile.models import MobileAuthToken
        with patch('api_mobile.views_auth.consume_mfa_token', return_value=self.tech), \
                patch('api_mobile.views_auth.verify_totp_code', return_value=True):
            r = Client().post('/api/mobile/v1/auth/mfa/', {'mfa_token': 't', 'code': '123456'},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        token = r.json()['token']
        row = MobileAuthToken.lookup(token)
        self.assertTrue(row.mfa_verified)
        r = Client().post('/api/mobile/v1/auth/refresh/', HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(MobileAuthToken.lookup(r.json()['token']).mfa_verified)
        _raw, plain = MobileAuthToken.issue(self.tech)
        r = Client().post('/api/mobile/v1/auth/refresh/', HTTP_AUTHORIZATION=f'Token {_raw}')
        self.assertFalse(MobileAuthToken.lookup(r.json()['token']).mfa_verified)

    def test_policy_counts_a_verified_mobile_token_as_second_factor(self):
        from api_mobile.models import MobileAuthToken
        entry = self.classify(self.entry(), mfa_required=True)
        for verified, expected_not in ((False, None), (True, 'mfa_required')):
            _raw, row = MobileAuthToken.issue(self.tech, mfa_verified=verified)
            req = RequestFactory().post('/api/mobile/v1/vault/x/')
            req.user = self.tech
            req.auth = row
            code = policy.decide(policy.AccessRequest(user=self.tech, request=req, channel='mobile',
                                                      action='reveal_password', credential=entry)).code
            if verified:
                self.assertNotEqual(code, expected_not)
            else:
                self.assertEqual(code, 'mfa_required')


# --- 151.9 ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttachmentDownloadTests(_Base):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix='cs0r-fin151-')
        self.addCleanup(shutil.rmtree, self.media, True)
        o = override_settings(MEDIA_ROOT=self.media)
        o.enable()
        self.addCleanup(o.disable)

    def attach(self, entry):
        from files.models import Attachment
        att = Attachment(organization=entry.organization, entity_type='password', entity_id=entry.pk,
                         original_filename='recovery.txt', file_size=len(FILE_BYTES), content_type='text/plain',
                         uploaded_by=self.tech)
        att.file.save('recovery.txt', ContentFile(FILE_BYTES), save=False)
        att.save()
        return att

    def download(self, att, via='files', **headers):
        url = f'/files/serve/{att.pk}/' if via == 'files' else f'/media/{att.file.name}'
        r = self.c.get(url, **headers)
        body = b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content
        return r, body

    def test_downloads_have_an_hourly_limit(self):
        att = self.attach(self.entry())
        with patch('vault.attachments.ATTACHMENT_RATE', '2/h'):
            answers = [self.download(att, via) for via in ('files', 'media', 'files')]
        self.assertEqual([r.status_code for r, _ in answers], [200, 200, 429])
        self.assertNotIn(FILE_BYTES, answers[2][1])
        self.assertEqual(AuditLog.objects.filter(action='download', extra_data__attachment_id=att.pk).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action='download_rate_limited').exists())

    def test_each_download_is_audited_per_file_before_it_is_sent(self):
        entry = self.entry()
        att = self.attach(entry)
        for via in ('files', 'media'):
            r, body = self.download(att, via)
            self.assertEqual(r.status_code, 200, (via, body[:200]))
            self.assertEqual(body, FILE_BYTES)
            self.assertIn('no-store', r['Cache-Control'])
        rows = AuditLog.objects.filter(object_id=entry.pk, action='download', extra_data__attachment_id=att.pk)
        self.assertEqual(rows.count(), 2)
        self.assertEqual(rows.first().extra_data['file_name'], 'recovery.txt')

    def test_no_file_when_the_audit_row_cannot_be_written(self):
        att = self.attach(self.entry())
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit down')):
            r, body = self.download(att)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(FILE_BYTES, body)

    def test_approval_gated_entry_needs_an_approval_which_the_download_spends(self):
        entry = self.entry('Gated', requires_reveal_approval=True)
        att = self.attach(entry)
        r, body = self.download(att)
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(FILE_BYTES, body)
        approver = User.objects.create_user('fin-approver', password='x')
        VaultRevealRequest.objects.create(
            password=entry, requester=self.tech, status='approved', justification='restore', decided_by=approver,
            decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1), action='reveal_attachment')
        r, body = self.download(att)
        self.assertEqual(r.status_code, 200, body[:300])
        self.assertEqual(body, FILE_BYTES)
        r, body = self.download(att)  # single use: spent
        self.assertEqual(r.status_code, 403)
        # An approval for the password does not open the file.
        VaultRevealRequest.objects.create(
            password=entry, requester=self.tech, status='approved', justification='pw only', decided_by=approver,
            decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1), action='reveal_password')
        self.assertEqual(self.download(att)[0].status_code, 403)

    def test_access_rule_lockdown_and_reason_apply(self):
        entry = self.entry()
        att = self.attach(entry)
        VaultLockdown.objects.create(scope='customer', organization=self.org)
        policy_state.clear_snapshot_cache()
        r, body = self.download(att)
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(FILE_BYTES, body)
        VaultLockdown.objects.all().update(recovered_at=timezone.now())
        policy_state.clear_snapshot_cache()
        entry = self.classify(entry, reason_required=True)
        r, body = self.download(att)
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(FILE_BYTES, body)
        r, body = self.download(att, HTTP_X_VAULT_REASON='Restoring the switch config')
        self.assertEqual(r.status_code, 200, body[:300])
        rule = VaultAccessRule.objects.create(organization=self.org, name='No CN', scope='organization',
                                              effect='deny', blocked_countries=['CN'])
        r, body = self.download(att, HTTP_X_VAULT_REASON='Restoring the switch config')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(FILE_BYTES, body)
        rule.delete()

    def test_no_reveal_permission_is_a_404(self):
        viewer_tmpl = RoleTemplate.objects.create(name='fin viewer', vault_view=True, files_view=True)
        viewer = User.objects.create_user('fin-viewer', password='x')
        Membership.objects.create(user=viewer, organization=self.org, role=Role.READONLY,
                                  role_template=viewer_tmpl)
        att = self.attach(self.entry())
        _login(self.c, viewer, self.org)
        r, body = self.download(att)
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(FILE_BYTES, body)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TagCountScopeTests(_Base):
    def test_tag_list_counts_no_other_users_personal_entries(self):
        from core.models import Tag
        admin = User.objects.create_superuser('fin-su', 'su@x.example.com', 'x')
        other = User.objects.create_user('fin-other', password='x')
        tag = Tag.objects.create(organization=self.org, name='Core', slug='core-fin151')
        shared = self.entry('Shared')
        theirs = self.entry('Theirs', is_personal=True, personal_owner=other)
        mine = self.entry('Mine', is_personal=True, personal_owner=admin)
        foreign = self.entry('Elsewhere', org=self.org2)
        for p in (shared, theirs, mine, foreign):
            p.tags.add(tag)
        _login(self.c, admin, self.org)
        r = self.c.get('/core/tags/')
        self.assertEqual(r.status_code, 200)
        row = next(t for t in r.context['tags'] if t.pk == tag.pk)
        self.assertEqual(row.password_count, 2)  # shared + own personal


# --- 151.15 --------------------------------------------------------------------------

class AiBoundaryFinTests(TestCase):
    def test_legacy_v2_ciphertext_is_recognised_by_structure(self):
        from vault.ai_boundary import VaultBoundaryViolation, check_outbound, looks_like_v2_ciphertext
        from vault.encryption_v2 import encrypt_password
        org = Organization.objects.create(name='Fin AI', slug='fin-151-ai')
        token = encrypt_password('synthetic-v2-151', org.pk)
        self.assertFalse(token.startswith(('enc2$', 'cs0r3$', 'gAAAAA')))
        self.assertTrue(looks_like_v2_ciphertext(f'context: {token} end'))
        with self.assertRaises(VaultBoundaryViolation):
            check_outbound({'note': f'pasted {token}'}, where='test')
        for clean in ('PSA-2026-000123 the switch is down', 'AgreementAgreementAgreementAgreementAgreement',
                      base64.b64encode(b'\x03' + os.urandom(40)).decode()):
            self.assertFalse(looks_like_v2_ciphertext(clean), clean)

    def test_integration_credentials_cannot_be_opened_inside_the_boundary(self):
        from integrations.models import PSAConnection
        from vault.ai_boundary import VaultBoundaryViolation, no_vault_decrypt
        org = Organization.objects.create(name='Fin AI2', slug='fin-151-ai2')
        conn = PSAConnection(organization=org, name='psa', provider_type='connectwise_manage',
                             base_url='https://psa.example.com')
        conn.set_credentials({'api_key': 'synthetic-integration-key-151'})
        conn.save()
        conn = PSAConnection.objects.get(pk=conn.pk)
        self.assertEqual(conn.get_credentials()['api_key'], 'synthetic-integration-key-151')
        with no_vault_decrypt('test_ai'):
            with self.assertRaises(VaultBoundaryViolation):
                conn.get_credentials()
        self.assertEqual(conn.get_credentials()['api_key'], 'synthetic-integration-key-151')
