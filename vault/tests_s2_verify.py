"""Security audit 2026-12-15, items 4, 5 and 7 (docs/vault_security/AUDIT_2026-12-15.md).

Gaps closed here, each with the test that proves it:

* item 4 — a key is retired only after what replaced it actually decrypts
  (``RetireDecryptabilityTests``); Personal-vault ciphertext cannot be moved
  between users or into a credential (``EnvelopeSubstitutionExtraTests``).
* item 5 — of N concurrent reveals that share one single-use approval exactly
  one discloses (``ConcurrentRevealTests``, threads on the file database); a
  single-use step-up stamp is spent with a unique INSERT, so concurrent
  requests of one session cannot both spend it (``StepUpClaimTests``,
  ``ConcurrentStepUpClaimTests``).
* item 7 — no secret when the audit row cannot be written on the portal and
  extension TOTP paths (``AuditFailureNoSecretTests``); no password, license
  key, secure note, TOTP seed or code in any audit row or log line after every
  reveal flow (``NoSecretsInAuditOrLogsTests``).
"""
import base64
import json
import logging
import re
import threading
import uuid
from datetime import timedelta
from importlib import import_module
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connections, transaction
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from api.models import APIKey
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from vault.crypto import EnvelopeIntegrityError, jobs, keys
from vault.disclosure import (ApprovalAlreadyUsedError, DisclosureAuditError, _claim_single_use_stamp,
                              disclose)
from vault.encryption_v2 import EncryptionError
from vault.models import Password, PersonalVault, VaultRevealRequest, WebExtensionAuthToken
from vault.models_envelope import VaultCustomerKey, VaultDataKey
from vault.models_keystore import VaultRootKeyRef
from vault.models_security import VaultStepUpClaim
from vault.permissions import RevealDenied
from vault.tests_envelope import PERSONAL, _RootKeyMixin
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.tests_rotation import _Base as _RotationBase

SECRET = 'S2-verify-password-6f1c'
NOTES_SECRET = 'S2-verify-secure-note-91aa'
LICENSE_SECRET = 'S2LIC-7731-ABCD-EF01'
SEED = 'JBSWY3DPEHPK3PXPJBSWY3DP'
PERSONAL_SECRET = 'S2-verify-personal-note-2c7e'


def _tamper(wrapped):
    blob = bytearray(base64.b64decode(wrapped))
    blob[-1] ^= 0x01
    return base64.b64encode(bytes(blob)).decode('ascii')


# ---------------------------------------------------------------------------
# item 4: envelope encryption
# ---------------------------------------------------------------------------

class EnvelopeSubstitutionExtraTests(_RootKeyMixin, TestCase):

    def test_personal_ciphertext_copied_to_another_user_fails(self):
        other = User.objects.create_user(f'env-o-{uuid.uuid4().hex[:8]}', password='x' * 20)
        mine = PersonalVault(user=self.user, title='mine')
        mine.set_content(PERSONAL)
        mine.save()
        theirs = PersonalVault(user=other, title='theirs')
        theirs.set_content('their own note')
        theirs.save()
        PersonalVault._base_manager.filter(pk=theirs.pk).update(encrypted_content=mine.encrypted_content)
        with self.assertRaises(EncryptionError):
            self.fresh(theirs).get_content()
        self.assertEqual(self.fresh(mine).get_content(), PERSONAL)

    def test_personal_ciphertext_copied_into_a_credential_fails(self):
        mine = PersonalVault(user=self.user, title='mine')
        mine.set_content(PERSONAL)
        mine.save()
        entry = self.new_entry()
        Password._base_manager.filter(pk=entry.pk).update(encrypted_password=mine.encrypted_content)
        with self.assertRaises(EncryptionError):
            self.fresh(entry).get_password()

    def test_whole_row_ciphertext_and_record_id_copied_to_another_customer_fails(self):
        """Copying the record id along with the ciphertext does not help: the
        customer is part of the AAD and of the record key's wrapping."""
        a = self.new_entry(title='A')
        c = self.new_entry(org=self.org2, title='C')
        Password._base_manager.filter(pk=c.pk).update(encrypted_password=a.encrypted_password)
        target = self.fresh(c)
        target.record_uuid = a.record_uuid  # as if the attacker also copied the record id
        keys.forget_record_keys(target)
        with self.assertRaises(EncryptionError):
            target.get_password()


