"""Dashboard redesign and viewport fit (owner request 2026-12-13).

The Overview dashboard fits one desktop window: the figures in one row,
Needs attention taking the rest, and one bottom row of three panels (clients
with the most open tickets, monitor health, system status). The audit feed
panel is retired (auditing itself is untouched), the client locations map
moved behind a button on the Active clients figure, and Leaflet is no longer
loaded on every page. These tests cover the server side: layouts (default,
saved, reset, retired keys), the panel data and who may see it, and the
query cost. The browser measurements are recorded in docs/ROADMAP.md (51.150).
"""
import json
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import dashboard_widgets as dw
from core.models import DashboardRoleDefault, SystemSetting
from core.tests.test_dashboard_r681 import GlobalViewTests as _GlobalBase, _ticket
from psa.tests._base import TEST_MIDDLEWARE

# Phase 152.3: the recommended Global View grid (map | attention, health |
# schedule | connected services, 152.17) for an administrator; without the
# client health and today's schedule modules their cells go to the
# fallbacks. The fixture has an RMM connection, so Connected services takes
# its cell.
GLOBAL_PANELS = ['map', 'attention', 'health', 'schedule', 'services']


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Global(_GlobalBase):
    """The Global View fixture of the r681 tests (two customers, tickets, two
    monitors down, an RMM connection, an audit row), without its tests."""

    def _page(self, user):
        self._global(user)
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 200)
        return r

    @staticmethod
    def _grid(r):
        return [p.key for p in r.context['grid']]


# Run none of the inherited GlobalViewTests tests again here.
for _name in [n for n in dir(_GlobalBase) if n.startswith('test_')]:
    setattr(_Global, _name, None)


class DefaultLayoutTests(_Global):

    def test_global_default_is_the_recommended_grid(self):
        r = self._page(self.root)
        self.assertEqual(self._grid(r), GLOBAL_PANELS)
        cells = {p.key: (p.x, p.y, p.w, p.h) for p in r.context['grid']}
        self.assertEqual(cells['attention'], (14, 0, 10, 8))
        self.assertEqual(cells['map'], (0, 0, 14, 8))
        # (Client health and today's schedule, D3; their fallbacks only when
        # a viewer may not see them.)
        self.assertEqual(cells['health'][:3], (0, 8, 8))
        self.assertEqual(cells['schedule'][:3], (8, 8, 8))
        self.assertEqual(cells['services'], (16, 8, 8, 4))
        html = r.content.decode()
        self.assertIn('class="grid-stack dash-grid"', html)
        self.assertNotIn('data-dash-lead', html)
        self.assertEqual([p.key for p in r.context['kpis']],
                         ['g_kpi_open', 'g_kpi_unassigned', 'g_kpi_critical', 'g_kpi_breached',
                          'g_kpi_monitors_down'])

    def test_compact_header(self):
        r = self._page(self.root)
        html = r.content.decode()
        # No greeting / date line, no Dashboard / Overview trail.
        self.assertNotIn('dash-greet', html)
        self.assertNotIn('app-trail', html)
        self.assertIn('Global View', html)
        for label in ('New Ticket', 'Add Client', 'Create Project'):
            self.assertIn(label, html)
        self.assertIn('data-dash-refresh-all', html)
        self.assertIn('data-dash-edit', html)

    def test_audit_feed_is_gone(self):
        # The audit feed stays retired; the map came back as the 'map'
        # widget in Phase 152 (offered when the global map is switched on).
        r = self._page(self.root)
        self.assertFalse(set(self._grid(r)) & {'g_audit', 'g_map', 'g_rmm_alerts'})
        self.assertNotIn(b'Bravo secret record', r.content)
        for key in dw.RETIRED_KEYS:
            self.assertEqual(self.client.get(reverse('core:dashboard_widget', args=[key])).status_code,
                             404, key)
        # Recent RMM alerts left the default but can still be added.
        listed = {p.key for p in r.context['grid'] + r.context['grid_hidden']}
        self.assertIn('g_rmm_alerts', listed)
        self.assertFalse(listed & set(dw.RETIRED_KEYS))

    def test_service_desk_presets_share_the_recommended_grid(self):
        from core import dashboard_layout as dl
        for preset in (dw.PRESET_ADMIN, dw.PRESET_MANAGER, dw.PRESET_L1, dw.PRESET_L2,
                       dw.PRESET_L3, dw.PRESET_GLOBAL):
            doc = dl.recommended(preset, 'global' if preset == dw.PRESET_GLOBAL else 'org')
            with self.subTest(preset=preset):
                self.assertEqual([(w['key'], w['x'], w['y'], w['w'], w['h']) for w in doc['widgets']],
                                 [('map', 0, 0, 14, 8), ('attention', 14, 0, 10, 8),
                                  ('health', 0, 8, 8, 4), ('schedule', 8, 8, 8, 4),
                                  ('services', 16, 8, 8, 4)])


