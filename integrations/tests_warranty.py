"""73.5 Warranty consolidation: one lookup path, one credential store."""
import importlib
from datetime import date
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import RoleTemplate
from assets.models import Asset
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

from .models import WarrantyConnection
from .warranty_lookup import check_all, connection_for, lookup_asset, vendor_for


def _resp(status, data):
    m = mock.Mock(status_code=status)
    m.json.return_value = data
    return m


def make_conn(vendor, org=None, **creds):
    c = WarrantyConnection(organization=org, provider_type=vendor, name=f'{vendor}-{org.pk if org else "p"}')
    c.set_credentials(creds)
    c.save()
    return c


class VendorRoutingTests(TestCase):
    def test_manufacturer_to_vendor(self):
        cases = {'Dell Inc.': 'dell', 'Alienware': 'dell', 'HP': 'hp', 'HP Inc.': 'hp', 'Hewlett-Packard': 'hp',
                 'Hewlett Packard Enterprise': 'hpe', 'HPE': 'hpe', 'LENOVO': 'lenovo', 'ThinkPad': 'lenovo',
                 'Apple': None, 'Ship Corp': None, '': None}
        for mfr, vendor in cases.items():
            self.assertEqual(vendor_for(mfr), vendor, mfr)

    def test_customer_connection_preferred_then_platform(self):
        org, other = Organization.objects.create(name='A', slug='a'), Organization.objects.create(name='B', slug='b')
        platform = make_conn('dell', None, api_key='k')
        own = make_conn('dell', org, api_key='k2')
        self.assertEqual(connection_for('dell', org.pk), own)
        self.assertEqual(connection_for('dell', other.pk), platform)
        own.is_active = False
        own.save()
        self.assertEqual(connection_for('dell', org.pk), platform)
        self.assertIsNone(connection_for('lenovo', org.pk))


class AdapterTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='W', slug='w')

    def test_dell_oauth_then_entitlements(self):
        from .providers.warranty import get_warranty_provider
        p = get_warranty_provider(make_conn('dell', self.org, client_id='i', client_secret='s'))
        calls = []

        def fake(method, url, timeout=None, **kw):
            calls.append((method, url, timeout, kw))
            if url.endswith('/token'):
                return _resp(200, {'access_token': 'T'})
            return _resp(200, [{'entitlements': [
                {'endDate': '2027-03-01T00:00:00Z', 'serviceLevelDescription': 'ProSupport'},
                {'endDate': '2026-01-01T00:00:00Z', 'serviceLevelDescription': 'Basic'}]}])
        with mock.patch.object(p.session, 'request', side_effect=fake):
            out = p.lookup_warranty('ABC123')
        self.assertTrue(out['success'])
        self.assertEqual(out['expires_on'], date(2027, 3, 1))
        self.assertEqual(out['service_level'], 'Basic, ProSupport')
        self.assertEqual(calls[1][3]['headers']['Authorization'], 'Bearer T')
        self.assertEqual(calls[1][3]['params'], {'servicetags': 'ABC123'})
        self.assertTrue(all(c[2] and c[2] <= 30 for c in calls))

    def test_dell_legacy_api_key(self):
        from .providers.warranty import get_warranty_provider
        p = get_warranty_provider(make_conn('dell', self.org, api_key='K'))
        with mock.patch.object(p.session, 'request', return_value=_resp(200, [])) as r:
            out = p.lookup_warranty('X')
        self.assertTrue(out['success'])
        self.assertEqual(r.call_args.kwargs['headers']['apikey'], 'K')

    def test_hp_and_lenovo(self):
        from .providers.warranty import get_warranty_provider
        hp = get_warranty_provider(make_conn('hp', self.org, client_id='i', client_secret='s'))
        with mock.patch.object(hp.session, 'request', side_effect=[
                _resp(200, {'access_token': 'T'}),
                _resp(200, {'offers': [{'endDate': '2028-05-05', 'offerDescription': 'Care Pack'}]})]):
            out = hp.lookup_warranty('5CG1')
        self.assertEqual((out['expires_on'], out['service_level']), (date(2028, 5, 5), 'Care Pack'))
        le = get_warranty_provider(make_conn('lenovo', self.org, client_id='CID'))
        with mock.patch.object(le.session, 'request', return_value=_resp(200, {
                'Serial': 'PF1', 'Warranty': [{'Name': 'Depot', 'End': '2026-12-31T00:00:00'}]})) as r:
            out = le.lookup_warranty('PF1')
        self.assertEqual(out['expires_on'], date(2026, 12, 31))
        self.assertEqual(r.call_args.kwargs['headers']['ClientID'], 'CID')
        self.assertEqual(r.call_args.kwargs['params'], {'Serial': 'PF1'})

    def test_http_and_network_failures_are_safe_messages(self):
        import requests
        from .providers.warranty import get_warranty_provider
        p = get_warranty_provider(make_conn('lenovo', self.org, client_id='CID'))
        with mock.patch.object(p.session, 'request', return_value=_resp(503, {})):
            self.assertEqual(p.lookup_warranty('X')['error'], 'Lenovo returned HTTP 503.')
        with mock.patch.object(p.session, 'request', side_effect=requests.ConnectTimeout('secret host detail')):
            err = p.lookup_warranty('X')['error']
        self.assertIn('ConnectTimeout', err)
        self.assertNotIn('secret', err)


class LookupPathTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='W', slug='w')
        self.conn = make_conn('lenovo', None, client_id='CID')
        self.asset = Asset.objects.create(organization=self.org, name='Laptop', asset_type='laptop',
                                          manufacturer='Lenovo', serial_number='PF1')

    def test_lookup_asset_stores_result_and_records_connection(self):
        with mock.patch('requests.Session.request', return_value=_resp(200, {
                'Warranty': [{'Name': 'Onsite', 'End': '2027-01-02'}]})):
            out = lookup_asset(self.asset)
        self.assertEqual(out['state'], 'updated')
        self.asset.refresh_from_db()
        self.assertEqual((self.asset.warranty_expiry, self.asset.warranty_status), (date(2027, 1, 2), 'Onsite'))
        self.conn.refresh_from_db()
        self.assertIsNotNone(self.conn.last_lookup_at)
        self.assertEqual(self.conn.last_error, '')

    def test_failed_lookup_leaves_asset_and_records_error(self):
        with mock.patch('requests.Session.request', return_value=_resp(401, {})):
            out = lookup_asset(self.asset)
        self.assertEqual(out['state'], 'error')
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.warranty_checked_at)
        self.conn.refresh_from_db()
        self.assertIn('HTTP 401', self.conn.last_error)

    def test_scheduler_service_uses_the_same_path(self):
        from assets.health import WarrantyCheckService
        Asset.objects.create(organization=self.org, name='Phone', asset_type='phone', manufacturer='Lenovo',
                             serial_number='Z')   # not a warranty type
        with mock.patch('integrations.warranty_lookup.lookup_asset',
                        return_value={'state': 'updated', 'message': '', 'result': {}}) as m:
            self.assertEqual(WarrantyCheckService().check_all(), 1)
        m.assert_called_once()
        with mock.patch('integrations.warranty_lookup.lookup_asset',
                        return_value={'state': 'skipped', 'message': '', 'result': None}):
            self.assertEqual(check_all(), {'updated': 0, 'error': 0, 'skipped': 1})

    def test_settings_credentials_are_not_read_any_more(self):
        s = SystemSetting.get_settings()
        s.dell_api_key = 'still-here'
        s.save()
        dell = Asset.objects.create(organization=self.org, name='D', asset_type='desktop', manufacturer='Dell',
                                    serial_number='D1')
        out = lookup_asset(dell)
        self.assertEqual(out['state'], 'skipped')
        self.assertIn('No active DELL warranty connection', out['message'])


