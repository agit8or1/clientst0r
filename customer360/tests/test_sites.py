"""116.13 locations and facilities, 116.14 infrastructure by location."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Contact, Relationship, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization
from customer360 import subnet_links
from customer360 import verification as V
from customer360.models import (CustomerVendorAccount, DHCPScope, DirectoryEnvironment, HAGroup, LocationFacility,
                                RecordVerification, VPNConnection)
from docs.models import Diagram
from locations.models import WAN, Location, LocationFloorPlan
from monitoring.models import VLAN, IPAddress, Rack, RackDevice, Subnet
from network_discovery.models import NetworkDiscoveryImport
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRET = 'Door-Code-4711-Never-Shown'


def _scoped_tech(username, org, role=Role.OWNER, role_template=None):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=role_template)
    return user


def _pane(html):
    start = html.index('id="cw-pane-')
    return html[start:]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SitesBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Sites', slug='acme-c360s')
        cls.other = Organization.objects.create(name='Globex Sites', slug='globex-c360s')
        cls.tech = _scoped_tech('c360s-tech', cls.org)
        cls.reader = _scoped_tech('c360s-reader', cls.org, role=Role.READONLY)
        cls.outsider = _scoped_tech('c360s-outsider', cls.other)
        cls.customer = User.objects.create_user('c360s-customer', 'cu@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)

        cls.location = Location.objects.create(organization=cls.org, name='Main Office', street_address='1 Main St',
                                               city='Springfield', postal_code='12345', phone='555-0100')
        cls.branch = Location.objects.create(organization=cls.org, name='Branch', street_address='2 Side St',
                                             city='Shelbyville', postal_code='12346')
        cls.other_location = Location.objects.create(organization=cls.other, name='Plant',
                                                      street_address='9 Mill Rd', city='Ogdenville',
                                                      postal_code='99999')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Olga', last_name='Onsite',
                                             phone='555-0199', title='Office manager')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Gus', last_name='Globex')
        cls.door = Password.objects.create(organization=cls.org, title='Front door keypad', username='door')
        cls.door.set_password(SECRET)
        cls.door.save()
        cls.other_secret = Password.objects.create(organization=cls.other, title='Globex alarm')

        cls.fw = Asset.objects.create(organization=cls.org, name='FW-1', asset_type='firewall',
                                      ip_address='10.0.0.1')
        cls.srv = Asset.objects.create(organization=cls.org, name='DC-1', asset_type='server')
        cls.srv2 = Asset.objects.create(organization=cls.org, name='DC-2', asset_type='server')
        cls.elsewhere = Asset.objects.create(organization=cls.org, name='Laptop-Away', asset_type='laptop')
        cls.rack = Rack.objects.create(organization=cls.org, name='Rack A', site=cls.location, room='Server room')
        RackDevice.objects.create(rack=cls.rack, name='FW-1', start_unit=40, asset=cls.fw)
        Relationship.objects.create(organization=cls.org, source_type='asset', source_id=cls.srv.pk,
                                    target_type='location', target_id=cls.location.pk)
        cls.isp = Vendor.objects.create(name='FastNet Sites', slug='fastnet-sites', category='isp')
        cls.isp_account = CustomerVendorAccount.objects.create(organization=cls.org, vendor=cls.isp,
                                                               account_number='ISP-778', support_phone='555-0123')
        cls.wan = WAN.objects.create(location=cls.location, organization=cls.org, name='Primary fibre',
                                     isp_name='FastNet', vendor_account=cls.isp_account, is_primary=True)
        cls.diagram = Diagram.objects.create(organization=cls.org, title='Ground floor plan', slug='ground-floor',
                                             diagram_xml='<mxfile/>', diagram_type='floorplan')
        LocationFloorPlan.objects.create(location=cls.location, floor_number=1, floor_name='Ground Floor',
                                         width_feet=Decimal('50'), length_feet=Decimal('80'), total_sqft=4000,
                                         diagram=cls.diagram)
        cls.vlan = VLAN.objects.create(organization=cls.org, vlan_id=20, name='Voice')
        cls.subnet = Subnet.objects.create(organization=cls.org, name='Office LAN', network='10.0.0.0/24',
                                           vlan=cls.vlan, site=cls.location, location='Main Office')
        IPAddress.objects.create(subnet=cls.subnet, ip_address='10.0.0.1', status='assigned', asset=cls.fw)
        NetworkDiscoveryImport.objects.create(organization=cls.org, location=cls.location, device_count=7,
                                              imported_count=3)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def url(self, name, *args):
        return reverse(f'customer360:{name}', args=args)

    def facility_payload(self, **over):
        data = {'office_hours': 'Mon–Fri 8–17', 'building_access': 'Ring reception, badge desk on the left',
                'parking': 'Visitor bays behind the building', 'shipping_address': 'Dock 3, attn IT',
                'onsite_contacts': [self.contact.pk], 'server_room': 'Basement B12',
                'network_closets': 'IDF-1 2nd floor east', 'demarc': 'Telco room next to B12',
                'wireless_notes': 'Weak signal in the warehouse', 'emergency_procedures': 'Alarm panel by door 2',
                'access_codes': [self.door.pk], 'notes': ''}
        data.update(over)
        return data


class FacilityCrudTests(SitesBase):

    def test_create_and_update_facility_with_audit(self):
        self.login(self.tech)
        url = self.url('facility_edit', self.org.pk, self.location.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, self.facility_payload())
        self.assertRedirects(r, self.url('site_sheet', self.org.pk, self.location.pk))
        fac = LocationFacility.objects.get(organization=self.org, location=self.location)
        self.assertEqual(fac.server_room, 'Basement B12')
        self.assertEqual(list(fac.onsite_contacts.all()), [self.contact])
        self.assertEqual(list(fac.access_codes.all()), [self.door])
        self.assertEqual(fac.created_by, self.tech)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_location_facility', object_id=fac.pk,
                                                action='create').exists())
        r = self.client.post(url, self.facility_payload(parking='Street only'))
        self.assertEqual(r.status_code, 302)
        fac.refresh_from_db()
        self.assertEqual(fac.parking, 'Street only')
        log = AuditLog.objects.get(object_type='c360_location_facility', object_id=fac.pk, action='update')
        self.assertIn('parking', log.extra_data['changed'])
        self.assertEqual(LocationFacility.objects.count(), 1)

    def test_other_customers_records_rejected_by_form(self):
        self.login(self.tech)
        r = self.client.post(self.url('facility_edit', self.org.pk, self.location.pk),
                             self.facility_payload(onsite_contacts=[self.other_contact.pk],
                                                   access_codes=[self.other_secret.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('onsite_contacts', r.context['form'].errors)
        self.assertIn('access_codes', r.context['form'].errors)
        self.assertFalse(LocationFacility.objects.exists())

    def test_facility_is_verifiable(self):
        fac = LocationFacility.objects.create(organization=self.org, location=self.location, parking='P1')
        info = V.verify(fac, self.tech)
        self.assertTrue(info.is_verified)
        self.assertEqual(RecordVerification.objects.get().organization, self.org)
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        self.assertContains(r, f'data-verification="customer360.locationfacility:{fac.pk}"')


class AccessTests(SitesBase):

    def pages(self, org, loc):
        return [self.url('site_sheet', org.pk, loc.pk), self.url('facility_edit', org.pk, loc.pk),
                self.url('site_infrastructure', org.pk, loc.pk), self.url('infrastructure', org.pk),
                self.url('infra_record_create', org.pk, 'dhcp'), self.url('subnet_link', org.pk)]

    def test_other_customer_is_404(self):
        self.login(self.tech)
        for url in self.pages(self.other, self.other_location):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        # Another customer's location under this customer's URL.
        for name in ('site_sheet', 'facility_edit', 'site_infrastructure'):
            url = self.url(name, self.org.pk, self.other_location.pk)
            self.assertEqual(self.client.get(url).status_code, 404, url)
        dhcp = DHCPScope.objects.create(organization=self.other, name='Globex', range_start='10.9.0.10',
                                        range_end='10.9.0.20')
        self.assertEqual(self.client.get(self.url('infra_record_edit', self.org.pk, 'dhcp', dhcp.pk)).status_code,
                         404)
        self.assertEqual(self.client.post(self.url('infra_record_delete', self.org.pk, 'dhcp', dhcp.pk)).status_code,
                         404)
        self.assertTrue(DHCPScope.objects.filter(pk=dhcp.pk).exists())

    def test_customer_user_and_outsider_get_404(self):
        for user in (self.customer, self.outsider):
            self.login(user)
            for url in self.pages(self.org, self.location):
                self.assertEqual(self.client.get(url).status_code, 404, (user.username, url))

    def test_reader_may_look_not_change(self):
        self.login(self.reader)
        self.assertEqual(self.client.get(self.url('site_sheet', self.org.pk, self.location.pk)).status_code, 200)
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.location.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'infrastructure/dhcp/new/')
        self.assertEqual(self.client.post(self.url('facility_edit', self.org.pk, self.location.pk),
                                          self.facility_payload()).status_code, 403)
        self.assertEqual(self.client.post(self.url('infra_record_create', self.org.pk, 'ha'),
                                          {'name': 'X', 'kind': 'cluster'}).status_code, 403)
        self.assertFalse(LocationFacility.objects.exists())
        self.assertFalse(HAGroup.objects.exists())

    def test_unknown_kind_is_404(self):
        self.login(self.tech)
        self.assertEqual(self.client.get(self.url('infra_record_create', self.org.pk, 'nope')).status_code, 404)


class VaultReferenceTests(SitesBase):

    def make_facility(self):
        fac = LocationFacility.objects.create(organization=self.org, location=self.location,
                                              building_access='Keypad at the side door')
        fac.access_codes.add(self.door)
        return fac

    def test_site_sheet_shows_title_never_secret(self):
        self.make_facility()
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        body = r.content.decode()
        self.assertIn('Front door keypad', body)
        self.assertIn(reverse('vault:password_detail', args=[self.door.pk]), body)
        self.assertNotIn(SECRET, body)

    def test_hidden_from_users_without_vault_view_and_kept_on_save(self):
        fac = self.make_facility()
        tpl = RoleTemplate.objects.create(name='Sites no vault', vault_view=False, vault_view_password=False,
                                          assets_view=True, assets_edit=True)
        novault = _scoped_tech('c360s-novault', self.org, role=Role.ADMIN, role_template=tpl)
        self.login(novault)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'Front door keypad')
        self.assertContains(r, 'you may not see')
        r = self.client.get(self.url('facility_edit', self.org.pk, self.location.pk))
        self.assertNotContains(r, 'Front door keypad')
        self.client.post(self.url('facility_edit', self.org.pk, self.location.pk),
                         self.facility_payload(access_codes=[]))
        self.assertEqual(list(fac.access_codes.all()), [self.door])


class SiteSheetContentTests(SitesBase):

    def test_sheet_shows_location_facility_and_linked_records(self):
        fac = LocationFacility.objects.create(organization=self.org, location=self.location,
                                              office_hours='Mon-Fri 8-17', demarc='Telco room B11',
                                              emergency_procedures='Call 911 then the office manager')
        fac.onsite_contacts.add(self.contact)
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        for text in ('1 Main St', 'Mon-Fri 8-17', 'Telco room B11', 'Call 911 then the office manager',
                     'Olga', 'tel:555-0199', 'Rack A', 'Primary fibre', 'ISP-778', 'Ground Floor',
                     'Ground floor plan', 'tel:555-0100'):
            self.assertIn(text, body, text)
        # Assets: mounted in a rack here, related to the location; not the one elsewhere.
        self.assertIn(f'data-asset="{self.fw.pk}"', body)
        self.assertIn(f'data-asset="{self.srv.pk}"', body)
        self.assertNotIn('Laptop-Away', body)
        self.assertIn(reverse('customer360:vendor_account_detail', args=[self.org.pk, self.isp_account.pk]), body)

    def test_sheet_without_facility_invites_editor(self):
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.branch.pk))
        self.assertContains(r, 'Add facility details')
        self.assertContains(r, 'No onsite contacts recorded.')

    def test_other_customers_wan_on_shared_site_not_shown(self):
        shared = Location.objects.create(name='Colo', is_shared=True, street_address='5 DC Way', city='X',
                                         postal_code='1')
        shared.associated_organizations.add(self.org, self.other)
        WAN.objects.create(location=shared, organization=self.other, name='Globex uplink', isp_name='Other')
        WAN.objects.create(location=shared, organization=self.org, name='Acme cross-connect', isp_name='Colo')
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, shared.pk))
        self.assertContains(r, 'Acme cross-connect')
        self.assertNotContains(r, 'Globex uplink')
        self.assertContains(r, 'Shared site')


class InfrastructureTests(SitesBase):

    def test_site_infrastructure_reads_existing_records(self):
        from hardware.models import HardwareDevice, HardwareModel, Manufacturer
        m = Manufacturer.objects.create(name='Sites Co', slug='sites-co')
        hm = HardwareModel.objects.create(manufacturer=m, model='SW-48', slug='sw-48')
        sw = Asset.objects.create(organization=self.org, name='SW-CORE', asset_type='switch')
        dev = HardwareDevice.objects.create(organization=self.org, asset=sw, hardware_model=hm, site=self.location,
                                            room='IDF-1')
        dhcp = DHCPScope.objects.create(organization=self.org, name='Office pool', location=self.location,
                                        subnet=self.subnet, server=self.srv, range_start='10.0.0.100',
                                        range_end='10.0.0.200')
        self.login(self.tech)
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.location.pk))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn(f'data-hardware="{dev.pk}"', body)
        self.assertIn(f'data-asset="{sw.pk}"', body)           # assets by type include the hardware asset
        self.assertIn('Network Switch', body)
        self.assertIn(f'data-rack="{self.rack.pk}"', body)
        self.assertIn(f'data-subnet="{self.subnet.pk}"', body)
        self.assertIn('1 assigned / 1 recorded', body)
        self.assertIn(f'data-vlan="{self.vlan.pk}"', body)
        self.assertIn(f'data-wan="{self.wan.pk}"', body)
        self.assertIn(f'data-diagram="{self.diagram.pk}"', body)
        self.assertIn('7 devices', body)
        self.assertIn(f'data-record="dhcp:{dhcp.pk}"', body)
        # The branch has none of it.
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.branch.pk))
        self.assertNotIn(f'data-subnet="{self.subnet.pk}"', r.content.decode())
        self.assertNotIn(f'data-rack="{self.rack.pk}"', r.content.decode())

    def test_monitoring_records_need_monitoring_view(self):
        tpl = RoleTemplate.objects.create(name='Sites no monitoring', monitoring_view=False, assets_view=True)
        user = _scoped_tech('c360s-nomon', self.org, role=Role.ADMIN, role_template=tpl)
        self.login(user)
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.location.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, f'data-subnet="{self.subnet.pk}"')
        self.assertNotContains(r, f'data-rack="{self.rack.pk}"')
        self.assertContains(r, f'data-wan="{self.wan.pk}"')

    def test_record_crud_with_audit(self):
        self.login(self.tech)
        cases = [
            ('directory', {'kind': 'ad', 'name': 'corp.acme.test', 'primary_domain': 'ACME',
                           'functional_level': 'Windows Server 2016', 'tenant_id': '', 'admin_portal_url': '',
                           'domain_controllers': [self.srv.pk], 'locations': [self.location.pk], 'notes': ''},
             DirectoryEnvironment, 'c360_directory'),
            ('vpn', {'name': 'Branch tunnel', 'vpn_type': 'site_to_site', 'protocol': 'IPsec IKEv2',
                     'local_endpoint': '203.0.113.1', 'remote_endpoint': '198.51.100.7',
                     'gateway_asset': self.fw.pk, 'locations': [self.location.pk, self.branch.pk],
                     'vendor_account': '', 'credential': self.door.pk, 'notes': ''},
             VPNConnection, 'c360_vpn'),
            ('dhcp', {'name': 'Office pool', 'server': self.srv.pk, 'location': self.location.pk,
                      'subnet': self.subnet.pk, 'range_start': '10.0.0.100', 'range_end': '10.0.0.200',
                      'lease_time': '8 days', 'failover': '', 'notes': ''},
             DHCPScope, 'c360_dhcp_scope'),
            ('ha', {'name': 'DC pair', 'kind': 'ha_pair', 'members': [self.srv.pk, self.srv2.pk],
                    'location': self.location.pk, 'virtual_address': '10.0.0.5', 'failover_notes': '',
                    'notes': ''},
             HAGroup, 'c360_ha_group'),
        ]
        for kind, data, model, otype in cases:
            r = self.client.post(self.url('infra_record_create', self.org.pk, kind), data)
            self.assertEqual(r.status_code, 302, (kind, getattr(r, 'context', None) and r.context['form'].errors))
            obj = model.objects.get(organization=self.org)
            self.assertTrue(AuditLog.objects.filter(object_type=otype, object_id=obj.pk, action='create').exists())
            data = dict(data, name=data['name'] + ' (edited)')
            r = self.client.post(self.url('infra_record_edit', self.org.pk, kind, obj.pk), data)
            self.assertEqual(r.status_code, 302, kind)
            obj.refresh_from_db()
            self.assertTrue(obj.name.endswith('(edited)'))
            self.assertTrue(AuditLog.objects.filter(object_type=otype, object_id=obj.pk, action='update').exists())
            V.verify(obj, self.tech)
            r = self.client.post(self.url('infra_record_delete', self.org.pk, kind, obj.pk))
            self.assertEqual(r.status_code, 302, kind)
            self.assertFalse(model.objects.filter(pk=obj.pk).exists())
            self.assertFalse(RecordVerification.objects.filter(object_id=obj.pk,
                                                               content_type__model=model._meta.model_name).exists())
            self.assertTrue(AuditLog.objects.filter(object_type=otype, object_id=obj.pk, action='delete').exists())

    def test_record_validation(self):
        self.login(self.tech)
        base = {'name': 'Bad pool', 'server': '', 'location': '', 'subnet': self.subnet.pk,
                'range_start': '10.1.0.10', 'range_end': '10.1.0.20', 'lease_time': '', 'failover': '', 'notes': ''}
        r = self.client.post(self.url('infra_record_create', self.org.pk, 'dhcp'), base)
        self.assertEqual(r.status_code, 200)
        self.assertIn('range_start', r.context['form'].errors)
        r = self.client.post(self.url('infra_record_create', self.org.pk, 'dhcp'),
                             dict(base, subnet='', range_start='10.0.0.50', range_end='10.0.0.10'))
        self.assertIn('range_end', r.context['form'].errors)
        r = self.client.post(self.url('infra_record_create', self.org.pk, 'ha'),
                             {'name': 'Lonely', 'kind': 'cluster', 'members': [self.srv.pk]})
        self.assertIn('members', r.context['form'].errors)
        other_asset = Asset.objects.create(organization=self.other, name='GX', asset_type='server')
        r = self.client.post(self.url('infra_record_create', self.org.pk, 'ha'),
                             {'name': 'Mixed', 'kind': 'cluster', 'members': [self.srv.pk, other_asset.pk]})
        self.assertIn('members', r.context['form'].errors)
        r = self.client.post(self.url('infra_record_create', self.org.pk, 'directory'),
                             {'kind': 'entra', 'name': 'Acme', 'tenant_id': 'not-a-guid',
                              'admin_portal_url': 'javascript:alert(1)'})
        self.assertIn('tenant_id', r.context['form'].errors)
        self.assertIn('admin_portal_url', r.context['form'].errors)
        self.assertFalse(DHCPScope.objects.exists() or HAGroup.objects.exists()
                         or DirectoryEnvironment.objects.exists())

    def test_vpn_credential_reference_never_shows_secret(self):
        vpn = VPNConnection.objects.create(organization=self.org, name='Tunnel', credential=self.door)
        vpn.locations.add(self.location)
        self.login(self.tech)
        r = self.client.get(self.url('infra_record_edit', self.org.pk, 'vpn', vpn.pk))
        self.assertNotContains(r, SECRET)
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.location.pk))
        self.assertNotContains(r, SECRET)
        self.assertContains(r, f'data-record="vpn:{vpn.pk}"')


class SubnetLinkTests(SitesBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.s_match = Subnet.objects.create(organization=cls.org, name='Branch LAN', network='10.1.0.0/24',
                                            location='  branch ')
        cls.s_none = Subnet.objects.create(organization=cls.org, name='Cloud', network='10.2.0.0/24',
                                           location='Azure')
        cls.s_blank = Subnet.objects.create(organization=cls.org, name='Lab', network='10.3.0.0/24')
        # Another customer's location with the same name never matches.
        Location.objects.create(organization=cls.other, name='Lab HQ', street_address='x', city='y',
                                postal_code='z')
        cls.s_other = Subnet.objects.create(organization=cls.org, name='Lab2', network='10.4.0.0/24',
                                            location='Lab HQ')

    def test_preview_reasons(self):
        by_pk = {p.subnet.pk: p for p in subnet_links.preview(Subnet.objects.filter(organization=self.org))}
        self.assertEqual(by_pk[self.s_match.pk].reason, subnet_links.REASON_MATCH)
        self.assertEqual(by_pk[self.s_match.pk].location, self.branch)
        self.assertEqual(by_pk[self.subnet.pk].reason, subnet_links.REASON_LINKED)
        self.assertEqual(by_pk[self.s_none.pk].reason, subnet_links.REASON_NO_MATCH)
        self.assertEqual(by_pk[self.s_blank.pk].reason, subnet_links.REASON_NO_TEXT)
        self.assertEqual(by_pk[self.s_other.pk].reason, subnet_links.REASON_NO_MATCH)

    def test_page_previews_then_links_on_post(self):
        self.login(self.tech)
        url = self.url('subnet_link', self.org.pk)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-will-link="1"')
        self.assertEqual(check_html(r.content.decode()), [])
        self.s_match.refresh_from_db()
        self.assertIsNone(self.s_match.site_id)          # GET changed nothing
        r = self.client.post(url)
        self.assertEqual(r.status_code, 302)
        self.s_match.refresh_from_db()
        self.assertEqual(self.s_match.site, self.branch)
        self.assertEqual(self.s_match.location, '  branch ')   # text kept
        self.s_none.refresh_from_db()
        self.assertIsNone(self.s_none.site_id)
        self.assertTrue(AuditLog.objects.filter(object_type='subnet', object_id=self.s_match.pk).exists())

    def test_link_needs_monitoring_edit(self):
        tpl = RoleTemplate.objects.create(name='Sites no mon edit', assets_view=True, assets_edit=True,
                                          monitoring_view=True, monitoring_edit=False)
        user = _scoped_tech('c360s-nomonedit', self.org, role=Role.ADMIN, role_template=tpl)
        self.login(user)
        self.assertEqual(self.client.post(self.url('subnet_link', self.org.pk)).status_code, 403)
        self.s_match.refresh_from_db()
        self.assertIsNone(self.s_match.site_id)

    def test_admin_action_previews_then_links(self):
        su = User.objects.create_superuser('c360s-su', 'su@x.test', 'pw')
        self.client.force_login(su)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        url = reverse('admin:monitoring_subnet_changelist')
        ids = [str(self.s_match.pk), str(self.s_none.pk)]
        r = self.client.post(url, {'action': 'link_subnets_to_sites', '_selected_action': ids})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-will-link="1"')
        self.s_match.refresh_from_db()
        self.assertIsNone(self.s_match.site_id)
        r = self.client.post(url, {'action': 'link_subnets_to_sites', '_selected_action': ids, 'confirm': 'yes'})
        self.assertEqual(r.status_code, 302)
        self.s_match.refresh_from_db()
        self.assertEqual(self.s_match.site, self.branch)

    def test_subnet_form_offers_only_this_customers_sites(self):
        from monitoring.forms import SubnetForm
        form = SubnetForm(organization=self.org)
        sites_offered = set(form.fields['site'].queryset)
        self.assertIn(self.location, sites_offered)
        self.assertNotIn(self.other_location, sites_offered)


class SectionAndA11yTests(SitesBase):

    def workspace(self, user, tab):
        self.login(user)
        return self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + f'?tab={tab}')

    def test_sections_on_customer_page(self):
        fac = LocationFacility.objects.create(organization=self.org, location=self.location, office_hours='9-5')
        DirectoryEnvironment.objects.create(organization=self.org, name='corp.acme.test', primary_domain='ACME')
        r = self.workspace(self.tech, 'locations')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-key="locations"', html)
        self.assertIn('data-key="infrastructure"', html)
        pane = _pane(html)
        self.assertIn(self.url('site_sheet', self.org.pk, self.location.pk), pane)
        self.assertIn(f'data-verification="customer360.locationfacility:{fac.pk}"', pane)
        self.assertIn('Add facility details', pane)          # the branch has none yet
        self.assertEqual(check_html(pane), [])
        r = self.workspace(self.tech, 'infrastructure')
        pane = _pane(r.content.decode())
        self.assertIn('corp.acme.test', pane)
        self.assertIn(self.url('site_infrastructure', self.org.pk, self.location.pk), pane)
        self.assertEqual(check_html(pane), [])

    def test_pages_are_labelled(self):
        DHCPScope.objects.create(organization=self.org, name='Pool', location=self.location,
                                 range_start='10.0.0.10', range_end='10.0.0.20')
        fac = LocationFacility.objects.create(organization=self.org, location=self.location, parking='Lot B')
        fac.access_codes.add(self.door)
        self.login(self.tech)
        urls = [self.url('site_sheet', self.org.pk, self.location.pk),
                self.url('facility_edit', self.org.pk, self.location.pk),
                self.url('site_infrastructure', self.org.pk, self.location.pk),
                self.url('infrastructure', self.org.pk)]
        urls += [self.url('infra_record_create', self.org.pk, k) for k in ('directory', 'vpn', 'dhcp', 'ha')]
        urls.append(self.url('infra_record_edit', self.org.pk, 'dhcp', DHCPScope.objects.get().pk))
        for url in urls:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)

    def test_sections_hidden_from_customer_users(self):
        r = self.workspace(self.customer, 'overview')
        html = r.content.decode()
        self.assertNotIn('data-key="locations"', html)
        self.assertNotIn('data-key="infrastructure"', html)