class SavedLayoutTests(_Global):

    def test_saved_layout_with_retired_panels_still_loads(self):
        p = self.root.profile
        p.dashboard_global_layout = {
            'order': ['g_kpi_open', 'g_audit', 'g_attention', 'g_map', 'g_top_clients',
                      'g_monitors_down', 'system_status'],
            'hidden': ['g_kpi_open'], 'sizes': {'g_map': 2, 'g_audit': 1}}
        p.save(update_fields=['dashboard_global_layout'])
        r = self._page(self.root)
        self.assertEqual(r.context['layout_source'], 'personal')
        self.assertTrue(r.context['layout_upgraded'])
        layout = r.context['layout_doc']
        self.assertFalse({w['key'] for w in layout['widgets']} & set(dw.RETIRED_KEYS))
        self.assertEqual(layout['upgraded_from']['retired'], ['g_audit'])
        # The user's own choices are kept: the hidden figure stays hidden,
        # the panel order is theirs; 'g_map' is the map widget again.
        self.assertNotIn('g_kpi_open', [k.key for k in r.context['kpis']])
        self.assertEqual(self._grid(r)[:4], ['attention', 'map', 'g_top_clients', 'g_monitors_down'])

    def test_posting_retired_keys_drops_them(self):
        self._global(self.root)
        layout = {'order': ['g_audit', 'g_map', 'g_attention', 'g_top_clients'],
                  'hidden': ['g_audit'], 'sizes': {'g_map': 3}}
        r = self.client.post(reverse('core:dashboard_layout_save') + '?scope=global',
                             json.dumps({'layout': layout}), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        saved = r.json()['layout']
        keys = [w['key'] for w in saved['widgets']]
        self.assertNotIn('g_audit', keys)
        self.assertNotIn('g_attention', keys)
        self.assertEqual([w['key'] for w in sorted(saved['widgets'], key=lambda w: (w['y'], w['x']))
                          if w['visible']][:3], ['map', 'attention', 'g_top_clients'])

    def test_role_default_naming_retired_panels(self):
        DashboardRoleDefault.objects.create(
            preset=dw.PRESET_ADMIN, disabled_widgets=['g_audit', 'g_map', 'tasks'],
            layout={'order': ['attention', 'g_map', 'sla_overview'], 'hidden': [], 'sizes': {}})
        self._login(self.root)
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['layout_source'], 'role')
        self.assertNotIn('g_map', [w['key'] for w in r.context['layout_doc']['widgets']])
        self.assertEqual(dw.clean_disabled_widgets(['g_audit', 'g_map', 'tasks']), ['tasks'])

    def test_reset_to_default(self):
        p = self.root.profile
        p.dashboard_global_layout = {'order': ['g_top_clients', 'g_attention'],
                                     'hidden': ['system_status'], 'sizes': {}}
        p.save(update_fields=['dashboard_global_layout'])
        r = self._page(self.root)
        self.assertEqual(r.context['layout_source'], 'personal')
        self.assertContains(r, 'Apply recommended layout')
        self.assertEqual(self._grid(r)[:2], ['g_top_clients', 'attention'])  # their order
        resp = self.client.post(reverse('core:dashboard_layout_save') + '?scope=global',
                                json.dumps({'action': 'reset'}), content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.dashboard_global_layout, {})
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.context['layout_source'], 'preset')
        self.assertEqual(self._grid(r), GLOBAL_PANELS)


