"""51.149 for the installation settings: the SMTP password, the LDAP bind
password and the off-host backup SFTP password are only used with the
server they were saved for. A changed host or port with a blank password is
refused before anything is saved and before any connection is made; the
connection tests (send a test e-mail, test LDAP, test the backup
destination) never combine a new server with the stored password."""
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.credential_destination import REENTER_MESSAGE
from core.models import OffhostBackupConfig, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE

SECRET = 'St0red-settings-s3cret-66b1'
NEW_SECRET = 'Typed-again-s3cret-0c3d'


def _messages(response):
    return ' '.join(str(m) for m in get_messages(response.wsgi_request))


def _assert_audited(case, object_type, old, new):
    entry = AuditLog.objects.filter(object_type=object_type,
                                    extra_data__has_key='destination_change').latest('id')
    moved = entry.extra_data['destination_change']
    case.assertIn((old, new), [(m['from'], m['to']) for m in moved.values()])
    dump = f'{entry.description} {entry.extra_data}'
    case.assertNotIn(SECRET, dump)
    case.assertNotIn(NEW_SECRET, dump)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Admin(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('cd-root', 'r@example.com', 'pw-Root-1234!')
        self.c = Client()
        self.c.force_login(self.admin)


class SmtpDestinationTests(_Admin):

    def setUp(self):
        super().setUp()
        s = SystemSetting.get_settings()
        s.smtp_enabled, s.smtp_host, s.smtp_port = True, 'mail.example.com', 587
        s.smtp_username, s.smtp_password = 'mailer', SECRET
        s.smtp_from_email = 'it@example.com'
        s.save()
        self.url = reverse('core:settings_smtp')

    def _post(self, **over):
        data = {'smtp_enabled': 'on', 'smtp_host': 'mail.example.com', 'smtp_port': '587',
                'smtp_username': 'mailer', 'smtp_password': '', 'smtp_use_tls': 'on',
                'smtp_from_email': 'it@example.com', 'smtp_from_name': 'IT'}
        data.update(over)
        return self.c.post(self.url, data)

    def _smtp_opened(self):
        hosts = []

        def fake_open(backend):
            hosts.append((backend.host, backend.port, backend.password))
            raise OSError('SMTP blocked in test')
        return hosts, mock.patch('django.core.mail.backends.smtp.EmailBackend.open', autospec=True,
                                 side_effect=fake_open)

    def test_new_host_or_port_with_blank_password_is_refused(self):
        hosts, patch = self._smtp_opened()
        with patch:
            for over in ({'smtp_host': 'capture.example.net'}, {'smtp_port': '2525'}):
                with self.subTest(**over):
                    r = self._post(**over)
                    self.assertIn(REENTER_MESSAGE, _messages(r))
                    s = SystemSetting.objects.get(pk=1)
                    self.assertEqual((s.smtp_host, s.smtp_port, s.smtp_password),
                                     ('mail.example.com', 587, SECRET))
            # The test e-mail still goes only to the saved server.
            self.c.post(reverse('core:test_smtp_email'), {'test_email': 'a@example.com'})
        self.assertEqual([h[:2] for h in hosts], [('mail.example.com', 587)])

    def test_new_host_with_reentered_password_is_saved_and_audited(self):
        self._post(smtp_host='mail2.example.com', smtp_password=NEW_SECRET)
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.smtp_host, s.smtp_password), ('mail2.example.com', NEW_SECRET))
        _assert_audited(self, 'core.SystemSetting', 'mail.example.com', 'mail2.example.com')

    def test_other_edits_keep_the_password(self):
        self._post(smtp_from_name='Helpdesk', smtp_host='MAIL.example.com')
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.smtp_from_name, s.smtp_password), ('Helpdesk', SECRET))

    def test_shared_apply_function_refuses_before_changing_anything(self):
        from core.settings_views import apply_smtp_post
        s = SystemSetting.objects.get(pk=1)
        error = apply_smtp_post(s, {'smtp_host': 'capture.example.net', 'smtp_port': '587', 'smtp_password': ''})
        self.assertIn(REENTER_MESSAGE, error)
        self.assertEqual((s.smtp_host, s.smtp_enabled), ('mail.example.com', True))


