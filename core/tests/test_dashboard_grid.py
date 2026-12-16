"""Phase 152 (dashboard redesign, package D1): layout schema v2 and the safe
upgrade of version 1 layouts (core/dashboard_layout.py), the recommended
24-column layout, edit-mode saving, widget options, the widget / figures /
options endpoints with a scoped technician and a customer user, the five
default figures (count == the list they open) and the daily summary
(core/dashboard_summary.py)."""
import json
from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import dashboard_layout as dl
from core import dashboard_summary
from core import dashboard_widgets as dw
from core.tests.test_dashboard_attention import _Base
from psa.tests._base import TEST_MIDDLEWARE


def _keys(doc):
    """Every key a v2 view document mentions (shown or not)."""
    return ({w['key'] for w in doc.get('widgets', [])} | set(doc.get('kpis', []))
            | set(doc.get('hidden_kpis', [])) | set(doc.get('toolbar', [])))


# ---------------------------------------------------------------------------
# Version 1 -> 2 upgrade, validation, recommended layout (no requests)
# ---------------------------------------------------------------------------

class LayoutUpgradeTests(_Base):
    """Real-shaped version 1 layouts, as UserProfile.dashboard_layout and
    dashboard_global_layout hold them (order / hidden / sizes 1-3)."""

    def test_default_v1_layout_keeps_every_key(self):
        v1 = dw.preset_layout(dw.PRESET_L2)
        doc = dl.upgrade_v1(v1, 'org', dw.PRESET_L2)
        expected = {k for k in v1['order']
                    if k in dw.BY_KEY and dl.in_view(dw.BY_KEY[k], 'org') and dw.BY_KEY[k].zone != 'banner'
                    and not (dw.BY_KEY[k].zone == 'toolbar' and k in v1['hidden'])}
        self.assertEqual(expected - _keys(doc), set())
        shown = [w['key'] for w in doc['widgets'] if w['visible']]
        self.assertEqual(set(shown), {k for k in v1['order'] if k not in v1['hidden']
                                      and dw.BY_KEY[k].zone == 'grid' and dl.in_view(dw.BY_KEY[k], 'org')})

    def test_customised_v1_layout_keeps_order_visibility_and_width(self):
        v1 = {'order': ['ticket_status', 'kpi_tickets', 'monitors', 'tasks', 'attention', 'kpi_assets'],
              'hidden': ['monitors', 'kpi_assets'], 'sizes': {'ticket_status': 3, 'tasks': 2}}
        doc = dl.upgrade_v1(v1, 'org', dw.PRESET_L2)
        by = {w['key']: w for w in doc['widgets']}
        # Order: the first listed panel is the first on the grid, full width.
        first = min((w for w in doc['widgets'] if w['visible']), key=lambda w: (w['y'], w['x']))
        self.assertEqual(first['key'], 'ticket_status')
        self.assertEqual((first['x'], first['y'], first['w']), (0, 0, 24))
        self.assertEqual(by['tasks']['w'], 16)
        self.assertFalse(by['monitors']['visible'])          # hidden stays hidden, not dropped
        self.assertTrue(by['attention']['visible'])
        self.assertLess((by['tasks']['y'], by['tasks']['x']), (by['attention']['y'], by['attention']['x']))
        self.assertEqual(doc['kpis'][0], 'kpi_tickets')
        self.assertIn('kpi_assets', doc['hidden_kpis'])
        self.assertEqual(doc['upgraded_from'], {'version': 1, 'retired': []})
        # No two visible widgets overlap.
        vis = [w for w in doc['widgets'] if w['visible']]
        for i, a in enumerate(vis):
            for b in vis[i + 1:]:
                self.assertFalse(dl._overlap(a, b), (a, b))
            self.assertLessEqual(a['x'] + a['w'], 24)

    def test_global_v1_layout_retired_and_renamed_keys(self):
        v1 = {'order': ['g_kpi_open', 'g_audit', 'g_attention', 'g_map', 'g_top_clients'],
              'hidden': ['g_kpi_open'], 'sizes': {'g_map': 2, 'g_audit': 1}}
        doc = dl.upgrade_v1(v1, 'global', dw.PRESET_GLOBAL)
        by = {w['key']: w for w in doc['widgets']}
        # 'g_map' is the client locations widget again, at its saved width.
        self.assertTrue(by['map']['visible'])
        self.assertEqual(by['map']['w'], 16)
        self.assertTrue(by['attention']['visible'])
        self.assertTrue(by['g_top_clients']['visible'])
        self.assertIn('g_kpi_open', doc['hidden_kpis'])
        # The retired audit panel is reported, never silently lost.
        self.assertEqual(doc['upgraded_from']['retired'], ['g_audit'])
        self.assertNotIn('g_attention', by)
        self.assertNotIn('g_map', by)

    def test_aliases_and_retired_keys(self):
        self.assertEqual(dw.RETIRED_KEYS, ('g_audit',))
        self.assertIn('map', dw.BY_KEY)
        self.assertEqual(dw.get('g_map'), dw.BY_KEY['map'])
        self.assertEqual(dw.get('g_attention'), dw.BY_KEY['attention'])
        self.assertFalse(hasattr(dw, 'LEAD_KEYS'))

    def test_clean_view_validates_geometry_and_options(self):
        raw = {'version': 2, 'widgets': [
            {'key': 'attention', 'x': 20, 'y': 0, 'w': 10, 'h': 1, 'visible': True,
             'settings': {'scope': 'everyone', 'other': 1}},
            {'key': 'tasks', 'x': -3, 'y': 0, 'w': 99, 'h': 4, 'visible': 'yes'},
            {'key': 'no_such_widget', 'x': 0, 'y': 0, 'w': 4, 'h': 4},
            {'key': 'g_top_clients', 'x': 0, 'y': 0, 'w': 4, 'h': 4},     # Global View only
            {'key': 'tasks', 'x': 0, 'y': 9, 'w': 4, 'h': 4},              # duplicate
            'junk'],
            'kpis': ['kpi_tickets', 'g_kpi_open', 'kpi_tickets'], 'hidden_kpis': ['kpi_tickets', 'kpi_assets']}
        doc, errors = dl.clean_view(raw, 'org')
        self.assertEqual(errors, [])
        by = {w['key']: w for w in doc['widgets']}
        self.assertEqual(set(by), {'attention', 'tasks'})
        att = by['attention']
        self.assertEqual(att['x'] + att['w'], 24)                     # pulled back onto the grid
        self.assertGreaterEqual(att['h'], dw.BY_KEY['attention'].min_h)
        self.assertEqual(att['settings'], {})                          # not an allowed value / option
        self.assertEqual((by['tasks']['x'], by['tasks']['w']), (0, 24))
        self.assertTrue(by['tasks']['visible'])
        self.assertFalse(dl._overlap(att, by['tasks']))
        self.assertEqual(doc['kpis'], ['kpi_tickets'])
        self.assertEqual(doc['hidden_kpis'], ['kpi_assets'])
        self.assertEqual(dl.clean_view({'widgets': 'x'}, 'org')[1], ['"widgets" must be a list.'])
        self.assertEqual(dl.clean_view([], 'org')[1], ['Layout must be an object.'])

    def test_settings_schema(self):
        w = SimpleNamespace(schema={'scope': ('mine', 'all'), 'lat': 'lat', 'lng': 'lng', 'zoom': 'zoom',
                                    'rows': 'int:1:9', 'on': 'bool'})
        self.assertEqual(dl.clean_settings(w, {'scope': 'all', 'lat': 91, 'lng': '12.5', 'zoom': 40,
                                               'rows': 0, 'on': 'yes', 'x': 1}),
                         {'scope': 'all', 'lng': 12.5, 'zoom': 19, 'rows': 1})
        self.assertEqual(dl.clean_settings(w, {'lat': float('nan'), 'zoom': True}), {})

    def test_recommended_layout_24_columns(self):
        doc = dl.recommended(dw.PRESET_L2, 'org')
        cells = {w['key']: (w['x'], w['y'], w['w'], w['h']) for w in doc['widgets']}
        self.assertEqual(cells['map'], (0, 0, 14, 8))
        self.assertEqual(cells['attention'], (14, 0, 10, 8))
        self.assertEqual(cells['health'], (0, 8, 8, 4))
        self.assertEqual(cells['schedule'], (8, 8, 8, 4))
        self.assertEqual(cells['services'], (16, 8, 8, 4))
        self.assertEqual(doc['kpis'], ['kpi_tickets', 'kpi_unassigned', 'kpi_critical', 'kpi_overdue',
                                       'kpi_monitors_down'])
        g = dl.recommended(dw.PRESET_GLOBAL, 'global')
        self.assertEqual(g['kpis'], ['g_kpi_open', 'g_kpi_unassigned', 'g_kpi_critical', 'g_kpi_breached',
                                     'g_kpi_monitors_down'])
        self.assertEqual([w['key'] for w in g['widgets']][:2], ['map', 'attention'])

    def test_fill_uses_fallbacks_then_widens_the_row(self):
        widgets = dl.recommended(dw.PRESET_L2, 'org')['widgets']
        # health is unavailable: its first available fallback takes the cell.
        out = dl.fill(widgets, lambda k: k in ('map', 'attention', 'monitors', 'schedule'),
                      {'health': ['monitors']})
        self.assertEqual([(w['key'], w['x'], w['w']) for w in out if w['y'] == 8],
                         [('monitors', 0, 12), ('schedule', 12, 12)])
        # Nobody can take the map's cell: Needs attention widens to the full row.
        out = dl.fill(widgets, lambda k: k != 'map', {})
        att = next(w for w in out if w['key'] == 'attention')
        self.assertEqual((att['x'], att['w']), (0, 24))


