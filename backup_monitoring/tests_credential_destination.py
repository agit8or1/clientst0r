"""51.149: a backup server connection's stored credentials stay with the
address they were saved for."""
from unittest import mock

from django.test import TestCase

from core.models import Organization
from integrations.credential_destination import REENTER_MESSAGE
from integrations.tests_credential_destination import NEW_SECRET, SECRET, outbound

from .forms import BackupConnectionForm
from .models import BackupConnection


class BackupDestinationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Cust', slug='bm-cd')

    def _conn(self, provider, creds):
        conn = BackupConnection(organization=self.org, provider=provider, name=provider,
                                base_url='https://backup.example.com:8007')
        conn.set_credentials(creds)
        conn.save()
        return conn

    def _form(self, conn, **over):
        conn.refresh_from_db()   # a refused form leaves its values on the in-memory instance
        data = {'name': conn.name, 'provider': conn.provider, 'organization': self.org.pk,
                'base_url': conn.base_url, 'verify_tls': 'on', 'active': 'on'}
        data.update(over)
        form = BackupConnectionForm(data, instance=conn, orgs=Organization.objects.all())
        with outbound() as rec, mock.patch('core.safe_http.validate_url'):
            valid = form.is_valid()
        self.assertEqual(rec.urls, [])
        return form, valid

    def test_pbs_address_change_needs_the_token_again(self):
        conn = self._conn('pbs', {'api_token': SECRET})
        form, valid = self._form(conn, base_url='https://capture.example.com:8007')
        self.assertFalse(valid)
        self.assertIn(REENTER_MESSAGE, form.errors['api_token'])
        conn.refresh_from_db()
        self.assertEqual(conn.base_url, 'https://backup.example.com:8007')
        form, valid = self._form(conn, base_url='https://capture.example.com:8007', api_token=NEW_SECRET)
        self.assertTrue(valid, form.errors)
        form.save()
        conn.refresh_from_db()
        self.assertEqual((conn.base_url, conn.get_credentials()['api_token']),
                         ('https://capture.example.com:8007', NEW_SECRET))

    def test_comet_address_change_needs_the_password_but_not_the_user_name(self):
        conn = self._conn('comet', {'username': 'ro', 'password': SECRET})
        form, valid = self._form(conn, base_url='https://capture.example.com', username='ro')
        self.assertFalse(valid)
        self.assertIn(REENTER_MESSAGE, form.errors['password'])
        self.assertNotIn('username', form.errors)

    def test_other_edits_keep_the_stored_secret(self):
        conn = self._conn('pbs', {'api_token': SECRET})
        form, valid = self._form(conn, name='Renamed')
        self.assertTrue(valid, form.errors)
        form.save()
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.get_credentials()['api_token']), ('Renamed', SECRET))
