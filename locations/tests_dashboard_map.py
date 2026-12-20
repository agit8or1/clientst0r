"""152.6: the dashboard's client locations map.

Scope: the map endpoint answers only for customers the request reaches
(a scoped technician gets their scope, a customer user their own customer,
nobody gets another customer's site by calling it directly). Status: per-site
state from real site-linked records, unknown when nothing current monitors
the site, never healthy on missing or stale data. Performance: the number of
queries does not grow with the number of sites.
"""
import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff
from locations import site_status as ss
from locations.models import WAN, DashboardMapView, Location


class _MapData(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.loc_a = Location.objects.create(organization=cls.a, name='Alpha HQ qzx', street_address='1 Alpha Way',
                                            city='Atown', postal_code='1', latitude=40.1, longitude=-74.1)
        cls.loc_a_nocoord = Location.objects.create(organization=cls.a, name='Alpha Annex qzx',
                                                    street_address='2 Alpha Way', city='Atown', postal_code='1')
        cls.loc_b = Location.objects.create(organization=cls.b, name='Bravo HQ qzx', street_address='9 Bravo Rd',
                                            city='Btown', postal_code='2', latitude=41.1, longitude=-75.1)
        cls.loc_gone = Location.objects.create(organization=cls.gone, name='Gone HQ qzx', street_address='0 Gone',
                                               city='G', postal_code='3', latitude=42.0, longitude=-76.0)
        cls.scoped = staff('d2_map_scoped', 'tech_l2')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.set([cls.a])

    def data(self, user, org=None):
        return self.login(user, org).get(reverse('locations:dashboard_map_data'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapScopeTests(_MapData):

    def test_scoped_technician_without_customer_gets_no_other_customer(self):
        # A client-scoped technician has no Global View: the middleware puts
        # them in a customer they reach (core.middleware._first_staff_client).
        r = self.data(self.scoped)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        for leak in ('Bravo HQ qzx', '9 Bravo Rd', 'Bravo Qzx Co', 'Gone HQ qzx'):
            self.assertNotIn(leak, body)
        data = r.json()
        self.assertTrue({s['org_id'] for s in data['sites']} <= {self.a.pk, self.a1.pk})
        self.assertTrue({c['id'] for c in data['customers']} <= {self.a.pk, self.a1.pk})

    def test_scoped_technician_in_their_customer_gets_its_sites(self):
        r = self.data(self.scoped, self.a)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('Alpha HQ qzx', body)
        for leak in ('Bravo HQ qzx', '9 Bravo Rd', 'Bravo Qzx Co'):
            self.assertNotIn(leak, body)
        self.assertEqual({s['org_id'] for s in r.json()['sites']}, {self.a.pk})

    def test_shared_site_does_not_name_an_owner_out_of_reach(self):
        dc = Location.objects.create(organization=self.b, name='Bravo DC qzx', is_shared=True,
                                     street_address='5 Colo St', city='C', postal_code='4', latitude=39, longitude=-77)
        dc.associated_organizations.add(self.a)
        data = self.data(self.scoped, self.a).json()
        site = next(s for s in data['sites'] if s['name'] == 'Bravo DC qzx')
        self.assertEqual(site['org_id'], self.a.pk)
        self.assertNotIn('Bravo Qzx Co', json.dumps(data))

    def test_scoped_technician_cannot_select_another_customer(self):
        r = self.data(self.scoped, self.b)
        self.assertNotIn(b'Bravo HQ qzx', r.content)
        self.assertNotIn(b'9 Bravo Rd', r.content)

    def test_unrestricted_staff_and_superuser_see_every_active_customer(self):
        for user in (self.su, self.l2):
            data = self.data(user).json()
            names = {s['name'] for s in data['sites']}
            self.assertIn('Alpha HQ qzx', names, user.username)
            self.assertIn('Bravo HQ qzx', names, user.username)
            self.assertNotIn('Gone HQ qzx', names, user.username)   # inactive customer

    def test_customer_view_is_that_customer_only(self):
        for user in (self.su, self.scoped, self.cust_admin):
            r = self.data(user, self.a)
            self.assertNotIn(b'Bravo', r.content, user.username)
            if r.status_code == 200:
                self.assertEqual({s['org_id'] for s in r.json()['sites']}, {self.a.pk}, user.username)

    def test_customer_user_never_gets_global_view(self):
        for user in (self.cust_admin, self.cust_user):
            r = self.data(user)
            self.assertNotIn(b'Bravo', r.content, user.username)

    def test_missing_coordinates_counted_not_drawn(self):
        data = self.data(self.su, self.a).json()
        self.assertEqual(data['mapped'], 1)
        self.assertEqual(data['missing'], 1)
        self.assertIn('coords=missing', data['missing_url'])
        self.assertNotIn('Alpha Annex qzx', [s['name'] for s in data['sites']])

    def test_global_switch_and_module_switch(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.global_locations_map_enabled = False
        s.save()
        self.assertEqual(self.data(self.su).status_code, 403)
        self.assertEqual(self.data(self.su, self.a).status_code, 200)
        s.global_locations_map_enabled = True
        s.locations_map_enabled = False
        s.save()
        self.assertEqual(self.data(self.su, self.a).status_code, 403)
        self.assertEqual(self.data(self.su).status_code, 403)

    def test_anonymous_redirected(self):
        from django.test import Client
        r = Client().get(reverse('locations:dashboard_map_data'))
        self.assertIn(r.status_code, (302, 403))

    def test_missing_coords_list_filter(self):
        r = self.login(self.su, self.a).get(reverse('locations:location_list'), {'coords': 'missing'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Alpha Annex qzx')
        self.assertNotContains(r, 'Alpha HQ qzx')

    def test_popup_actions_follow_permissions(self):
        # 152.72: each site lists the keys of its links ("acts"); the URLs are
        # templates sent once per response ("actions").
        data = self.data(self.su, self.a).json()
        site = data['sites'][0]
        keys = set(site['acts'])
        self.assertTrue({'c360', 'assets', 'tickets', 'new_ticket', 'directions'} <= keys, keys)
        self.assertNotIn('actions', site)
        templates = {a['key']: a for a in data['actions']}
        self.assertTrue(keys <= set(templates))
        for a in templates.values():
            if a['external']:
                self.assertTrue(a['url'].startswith('https://www.openstreetmap.org/directions?'))
            else:
                self.assertTrue(a['url'].startswith('/'))
                self.assertFalse(set(a['url']) & {'<', '>', '"'})
        self.assertIn('{org}', templates['c360']['url'])
        self.assertIn('{site}', templates['assets']['url'])
        self.assertEqual(templates['assets']['url'].replace('{site}', str(site['id'])),
                         reverse('locations:location_detail', args=[site['id']]))
        self.assertEqual(templates['site']['url'].replace('{org}', str(site['org_id'])).replace('{site}', str(site['id'])),
                         reverse('customer360:site_sheet', args=[site['org_id'], site['id']]))
        cust = self.data(self.cust_admin, self.a)
        if cust.status_code == 200 and cust.json()['sites']:
            ckeys = set(cust.json()['sites'][0]['acts'])
            self.assertNotIn('c360', ckeys)
            self.assertNotIn('tickets', ckeys)

    def test_customer_user_status_ignores_staff_only_sources(self):
        from psa.models import TicketPriority
        self.t_a_internal.site = self.loc_a
        self.t_a_internal.priority = TicketPriority.objects.get(code='P1')
        self.t_a_internal.save()
        staff_site = self.data(self.su, self.a).json()['sites'][0]
        self.assertEqual(staff_site['status'], 'critical')
        cust = self.data(self.cust_admin, self.a)
        if cust.status_code == 200:
            site = cust.json()['sites'][0]
            self.assertEqual(site['status'], 'unknown')
            self.assertIsNone(site['open_tickets'])
            self.assertNotIn('critical ticket', json.dumps(site))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapWidgetContractTests(_MapData):

    def request(self, user, org):
        from django.test import RequestFactory
        req = RequestFactory().get('/')
        req.user = user
        req.current_organization = org
        req.is_staff_user = user.is_superuser or user.profile.user_type == 'staff'
        req.session = {}
        return req

    def test_gate_and_build(self):
        from locations.dashboard_map import build_map, gate_map
        req = self.request(self.su, None)
        self.assertTrue(gate_map(req))
        ctx = build_map(req, None, {'w': 14, 'h': 8, 'rows': 8}, {'filter': 'critical'})
        self.assertEqual(ctx['data_url'], reverse('locations:dashboard_map_data'))
        self.assertEqual(ctx['filter'], 'critical')
        self.assertTrue(ctx['global_view'])
        self.assertEqual(build_map(req, None, None, {'filter': '<script>'})['filter'], 'all')

    def test_gate_false_for_customer_user_in_global_view(self):
        from locations.dashboard_map import gate_map
        self.assertFalse(gate_map(self.request(self.cust_admin, None)))

    def test_template_renders_without_inline_styles_or_scripts(self):
        from django.template.loader import render_to_string

        from locations.dashboard_map import build_map
        html = render_to_string('core/dashboard/_w_map.html',
                                {'w': build_map(self.request(self.su, None), None, None, None)})
        self.assertIn('data-dashmap', html)
        self.assertNotIn('style=', html)
        self.assertNotIn('<script', html)
        self.assertIn('leaflet.markercluster/1.5.3/leaflet.markercluster.js', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapViewSaveTests(_MapData):

    def post(self, client, body):
        return client.post(reverse('locations:dashboard_map_view'), json.dumps(body),
                           content_type='application/json')

    def test_save_update_and_reset_own_row_per_view(self):
        c = self.login(self.su)
        self.assertEqual(self.post(c, {'lat': 40.5, 'lng': -74.25, 'zoom': 7}).status_code, 204)
        self.assertEqual(self.post(c, {'lat': 41.5, 'lng': -73.25, 'zoom': 8}).status_code, 204)
        row = DashboardMapView.objects.get(user=self.su)
        self.assertEqual((row.view_key, row.zoom), ('global', 8))
        self.assertEqual(self.data(self.su).json()['view'], {'lat': 41.5, 'lng': -73.25, 'zoom': 8})
        ca = self.login(self.su, self.a)
        self.assertEqual(self.post(ca, {'lat': 1, 'lng': 2, 'zoom': 3}).status_code, 204)
        self.assertEqual(DashboardMapView.objects.filter(user=self.su).count(), 2)
        self.assertEqual(self.post(c, {'reset': True}).status_code, 204)
        self.assertEqual(list(DashboardMapView.objects.filter(user=self.su).values_list('view_key', flat=True)),
                         [f'org:{self.a.pk}'])

    def test_rejects_bad_values(self):
        c = self.login(self.su)
        for body in ({'lat': 91, 'lng': 0, 'zoom': 3}, {'lat': 0, 'lng': 181, 'zoom': 3},
                     {'lat': 0, 'lng': 0, 'zoom': 0}, {'lat': 0, 'lng': 0, 'zoom': 25},
                     {'lat': 'NaN', 'lng': 0, 'zoom': 3}, {'lat': 0, 'lng': 0, 'zoom': True}, {}, []):
            self.assertEqual(self.post(c, body).status_code, 400, body)
        self.assertFalse(DashboardMapView.objects.exists())

    def test_refused_where_the_map_is_not_available(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.global_locations_map_enabled = False
        s.save()
        r = self.post(self.login(self.su), {'lat': 1, 'lng': 1, 'zoom': 3})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(DashboardMapView.objects.exists())

    def test_customer_user_writes_only_their_own_row(self):
        r = self.post(self.login(self.cust_admin, self.a), {'lat': 1, 'lng': 1, 'zoom': 3})
        self.assertIn(r.status_code, (204, 403))
        self.assertFalse(DashboardMapView.objects.exclude(user=self.cust_admin).exists())

    def test_csrf_enforced(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.su)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        r = c.post(reverse('locations:dashboard_map_view'), '{"lat":1,"lng":1,"zoom":3}',
                   content_type='application/json')
        self.assertEqual(r.status_code, 403)

    def test_get_not_allowed(self):
        self.assertEqual(self.login(self.su).get(reverse('locations:dashboard_map_view')).status_code, 405)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OlderMapEndpointScopeTests(_MapData):
    """152.30: locations:location_map_data and locations:global_location_map_data
    read the dashboard map's scope (dashboard_map.location_geojson): assets_view
    per customer, active customers only, the map switches, closed sites and
    unreached owners left out. Before, they checked reach only."""

    def get(self, name, user, org=None):
        return self.login(user, org).get(reverse(f'locations:{name}'))

    def names(self, r):
        return {f['properties']['name'] for f in r.json()['features']}

    def test_global_leaves_out_inactive_customers(self):
        r = self.get('global_location_map_data', self.su, self.a)
        self.assertEqual(r.status_code, 200)
        self.assertIn('Bravo HQ qzx', self.names(r))
        self.assertNotIn('Gone HQ qzx', self.names(r))

    def test_without_assets_view_refused(self):
        # sales_rep holds no assets_view anywhere (accounts.role_seeds).
        for name in ('global_location_map_data', 'location_map_data'):
            r = self.get(name, self.sales, self.a)
            self.assertIn(r.status_code, (302, 403), name)
            self.assertNotIn(b'Alpha HQ qzx', r.content, name)
            self.assertNotIn(b'Bravo HQ qzx', r.content, name)

    def test_switches_refuse(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.global_locations_map_enabled = False
        s.save()
        self.assertEqual(self.get('global_location_map_data', self.su, self.a).status_code, 403)
        self.assertEqual(self.get('location_map_data', self.su, self.a).status_code, 200)
        s.locations_map_enabled = False
        s.save()
        self.assertEqual(self.get('location_map_data', self.su, self.a).status_code, 403)

    def test_closed_site_left_out_and_shared_owner_masked(self):
        Location.objects.create(organization=self.a, name='Alpha Old qzx', status='closed',
                                latitude=40.2, longitude=-74.2)
        dc = Location.objects.create(organization=self.b, name='Bravo DC qzx', is_shared=True,
                                     latitude=39, longitude=-77)
        dc.associated_organizations.add(self.a)
        r = self.get('global_location_map_data', self.scoped, self.a)
        self.assertNotIn('Alpha Old qzx', self.names(r))
        site = next(f['properties'] for f in r.json()['features'] if f['properties']['name'] == 'Bravo DC qzx')
        self.assertIsNone(site['organization_id'])
        self.assertNotIn('Bravo Qzx Co', r.content.decode())
        r = self.get('location_map_data', self.scoped, self.a)
        self.assertEqual(self.names(r), {'Alpha HQ qzx', 'Bravo DC qzx'})

    def test_same_sites_as_the_dashboard_map(self):
        for user in (self.su, self.l2, self.scoped):
            g = self.names(self.get('global_location_map_data', user, self.a))
            d = {s['name'] for s in self.data(user).json()['sites']}
            if user is not self.scoped:   # the scoped technician has no Global View
                self.assertEqual(g, d, user.username)
            o = self.names(self.get('location_map_data', user, self.a))
            self.assertEqual(o, {s['name'] for s in self.data(user, self.a).json()['sites']}, user.username)

    def test_post_not_allowed(self):
        c = self.login(self.su, self.a)
        for name in ('global_location_map_data', 'location_map_data'):
            self.assertEqual(c.post(reverse(f'locations:{name}')).status_code, 405, name)

    def test_queries_do_not_grow_with_sites(self):
        c = self.login(self.su, self.a)
        url = reverse('locations:global_location_map_data')
        c.get(url)
        with CaptureQueriesContext(connection) as few:
            c.get(url)
        for i in range(30):
            Location.objects.create(organization=self.b, name=f'Bulk {i} qzx', latitude=30 + i / 10, longitude=-70)
        with CaptureQueriesContext(connection) as many:
            r = c.get(url)
        self.assertGreaterEqual(len(r.json()['features']), 30)
        self.assertEqual(len(few), len(many))


class SiteStatusTests(TestCase):
    """locations.site_status.compute from real site-linked records."""

    @classmethod
    def setUpTestData(cls):
        from django.core.management import call_command

        from core.models import Organization
        call_command('psa_seed_defaults', verbosity=0)
        cls.org = Organization.objects.create(name='SS Co', slug='d2-ss-co')
        cls.other = Organization.objects.create(name='SS Other', slug='d2-ss-other')
        cls.loc = Location.objects.create(organization=cls.org, name='Site', latitude=1, longitude=1)

    def full(self):
        from django.db.models import Q

        from integrations.rmm_visibility import RMMScope  # noqa: F401  (rmm off unless a test sets it)
        return ss.Access(wan=ss.ALL, tickets=ss.ALL, rmm=Q(), backups=ss.ALL)

    def status(self, access=None, loc=None):
        loc = loc or self.loc
        return ss.compute([loc.pk], access or self.full())[loc.pk]

    def wan(self, **kw):
        base = dict(location=self.loc, organization=self.org, name='Fiber', wan_type='fiber',
                    isp_name='ISP', monitoring_enabled=True, last_checked_at=timezone.now())
        base.update(kw)
        return WAN.objects.create(**base)

    def ticket(self, code, org=None, terminal=False):
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        return Ticket.objects.create(
            organization=org or self.org, subject='t', site=self.loc,
            status=TicketStatus.objects.filter(is_terminal=terminal).first(),
            priority=TicketPriority.objects.get(code=code), ticket_type=TicketType.objects.first(),
            queue=Queue.objects.first())

    def device(self, online=True, dtype='server', refreshed=None, asset_name='a'):
        from assets.models import Asset
        from hardware.models import HardwareDevice, HardwareModel, Manufacturer
        from integrations.models import RMMConnection, RMMDevice
        m, _ = Manufacturer.objects.get_or_create(name='D2 Co', slug='d2-co')
        hm, _ = HardwareModel.objects.get_or_create(manufacturer=m, model='X', slug='d2-x')
        asset = Asset.objects.create(organization=self.org, name=asset_name, asset_type='server')
        HardwareDevice.objects.create(organization=self.org, asset=asset, hardware_model=hm, site=self.loc)
        conn, _ = RMMConnection.objects.get_or_create(
            organization=self.org, name='D2 RMM',
            defaults={'provider_type': 'ninjaone', 'base_url': 'https://rmm.d2.test'})
        dev = RMMDevice.objects.create(
            organization=self.org, connection=conn, external_id=asset_name, device_name=asset_name,
            device_type=dtype, is_online=online, linked_asset=asset,
            data_refreshed_at=refreshed if refreshed is not None else timezone.now())
        return asset, dev

    def test_nothing_linked_is_unknown_not_healthy(self):
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertEqual(st['reason'], 'No monitoring linked to this site')

    def test_fresh_wan_is_healthy_with_reason(self):
        self.wan()
        st = self.status()
        self.assertEqual(st['status'], 'healthy')
        self.assertIn('WAN Fiber up', st['reason'])
        self.assertIsNotNone(st['last_update'])

    def test_stale_or_unchecked_wan_is_unknown(self):
        self.wan(last_checked_at=timezone.now() - timedelta(days=2))
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertIn('stale', st['reason'])
        WAN.objects.all().update(last_checked_at=None)
        self.assertEqual(self.status()['status'], 'unknown')

    def test_unmonitored_wan_is_not_evidence(self):
        self.wan(monitoring_enabled=False)
        self.assertEqual(self.status()['status'], 'unknown')

    def test_wan_down_is_critical(self):
        self.wan(alert_state='down')
        st = self.status()
        self.assertEqual(st['status'], 'critical')
        self.assertIn('WAN Fiber is down', st['reason'])

    def test_wan_check_error_is_warning(self):
        self.wan(last_check_result='error')
        self.assertEqual(self.status()['status'], 'warning')

    def test_tickets_set_status_and_counts(self):
        self.wan()
        self.ticket('P3')
        st = self.status()
        self.assertEqual((st['status'], st['open_tickets'], st['urgent_tickets']), ('healthy', 1, 0))
        self.ticket('P2')
        self.assertEqual(self.status()['status'], 'warning')
        self.ticket('P1')
        st = self.status()
        self.assertEqual(st['status'], 'critical')
        self.assertIn('1 critical ticket open', st['reason'])
        self.assertEqual(st['open_tickets'], 3)

    def test_closed_tickets_and_other_customers_ignored(self):
        self.ticket('P1', terminal=True)
        self.ticket('P1', org=self.other)
        st = self.status(ss.Access(wan=ss.ALL, tickets={self.org.pk}))
        self.assertEqual(st['status'], 'unknown')
        self.assertEqual(st['open_tickets'], 0)

    def test_source_off_is_left_out(self):
        self.ticket('P1')
        st = self.status(ss.Access(wan=ss.ALL))
        self.assertEqual(st['status'], 'unknown')
        self.assertIsNone(st['open_tickets'])

    def test_site_outage_incident_is_critical(self):
        from psa.routing.models import AlertIncident
        t = self.ticket('P3')
        AlertIncident.objects.create(organization=self.org, site_key='rmm:1', ticket=t, member_count=4)
        st = self.status()
        self.assertEqual(st['status'], 'critical')
        self.assertIn('Site outage: 4 devices offline together', st['reason'])

    def test_onsite_visit_reported(self):
        from psa.models import TicketAppointment
        t = self.ticket('P3')
        start = timezone.now() + timedelta(days=1)
        TicketAppointment.objects.create(organization=self.org, ticket=t, start=start,
                                         end=start + timedelta(hours=1), mode='onsite', site=self.loc)
        self.assertIsNotNone(self.status()['next_visit'])

    def test_rmm_devices(self):
        self.device(online=True, asset_name='srv1')
        st = self.status()
        self.assertEqual((st['status'], st['endpoints'], st['offline']), ('healthy', 1, 0))
        self.device(online=False, dtype='server', asset_name='srv2')
        st = self.status()
        self.assertEqual(st['status'], 'warning')
        self.assertIn('1 server or network device offline', st['reason'])

    def test_all_devices_offline_is_critical(self):
        self.device(online=False, dtype='workstation', asset_name='w1')
        self.device(online=False, dtype='workstation', asset_name='w2')
        st = self.status()
        self.assertEqual(st['status'], 'critical')
        self.assertIn('All 2 monitored devices offline', st['reason'])

    def test_single_workstation_offline_is_not_healthy(self):
        self.device(online=False, dtype='workstation', asset_name='lone')
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertIn('only monitored device is offline', st['reason'])

    def test_stale_rmm_data_is_unknown(self):
        self.device(online=True, refreshed=timezone.now() - timedelta(days=3), asset_name='old')
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertIn('not reported recently', st['reason'])

    def test_rmm_alerts(self):
        from integrations.models import RMMAlert
        _, dev = self.device(online=True, asset_name='al')
        RMMAlert.objects.create(organization=self.org, connection=dev.connection, device=dev, external_id='x1',
                                alert_type='disk', message='m', severity='critical', triggered_at=timezone.now())
        st = self.status()
        self.assertEqual((st['status'], st['critical_alerts']), ('critical', 1))

    def test_rmm_scope_respected(self):
        from django.db.models import Q
        self.device(online=False, dtype='workstation', asset_name='x1')
        self.device(online=False, dtype='workstation', asset_name='x2')
        st = self.status(ss.Access(wan=ss.ALL, rmm=Q(organization_id__in=[self.other.pk])))
        self.assertEqual((st['status'], st['endpoints']), ('unknown', 0))

    def test_backup_alert_on_site_asset(self):
        from backup_monitoring.models import BackupAlert
        asset, _ = self.device(online=True, asset_name='bk')
        BackupAlert.objects.create(organization=self.org, asset=asset, kind='failed', severity='warning',
                                   title='Backup failed', dedup_key='d2-bk')
        st = self.status()
        self.assertEqual(st['status'], 'warning')
        self.assertIn('1 backup alert', st['reason'])
        st = self.status(ss.Access(wan=ss.ALL, rmm=None, backups={self.other.pk}))
        self.assertEqual(st['status'], 'unknown')

    def test_query_count_does_not_grow_with_sites(self):
        def count(n):
            locs = [Location.objects.create(organization=self.org, name=f'S{n}-{i}', latitude=1, longitude=1)
                    for i in range(n)]
            for loc in locs:
                WAN.objects.create(location=loc, organization=self.org, name='w', wan_type='fiber',
                                   isp_name='i', monitoring_enabled=True, last_checked_at=timezone.now())
            self.device(online=True, asset_name=f'qc{n}')
            with CaptureQueriesContext(connection) as ctx:
                ss.compute([loc.pk for loc in locs], self.full())
            return len(ctx.captured_queries)
        self.assertEqual(count(3), count(40))

    def test_sites_selected_by_subquery_give_the_same_statuses(self):
        # 152.75: map_data passes the mapped-site query instead of the id list
        # (`within`); rows of sites outside `location_ids` are ignored.
        other = Location.objects.create(organization=self.org, name='Other', latitude=2, longitude=2)
        self.wan(status='down', alert_state='down')
        WAN.objects.create(location=other, organization=self.org, name='o', wan_type='fiber', isp_name='i',
                           monitoring_enabled=True, last_checked_at=timezone.now())
        self.ticket('P1')
        self.device(online=False, dtype='server', asset_name='sub1')
        ids, now = [self.loc.pk], timezone.now()
        by_ids = ss.compute(ids, self.full(), now=now)
        within = Location.objects.filter(pk__in=[self.loc.pk, other.pk]).values('id')
        by_query = ss.compute(ids, self.full(), now=now, within=within)
        self.assertEqual(by_query, by_ids)
        self.assertEqual(set(by_query), {self.loc.pk})
        self.assertEqual(by_query[self.loc.pk]['status'], 'critical')


    def test_backup_counts_equal_with_and_without_bound_asset_ids(self):
        # 152.78: past BACKUP_BIND_LIMIT assets the backup source reads the
        # open alerts of its customers instead of binding every asset id.
        from unittest import mock

        from backup_monitoring.models import BackupAlert
        a1, _ = self.device(online=True, asset_name='bb1')
        a2, _ = self.device(online=True, asset_name='bb2')
        from assets.models import Asset
        elsewhere = Asset.objects.create(organization=self.org, name='not here', asset_type='server')
        for i, (asset, sev) in enumerate(((a1, 'critical'), (a2, 'warning'), (a2, 'warning'), (elsewhere, 'critical'))):
            BackupAlert.objects.create(organization=self.org, asset=asset, kind='failed', severity=sev,
                                       title='Backup failed', dedup_key=f'd2-bb{i}')
        BackupAlert.objects.create(organization=self.other, asset=a1, kind='failed', severity='critical',
                                   title='Other customer', dedup_key='d2-bb-other')
        now = timezone.now()
        for backups in (ss.ALL, {self.org.pk}, {self.other.pk}):
            access = ss.Access(wan=ss.ALL, rmm=None, backups=backups)
            bound = ss.compute([self.loc.pk], access, now=now)
            with mock.patch.object(ss, 'BACKUP_BIND_LIMIT', 0):
                unbound = ss.compute([self.loc.pk], access, now=now)
            self.assertEqual(unbound, bound)
        st = ss.compute([self.loc.pk], ss.Access(wan=ss.ALL, rmm=None, backups={self.org.pk}), now=now)[self.loc.pk]
        self.assertIn('1 critical backup alert', st['reason'])
        self.assertIn('2 backup alerts', st['problems'])


    def test_rmm_alert_counts_equal_with_and_without_bound_device_ids(self):
        # 152.78: past BIND_LIMIT devices the RMM alerts are read through the
        # viewer's RMM scope instead of binding every device id.
        from unittest import mock

        from django.db.models import Q

        from integrations.models import RMMAlert
        _a1, d1 = self.device(online=True, asset_name='ra1')
        _a2, d2 = self.device(online=False, asset_name='ra2')
        for i, (dev, sev) in enumerate(((d1, 'critical'), (d1, 'warning'), (d2, 'critical'), (d2, 'info'))):
            RMMAlert.objects.create(organization=self.org, connection=dev.connection, device=dev,
                                    external_id=f'ra{i}', alert_type='x', message='m', severity=sev,
                                    status='active', triggered_at=timezone.now())
        RMMAlert.objects.create(organization=self.org, connection=d1.connection, device=d1, external_id='ra-old',
                                alert_type='x', message='m', severity='critical', status='resolved',
                                triggered_at=timezone.now())
        now = timezone.now()
        for rmm in (Q(), Q(organization_id=self.org.pk), Q(organization_id=self.other.pk)):
            access = ss.Access(wan=ss.ALL, rmm=rmm)
            bound = ss.compute([self.loc.pk], access, now=now)
            with mock.patch.object(ss, 'BIND_LIMIT', 0):
                unbound = ss.compute([self.loc.pk], access, now=now)
            self.assertEqual(unbound, bound)
        st = ss.compute([self.loc.pk], ss.Access(wan=ss.ALL, rmm=Q()), now=now)[self.loc.pk]
        self.assertEqual(st['status'], 'critical')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapEtagTests(_MapData):
    """152.74 / 152.78: the refresh answers 304 when this viewer's map is
    unchanged; the ETag comes from the answer's head and the site signatures
    (the body is encoded only for a 200)."""

    def get(self, c, etag=None):
        extra = {'HTTP_IF_NONE_MATCH': etag} if etag else {}
        return c.get(reverse('locations:dashboard_map_data'), **extra)

    def test_unchanged_map_answers_304_without_a_body(self):
        c = self.login(self.su)
        first = self.get(c)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first['ETag'].startswith('"dm-'))
        again = self.get(c, first['ETag'])
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b'')
        self.assertEqual(again['ETag'], first['ETag'])

    def test_a_status_change_gives_a_new_answer(self):
        c = self.login(self.su)
        first = self.get(c)
        WAN.objects.create(location=self.loc_a, organization=self.a, name='Fiber', wan_type='fiber',
                           isp_name='i', monitoring_enabled=True, status='down', last_checked_at=timezone.now())
        second = self.get(c, first['ETag'])
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second['ETag'], first['ETag'])
        self.assertIn('generated_at', second.json())

    def test_another_viewer_never_gets_304_for_a_different_map(self):
        su_etag = self.get(self.login(self.su))['ETag']
        r = self.get(self.login(self.scoped), su_etag)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Bravo HQ qzx', r.content.decode())

    def test_body_is_valid_json_with_every_field(self):
        d = self.get(self.login(self.su)).json()
        for key in ('sites', 'truncated', 'generated_at', 'sources'):
            self.assertIn(key, d)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapTruncatedTests(_MapData):
    """152.78: when the map stops at MAX_SITES the source queries select the
    drawn sites with a subquery (sites up to the last one drawn, in the map's
    order) instead of binding every site id; the answer is the same."""

    def setUp(self):
        super().setUp()
        from core.models import Organization
        self.c_org = Organization.objects.create(name='Charlie qzx', slug='d2-charlie')
        # Several sites per customer around the cut, and a shared site of no
        # customer (a customer's site names are unique, so ties are among
        # sites of no customer only).
        for i, (org, name) in enumerate(((self.a, 'Alpha Two'), (self.b, 'Bravo One'), (self.b, 'Bravo Two'),
                                         (self.c_org, 'Zulu'), (None, 'Shared nowhere'))):
            loc = Location.objects.create(organization=org, name=name, latitude=30 + i, longitude=-70 - i,
                                          is_shared=org is None)
            WAN.objects.create(location=loc, organization=org or self.a, name=f'w{i}', wan_type='fiber',
                               isp_name='i', monitoring_enabled=True, status='down' if i % 2 else 'up',
                               last_checked_at=timezone.now())

    def body(self, c):
        r = c.get(reverse('locations:dashboard_map_data'))
        self.assertEqual(r.status_code, 200)
        d = r.json()
        d.pop('generated_at')
        return d

    def test_same_sites_and_statuses_as_binding_every_id(self):
        from unittest import mock

        from locations import dashboard_map as dm
        now = timezone.now()
        for user in (self.su, self.scoped):
            for limit in (1, 2, 3, 4, 6):
                with self.subTest(user=user.username, limit=limit), \
                        mock.patch('django.utils.timezone.now', return_value=now), \
                        mock.patch.object(dm, 'MAX_SITES', limit):
                    c = self.login(user)
                    cut = self.body(c)
                    with mock.patch.object(dm, '_drawn_sites', side_effect=AssertionError('not truncated')) \
                            if not cut['truncated'] else mock.patch.object(ss, 'compute', wraps=ss.compute) as spy:
                        again = self.body(c)
                    if cut['truncated']:
                        self.assertIsNotNone(spy.call_args.kwargs['within'])
                        with mock.patch.object(dm, '_drawn_sites', return_value=None):
                            by_ids = self.body(c)
                        self.assertEqual(cut, by_ids)
                    self.assertEqual(cut, again)

    def test_drawn_sites_cover_every_drawn_site(self):
        from django.db.models import Q

        from locations import dashboard_map as dm
        mapped = Location.objects.exclude(status='closed').filter(
            Q(organization__isnull=True) | Q(organization__is_active=True)).filter(
            latitude__isnull=False, longitude__isnull=False)
        ordered = list(mapped.order_by('organization__name', 'name').values('id', 'organization__name', 'name'))
        for n in range(1, len(ordered) + 1):
            drawn = ordered[:n]
            last = (drawn[-1]['organization__name'], drawn[-1]['name'])
            got = set(dm._drawn_sites(mapped, last).values_list('id', flat=True))
            self.assertTrue({r['id'] for r in drawn} <= got, n)
            if last[0] is None:
                continue        # cut among the sites of no customer: every mapped site
            # Never more than the ties with the last site and sites of no customer.
            extra = {r['id'] for r in ordered[n:]
                     if r['organization__name'] is not None and (r['organization__name'], r['name']) != last}
            self.assertFalse(got & extra, n)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardMapQueryBudgetTests(_MapData):

    def test_endpoint_queries_do_not_grow_with_sites(self):
        c = self.login(self.su)
        url = reverse('locations:dashboard_map_data')
        c.get(url)

        def run():
            with CaptureQueriesContext(connection) as ctx:
                r = c.get(url)
            self.assertEqual(r.status_code, 200)
            return len(ctx.captured_queries), len(r.json()['sites'])

        before, n1 = run()
        for i in range(30):
            org = self.a if i % 2 else self.b
            loc = Location.objects.create(organization=org, name=f'Bulk {i}', latitude=10 + i / 10, longitude=20)
            WAN.objects.create(location=loc, organization=org, name='w', wan_type='fiber', isp_name='i',
                               monitoring_enabled=True, last_checked_at=timezone.now())
        after, n2 = run()
        self.assertEqual(n2, n1 + 30)
        self.assertEqual(before, after)


class MapLibraryLoaderTests(SimpleTestCase):
    """static/js/dashboard_map.js loads Leaflet and its stylesheets only from this site's /static/ files: never
    another origin, uploaded media or a path that climbs out of /static/ (CodeQL js/xss-through-dom, 117.144)."""

    HARNESS = r"""
const fs = require('fs'); const src = fs.readFileSync(process.argv[1], 'utf8');
const body = src.slice(src.indexOf('    function sameOrigin'), src.indexOf('    function csrfToken'));
global.window = {location: {href: 'https://app.example/core/dashboard/', origin: 'https://app.example'}};
const f = new Function(body + '\nreturn staticAsset;')();
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(f)));
"""

    def test_only_static_files_of_this_site_load(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('node is not installed')
        cases = {
            '/static/vendor/leaflet/1.9.4/leaflet.js': '/static/vendor/leaflet/1.9.4/leaflet.js',
            '/static/css/dashboard_map.abc12.css': '/static/css/dashboard_map.abc12.css',
            '/media/uploads/evil.js': '', 'https://cdn.example.net/static/a.js': '', '//other.example/static/a.js': '',
            '/static/../media/a.js': '', '/static/%2e%2e/media/a.js': '', 'javascript:alert(1)': '',
            '/static/page.html': '', '': '',
        }
        path = Path(settings.BASE_DIR) / 'static' / 'js' / 'dashboard_map.js'
        res = subprocess.run([node, '-e', self.HARNESS, str(path), json.dumps(list(cases))],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), list(cases.values()))