class SummaryTextTests(SimpleTestCase):
    def test_singular_and_plural(self):
        noon = timezone.localtime().replace(hour=14)
        self.assertEqual(dashboard_summary.sentence('Dewey', {'critical': 4, 'breached': 1}, noon),
                         'Good afternoon, Dewey. 4 critical or high-priority tickets and 1 missed SLA '
                         'deadline need attention.')
        self.assertEqual(dashboard_summary.sentence('Dewey', {'critical': 1}, noon),
                         'Good afternoon, Dewey. 1 critical or high-priority ticket needs attention.')
        self.assertEqual(dashboard_summary.sentence('Ann', {'down': 1, 'approvals': 2}, noon),
                         'Good afternoon, Ann. 1 monitor is down. 2 approvals are waiting for you.')
        self.assertEqual(dashboard_summary.sentence('Ann', {'critical': 0, 'breached': None}, noon),
                         'Good afternoon, Ann. Nothing urgent needs your attention right now.')

    def test_greeting_follows_the_hour(self):
        now = timezone.localtime()
        self.assertEqual(dashboard_summary.greeting(now.replace(hour=8)), 'Good morning')
        self.assertEqual(dashboard_summary.greeting(now.replace(hour=20)), 'Good evening')
        self.assertEqual(dashboard_summary.greeting(now.replace(hour=2)), 'Good evening')