class PanelAccessTests(_Global):

    def _scoped_tech(self):
        tech = self.user('tech_l2')
        tech.profile.client_scope = 'selected'
        tech.profile.save()
        tech.profile.scope_organizations.set([self.org_a])
        return type(tech).objects.get(pk=tech.pk)

    def test_system_status_for_superusers_only(self):
        r = self._page(self.root)
        # Offered to superusers (Add widget); not part of the recommended grid.
        self.assertIn('system_status', [p.key for p in r.context['grid_hidden']])
        self.assertEqual(self.client.get(
            reverse('core:dashboard_widget', args=['system_status'])).status_code, 200)
        for user in (self.user('tech_l2'), self.user('service_manager'), self._scoped_tech()):
            r = self._page(user)
            with self.subTest(user=user.username):
                self.assertNotIn('system_status', self._grid(r))
                self.assertNotIn('system_status', [p.key for p in r.context['grid_hidden']])
                self.assertEqual(self.client.get(
                    reverse('core:dashboard_widget', args=['system_status'])).status_code, 404)

    def test_scoped_technician_sees_only_their_clients(self):
        tech = self._scoped_tech()
        r = self._page(tech)
        self.assertNotIn(b'Bravo', r.content)
        body = b''
        for key in ('g_attention', 'g_top_clients', 'g_monitors_down', 'g_kpi_rmm'):
            resp = self.client.get(reverse('core:dashboard_widget', args=[key]))
            self.assertIn(resp.status_code, (200, 404), key)
            body += resp.content
        # (A technician scoped to one client may land on that client's
        # dashboard, where the global panels answer 404; either way nothing
        # of the other client reaches the browser.)
        self.assertNotIn(b'Bravo', body)
        req = self._greq(tech)
        health = dw.build_widget(req, dw.get('g_monitors_down'))
        self.assertEqual(health['counts']['total'], 1)
        self.assertEqual([m.name for m in health['rows']], ['Alpha site'])
        # No all-clients map for a scoped technician.
        self.assertNotIn('map', dw.build_widget(req, dw.get('g_kpi_clients')))
        self.assertNotIn(b'data-dash-map-open', r.content)

    def test_customer_user_gets_no_global_dashboard(self):
        self._login(self.customer)
        self.assertEqual(self.client.get(reverse('core:global_dashboard')).status_code, 403)
        # ('map' is a customer dashboard widget too: their own locations.)
        for key in ('attention', 'g_monitors_down', 'g_top_clients', 'g_kpi_clients'):
            self.assertEqual(self.client.get(
                reverse('core:dashboard_widget', args=[key])).status_code, 404, key)

    def test_client_map_widget_follows_the_global_map_setting(self):
        # Phase 152.6: the client locations map is the 'map' widget
        # (locations.dashboard_map, permission-scoped); the Active clients
        # figure no longer opens the old all-clients map dialog.
        s = SystemSetting.get_settings()
        s.global_locations_map_enabled = True
        s.save()
        req = self._greq(self.root)
        self.assertNotIn('map', dw.build_widget(req, dw.get('g_kpi_clients')))
        r = self._page(self.root)
        self.assertIn('map', self._grid(r))
        self.assertNotIn(b'data-dash-map-open', r.content)
        s.global_locations_map_enabled = False
        s.save()
        self.assertNotIn('map', self._grid(self._page(self.root)))


class MonitorHealthTests(_Global):

    def _health(self):
        return dw.build_widget(self._greq(self.root), dw.get('g_monitors_down'))

    def test_states(self):
        from django.utils import timezone
        from monitoring.models import WebsiteMonitor
        h = self._health()
        self.assertEqual(h['state'], 'down')
        self.assertEqual((h['counts']['down'], h['counts']['total']), (2, 2))
        WebsiteMonitor.objects.update(status='unknown', last_checked_at=None)
        h = self._health()
        # Never checked is "no data", not healthy.
        self.assertEqual(h['state'], 'nodata')
        self.assertEqual((h['counts']['healthy'], h['counts']['nodata']), (0, 2))
        WebsiteMonitor.objects.update(status='active', last_checked_at=None)
        self.assertEqual(self._health()['counts']['healthy'], 0)
        WebsiteMonitor.objects.update(status='active', last_checked_at=timezone.now())
        h = self._health()
        self.assertEqual((h['state'], h['counts']['healthy'], h['rows']), ('healthy', 2, []))
        WebsiteMonitor.objects.filter(name='Alpha site').update(status='warning')
        h = self._health()
        self.assertEqual(h['state'], 'warning')
        self.assertEqual([m.name for m in h['rows']], ['Alpha site'])
        WebsiteMonitor.objects.all().delete()
        self.assertEqual(self._health()['state'], 'none')

    def test_panel_renders_counts(self):
        self._global(self.root)
        r = self.client.get(reverse('core:dashboard_widget', args=['g_monitors_down']))
        self.assertEqual(r.status_code, 200)
        for label in ('Down', 'Warning', 'Healthy', 'Total'):
            self.assertContains(r, label)
        self.assertContains(r, 'Alpha site')


