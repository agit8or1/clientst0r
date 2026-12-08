"""116.25 sync provenance and reconciliation; 116.14 integrations fill the
infrastructure records (RMM, UniFi, Microsoft 365)."""
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Asset, Relationship
from audit.models import AuditLog
from core.models import Organization
from customer360 import infra_sync, provenance
from customer360 import verification as V
from customer360.models import DHCPScope, DirectoryEnvironment, FieldProvenance as FP, VPNConnection
from integrations import rmm_association as ra
from integrations.models import M365Connection, RMMConnection, RMMDevice, UnifiConnection
from locations.models import Location
from monitoring.models import Subnet
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

TENANT = '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0'


def _scoped_tech(username, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role)
    return user


def unifi_site(site_id='s1', name='Main Office', nets=None):
    return {'id': site_id, 'name': name, 'devices': [], 'vlans': nets if nets is not None else [
        {'_id': 'n1', 'name': 'LAN', 'purpose': 'corporate', 'ip_subnet': '10.20.0.1/24', 'dhcpd_enabled': True,
         'dhcpd_start': '10.20.0.100', 'dhcpd_stop': '10.20.0.200', 'dhcpd_leasetime': 86400},
        {'_id': 'n2', 'name': 'Guest', 'purpose': 'guest', 'dhcpd_enabled': False},
        {'_id': 'n3', 'name': 'To Branch', 'purpose': 'site-vpn', 'ipsec_peer_ip': '203.0.113.9',
         'vpn_type': 'ipsec-vpn'},
    ]}


class SyncBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Prov', slug='acme-c360prov')
        cls.other = Organization.objects.create(name='Globex Prov', slug='globex-c360prov')
        cls.tech = _scoped_tech('c360prov-tech', cls.org)
        cls.reader = _scoped_tech('c360prov-reader', cls.org, role=Role.READONLY)
        cls.outsider = _scoped_tech('c360prov-outsider', cls.other)
        cls.customer = User.objects.create_user('c360prov-customer', 'pc@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)
        cls.main = Location.objects.create(organization=cls.org, name='Main Office', street_address='1 Main St',
                                           city='Springfield', postal_code='1')
        cls.branch = Location.objects.create(organization=cls.org, name='Branch', street_address='2 Side St',
                                             city='Shelbyville', postal_code='2')
        cls.other_loc = Location.objects.create(organization=cls.other, name='Main Office',
                                                street_address='9 Mill Rd', city='Ogdenville', postal_code='3')
        cls.conn = RMMConnection.objects.create(organization=None, provider_type='ninjaone', name='Ninja',
                                                base_url='https://app.ninjarmm.com')

    def make_device(self, asset=None, ext='d1', org=None, site='Main Office', raw=None, **kw):
        org = org or self.org
        defaults = dict(device_name='WS-01', hostname='ws-01', serial_number='SN-AAA111', manufacturer='Dell',
                        model='OptiPlex', os_type='windows', os_version='11', ip_address='10.20.0.5')
        defaults.update(kw)
        return RMMDevice.objects.create(organization=org, connection=self.conn, external_id=ext, site_name=site,
                                        raw_data=raw or {}, linked_asset=asset, link_status=RMMDevice.LINK_AUTO,
                                        **defaults)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()


class EngineTests(SyncBase):

    def setUp(self):
        self.src = provenance.Source(FP.SOURCE_UNIFI, 'unifi:1:s:n', 'UniFi: test')
        self.vpn = VPNConnection.objects.create(organization=self.org, name='Tunnel')

    def test_fills_empty_then_follows_own_value(self):
        self.assertTrue(provenance.sync_field(self.vpn, 'protocol', 'IPsec', self.src))
        self.vpn.save()
        row = FP.objects.get(target_id=self.vpn.pk, field_name='protocol')
        self.assertEqual((row.status, row.applied_value), (FP.STATUS_SYNCED, 'IPsec'))
        # The source changes its own value: applied (nobody edited or verified it).
        self.assertTrue(provenance.sync_field(self.vpn, 'protocol', 'WireGuard', self.src))
        self.assertEqual(self.vpn.protocol, 'WireGuard')

    def test_person_edit_is_proposed_never_overwritten(self):
        provenance.sync_field(self.vpn, 'protocol', 'IPsec', self.src)
        self.vpn.protocol = 'IKEv2 (set by a person)'
        self.vpn.save()
        self.assertFalse(provenance.sync_field(self.vpn, 'protocol', 'WireGuard', self.src))
        self.assertEqual(self.vpn.protocol, 'IKEv2 (set by a person)')
        row = FP.objects.get(target_id=self.vpn.pk, field_name='protocol')
        self.assertEqual(row.status, FP.STATUS_CONFLICT)
        self.assertEqual((row.documented_value, row.discovered_value), ('IKEv2 (set by a person)', 'WireGuard'))

    def test_verified_record_is_proposed_not_updated(self):
        provenance.sync_field(self.vpn, 'protocol', 'IPsec', self.src)
        self.vpn.save()
        V.verify(self.vpn, self.tech)
        self.assertFalse(provenance.sync_field(self.vpn, 'protocol', 'WireGuard', self.src))
        self.assertEqual(FP.objects.get(target_id=self.vpn.pk, field_name='protocol').status, FP.STATUS_CONFLICT)

    def test_rejected_value_stays_quiet_until_it_changes(self):
        self.vpn.protocol = 'Mine'
        self.vpn.save()
        provenance.sync_field(self.vpn, 'protocol', 'Theirs', self.src)
        FP.objects.filter(field_name='protocol').update(status=FP.STATUS_REJECTED, verified_at=timezone.now())
        provenance.sync_field(self.vpn, 'protocol', 'Theirs', self.src)
        self.assertEqual(FP.objects.get(field_name='protocol').status, FP.STATUS_REJECTED)
        provenance.sync_field(self.vpn, 'protocol', 'Theirs v2', self.src)
        self.assertEqual(FP.objects.get(field_name='protocol').status, FP.STATUS_CONFLICT)
        self.assertEqual(self.vpn.protocol, 'Mine')

    def test_override_never_proposes(self):
        self.vpn.protocol = 'Mine'
        self.vpn.save()
        provenance.sync_field(self.vpn, 'protocol', 'Theirs', self.src)
        FP.objects.filter(field_name='protocol').update(status=FP.STATUS_OVERRIDE)
        provenance.sync_field(self.vpn, 'protocol', 'Other', self.src)
        self.assertEqual(FP.objects.get(field_name='protocol').status, FP.STATUS_OVERRIDE)


class RMMFieldTests(SyncBase):
    """integrations.rmm_association.apply_hardware with per-field provenance."""

    def test_fills_and_records_source_and_time(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer')
        device = self.make_device(asset)
        ra.apply_hardware(asset, device)
        asset.refresh_from_db()
        self.assertEqual(asset.serial_number, 'SN-AAA111')
        row = FP.objects.get(target_key='assets.asset', target_id=asset.pk, field_name='serial_number')
        self.assertEqual(row.status, FP.STATUS_SYNCED)
        self.assertEqual(row.source_kind, FP.SOURCE_RMM)
        self.assertIn('Ninja', row.source_label)
        self.assertIsNotNone(row.last_seen_at)

    def test_person_value_differs_raises_conflict_not_overwrite(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer',
                                     manufacturer='HP (documented)')
        device = self.make_device(asset)
        ra.apply_hardware(asset, device)
        asset.refresh_from_db()
        self.assertEqual(asset.manufacturer, 'HP (documented)')
        row = FP.objects.get(target_id=asset.pk, field_name='manufacturer')
        self.assertEqual((row.status, row.discovered_value), (FP.STATUS_CONFLICT, 'Dell'))

    def test_verified_field_is_not_updated_by_the_rmm(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer')
        device = self.make_device(asset)
        ra.apply_hardware(asset, device)
        FP.objects.filter(target_id=asset.pk, field_name='os_version').update(verified_at=timezone.now())
        device.os_version = '12'
        device.save()
        asset.refresh_from_db()
        ra.apply_hardware(asset, device)
        asset.refresh_from_db()
        self.assertEqual(asset.os_version, '11')
        self.assertEqual(FP.objects.get(target_id=asset.pk, field_name='os_version').status, FP.STATUS_CONFLICT)
        # Unverified fields the RMM owns still follow it.
        device.model = 'OptiPlex 2'
        device.save()
        ra.apply_hardware(asset, device)
        asset.refresh_from_db()
        self.assertEqual(asset.model, 'OptiPlex 2')

    def test_provenance_failure_never_breaks_the_sync(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer')
        device = self.make_device(asset)
        with mock.patch('customer360.provenance.RMMFieldGuard.observe', side_effect=RuntimeError('boom')):
            ra.apply_hardware(asset, device)
        asset.refresh_from_db()
        self.assertEqual(asset.serial_number, 'SN-AAA111')


class InfraFillTests(SyncBase):

    def test_rmm_places_asset_by_exact_site_name_and_records_domain(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer')
        self.make_device(asset, raw={'system': {'domain': 'corp.acme.test'}})
        self.make_device(None, ext='d2', site='Nowhere', raw={'domain': 'WORKGROUP'}, device_name='WS-02')
        stats = infra_sync.fill_from_rmm(self.org)
        self.assertEqual(stats['placed'], 1)
        self.assertTrue(Relationship.objects.filter(source_type='asset', source_id=asset.pk, target_type='location',
                                                    target_id=self.main.pk).exists())
        ad = DirectoryEnvironment.objects.get(organization=self.org)
        self.assertEqual((ad.kind, ad.name), ('ad', 'corp.acme.test'))
        self.assertEqual(list(ad.locations.all()), [self.main])
        self.assertTrue(FP.objects.filter(target_key='customer360.directoryenvironment', target_id=ad.pk,
                                          field_name='__record__').exists())
        # Idempotent.
        infra_sync.fill_from_rmm(self.org)
        self.assertEqual(DirectoryEnvironment.objects.count(), 1)

    def test_placement_elsewhere_is_proposed(self):
        asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=asset.pk,
                                    target_type='location', target_id=self.branch.pk)
        self.make_device(asset)
        infra_sync.fill_from_rmm(self.org)
        row = FP.objects.get(target_id=asset.pk, field_name='__location__')
        self.assertEqual(row.status, FP.STATUS_CONFLICT)
        self.assertEqual(row.documented_display, 'Branch')
        self.assertEqual(row.discovered_display, 'Main Office')
        self.assertFalse(Relationship.objects.filter(source_id=asset.pk, target_id=self.main.pk,
                                                     target_type='location').exists())

    def test_other_customer_devices_and_locations_never_used(self):
        asset = Asset.objects.create(organization=self.other, name='G-1', asset_type='computer')
        self.make_device(asset, org=self.other, raw={'domain': 'globex.test'})
        infra_sync.fill_from_rmm(self.org)
        self.assertFalse(DirectoryEnvironment.objects.exists())
        self.assertFalse(Relationship.objects.filter(target_type='location').exists())
        infra_sync.fill_from_rmm(self.other)
        self.assertTrue(Relationship.objects.filter(source_id=asset.pk, target_id=self.other_loc.pk).exists())
        self.assertEqual(DirectoryEnvironment.objects.get().organization, self.other)

    def test_unifi_networks_fill_dhcp_and_vpn(self):
        Subnet.objects.create(organization=self.org, name='LAN', network='10.20.0.0/24')
        conn = UnifiConnection.objects.create(organization=self.org, name='Controller',
                                              host='https://unifi.example.test',
                                              cached_data={'sites': [unifi_site()]})
        stats = infra_sync.fill_from_unifi(conn)
        self.assertEqual((stats['dhcp_scopes'], stats['vpns']), (1, 1))
        scope = DHCPScope.objects.get(organization=self.org)
        self.assertEqual((str(scope.range_start), str(scope.range_end), scope.location), ('10.20.0.100',
                                                                                      '10.20.0.200', self.main))
        self.assertEqual(scope.subnet.network, '10.20.0.0/24')
        vpn = VPNConnection.objects.get(organization=self.org)
        self.assertEqual((vpn.vpn_type, vpn.remote_endpoint), ('site_to_site', '203.0.113.9'))
        # A person edits the lease time; the controller changes it: proposed, not applied.
        scope.lease_time = '8 days'
        scope.save()
        net = conn.cached_data['sites'][0]['vlans'][0]
        net['dhcpd_leasetime'] = 3600
        conn.save()
        infra_sync.fill_from_unifi(conn)
        scope.refresh_from_db()
        self.assertEqual(scope.lease_time, '8 days')
        self.assertEqual(FP.objects.get(target_id=scope.pk, target_key='customer360.dhcpscope',
                                        field_name='lease_time').status, FP.STATUS_CONFLICT)

    def test_deleted_record_is_not_created_again(self):
        conn = UnifiConnection.objects.create(organization=self.org, name='Controller',
                                              host='https://unifi.example.test',
                                              cached_data={'sites': [unifi_site()]})
        infra_sync.fill_from_unifi(conn)
        DHCPScope.objects.all().delete()
        stats = infra_sync.fill_from_unifi(conn)
        self.assertFalse(DHCPScope.objects.exists())
        self.assertGreaterEqual(stats['skipped'], 1)

    def test_platform_controller_fills_only_mapped_sites(self):
        conn = UnifiConnection.objects.create(organization=None, name='Platform', host='https://u.example.test',
                                              site_org_map={'s1': self.other.pk},
                                              cached_data={'sites': [unifi_site('s1'), unifi_site('s2')]})
        infra_sync.fill_from_unifi(conn)
        self.assertFalse(DHCPScope.objects.filter(organization=self.org).exists())
        self.assertEqual(DHCPScope.objects.filter(organization=self.other).count(), 1)

    def test_m365_tenant_becomes_entra_directory(self):
        conn = M365Connection.objects.create(organization=self.org, name='Acme tenant', tenant_id=TENANT.upper(),
                                             cached_data={'users': [{'userPrincipalName': 'a@acme.test'},
                                                                    {'userPrincipalName': 'b@acme.test'},
                                                                    {'userPrincipalName': 'x@acme.onmicrosoft.com'}]})
        infra_sync.fill_from_m365(conn)
        d = DirectoryEnvironment.objects.get(organization=self.org)
        self.assertEqual((d.kind, d.tenant_id, d.primary_domain), ('entra', TENANT, 'acme.test'))

    def test_hooks_never_raise(self):
        with mock.patch('customer360.infra_sync.fill_from_rmm', side_effect=RuntimeError('boom')):
            self.make_device(Asset.objects.create(organization=self.org, name='WS', asset_type='computer'))
            infra_sync.after_rmm_sync(self.conn)
        with mock.patch('customer360.infra_sync.fill_from_unifi', side_effect=RuntimeError('boom')):
            infra_sync.after_unifi_sync(object())
        with mock.patch('customer360.infra_sync.fill_from_m365', side_effect=RuntimeError('boom')):
            infra_sync.after_m365_sync(object())

    def test_device_domain_parsing(self):
        self.assertEqual(infra_sync.device_domain({'Domain': 'CORP'}), 'CORP')
        self.assertEqual(infra_sync.device_domain({'DomainName': 'Corp.Example.Test.'}), 'corp.example.test')
        self.assertEqual(infra_sync.device_domain({'domain': 'WORKGROUP'}), '')
        self.assertEqual(infra_sync.device_domain({'domain': '"; DROP TABLE'}), '')
        self.assertEqual(infra_sync.device_domain(None), '')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReconciliationViewTests(SyncBase):

    def setUp(self):
        self.asset = Asset.objects.create(organization=self.org, name='WS-01', asset_type='computer',
                                          manufacturer='HP (documented)')
        self.device = self.make_device(self.asset)
        ra.apply_hardware(self.asset, self.device)
        self.row = FP.objects.get(target_id=self.asset.pk, field_name='manufacturer')
        self.url = reverse('customer360:reconciliation', args=[self.org.pk])
        self.decide = reverse('customer360:reconciliation_decide', args=[self.org.pk, self.row.pk])

    def test_queue_lists_conflict_with_source_and_time(self):
        self.login(self.tech)
        r = self.client.get(self.url)
        self.assertContains(r, 'HP (documented)')
        self.assertContains(r, 'Dell')
        self.assertContains(r, 'Ninja')
        self.assertContains(r, 'Accept')

    def test_accept_writes_value_marks_verified_and_audits(self):
        self.login(self.tech)
        r = self.client.post(self.decide, {'decision': 'accept'})
        self.assertEqual(r.status_code, 302)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.manufacturer, 'Dell')
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_SYNCED)
        self.assertIsNotNone(self.row.verified_at)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_field_provenance', object_id=self.row.pk).exists())
        # The RMM now owns the field, but it is verified: a new value is proposed.
        self.device.manufacturer = 'Lenovo'
        self.device.save()
        ra.apply_hardware(self.asset, self.device)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.manufacturer, 'Dell')
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_CONFLICT)

    def test_reject_keeps_documented(self):
        self.login(self.tech)
        self.client.post(self.decide, {'decision': 'reject'})
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.manufacturer, 'HP (documented)')
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_REJECTED)
        ra.apply_hardware(self.asset, self.device)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_REJECTED)

    def test_override_and_resume(self):
        self.login(self.tech)
        self.client.post(self.decide, {'decision': 'override'})
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_OVERRIDE)
        self.client.post(self.decide, {'decision': 'resume'})
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, FP.STATUS_CONFLICT)

    def test_accepting_placement_moves_the_asset(self):
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=self.asset.pk,
                                    target_type='location', target_id=self.branch.pk)
        infra_sync.fill_from_rmm(self.org)
        row = FP.objects.get(target_id=self.asset.pk, field_name='__location__')
        self.login(self.tech)
        self.client.post(reverse('customer360:reconciliation_decide', args=[self.org.pk, row.pk]),
                         {'decision': 'accept'})
        locs = set(Relationship.objects.filter(source_type='asset', source_id=self.asset.pk,
                                               target_type='location').values_list('target_id', flat=True))
        self.assertEqual(locs, {self.main.pk})

    def test_reader_cannot_decide(self):
        self.login(self.reader)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.post(self.decide, {'decision': 'accept'}).status_code, 403)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.manufacturer, 'HP (documented)')

    def test_outsider_and_customer_user_get_404(self):
        for user in (self.outsider, self.customer):
            self.login(user)
            self.assertEqual(self.client.get(self.url).status_code, 404)
            self.assertEqual(self.client.post(self.decide, {'decision': 'accept'}).status_code, 404)
        # A row of this customer addressed under another customer's URL.
        self.login(self.outsider)
        url = reverse('customer360:reconciliation_decide', args=[self.other.pk, self.row.pk])
        self.assertEqual(self.client.post(url, {'decision': 'accept'}).status_code, 404)

    def test_fill_button_needs_edit_and_runs(self):
        self.login(self.reader)
        fill = reverse('customer360:infra_fill', args=[self.org.pk])
        self.assertEqual(self.client.post(fill).status_code, 403)
        self.login(self.tech)
        r = self.client.post(fill)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_infrastructure').exists())
        page = self.client.get(reverse('customer360:infrastructure', args=[self.org.pk]))
        self.assertContains(page, 'Fill from integrations')
        self.assertContains(page, 'to review')
