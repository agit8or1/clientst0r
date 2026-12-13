"""51.149: an MDM connection's stored credentials stay with the address
(Jamf URL, Intune tenant, Kandji subdomain / region) they were saved for."""
from unittest import mock

from django.test import TestCase

from core.models import Organization
from integrations.credential_destination import REENTER_MESSAGE
from integrations.tests_credential_destination import NEW_SECRET, SECRET, outbound

from .forms import MdmConnectionForm
from .models import MdmConnection


class MdmDestinationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Cust', slug='mdm-cd')

    def _conn(self, provider, creds, **kw):
        conn = MdmConnection(organization=self.org, provider=provider, name=provider, **kw)
        conn.set_credentials(creds)
        conn.save()
        return conn

    def _form(self, conn, **over):
        conn.refresh_from_db()   # a refused form leaves its values on the in-memory instance
        data = {'name': conn.name, 'provider': conn.provider, 'organization': self.org.pk,
                'account_ref': conn.account_ref, 'region': conn.region, 'base_url': conn.base_url,
                'sync_interval_minutes': 240, 'active': 'on'}
        data.update(over)
        form = MdmConnectionForm(data, instance=conn, orgs=Organization.objects.all())
        with outbound() as rec, mock.patch('core.safe_http.validate_url'):
            valid = form.is_valid()
        self.assertEqual(rec.urls, [])
        return form, valid

    def test_kandji_subdomain_or_region_change_needs_the_token_again(self):
        conn = self._conn('kandji', {'api_token': SECRET}, account_ref='acme', region='us')
        for over in ({'account_ref': 'capture'}, {'region': 'eu'}):
            with self.subTest(**over):
                form, valid = self._form(conn, **over)
                self.assertFalse(valid)
                self.assertIn(REENTER_MESSAGE, form.errors['api_token'])
        form, valid = self._form(conn, account_ref='capture', api_token=NEW_SECRET)
        self.assertTrue(valid, form.errors)
        self.assertEqual(form.destination_changes, {'account_ref': ('acme', 'capture')})
        form.save()
        conn.refresh_from_db()
        self.assertEqual((conn.account_ref, conn.get_credentials()['api_token']), ('capture', NEW_SECRET))

    def test_intune_tenant_change_needs_the_client_secret_again(self):
        conn = self._conn('intune', {'client_id': 'app', 'client_secret': SECRET}, account_ref='tenant-1')
        form, valid = self._form(conn, account_ref='tenant-2', client_id='app')
        self.assertFalse(valid)
        self.assertIn(REENTER_MESSAGE, form.errors['client_secret'])
        conn.refresh_from_db()
        self.assertEqual(conn.account_ref, 'tenant-1')

    def test_jamf_url_change_needs_the_client_secret_again(self):
        conn = self._conn('jamf', {'client_id': 'jc', 'client_secret': SECRET},
                          base_url='https://jamf.example.com', account_ref='')
        form, valid = self._form(conn, base_url='https://capture.example.com', client_id='jc')
        self.assertFalse(valid)
        self.assertIn(REENTER_MESSAGE, form.errors['client_secret'])

    def test_other_edits_keep_the_stored_credentials(self):
        conn = self._conn('kandji', {'api_token': SECRET}, account_ref='acme', region='us')
        form, valid = self._form(conn, name='Renamed')
        self.assertTrue(valid, form.errors)
        self.assertIsNone(form.new_credentials)
        form.save()
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.get_credentials()['api_token']), ('Renamed', SECRET))
