"""51.149: stored credentials are only used with the address they were saved for.

On every connection edit screen a blank secret keeps the stored value, but
not after the address (base URL, host, tenant, mode) changes: then every
stored secret must be entered again, the form refuses otherwise, nothing is
saved and no outbound request is made. "Test connection" only ever uses the
saved connection, so a refused edit can never send a stored secret to the
new address. Saved address changes are audited with old and new host only.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from unittest import mock

import requests
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.models import Organization
from integrations.credential_destination import (REENTER_MESSAGE, describe_destination, destination_changes,
                                                 secrets_to_reenter)
from integrations.models import (AccountingConnection, DistributorConnection, GrandstreamConnection,
                                 M365Connection, OmadaConnection, PSAConnection, RMMConnection, UnifiConnection,
                                 WarrantyConnection)

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SECRET = 'St0red-s3cret-never-moves-7d1e'
NEW_SECRET = 'Fresh-s3cret-typed-again-41aa'
NEW_HOST = 'capture.attacker.test'


class _Outbound:
    """Every HTTP request made through requests is recorded and fails."""

    def __init__(self):
        self.urls = []

    def __call__(self, session, request, **kwargs):
        self.urls.append(request.url)
        raise requests.ConnectionError('outbound blocked in test')


@contextmanager
def outbound():
    rec = _Outbound()
    with mock.patch('requests.sessions.Session.send', autospec=True, side_effect=rec):
        yield rec


class HelperTests(SimpleTestCase):

    def test_changes_ignore_case_trailing_slash_and_absent_fields(self):
        before = {'base_url': 'https://PSA.example.test/', 'region': 'us'}
        self.assertEqual(destination_changes(before, {'base_url': 'https://psa.example.test'}), {})
        self.assertEqual(destination_changes(before, {}), {}, 'a field the screen does not send is kept')
        self.assertEqual(destination_changes(before, {'region': 'eu'}), {'region': ('us', 'eu')})
        self.assertEqual(destination_changes(before, {'base_url': ''}),
                         {'base_url': ('https://PSA.example.test/', '')}, 'blanking the address is a change')

    def test_secrets_to_reenter(self):
        moved = {'host': ('a', 'b')}
        self.assertEqual(secrets_to_reenter({}, {'k': ''}, {'k': True}), [])
        self.assertEqual(secrets_to_reenter(moved, {'k': '', 'p': '', 'n': 'x'},
                                            {'k': True, 'p': False, 'n': True}), ['k'])

    def test_describe_destination_never_records_userinfo_path_or_query(self):
        self.assertEqual(describe_destination('https://user:pw@host.test:8443/api?token=abc'), 'host.test:8443')
        self.assertEqual(describe_destination('https://host.test/'), 'host.test')
        self.assertEqual(describe_destination('tenant-guid-1'), 'tenant-guid-1')
        self.assertEqual(describe_destination(''), '(blank)')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Case(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-cd')
        cls.admin = User.objects.create_superuser('cd-admin', 'a@x.test', 'pw')

    def setUp(self):
        self.client.force_login(self.admin)
        s = self.client.session
        s['global_view_mode'] = True   # platform-owned connections
        s.save()

    def assertRefused(self, response, field_text=REENTER_MESSAGE):
        self.assertEqual(response.status_code, 200, 'the form is shown again')
        self.assertContains(response, field_text)

    def assertAudited(self, object_type, obj, old_host, new_host):
        entry = AuditLog.objects.filter(object_type=object_type, object_id=obj.pk,
                                        extra_data__has_key='destination_change').latest('id')
        moved = list(entry.extra_data['destination_change'].values())[0]
        self.assertEqual((moved['from'], moved['to']), (old_host, new_host))
        dump = json.dumps(entry.extra_data) + entry.description
        self.assertNotIn(SECRET, dump)
        self.assertNotIn(NEW_SECRET, dump)


class PSADestinationTests(_Case):

    def setUp(self):
        super().setUp()
        self.conn = PSAConnection(organization=None, provider_type='syncro', name='Desk',
                                  base_url='https://acme.syncromsp.com')
        self.conn.set_credentials({'api_key': SECRET, 'subdomain': 'acme'})
        self.conn.save()
        self.url = reverse('integrations:integration_edit', args=[self.conn.pk])

    def _post(self, **over):
        data = {'name': 'Desk', 'base_url': 'https://acme.syncromsp.com', 'sync_interval_minutes': 60,
                'provider_type': 'syncro', 'syncro_api_key': '', 'syncro_subdomain': 'acme'}
        data.update(over)
        return self.client.post(self.url, data)

    def test_changed_address_with_blank_secret_is_refused_without_outbound_call(self):
        with outbound() as rec:
            r = self._post(base_url=f'https://{NEW_HOST.replace(".test", "")}.syncromsp.com')
        self.assertRefused(r)
        self.assertEqual(rec.urls, [])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.base_url, 'https://acme.syncromsp.com')
        self.assertEqual(self.conn.get_credentials()['api_key'], SECRET)

    def test_test_action_never_sends_stored_secret_to_a_changed_address(self):
        moved = 'https://capture.syncromsp.com'
        self._post(base_url=moved)
        with outbound() as rec:
            self.client.post(reverse('integrations:integration_test', args=[self.conn.pk]))
        self.assertTrue(rec.urls, 'the saved connection is tested')
        self.assertFalse([u for u in rec.urls if 'capture.syncromsp.com' in u], rec.urls)

    def test_changed_address_with_reentered_secret_is_saved_and_audited(self):
        r = self._post(base_url='https://other.syncromsp.com', syncro_api_key=NEW_SECRET)
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.base_url, 'https://other.syncromsp.com')
        self.assertEqual(self.conn.get_credentials()['api_key'], NEW_SECRET)
        self.assertAudited('integrations.PSAConnection', self.conn, 'acme.syncromsp.com', 'other.syncromsp.com')

    def test_other_edits_with_blank_secret_keep_it(self):
        r = self._post(name='Desk 2')
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.name, self.conn.get_credentials()['api_key']), ('Desk 2', SECRET))
        self.assertFalse(AuditLog.objects.filter(extra_data__has_key='destination_change').exists())


class RMMDestinationTests(_Case):

    def setUp(self):
        super().setUp()
        self.conn = RMMConnection(organization=None, provider_type='tactical_rmm', name='Agents',
                                  base_url='https://rmm.example.test',
                                  customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        self.conn.set_credentials({'api_key': SECRET})
        self.conn.save()
        self.url = reverse('integrations:rmm_edit', args=[self.conn.pk])

    def _post(self, **over):
        data = {'name': 'Agents', 'base_url': 'https://rmm.example.test', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'tactical_rmm', 'tactical_api_key': ''}
        data.update(over)
        return self.client.post(self.url, data)

    def test_changed_address_with_blank_secret_is_refused_without_outbound_call(self):
        with outbound() as rec:
            r = self._post(base_url=f'https://{NEW_HOST}')
        self.assertRefused(r)
        self.assertEqual(rec.urls, [])
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.base_url, self.conn.get_credentials()['api_key']),
                         ('https://rmm.example.test', SECRET))

    def test_changed_address_with_reentered_secret_is_saved_and_audited(self):
        r = self._post(base_url=f'https://{NEW_HOST}', tactical_api_key=NEW_SECRET)
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.base_url, self.conn.get_credentials()['api_key']),
                         (f'https://{NEW_HOST}', NEW_SECRET))
        self.assertAudited('integrations.RMMConnection', self.conn, 'rmm.example.test', NEW_HOST)

    def test_other_edits_with_blank_secret_keep_it(self):
        r = self._post(name='Agents 2')
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.name, self.conn.get_credentials()['api_key']), ('Agents 2', SECRET))


class _SimpleFormCase(_Case):
    """UniFi, Omada, Grandstream and M365: the same three checks."""
    model = None
    edit_url = test_url = ''
    object_type = ''
    secret_field = ''
    dest_field = 'host'
    old_dest = new_dest = ''
    old_desc = new_desc = ''

    def make(self):
        raise NotImplementedError

    def base_data(self):
        raise NotImplementedError

    def setUp(self):
        super().setUp()
        self.conn = self.make()
        self.url = reverse(f'integrations:{self.edit_url}', args=[self.conn.pk])

    def _post(self, **over):
        data = self.base_data()
        data.update(over)
        return self.client.post(self.url, data)

    def run_refused(self):
        with outbound() as rec:
            r = self._post(**{self.dest_field: self.new_dest})
        self.assertRefused(r)
        self.assertEqual(rec.urls, [])
        self.conn.refresh_from_db()
        self.assertEqual(getattr(self.conn, self.dest_field), self.old_dest)
        self.assertEqual(self.conn.get_credentials()[self.secret_field], SECRET)
        # The test action still uses only the saved address.
        with outbound() as rec:
            self.client.post(reverse(f'integrations:{self.test_url}', args=[self.conn.pk]))
        self.assertFalse([u for u in rec.urls if NEW_HOST in u], rec.urls)

    def run_reentered(self):
        r = self._post(**{self.dest_field: self.new_dest, self.secret_field: NEW_SECRET})
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual(getattr(self.conn, self.dest_field), self.new_dest)
        self.assertEqual(self.conn.get_credentials()[self.secret_field], NEW_SECRET)
        self.assertAudited(self.object_type, self.conn, self.old_desc, self.new_desc)

    def run_kept(self):
        r = self._post(name='Renamed')
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.name, 'Renamed')
        self.assertEqual(self.conn.get_credentials()[self.secret_field], SECRET)


class UnifiDestinationTests(_SimpleFormCase):
    edit_url, test_url, object_type, secret_field = 'unifi_edit', 'unifi_test', 'integrations.UnifiConnection', 'api_key'
    old_dest, new_dest = 'https://unifi.example.test', f'https://{NEW_HOST}'
    old_desc, new_desc = 'unifi.example.test', NEW_HOST

    def make(self):
        c = UnifiConnection(organization=None, name='Site', host=self.old_dest)
        c.set_credentials({'api_key': SECRET, 'username': 'admin', 'password': SECRET})
        c.save()
        return c

    def base_data(self):
        return {'name': 'Site', 'mode': 'self_hosted', 'host': self.old_dest, 'is_active': 'on',
                'api_key': '', 'password': ''}

    def test_refused(self):
        self.run_refused()

    def test_reentered(self):
        # Both stored secrets (API key and password) must be entered again.
        r = self._post(host=self.new_dest, api_key=NEW_SECRET)
        self.assertRefused(r)
        r = self._post(host=self.new_dest, api_key=NEW_SECRET, password=NEW_SECRET)
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.get_credentials(), {'api_key': NEW_SECRET, 'username': 'admin',
                                                       'password': NEW_SECRET})
        self.assertAudited(self.object_type, self.conn, self.old_desc, self.new_desc)

    def test_mode_change_counts_as_a_new_address(self):
        r = self._post(mode='cloud')
        self.assertRefused(r)

    def test_kept(self):
        self.run_kept()


class OmadaDestinationTests(_SimpleFormCase):
    edit_url, test_url, object_type, secret_field = 'omada_edit', 'omada_test', 'integrations.OmadaConnection', 'password'
    old_dest, new_dest = 'https://omada.example.test:8043', f'https://{NEW_HOST}:8043'
    old_desc, new_desc = 'omada.example.test:8043', f'{NEW_HOST}:8043'

    def make(self):
        c = OmadaConnection(organization=None, name='Omada', host=self.old_dest)
        c.set_credentials({'username': 'admin', 'password': SECRET})
        c.save()
        return c

    def base_data(self):
        return {'name': 'Omada', 'host': self.old_dest, 'username': 'admin', 'password': '',
                'is_active': 'on', 'sync_interval_minutes': 0}

    def test_refused(self):
        self.run_refused()

    def test_reentered(self):
        self.run_reentered()

    def test_kept(self):
        self.run_kept()


class GrandstreamDestinationTests(_SimpleFormCase):
    edit_url, test_url = 'grandstream_edit', 'grandstream_test'
    object_type, secret_field = 'integrations.GrandstreamConnection', 'api_key'
    old_dest, new_dest = 'https://gwn.cloud', f'https://{NEW_HOST}'
    old_desc, new_desc = 'gwn.cloud', NEW_HOST

    def make(self):
        c = GrandstreamConnection(organization=None, name='GWN', host=self.old_dest)
        c.set_credentials({'api_key': SECRET})
        c.save()
        return c

    def base_data(self):
        return {'name': 'GWN', 'host': self.old_dest, 'api_key': '', 'is_active': 'on',
                'sync_interval_minutes': 0}

    def test_refused(self):
        self.run_refused()

    def test_reentered(self):
        self.run_reentered()

    def test_kept(self):
        self.run_kept()


class M365DestinationTests(_SimpleFormCase):
    edit_url, test_url, object_type, secret_field = 'm365_edit', 'm365_test', 'integrations.M365Connection', 'client_secret'
    dest_field = 'tenant_id'
    old_dest, new_dest = 'tenant-original', f'{NEW_HOST}'
    old_desc, new_desc = 'tenant-original', NEW_HOST

    def make(self):
        c = M365Connection(organization=None, name='M365', tenant_id=self.old_dest)
        c.set_credentials({'client_id': 'app-id', 'client_secret': SECRET})
        c.save()
        return c

    def base_data(self):
        return {'name': 'M365', 'tenant_id': self.old_dest, 'client_id': '', 'client_secret': '',
                'is_active': 'on'}

    def test_refused(self):
        self.run_refused()

    def test_reentered(self):
        self.run_reentered()

    def test_kept(self):
        self.run_kept()


class DistributorDestinationTests(_Case):

    def setUp(self):
        super().setUp()
        self.conn = DistributorConnection(organization=None, provider_type='synnex', name='TDS',
                                          base_url='https://apis.tdsynnex.com')
        self.conn.set_credentials({'client_id': 'cid', 'client_secret': SECRET, 'customer_number': 'C1',
                                   'country': 'US'})
        self.conn.save()
        self.url = reverse('integrations:distributor_edit', args=[self.conn.pk])

    def _post(self, **over):
        data = {'name': 'TDS', 'organization': '', 'base_url': 'https://apis.tdsynnex.com', 'country': 'US',
                'client_secret': '', 'is_active': 'on'}
        data.update(over)
        return self.client.post(self.url, data, follow=True)

    def test_changed_address_with_blank_secret_is_refused_without_outbound_call(self):
        with outbound() as rec:
            r = self._post(base_url=f'https://{NEW_HOST}')
        self.assertContains(r, 'Client secret: ' + REENTER_MESSAGE)
        self.assertEqual(rec.urls, [])
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.base_url, self.conn.get_credentials()['client_secret']),
                         ('https://apis.tdsynnex.com', SECRET))
        with outbound() as rec:
            self.client.get(reverse('integrations:distributor_test', args=[self.conn.pk]))
        self.assertFalse([u for u in rec.urls if NEW_HOST in u], rec.urls)

    def test_changed_address_with_reentered_secret_is_saved_and_audited(self):
        self._post(base_url=f'https://{NEW_HOST}', client_secret=NEW_SECRET)
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.base_url, self.conn.get_credentials()['client_secret']),
                         (f'https://{NEW_HOST}', NEW_SECRET))
        self.assertAudited('integrations.DistributorConnection', self.conn, 'apis.tdsynnex.com', NEW_HOST)

    def test_blanking_the_address_counts_as_a_change(self):
        r = self._post(base_url='')
        self.assertContains(r, REENTER_MESSAGE)

    def test_other_edits_with_blank_secret_keep_it(self):
        self._post(name='TDS 2')
        self.conn.refresh_from_db()
        self.assertEqual((self.conn.name, self.conn.get_credentials()['client_secret']), ('TDS 2', SECRET))


class AccountingAndWarrantyDestinationTests(_Case):
    """Their screens have no address input: a posted address is ignored, so
    stored credentials stay with the saved address."""

    def test_accounting_ignores_a_posted_address(self):
        conn = AccountingConnection(organization=None, provider_type='xero', name='Books', base_url='')
        conn.set_credentials({'client_id': 'cid', 'client_secret': SECRET})
        conn.save()
        with outbound() as rec:
            self.client.post(reverse('integrations:accounting_edit', args=[conn.pk]),
                             {'name': 'Books', 'organization': '', 'client_id': '', 'client_secret': '',
                              'base_url': f'https://{NEW_HOST}', 'is_active': 'on'})
        self.assertEqual(rec.urls, [])
        conn.refresh_from_db()
        self.assertEqual((conn.base_url, conn.get_credentials()['client_secret']), ('', SECRET))

    def test_warranty_ignores_a_posted_address(self):
        conn = WarrantyConnection(organization=None, provider_type='hp', name='HP', base_url='')
        conn.set_credentials({'client_id': 'cid', 'client_secret': SECRET})
        conn.save()
        with outbound() as rec:
            self.client.post(reverse('integrations:warranty_edit', args=[conn.pk]),
                             {'name': 'HP', 'is_active': 'on', 'client_secret': '',
                              'base_url': f'https://{NEW_HOST}'})
        self.assertEqual(rec.urls, [])
        conn.refresh_from_db()
        self.assertEqual((conn.base_url, conn.get_credentials()['client_secret']), ('', SECRET))