class RetireDecryptabilityTests(_RotationBase, TestCase):
    """A key is retired only after the keys that replaced it open (no cache)."""

    def test_record_key_not_retired_when_the_new_one_does_not_open(self):
        e = self.new_entry()
        self.run_to_end(jobs.create_job('credential_dek', record_uuid=e.record_uuid, label='test'))
        old, new = VaultDataKey.objects.filter(record_uuid=e.record_uuid).order_by('version')
        VaultDataKey.objects.filter(pk=new.pk).update(wrapped_key=_tamper(new.wrapped_key))
        keys.clear_caches()
        with self.assertRaisesRegex(jobs.RotationError, 'do not open'):
            jobs.retire_data_key(old.pk, label='test')
        old.refresh_from_db()
        self.assertEqual(old.status, 'decrypt_only')

    def test_record_key_retired_when_every_field_opens(self):
        e = self.new_entry()
        self.run_to_end(jobs.create_job('credential_dek', record_uuid=e.record_uuid, label='test'))
        old = VaultDataKey.objects.filter(record_uuid=e.record_uuid).order_by('version').first()
        jobs.retire_data_key(old.pk, label='test')
        old.refresh_from_db()
        self.assertEqual(old.status, 'retired')
        self.assert_readable(e)

    def test_customer_key_not_retired_when_a_record_key_does_not_open(self):
        entries = self.entries(2)
        v1 = VaultCustomerKey.objects.get(organization=self.org)
        self.run_to_end(jobs.create_job('customer_kek', organization=self.org, label='test'))
        dk = VaultDataKey.objects.get(record_uuid=entries[0].record_uuid)
        VaultDataKey.objects.filter(pk=dk.pk).update(wrapped_key=_tamper(dk.wrapped_key))
        keys.clear_caches()
        with self.assertRaisesRegex(jobs.RotationError, 'do not open'):
            jobs.retire_customer_key(v1.pk, label='test')
        v1.refresh_from_db()
        self.assertNotEqual(v1.status, 'retired')

    def test_root_key_not_retired_when_a_customer_key_does_not_open(self):
        self.entries(1)
        self.rotate_root_file()
        self.run_to_end(jobs.create_job('root_rewrap', label='test'))
        ck = VaultCustomerKey.objects.get(organization=self.org)
        VaultCustomerKey.objects.filter(pk=ck.pk).update(wrapped_key=_tamper(ck.wrapped_key))
        keys.clear_caches()
        with self.assertRaisesRegex(jobs.RotationError, 'do not open'):
            jobs.retire_root_kid('r1', label='test')
        self.assertNotEqual(VaultRootKeyRef.objects.get(kid='r1').status, 'retired')


# ---------------------------------------------------------------------------
# item 5: atomic single-use consumption
# ---------------------------------------------------------------------------

def _session_store(key=None):
    return import_module(settings.SESSION_ENGINE).SessionStore(session_key=key)


class _SessionCopy(dict):
    """What one request of a session sees: its own copy of the session data,
    read before any concurrent request saved its changes."""
    session_key = 'concurrent-session'
    modified = False


def _stamped_request(user, single_use_id):
    from tech_access.protected import SESSION_DETAIL, SESSION_KEY, SESSION_VIA
    req = RequestFactory().post('/vault/1/reveal/')
    req.user = user
    req.session = _SessionCopy({
        SESSION_KEY: int(timezone.now().timestamp()), SESSION_VIA: 'password',
        SESSION_DETAIL: {'via': 'password', 'credential_pk': None, 'hardware_class': '',
                         'single_use_id': single_use_id},
    })
    return req


class StepUpClaimTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(f's2-su-{uuid.uuid4().hex[:8]}', password='x' * 20)

    def test_two_requests_of_one_session_spend_the_stamp_once(self):
        first, second = _stamped_request(self.user, 'a' * 32), _stamped_request(self.user, 'a' * 32)
        self.assertTrue(_claim_single_use_stamp(first))
        self.assertFalse(_claim_single_use_stamp(second))   # its session copy still has the id
        self.assertEqual(VaultStepUpClaim.objects.count(), 1)
        row = VaultStepUpClaim.objects.get()
        self.assertNotIn('a' * 32, row.stamp_hash)           # stored hashed

    def test_a_rolled_back_disclosure_keeps_the_stamp(self):
        req = _stamped_request(self.user, 'b' * 32)
        try:
            with transaction.atomic():
                self.assertTrue(_claim_single_use_stamp(req))
                raise RuntimeError('audit write failed')
        except RuntimeError:
            pass
        self.assertTrue(_claim_single_use_stamp(_stamped_request(self.user, 'b' * 32)))

    def test_no_stamp_no_claim(self):
        self.assertFalse(_claim_single_use_stamp(_stamped_request(self.user, '')))
        self.assertEqual(VaultStepUpClaim.objects.count(), 0)


