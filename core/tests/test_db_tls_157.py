"""TLS for the database connection (157.14). scripts/dev/check_db_tls.sh runs the same options against real servers."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from config.db_tls import DatabaseTlsError, ca_file, driver_options, option_file_lines
from core.settings_views import system
from core.upgrade import rehearsal, snapshot

PEM = '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n'


class CaMixin:
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ca = self.folder / 'ca.pem'
        self.ca.write_text(PEM)

    def env(self, **changes):
        return {'DB_TLS': 'verify', 'DB_HOST': 'db.example.com', 'DB_TLS_CA': str(self.ca), **changes}


class SettingTests(CaMixin, SimpleTestCase):
    def test_off_changes_nothing(self):
        for value in ('', 'off', ' OFF '):
            self.assertIsNone(ca_file(self.env(DB_TLS=value, DB_TLS_CA='/missing')))
        self.assertEqual(driver_options(None), {})
        self.assertEqual(option_file_lines(None, True), [])

    def test_verify_checks_certificate_and_name(self):
        ca = ca_file(self.env())
        self.assertEqual(driver_options(ca), {'ssl_mode': 'VERIFY_IDENTITY', 'ssl': {'ca': str(self.ca)}})

    def test_values_that_cannot_be_used_are_an_error_never_a_plain_connection(self):
        empty = self.folder / 'empty.pem'
        empty.write_text('no certificate')
        for changes in ({'DB_TLS': 'true'}, {'DB_TLS': 'required'}, {'DB_TLS_CA': ''}, {'DB_TLS_CA': 'ca.pem'},
                        {'DB_TLS_CA': '/missing/ca.pem'}, {'DB_TLS_CA': str(empty)}, {'DB_TLS_CA': '/a"\nb'},
                        {'DB_HOST': 'localhost'}, {'DB_HOST': ''}, {'DB_HOST': '/run/mysqld.sock'}):
            with self.subTest(changes=changes), self.assertRaises(DatabaseTlsError):
                ca_file(self.env(**changes))

    def test_settings_hand_the_options_to_the_driver(self):
        def options(**changes):
            env = {**os.environ, 'DB_ENGINE': 'mysql', **self.env(**changes)}
            code = 'from config import settings; print(settings.DATABASES["default"]["OPTIONS"].get("ssl_mode"))'
            return subprocess.run([sys.executable, '-c', code], cwd=settings.BASE_DIR, env=env, capture_output=True,
                                  text=True, timeout=120)
        self.assertEqual(options().stdout.strip().splitlines()[-1], 'VERIFY_IDENTITY')
        wrong = options(DB_TLS='yes')
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn('DB_TLS must be', wrong.stderr)


class ToolTests(CaMixin, SimpleTestCase):
    def database(self):
        return override_settings(DATABASES={'default': {
            'ENGINE': 'django.db.backends.mysql', 'NAME': 'x', 'USER': 'u', 'PASSWORD': 'p', 'HOST': 'db.example.com',
            'PORT': '3306', 'OPTIONS': driver_options(str(self.ca))}})

    def option_file(self, version):
        answer = subprocess.CompletedProcess([], 0, stdout=version, stderr='')
        with self.database(), mock.patch.object(snapshot, 'mysql_tools', return_value=('/usr/bin/mysqldump', None)), \
                mock.patch.object(snapshot.subprocess, 'run', return_value=answer):
            return Path(snapshot._mysql_defaults_file(self.folder)).read_text().splitlines()

    def test_backup_tools_check_the_certificate_too(self):
        maria = self.option_file('mysqldump  Ver 10.19 Distrib 10.11.20-MariaDB, for Linux')
        self.assertIn(f'ssl-ca="{self.ca}"', maria)
        self.assertIn('ssl-verify-server-cert', maria)
        oracle = self.option_file('mysqldump  Ver 8.0.46 for Linux on x86_64 (MySQL Community Server - GPL)')
        self.assertIn('ssl-mode=VERIFY_IDENTITY', oracle)
        self.assertNotIn('ssl-verify-server-cert', oracle)

    def test_restore_check_connects_under_the_same_rule(self):
        with self.database(), mock.patch('MySQLdb.connect') as connect:
            snapshot._connect('/x.cnf', db='copy')
        self.assertEqual(connect.call_args.kwargs['ssl_mode'], 'VERIFY_IDENTITY')
        self.assertEqual(connect.call_args.kwargs['db'], 'copy')

    def test_every_direct_connection_goes_through_the_helper(self):
        source = Path(snapshot.__file__).read_text()
        self.assertEqual(source.count('MySQLdb.connect('), 1)

    def test_other_processes_get_the_setting(self):
        for name in ('DB_TLS', 'DB_TLS_CA'):
            self.assertIn(name, snapshot.DB_ENV)
            self.assertIn(name, rehearsal._DOTENV_OVERRIDES)
            self.assertIn(name, (settings.BASE_DIR / 'deploy/setup-ai-gateway-user.sh').read_text())
            self.assertEqual((settings.BASE_DIR / 'docker-compose.yml').read_text().count(f'{name}: '), 3)
        self.assertIn('driver_options(ca_file())', (settings.BASE_DIR / 'docker-entrypoint.sh').read_text())


class StatusTests(SimpleTestCase):
    def shown(self, row, options):
        cursor = mock.Mock()
        cursor.fetchone.return_value = row
        with mock.patch.object(system, 'connection', mock.Mock(settings_dict={'OPTIONS': options})):
            return system._database_tls(cursor)

    def test_status_says_what_the_server_reports(self):
        checked = {'ssl_mode': 'VERIFY_IDENTITY'}
        self.assertEqual(self.shown(('Ssl_cipher', ''), checked), 'Not encrypted')
        self.assertEqual(self.shown(None, checked), 'Not encrypted')
        self.assertEqual(self.shown(('Ssl_cipher', 'TLS_AES'), {}), 'Encrypted, server certificate not checked')
        self.assertEqual(self.shown(('Ssl_cipher', 'TLS_AES'), checked), 'Encrypted, server certificate checked')