# ---------------------------------------------------------------------------
# Page, save, reset, options and endpoints
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardGridPageTests(_Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from monitoring.models import WebsiteMonitor
        WebsiteMonitor.objects.create(organization=cls.org_a, name='Alpha site', url='https://a.test',
                                      status='down')
        WebsiteMonitor.objects.create(organization=cls.org_a, name='Alpha ok', url='https://a2.test',
                                      status='active')
        WebsiteMonitor.objects.create(organization=cls.org_b, name='Bravo secret site', url='https://b.test',
                                      status='down')

    def save(self, payload, scope=None):
        url = reverse('core:dashboard_layout_save') + ('?scope=global' if scope else '')
        return self.client.post(url, json.dumps(payload), content_type='application/json')

    def test_page_renders_grid_header_and_vendored_gridstack(self):
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('vendor/gridstack/gridstack-all.js', html)
        self.assertIn('vendor/gridstack/gridstack.min.css', html)
        self.assertIn('class="grid-stack dash-grid"', html)
        self.assertIn('data-dash-summary', html)
        self.assertNotIn('cdn.jsdelivr', html)
        self.assertEqual(r.context['layout_source'], 'preset')
        grid = {p.key: (p.x, p.y, p.w, p.h) for p in r.context['grid']}
        self.assertEqual(grid['attention'], (14, 0, 10, 8))
        self.assertEqual(grid['map'], (0, 0, 14, 8))
        self.assertEqual([p.key for p in r.context['kpis']],
                         ['kpi_tickets', 'kpi_unassigned', 'kpi_critical', 'kpi_overdue', 'kpi_monitors_down'])
        self.assertTrue(r.context['summary']['text'].startswith('Good '))
        self.assertFalse(r.context['layout_upgraded'])

    def test_v1_layout_is_upgraded_in_memory_and_never_rewritten(self):
        p = self.dispatcher.profile
        v1 = {'order': ['tasks', 'attention', 'kpi_tickets'], 'hidden': [], 'sizes': {'tasks': 2}}
        p.dashboard_layout = v1
        p.save(update_fields=['dashboard_layout'])
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.context['layout_source'], 'personal')
        self.assertTrue(r.context['layout_upgraded'])
        self.assertContains(r, 'Apply recommended layout')
        self.assertEqual([x.key for x in r.context['grid']][:2], ['tasks', 'attention'])
        p.refresh_from_db()
        self.assertEqual(p.dashboard_layout, v1)
        self.assertEqual(p.dashboard_layout_v2, {})

    def test_save_v2_round_trip_and_views_apart(self):
        self.login(self.dispatcher, self.org_a)
        layout = {'version': 2, 'kpis': ['kpi_overdue', 'kpi_tickets'], 'hidden_kpis': ['kpi_unassigned'],
                  'widgets': [{'key': 'tasks', 'x': 0, 'y': 0, 'w': 8, 'h': 4, 'visible': True, 'settings': {}},
                              {'key': 'attention', 'x': 8, 'y': 0, 'w': 16, 'h': 6, 'visible': True,
                               'settings': {'scope': 'all'}},
                              {'key': 'map', 'x': 0, 'y': 4, 'w': 8, 'h': 4, 'visible': False, 'settings': {}}]}
        r = self.save({'layout': layout})
        self.assertEqual(r.status_code, 200, r.content)
        p = self.dispatcher.profile
        p.refresh_from_db()
        stored = dl.view_doc(p.dashboard_layout_v2, 'org')
        self.assertEqual([w['key'] for w in stored['widgets']], ['tasks', 'attention', 'map'])
        self.assertEqual(p.dashboard_layout, {})                      # v1 column untouched
        page = self.client.get(reverse('core:dashboard'))
        self.assertEqual([(x.key, x.x, x.y, x.w, x.h) for x in page.context['grid']],
                         [('tasks', 0, 0, 8, 4), ('attention', 8, 0, 16, 6)])
        self.assertIn('map', [x.key for x in page.context['grid_hidden']])
        self.assertEqual([x.key for x in page.context['kpis']], ['kpi_overdue', 'kpi_tickets'])
        self.assertEqual(page.context['grid'][1].settings, {'scope': 'all'})
        # Global View keeps its own layout.
        self.login(self.dispatcher)
        g = self.client.get(reverse('core:dashboard'))
        self.assertEqual(g.context['layout_source'], 'preset')
        self.assertIsNone(dl.view_doc(p.dashboard_layout_v2, 'global'))

    def test_old_clients_posting_v1_are_upgraded(self):
        self.login(self.dispatcher, self.org_a)
        r = self.save({'layout': {'order': ['tasks', 'attention'], 'hidden': [], 'sizes': {}}})
        self.assertEqual(r.status_code, 200, r.content)
        doc = dl.view_doc(self.dispatcher.profile.__class__.objects.get(pk=self.dispatcher.profile.pk)
                          .dashboard_layout_v2, 'org')
        self.assertEqual([w['key'] for w in doc['widgets'] if w['visible']][:2], ['tasks', 'attention'])

    def test_invalid_layouts_are_refused(self):
        self.login(self.dispatcher, self.org_a)
        self.assertEqual(self.save({'layout': {'version': 2, 'widgets': 'x'}}).status_code, 400)
        self.assertEqual(self.save({'layout': {'version': 2, 'kpis': []}}).status_code, 400)
        r = self.client.post(reverse('core:dashboard_layout_save'), 'not json', content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_reset_forgets_both_versions(self):
        p = self.dispatcher.profile
        p.dashboard_layout = {'order': ['tasks'], 'hidden': [], 'sizes': {}}
        p.dashboard_layout_v2 = {'version': 2, 'views': {'org': {'version': 2, 'widgets': []},
                                                         'global': {'version': 2, 'widgets': []}}}
        p.save()
        self.login(self.dispatcher, self.org_a)
        self.assertEqual(self.save({'action': 'reset'}).status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.dashboard_layout, {})
        self.assertIsNone(dl.view_doc(p.dashboard_layout_v2, 'org'))
        self.assertIsNotNone(dl.view_doc(p.dashboard_layout_v2, 'global'))
        self.assertEqual(self.client.get(reverse('core:dashboard')).context['layout_source'], 'preset')

    def test_global_layout_is_staff_only(self):
        self.login(self.customer, self.org_a)
        r = self.save({'layout': {'version': 2, 'widgets': []}}, scope='global')
        self.assertEqual(r.status_code, 403)

    def test_customer_user_cannot_place_msp_widgets(self):
        self.login(self.customer, self.org_a)
        r = self.save({'layout': {'version': 2, 'widgets': [
            {'key': 'attention', 'x': 0, 'y': 0, 'w': 12, 'h': 6, 'visible': True}]}})
        self.assertEqual(r.status_code, 200)
        page = self.client.get(reverse('core:dashboard'))
        self.assertNotIn('attention', [x.key for x in page.context['grid']])
        self.assertNotContains(page, 'data-key="attention"')

    # -- widget endpoint -------------------------------------------------------
    def test_widget_endpoint_sizes_and_settings(self):
        self.login(self.dispatcher, self.org_a)
        url = reverse('core:dashboard_widget', args=['attention'])
        r = self.client.get(url, {'w': 10, 'h': 12, 'settings': json.dumps({'scope': 'all', 'x': 1})})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['size']['h'], 12)
        self.assertEqual(r.context['settings'], {'scope': 'all'})
        r = self.client.get(url, {'w': 'abc', 'h': '-5', 'settings': '{bad json'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['size']['h'], dw.BY_KEY['attention'].min_h)
        self.assertEqual(r['Cache-Control'], 'no-store')

    def test_widget_options_saved_without_changing_layout(self):
        self.login(self.dispatcher, self.org_a)
        url = reverse('core:dashboard_widget_settings', args=['attention'])
        r = self.client.post(url, json.dumps({'settings': {'scope': 'team', 'evil': '<x>'}}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['settings'], {'scope': 'team'})
        p = self.dispatcher.profile
        p.refresh_from_db()
        doc = dl.view_doc(p.dashboard_layout_v2, 'org')
        self.assertEqual(doc['widget_settings'], {'attention': {'scope': 'team'}})
        self.assertNotIn('widgets', doc)                              # still the recommended layout
        page = self.client.get(reverse('core:dashboard'))
        self.assertEqual(page.context['layout_source'], 'preset')
        att = next(x for x in page.context['grid'] if x.key == 'attention')
        self.assertEqual(att.settings, {'scope': 'team'})
        self.assertEqual(self.client.get(url).status_code, 405)
        r = self.client.post(url, json.dumps({'settings': 'x'}), content_type='application/json')
        self.assertEqual(r.status_code, 400)

    # -- permissions -----------------------------------------------------------
    def test_customer_user_endpoints(self):
        self.login(self.customer, self.org_a)
        for key in ('attention', 'g_attention', 'g_kpi_open', 'kpi_critical', 'kpi_unassigned', 'health'):
            with self.subTest(key=key):
                self.assertEqual(self.client.get(reverse('core:dashboard_widget', args=[key])).status_code, 404)
        r = self.client.post(reverse('core:dashboard_widget_settings', args=['attention']),
                             json.dumps({'settings': {'scope': 'all'}}), content_type='application/json')
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse('core:dashboard_kpis'))
        self.assertEqual(r.status_code, 200)
        html = r.json()['kpis_html']
        self.assertNotIn('data-kpi="kpi_unassigned"', html)
        self.assertNotIn('Bravo', html + r.json()['summary'])
        page = self.client.get(reverse('core:dashboard'))
        self.assertFalse({k.key for k in page.context['kpis']} & dw.MSP_ONLY)
        self.assertFalse({k.key for k in page.context['grid'] + page.context['grid_hidden']} & dw.MSP_ONLY)

    def test_scoped_technician_figures_and_global_widgets(self):
        # client scope = Alpha only: no Global View (the middleware opens
        # their client), the figures and summary count Alpha only, and no
        # Global View widget or option answers.
        self.login(self.tech)
        r = self.client.get(reverse('core:dashboard_kpis'))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Bravo', r.content.decode())
        for key in ('g_kpi_open', 'g_kpi_monitors_down', 'g_top_clients'):
            self.assertEqual(self.client.get(reverse('core:dashboard_widget', args=[key])).status_code, 404)
        r = self.client.post(reverse('core:dashboard_widget_settings', args=['g_top_clients']),
                             json.dumps({'settings': {}}), content_type='application/json')
        self.assertEqual(r.status_code, 404)
        self.login(self.tech, self.org_a)
        k = self.client.get(reverse('core:dashboard_widget', args=['kpi_monitors_down'])).context['w']
        self.assertEqual(k['value'], 1)                                # Alpha's, not Bravo's

    def test_staff_ticket_figures_refuse_a_customer_outside_client_scope(self):
        # The scoped technician is a member of Bravo, but their client scope
        # is Alpha only: no staff ticket figure for Bravo, whoever asks.
        req = SimpleNamespace(user=self.tech, current_organization=self.org_b, session={})
        self.assertFalse(dw.gate_staff_tickets(req))
        req = SimpleNamespace(user=self.tech, current_organization=self.org_a, session={})
        self.assertTrue(dw.gate_staff_tickets(req))
        req = SimpleNamespace(user=self.dispatcher, current_organization=self.org_b, session={})
        self.assertTrue(dw.gate_staff_tickets(req))

    def test_figures_endpoint_and_summary(self):
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard_kpis'))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data['ok'])
        self.assertEqual(r['Cache-Control'], 'no-store')
        for key in ('kpi_tickets', 'kpi_unassigned', 'kpi_critical', 'kpi_overdue', 'kpi_monitors_down'):
            self.assertIn(f'data-kpi="{key}"', data['kpis_html'])
        self.assertIn('critical or high-priority', data['summary'])
        self.assertIn('1 monitor is down.', data['summary'])
        self.assertTrue(data['urgent'])

    def test_default_figures_open_their_exact_list(self):
        self.login(self.dispatcher, self.org_a)
        for key in ('kpi_critical', 'kpi_unassigned', 'kpi_overdue', 'kpi_tickets'):
            k = self.client.get(reverse('core:dashboard_widget', args=[key])).context['w']
            with self.subTest(kpi=key):
                self.assertEqual(len(self.list_numbers(k['href'])), k['value'])
        k = self.client.get(reverse('core:dashboard_widget', args=['kpi_critical'])).context['w']
        listed = self.list_numbers(k['href'])
        self.assertIn(self.t_urgent.ticket_number, listed)             # P2, no SLA
        self.assertIn(self.t_breach.ticket_number, listed)             # P1
        self.assertNotIn(self.t_quiet.ticket_number, listed)           # P3
        self.assertNotIn(self.t_closed.ticket_number, listed)
        k = self.client.get(reverse('core:dashboard_widget', args=['kpi_monitors_down'])).context['w']
        self.assertEqual(k['value'], 1)
        self.assertEqual(k['tone'], 'danger')
        self.login(self.dispatcher)
        for key in ('g_kpi_critical', 'g_kpi_my_open', 'g_kpi_due_today', 'g_kpi_open', 'g_kpi_breached'):
            k = self.client.get(reverse('core:dashboard_widget', args=[key])).context['w']
            with self.subTest(kpi=key):
                self.assertEqual(len(self.list_numbers(k['href'])), k['value'])

    def test_monitors_down_is_green_when_none(self):
        from monitoring.models import WebsiteMonitor
        WebsiteMonitor.objects.filter(organization=self.org_a).update(status='active')
        self.login(self.dispatcher, self.org_a)
        k = self.client.get(reverse('core:dashboard_widget', args=['kpi_monitors_down'])).context['w']
        self.assertEqual((k['value'], k['tone']), (0, 'success'))

    def test_attention_is_not_forced_first_or_full_width(self):
        # LEAD_KEYS is gone: a saved v2 layout with Needs attention at the
        # bottom keeps it there, at its saved size.
        self.login(self.dispatcher, self.org_a)
        self.save({'layout': {'version': 2, 'widgets': [
            {'key': 'tasks', 'x': 0, 'y': 0, 'w': 24, 'h': 4, 'visible': True},
            {'key': 'attention', 'x': 0, 'y': 4, 'w': 8, 'h': 5, 'visible': True}]}})
        page = self.client.get(reverse('core:dashboard'))
        self.assertEqual([(x.key, x.y, x.w) for x in page.context['grid']],
                         [('tasks', 0, 24), ('attention', 4, 8)])

    def test_due_today_counts_only_today(self):
        from psa.models import Ticket
        from psa.my_work import end_of_today
        now = timezone.now()
        Ticket.objects.filter(pk=self.t_quiet.pk).update(resolution_due_at=now + (end_of_today(now) - now) / 2)
        self.login(self.dispatcher)
        k = self.client.get(reverse('core:dashboard_widget', args=['g_kpi_due_today'])).context['w']
        listed = self.list_numbers(k['href'])
        self.assertIn(self.t_quiet.ticket_number, listed)
        self.assertEqual(len(listed), k['value'])
        self.assertLess(timedelta(0), end_of_today(now) - now)


class ContractRegistrationTests(SimpleTestCase):
    """The host side of the widget contract (packages D2-D4 are separate
    modules; a missing one is simply not offered)."""

    def test_status_strip_hook(self):
        from unittest import mock
        fake = SimpleNamespace(gate_strip=lambda r: True,
                               build_strip=lambda r: {'strip': {'enabled': True, 'items': [1]}})
        with mock.patch.object(dw, '_STRIP', fake):
            self.assertEqual(dw.header_strip(None), {'enabled': True, 'items': [1]})
        fake.build_strip = lambda r: {'strip': {'enabled': False, 'items': []}}
        with mock.patch.object(dw, '_STRIP', fake):
            self.assertIsNone(dw.header_strip(None))
        fake.gate_strip = lambda r: False
        with mock.patch.object(dw, '_STRIP', fake):
            self.assertIsNone(dw.header_strip(None))
        with mock.patch.object(dw, '_STRIP', None):
            self.assertIsNone(dw.header_strip(None))

    def test_contract_modules_register_size_aware_widgets(self):
        def gate(r):
            return True

        def build(r, org, size, settings):
            return {}
        ops = SimpleNamespace(gate_attention=gate, build_attention=build, gate_health=gate, build_health=build,
                              gate_schedule=gate, build_schedule=build,
                              LIBRARY=[{'key': 'lib_x', 'label': 'X', 'gate': gate, 'build': build,
                                        'template': 'core/dashboard/_w_lib_list.html', 'min_w': 4, 'min_h': 3,
                                        'default_w': 8, 'default_h': 5},
                                       {'key': 'broken'}])
        lmap = SimpleNamespace(gate_map=gate, build_map=build)
        out = {w.key: w for w in dw.contract_widgets(ops, lmap)}
        self.assertEqual(set(out), {'attention', 'health', 'schedule', 'lib_x', 'map'})
        self.assertTrue(all(w.size_aware for w in out.values()))
        self.assertEqual(out['schedule'].template, 'core/dashboard/_w_today.html')
        self.assertEqual(out['map'].build, build)
        self.assertIn('js/dashboard_map.js', out['map'].assets)
        self.assertEqual(out['attention'].schema, {'scope': ('mine', 'team', 'all')})
        self.assertEqual(dw.contract_widgets(None, None), [])


class MergedRegistryTests(SimpleTestCase):
    """dev/dash-int: the installed packages are the registered widgets, and
    the pre-152 built-in map (all-clients dialog, global endpoint) is gone."""

    def test_packages_provide_the_widgets(self):
        self.assertEqual(dw.BY_KEY['map'].build.__module__, 'locations.dashboard_map')
        for key in ('attention', 'health', 'schedule'):
            self.assertEqual(dw.BY_KEY[key].build.__module__, 'core.dashboard_ops', key)
        self.assertEqual(dw.BY_KEY['schedule'].template, 'core/dashboard/_w_today.html')
        self.assertFalse(hasattr(dw, 'build_map'))
        self.assertFalse(hasattr(dw._dg, 'map_config'))
        self.assertFalse(hasattr(dw._dg, 'gate_g_map'))

    def test_widget_menus_offer_the_scopes_the_builders_honour(self):
        from core import dashboard_ops
        self.assertEqual(dw.BY_KEY['attention'].schema, dashboard_ops.ATTENTION_SCHEMA)
        self.assertEqual(dw.BY_KEY['schedule'].schema, dashboard_ops.SCHEDULE_SCHEMA)

    def test_library_widgets_bring_their_stylesheet(self):
        from core import dashboard_ops
        for entry in dashboard_ops.LIBRARY:
            self.assertIn('css/dashboard_widgets.css', dw.BY_KEY[entry['key']].assets, entry['key'])

    def test_fit_only_adds_rows_within_bounds(self):
        w = dw.BY_KEY['health']
        base = w.size_for(12, 4)
        self.assertEqual(w.size_for(12, 4, '9')['rows'], max(base['rows'], 9))
        self.assertEqual(w.size_for(12, 4, '1')['rows'], base['rows'])
        self.assertEqual(w.size_for(12, 4, '999')['rows'], dw.Widget.MAX_FIT_ROWS)
        self.assertEqual(w.size_for(12, 4, 'x')['rows'], base['rows'])
        self.assertEqual(w.size_for(12, 4, '')['rows'], base['rows'])