class ConcurrentStepUpClaimTests(TransactionTestCase):
    """N threads (separate connections, file SQLite with the production
    IMMEDIATE transaction mode) each hold a copy of the same session stamp."""
    serialized_rollback = True
    N = 8

    def test_only_one_of_n_concurrent_claims_succeeds(self):
        user = User.objects.create_user(f's2-suc-{uuid.uuid4().hex[:8]}', password='x' * 20)
        barrier = threading.Barrier(self.N)
        results, errors = [None] * self.N, []

        def run(i):
            try:
                req = _stamped_request(user, 'c' * 32)
                barrier.wait()
                with transaction.atomic():
                    results[i] = _claim_single_use_stamp(req)
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=(i,)) for i in range(self.N)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(results.count(True), 1, results)
        self.assertEqual(VaultStepUpClaim.objects.count(), 1)


class ConcurrentRevealTests(TransactionTestCase):
    """N concurrent disclose() calls through the full central path (decide,
    approval claim, durable audit, read) for one single-use approval: exactly
    one returns the secret, one reveal is audited, the approval is spent."""
    serialized_rollback = True
    N = 8

    def test_only_one_of_n_concurrent_reveals_discloses(self):
        cache.clear()
        org = Organization.objects.create(name='S2 race', slug=f's2-race-{uuid.uuid4().hex[:6]}')
        user = User.objects.create_user(f's2-race-{uuid.uuid4().hex[:8]}', password='x' * 20)
        Membership.objects.create(user=user, organization=org, role=Role.OWNER, is_active=True)
        pw = Password.objects.create(organization=org, title='Race target', requires_reveal_approval=True)
        pw.set_password(SECRET)
        pw.save()
        approval = VaultRevealRequest.objects.create(
            password=pw, requester=user, organization=org, justification='synthetic concurrency test',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1))
        store = _session_store()
        store['2fa_prompted'] = True
        store.create()
        from vault.policy import AccessRequest
        barrier = threading.Barrier(self.N)
        results, errors = [None] * self.N, []

        def run(i):
            try:
                entry = Password.objects.get(pk=pw.pk)
                req = RequestFactory().post(f'/vault/{pw.pk}/reveal/')
                req.user = User.objects.get(pk=user.pk)
                req.session = _session_store(store.session_key)
                access = AccessRequest(user=req.user, request=req, channel='web', action='reveal_password',
                                       credential=entry)
                barrier.wait()
                try:
                    results[i] = disclose(req, entry, description='concurrent reveal', channel='web',
                                          reveal=entry.get_password, access=access)
                except (ApprovalAlreadyUsedError, RevealDenied) as refused:
                    results[i] = refused
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=(i,)) for i in range(self.N)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for r in results if r == SECRET), 1, results)
        self.assertTrue(all(r == SECRET or isinstance(r, (ApprovalAlreadyUsedError, RevealDenied))
                            for r in results), results)
        approval.refresh_from_db()
        self.assertIsNotNone(approval.revealed_at)
        self.assertEqual(AuditLog.objects.filter(object_type='password', object_id=pw.pk, action='reveal',
                                                 success=True).count(), 1)


# ---------------------------------------------------------------------------
# item 7: audit before disclosure, no secrets in audit rows or logs
# ---------------------------------------------------------------------------

