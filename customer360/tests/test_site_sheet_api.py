"""116.13 site sheet for the mobile app and the REST API; 116.14 / 116.25
read-only endpoints for infrastructure records and field provenance."""
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey, APIKeyScope
from api_mobile.models import MobileAuthToken
from assets.models import Asset, Contact, Relationship
from core.models import Organization
from customer360.api_sites import SITE_ROUTES
from customer360.models import (DHCPScope, DirectoryEnvironment, FieldProvenance, HAGroup, LocationFacility,
                                VPNConnection)
from locations.models import Location
from monitoring.models import Rack
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRET = 'Keypad-9931-Never-Shown'
USERNAME = 'keypad-user-never-shown'
NO_THROTTLE_REST = dict(django_settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[])


def _tech(username, org, template=None, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=template)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REST_FRAMEWORK=NO_THROTTLE_REST)
class SiteSheetAPIBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Sheet', slug='acme-c360sheet')
        cls.other = Organization.objects.create(name='Globex Sheet', slug='globex-c360sheet')
        cls.tech = _tech('c360sheet-tech', cls.org)
        cls.outsider = _tech('c360sheet-out', cls.other)
        cls.customer = User.objects.create_user('c360sheet-cust', 'sc@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)
        cls.loc = Location.objects.create(organization=cls.org, name='HQ', street_address='1 Main St',
                                          city='Springfield', postal_code='1', phone='555-0100')
        cls.other_loc = Location.objects.create(organization=cls.other, name='Plant', street_address='9 Mill',
                                                city='Ogden', postal_code='2')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Olga', last_name='Onsite',
                                             phone='555-0199')
        cls.door = Password.objects.create(organization=cls.org, title='Front keypad', username=USERNAME)
        cls.door.set_password(SECRET)
        cls.door.save()
        cls.facility = LocationFacility.objects.create(organization=cls.org, location=cls.loc,
                                                       building_access='Ring reception', parking='Bay 4')
        cls.facility.onsite_contacts.add(cls.contact)
        cls.facility.access_codes.add(cls.door)
        cls.asset = Asset.objects.create(organization=cls.org, name='FW-1', asset_type='firewall')
        Relationship.objects.create(organization=cls.org, source_type='asset', source_id=cls.asset.pk,
                                    target_type='location', target_id=cls.loc.pk)
        Rack.objects.create(organization=cls.org, name='Rack A', site=cls.loc)
        LocationFacility.objects.create(organization=cls.other, location=cls.other_loc, parking='Globex parking')
        cls.records = {
            'directory-environments': (DirectoryEnvironment.objects.create(organization=cls.org, name='corp.acme'),
                                       DirectoryEnvironment.objects.create(organization=cls.other, name='globex')),
            'vpn-connections': (VPNConnection.objects.create(organization=cls.org, name='T1', credential=cls.door),
                                VPNConnection.objects.create(organization=cls.other, name='T2')),
            'dhcp-scopes': (DHCPScope.objects.create(organization=cls.org, name='LAN', range_start='10.0.0.10',
                                                     range_end='10.0.0.20'),
                            DHCPScope.objects.create(organization=cls.other, name='G', range_start='10.9.0.10',
                                                     range_end='10.9.0.20')),
            'ha-groups': (HAGroup.objects.create(organization=cls.org, name='FW pair'),
                          HAGroup.objects.create(organization=cls.other, name='G pair')),
            'facilities': (cls.facility, LocationFacility.objects.get(organization=cls.other)),
        }
        now = timezone.now()
        cls.prov = FieldProvenance.objects.create(
            organization=cls.org, target_key='assets.asset', target_id=cls.asset.pk, field_name='serial_number',
            source_kind='rmm', source_ref='rmm:1:a', source_label='RMM', discovered_value='S1',
            status=FieldProvenance.STATUS_CONFLICT, last_seen_at=now)
        cls.other_prov = FieldProvenance.objects.create(
            organization=cls.other, target_key='assets.asset', target_id=999, field_name='serial_number',
            source_kind='rmm', source_ref='rmm:1:b', source_label='RMM', discovered_value='S2', last_seen_at=now)

    def key_client(self, user, scope=APIKeyScope.ALL, role=Role.OWNER):
        _, raw = APIKey.create_key(organization=self.org, user=user, name='c360sheet', role=role, scope=scope)
        return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')

    def mobile(self, user):
        raw, _row = MobileAuthToken.issue(user)
        return Client(HTTP_AUTHORIZATION=f'Token {raw}')


