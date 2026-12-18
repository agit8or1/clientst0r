"""Audit 2026-12-16 (152.70-152.79): dashboard performance regression checks.

None of these depends on timing. They pin what the benchmark
(scripts/bench/dashboard_bench.py, docs/DASHBOARD.md "Performance") found and
fixed:

* the dashboard page, every widget body, the figures refresh, the map data
  and the add-widget templates run the same number of queries whether the
  installation has few or many clients, also for a client-scoped technician
  whose scope grows with them (152.71: the scope walk was a query per client);
* the client health list reads stored headline figures (152.73) and gives
  exactly the rows the full per-signal computation gives, for every role;
* the map data names each site's links by key, with URL templates once per
  response (152.72), stays under a per-site size ceiling and answers 304 when
  nothing changed (152.74);
* the dashboard page no longer carries the hidden widgets' panels; they come
  from their own endpoint, gated per widget (152.70);
* nothing on the dashboard opens an outbound connection while rendering;
* cached dashboard data is kept per user and per customer.
"""
import io
import json
import socket
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff
from locations.models import WAN, Location

_seq = [0]


def _add_clients(n):
    """n active clients, each with a mapped site, a website monitor and a
    health snapshot computed by the real scorer."""
    from health_score import scoring
    from monitoring.models import WebsiteMonitor
    out = []
    for _ in range(n):
        _seq[0] += 1
        i = _seq[0]
        org = Organization.objects.create(name=f'Perf Client {i:03d}', slug=f'perf-client-{i}')
        Location.objects.create(organization=org, name=f'Perf site {i}', street_address=f'{i} Perf Way',
                                city='P', postal_code='1', latitude=40 + i / 100, longitude=-80 - i / 100)
        WebsiteMonitor.objects.create(organization=org, name='Web', url=f'https://perf{i}.example',
                                      status='active', last_checked_at=timezone.now())
        scoring.compute_and_save(org)
        out.append(org)
    return out


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardQueriesDoNotGrowWithClientsTests(R681Base):
    """Query counts with 10 extra clients and with 10 more must be equal."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.scoped = staff('perf_scoped', 'tech_l2')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()

    def _grow(self, n):
        orgs = _add_clients(n)
        self.scoped.profile.scope_organizations.add(self.a, *orgs)

    def _urls(self, client):
        page = client.get(reverse('core:dashboard'))
        self.assertEqual(page.status_code, 200)
        urls = [reverse('core:dashboard'), reverse('core:dashboard_kpis'),
                reverse('core:dashboard_panel_templates'), reverse('locations:dashboard_map_data')]
        for p in page.context['grid'] + page.context['grid_hidden']:
            urls.append(reverse('core:dashboard_widget', args=[p.key]) + f'?w={p.w}&h={p.h}')
        return urls

    def _counts(self, user, org):
        c = self.login(user, org)
        counts = {}
        for url in self._urls(c):
            c.get(url)   # warm (per-process caches, lazy imports)
            with CaptureQueriesContext(connection) as ctx:
                r = c.get(url)
            counts[url] = (r.status_code, len(ctx.captured_queries))
        return counts

    def _assert_flat(self, user, org=None):
        # Both sizes are past the client switcher's inline list (ten
        # customers), whose recent-clients read starts above it by design.
        self._grow(10)
        cache.clear()
        small = self._counts(user, org)
        self._grow(10)
        cache.clear()
        large = self._counts(user, org)
        grown = {u: (small[u], large.get(u)) for u in small if large.get(u) != small[u]}
        self.assertEqual(grown, {}, 'query count or status changed with the number of clients')

    def test_superuser_global_view(self):
        self._assert_flat(self.su)

    def test_technician_global_view(self):
        self._assert_flat(self.l2)

    def test_scoped_technician_scope_grows(self):
        # 152.71: the client scope was walked with a query per selected client.
        self._assert_flat(self.scoped, self.a)

    def test_superuser_in_one_client(self):
        self._assert_flat(self.su, self.a)


class ScopeWalkTests(R681Base):

    def test_many_roots_equal_the_per_root_walk_in_bounded_queries(self):
        from core.utils import descendant_org_ids, descendant_org_ids_many
        roots = [self.a.pk, self.b.pk] + [o.pk for o in _add_clients(6)]
        expected = set()
        for r in roots:
            expected |= descendant_org_ids(r)
        with CaptureQueriesContext(connection) as ctx:
            got = descendant_org_ids_many(roots)
        self.assertEqual(got, expected)
        self.assertIn(self.a1.pk, got, 'subsidiary of a selected client')
        self.assertLessEqual(len(ctx.captured_queries), 5, 'one query per tree level at most')
        self.assertEqual(descendant_org_ids_many([]), set())


class HealthHeadlineFiguresTests(R681Base):
    """152.73: the list reads the stored per-permission figures and gives the
    same rows as decoding every signal (snapshots stored before the figures
    existed are still read that way)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        _add_clients(4)
        from health_score import scoring
        for org in (cls.a, cls.b):
            scoring.compute_and_save(org)

    def _request(self, user):
        from django.test import RequestFactory
        r = RequestFactory().get('/')
        r.user = user
        r.current_organization = None
        r.is_staff_user = True
        r.session = {}
        return r

    def test_fill_variants_command_backfills_only_missing_figures(self):
        from django.core.management import call_command

        from health_score.models import CustomerHealthSnapshot
        from health_score.present import variants
        snap = CustomerHealthSnapshot.objects.filter(client=self.a).order_by('-date', '-computed_at').first()
        expected = snap.variants
        self.assertTrue(expected)
        CustomerHealthSnapshot.objects.filter(pk=snap.pk).update(variants={})
        before = dict(CustomerHealthSnapshot.objects.exclude(pk=snap.pk).values_list('pk', 'variants'))
        out = io.StringIO()
        call_command('compute_health_scores', '--fill-variants', stdout=out)
        self.assertIn('Snapshots given headline figures: 1', out.getvalue())
        snap.refresh_from_db()
        self.assertEqual(snap.variants, expected)
        self.assertEqual(snap.variants, variants(snap.dimensions))
        after = dict(CustomerHealthSnapshot.objects.exclude(pk=snap.pk).values_list('pk', 'variants'))
        self.assertEqual(after, before, 'snapshots that had figures are left as they were')

    def test_variants_cover_every_permission_combination(self):
        from health_score.models import CustomerHealthSnapshot
        from health_score.present import REQUIREMENTS
        snap = CustomerHealthSnapshot.objects.filter(client=self.a).first()
        self.assertEqual(len(snap.variants), 2 ** len(REQUIREMENTS))
        for v in snap.variants.values():
            self.assertEqual(len(v), 4)

    def test_rows_equal_the_full_computation_for_every_role(self):
        from core import dashboard_ops as ops
        from health_score.models import CustomerHealthSnapshot
        users = (self.su, self.msp_admin, self.manager, self.l1, self.l2, self.l3, self.sales)
        with_variants = {}
        for u in users:
            with_variants[u.pk] = ops.build_health(self._request(u), None, {'rows': 20})
        stored = dict(CustomerHealthSnapshot.objects.values_list('pk', 'variants'))
        CustomerHealthSnapshot.objects.update(variants={})
        try:
            for u in users:
                legacy = ops.build_health(self._request(u), None, {'rows': 20})
                self.assertEqual(with_variants[u.pk], legacy, u.username)
        finally:
            for pk, v in stored.items():
                CustomerHealthSnapshot.objects.filter(pk=pk).update(variants=v)

    def test_reader_answers_like_hidden_requirements(self):
        from health_score import permissions
        from health_score.models import HealthScoreConfig
        clients = list(Organization.objects.filter(is_active=True))
        for u in (self.su, self.msp_admin, self.manager, self.l1, self.l2, self.l3, self.sales,
                  self.cust_admin, self.cust_user):
            read = permissions.hidden_requirements_reader(u)
            for c in clients:
                cfg = HealthScoreConfig.for_client(c)
                self.assertEqual(read(c, cfg), permissions.hidden_requirements(u, c, cfg), (u.username, c.name))

    def test_list_does_not_decode_signals_when_figures_are_stored(self):
        from core import dashboard_ops as ops
        with CaptureQueriesContext(connection) as ctx:
            ops.build_health(self._request(self.su), None, {'rows': 5})
        for q in ctx.captured_queries:
            if 'customer_health' in q['sql'] or 'health_score' in q['sql']:
                self.assertNotIn('"dimensions"', q['sql'].split(' FROM ')[0], q['sql'][:200])