def _login(user, org):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.id
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AuditFailureNoSecretTests(TestCase):

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='S2 audit', slug=f's2-aud-{uuid.uuid4().hex[:6]}')
        self.user = User.objects.create_user(f's2-aud-{uuid.uuid4().hex[:8]}', password='x' * 20)
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.pw = Password.objects.create(organization=self.org, title='Audit target', password_type='otp',
                                          client_visible=True, client_access_mode='all_org')
        self.pw.set_password(SECRET)
        self.pw.set_otp_secret(SEED)
        self.pw.save()

    def test_extension_totp_refused_without_its_audit_row(self):
        token, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        reader = patch.object(Password, 'generate_otp', autospec=True, side_effect=AssertionError('decrypted'))
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')), reader as r:
            resp = Client().get(f'/vault/api/extension/{self.pw.pk}/totp/', HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(r.called)
        self.assertNotIn(b'"code"', resp.content)

    def test_portal_reveal_refused_without_its_audit_row(self):
        from psa.models import ClientPSASettings
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        ClientPSASettings.objects.create(organization=self.org, portal_enabled=True)
        portal_user = User.objects.create_user(f's2-portal-{uuid.uuid4().hex[:8]}', password='x' * 20)
        Membership.objects.create(user=portal_user, organization=self.org, role=Role.READONLY, is_active=True)
        c = _login(portal_user, self.org)
        self.assertEqual(c.post(f'/portal/vault/{self.pw.pk}/reveal/').json().get('password'), SECRET)
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            resp = c.post(f'/portal/vault/{self.pw.pk}/reveal/')
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn(SECRET.encode(), resp.content)


class _CaptureAll(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        try:
            self.lines.append(record.getMessage())
        except Exception:  # noqa: BLE001
            self.lines.append(str(record.msg))
        if record.exc_info:
            self.lines.append(logging.Formatter().formatException(record.exc_info))


_ISO_TS = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:?\d{2}|Z)?')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class NoSecretsInAuditOrLogsTests(TestCase):
    """Every reveal flow, then a scan of every audit row (all chain-covered
    fields) and every log line emitted meanwhile."""

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='S2 scan', slug=f's2-scan-{uuid.uuid4().hex[:6]}')
        self.user = User.objects.create_user(f's2-scan-{uuid.uuid4().hex[:8]}', password='x' * 20)
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.otp = Password.objects.create(organization=self.org, title='Scan OTP', password_type='otp')
        self.otp.set_password(SECRET)
        self.otp.set_secure_notes(NOTES_SECRET)
        self.otp.set_otp_secret(SEED)
        self.otp.save()
        self.lic = Password.objects.create(organization=self.org, title='Scan licence',
                                           password_type='software_license')
        self.lic.set_password(SECRET + '-lic')
        self.lic.license_key = LICENSE_SECRET
        self.lic.save()
        self.personal = PersonalVault(user=self.user, title='Scan personal')
        self.personal.set_content(PERSONAL_SECRET)
        self.personal.save()
        self.handler = _CaptureAll()
        root = logging.getLogger()
        self._level = root.level
        root.addHandler(self.handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, self.handler)
        self.addCleanup(root.setLevel, self._level)

    def _codes(self, resp):
        return set(re.findall(r'(?<!\d)\d{6,8}(?!\d)', resp.content.decode(errors='ignore')))

    def test_reveal_flows_leave_no_secret_in_audit_rows_or_logs(self):
        web = _login(self.user, self.org)
        codes, seen = set(), []
        for url in (f'/vault/{self.otp.pk}/reveal/', f'/vault/{self.otp.pk}/reveal/?field=secure_notes',
                    f'/vault/{self.lic.pk}/reveal/?field=license_key'):
            r = web.post(url)
            self.assertEqual(r.status_code, 200, url)
            seen.append(r.content)
        r = web.get(f'/vault/{self.otp.pk}/otp/')
        self.assertEqual(r.status_code, 200)
        codes |= self._codes(r)
        r = web.get(f'/vault/{self.otp.pk}/qrcode/')
        self.assertEqual(r.status_code, 200)
        r = web.get(f'/vault/personal/{self.personal.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertIn(PERSONAL_SECRET.encode(), r.content)
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='s2', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assertEqual(api.post(f'/api/passwords/{self.otp.pk}/reveal/').status_code, 200)
        r = api.get(f'/api/passwords/{self.otp.pk}/?reveal=true')
        self.assertEqual(r.status_code, 200)
        codes |= self._codes(r)
        self.assertEqual(api.get(f'/api/passwords/{self.lic.pk}/?reveal=true').status_code, 200)
        r = api.get(f'/api/passwords/{self.otp.pk}/otp/')
        self.assertEqual(r.status_code, 200)
        codes |= self._codes(r)
        token, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        ext = Client(HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(ext.post(f'/vault/api/extension/{self.otp.pk}/reveal/').status_code, 200)
        r = ext.get(f'/vault/api/extension/{self.otp.pk}/totp/')
        self.assertEqual(r.status_code, 200)
        codes |= self._codes(r)
        self.assertTrue(codes, 'no one-time code was generated')
        # The flows really disclosed: each secret reached a response.
        self.assertIn(SECRET.encode(), seen[0])

        rows = AuditLog.objects.all()
        self.assertGreaterEqual(rows.filter(object_type='password').count(), 8)
        from audit.chain import _row_dict
        audit_text = '\n'.join(json.dumps(_row_dict(row), default=str) for row in rows)
        log_text = '\n'.join(self.handler.lines)
        secrets = (SECRET, NOTES_SECRET, LICENSE_SECRET, SEED, SEED.lower(), 'otpauth://', PERSONAL_SECRET)
        for where, text in (('audit rows', audit_text), ('logs', log_text)):
            for s in secrets:
                self.assertNotIn(s, text, f'{s!r} found in {where}')
            stripped = _ISO_TS.sub('', text)
            for code in codes:
                self.assertIsNone(re.search(rf'(?<![\d.]){code}(?!\d)', stripped),
                                  f'one-time code found in {where}')
