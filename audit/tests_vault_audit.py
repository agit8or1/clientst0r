"""Roadmap 151.8 (WP-11): audit chain key from the vault root key file, the
vault audit fields, the integrity page, warnings and retention.

Real database, real key files in a private temp directory (real modes,
O_EXCL), the real views through the Django test client. The only patch is
the audit writer failing (audit.guard._write), to prove a key change is
refused when it cannot be recorded.
"""
import json
import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import DatabaseError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from audit import chain, health, retention
from audit.models import AuditChainState, AuditLog, AuditRetentionPolicy
from audit.vault_fields import vault_audit_fields
from core.models import Organization
from vault import keystore as ks
from vault.models import Password
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'Synthetic-Secret-151-8-qZ7!'
FIELDS = ('event_class', 'channel', 'action', 'record_uuid', 'classification', 'auth_method', 'device_id',
          'ticket_id', 'reason', 'result', 'correlation_id', 'policy_generation', 'approval_id')


def _log(n=1, **kw):
    return [AuditLog.objects.create(action='update', username='u', description=f'entry {i}', **kw)
            for i in range(n)]


class _KeyFileMixin:
    """VAULT_ROOT_KEY_FILE in a private temp directory, created on demand."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-wp11-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.keypath = self.tmp / 'vault' / 'root.key'
        o = override_settings(VAULT_ROOT_KEY_FILE=str(self.keypath), VAULT_ROOT_KEY_CONTAINER=False)
        o.enable()
        self.addCleanup(o.disable)
        ks.clear_cache()
        self.addCleanup(ks.clear_cache)

    def make_key_file(self, audit_keys=None):
        f = ks.new_key_file()
        if audit_keys is not None:
            f.audit_keys = audit_keys
        ks.write_new_file(self.keypath, f)
        return f

    def replace_key_file(self, f):
        ks.replace_file(self.keypath, f)
        ks.clear_cache()


class ChainKeySwitchTests(_KeyFileMixin, TestCase):
    def test_legacy_rows_then_root_key_rows_verify_together(self):
        _log(3)
        chain.seal()
        legacy_kid = chain._legacy_key()[0]
        self.assertEqual(set(AuditLog.objects.values_list('chain_kid', flat=True)), {legacy_kid})
        self.make_key_file()
        _log(2)
        self.assertEqual(chain.seal(), 2)
        kids = list(AuditLog.objects.order_by('chain_seq').values_list('chain_kid', flat=True))
        self.assertEqual(kids, [legacy_kid] * 3 + ['root:a1'] * 2)
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)
        state = AuditChainState.get()
        self.assertTrue(state.root_key_required)
        self.assertEqual(state.verify_summary['kids'], {legacy_kid: 3, 'root:a1': 2})
        self.assertIsNone(state.first_broken_seq)

    def test_root_key_differs_from_every_encryption_key_and_install_key(self):
        f = self.make_key_file()
        kid, key = chain.current_key()
        self.assertEqual(kid, 'root:a1')
        self.assertNotIn(key, [k['key'] for k in f.keys] + [a['key'] for a in f.audit_keys])
        self.assertNotEqual(key, chain._legacy_key()[1])

    def test_rotated_audit_key_keeps_old_entries_verifiable(self):
        f = self.make_key_file()
        _log(2)
        chain.seal()
        f.audit_keys = [dict(f.audit_keys[0], status='decrypt_only'),
                        {'kid': 'a2', 'key': os.urandom(32), 'created': '', 'status': 'active'}]
        self.replace_key_file(f)
        _log(2)
        chain.seal()
        self.assertEqual(list(AuditLog.objects.order_by('chain_seq').values_list('chain_kid', flat=True)),
                         ['root:a1', 'root:a1', 'root:a2', 'root:a2'])
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)

    def test_missing_key_file_after_use_fails_closed(self):
        self.make_key_file()
        _log(1)
        chain.seal()
        os.unlink(self.keypath)
        ks.clear_cache()
        _log(1)
        with self.assertRaises(chain.AuditKeyUnavailable):
            chain.seal()
        # Nothing was sealed with the weaker install key.
        self.assertEqual(AuditLog.objects.filter(chain_seq__isnull=True).count(), 1)
        ok, problems = chain.verify()
        self.assertFalse(ok)
        self.assertIn('cannot be loaded', problems[0])
        ids = [w['id'] for w in chain.system_warnings()]
        self.assertIn('audit_chain_key_unavailable', ids)
        # The scheduler entry keeps running (copy and verification) without sealing.
        sealed, _ = chain.tick()
        self.assertEqual(sealed, 0)

    def test_unusable_key_file_fails_closed(self):
        self.make_key_file()
        os.chmod(self.keypath, 0o644)
        ks.clear_cache()
        _log(1)
        with self.assertRaises(chain.AuditKeyUnavailable):
            chain.seal()
        self.assertFalse(AuditLog.objects.filter(chain_seq__isnull=False).exists())

    def test_no_key_file_keeps_the_install_key(self):
        _log(2)
        chain.seal()
        self.assertFalse(AuditChainState.get().root_key_required)
        self.assertTrue(chain.verify()[0])
        self.assertEqual(chain.system_warnings(), [])


class TamperDetectionTests(_KeyFileMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.make_key_file()

    def test_changed_description_reports_its_sequence(self):
        rows = _log(5)
        chain.seal()
        seq = AuditLog.objects.get(pk=rows[2].pk).chain_seq
        AuditLog.objects.filter(pk=rows[2].pk).update(description='rewritten')
        ok, problems = chain.verify()
        self.assertFalse(ok)
        self.assertEqual(AuditChainState.get().first_broken_seq, seq)

    def test_deleted_row_reports_its_sequence(self):
        rows = _log(5)
        chain.seal()
        seq = AuditLog.objects.get(pk=rows[1].pk).chain_seq
        AuditLog.objects.filter(pk=rows[1].pk).delete()
        ok, problems = chain.verify()
        self.assertFalse(ok)
        self.assertEqual(AuditChainState.get().first_broken_seq, seq)

    def test_inserted_row_is_detected(self):
        rows = _log(4)
        gap = rows[1].pk
        AuditLog.objects.filter(pk=gap).delete()     # before sealing: a free id among sealed history
        chain.seal()
        AuditLog.objects.create(id=gap, action='update', username='intruder', description='slipped in')
        ok, problems = chain.verify()
        self.assertFalse(ok)
        self.assertTrue(any('added after the fact' in p for p in problems), problems)
        after = AuditLog.objects.get(pk=rows[2].pk).chain_seq
        self.assertEqual(AuditChainState.get().first_broken_seq, after)

    def test_failed_verification_raises_a_system_warning(self):
        rows = _log(3)
        chain.seal()
        AuditLog.objects.filter(pk=rows[0].pk).update(description='x')
        chain.verify()
        from core.system_warnings import collect_system_warnings
        ws = [w for w in collect_system_warnings(min_severity='info') if w['category'] == 'audit_chain']
        self.assertTrue(any(w['id'].startswith('audit_chain_broken') for w in ws), ws)
        self.assertTrue(any(w['action_url'] == '/audit/integrity/' for w in ws), ws)

    def test_stale_verification_is_a_warning(self):
        _log(2)
        chain.seal()
        chain.verify()
        AuditChainState.objects.filter(pk=1).update(verified_at=timezone.now() - timedelta(days=3))
        self.assertIn('audit_chain_unverified', ' '.join(w['id'] for w in chain.system_warnings()))


class RetentionTests(TestCase):
    def setUp(self):
        # A failure count left in this process by an earlier test would make
        # the next AuditLog.save write a failure summary row (timestamp now)
        # between the aged rows and stop the clean-up early.
        health.reset_for_tests()
        self.addCleanup(health.reset_for_tests)
        self.tmp = tempfile.mkdtemp(prefix='cs0r-wp11-archive-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch('audit.chain.archive_dir', return_value=Path(self.tmp))
        p.start()
        self.addCleanup(p.stop)

    def _aged(self, days, **kw):
        row = _log(1, **kw)[0]
        AuditLog.objects.filter(pk=row.pk).update(timestamp=timezone.now() - timedelta(days=days))
        return row

    def test_vault_entries_stop_the_clean_up_and_the_chain_still_verifies(self):
        self._aged(500)
        vault_row = self._aged(450, object_type='password', object_id=1)
        self._aged(400)
        chain.seal()
        deleted, _ = chain.prune_before(timezone.now() - timedelta(days=365))
        self.assertEqual(deleted, 1)                     # only the entry before the vault entry
        self.assertTrue(AuditLog.objects.filter(pk=vault_row.pk).exists())
        self.assertTrue(chain.verify()[0])

    def test_shorter_vault_policy_lets_the_clean_up_continue(self):
        self._aged(500)
        self._aged(450, extra_data={'event_class': 'vault'})
        self._aged(400)
        chain.seal()
        AuditRetentionPolicy.objects.create(action_class=retention.VAULT, keep_days=300)
        deleted, _ = chain.prune_before(timezone.now() - timedelta(days=365))
        self.assertEqual(deleted, 3)
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)

    def test_policy_never_goes_below_the_floor(self):
        AuditRetentionPolicy.objects.create(action_class=retention.OTHER, keep_days=1)
        self.assertEqual(retention.keep_days()[retention.OTHER], retention.MIN_DAYS)

    def test_defaults(self):
        self.assertEqual(retention.keep_days(), {'vault': 7 * 365, 'other': 30})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VaultAuditFieldTests(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Fields Co', slug='fields-151-8')
        self.user = User.objects.create_user('fields-owner', 'f@example.test', 'pw-151-8-owner!')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.password = Password.objects.create(organization=self.org, title='Firewall admin')
        self.password.set_password(SECRET)
        self.password.save()

    def _client(self):
        c = Client()
        c.force_login(self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def _assert_no_secret_anywhere(self):
        for row in AuditLog.objects.all():
            blob = json.dumps([row.description, row.object_repr, row.path, row.user_agent, row.extra_data],
                              default=str)
            self.assertNotIn(SECRET, blob)

    def test_web_reveal_row_has_the_fields_and_no_secret(self):
        r = self._client().post(f'/vault/{self.password.pk}/reveal/', HTTP_X_REQUEST_ID='req-151-8-web')
        self.assertEqual(r.status_code, 200)
        row = AuditLog.objects.filter(object_type='password', object_id=self.password.pk,
                                      extra_data__operation='credential_disclosure').latest('pk')
        for f in FIELDS:
            self.assertIn(f, row.extra_data, f)
        d = row.extra_data
        self.assertEqual(d['event_class'], 'vault')
        self.assertEqual(d['channel'], 'web')
        self.assertEqual(d['result'], 'allowed')
        self.assertEqual(d['classification'], 'standard')
        self.password.refresh_from_db()
        # 151.6 gives every vault record a UUID; the audit field carries it (placeholder <model>:<pk> before).
        self.assertEqual(d['record_uuid'], str(self.password.record_uuid))
        self.assertEqual(d['auth_method'], 'session')
        self.assertTrue(d['correlation_id'])
        self._assert_no_secret_anywhere()

    def test_api_reveal_row_records_the_api_key_method(self):
        from api.models import APIKey
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        r = Client(HTTP_AUTHORIZATION=f'Bearer {raw}').post(f'/api/passwords/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200, r.content)
        row = AuditLog.objects.filter(object_type='password', object_id=self.password.pk,
                                      extra_data__operation='credential_disclosure').latest('pk')
        self.assertEqual(row.extra_data['channel'], 'api')
        self.assertEqual(row.extra_data['auth_method'], 'api_key')
        self.assertTrue(row.extra_data['device_id'])
        self._assert_no_secret_anywhere()

    def test_reason_is_truncated_and_redacted(self):
        from vault.policy import AccessRequest
        access = AccessRequest(user=self.user, request=None, channel='system', action='reveal',
                               credential=self.password, reason='because ' + 'x' * 400 + ' Bearer abcdefghij1234567890XYZ')
        d = vault_audit_fields(None, None, action='reveal', access=access)
        self.assertLessEqual(len(d['reason']), 200)
        self.assertEqual(d['auth_method'], 'system')
        d2 = vault_audit_fields(None, self.password, action='reveal', channel='system',
                                reason='token Bearer abcdefghij1234567890XYZ')
        self.assertNotIn('abcdefghij1234567890XYZ', d2['reason'])

    def test_denial_row_has_the_fields_without_reason(self):
        from vault.policy import AccessRequest, Decision, audit_denial
        access = AccessRequest(user=self.user, request=None, channel='api', action='reveal',
                               credential=self.password, reason='my reason')
        row = audit_denial(access, Decision(outcome='deny', code='permission_denied', status=403))
        self.assertIsNotNone(row)
        self.assertEqual(row.extra_data['result'], 'denied')
        self.assertEqual(row.extra_data['event_class'], 'vault')
        self.assertNotIn('reason', row.extra_data)


class DurableKeyChangeTests(_KeyFileMixin, TestCase):
    def test_key_init_is_refused_when_the_audit_write_fails(self):
        with mock.patch('audit.guard._write', side_effect=DatabaseError('disk I/O error')):
            with self.assertRaises(CommandError):
                call_command('vault_keys', 'init', stdout=open(os.devnull, 'w'))
        self.assertFalse(self.keypath.exists())

    def test_key_init_is_recorded_without_key_material(self):
        call_command('vault_keys', 'init', stdout=open(os.devnull, 'w'))
        f = ks.load()
        row = AuditLog.objects.get(extra_data__operation='vault_root_key_init')
        blob = json.dumps(row.extra_data)
        import base64
        for e in list(f.keys) + list(f.audit_keys):
            self.assertNotIn(base64.b64encode(e['key']).decode(), blob)
            self.assertNotIn(e['key'].hex(), blob)
        self.assertEqual(row.extra_data['event_class'], 'vault')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IntegrityPageTests(TestCase):
    URL = '/audit/integrity/'

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('integ-admin', 'a@example.test', 'pw-integ-admin-151!')
        self.other_admin = User.objects.create_superuser('integ-admin2', 'b@example.test', 'pw-integ-admin2-151!')
        self.org = Organization.objects.create(name='Integrity Co', slug='integrity-151-8')
        self.member = User.objects.create_user('integ-member', 'm@example.test', 'pw-integ-member-151!')
        Membership.objects.create(user=self.member, organization=self.org, role=Role.OWNER, is_active=True)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def test_anonymous_is_sent_to_sign_in(self):
        r = Client().get(self.URL)
        self.assertEqual(r.status_code, 302)

    def test_customer_owner_without_the_permission_is_refused(self):
        self.assertEqual(self._client(self.member).get(self.URL).status_code, 403)
        r = self._client(self.member).post(self.URL, {'action': 'verify'})
        self.assertEqual(r.status_code, 403)

    def test_admin_sees_the_state_and_verifies(self):
        _log(3)
        chain.seal()
        c = self._client(self.admin)
        r = c.get(self.URL)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Not verified yet')
        self.assertContains(r, 'install key (APP_MASTER_KEY)')
        r = c.post(self.URL, {'action': 'verify'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(AuditChainState.get().verify_ok)
        r = c.get(self.URL)
        self.assertContains(r, 'Verifies')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='audit_chain_verify').exists())

    def test_broken_chain_shows_the_first_broken_entry(self):
        rows = _log(3)
        chain.seal()
        seq = AuditLog.objects.get(pk=rows[1].pk).chain_seq
        AuditLog.objects.filter(pk=rows[1].pk).update(description='changed')
        chain.verify()
        r = self._client(self.admin).get(self.URL)
        self.assertContains(r, 'Does not verify')
        self.assertContains(r, f'First broken entry: #{seq}')

    def test_lengthening_retention_is_saved_and_audited(self):
        r = self._client(self.admin).post(self.URL, {'action': 'retention', 'days_vault': 4000,
                                                     'days_other': 30})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(AuditRetentionPolicy.objects.get(action_class='vault').keep_days, 4000)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='audit_retention_change').exists())

    def test_shortening_retention_needs_identity_confirmation(self):
        c = self._client(self.admin)
        c.post(self.URL, {'action': 'retention', 'days_vault': 100, 'days_other': 30})
        self.assertFalse(AuditRetentionPolicy.objects.exists())
        with mock.patch('django.core.mail.send_mail') as mail:
            c.post(self.URL, {'action': 'retention', 'days_vault': 100, 'days_other': 30,
                              'password': 'pw-integ-admin-151!'})
        self.assertEqual(AuditRetentionPolicy.objects.get(action_class='vault').keep_days, 100)
        self.assertTrue(mail.called)

    def test_out_of_range_retention_is_refused(self):
        self._client(self.admin).post(self.URL, {'action': 'retention', 'days_vault': 5, 'days_other': 30})
        self.assertFalse(AuditRetentionPolicy.objects.exists())

    def test_retention_change_is_refused_when_it_cannot_be_audited(self):
        with mock.patch('audit.guard._write', side_effect=DatabaseError('disk I/O error')):
            self._client(self.admin).post(self.URL, {'action': 'retention', 'days_vault': 4000,
                                                     'days_other': 30})
        self.assertFalse(AuditRetentionPolicy.objects.exists())

    def test_page_never_shows_key_material(self):
        tmp = Path(tempfile.mkdtemp(prefix='cs0r-wp11-page-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / 'vault' / 'root.key'
        with override_settings(VAULT_ROOT_KEY_FILE=str(path), VAULT_ROOT_KEY_CONTAINER=False):
            ks.clear_cache()
            f = ks.new_key_file()
            ks.write_new_file(path, f)
            _log(1)
            chain.seal()
            chain.verify()
            r = self._client(self.admin).get(self.URL)
            ks.clear_cache()
        self.assertContains(r, 'vault root key file, audit key a1')
        import base64
        for e in list(f.keys) + list(f.audit_keys):
            self.assertNotContains(r, base64.b64encode(e['key']).decode())
            self.assertNotContains(r, e['key'].hex())