class SettingsMigrationTests(TestCase):
    def test_settings_credentials_move_to_platform_connections(self):
        mig = importlib.import_module('integrations.migrations.0047_warranty_single_store')
        s = SystemSetting.get_settings()
        # A long key: a two-letter one can appear in random base64 ciphertext by chance.
        s.dell_api_key, s.hp_client_id, s.hp_client_secret = 'dell-key-not-in-ciphertext', 'hid', 'hsec'
        s.save()
        make_conn('hp', None, client_id='existing')   # already has a platform HP connection
        mig.move_settings_credentials(django_apps, None)
        dell = WarrantyConnection.objects.get(provider_type='dell')
        self.assertIsNone(dell.organization)
        self.assertEqual(dell.get_credentials(), {'api_key': 'dell-key-not-in-ciphertext'})
        self.assertNotIn('dell-key-not-in-ciphertext', dell.encrypted_credentials)
        self.assertEqual(WarrantyConnection.objects.filter(provider_type='hp').count(), 1)
        s = SystemSetting.get_settings()
        s.refresh_from_db()
        self.assertEqual(s.dell_api_key, '')          # moved: one copy only
        self.assertEqual(s.hp_client_secret, 'hsec')  # not moved: kept, nothing lost
        self.assertFalse(WarrantyConnection.objects.filter(provider_type='lenovo').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WarrantyViewTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='W', slug='w')
        self.other = Organization.objects.create(name='O', slug='o')
        # An MSP administrator: User Type Staff with an explicit global role
        # that configures integrations (the Django staff flag alone is no
        # grant since 117.3).
        from accounts.models import RoleTemplate
        self.admin = _make_msp_tech(User.objects.create_user('wadmin', 'a@x.com', 'pw', is_staff=True),
                                    global_role=RoleTemplate.objects.create(
                                        name='Warranty admin', integrations_configure=True,
                                        integrations_view=True))
        self.plain = _make_msp_tech(User.objects.create_user('wplain', 'p@x.com', 'pw'))

    def test_staff_create_test_edit_delete(self):
        from audit.models import AuditLog
        c = Client()
        c.force_login(self.admin)
        r = c.post('/integrations/warranty/', {'provider_type': 'lenovo', 'name': 'Lenovo MSP', 'organization': '',
                                               'client_id': 'CID', 'client_secret': 'ignored'})
        self.assertEqual(r.status_code, 302)
        conn = WarrantyConnection.objects.get()
        self.assertEqual(conn.get_credentials(), {'client_id': 'CID'})   # only the vendor's fields kept
        self.assertTrue(AuditLog.objects.filter(object_type='integrations.WarrantyConnection').exists())
        page = c.get('/integrations/warranty/').content.decode()
        self.assertIn('Lenovo MSP', page)
        self.assertNotIn('CID', page)
        with mock.patch('requests.Session.request', return_value=_resp(200, {'Warranty': []})):
            r = c.post(f'/integrations/warranty/{conn.pk}/test/', {'serial': 'PF1'})
        self.assertEqual(r.status_code, 302)
        c.post(f'/integrations/warranty/{conn.pk}/edit/', {'name': 'Lenovo 2', 'is_active': 'on', 'client_id': ''})
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.get_credentials()), ('Lenovo 2', {'client_id': 'CID'}))
        c.post(f'/integrations/warranty/{conn.pk}/delete/')
        self.assertFalse(WarrantyConnection.objects.exists())

    def test_non_django_staff_refused(self):
        c = Client()
        c.force_login(self.plain)
        r = c.post('/integrations/warranty/', {'provider_type': 'dell', 'name': 'x'})
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(WarrantyConnection.objects.exists())

    def _scoped_tech(self, **flags):
        user = _make_msp_tech(User.objects.create_user('scoped', 's@x.com', 'pw'))
        role = RoleTemplate.objects.create(name='scoped-role', assets_view=True, **flags)
        profile = user.profile
        profile.global_role_template = role
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([self.org])
        return user

    def test_asset_check_permission_and_boundary(self):
        make_conn('lenovo', None, client_id='CID')
        mine = Asset.objects.create(organization=self.org, name='L', asset_type='laptop', manufacturer='Lenovo',
                                    serial_number='PF1')
        theirs = Asset.objects.create(organization=self.other, name='L2', asset_type='laptop',
                                      manufacturer='Lenovo', serial_number='PF2')
        c = Client()
        c.force_login(self._scoped_tech(assets_edit=True))
        with mock.patch('requests.Session.request', return_value=_resp(200, {
                'Warranty': [{'End': '2029-01-01'}]})):
            r = c.post(f'/assets/{mine.pk}/warranty/check/')
            self.assertEqual(r.status_code, 302)
            self.assertEqual(c.post(f'/assets/{theirs.pk}/warranty/check/').status_code, 404)
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual(mine.warranty_expiry, date(2029, 1, 1))
        self.assertIsNone(theirs.warranty_expiry)

    def test_asset_check_needs_edit(self):
        mine = Asset.objects.create(organization=self.org, name='L', asset_type='laptop', manufacturer='Lenovo',
                                    serial_number='PF1')
        c = Client()
        c.force_login(self._scoped_tech())
        self.assertEqual(c.post(f'/assets/{mine.pk}/warranty/check/').status_code, 403)
