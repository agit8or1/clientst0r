"""152.31: website and service monitors linked to a client site.

A monitor's optional site (monitoring.WebsiteMonitor.site) makes its result
count for that site on the dashboard's locations map (locations.site_status
`_monitors`, read only where the viewer holds monitoring_view) and lists it on
the site's page. Down is critical, warning or a failed check is a warning, a
recent good check is evidence, a stale or never-run check is never healthy.
"""
from datetime import timedelta

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base
from locations import site_status as ss
from locations.models import Location


def _monitor(org, site, **kw):
    from monitoring.models import WebsiteMonitor
    base = dict(organization=org, site=site, name='Portal', url='https://portal.example.test',
                status='active', check_interval_minutes=5, last_checked_at=timezone.now())
    base.update(kw)
    return WebsiteMonitor.objects.create(**base)


class SiteMonitorStatusTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        cls.org = Organization.objects.create(name='SM Co', slug='sm-co')
        cls.other = Organization.objects.create(name='SM Other', slug='sm-other')
        cls.loc = Location.objects.create(organization=cls.org, name='SM Site', latitude=1, longitude=1)

    def status(self, monitors=ss.ALL):
        return ss.compute([self.loc.pk], ss.Access(monitors=monitors))[self.loc.pk]

    def test_fresh_up_monitor_is_healthy_evidence(self):
        _monitor(self.org, self.loc)
        st = self.status()
        self.assertEqual(st['status'], 'healthy')
        self.assertIn('Website Portal up', st['reason'])
        self.assertEqual(st['monitors'], 1)

    def test_declared_down_is_critical_even_when_stale(self):
        _monitor(self.org, self.loc, status='down', alert_state='down',
                 last_checked_at=timezone.now() - timedelta(days=2))
        st = self.status()
        self.assertEqual(st['status'], 'critical')
        self.assertIn('Website Portal is down', st['reason'])

    def test_single_failed_check_and_warning_are_warnings(self):
        _monitor(self.org, self.loc, status='down')
        _monitor(self.org, self.loc, name='Mail', status='warning')
        st = self.status()
        self.assertEqual(st['status'], 'warning')
        self.assertIn('Website Portal failed its last check', st['problems'])
        self.assertIn('Website Mail needs attention', st['problems'])

    def test_stale_or_unchecked_is_unknown_not_healthy(self):
        _monitor(self.org, self.loc, last_checked_at=timezone.now() - timedelta(hours=3))
        _monitor(self.org, self.loc, name='New', last_checked_at=None)
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertIn('stale', st['reason'])

    def test_disabled_monitor_and_other_site_ignored(self):
        other_loc = Location.objects.create(organization=self.org, name='Elsewhere')
        _monitor(self.org, self.loc, is_enabled=False, status='down', alert_state='down')
        _monitor(self.org, other_loc, status='down', alert_state='down')
        _monitor(self.org, None, status='down', alert_state='down')
        st = self.status()
        self.assertEqual(st['status'], 'unknown')
        self.assertEqual(st['monitors'], 0)

    def test_customer_filter_and_source_off(self):
        # A shared site: another customer's monitor there counts only for
        # viewers who may read that customer's monitoring.
        _monitor(self.other, self.loc, status='down', alert_state='down')
        self.assertEqual(self.status({self.org.pk})['status'], 'unknown')
        self.assertEqual(self.status({self.other.pk})['status'], 'critical')
        self.assertEqual(self.status(None)['status'], 'unknown')

    def test_one_query_for_any_number_of_sites(self):
        locs = [Location.objects.create(organization=self.org, name=f'S{i}') for i in range(20)]
        for loc in locs:
            _monitor(self.org, loc)
        with CaptureQueriesContext(connection) as q:
            out = ss.compute([x.pk for x in locs], ss.Access(monitors=ss.ALL))
        self.assertEqual(len(q), 1)
        self.assertTrue(all(v['status'] == 'healthy' for v in out.values()))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SiteMonitorPagesTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.loc_a = Location.objects.create(organization=cls.a, name='Alpha HQ sm', latitude=40.1, longitude=-74.1)
        cls.loc_b = Location.objects.create(organization=cls.b, name='Bravo HQ sm', latitude=41.1, longitude=-75.1)
        cls.mon_a = _monitor(cls.a, cls.loc_a, name='Alpha portal sm', status='down', alert_state='down')

    def test_map_counts_the_monitor_for_staff_with_monitoring_view(self):
        data = self.login(self.su, self.a).get(reverse('locations:dashboard_map_data')).json()
        site = next(s for s in data['sites'] if s['name'] == 'Alpha HQ sm')
        self.assertEqual(site['status'], 'critical')
        self.assertIn('Website Alpha portal sm is down', site['reason'])
        self.assertIn('website monitors', data['sources'])

    def test_map_leaves_the_source_out_without_monitoring_view(self):
        # sales_rep: no monitoring_view (accounts.role_seeds); no assets_view
        # either, so no map at all; a customer user gets the WAN source only.
        r = self.login(self.cust_admin, self.a).get(reverse('locations:dashboard_map_data'))
        if r.status_code == 200:
            self.assertNotIn('website monitors', r.json()['sources'])
            self.assertNotIn('Alpha portal sm', r.content.decode())

    def test_site_page_lists_the_monitor(self):
        r = self.login(self.su, self.a).get(reverse('locations:location_detail', args=[self.loc_a.pk]))
        self.assertContains(r, 'Alpha portal sm')
        self.assertContains(r, reverse('monitoring:website_monitor_detail', args=[self.mon_a.pk]))

    def test_site_page_does_not_list_monitors_without_monitoring_view(self):
        r = self.login(self.cust_user, self.a).get(reverse('locations:location_detail', args=[self.loc_a.pk]))
        self.assertNotContains(r, 'Alpha portal sm', status_code=r.status_code)

    def test_form_offers_only_this_customers_sites(self):
        from monitoring.forms import WebsiteMonitorForm
        form = WebsiteMonitorForm(organization=self.a)
        sites = set(form.fields['site'].queryset)
        self.assertIn(self.loc_a, sites)
        self.assertNotIn(self.loc_b, sites)
        bad = WebsiteMonitorForm(data={'name': 'x', 'url': 'https://x.test', 'check_interval_minutes': 5,
                                       'ssl_warning_days': 30, 'domain_warning_days': 60,
                                       'site': self.loc_b.pk}, organization=self.a)
        self.assertFalse(bad.is_valid())
        self.assertIn('site', bad.errors)

    def test_create_with_site(self):
        from monitoring.models import WebsiteMonitor
        r = self.login(self.su, self.a).post(reverse('monitoring:website_monitor_create'), {
            'name': 'Alpha VPN sm', 'url': 'https://vpn.alpha.test', 'check_interval_minutes': 5,
            'is_enabled': 'on', 'ssl_warning_days': 30, 'domain_warning_days': 60, 'site': self.loc_a.pk})
        self.assertIn(r.status_code, (200, 302))
        m = WebsiteMonitor.objects.get(name='Alpha VPN sm')
        self.assertEqual(m.site_id, self.loc_a.pk)
        r = self.login(self.su, self.a).get(reverse('monitoring:website_monitor_detail', args=[m.pk]))
        self.assertContains(r, 'Alpha HQ sm')