class AttentionRowsTests(_Global):

    def test_panel_sends_enough_rows_and_the_true_total(self):
        # 152.7 (core.dashboard_ops): the rows that fit the cell (five at the
        # default size, more with ?fit= or a taller cell), the true total.
        for i in range(25):
            _ticket(self.org_a, f'Unassigned extra {i}')
        self._global(self.root)
        r = self.client.get(reverse('core:dashboard_widget', args=['g_attention']))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertEqual(html.count('data-att-row'), 5)
        self.assertIn('data-att-total="30"', html)
        # The header part (scope switch, View all) for the panel head.
        self.assertIn('data-dash-headx-src', html)
        r = self.client.get(reverse('core:dashboard_widget', args=['g_attention']), {'fit': 12})
        self.assertEqual(r.content.decode().count('data-att-row'), 12)


class AssetAndBudgetTests(_Global):

    def test_leaflet_is_not_loaded_by_every_page(self):
        r = self._page(self.root)
        html = r.content.decode()
        self.assertNotRegex(html, r'<script[^>]+leaflet')
        self.assertNotRegex(html, r'<link[^>]+leaflet')
        # Loaded on demand by the map widget (static/js/dashboard_map.js) from
        # the vendored copy named in its fragment, never a CDN.
        s = SystemSetting.get_settings()
        s.global_locations_map_enabled = True
        s.save()
        frag = self.client.get(reverse('core:dashboard_widget', args=['map'])).content.decode()
        self.assertRegex(frag, r'data-leaflet-js="[^"]*vendor/leaflet/1\.9\.4/leaflet[^"]*\.js"')
        js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'dashboard_map.js').read_text()
        self.assertIn("getAttribute('data-leaflet-js')", js)
        self.assertNotIn('unpkg.com', js)
        self.assertNotIn('cdn.', js)
        # Other pages don't load it either.
        self.assertNotIn(b'leaflet', self.client.get(reverse('core:settings_home')).content)

    def test_global_dashboard_query_budget(self):
        """Lower than before the redesign: the page itself, and the panels it
        loads after it (five requests instead of seven; no audit query)."""
        self._global(self.root)
        self.client.get(reverse('core:dashboard'))
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get(reverse('core:dashboard'))
        page = len(ctx.captured_queries)
        # Every grid widget is fetched after the page (sized to its cell),
        # and the lazy figures.
        lazy = [p.key for p in r.context['grid']] + [p.key for p in r.context['kpis'] if p.widget.lazy]
        self.assertEqual(sorted(lazy), sorted(GLOBAL_PANELS))
        total = page
        for key in lazy:
            with CaptureQueriesContext(connection) as ctx:
                resp = self.client.get(reverse('core:dashboard_widget', args=[key]))
            self.assertEqual(resp.status_code, 200, key)
            total += len(ctx.captured_queries)
            self.assertFalse([q for q in ctx.captured_queries if 'audit_auditlog' in q['sql']
                              and 'SELECT' in q['sql'].upper()], key)
        self.assertLessEqual(page, GLOBAL_PAGE_BUDGET)
        self.assertLessEqual(total, GLOBAL_TOTAL_BUDGET)


# Measured on this fixture (superuser, warm): before the redesign the page ran
# 15 queries and its seven lazy panels (with the audit feed) 63 more, 78 in
# all; now 15 + 47 = 62 over five panels. Ceilings are the new counts plus a
# little headroom, both below the old total.
GLOBAL_PAGE_BUDGET = 16
GLOBAL_TOTAL_BUDGET = 66