class VariantFromTextTests(SimpleTestCase):
    """152.78: the widget reads one stored variant from the JSON text; the
    answer equals decoding the whole object, for every key and format."""

    def test_equals_full_decode_for_every_key_and_format(self):
        import itertools
        import json as _json

        from core.dashboard_ops import _variant_from_text
        from health_score.present import REQUIREMENTS, variant_key
        stored = {}
        for n in range(len(REQUIREMENTS) + 1):
            for i, hidden in enumerate(itertools.combinations(REQUIREMENTS, n)):
                stored[variant_key(hidden)] = [None if i % 5 == 0 else 50.5 + i, i, 9, bool(i % 2)]
        texts = (_json.dumps(stored), _json.dumps(stored, separators=(',', ':')),
                 _json.dumps(stored, indent=2), _json.dumps(dict(reversed(list(stored.items())))))
        for text in texts:
            for key, want in stored.items():
                self.assertEqual(_variant_from_text(text, key), want, (key, text[:40]))
            self.assertIsNone(_variant_from_text(text, 'nope'))
        for empty in ('', None, '{}', '[]', 'not json'):
            self.assertIsNone(_variant_from_text(empty, ''))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MapPayloadTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.loc = Location.objects.create(organization=cls.a, name='Perf HQ', street_address='1 Long Street Name',
                                          city='Somewhere', state='ST', postal_code='12345',
                                          latitude=40.5, longitude=-74.5)
        WAN.objects.create(location=cls.loc, organization=cls.a, name='Primary fibre', wan_type='fiber',
                           isp_name='Example ISP', monitoring_enabled=True, last_checked_at=timezone.now(),
                           last_check_result='up')
        _add_clients(6)

    def test_links_are_keys_with_templates_once(self):
        data = self.login(self.su).get(reverse('locations:dashboard_map_data')).json()
        self.assertGreaterEqual(len(data['sites']), 7)
        for s in data['sites']:
            self.assertNotIn('actions', s)
            self.assertTrue(set(s['acts']) <= {a['key'] for a in data['actions']})

    def test_per_site_size_ceiling(self):
        # Measured 2026-12-16: about 600 bytes for a site with a WAN link and
        # every link; the ceiling leaves room without letting a site carry its
        # URLs (or another bulky field) again unnoticed.
        data = self.login(self.su).get(reverse('locations:dashboard_map_data')).json()
        for s in data['sites']:
            size = len(json.dumps(s, separators=(',', ':')))
            self.assertLessEqual(size, 900, (s['name'], size))

    def test_unchanged_data_answers_304_and_a_change_answers_200(self):
        c = self.login(self.su)
        url = reverse('locations:dashboard_map_data')
        first = c.get(url)
        etag = first['ETag']
        self.assertTrue(etag)
        again = c.get(url, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b'')
        WAN.objects.filter(location=self.loc).update(status='down', alert_state='down')
        changed = c.get(url, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed['ETag'], etag)

    def test_etag_never_answers_for_data_the_user_may_not_see(self):
        url = reverse('locations:dashboard_map_data')
        su_etag = self.login(self.su).get(url)['ETag']
        r = self.login(self.cust_admin, self.a).get(url, HTTP_IF_NONE_MATCH=su_etag)
        self.assertIn(r.status_code, (200, 403))
        if r.status_code == 200:
            self.assertNotIn('Bravo', r.content.decode())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PanelTemplatesTests(R681Base):

    def test_page_does_not_carry_hidden_panels(self):
        r = self.login(self.su).get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['grid_hidden'])
        self.assertNotContains(r, 'data-dash-tpl=')
        self.assertContains(r, reverse('core:dashboard_panel_templates'))

    def test_endpoint_lists_exactly_the_hidden_widgets(self):
        c = self.login(self.su)
        page = c.get(reverse('core:dashboard'))
        r = c.get(reverse('core:dashboard_panel_templates'))
        self.assertEqual(r.status_code, 200)
        import re
        keys = set(re.findall(r'data-dash-tpl="([a-z0-9_]+)"', r.content.decode()))
        self.assertEqual(keys, {p.key for p in page.context['grid_hidden']})
        self.assertEqual(r['Cache-Control'], 'no-store')

    def test_customer_user_gets_no_msp_only_widget(self):
        from core import dashboard_widgets as dw
        r = self.login(self.cust_admin, self.a).get(reverse('core:dashboard_panel_templates'))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        for key in dw.MSP_ONLY:
            self.assertNotIn(f'data-dash-tpl="{key}"', body)

    def test_anonymous_is_sent_to_sign_in(self):
        from django.test import Client
        r = Client().get(reverse('core:dashboard_panel_templates'))
        self.assertEqual(r.status_code, 302)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RenderOpensNoConnectionTests(R681Base):
    """Integration health comes from stored rows; no dashboard request may
    open a network connection (a slow provider must never hold a page)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        Location.objects.create(organization=cls.a, name='Net HQ', latitude=40, longitude=-74)

    def test_every_dashboard_request_is_local(self):
        calls = []

        def refuse(sock, address):
            calls.append(address)
            raise OSError('outbound connection attempted during a dashboard render')

        for user, org in ((self.su, None), (self.su, self.a), (self.l2, self.a), (self.cust_admin, self.a)):
            c = self.login(user, org)
            with mock.patch.object(socket.socket, 'connect', refuse):
                page = c.get(reverse('core:dashboard'))
                self.assertEqual(page.status_code, 200)
                urls = [reverse('core:dashboard_kpis'), reverse('core:dashboard_panel_templates'),
                        reverse('locations:dashboard_map_data'), reverse('integrations:status_strip')]
                urls += [reverse('core:dashboard_widget', args=[p.key])
                         for p in page.context['grid'] + page.context['grid_hidden']]
                for url in urls:
                    r = c.get(url)
                    self.assertLess(r.status_code, 500, url)
        self.assertEqual(calls, [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CachedDataIsolationTests(R681Base):
    """The integration strip / Connected services list is cached for a few
    seconds; the cache key carries the user and the customer, so one user's
    entry never answers for another."""

    def _request(self, user, org):
        from django.test import RequestFactory
        r = RequestFactory().get('/')
        r.user = user
        r.current_organization = org
        r.session = {}
        return r

    def test_key_has_user_and_customer(self):
        from integrations import status_strip
        keys = {status_strip._cache_key(self._request(u, o))
                for u in (self.su, self.l2) for o in (None, self.a, self.b)}
        self.assertEqual(len(keys), 6)

    def test_an_entry_of_one_user_is_not_served_to_another(self):
        from integrations import health_overview, status_strip
        real = health_overview.collect
        with mock.patch.object(health_overview, 'collect', side_effect=real) as collect:
            status_strip.all_items(self._request(self.su, None))
            status_strip.all_items(self._request(self.su, None))
            self.assertEqual(collect.call_count, 1, 'the same user and view is served from the cache')
            status_strip.all_items(self._request(self.l2, None))
            self.assertEqual(collect.call_count, 2, 'another user is computed for themselves')
            status_strip.all_items(self._request(self.su, self.a))
            self.assertEqual(collect.call_count, 3, 'another customer is computed for itself')
