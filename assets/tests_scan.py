"""Phase 21.3 / 21.4 / 21.5: scan an asset label (barcode, QR, NFC or typed) and
resolve it to assets inside the technician's customer scope, on the server."""
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings
from django.http import HttpResponse
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Asset
from assets.scan_views import _mac_forms, clean_codes
from core.models import Organization
from core.permissions_policy import allow_browser_features

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def _staff(user, scope_orgs=None):
    from accounts.models import UserProfile, UserType
    try:
        profile = user.profile
    except UserProfile.DoesNotExist:
        profile = UserProfile.objects.create(user=user)
    profile.user_type = UserType.STAFF
    if profile.global_role_template_id is None:
        from accounts.testing import full_access_role   # explicit grant (117.1)
        profile.global_role_template = full_access_role()
    if scope_orgs is not None:
        profile.client_scope = 'selected'
    profile.save()
    if scope_orgs is not None:
        profile.scope_organizations.set(scope_orgs)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AssetScanResolveTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Scan Co', slug='scan-co')
        cls.other = Organization.objects.create(name='Elsewhere Ltd', slug='elsewhere')
        cls.laptop = Asset.objects.create(organization=cls.org, name='Reception laptop', asset_type='laptop',
                                          asset_tag='MSP-00042', serial_number='5CG1234XYZ',
                                          mac_address='00:11:22:33:44:55', ip_address='10.0.0.15')
        cls.foreign = Asset.objects.create(organization=cls.other, name='Their server', asset_type='server',
                                           asset_tag='MSP-00099', serial_number='SECRET-SN-1')
        cls.tech = _staff(User.objects.create_user('scan_tech', 't@msp.test', 'pw-scan-123'), [cls.org])
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.EDITOR, is_active=True)
        cls.customer = User.objects.create_user('scan_cust', 'c@scan.test', 'pw-scan-123')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def _resolve(self, user, *codes, **extra):
        q = {'code': list(codes)}
        q.update(extra)
        return self._client(user).get(reverse('assets:asset_scan_resolve'), q)

    def _ids(self, resp):
        self.assertEqual(resp.status_code, 200)
        return [r['id'] for r in resp.json()['results']]

    def test_scanner_page_opens_camera_for_this_origin_only(self):
        r = self._client(self.tech).get(reverse('assets:asset_scan'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-scan-camera', html)
        self.assertIn('data-scan-nfc', html)
        self.assertIn('id="asset-scan-code"', html)
        self.assertIn('js/asset_scan.js', html)
        self.assertIn('camera=(self)', r['Permissions-Policy'])
        self.assertIn('microphone=()', r['Permissions-Policy'])

    def test_other_pages_keep_the_camera_off(self):
        r = self._client(self.tech).get(reverse('assets:asset_list'))
        self.assertIn('camera=()', r.get('Permissions-Policy', 'camera=()'))

    def test_barcode_asset_tag_and_serial(self):
        self.assertEqual(self._ids(self._resolve(self.tech, 'msp-00042', source='camera')), [self.laptop.pk])
        resp = self._resolve(self.tech, '5CG1234XYZ')
        self.assertEqual(resp.json()['results'][0]['matched_on'], 'serial number')
        self.assertIn(f'?asset={self.laptop.pk}', resp.json()['results'][0]['new_ticket_url'])

    def test_qr_with_the_asset_link(self):
        url = f'https://msp.example/assets/{self.laptop.pk}/'
        self.assertEqual(self._ids(self._resolve(self.tech, url)), [self.laptop.pk])

    def test_mac_in_any_notation_and_ip(self):
        self.assertEqual(self._ids(self._resolve(self.tech, '001122334455')), [self.laptop.pk])
        self.assertEqual(self._ids(self._resolve(self.tech, '00-11-22-33-44-55')), [self.laptop.pk])
        self.assertEqual(self._ids(self._resolve(self.tech, '10.0.0.15')), [self.laptop.pk])

    def test_nfc_records_and_serial_are_tried_together(self):
        resp = self._resolve(self.tech, 'unknown-text', '04:a2:3b:11:22:80', 'MSP-00042', source='nfc')
        self.assertEqual(self._ids(resp), [self.laptop.pk])
        self.assertEqual(resp.json()['source'], 'nfc')

    def test_partial_tag_when_nothing_exact(self):
        self.assertEqual(self._ids(self._resolve(self.tech, '00042')), [self.laptop.pk])

    def test_out_of_scope_customer_is_never_returned(self):
        for code in ('MSP-00099', 'SECRET-SN-1', f'/assets/{self.foreign.pk}/', '00099', 'Their server'):
            self.assertEqual(self._ids(self._resolve(self.tech, code)), [], code)

    def test_unscoped_tech_reaches_every_customer(self):
        wide = _staff(User.objects.create_user('scan_wide', 'w@msp.test', 'pw-scan-123'))
        self.assertEqual(self._ids(self._resolve(wide, 'MSP-00099')), [self.foreign.pk])

    def test_customer_users_are_refused(self):
        self.assertEqual(self._resolve(self.customer, 'MSP-00042').status_code, 403)
        self.assertEqual(self._client(self.customer).get(reverse('assets:asset_scan')).status_code, 403)

    def test_anonymous_is_sent_to_sign_in(self):
        r = Client().get(reverse('assets:asset_scan_resolve'), {'code': 'MSP-00042'})
        self.assertEqual(r.status_code, 302)

    def test_empty_code_is_a_bad_request(self):
        self.assertEqual(self._resolve(self.tech, '   ').status_code, 400)

    def test_code_cleaning_and_mac_forms(self):
        self.assertEqual(clean_codes([' a ', 'a', '', 'b'] + [str(i) for i in range(10)]), ['a', 'b', '0', '1', '2'])
        self.assertEqual(len(clean_codes(['x' * 900])[0]), 500)
        self.assertIn('00:11:22:33:44:55', _mac_forms('0011.2233.4455'))
        self.assertEqual(_mac_forms('MSP-00042'), [])


class PermissionsPolicyOptInTests(TestCase):

    def test_only_known_features(self):
        with self.assertRaises(ValueError):
            allow_browser_features('usb')

    def test_middleware_turns_on_only_the_opted_in_feature(self):
        from core.security_headers_middleware import SecurityHeadersMiddleware

        @allow_browser_features('geolocation')
        def view(request):
            return HttpResponse('ok')
        mw = SecurityHeadersMiddleware(view)
        header = mw(RequestFactory().get('/'))['Permissions-Policy']
        self.assertIn('geolocation=(self)', header)
        self.assertIn('camera=()', header)
        self.assertIn('microphone=()', header)
        plain = SecurityHeadersMiddleware(lambda r: HttpResponse('ok'))(RequestFactory().get('/'))
        self.assertIn('geolocation=()', plain['Permissions-Policy'])
