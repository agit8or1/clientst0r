"""116.32: the location page lists the location's assets.

Assets have no location column; the page reads them the way the Customer 360
site sheet does (customer360.sites.site_assets): hardware placed at the site,
devices mounted in a rack there, asset <-> location relationships. A shared
location lists only the selected customer's assets; Global View lists every
covered customer's.
"""
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Asset, Relationship
from core.models import Organization
from locations.models import Location
from locations.tests_authz_tech import TEST_MIDDLEWARE, _login


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LocationAssetsTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from hardware.models import HardwareDevice, HardwareModel, Manufacturer
        from monitoring.models import Rack, RackDevice
        cls.a = Organization.objects.create(name='LocAs A', slug='locas-a')
        cls.b = Organization.objects.create(name='LocAs B', slug='locas-b')
        cls.loc = Location.objects.create(organization=cls.a, name='HQ', city='Town')
        cls.shared = Location.objects.create(organization=cls.b, name='DC', is_shared=True)
        cls.shared.associated_organizations.add(cls.a)

        m = Manufacturer.objects.create(name='LocAs Co', slug='locas-co')
        hm = HardwareModel.objects.create(manufacturer=m, model='SW-24', slug='locas-sw-24')
        cls.switch = Asset.objects.create(organization=cls.a, name='SW-HQ', asset_type='switch')
        HardwareDevice.objects.create(organization=cls.a, asset=cls.switch, hardware_model=hm, site=cls.loc)
        cls.fw = Asset.objects.create(organization=cls.a, name='FW-HQ', asset_type='firewall')
        rack = Rack.objects.create(organization=cls.a, name='Rack 1', site=cls.loc)
        RackDevice.objects.create(rack=rack, name='FW-HQ', start_unit=40, asset=cls.fw)
        cls.srv = Asset.objects.create(organization=cls.a, name='SRV-HQ', asset_type='server')
        Relationship.objects.create(organization=cls.a, source_type='asset', source_id=cls.srv.pk,
                                    target_type='location', target_id=cls.loc.pk)
        cls.away = Asset.objects.create(organization=cls.a, name='LAPTOP-AWAY', asset_type='laptop')

        cls.a_in_dc = Asset.objects.create(organization=cls.a, name='A-COLO', asset_type='server')
        Relationship.objects.create(organization=cls.a, source_type='asset', source_id=cls.a_in_dc.pk,
                                    target_type='location', target_id=cls.shared.pk)
        cls.b_in_dc = Asset.objects.create(organization=cls.b, name='B-COLO', asset_type='server')
        Relationship.objects.create(organization=cls.b, source_type='location', source_id=cls.shared.pk,
                                    target_type='asset', target_id=cls.b_in_dc.pk)

    def setUp(self):
        self.c = Client()

    def _member(self, role, org):
        u = User.objects.create_user(f'locas-{role}-{User.objects.count()}', password='pw')
        Membership.objects.create(user=u, organization=org, role=role)
        _login(self.c, u, org)
        return u

    def _names(self, location):
        resp = self.c.get(reverse('locations:location_detail', args=[location.pk]))
        self.assertEqual(resp.status_code, 200)
        return resp, {a.name for a in resp.context['assets']}

    def test_lists_hardware_rack_and_related_assets(self):
        self._member(Role.READONLY, self.a)
        resp, names = self._names(self.loc)
        self.assertEqual(names, {'SW-HQ', 'FW-HQ', 'SRV-HQ'})
        reasons = {a.name: a.site_reason for a in resp.context['assets']}
        self.assertEqual(reasons['SW-HQ'], 'Hardware inventory')
        self.assertEqual(reasons['FW-HQ'], 'Mounted in a rack here')
        self.assertEqual(reasons['SRV-HQ'], 'Related to this location')
        html = resp.content.decode()
        self.assertIn(reverse('assets:asset_detail', args=[self.srv.pk]), html)
        self.assertIn('Assets at This Location', html)
        self.assertNotIn('LAPTOP-AWAY', html)

    def test_shared_location_lists_only_the_selected_customers_assets(self):
        self._member(Role.OWNER, self.a)
        _, names = self._names(self.shared)
        self.assertEqual(names, {'A-COLO'})

    def test_owner_of_shared_location_sees_only_its_own(self):
        self._member(Role.OWNER, self.b)
        _, names = self._names(self.shared)
        self.assertEqual(names, {'B-COLO'})

    def test_global_view_lists_every_covered_customer(self):
        admin = User.objects.create_superuser('locas-root', 'r@x.test', 'pw')
        self.c.force_login(admin)
        s = self.c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()
        _, names = self._names(self.shared)
        self.assertEqual(names, {'A-COLO', 'B-COLO'})

    def test_role_without_assets_view_sees_no_assets(self):
        from accounts.models import RoleTemplate
        tpl = RoleTemplate.objects.create(name='LocAs no assets', assets_view=False)
        u = User.objects.create_user('locas-noassets', password='pw')
        Membership.objects.create(user=u, organization=self.a, role=Role.READONLY, role_template=tpl)
        _login(self.c, u, self.a)
        resp = self.c.get(reverse('locations:location_detail', args=[self.loc.pk]))
        if resp.status_code == 200:
            self.assertEqual(list(resp.context['assets']), [])
        else:
            self.assertIn(resp.status_code, (302, 403))
