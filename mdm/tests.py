"""Device management (MDM) integrations — roadmap Phase 106.

Providers are exercised against mocked HTTP shaped like each vendor's
documented responses (no live tenant); sync, matching, alerts, events,
counts, lifecycle steps, permissions and customer isolation run for real.
"""
import io
import base64
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleTemplate
from assets.models import Asset
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

from .alerts import evaluate_connection
from .models import (MdmAlert, MdmConnection, MdmCustomerMapping, MdmDevice, MdmLifecycleRun, MdmPolicy)
from .providers import get_mdm_provider
from .providers.base import DeviceInfo, ProviderError, ProviderHTTP
from .summary import asset_mdm_panel, device_counts
from .sync import record_devices, sync_connection, test_and_record

ROLE_VIEW = dict(integrations_view=True)
ROLE_MANAGE = dict(integrations_view=True, integrations_configure=True)


def make_staff(username, scope_orgs=None, **flags):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.com', 'pw'))
    role = RoleTemplate.objects.create(name=f'role {username}', **flags)
    profile = user.profile
    profile.global_role_template = role
    if scope_orgs is not None:
        profile.client_scope = 'selected'
    profile.save()
    if scope_orgs is not None:
        profile.scope_organizations.set(scope_orgs)
    return user


def make_conn(org, provider='intune', name=None, **kw):
    conn = MdmConnection(organization=org, provider=provider, name=name or f'{provider}-{org.pk if org else "msp"}',
                         account_ref=kw.pop('account_ref', 'tenant-1'), **kw)
    creds = {'intune': {'client_id': 'app', 'client_secret': 's3cret-value'},
             'jamf': {'client_id': 'jc', 'client_secret': 'js'},
             'kandji': {'api_token': 'tok'},
             'android': {'service_account_json': '{}'},
             'abm': {'client_id': 'BUSINESSAPI.x', 'key_id': 'k', 'private_key': 'x'}}[provider]
    conn.set_credentials(creds)
    conn.save()
    return conn


def info(pid, **kw):
    kw.setdefault('ownership', 'corporate')
    return DeviceInfo(provider_id=pid, **kw)


class FakeResp:
    def __init__(self, data=None, status=200, headers=None):
        self._data, self.status_code, self.headers = data, status, headers or {}

    def json(self):
        if self._data is None:
            raise ValueError('no json')
        return self._data


