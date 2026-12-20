"""152.17 Connected services dashboard widget (integrations/dashboard_services.py).

Tiles come from the status strip's stored health (no provider call); green
only for a current successful sync, failing red, partial / stale amber;
turned-off and never-configured connections have no tile (152.80). Scope follows the
strip (MSP staff, scoped technicians see their customers only, customer users
nothing). The recommended layout gives the widget its cell only with a
configured connection, and the header strip is left out while the widget is
on the grid.
"""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.tests_access_groups import login
from core import dashboard_layout as dl
from core import dashboard_widgets as dw
from integrations import dashboard_services as ds
from integrations import health
from integrations.models import PSAConnection
from integrations.tests_status_strip import Base, global_client, make_rmm, req
from psa.tests._base import TEST_MIDDLEWARE


def tiles(user, org=None, size=None, settings=None):
    ctx = ds.build_services(req(user, org), org, size or {'w': 24, 'h': 12, 'rows': 10}, settings or {})
    return ctx, {t['name']: t for t in ctx['tiles']}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class ServicesStateTests(Base):

    def test_states_and_colours(self):
        ok = make_rmm(self.a, 'SVC OK')
        stale = make_rmm(self.a, 'SVC STALE')
        failing = make_rmm(self.a, 'SVC FAILING')
        partial = make_rmm(self.a, 'SVC PARTIAL')
        make_rmm(self.a, 'SVC NEVER')
        off = make_rmm(self.a, 'SVC OFF', is_active=False)
        health.record_sync(ok, 'rmm', status='success', created=1)
        health.record_sync(stale, 'rmm', status='success', when=timezone.now() - timedelta(days=5))
        health.record_sync(failing, 'rmm', status='error', error='Connection refused', failed=3)
        health.record_sync(partial, 'rmm', status='partial', error='2 devices failed', failed=2)
        health.record_sync(off, 'rmm', status='success')
        with mock.patch('integrations.sync.RMMSync.sync_all', side_effect=AssertionError('provider called')), \
                mock.patch('integrations.sync.PSASync.sync_all', side_effect=AssertionError('provider called')):
            ctx, t = tiles(self.superuser)
        self.assertEqual({n: x['tone'] for n, x in t.items()}, {
            'SVC OK': 'healthy', 'SVC STALE': 'warning', 'SVC FAILING': 'critical', 'SVC PARTIAL': 'warning',
            'SVC NEVER': 'unknown'})
        self.assertTrue(t['SVC STALE']['stale'])
        self.assertEqual(t['SVC FAILING']['failed'], 3)
        self.assertTrue(t['SVC OK']['line'].startswith('Synced '))
        self.assertEqual(t['SVC NEVER']['line'], 'No successful sync')
        # Problems first, healthy last; the turned-off connection has no tile (152.80).
        self.assertEqual(ctx['tiles'][0]['name'], 'SVC FAILING')
        self.assertEqual(ctx['tiles'][-1]['name'], 'SVC OK')
        self.assertEqual(ctx['counts'], {'total': 5, 'active': 5, 'problems': 3, 'critical': 1, 'warning': 2,
                                         'never': 1, 'syncing': 0, 'off': 0, 'configured': 0, 'healthy': 1,
                                         'all_clear': False})
        # Never-configured kinds (no PSA connection here) are not shown.
        self.assertFalse([x for x in t.values() if x['group'] == 'PSA'])
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        self.assertNotIn('SVC OFF', html)
        self.assertIn('svc-tile--critical', html)
        self.assertIn('fa-circle-xmark', html)
        self.assertIn('1 failing', html)
        self.assertNotIn('Connection refused', html.replace('Latest error: Connection refused', ''))

    def test_disabled_psa_is_hidden(self):
        PSAConnection.objects.create(organization=self.a, provider_type='connectwise_manage', name='SVC PSA',
                                     base_url='https://psa.example.test', is_active=False)
        _ctx, t = tiles(self.superuser)
        self.assertNotIn('SVC PSA', t)
        # The header strip still leaves turned-off connections out.
        from integrations import status_strip
        self.assertEqual(status_strip.build_strip(req(self.superuser))['strip']['items'], [])

    def test_tile_links_portal_in_new_tab_else_detail(self):
        conn = make_rmm(self.a, 'SVC PORTAL')
        conn.console_base_url = 'https://portal.example.test/console'
        conn.save()
        make_rmm(self.a, 'SVC PLAIN')
        ctx, t = tiles(self.superuser)
        self.assertEqual(t['SVC PORTAL']['href'], 'https://portal.example.test/console')
        self.assertTrue(t['SVC PORTAL']['external'])
        self.assertEqual(t['SVC PLAIN']['href'], reverse('integrations:rmm_detail', args=[
            t['SVC PLAIN']['key'].split(':')[1]]))
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        self.assertIn('href="https://portal.example.test/console" target="_blank" rel="noopener noreferrer"', html)

    def test_retry_only_when_allowed_and_problem(self):
        bad = make_rmm(self.a, 'SVC BAD')
        good = make_rmm(self.a, 'SVC GOOD')
        health.record_sync(bad, 'rmm', status='error', error='boom')
        health.record_sync(good, 'rmm', status='success')
        _c, t = tiles(self.syncer)
        self.assertEqual(t['SVC BAD']['retry_url'], reverse('integrations:health_retry', args=['rmm', bad.pk]))
        self.assertEqual(t['SVC GOOD']['retry_url'], '')
        cache.clear()
        _c, t = tiles(self.viewer)
        self.assertEqual(t['SVC BAD']['retry_url'], '')

    def test_size_limits_tiles_and_counts_the_rest(self):
        for n in range(10):
            make_rmm(self.a, f'SVC N{n:02d}')
        ctx, _t = tiles(self.superuser, size={'w': 4, 'h': 1, 'rows': 1})
        self.assertEqual([ds.columns_for(w) for w in (4, 8, 12, 24)], [2, 5, 7, 12])
        self.assertEqual(ds.rows_for({'h': 4, 'rows': 3}), 8)
        self.assertEqual(ctx['shown'], 4)
        self.assertEqual(ctx['more'], 6)
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        self.assertIn('data-more="6"', html)

    def test_problems_only_option(self):
        bad = make_rmm(self.a, 'SVC ONLYBAD')
        make_rmm(self.a, 'SVC FINE', is_active=False)
        health.record_sync(bad, 'rmm', status='error', error='boom')
        _c, t = tiles(self.superuser, settings={'show': 'problems'})
        self.assertEqual(set(t), {'SVC ONLYBAD'})
        self.assertEqual(dw.BY_KEY['services'].schema, {'show': ('all', 'problems')})

    def test_nothing_configured(self):
        # Administrators get the quiet one-liner, nobody else the widget.
        self.assertTrue(ds.gate_services(req(self.superuser)))
        self.assertFalse(ds.default_services(req(self.superuser)))
        ctx = ds.build_services(req(self.superuser), None, None, {})
        self.assertEqual(ctx['mode'], 'empty')
        self.assertEqual(ctx['configure_url'], reverse('integrations:integration_list'))
        self.assertIn('Administration → Integrations',
                      render_to_string('core/dashboard/_w_services.html', {'w': ctx}))
        self.assertFalse(ds.gate_services(req(self.viewer)))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class ServicesSummaryWordingTests(Base):
    """152.63: the summary line never reads as healthy while connections
    have not synced yet."""

    @staticmethod
    def bar(ctx):
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        return html.split('class="dw-scope">', 1)[1].split('</span>\n', 1)[0], html

    def test_all_never_synced_says_not_synced_yet(self):
        make_rmm(self.a, 'SVC GREY 1')
        make_rmm(self.a, 'SVC GREY 2')
        ctx, _t = tiles(self.superuser)
        self.assertFalse(ctx['counts']['all_clear'])
        bar, _html = self.bar(ctx)
        self.assertIn('not synced yet', bar)
        self.assertNotIn('no problems', bar)
        # Problems only: nothing failing, but the empty state does not call it healthy.
        ctx, _t = tiles(self.superuser, settings={'show': 'problems'})
        _bar, html = self.bar(ctx)
        self.assertNotIn('No service has a problem', html)
        self.assertIn('2 not synced yet', html)

    def test_mixed_counts_the_never_synced(self):
        ok = make_rmm(self.a, 'SVC MIX OK')
        make_rmm(self.a, 'SVC MIX GREY')
        health.record_sync(ok, 'rmm', status='success')
        bar, _html = self.bar(tiles(self.superuser)[0])
        self.assertIn('1 not synced yet', bar)
        self.assertNotIn('no problems', bar)

    def test_all_turned_off_is_the_empty_state(self):
        make_rmm(self.a, 'SVC ALL OFF', is_active=False)
        ctx = tiles(self.superuser)[0]
        self.assertEqual(ctx['mode'], 'empty')
        self.assertNotIn('no problems', render_to_string('core/dashboard/_w_services.html', {'w': ctx}))

    def test_every_connection_current_says_no_problems(self):
        ok = make_rmm(self.a, 'SVC ALL OK')
        make_rmm(self.a, 'SVC ALL OK OFF', is_active=False)
        health.record_sync(ok, 'rmm', status='success')
        ctx = tiles(self.superuser)[0]
        self.assertTrue(ctx['counts']['all_clear'])
        bar, _html = self.bar(ctx)
        self.assertIn('no problems', bar)
        self.assertNotIn('not synced yet', bar)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ServicesScopeTests(Base):

    def setUp(self):
        super().setUp()
        self.conn_a = make_rmm(self.a, 'ALPHA-SVC')
        self.conn_b = make_rmm(self.b, 'BRAVO-SVC')

    def widget(self, client, **params):
        return client.get(reverse('core:dashboard_widget', args=['services']), params)

    def test_scoped_technician(self):
        r = self.widget(global_client(self.only_a))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'ALPHA-SVC', r.content)
        self.assertNotIn(b'BRAVO-SVC', r.content)
        # Inside customer B the technician gets neither the widget nor its data.
        self.assertFalse(ds.gate_services(req(self.only_a, self.b)))
        _c, t = tiles(self.only_a, self.b)
        self.assertEqual(t, {})

    def test_inside_a_customer_only_its_connections(self):
        _c, t = tiles(self.admin, self.a)
        self.assertEqual(set(t), {'ALPHA-SVC'})

    def test_customer_user_gets_nothing(self):
        self.assertFalse(ds.gate_services(req(self.portal_user, self.a)))
        c = Client()
        login(c, self.portal_user, self.a)
        self.assertEqual(self.widget(c).status_code, 404)
        self.assertIn('services', dw.MSP_ONLY)

    def test_widget_query_count_does_not_grow(self):
        c = global_client(self.admin)
        self.widget(c)
        with CaptureQueriesContext(connection) as warm:
            self.assertEqual(self.widget(c).status_code, 200)
        tables = ' '.join(q['sql'] for q in warm.captured_queries)
        self.assertNotIn('integration_sync_health', tables)
        for n in range(5):
            make_rmm(self.a, f'SVC EXTRA {n}')
        cache.clear()
        self.widget(c)
        with CaptureQueriesContext(connection) as more:
            self.widget(c)
        self.assertLessEqual(len(more.captured_queries), len(warm.captured_queries))
        self.assertLessEqual(len(warm.captured_queries), 15)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ServicesLayoutTests(Base):

    def page(self, user):
        r = global_client(user).get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 200)
        return r

    def test_recommended_layout_with_a_connection(self):
        conn = make_rmm(self.a, 'LAYOUT-RMM')
        health.record_sync(conn, 'rmm', status='success')
        r = self.page(self.superuser)
        cells = {p.key: (p.x, p.y, p.w, p.h) for p in r.context['grid']}
        self.assertEqual(cells['services'], (16, 8, 8, 4))
        self.assertEqual(cells['health'][:3], (0, 8, 8))
        self.assertEqual(cells['schedule'][:3], (8, 8, 8))
        # The header strip is left out while the widget is on the grid.
        self.assertIsNone(r.context['strip'])
        html = r.content.decode()
        self.assertNotIn('data-integration-strip', html)
        self.assertIn('js/dashboard_services.js', html)
        self.assertIn('css/dashboard_services.css', html)

    def test_recommended_layout_without_connections(self):
        r = self.page(self.superuser)
        grid = {p.key: (p.x, p.w) for p in r.context['grid']}
        self.assertNotIn('services', grid)
        # Its neighbours share the row; the widget stays under Add widget.
        self.assertEqual(grid['health'], (0, 12))
        self.assertEqual(grid['schedule'], (12, 12))
        self.assertIn('services', [p.key for p in r.context['grid_hidden']])

    def test_saved_layout_without_the_widget_keeps_the_strip(self):
        conn = make_rmm(self.a, 'STRIP-RMM')
        health.record_sync(conn, 'rmm', status='error', error='boom')
        profile = self.superuser.profile
        doc = dl.recommended(dw.PRESET_GLOBAL, 'global')
        doc['widgets'] = [w for w in doc['widgets'] if w['key'] != 'services']
        doc.pop('fallbacks', None)
        profile.dashboard_layout_v2 = {'version': 2, 'views': {'global': doc}}
        profile.save()
        r = self.page(self.superuser)
        self.assertNotIn('services', [p.key for p in r.context['grid']])
        self.assertIsNotNone(r.context['strip'])
        self.assertIn('data-integration-strip', r.content.decode())
        # Saved layouts are not rewritten.
        profile.refresh_from_db()
        self.assertNotIn('services', [w['key'] for w in profile.dashboard_layout_v2['views']['global']['widgets']])

    def test_saved_layout_with_the_widget_and_nothing_configured(self):
        profile = self.superuser.profile
        doc = dl.recommended(dw.PRESET_GLOBAL, 'global')
        doc.pop('fallbacks', None)
        profile.dashboard_layout_v2 = {'version': 2, 'views': {'global': doc}}
        profile.save()
        r = self.page(self.superuser)
        # Placed by the user: shown (with its empty state for an administrator).
        self.assertIn('services', [p.key for p in r.context['grid']])
