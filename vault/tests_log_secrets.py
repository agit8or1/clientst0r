"""No authenticator seed or password material reaches the vault log, and what
old versions logged can be removed (roadmap 117.169)."""
import gzip
import io
import json
import logging
import os
import stat
import tempfile
from pathlib import Path
from unittest.mock import patch

import requests
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import Organization
from vault.bitwarden_import import BitwardenImporter
from vault.log_scrub import scrub_file
from vault.models import Password

SEED = 'JBSWY3DPEHPK3PXP'
URI = f'otpauth://totp/Corp:user@example.com?secret={SEED}&issuer=Corp'
OLD_LOG = (
    'DEBUG 2026-02-20 10:00:00,000 models Password 7: TOTP secret is otpauth:// URI, parsing...\n'
    f'DEBUG 2026-02-20 10:00:00,001 models Password 7: Full URI: {URI}...\n'
    'DEBUG 2026-02-20 10:00:00,002 models Password 9: Secret length=16, starts_with=JBSW..., ends_with=...3PXP\n'
    "ERROR 2026-02-20 10:00:00,003 models Password 11: Secret contains invalid base32 characters: {'1', '8'}\n"
    'INFO 2026-02-20 10:00:00,004 models Password 12: unrelated line\n'
)


class VaultLogContentTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Log Co', slug='log-co')
        self.entry = Password(organization=self.org, title='Corp', username='user', password_type='otp')
        self.entry.set_password('entry-password')
        self.entry.save()

    def _codes_logged(self, stored=None, seed=None):
        """Generate a code; return it with everything the vault logger got."""
        if stored is not None:
            Password.objects.filter(pk=self.entry.pk).update(otp_secret=stored)
        else:
            self.entry.set_otp_secret(seed)
            self.entry.save()
        entry = Password.objects.get(pk=self.entry.pk)
        with self.assertLogs('vault', level='DEBUG') as logs:
            logging.getLogger('vault').debug('marker')
            result = entry.generate_otp()
        return result, '\n'.join(logs.output + [str(r.exc_text or '') for r in logs.records])

    def assertNoSeed(self, output, seed=SEED):
        self.assertNotIn(seed, output)
        self.assertNotIn(seed[:4], output)
        self.assertNotIn(seed[-4:], output)
        self.assertNotIn('user@example.com', output)

    def test_unencrypted_bitwarden_uri_is_not_logged(self):
        result, output = self._codes_logged(stored=URI)
        self.assertEqual(len(result['code']), 6)
        self.assertNoSeed(output)
        self.assertNotIn(result['code'], output)
        # The entry keeps the URI form after it is encrypted: same path again.
        result, output = self._codes_logged(stored=Password.objects.get(pk=self.entry.pk).otp_secret)
        self.assertEqual(len(result['code']), 6)
        self.assertNoSeed(output)

    def test_plain_seed_is_not_logged(self):
        result, output = self._codes_logged(seed=SEED)
        self.assertNoSeed(output)
        self.assertNotIn(result['code'], output)

    def test_malformed_seed_is_not_logged(self):
        result, output = self._codes_logged(seed='189!WXYZ$$$$')
        self.assertTrue(result['error'])
        for part in ('189', 'WXYZ', '$', '!'):
            self.assertNotIn(part, output)

    def test_failed_import_does_not_log_the_value(self):
        importer = BitwardenImporter(self.org, User.objects.create_user('log-importer'))
        item = {'type': 1, 'name': 'Broken', 'login': {'username': 'u', 'password': 'pw-in-file', 'totp': URI}}
        with patch.object(Password, 'set_otp_secret', side_effect=ValueError(f'bad value {URI}')), \
                self.assertLogs('vault', level='DEBUG') as logs:
            importer.import_from_json({'items': [item]})
        output = '\n'.join(logs.output)
        self.assertIn('ValueError', output)
        self.assertNoSeed(output)

    def test_breach_lookup_failure_does_not_log_the_hash_prefix(self):
        import hashlib

        from vault.breach_checker import PasswordBreachChecker
        prefix = hashlib.sha1(b'entry-password', usedforsecurity=False).hexdigest().upper()[:5]
        error = requests.ConnectionError(f'Max retries exceeded with url: /range/{prefix}')
        with patch('vault.breach_checker.requests.get', side_effect=error), \
                self.assertLogs('vault', level='DEBUG') as logs:
            self.assertEqual(PasswordBreachChecker().check_password('entry-password'), (False, 0))
        self.assertNotIn(prefix, '\n'.join(logs.output))


class ScrubLogsTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / 'vault.log'
        self.log.write_text(OLD_LOG)
        self.rotated = self.dir / 'vault.log.2.gz'
        with gzip.open(self.rotated, 'wt') as fh:
            fh.write(OLD_LOG)

    def _run(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with override_settings(LOG_DIR=self.dir):
            call_command('vault_scrub_logs', *args, stdout=out, stderr=err)
        text = out.getvalue() + err.getvalue()
        self.assertNotIn(SEED, text)
        self.assertNotIn('user@example.com', text)
        return text

    def test_dry_run_counts_and_changes_nothing(self):
        before = self.log.read_bytes(), self.rotated.read_bytes()
        out = self._run()
        self.assertIn('lines with a logged seed: 6', out)
        self.assertIn('whole seed was logged (replace the seed at its source): 7\n', out)
        self.assertIn('some characters of the seed logged: 9, 11\n', out)
        self.assertEqual(before, (self.log.read_bytes(), self.rotated.read_bytes()))

    def test_apply_overwrites_plain_and_compressed_logs(self):
        from audit.models import AuditLog
        writer = open(self.log, 'a')  # noqa: SIM115 - a running process that has the log open
        self.addCleanup(writer.close)
        size, inode = self.log.stat().st_size, self.log.stat().st_ino
        self.assertIn('Logged seeds overwritten.', self._run('--apply'))
        self.assertEqual((size, inode), (self.log.stat().st_size, self.log.stat().st_ino))
        writer.write('INFO later line\n')
        writer.flush()
        with gzip.open(self.rotated, 'rt') as fh:
            rotated = fh.read()
        for text in (self.log.read_text(), rotated):
            for part in (SEED, 'JBSW', '3PXP', 'user@example.com', "'8'"):
                self.assertNotIn(part, text)
            self.assertIn('Password 12: unrelated line', text)
            self.assertEqual(len(text.splitlines()), 5 + text.count('later line'))
        self.assertTrue(self.log.read_text().endswith('INFO later line\n'))
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith('.')], [])
        self.assertTrue(AuditLog.objects.filter(object_type='vault_log').exists())
        self.assertIn('lines with a logged seed: 0', self._run())

    def test_unreadable_file_is_reported_not_passed(self):
        (self.dir / 'broken.log.gz').write_bytes(b'not gzip')
        with self.assertRaises(CommandError):
            self._run()

    def test_links_are_not_followed(self):
        with tempfile.TemporaryDirectory() as other:
            target = Path(other) / 'x.txt'
            target.write_text(OLD_LOG)
            (self.dir / 'link.log').symlink_to(target)
            self._run('--apply')
            self.assertEqual(target.read_text(), OLD_LOG)

    def test_current_log_messages_are_left_alone(self):
        self.log.write_text('WARNING models Password 7: TOTP secret is stored as plaintext otpauth:// URI, '
                            're-encrypting...\n')
        self.assertEqual(scrub_file(self.log).lines, 0)


class PrivateLogFileTests(SimpleTestCase):
    def _mode_after_open(self, existing=None):
        from config.log_handlers import PrivateFileHandler
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'vault.log'
            if existing is not None:
                path.write_text('kept\n')
                path.chmod(existing)
            old = os.umask(0)
            try:
                handler = PrivateFileHandler(str(path))
            finally:
                os.umask(old)
            handler.emit(logging.makeLogRecord({'msg': 'line'}))
            handler.close()
            text = path.read_text()
            self.assertEqual(text, ('kept\n' if existing is not None else '') + 'line\n')
            return stat.S_IMODE(path.stat().st_mode)

    def test_new_and_existing_files_are_not_readable_by_others(self):
        self.assertEqual(self._mode_after_open(), 0o640)
        self.assertEqual(self._mode_after_open(0o644), 0o640)
        self.assertEqual(self._mode_after_open(0o664), 0o640)
        self.assertEqual(self._mode_after_open(0o600), 0o600)

    def test_the_vault_log_uses_it(self):
        from core.tests.test_web_followup_117 import ROOT
        source = (ROOT / 'config' / 'settings.py').read_text()
        block = source.split("'vault_file': {", 1)[1].split('}', 1)[0]
        self.assertIn('config.log_handlers.PrivateFileHandler', block)
        self.assertNotIn(json.dumps('logging.FileHandler'), block)
