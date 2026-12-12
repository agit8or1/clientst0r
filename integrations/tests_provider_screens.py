"""One configuration screen per integration provider (owner request 2026-12-09).

Per category: every provider's screen renders with only its fields, creates
and edits a connection, refuses missing required fields, refuses non-admins,
the old generic URLs redirect to the picker, an existing connection opens its
provider's screen, and stored secrets are never rendered.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from integrations.models import (AccountingConnection, AccountingItemMapping, DistributorConnection, PSAConnection,
                                 RMMConnection, WarrantyConnection)
from integrations.provider_catalog import PSA, RMM
from integrations.provider_screens import ProviderCategory, ProviderSpec

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

SECRET = 'S3cr3t-never-rendered-9f2c'


class ProviderFrameworkTests(SimpleTestCase):
    """The registry: lookup by slug or key, unavailable types, required fields."""

    cat = ProviderCategory(
        key='demo', label='Demo', list_url='integrations:accounting_list',
        new_url='integrations:accounting_provider_new',
        providers=(
            ProviderSpec(key='alpha_one', label='Alpha', fields=('name', 'api_key'),
                         required=('name', 'api_key'), secrets=('api_key',)),
            ProviderSpec(key='beta', label='Beta', available=False),
        ))

    def test_slug_and_key_lookup(self):
        self.assertEqual(self.cat.get('alpha-one').key, 'alpha_one')
        self.assertEqual(self.cat.get('alpha_one').slug, 'alpha-one')
        self.assertIsNone(self.cat.get('beta'), 'an unavailable provider has no screen')
        self.assertIsNone(self.cat.get('nope'))

    def test_required_fields_on_create_and_edit(self):
        spec = self.cat.get('alpha_one')
        self.assertEqual(spec.missing_required({'name': ' '}, creating=True), ['Name', 'Api key'])
        # On edit a blank secret keeps the stored value ...
        self.assertEqual(spec.missing_required({'name': 'x'}, creating=False, stored={'api_key': True}), [])
        # ... unless nothing is stored.
        self.assertEqual(spec.missing_required({'name': 'x'}, creating=False, stored={'api_key': False}),
                         ['Api key'])

    def test_unknown_stored_type_gets_every_field(self):
        class Conn:
            provider_type = 'legacy'
            pk = 1
        spec = self.cat.for_connection(Conn())
        self.assertIn('api_key', spec.fields)
        self.assertIn('api_key', spec.secrets)


class _AdminCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-ps')
        cls.admin = User.objects.create_superuser('ps-admin', 'a@x.test', 'pw')
        cls.plain = User.objects.create_user('ps-plain', 'p@x.test', 'pw')

    def setUp(self):
        self.client.force_login(self.admin)

    def global_view(self):
        """Platform-owned connections are managed from global view."""
        s = self.client.session
        s['global_view_mode'] = True
        s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccountingProviderScreenTests(_AdminCase):

    def test_picker_lists_one_tile_per_available_provider(self):
        AccountingConnection.objects.create(organization=None, provider_type='xero', name='MSP books')
        body = self.client.get(reverse('integrations:accounting_list')).content.decode()
        for slug in ('quickbooks-online', 'xero'):
            self.assertIn(reverse('integrations:accounting_provider_new', args=[slug]), body)
        self.assertIn('data-provider="quickbooks_online"', body)
        self.assertIn('MSP books', body)
        self.assertIn('Not supported yet: FreshBooks', body)
        self.assertNotIn(reverse('integrations:accounting_provider_new', args=['freshbooks']), body)

    def test_each_screen_shows_only_its_fields(self):
        qbo = self.client.get(reverse('integrations:accounting_provider_new', args=['quickbooks-online']))
        self.assertEqual(qbo.status_code, 200)
        self.assertContains(qbo, 'Add QuickBooks Online connection')
        self.assertContains(qbo, 'name="default_item_id"')
        self.assertContains(qbo, 'name="item_mappings"')
        self.assertContains(qbo, 'Webhook verifier token')
        self.assertContains(qbo, '/integrations/accounting/oauth/callback/')
        self.assertNotContains(qbo, 'name="provider_type"')
        xero = self.client.get(reverse('integrations:accounting_provider_new', args=['xero']))
        self.assertContains(xero, 'Add Xero connection')
        self.assertContains(xero, 'Webhooks key')
        self.assertContains(xero, 'name="payment_account_code"')
        self.assertNotContains(xero, 'name="default_item_id"')
        self.assertNotContains(xero, 'name="item_mappings"')
        self.assertNotContains(xero, 'QuickBooks')

    def test_unknown_or_unsupported_provider_is_404(self):
        for slug in ('nope', 'freshbooks'):
            r = self.client.get(reverse('integrations:accounting_provider_new', args=[slug]))
            self.assertEqual(r.status_code, 404, slug)

    def test_create_from_provider_screen(self):
        url = reverse('integrations:accounting_provider_new', args=['xero'])
        r = self.client.post(url, {'name': 'Xero books', 'organization': '', 'client_id': 'cid',
                                   'client_secret': SECRET, 'payment_account_code': '090',
                                   'provider_type': 'quickbooks_online', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        conn = AccountingConnection.objects.get(name='Xero books')
        self.assertEqual(conn.provider_type, 'xero', 'the URL decides the provider, not the post')
        self.assertEqual(conn.payment_account_code, '090')
        self.assertEqual(conn.get_credentials()['client_secret'], SECRET)

    def test_missing_required_fields_are_refused(self):
        url = reverse('integrations:accounting_provider_new', args=['quickbooks-online'])
        r = self.client.post(url, {'name': 'QBO', 'organization': ''}, follow=True)
        self.assertFalse(AccountingConnection.objects.filter(name='QBO').exists())
        self.assertContains(r, 'required: Client ID, Client secret')

    def test_edit_opens_the_provider_screen_and_keeps_fields_it_does_not_show(self):
        conn = AccountingConnection.objects.create(organization=None, provider_type='xero', name='Books',
                                                   default_item_id='legacy-7', payment_account_code='090')
        conn.set_credentials({'client_id': 'cid', 'client_secret': SECRET, 'webhook_key': SECRET + 'w'})
        conn.save()
        url = reverse('integrations:accounting_edit', args=[conn.pk])
        r = self.client.get(url)
        self.assertContains(r, 'Edit Xero connection')
        body = r.content.decode()
        self.assertNotIn(SECRET, body, 'stored secrets are never rendered')
        self.assertIn('(unchanged)', body)
        self.assertIn('/integrations/accounting/webhooks/xero/', body)
        r = self.client.post(url, {'name': 'Books 2', 'organization': '', 'payment_account_code': '091',
                                   'provider_type': 'quickbooks_online'})
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual(conn.name, 'Books 2')
        self.assertEqual(conn.provider_type, 'xero', 'an edit never changes the provider')
        self.assertEqual(conn.default_item_id, 'legacy-7', 'a field not on the Xero screen keeps its value')
        self.assertEqual(conn.get_credentials()['client_secret'], SECRET, 'blank secret keeps the stored one')
        self.assertEqual(conn.get_credentials()['webhook_key'], SECRET + 'w')

    def test_quickbooks_edit_saves_item_mappings(self):
        conn = AccountingConnection.objects.create(organization=None, provider_type='quickbooks_online',
                                                   name='QBO')
        conn.set_credentials({'client_id': 'a', 'client_secret': 'b'})
        conn.save()
        self.client.post(reverse('integrations:accounting_edit', args=[conn.pk]),
                         {'name': 'QBO', 'organization': '', 'default_item_id': '12',
                          'item_mappings': '4100 = 12\n4200 = 13'})
        conn.refresh_from_db()
        self.assertEqual(conn.default_item_id, '12')
        self.assertEqual(AccountingItemMapping.objects.filter(connection=conn).count(), 2)

    def test_old_create_url_redirects_to_picker_or_provider(self):
        r = self.client.get(reverse('integrations:accounting_create'))
        self.assertRedirects(r, reverse('integrations:accounting_list'), fetch_redirect_response=False)
        r = self.client.get(reverse('integrations:accounting_create') + '?provider=xero')
        self.assertRedirects(r, reverse('integrations:accounting_provider_new', args=['xero']),
                             fetch_redirect_response=False)

    def test_old_create_url_still_accepts_a_post_naming_the_provider(self):
        r = self.client.post(reverse('integrations:accounting_create'),
                             {'name': 'Old form', 'organization': '', 'provider_type': 'quickbooks_online',
                              'client_id': 'a', 'client_secret': 'b'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(AccountingConnection.objects.get(name='Old form').provider_type, 'quickbooks_online')
        r = self.client.post(reverse('integrations:accounting_create'),
                             {'name': 'Bad', 'provider_type': 'wave', 'client_id': 'a', 'client_secret': 'b'})
        self.assertFalse(AccountingConnection.objects.filter(name='Bad').exists())

    def test_non_admin_is_refused(self):
        self.client.force_login(self.plain)
        conn = AccountingConnection.objects.create(organization=None, provider_type='xero', name='X')
        for url in (reverse('integrations:accounting_provider_new', args=['xero']),
                    reverse('integrations:accounting_edit', args=[conn.pk]),
                    reverse('integrations:accounting_create')):
            r = self.client.get(url)
            self.assertNotEqual(r.status_code, 200, url)
            self.assertIn(r.status_code, (302, 403))
            if r.status_code == 302:
                self.assertIn('login', r['Location'], url)
        r = self.client.post(reverse('integrations:accounting_provider_new', args=['xero']),
                             {'name': 'Nope', 'client_id': 'a', 'client_secret': 'b'})
        self.assertFalse(AccountingConnection.objects.filter(name='Nope').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DistributorProviderScreenTests(_AdminCase):

    def test_picker_and_each_screen(self):
        body = self.client.get(reverse('integrations:distributor_list')).content.decode()
        for slug in ('ingram-xvantage', 'synnex', 'pax8'):
            self.assertIn(reverse('integrations:distributor_provider_new', args=[slug]), body)
        self.assertIn('Not supported yet: D&amp;H Distributing', body)
        ingram = self.client.get(reverse('integrations:distributor_provider_new', args=['ingram-xvantage']))
        self.assertContains(ingram, 'Add Ingram Micro Xvantage connection')
        self.assertContains(ingram, 'name="customer_number"')
        self.assertContains(ingram, 'name="country"')
        self.assertContains(ingram, 'https://api.ingrammicro.com:443')
        self.assertNotContains(ingram, 'name="provider_type"')
        pax8 = self.client.get(reverse('integrations:distributor_provider_new', args=['pax8']))
        self.assertContains(pax8, 'Add Pax8 connection')
        self.assertNotContains(pax8, 'name="customer_number"')
        self.assertNotContains(pax8, 'name="country"')
        self.assertEqual(self.client.get(
            reverse('integrations:distributor_provider_new', args=['qbs'])).status_code, 404)

    def test_create_shows_webhook_url_once_and_edit_keeps_secrets(self):
        url = reverse('integrations:distributor_provider_new', args=['synnex'])
        r = self.client.post(url, {'name': 'TDS', 'organization': '', 'client_id': 'cid',
                                   'client_secret': SECRET, 'customer_number': 'CUSTNO-7Q7Z', 'country': 'ca',
                                   'webhook_secret': SECRET + 'h', 'is_active': 'on',
                                   'provider_type': 'pax8'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '/integrations/distributors/webhooks/')
        conn = DistributorConnection.objects.get(name='TDS')
        self.assertEqual(conn.provider_type, 'synnex')
        self.assertEqual(conn.get_credentials()['country'], 'CA')
        self.assertNotIn(SECRET, r.content.decode())
        edit = reverse('integrations:distributor_edit', args=[conn.pk])
        r = self.client.get(edit)
        self.assertContains(r, 'Edit TD Synnex connection')
        self.assertNotIn(SECRET, r.content.decode())
        self.assertNotIn('CUSTNO-7Q7Z', r.content.decode())
        self.client.post(edit, {'name': 'TDS', 'organization': '', 'country': 'US', 'provider_type': 'pax8'})
        conn.refresh_from_db()
        self.assertEqual(conn.provider_type, 'synnex')
        creds = conn.get_credentials()
        self.assertEqual((creds['client_secret'], creds['customer_number'], creds['country']), (SECRET, 'CUSTNO-7Q7Z', 'US'))
        self.assertEqual(conn.get_webhook_secret(), SECRET + 'h')

    def test_required_and_country_validation(self):
        url = reverse('integrations:distributor_provider_new', args=['ingram-xvantage'])
        r = self.client.post(url, {'name': 'I', 'client_id': 'a', 'client_secret': 'b'}, follow=True)
        self.assertContains(r, 'required: Ingram customer (reseller) number')
        r = self.client.post(url, {'name': 'I', 'client_id': 'a', 'client_secret': 'b',
                                   'customer_number': '1', 'country': 'USA'}, follow=True)
        self.assertContains(r, 'two-letter code')
        self.assertFalse(DistributorConnection.objects.filter(name='I').exists())

    def test_old_create_url_redirects(self):
        r = self.client.get(reverse('integrations:distributor_create'))
        self.assertRedirects(r, reverse('integrations:distributor_list'), fetch_redirect_response=False)
        r = self.client.get(reverse('integrations:distributor_create') + '?provider=pax8')
        self.assertRedirects(r, reverse('integrations:distributor_provider_new', args=['pax8']),
                             fetch_redirect_response=False)

    def test_non_admin_is_refused(self):
        self.client.force_login(self.plain)
        r = self.client.get(reverse('integrations:distributor_provider_new', args=['pax8']))
        self.assertIn(r.status_code, (302, 403))
        self.client.post(reverse('integrations:distributor_provider_new', args=['pax8']),
                         {'name': 'Nope', 'client_id': 'a', 'client_secret': 'b'})
        self.assertFalse(DistributorConnection.objects.filter(name='Nope').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PSAProviderScreenTests(_AdminCase):
    """Global view, platform administrator (superuser)."""

    def setUp(self):
        super().setUp()
        self.global_view()

    def _post(self, slug, **over):
        data = {'name': 'Desk', 'base_url': 'https://acme.syncromsp.com', 'sync_interval_minutes': 60,
                'owner': '', 'provider_type': 'zendesk'}
        data.update(over)
        return self.client.post(reverse('integrations:psa_provider_new', args=[slug]), data)

    def test_picker_has_one_tile_per_provider(self):
        PSAConnection.objects.create(organization=None, provider_type='itflow', name='Old ITFlow',
                                     base_url='https://it.example.test')
        r = self.client.get(reverse('integrations:psa_new'))
        self.assertEqual(r.status_code, 200)
        for spec in PSA.providers:
            self.assertContains(r, reverse('integrations:psa_provider_new', args=[spec.slug]))
        self.assertContains(r, 'Old ITFlow')

    def test_every_screen_shows_only_its_credentials(self):
        every = {f for spec in PSA.providers for f in spec.fields}
        for spec in PSA.providers:
            with self.subTest(provider=spec.key):
                body = self.client.get(reverse('integrations:psa_provider_new', args=[spec.slug])).content.decode()
                self.assertIn(f'Add {spec.label} connection', body)
                self.assertIn(f'name="provider_type" value="{spec.key}"', body)
                self.assertIn('type="hidden" name="provider_type"', body)
                for field in every:
                    if field in spec.fields:
                        self.assertIn(f'name="{field}"', body)
                    else:
                        self.assertNotIn(f'name="{field}"', body)
        # Fields no provider reads are on no screen.
        for unused in ('syncro_subdomain', 'fresh_domain', 'zendesk_subdomain', 'kaseya_api_secret',
                       'ranger_account_id'):
            self.assertNotIn(unused, every)

    def test_create_takes_the_provider_from_the_url(self):
        r = self._post('syncro', syncro_api_key='sk-1')
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn = PSAConnection.objects.get(name='Desk')
        self.assertEqual(conn.provider_type, 'syncro')
        self.assertEqual(conn.get_credentials()['api_key'], 'sk-1')

    def test_missing_credentials_are_refused(self):
        r = self._post('zendesk', base_url='https://acme.zendesk.com', zendesk_email='a@x.test')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'This field is required for Zendesk')
        self.assertFalse(PSAConnection.objects.filter(name='Desk').exists())

    def test_edit_opens_its_screen_keeps_secrets_and_unused_values(self):
        conn = PSAConnection(organization=None, provider_type='syncro', name='S',
                             base_url='https://acme.syncromsp.com')
        conn.set_credentials({'api_key': SECRET, 'subdomain': 'acme'})
        conn.save()
        url = reverse('integrations:integration_edit', args=[conn.pk])
        body = self.client.get(url).content.decode()
        self.assertIn('Edit Syncro connection', body)
        self.assertNotIn(SECRET, body)
        self.assertNotIn('name="zendesk_api_token"', body)
        r = self.client.post(url, {'name': 'S2', 'base_url': 'https://acme.syncromsp.com',
                                   'sync_interval_minutes': 60, 'provider_type': 'zendesk',
                                   'syncro_api_key': ''})
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.provider_type), ('S2', 'syncro'))
        self.assertEqual(conn.get_credentials(), {'api_key': SECRET, 'subdomain': 'acme'})

    def test_old_create_url_redirects(self):
        r = self.client.get(reverse('integrations:integration_create'))
        self.assertRedirects(r, reverse('integrations:psa_new'), fetch_redirect_response=False)
        r = self.client.get(reverse('integrations:integration_create') + '?provider=halo_psa')
        self.assertRedirects(r, reverse('integrations:psa_provider_new', args=['halo-psa']),
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(
            reverse('integrations:psa_provider_new', args=['nope'])).status_code, 404)

    def test_non_admin_is_refused(self):
        self.client.force_login(self.plain)
        for url in (reverse('integrations:psa_new'), reverse('integrations:psa_provider_new', args=['syncro'])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self._post('syncro', syncro_api_key='x')
        self.assertFalse(PSAConnection.objects.filter(name='Desk').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RMMProviderScreenTests(_AdminCase):
    """Global view, platform administrator (superuser)."""

    def setUp(self):
        super().setUp()
        self.global_view()

    def _data(self, **over):
        data = {'name': 'Agents', 'base_url': 'https://rmm.example.test', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'atera'}
        data.update(over)
        return data

    def test_picker_and_every_screen(self):
        r = self.client.get(reverse('integrations:rmm_new'))
        self.assertEqual(r.status_code, 200)
        every = {f for spec in RMM.providers for f in spec.fields}
        for spec in RMM.providers:
            with self.subTest(provider=spec.key):
                self.assertContains(r, reverse('integrations:rmm_provider_new', args=[spec.slug]))
                body = self.client.get(
                    reverse('integrations:rmm_provider_new', args=[spec.slug])).content.decode()
                self.assertIn(f'Add {spec.label} connection', body)
                self.assertIn(f'name="provider_type" value="{spec.key}"', body)
                for field in every:
                    self.assertEqual(f'name="{field}"' in body, field in spec.fields, field)
        self.assertNotIn('cwa_server', every, 'Automate reads the base URL, not a server field')

    def test_create_and_edit(self):
        url = reverse('integrations:rmm_provider_new', args=['tactical-rmm'])
        r = self.client.post(url, self._data(tactical_api_key=SECRET))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn = RMMConnection.objects.get(name='Agents')
        self.assertEqual(conn.provider_type, 'tactical_rmm')
        edit = reverse('integrations:rmm_edit', args=[conn.pk])
        body = self.client.get(edit).content.decode()
        self.assertIn('Edit Tactical RMM connection', body)
        self.assertNotIn(SECRET, body)
        r = self.client.post(edit, self._data(name='Agents 2', provider_type='datto_rmm', tactical_api_key=''))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.provider_type), ('Agents 2', 'tactical_rmm'))
        self.assertEqual(conn.get_credentials()['api_key'], SECRET)

    def test_automate_keeps_a_stored_server_value(self):
        conn = RMMConnection(organization=None, provider_type='connectwise_automate', name='CWA',
                             base_url='https://cwa.example.test', customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        conn.set_credentials({'server': 'https://cwa.example.test', 'username': 'u', 'password': SECRET})
        conn.save()
        r = self.client.post(reverse('integrations:rmm_edit', args=[conn.pk]),
                             self._data(name='CWA', base_url='https://cwa.example.test', cwa_username='u2'))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        creds = RMMConnection.objects.get(pk=conn.pk).get_credentials()
        self.assertEqual((creds['server'], creds['username'], creds['password']),
                         ('https://cwa.example.test', 'u2', SECRET))

    def test_validation_and_old_url(self):
        r = self.client.post(reverse('integrations:rmm_provider_new', args=['datto-rmm']),
                             self._data(datto_api_key='k'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'This field is required for Datto RMM')
        r = self.client.get(reverse('integrations:rmm_create'))
        self.assertRedirects(r, reverse('integrations:rmm_new'), fetch_redirect_response=False)

    def test_non_admin_is_refused(self):
        self.client.force_login(self.plain)
        for url in (reverse('integrations:rmm_new'), reverse('integrations:rmm_provider_new', args=['atera'])):
            self.assertIn(self.client.get(url).status_code, (302, 403), url)
        self.client.post(reverse('integrations:rmm_provider_new', args=['atera']),
                         self._data(atera_api_key='k'))
        self.assertFalse(RMMConnection.objects.filter(name='Agents').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WarrantyProviderScreenTests(_AdminCase):

    def test_picker_and_screens(self):
        body = self.client.get(reverse('integrations:warranty_list')).content.decode()
        for slug in ('dell', 'hp', 'lenovo', 'hpe', 'manual'):
            self.assertIn(reverse('integrations:warranty_provider_new', args=[slug]), body)
        self.assertNotIn('name="provider_type"', body, 'the shared inline Add form is gone')
        dell = self.client.get(reverse('integrations:warranty_provider_new', args=['dell'])).content.decode()
        self.assertIn('name="api_key"', dell)
        lenovo = self.client.get(reverse('integrations:warranty_provider_new', args=['lenovo'])).content.decode()
        self.assertIn('ClientID token', lenovo)
        self.assertNotIn('name="client_secret"', lenovo)
        self.assertNotIn('name="api_key"', lenovo)
        hpe = self.client.get(reverse('integrations:warranty_provider_new', args=['hpe'])).content.decode()
        self.assertIn('no credentials to store', hpe)

    def test_create_validate_edit(self):
        url = reverse('integrations:warranty_provider_new', args=['hp'])
        r = self.client.post(url, {'name': 'HP', 'client_id': 'cid'}, follow=True)
        self.assertContains(r, 'required: Client secret')
        r = self.client.post(url, {'name': 'HP', 'client_id': 'cid', 'client_secret': SECRET,
                                   'provider_type': 'dell', 'api_key': 'nope'})
        self.assertEqual(r.status_code, 302)
        conn = WarrantyConnection.objects.get(name='HP')
        self.assertEqual(conn.provider_type, 'hp')
        self.assertEqual(conn.get_credentials(), {'client_id': 'cid', 'client_secret': SECRET})
        body = self.client.get(reverse('integrations:warranty_edit', args=[conn.pk])).content.decode()
        self.assertIn('HP Inc. Warranty', body)
        self.assertNotIn(SECRET, body)

    def test_non_admin_is_refused(self):
        self.client.force_login(self.plain)
        r = self.client.get(reverse('integrations:warranty_provider_new', args=['dell']))
        self.assertIn(r.status_code, (302, 403))
        self.client.post(reverse('integrations:warranty_provider_new', args=['dell']), {'name': 'x'})
        self.assertFalse(WarrantyConnection.objects.exists())


# --- 113.15: provider screens for the one-provider settings pages ----------------------

import shutil  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from core.models import SystemSetting  # noqa: E402


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SmsProviderScreenTests(_AdminCase):
    """Settings → SMS Provider: one screen per provider (Twilio, Plivo, Vonage, Telnyx)."""

    def url(self, slug):
        return reverse('core:settings_sms_provider', args=[slug])

    def test_overview_has_a_tile_per_provider_and_no_credential_inputs(self):
        body = self.client.get(reverse('core:settings_sms')).content.decode()
        for slug in ('twilio', 'plivo', 'vonage', 'telnyx'):
            self.assertIn(self.url(slug), body)
        for name in ('sms_account_sid', 'sms_auth_token', 'sms_from_number', 'sms_provider'):
            self.assertNotIn(f'name="{name}"', body)
        self.assertIn('name="sms_enabled"', body)

    def test_each_screen_shows_only_its_fields(self):
        twilio = self.client.get(self.url('twilio')).content.decode()
        self.assertIn('Account SID', twilio)
        self.assertIn('name="sms_account_sid"', twilio)
        self.assertIn('Test Twilio credentials', twilio)
        self.assertNotIn('Telnyx', twilio)
        plivo = self.client.get(self.url('plivo')).content.decode()
        self.assertIn('Auth ID', plivo)
        self.assertNotIn('Account SID', plivo)
        self.assertNotIn('id="test-sms-btn"', plivo)
        vonage = self.client.get(self.url('vonage')).content.decode()
        self.assertIn('API secret', vonage)
        telnyx = self.client.get(self.url('telnyx'))
        self.assertEqual(telnyx.status_code, 200)
        self.assertNotContains(telnyx, 'name="sms_account_sid"')
        self.assertNotContains(telnyx, 'Account SID')
        self.assertContains(telnyx, 'name="sms_auth_token"')
        self.assertContains(telnyx, 'name="sms_from_number"')
        for slug in ('sinch', 'aws-sns', 'nope'):
            self.assertEqual(self.client.get(self.url(slug)).status_code, 404, slug)

    def test_saving_one_provider_keeps_what_it_does_not_use(self):
        s = SystemSetting.get_settings()
        s.sms_provider, s.sms_account_sid, s.sms_from_number = 'twilio', 'AC123', '+15550001111'
        s.sms_auth_token = SECRET
        s.save()
        # Telnyx has no account SID: switching keeps the stored SID, needs a new key.
        r = self.client.post(self.url('telnyx'), {'sms_auth_token': '', 'sms_from_number': '+15550002222'})
        self.assertEqual(SystemSetting.get_settings().sms_provider, 'twilio', 'a switch needs a new key')
        r = self.client.post(self.url('telnyx'), {'sms_auth_token': 'KEYtelnyx', 'sms_from_number': '+15550002222',
                                                  'sms_account_sid': 'ignored'})
        self.assertEqual(r.status_code, 302)
        s = SystemSetting.get_settings()
        self.assertEqual((s.sms_provider, s.sms_account_sid, s.sms_from_number, s.sms_auth_token),
                         ('telnyx', 'AC123', '+15550002222', 'KEYtelnyx'))
        # Saving the same provider again with a blank key keeps the stored key.
        self.client.post(self.url('telnyx'), {'sms_auth_token': '', 'sms_from_number': '+15550003333'})
        s = SystemSetting.get_settings()
        self.assertEqual((s.sms_auth_token, s.sms_from_number), ('KEYtelnyx', '+15550003333'))
        # The overview switch does not touch the credentials.
        self.client.post(reverse('core:settings_sms'), {'sms_enabled': 'on'})
        s = SystemSetting.get_settings()
        self.assertTrue(s.sms_enabled)
        self.assertEqual((s.sms_provider, s.sms_auth_token), ('telnyx', 'KEYtelnyx'))

    def test_validation_and_secret_never_rendered(self):
        self.client.post(self.url('twilio'), {'sms_account_sid': '', 'sms_auth_token': SECRET,
                                              'sms_from_number': '+15550001111'})
        self.assertNotEqual(SystemSetting.get_settings().sms_auth_token, SECRET, 'account SID required')
        self.client.post(self.url('twilio'), {'sms_account_sid': 'AC1', 'sms_auth_token': SECRET,
                                              'sms_from_number': '555-not-e164'})
        self.assertNotEqual(SystemSetting.get_settings().sms_auth_token, SECRET, 'E.164 required')
        self.client.post(self.url('twilio'), {'sms_account_sid': 'AC1', 'sms_auth_token': SECRET,
                                              'sms_from_number': '+15550001111'})
        self.assertEqual(SystemSetting.get_settings().sms_auth_token, SECRET)
        for url in (self.url('twilio'), reverse('core:settings_sms')):
            self.assertNotContains(self.client.get(url), SECRET)

    def test_server_text_is_escaped(self):
        s = SystemSetting.get_settings()
        s.sms_provider, s.sms_account_sid = 'twilio', '"><script>alert(1)</script>'
        s.save()
        body = self.client.get(self.url('twilio')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', body)
        self.assertIn('&lt;script&gt;', body)

    def test_non_superuser_is_refused(self):
        self.client.force_login(self.plain)
        for url in (reverse('core:settings_sms'), self.url('telnyx')):
            self.assertEqual(self.client.get(url).status_code, 302, url)
        self.client.post(self.url('telnyx'), {'sms_auth_token': 'x', 'sms_from_number': '+1555'})
        self.assertNotEqual(SystemSetting.get_settings().sms_provider, 'telnyx')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AiProviderScreenTests(_AdminCase):
    """Settings → AI & LLM: one screen per LLM provider; .env is a scratch file."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = self.tmp / '.env'
        self.env.write_text(f'LLM_PROVIDER=anthropic\nANTHROPIC_API_KEY={SECRET}\nCLAUDE_MODEL=claude-opus-5-5\n'
                            'OPENAI_MODEL=gpt-4-turbo\nMINIMAX_GROUP_ID=grp-1\nOTHER=keep\n')
        o = override_settings(BASE_DIR=self.tmp)
        o.enable()
        self.addCleanup(o.disable)
        for p in (mock.patch('subprocess.run', return_value=mock.Mock(stdout='', returncode=0)),
                  mock.patch('os.kill')):
            p.start()
            self.addCleanup(p.stop)

    def url(self, slug):
        return reverse('core:settings_ai_provider', args=[slug])

    def envd(self):
        return dict(line.split('=', 1) for line in self.env.read_text().splitlines() if '=' in line)

    def test_overview_has_tiles_and_no_provider_inputs(self):
        body = self.client.get(reverse('core:settings_ai')).content.decode()
        for slug in ('anthropic', 'moonshot', 'minimax', 'minimax-coding', 'openai', 'ollama'):
            self.assertIn(self.url(slug), body)
        for name in ('anthropic_api_key', 'claude_model', 'openai_api_key', 'minimax_group_id', 'ollama_base_url'):
            self.assertNotIn(f'name="{name}"', body)
        self.assertIn('name="llm_provider"', body)
        self.assertIn('name="google_maps_api_key"', body)
        self.assertNotIn(SECRET, body)

    def test_each_screen_shows_only_its_fields(self):
        own = {'anthropic': ('anthropic_api_key', 'claude_model'),
               'moonshot': ('moonshot_api_key', 'moonshot_model'),
               'minimax': ('minimax_api_key', 'minimax_group_id', 'minimax_model'),
               'minimax-coding': ('minimax_coding_api_key', 'minimax_coding_model'),
               'openai': ('openai_api_key', 'openai_model'),
               'ollama': ('ollama_base_url', 'ollama_model')}
        every = {f for fields in own.values() for f in fields} | {'llm_provider', 'google_maps_api_key'}
        for slug, fields in own.items():
            body = self.client.get(self.url(slug)).content.decode()
            for f in fields:
                self.assertIn(f'name="{f}"', body, slug)
            for f in every - set(fields):
                self.assertNotIn(f'name="{f}"', body, f'{slug}: {f}')
            self.assertNotIn(SECRET, body)
        self.assertEqual(self.client.get(self.url('nope')).status_code, 404)

    def test_saving_one_provider_keeps_the_others(self):
        self.client.post(self.url('openai'), {'openai_api_key': 'sk-openai-new', 'openai_model': 'gpt-4o'})
        env = self.envd()
        self.assertEqual(env['OPENAI_API_KEY'], 'sk-openai-new')
        self.assertEqual(env['OPENAI_MODEL'], 'gpt-4o')
        self.assertEqual(env['ANTHROPIC_API_KEY'], SECRET)
        self.assertEqual(env['CLAUDE_MODEL'], 'claude-opus-5-5')
        self.assertEqual(env['MINIMAX_GROUP_ID'], 'grp-1')
        self.assertEqual(env['LLM_PROVIDER'], 'anthropic', 'not made active unless asked')
        self.assertEqual(env['OTHER'], 'keep')
        # Fields of another provider posted to this screen are ignored.
        self.client.post(self.url('openai'), {'anthropic_api_key': 'sk-evil', 'claude_model': 'claude-sonnet-5-5'})
        env = self.envd()
        self.assertEqual((env['ANTHROPIC_API_KEY'], env['CLAUDE_MODEL']), (SECRET, 'claude-opus-5-5'))
        # The overview save keeps every provider's values.
        self.client.post(reverse('core:settings_ai'), {'llm_provider': 'openai', 'google_maps_api_key': ''})
        env = self.envd()
        self.assertEqual(env['LLM_PROVIDER'], 'openai')
        self.assertEqual((env['OPENAI_MODEL'], env['MINIMAX_GROUP_ID']), ('gpt-4o', 'grp-1'))

    def test_make_active_and_validation(self):
        self.client.post(self.url('moonshot'), {'moonshot_api_key': '', 'make_active': 'on'})
        self.assertEqual(self.envd()['LLM_PROVIDER'], 'anthropic', 'no key: not made active')
        self.client.post(self.url('moonshot'), {'moonshot_api_key': 'sk-moon', 'make_active': 'on'})
        self.assertEqual(self.envd()['LLM_PROVIDER'], 'moonshot')
        self.client.post(reverse('core:settings_ai'), {'llm_provider': 'nonsense\nDEBUG=1'})
        self.assertEqual(self.envd()['LLM_PROVIDER'], 'moonshot')
        self.client.post(self.url('anthropic'), {'claude_model': 'claude-x\nEVIL=1'})
        self.assertNotIn('EVIL', self.env.read_text())

    def test_server_text_is_escaped(self):
        self.env.write_text('MINIMAX_GROUP_ID="><script>alert(1)</script>\n')
        body = self.client.get(self.url('minimax')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', body)

    def test_non_superuser_is_refused(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('openai')).status_code, 302)
        self.client.post(self.url('openai'), {'openai_api_key': 'sk-x'})
        self.assertNotIn('sk-x', self.env.read_text())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TaxProviderScreenTests(_AdminCase):
    """Settings → Sales Tax: Avalara and TaxJar each on their own credentials screen."""

    def url(self, slug):
        return reverse('tax:provider_settings', args=[slug])

    def conn(self, key):
        from integrations.models import TaxConnection
        return TaxConnection.objects.filter(organization__isnull=True, provider_type=key).first()

    def test_overview_has_tiles_and_no_credential_inputs(self):
        body = self.client.get(reverse('tax:settings')).content.decode()
        self.assertIn(self.url('avalara'), body)
        self.assertIn(self.url('taxjar'), body)
        for name in ('avalara_account_id', 'avalara_license_key', 'avalara_company_code', 'taxjar_api_key'):
            self.assertNotIn(f'name="{name}"', body)

    def test_each_screen_shows_only_its_fields(self):
        ava = self.client.get(self.url('avalara')).content.decode()
        for name in ('avalara_account_id', 'avalara_license_key', 'avalara_company_code'):
            self.assertIn(f'name="{name}"', ava)
        self.assertNotIn('taxjar_api_key', ava)
        tj = self.client.get(self.url('taxjar')).content.decode()
        self.assertIn('name="taxjar_api_key"', tj)
        self.assertNotIn('avalara_', tj)
        self.assertEqual(self.client.get(self.url('manual')).status_code, 404)

    def test_saving_one_provider_keeps_the_other(self):
        r = self.client.post(self.url('taxjar'), {'taxjar_api_key': SECRET})
        self.assertEqual(r.status_code, 302)
        self.client.post(self.url('avalara'), {'avalara_account_id': '' , 'avalara_license_key': 'lk'})
        self.assertIsNone(self.conn('avalara'), 'missing required fields: nothing saved')
        self.client.post(self.url('avalara'), {'avalara_account_id': '1100', 'avalara_license_key': 'lk-secret',
                                               'avalara_company_code': 'DEFAULT'})
        self.assertEqual(self.conn('avalara').get_credentials(),
                         {'account_id': '1100', 'license_key': 'lk-secret', 'company_code': 'DEFAULT'})
        self.assertEqual(self.conn('taxjar').get_credentials()['api_key'], SECRET)
        # A blank secret keeps the stored one; the secret is never rendered.
        self.client.post(self.url('avalara'), {'avalara_account_id': '1100', 'avalara_license_key': '',
                                               'avalara_company_code': 'NEW'})
        creds = self.conn('avalara').get_credentials()
        self.assertEqual((creds['license_key'], creds['company_code']), ('lk-secret', 'NEW'))
        for url in (self.url('avalara'), self.url('taxjar'), reverse('tax:settings')):
            body = self.client.get(url).content.decode()
            self.assertNotIn('lk-secret', body)
            self.assertNotIn(SECRET, body)
        # The mode save links the provider's existing connection.
        self.client.post(reverse('tax:settings'), {'mode': 'avalara'})
        from tax.models import TaxSettings
        self.assertEqual(TaxSettings.objects.get(organization__isnull=True).connection, self.conn('avalara'))
        self.assertEqual(self.conn('taxjar').get_credentials()['api_key'], SECRET)

    def test_server_text_is_escaped(self):
        self.client.post(self.url('avalara'), {'avalara_account_id': '<script>alert(1)</script>',
                                               'avalara_license_key': 'k', 'avalara_company_code': 'C'})
        body = self.client.get(self.url('avalara')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', body)

    def test_permission_is_unchanged(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('taxjar')).status_code, 403)
        self.assertEqual(self.client.post(self.url('taxjar'), {'taxjar_api_key': 'x'}).status_code, 403)
        self.assertIsNone(self.conn('taxjar'))