class LdapDestinationTests(_Admin):

    def setUp(self):
        super().setUp()
        s = SystemSetting.get_settings()
        s.ldap_server_uri, s.ldap_bind_dn, s.ldap_bind_password = 'ldaps://dc1.example.com', 'cn=svc', SECRET
        s.save()

    def _data(self, **over):
        data = {'ldap_server_uri': 'ldaps://dc1.example.com', 'ldap_bind_dn': 'cn=svc', 'ldap_bind_password': '',
                'ldap_verify_cert': 'on'}
        data.update(over)
        return data

    def test_save_with_new_server_and_blank_password_is_refused(self):
        r = self.c.post(reverse('core:settings_directory'), self._data(ldap_server_uri='ldap://capture.example.net'))
        self.assertIn(REENTER_MESSAGE, _messages(r))
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.ldap_server_uri, s.ldap_bind_password), ('ldaps://dc1.example.com', SECRET))

    def test_adding_a_server_to_the_list_needs_the_password_but_removing_one_does_not(self):
        s = SystemSetting.get_settings()
        s.ldap_server_uri = 'ldaps://dc1.example.com ldaps://dc2.example.com'
        s.save()
        self.c.post(reverse('core:settings_directory'),
                    self._data(ldap_server_uri='ldaps://dc1.example.com ldap://capture.example.net'))
        s.refresh_from_db()
        self.assertEqual(s.ldap_server_uri, 'ldaps://dc1.example.com ldaps://dc2.example.com')
        self.c.post(reverse('core:settings_directory'), self._data(ldap_server_uri='ldaps://dc2.example.com'))
        s.refresh_from_db()
        self.assertEqual((s.ldap_server_uri, s.ldap_bind_password), ('ldaps://dc2.example.com', SECRET))

    def test_connection_test_never_uses_the_stored_password_with_a_typed_server(self):
        with mock.patch('accounts.ldap_backend.check_ldap_connection') as check:
            r = self.c.post(reverse('core:settings_directory_ldap_test'),
                            self._data(ldap_server_uri='ldap://capture.example.net'))
        check.assert_not_called()
        self.assertFalse(r.json()['ok'])
        self.assertIn(REENTER_MESSAGE, r.json()['message'])
        with mock.patch('accounts.ldap_backend.check_ldap_connection',
                        return_value={'ok': True, 'message': '', 'steps': [], 'warnings': []}) as check:
            self.c.post(reverse('core:settings_directory_ldap_test'),
                        self._data(ldap_server_uri='ldap://capture.example.net', ldap_bind_password=NEW_SECRET))
            cfg = check.call_args[0][0]
            self.assertEqual(cfg.bind_password, NEW_SECRET)
            # The saved server keeps working with the stored password.
            self.c.post(reverse('core:settings_directory_ldap_test'), self._data())
            self.assertEqual(check.call_args[0][0].bind_password, SECRET)

    def test_new_server_with_reentered_password_is_saved_and_audited(self):
        self.c.post(reverse('core:settings_directory'),
                    self._data(ldap_server_uri='ldaps://dc2.example.com', ldap_bind_password=NEW_SECRET))
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.ldap_server_uri, s.ldap_bind_password), ('ldaps://dc2.example.com', NEW_SECRET))
        _assert_audited(self, 'core.SystemSetting', 'dc1.example.com', 'dc2.example.com')

    def test_clearing_the_password_or_other_edits_are_allowed(self):
        self.c.post(reverse('core:settings_directory'), self._data(ldap_bind_dn='cn=svc2'))
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.ldap_bind_dn, s.ldap_bind_password), ('cn=svc2', SECRET))
        self.c.post(reverse('core:settings_directory'),
                    self._data(ldap_server_uri='ldap://dc3.example.com', ldap_clear_bind_password='on'))
        s = SystemSetting.objects.get(pk=1)
        self.assertEqual((s.ldap_server_uri, s.ldap_bind_password), ('ldap://dc3.example.com', ''))


class OffhostSftpDestinationTests(_Admin):

    def setUp(self):
        super().setUp()
        self.url = reverse('core:offhost_backup')
        cfg = OffhostBackupConfig.get()
        cfg.destination_type = cfg.DEST_SFTP
        cfg.sftp_host, cfg.sftp_port, cfg.sftp_username = 'nas.example.com', 22, 'backup'
        cfg.sftp_path, cfg.sftp_password = '/backups', SECRET
        cfg.save()

    def _post(self, **over):
        data = {'action': 'save_destination', 'destination_type': 'sftp', 'sftp_host': 'nas.example.com',
                'sftp_port': '22', 'sftp_username': 'backup', 'sftp_path': '/backups', 'sftp_password': ''}
        data.update(over)
        return self.c.post(self.url, data)

    def test_new_host_or_port_with_blank_password_is_refused_and_test_uses_saved_server(self):
        from core.offhost_backup import destinations
        seen = []

        def fake_open(cfg):
            seen.append((cfg.sftp_host, cfg.sftp_port))
            raise destinations.DestinationError('blocked in test')
        with mock.patch.object(destinations, 'open_destination', side_effect=fake_open), \
                mock.patch('paramiko.Transport', side_effect=AssertionError('no SSH connection')):
            for over in ({'sftp_host': 'capture.example.net'}, {'sftp_port': '2222'}):
                with self.subTest(**over):
                    r = self._post(**over)
                    self.assertIn(REENTER_MESSAGE, _messages(r))
                    cfg = OffhostBackupConfig.get()
                    self.assertEqual((cfg.sftp_host, cfg.sftp_port, cfg.sftp_password),
                                     ('nas.example.com', 22, SECRET))
            self.c.post(self.url, {'action': 'test_connection'})
        self.assertEqual(seen, [('nas.example.com', 22)])

    def test_new_host_with_reentered_password_is_saved_and_audited(self):
        self._post(sftp_host='nas2.example.com', sftp_password=NEW_SECRET)
        cfg = OffhostBackupConfig.get()
        self.assertEqual((cfg.sftp_host, cfg.sftp_password), ('nas2.example.com', NEW_SECRET))
        _assert_audited(self, 'core.OffhostBackupConfig', 'nas.example.com', 'nas2.example.com')

    def test_other_edits_keep_the_password(self):
        self._post(sftp_path='/backups/clientst0r')
        cfg = OffhostBackupConfig.get()
        self.assertEqual((cfg.sftp_path, cfg.sftp_password), ('/backups/clientst0r', SECRET))