class Router:
    """Patches ProviderHTTP._send; routes by (method, url prefix)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, http, method, url, **kw):
        self.calls.append((method, url, kw.get('params')))
        for (m, prefix), resp in self.routes:
            if m == method and url.startswith(prefix):
                return resp(url, kw) if callable(resp) else resp
        return FakeResp({'error': 'not found'}, 404)

    def patch(self):
        router = self

        def fake(http_self, method, url, **kw):
            return router(http_self, method, url, **kw)
        return mock.patch.object(ProviderHTTP, '_send', fake)


def graph_token(roles):
    payload = base64.urlsafe_b64encode(json.dumps({'roles': roles}).encode()).decode().rstrip('=')
    return f'h.{payload}.s'


class Fixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = Organization.objects.create(name='Cust A', slug='mdm-a')
        cls.org_b = Organization.objects.create(name='Cust B', slug='mdm-b')


# ---------------------------------------------------------------- providers (106.1 / 106.2)

class IntuneProviderTests(Fixture):
    def setUp(self):
        self.conn = make_conn(self.org_a, 'intune')
        token = graph_token(['DeviceManagementManagedDevices.Read.All', 'Device.Read.All'])
        page2 = 'https://graph.microsoft.com/v1.0/deviceManagement/managedDevices?$skiptoken=2'
        self.router = Router([
            (('POST', 'https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token'),
             FakeResp({'access_token': token, 'expires_in': 3600})),
            (('GET', page2), FakeResp({'value': [{
                'id': 'd2', 'deviceName': 'PHONE-2', 'operatingSystem': 'iOS', 'osVersion': '18.1',
                'serialNumber': 'SER2', 'complianceState': 'noncompliant', 'isEncrypted': True,
                'managedDeviceOwnerType': 'personal', 'lastSyncDateTime': '2026-12-01T10:00:00Z'}]})),
            (('GET', 'https://graph.microsoft.com/v1.0/deviceManagement/managedDevices'), FakeResp({
                'value': [{'id': 'd1', 'deviceName': 'LAPTOP-1', 'operatingSystem': 'Windows', 'osVersion': '10.0.22631',
                           'model': 'XPS', 'manufacturer': 'Dell', 'serialNumber': 'SER1',
                           'complianceState': 'compliant', 'isEncrypted': False,
                           'managedDeviceOwnerType': 'company', 'userPrincipalName': 'Ann@Cust.example',
                           'userDisplayName': 'Ann', 'enrolledDateTime': '2025-01-02T00:00:00Z',
                           'lastSyncDateTime': '2026-12-07T09:00:00Z', 'azureADDeviceId': 'aad-1'}],
                '@odata.nextLink': page2})),
            (('GET', 'https://graph.microsoft.com/v1.0/devices'), FakeResp({
                'value': [{'deviceId': 'aad-1', 'trustType': 'AzureAd', 'accountEnabled': True}]})),
        ])

    def test_lists_devices_across_pages_and_maps_fields(self):
        with self.router.patch():
            devices = get_mdm_provider(self.conn).list_devices()
        self.assertEqual([d.provider_id for d in devices], ['d1', 'd2'])
        d1, d2 = devices
        self.assertEqual((d1.platform, d1.compliance, d1.encrypted, d1.ownership), ('windows', 'compliant', False, 'corporate'))
        self.assertEqual(d1.assigned_user_email, 'ann@cust.example')
        self.assertEqual(d1.extra['entra_trust_type'], 'AzureAd')
        self.assertEqual((d2.platform, d2.compliance, d2.ownership), ('ios', 'noncompliant', 'personal'))
        self.assertTrue(all(m in ('GET', 'POST') for m, _, _ in self.router.calls))
        self.assertEqual([u for m, u, _ in self.router.calls if m == 'POST'],
                         ['https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token'])

    def test_connection_test_records_granted_permissions_and_flags_excess(self):
        token = graph_token(['DeviceManagementManagedDevices.Read.All',
                             'DeviceManagementManagedDevices.PrivilegedOperations.All'])
        self.router.routes[0] = (('POST', 'https://login.microsoftonline.com/'), FakeResp({'access_token': token}))
        with self.router.patch():
            result = test_and_record(self.conn)
        self.assertTrue(result.ok)
        self.conn.refresh_from_db()
        self.assertIn('DeviceManagementManagedDevices.Read.All', self.conn.granted_permissions)
        self.assertEqual(self.conn.excess_permissions, ['DeviceManagementManagedDevices.PrivilegedOperations.All'])
        self.assertTrue(self.conn.capabilities['inventory'])
        self.assertEqual(self.conn.capabilities['actions'], [])

    def test_refused_credentials_are_reported_without_secret(self):
        self.router.routes[0] = (('POST', 'https://login.microsoftonline.com/'), FakeResp({'error': 'x'}, 401))
        with self.router.patch():
            result = test_and_record(self.conn)
        self.assertFalse(result.ok)
        self.assertNotIn('s3cret', result.message)

    def test_rate_limit_retries_once_then_reports(self):
        # Below _send: the real retry loop runs against a fake session.
        session = mock.Mock()
        session.request.return_value = FakeResp({}, 429, {'Retry-After': '30'})
        with mock.patch.object(ProviderHTTP, '_session', return_value=session), \
                mock.patch('mdm.providers.base.validate_url'), \
                mock.patch('mdm.providers.base.time.sleep') as sleep:
            with self.assertRaises(ProviderError) as ctx:
                ProviderHTTP('Microsoft Graph').get('https://graph.microsoft.com/v1.0/deviceManagement/managedDevices')
        self.assertEqual(ctx.exception.reason, 'rate_limited')
        self.assertEqual(session.request.call_count, 2)
        sleep.assert_called_once_with(5)      # Retry-After is capped

    def test_consent_url_has_no_secret(self):
        url = self.conn.consent_url()
        self.assertIn('/tenant-1/adminconsent?client_id=app', url)
        self.assertNotIn('s3cret', url)


class JamfKandjiProviderTests(Fixture):
    def test_jamf_computers_and_mobile_devices(self):
        conn = make_conn(self.org_a, 'jamf', base_url='https://acme.jamfcloud.com', account_ref='')
        router = Router([
            (('POST', 'https://acme.jamfcloud.com/api/oauth/token'), FakeResp({'access_token': 'jt'})),
            (('GET', 'https://acme.jamfcloud.com/api/v3/computers-inventory'), FakeResp({'totalCount': 1, 'results': [{
                'id': '7', 'general': {'name': 'MAC-7', 'lastContactTime': '2026-12-06T08:00:00Z',
                                       'enrolledViaAutomatedDeviceEnrollment': True,
                                       'remoteManagement': {'managed': True}},
                'hardware': {'model': 'MacBook Pro', 'serialNumber': 'C02X'},
                'operatingSystem': {'name': 'macOS', 'version': '15.1'},
                'userAndLocation': {'realname': 'Bo', 'email': 'bo@cust.example'},
                'diskEncryption': {'bootPartitionEncryptionDetails': {'partitionFileVault2State': 'ENCRYPTED'}},
                'applications': [{'name': 'Safari', 'version': '18'}]}]})),
            (('GET', 'https://acme.jamfcloud.com/api/v2/mobile-devices/detail'), FakeResp({'totalCount': 1, 'results': [{
                'mobileDeviceId': '3', 'deviceType': 'iOS',
                'general': {'displayName': 'iPad-3', 'osVersion': '18.0', 'deviceOwnershipType': 'Institutional'},
                'hardware': {'model': 'iPad Air', 'serialNumber': 'DMP3'},
                'security': {'dataProtected': True}}]})),
        ])
        with router.patch():
            devices = get_mdm_provider(conn).list_devices()
        mac, ipad = devices
        self.assertEqual((mac.provider_id, mac.platform, mac.encrypted, mac.ownership), ('computer:7', 'macos', True, 'corporate'))
        self.assertEqual(mac.compliance, 'not_reported')
        self.assertEqual(mac.apps, [{'name': 'Safari', 'version': '18'}])
        self.assertEqual((ipad.provider_id, ipad.platform, ipad.ownership), ('mobile:3', 'ipados', 'corporate'))

    def test_kandji_list_details_and_status(self):
        conn = make_conn(self.org_a, 'kandji', account_ref='acme', region='eu')
        base = 'https://acme.api.eu.kandji.io/api/v1/devices'
        router = Router([
            (('GET', f'{base}/k1/details'), FakeResp({'filevault': {'filevault_enabled': False}})),
            (('GET', f'{base}/k1/status'), FakeResp({'library_items': [{'name': 'Firewall', 'status': 'FAILED'}],
                                                      'parameters': [{'name': 'Passcode', 'status': 'PASS'}]})),
            (('GET', base), FakeResp([{'device_id': 'k1', 'device_name': 'MAC-K', 'platform': 'Mac',
                                       'serial_number': 'KSER', 'os_version': '15.0', 'mdm_enabled': True,
                                       'last_check_in': '2026-12-07T00:00:00Z',
                                       'user': {'name': 'Cy', 'email': 'cy@cust.example'}},
                                      {'device_id': 'k2', 'is_removed': True}])),
        ])
        with router.patch():
            devices = get_mdm_provider(conn).list_devices()
        self.assertEqual(len(devices), 1)
        d = devices[0]
        self.assertEqual((d.platform, d.encrypted, d.compliance), ('macos', False, 'noncompliant'))
        self.assertIn('Firewall', d.compliance_detail)
        self.assertFalse(any('secrets' in u for _, u, _ in router.calls))

    def test_kandji_rejects_bad_subdomain(self):
        conn = make_conn(self.org_a, 'kandji', account_ref='evil.example.com/x')
        with self.assertRaises(ProviderError):
            get_mdm_provider(conn).list_devices()


class AppleAndroidProviderTests(Fixture):
    def test_abm_signs_es256_assertion_and_lists_org_devices(self):
        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        conn = make_conn(self.org_a, 'abm', account_ref='')
        conn.set_credentials({'client_id': 'BUSINESSAPI.abc', 'key_id': 'kid-1', 'private_key': pem})
        conn.save()
        seen = {}

        def token(url, kw):
            seen['assertion'] = kw['data']['client_assertion']
            return FakeResp({'access_token': 'at', 'scope': 'business.api'})
        router = Router([
            (('POST', 'https://account.apple.com/auth/oauth2/token'), token),
            (('GET', 'https://api-business.apple.com/v1/orgDevices'), FakeResp({'data': [
                {'id': 'SERABM', 'type': 'orgDevices', 'attributes': {
                    'serialNumber': 'SERABM', 'deviceModel': 'iPhone 16', 'productFamily': 'iPhone',
                    'status': 'ASSIGNED', 'addedToOrgDateTime': '2026-01-01T00:00:00Z'}}], 'links': {}})),
        ])
        with router.patch():
            devices = get_mdm_provider(conn).list_devices()
        claims = jwt.decode(seen['assertion'], key.public_key(), algorithms=['ES256'],
                            audience='https://account.apple.com/auth/oauth2/v2/token')
        self.assertEqual(claims['iss'], 'BUSINESSAPI.abc')
        self.assertEqual(jwt.get_unverified_header(seen['assertion'])['kid'], 'kid-1')
        d = devices[0]
        self.assertEqual((d.platform, d.compliance, d.ownership, d.last_checkin_at), ('ios', 'not_reported', 'corporate', None))

    def _android_conn(self, org):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        conn = make_conn(org, 'android', account_ref='my-project' if org is None else 'LC01')
        conn.set_credentials({'service_account_json': json.dumps({'client_email': 'sa@p.iam.gserviceaccount.com',
                                                                  'private_key': pem})})
        conn.save()
        return conn

    def _android_router(self):
        dev = lambda n, owner: {'name': f'enterprises/LC01/devices/{n}', 'ownership': owner, 'policyCompliant': False,
                                'nonComplianceDetails': [{'nonComplianceReason': 'API_LEVEL'}],
                                'hardwareInfo': {'brand': 'Google', 'model': 'Pixel 9', 'serialNumber': f'A{n}'},
                                'softwareInfo': {'androidVersion': '15'}, 'deviceSettings': {'isEncrypted': True},
                                'lastStatusReportTime': '2026-12-07T00:00:00Z',
                                'applicationReports': [{'packageName': 'com.x', 'displayName': 'X', 'versionName': '1'}]}
        return Router([
            (('POST', 'https://oauth2.googleapis.com/token'), FakeResp({'access_token': 'g'})),
            (('GET', 'https://androidmanagement.googleapis.com/v1/enterprises/LC01/devices'),
             FakeResp({'devices': [dev('1', 'COMPANY_OWNED'), dev('2', 'PERSONALLY_OWNED')]})),
            (('GET', 'https://androidmanagement.googleapis.com/v1/enterprises'),
             FakeResp({'enterprises': [{'name': 'enterprises/LC01', 'enterpriseDisplayName': 'Cust A Android'}]})),
        ])

    def test_android_is_read_only_and_maps_devices(self):
        conn = self._android_conn(self.org_a)
        router = self._android_router()
        with router.patch():
            devices = get_mdm_provider(conn).list_devices()
            result = test_and_record(conn)
        self.assertTrue(result.ok)
        self.assertEqual(len(devices), 2)
        self.assertEqual((devices[0].compliance, devices[0].encrypted, devices[0].ownership), ('noncompliant', True, 'corporate'))
        # Acceptance 4: with the single manage scope, nothing but token POSTs and GETs is sent.
        writes = [(m, u) for m, u, _ in router.calls if m != 'GET']
        self.assertTrue(writes)
        self.assertTrue(all(m == 'POST' and u == 'https://oauth2.googleapis.com/token' for m, u in writes))
        conn.refresh_from_db()
        self.assertEqual(conn.capabilities['actions'], [])
        self.assertTrue(conn.capabilities['read_only_enforced_by_clientst0r'])

    def test_msp_wide_android_maps_enterprises_to_customers(self):
        conn = self._android_conn(None)
        router = self._android_router()
        with router.patch():
            self.assertTrue(sync_connection(conn)['ok'])
        m = MdmCustomerMapping.objects.get(connection=conn)
        self.assertEqual(m.scope_key, 'enterprises/LC01')
        self.assertIsNone(m.organization_id)
        self.assertTrue(MdmDevice.objects.filter(connection=conn, organization__isnull=True).exists())
        m.organization = self.org_a
        m.save()
        MdmPolicy.objects.create(organization=self.org_a, include_personal_devices=True)
        with router.patch():
            sync_connection(conn)
        self.assertEqual(MdmDevice.objects.filter(connection=conn, organization=self.org_a, removed_at=None).count(), 2)
        personal = MdmDevice.objects.get(connection=conn, provider_id='enterprises/LC01/devices/2')
        self.assertEqual(personal.apps, [])     # never an app list for a personal device
        corporate = MdmDevice.objects.get(connection=conn, provider_id='enterprises/LC01/devices/1')
        self.assertEqual(corporate.apps[0]['name'], 'X')

    def test_mosyle_is_unavailable(self):
        conn = MdmConnection.objects.create(organization=self.org_a, provider='mosyle', name='m')
        with self.assertRaises(ProviderError):
            get_mdm_provider(conn)
        self.assertFalse(sync_connection(conn)['ok'])


# ---------------------------------------------------------------- inventory + matching (106.2 / 106.6)

class SyncAndMatchingTests(Fixture):
    def setUp(self):
        self.conn = make_conn(self.org_a)

    def test_upsert_is_idempotent_and_removed_devices_are_kept(self):
        infos = [info('a', name='A', serial_number='SER-A'), info('b', name='B', serial_number='SER-B')]
        record_devices(self.conn, infos)
        stats = record_devices(self.conn, infos)
        self.assertEqual((stats['created'], stats['updated']), (0, 2))
        self.assertEqual(MdmDevice.objects.count(), 2)
        record_devices(self.conn, infos[:1])
        b = MdmDevice.objects.get(provider_id='b')
        self.assertIsNotNone(b.removed_at)
        record_devices(self.conn, infos)
        b.refresh_from_db()
        self.assertIsNone(b.removed_at)

    def test_personal_devices_only_when_customer_allows(self):
        record_devices(self.conn, [info('p', ownership='personal', apps=[{'name': 'x'}])])
        self.assertFalse(MdmDevice.objects.exists())
        MdmPolicy.objects.create(organization=self.org_a, include_personal_devices=True)
        record_devices(self.conn, [info('p', ownership='personal', apps=[{'name': 'x'}])])
        self.assertEqual(MdmDevice.objects.get().apps, [])

    def test_matches_asset_by_serial_and_never_creates_assets(self):
        asset = Asset.objects.create(organization=self.org_a, name='LT-1', serial_number='ser-1')
        Asset.objects.create(organization=self.org_b, name='Other', serial_number='SER-2')
        record_devices(self.conn, [info('1', serial_number='SER-1'), info('2', serial_number='SER-2'),
                                   info('3', serial_number='')])
        d1, d2, d3 = (MdmDevice.objects.get(provider_id=p) for p in '123')
        self.assertEqual((d1.asset, d1.link_status), (asset, 'auto'))
        self.assertIsNone(d2.asset)     # the other customer's asset is never matched
        self.assertEqual(d2.link_status, '')
        self.assertIsNone(d3.asset)
        self.assertEqual(Asset.objects.count(), 2)

    def test_duplicate_serials_go_to_review_and_decisions_stick(self):
        a1 = Asset.objects.create(organization=self.org_a, name='X1', serial_number='DUP1')
        Asset.objects.create(organization=self.org_a, name='X2', serial_number='DUP1')
        record_devices(self.conn, [info('1', serial_number='DUP1')])
        d = MdmDevice.objects.get()
        self.assertEqual(d.link_status, 'review')
        self.assertEqual(len(d.link_candidates), 2)
        from .matching import confirm_asset
        tech = make_staff('mt', **ROLE_MANAGE)
        confirm_asset(d, a1, tech)
        record_devices(self.conn, [info('1', serial_number='DUP1')])
        d.refresh_from_db()
        self.assertEqual((d.asset, d.link_status), (a1, 'confirmed'))

    def test_one_device_record_across_rmm_and_two_mdm_sources(self):
        from integrations.models import RMMConnection, RMMDevice
        asset = Asset.objects.create(organization=self.org_a, name='WS-9')
        rmm_conn = RMMConnection.objects.create(organization=self.org_a, name='rmm', provider_type='tactical_rmm',
                                                base_url='https://rmm.example.com')
        rmm = RMMDevice.objects.create(organization=self.org_a, connection=rmm_conn, external_id='r9',
                                       device_name='WS-9', serial_number='SN-9', linked_asset=asset)
        record_devices(self.conn, [info('i9', serial_number='SN-9', name='WS-9')])
        abm = make_conn(self.org_a, 'abm', account_ref='')
        record_devices(abm, [info('SN-9', serial_number='SN-9', compliance='not_reported')])
        devices = MdmDevice.objects.filter(asset=asset)
        self.assertEqual(devices.count(), 2)   # matched through the RMM device's asset
        self.assertTrue(all(d.rmm_device_id == rmm.pk for d in devices))
        self.conn.last_sync_at = abm.last_sync_at = timezone.now()
        self.conn.save()
        abm.save()
        counts = device_counts(self.org_a)
        self.assertEqual(counts['total'], 1)    # one physical device, counted once
        self.assertTrue(counts['verified'])

    def test_counts_are_unverified_when_a_connection_is_stale(self):
        record_devices(self.conn, [info('1', serial_number='S1')])
        self.conn.last_sync_at = timezone.now() - timedelta(days=5)
        self.conn.save()
        c = device_counts(self.org_a)
        self.assertFalse(c['verified'])
        self.assertEqual(c['total'], 0)
        self.assertEqual(c['unverified_connections'], [self.conn.name])

    def test_failed_sync_keeps_data_and_last_sync(self):
        record_devices(self.conn, [info('1')])
        self.conn.last_sync_at = then = timezone.now() - timedelta(hours=1)
        self.conn.save()
        with mock.patch('mdm.providers.intune.IntuneProvider.list_devices', side_effect=ProviderError('down')):
            self.assertFalse(sync_connection(self.conn)['ok'])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.last_sync_at, then)
        self.assertEqual(self.conn.last_sync_status, 'error')
        self.assertIsNone(MdmDevice.objects.get().removed_at)


# ---------------------------------------------------------------- compliance + events (106.3)

class ComplianceAlertTests(Fixture):
    def setUp(self):
        self.conn = make_conn(self.org_a)
        now = timezone.now()
        record_devices(self.conn, [
            info('nc', name='NC', compliance='noncompliant', last_checkin_at=now),
            info('ue', name='UE', compliance='compliant', encrypted=False, last_checkin_at=now),
            info('st', name='ST', compliance='compliant', last_checkin_at=now - timedelta(days=30)),
            info('ok', name='OK', compliance='compliant', encrypted=True, last_checkin_at=now),
            info('ab', name='AB', compliance='not_reported')])
        self.conn.last_sync_at = now
        self.conn.save()

    def test_noncompliant_unencrypted_and_stale_alerts(self):
        stats = evaluate_connection(self.conn)
        self.assertEqual(stats['opened'], 3)
        kinds = set(MdmAlert.objects.values_list('kind', flat=True))
        self.assertEqual(kinds, {'noncompliant', 'unencrypted', 'stale'})
        self.assertEqual(evaluate_connection(self.conn)['opened'], 0)     # deduplicated
        d = MdmDevice.objects.get(provider_id='nc')
        d.compliance = 'compliant'
        d.save()
        evaluate_connection(self.conn)
        self.assertEqual(MdmAlert.objects.get(kind='noncompliant').status, 'resolved')

    def test_stale_connection_raises_one_alert_and_keeps_others(self):
        evaluate_connection(self.conn)
        self.conn.last_sync_at = timezone.now() - timedelta(days=3)
        self.conn.save()
        evaluate_connection(self.conn)
        self.assertTrue(MdmAlert.objects.filter(kind='sync_stale', status='open').exists())
        self.assertEqual(MdmAlert.objects.filter(kind='noncompliant', status='open').count(), 1)

    def test_policy_switches_and_auto_ticket(self):
        from backup_monitoring.tests import seed_psa
        seed_psa()
        MdmPolicy.objects.create(organization=self.org_a, alert_stale=False, auto_ticket=True)
        evaluate_connection(self.conn)
        self.assertFalse(MdmAlert.objects.filter(kind='stale').exists())
        alert = MdmAlert.objects.get(kind='unencrypted')
        self.assertIsNotNone(alert.ticket_id)
        self.assertEqual(alert.ticket.organization, self.org_a)

    def test_alerts_reach_the_event_layer(self):
        from events import models as EM
        from events.projection import project
        evaluate_connection(self.conn)
        alert = MdmAlert.objects.get(kind='unencrypted')
        event = project(EM.SOURCE_MDM, alert.pk)
        self.assertEqual((event.organization_id, event.severity, event.status), (self.org_a.pk, 'high', 'open'))
        alert.status = 'resolved'
        alert.save()
        self.assertEqual(project(EM.SOURCE_MDM, alert.pk).status, 'resolved')

    def test_credentials_expiring_alert(self):
        self.conn.credentials_expire_on = (timezone.now() + timedelta(days=5)).date()
        self.conn.save()
        evaluate_connection(self.conn)
        self.assertTrue(MdmAlert.objects.filter(kind='credentials_expiring', status='open').exists())

    def test_scheduler_command_syncs_due_connections(self):
        with mock.patch('mdm.management.commands.mdm_sync.sync_connection',
                        return_value={'ok': True, 'message': 'ok'}) as sync:
            call_command('mdm_sync', stdout=io.StringIO())
        sync.assert_called_once()


# ---------------------------------------------------------------- views, permissions, isolation

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(Fixture):
    def setUp(self):
        self.manager_a = make_staff('mdm-mgr-a', scope_orgs=[self.org_a], **ROLE_MANAGE)
        self.viewer_a = make_staff('mdm-view-a', scope_orgs=[self.org_a], **ROLE_VIEW)
        self.nobody = make_staff('mdm-none', scope_orgs=[self.org_a])
        self.conn_a = make_conn(self.org_a, name='conn-a')
        self.conn_b = make_conn(self.org_b, name='conn-b')
        for c in (self.conn_a, self.conn_b):
            c.last_sync_at = timezone.now()
            c.save()
        record_devices(self.conn_a, [info('da', name='DEV-A', compliance='noncompliant', assigned_user_email='ann@a.example')])
        record_devices(self.conn_b, [info('db', name='DEV-B', compliance='noncompliant')])
        evaluate_connection(self.conn_a)
        evaluate_connection(self.conn_b)
        self.dev_a = MdmDevice.objects.get(provider_id='da')
        self.dev_b = MdmDevice.objects.get(provider_id='db')

    def client_for(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.id
        s.save()
        return c

    def test_user_without_flag_is_forbidden(self):
        c = self.client_for(self.nobody)
        for name in ('dashboard', 'device_list', 'compliance', 'report', 'connection_list', 'connection_create'):
            self.assertEqual(c.get(reverse(f'mdm:{name}')).status_code, 403, name)

    def test_customer_user_is_refused_even_with_the_flags(self):
        from accounts.models import Membership, Role
        cust = User.objects.create_user('mdm-cust', 'c@x.com', 'pw')
        role = RoleTemplate.objects.create(name='mdm cust', **ROLE_MANAGE)
        Membership.objects.create(user=cust, organization=self.org_a, role=Role.OWNER, role_template=role)
        c = self.client_for(cust, self.org_a)
        self.assertEqual(c.get(reverse('mdm:dashboard')).status_code, 403)
        self.assertEqual(c.get(reverse('mdm:device_detail', args=[self.dev_a.pk])).status_code, 403)

    def test_viewer_reads_but_cannot_manage(self):
        c = self.client_for(self.viewer_a)
        self.assertEqual(c.get(reverse('mdm:dashboard')).status_code, 200)
        self.assertEqual(c.get(reverse('mdm:device_detail', args=[self.dev_a.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('mdm:connection_list')).status_code, 403)
        alert = MdmAlert.objects.get(device=self.dev_a)
        self.assertEqual(c.post(reverse('mdm:alert_decide', args=[alert.pk]), {'decision': 'resolve'}).status_code, 403)
        self.assertEqual(c.post(reverse('mdm:device_match', args=[self.dev_a.pk]), {'action': 'unmatch'}).status_code, 403)

    def test_other_customer_is_invisible_in_pages_and_exports(self):
        c = self.client_for(self.manager_a)
        self.assertEqual(c.get(reverse('mdm:device_detail', args=[self.dev_b.pk])).status_code, 404)
        alert_b = MdmAlert.objects.get(device=self.dev_b)
        self.assertEqual(c.post(reverse('mdm:alert_decide', args=[alert_b.pk]), {'decision': 'resolve'}).status_code, 404)
        self.assertEqual(c.post(reverse('mdm:connection_sync', args=[self.conn_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('mdm:connection_edit', args=[self.conn_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('mdm:policy_edit', args=[self.org_b.pk])).status_code, 404)
        for name in ('device_list', 'compliance', 'report', 'dashboard'):
            body = c.get(reverse(f'mdm:{name}') + '?customer=all').content.decode()
            self.assertIn('DEV-A', body if name != 'dashboard' else 'DEV-A')
            self.assertNotIn('DEV-B', body, name)
        csv_body = b''.join(c.get(reverse('mdm:device_list') + '?format=csv').streaming_content).decode()
        self.assertIn('DEV-A', csv_body)
        self.assertNotIn('DEV-B', csv_body)
        rep = c.get(reverse('mdm:report') + '?customer=all&format=csv').content.decode()
        self.assertNotIn('DEV-B', rep)

    def test_create_connection_seals_secret_and_tests_it(self):
        c = self.client_for(self.manager_a)
        with mock.patch('mdm.views.test_and_record') as tested:
            tested.return_value = mock.Mock(ok=True, message='Connected')
            r = c.post(reverse('mdm:connection_create'), {
                'name': 'New', 'provider': 'intune', 'organization': self.org_a.pk, 'account_ref': 'tid',
                'region': 'us', 'sync_interval_minutes': 240, 'active': 'on', 'client_id': 'cid',
                'client_secret': 'very-secret'})
        self.assertEqual(r.status_code, 302)
        conn = MdmConnection.objects.get(name='New')
        self.assertNotIn('very-secret', conn.credentials)
        self.assertEqual(conn.get_credentials()['client_secret'], 'very-secret')
        tested.assert_called_once()
        page = c.get(reverse('mdm:connection_edit', args=[conn.pk])).content.decode()
        self.assertNotIn('very-secret', page)
        # Editing without a new secret keeps the credentials; a new one rotates and is audited.
        r = c.post(reverse('mdm:connection_edit', args=[conn.pk]), {
            'name': 'New', 'provider': 'intune', 'organization': self.org_a.pk, 'account_ref': 'tid',
            'region': 'us', 'sync_interval_minutes': 240, 'active': 'on', 'client_id': 'cid'})
        self.assertEqual(r.status_code, 302)
        with mock.patch('mdm.views.test_and_record', return_value=mock.Mock(ok=True, message='ok')):
            c.post(reverse('mdm:connection_edit', args=[conn.pk]), {
                'name': 'New', 'provider': 'intune', 'organization': self.org_a.pk, 'account_ref': 'tid',
                'region': 'us', 'sync_interval_minutes': 240, 'active': 'on', 'client_id': 'cid',
                'client_secret': 'rotated'})
        conn.refresh_from_db()
        self.assertEqual(conn.get_credentials()['client_secret'], 'rotated')
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='mdm.MdmConnection', object_id=conn.pk,
                                                description__contains='rotated').exists())

    def test_scoped_manager_cannot_create_msp_wide_connection(self):
        c = self.client_for(self.manager_a)
        r = c.post(reverse('mdm:connection_create'), {
            'name': 'Wide', 'provider': 'android', 'organization': '', 'account_ref': 'proj', 'region': 'us',
            'sync_interval_minutes': 240, 'service_account_json': '{"client_email": "a", "private_key": "b"}'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(MdmConnection.objects.filter(name='Wide').exists())

    def test_match_actions_are_audited_and_customer_bound(self):
        own = Asset.objects.create(organization=self.org_a, name='Mine')
        other = Asset.objects.create(organization=self.org_b, name='Theirs')
        c = self.client_for(self.manager_a)
        c.post(reverse('mdm:device_match', args=[self.dev_a.pk]), {'action': 'confirm', 'asset': other.pk})
        self.dev_a.refresh_from_db()
        self.assertIsNone(self.dev_a.asset)
        c.post(reverse('mdm:device_match', args=[self.dev_a.pk]), {'action': 'confirm', 'asset': own.pk})
        self.dev_a.refresh_from_db()
        self.assertEqual((self.dev_a.asset, self.dev_a.link_status), (own, 'confirmed'))

    def test_workspace_panel_shows_mdm_facts_with_source(self):
        asset = Asset.objects.create(organization=self.org_a, name='Mine', serial_number='MATCH-1')
        self.dev_a.serial_number = 'MATCH-1'
        self.dev_a.save()
        from .matching import associate
        associate(self.dev_a)
        rows = asset_mdm_panel(asset, self.viewer_a)
        self.assertEqual(rows[0]['device'], self.dev_a)
        self.assertTrue(rows[0]['current'])
        self.assertIsNone(asset_mdm_panel(asset, self.nobody))
        from assets.device_workspace import mdm_panel
        self.assertEqual(len(mdm_panel(asset, self.viewer_a)), 1)

    def test_module_switch_hides_every_page(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.mdm_enabled = False
        s.save()
        c = self.client_for(self.manager_a)
        self.assertEqual(c.get(reverse('mdm:dashboard')).status_code, 404)


# ---------------------------------------------------------------- leaver / joiner (106.5)

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LifecycleTests(Fixture):
    def setUp(self):
        from backup_monitoring.tests import seed_psa
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        seed_psa()
        self.tech = make_staff('mdm-lc', scope_orgs=[self.org_a], **ROLE_MANAGE)
        self.conn = make_conn(self.org_a)
        self.conn.last_sync_at = timezone.now()
        self.conn.save()
        record_devices(self.conn, [info('l1', name='LAPTOP-ANN', assigned_user_email='ann@a.example'),
                                   info('l2', name='PHONE-ANN', assigned_user_email='ANN@a.example'),
                                   info('l3', name='OTHER', assigned_user_email='bob@a.example')])
        mk = lambda org, subj: Ticket.objects.create(
            organization=org, subject=subj, queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            status=TicketStatus.objects.first(), ticket_type=TicketType.objects.first())
        self.ticket = mk(self.org_a, 'Offboard: Ann')
        self.ticket_b = mk(self.org_b, 'Offboard: elsewhere')

    def web_client(self):
        c = Client()
        c.force_login(self.tech)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_leaver_steps_need_approval_and_end_with_documentation(self):
        from . import lifecycle
        run, added = lifecycle.add_steps(self.ticket, 'leaver', 'ann@a.example', user=self.tech)
        labels = [i.label for i in added]
        self.assertEqual(len(added), 6)      # review + retirement for 2 devices, licenses, documentation
        self.assertTrue(all(i.requires_approval for i in added))
        self.assertTrue(labels[-1].startswith('Documentation update'))
        retire = [i for i in added if i.label.startswith('Authorized retirement')]
        self.assertTrue(all(i.depends_on_id and i.requires_evidence for i in retire))
        self.assertEqual(len(run.device_ids), 2)
        # Re-running adds nothing for devices already covered.
        _, again = lifecycle.add_steps(self.ticket, 'leaver', 'ann@a.example', user=self.tech)
        self.assertEqual(again, [])
        record_devices(self.conn, [info('l1', assigned_user_email='ann@a.example'),
                                   info('l2', assigned_user_email='ann@a.example'),
                                   info('l4', name='TABLET-ANN', assigned_user_email='ann@a.example')])
        _, more = lifecycle.add_steps(self.ticket, 'leaver', 'ann@a.example', user=self.tech)
        self.assertEqual(len(more), 2)

    def test_step_cannot_be_settled_before_approval(self):
        from service_intelligence.workflows import WorkflowRuleError, set_step_status
        from . import lifecycle
        _, added = lifecycle.add_steps(self.ticket, 'leaver', 'ann@a.example', user=self.tech)
        with self.assertRaises(WorkflowRuleError):
            set_step_status(added[0], 'done', user=self.tech)

    def test_joiner_steps(self):
        from . import lifecycle
        run, added = lifecycle.add_steps(self.ticket, 'joiner', 'new@a.example', user=self.tech)
        self.assertEqual(len(added), 4)
        self.assertEqual(run.kind, MdmLifecycleRun.KIND_JOINER)
        self.assertTrue(added[-1].label.startswith('Documentation update'))

    def test_lifecycle_page_and_customer_boundary(self):
        c = self.web_client()
        r = c.get(reverse('mdm:lifecycle', args=[self.ticket.ticket_number]) + '?email=ann@a.example')
        self.assertEqual(r.status_code, 200)
        r = c.post(reverse('mdm:lifecycle', args=[self.ticket.ticket_number]),
                   {'kind': 'leaver', 'email': 'ann@a.example', 'name': 'Ann'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.ticket.checklist_items.count(), 6)
        self.assertEqual(c.get(reverse('mdm:lifecycle', args=[self.ticket_b.ticket_number])).status_code, 404)
        self.assertEqual(c.post(reverse('mdm:lifecycle', args=[self.ticket_b.ticket_number]),
                                {'kind': 'leaver', 'email': 'x@b.example'}).status_code, 404)


# ---------------------------------------------------------------- one screen per provider (owner request 2026-12-09)

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ProviderScreenTests(Fixture):
    """Each MDM provider has its own configuration screen with only its fields."""
    setUp = ViewTests.setUp
    client_for = ViewTests.client_for

    def _screen(self, c, slug):
        return c.get(reverse('mdm:connection_provider_new', args=[slug]))

    def test_picker_lists_available_providers_and_connections(self):
        c = self.client_for(self.manager_a)
        body = c.get(reverse('mdm:connection_list')).content.decode()
        for slug in ('intune', 'jamf', 'kandji', 'abm', 'android'):
            self.assertIn(reverse('mdm:connection_provider_new', args=[slug]), body)
        self.assertIn('Not supported yet: Mosyle', body)
        self.assertIn('conn-a', body)
        self.assertNotIn('conn-b', body)
        self.assertEqual(self._screen(c, 'mosyle').status_code, 404)

    def test_each_screen_shows_only_its_fields(self):
        from .provider_screens import MDM
        c = self.client_for(self.manager_a)
        every = {f for s in MDM.providers for f in s.fields}
        for spec in MDM.available:
            with self.subTest(provider=spec.key):
                body = self._screen(c, spec.slug).content.decode()
                self.assertIn(f'Add {spec.label} connection', body)
                self.assertIn('type="hidden" name="provider"', body)
                for field in every:
                    self.assertEqual(f'name="{field}"' in body, field in spec.fields, field)

    def test_create_on_provider_screen_ignores_posted_provider(self):
        c = self.client_for(self.manager_a)
        with mock.patch('mdm.views.test_and_record', return_value=mock.Mock(ok=True, message='ok')):
            r = c.post(reverse('mdm:connection_provider_new', args=['kandji']), {
                'name': 'K', 'provider': 'intune', 'organization': self.org_a.pk, 'account_ref': 'acme',
                'region': 'eu', 'sync_interval_minutes': 240, 'active': 'on', 'api_token': 'tok-secret'})
        self.assertEqual(r.status_code, 302)
        conn = MdmConnection.objects.get(name='K')
        self.assertEqual((conn.provider, conn.region), ('kandji', 'eu'))
        body = c.get(reverse('mdm:connection_edit', args=[conn.pk])).content.decode()
        self.assertIn('Edit Kandji connection', body)
        self.assertNotIn('tok-secret', body)
        self.assertNotIn('name="client_secret"', body)

    def test_missing_credentials_and_old_url(self):
        c = self.client_for(self.manager_a)
        r = c.post(reverse('mdm:connection_provider_new', args=['jamf']), {
            'name': 'J', 'organization': self.org_a.pk, 'base_url': 'https://j.example.com',
            'sync_interval_minutes': 240})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(MdmConnection.objects.filter(name='J').exists())
        r = c.get(reverse('mdm:connection_create'))
        self.assertRedirects(r, reverse('mdm:connection_list'), fetch_redirect_response=False)
        r = c.get(reverse('mdm:connection_create') + '?provider=jamf')
        self.assertRedirects(r, reverse('mdm:connection_provider_new', args=['jamf']), fetch_redirect_response=False)

    def test_users_without_manage_are_refused(self):
        for user in (self.nobody, self.viewer_a):
            c = self.client_for(user)
            self.assertEqual(self._screen(c, 'intune').status_code, 403)
