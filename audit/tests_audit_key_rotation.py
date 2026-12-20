"""151.8: the audit-chain key rotation command (manage.py vault_keys
rotate-audit-key) and vault security events on the durable security audit path.

Real key files in a private temp directory, the real management command and
the real chain seal/verify. The only patch is the audit writer failing.
"""
import io
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import Client, TestCase, override_settings

from audit import chain
from audit.models import AuditLog
from audit.tests_vault_audit import _KeyFileMixin, _log
from vault import keystore as ks
from vault.tests_extension_gate import TEST_MIDDLEWARE


class AuditKeyRotationCommandTests(_KeyFileMixin, TestCase):
    def run_cmd(self, *args):
        out = io.StringIO()
        call_command('vault_keys', *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def test_dry_run_changes_nothing(self):
        self.make_key_file()
        before = self.keypath.read_bytes()
        out = self.run_cmd('rotate-audit-key')
        self.assertIn('Dry run', out)
        self.assertEqual(self.keypath.read_bytes(), before)

    def test_apply_adds_a_new_audit_key_and_the_whole_chain_still_verifies(self):
        f = self.make_key_file()
        _log(2)
        chain.seal()
        out = self.run_cmd('rotate-audit-key', '--apply')
        g = ks.load()
        self.assertEqual([a['kid'] for a in g.audit_keys], ['a1', 'a2'])
        self.assertEqual(g.audit_keys[0]['status'], 'decrypt_only')
        self.assertEqual(g.audit_keys[0]['key'], f.audit_keys[0]['key'])
        self.assertEqual(g.audit_keys[1]['status'], 'active')
        self.assertEqual([k['key'] for k in g.keys], [k['key'] for k in f.keys])  # root keys untouched
        self.assertEqual(chain.current_key()[0], 'root:a2')
        _log(2)
        chain.seal()
        kids = list(AuditLog.objects.order_by('chain_seq').values_list('chain_kid', flat=True))
        self.assertEqual(kids[:2], ['root:a1', 'root:a1'])
        self.assertEqual(kids[-1], 'root:a2')
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)
        row = AuditLog.objects.get(extra_data__event='vault_audit_key_rotate')
        self.assertEqual(row.extra_data['new_kid'], 'a2')
        self.assertFalse(ks.status()['kit_current'])
        import base64
        for a in g.audit_keys:
            self.assertNotIn(base64.b64encode(a['key']).decode(), out)
            self.assertNotIn(base64.b64encode(a['key']).decode(), str(row.extra_data))

    def test_refused_when_its_audit_row_cannot_be_written(self):
        self.make_key_file()
        before = self.keypath.read_bytes()
        with mock.patch('audit.guard._write', side_effect=RuntimeError('db down')):
            with self.assertRaises(CommandError):
                self.run_cmd('rotate-audit-key', '--apply')
        self.assertEqual(self.keypath.read_bytes(), before)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ClassificationSecurityAuditTests(TestCase):
    def test_policy_change_is_a_durable_security_event_with_vault_fields(self):
        from vault import classification as vc
        cache.clear()
        vc.clear_row_cache()
        admin = User.objects.create_superuser('fin-cls-su', 'su@x.example.com', 'pw-fin-151!')
        c = Client()
        c.force_login(admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        with mock.patch('vault.views_classification._fresh_auth', return_value=''):
            r = c.post('/vault/classifications/?edit=sensitive', {'classification': 'sensitive', 'f_api_allowed': 'false'})
        self.assertIn(r.status_code, (200, 302))
        row = AuditLog.objects.filter(action='update', object_type='vault_classification_policy').latest('id')
        self.assertEqual(row.extra_data['event'], 'vault_classification_policy_change')
        self.assertEqual(row.extra_data['event_class'], 'vault')
        self.assertEqual(row.extra_data['classification'], 'sensitive')

    def test_policy_change_refused_when_audit_cannot_be_written(self):
        from vault.models import VaultClassificationPolicy
        admin = User.objects.create_superuser('fin-cls-su2', 'su2@x.example.com', 'pw-fin-151!')
        c = Client()
        c.force_login(admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        with mock.patch('vault.views_classification._fresh_auth', return_value=''), \
                mock.patch('audit.guard._write', side_effect=RuntimeError('db down')):
            c.post('/vault/classifications/?edit=sensitive', {'classification': 'sensitive', 'f_api_allowed': 'false'})
        self.assertFalse(VaultClassificationPolicy.objects.filter(classification='sensitive').exists())