class RestSiteSheetTests(SiteSheetAPIBase):

    def test_list_and_sheet(self):
        api = self.key_client(self.tech)
        r = api.get('/api/customer360/site-sheets/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([row['id'] for row in r.json()['results']], [self.loc.pk])
        self.assertTrue(r.json()['results'][0]['facility_documented'])
        s = api.get(f'/api/customer360/site-sheets/{self.loc.pk}/').json()
        self.assertEqual(s['facility']['building_access'], 'Ring reception')
        self.assertEqual(s['facility']['onsite_contacts'][0]['phone'], '555-0199')
        self.assertEqual(s['facility']['access_codes'], [{'id': self.door.pk, 'title': 'Front keypad'}])
        self.assertEqual(s['equipment'][0]['name'], 'FW-1')
        self.assertEqual(s['racks'][0]['name'], 'Rack A')
        self.assertNotIn(SECRET, str(s))
        self.assertNotIn(USERNAME, str(s))

    def test_other_customer_location_is_404(self):
        api = self.key_client(self.tech)
        self.assertEqual(api.get(f'/api/customer360/site-sheets/{self.other_loc.pk}/').status_code, 404)

    def test_customer_user_key_is_403(self):
        api = self.key_client(self.customer)
        self.assertEqual(api.get('/api/customer360/site-sheets/').status_code, 403)
        self.assertEqual(api.get(f'/api/customer360/site-sheets/{self.loc.pk}/').status_code, 403)

    def test_without_monitoring_view_racks_are_hidden(self):
        tmpl = RoleTemplate.objects.create(name='sheet assets only', assets_view=True, api_access=True,
                                           monitoring_view=False, docs_view=False, vault_view=False,
                                           vault_view_password=False)
        user = _tech('c360sheet-limited', self.org, template=tmpl)
        s = self.key_client(user).get(f'/api/customer360/site-sheets/{self.loc.pk}/').json()
        self.assertIsNone(s['racks'])
        self.assertIsNone(s['diagrams'])
        self.assertEqual(s['facility']['access_codes'], [])
        self.assertEqual(s['facility']['hidden_access_codes'], 1)

    def test_record_endpoints_are_isolated(self):
        api = self.key_client(self.tech)
        for segment, (mine, theirs) in self.records.items():
            with self.subTest(segment=segment):
                ids = {row['id'] for row in api.get(f'/api/customer360/{segment}/').json()['results']}
                self.assertEqual(ids, {mine.pk})
                self.assertEqual(api.get(f'/api/customer360/{segment}/{theirs.pk}/').status_code, 404)
        vpn = api.get(f'/api/customer360/vpn-connections/{self.records["vpn-connections"][0].pk}/').json()
        self.assertEqual(vpn['credential'], {'id': self.door.pk, 'title': 'Front keypad', 'restricted': False})

    def test_provenance_endpoint(self):
        api = self.key_client(self.tech)
        rows = api.get('/api/customer360/field-provenance/?status=conflict').json()['results']
        self.assertEqual([r['id'] for r in rows], [self.prov.pk])
        self.assertEqual(api.get(f'/api/customer360/field-provenance/{self.other_prov.pk}/').status_code, 404)
        self.assertEqual(api.get('/api/customer360/field-provenance/?status=bogus').status_code, 400)

    def test_read_only(self):
        api = self.key_client(self.tech)
        for segment, _v, _b in SITE_ROUTES:
            with self.subTest(segment=segment):
                self.assertIn(api.post(f'/api/customer360/{segment}/', {}).status_code, (403, 405))


class MobileSiteSheetTests(SiteSheetAPIBase):

    def test_tech_reads_list_and_sheet(self):
        c = self.mobile(self.tech)
        r = c.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['results'][0]['name'], 'HQ')
        s = c.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/{self.loc.pk}/')
        self.assertEqual(s.status_code, 200)
        body = s.json()
        self.assertEqual(body['facility']['parking'], 'Bay 4')
        self.assertEqual(body['location']['phone'], '555-0100')
        self.assertNotIn(SECRET, s.content.decode())
        self.assertNotIn(USERNAME, s.content.decode())

    def test_cross_customer_is_404(self):
        c = self.mobile(self.tech)
        self.assertEqual(c.get(f'/api/mobile/v1/organizations/{self.other.pk}/sites/').status_code, 404)
        self.assertEqual(c.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/{self.other_loc.pk}/').status_code,
                         404)
        out = self.mobile(self.outsider)
        self.assertEqual(out.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/{self.loc.pk}/').status_code, 404)

    def test_customer_user_is_404(self):
        c = self.mobile(self.customer)
        self.assertEqual(c.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/').status_code, 404)
        self.assertEqual(c.get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/{self.loc.pk}/').status_code, 404)

    def test_anonymous_refused(self):
        self.assertIn(Client().get(f'/api/mobile/v1/organizations/{self.org.pk}/sites/').status_code, (401, 403))
