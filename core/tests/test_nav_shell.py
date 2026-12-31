"""The application shell (roadmap 152.12): sidebar order, the divider, groups of
one page, the brand and signed-in user in the sidebar, the top bar's page
header blocks and the "+ New Ticket" button.

What must not change is checked elsewhere and still runs: every landing page
reachable (test_nav_reachability), each group's entries per role
(test_navbar_grouping), nothing drawn that answers 403 (RoleSidebarTests).
"""
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.template import RequestContext, Template
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse

from core import navigation
from core.tests.test_navbar_grouping import TEST_MIDDLEWARE, NavbarTestBase, aside_of, sidebar

ROOT = Path(__file__).resolve().parents[2]

SPEC_ORDER = ['Dashboard', 'My Work', 'Tickets', 'Customers', 'Assets', 'Projects', 'Schedule', 'Reports']
SPEC_SECONDARY = ['Business', 'Knowledge', 'Security']

# Every sidebar destination before 152.12 (sections and single pages), so the
# regrouping can only move a page, never drop one.
BEFORE_152_12 = {
    'core:dashboard', 'core:favorite_list', 'executive:overview',
    'psa:my_work', 'scheduling:my_tasks', 'psa:my_timesheet', 'psa:timesheet_approval_queue',
    'resourcing:shift_schedule', 'resourcing:my_leave', 'resourcing:my_resourcing',
    'resourcing:my_billable_target',
    'psa_tickets', 'psa_dispatch', 'ops_scheduling', 'psa_shifts', 'psa_projects', 'psa_service', 'ops_workflows',
    'clients_all', 'accounts:organization_detail', 'clients_onboarding', 'core:customer_ops_current',
    'assets_all', 'integrations:rmm_devices', 'assets:device_workspace_home', 'assets_hardware',
    'assets_diagrams', 'assets_infra', 'assets_backups', 'assets_mdm', 'assets_ipam', 'ops_inventory',
    'ops_vehicles',
    'mod_crm', 'mod_contracts', 'psa_quotes', 'psa_invoices', 'psa_billing', 'psa_procurement',
    'psa_vendors', 'mod_licensing', 'mod_pulse', 'mod_health',
    'docs_documents', 'docs_kb', 'docs_diagrams', 'docs_review', 'docs_readiness', 'vault_passwords',
    'vault_personal', 'vault_notes',
    'security_alerts:overview', 'events:list', 'events:source_health', 'mod_security', 'mod_security_ops',
    'mod_crypto_security', 'mod_threat_exposure', 'mod_threat_intel', 'ops_alerts', 'ops_monitoring',
    'mod_reports',
}


class RegistryTests(SimpleTestCase):

    def test_order_and_labels_follow_the_spec(self):
        primary = [str(g.label) for g in navigation.PRIMARY if not g.secondary]
        secondary = [str(g.label) for g in navigation.PRIMARY if g.secondary]
        self.assertEqual(primary, SPEC_ORDER)
        self.assertEqual(secondary, SPEC_SECONDARY)
        # The secondary groups come after every primary one.
        flags = [g.secondary for g in navigation.PRIMARY]
        self.assertEqual(flags, sorted(flags))

    def test_no_destination_was_dropped(self):
        after = {e.section or e.url_name for g in navigation.PRIMARY for e in g.entries}
        self.assertEqual(BEFORE_152_12 - after, set())

    def test_each_destination_has_one_group(self):
        seen = [e.section or e.url_name for g in navigation.PRIMARY for e in g.entries
                if e.section]
        self.assertEqual(len(seen), len(set(seen)))

    def test_g_shortcuts_are_unique(self):
        keys = [g.shortcut for g in navigation.ALL_GROUPS if g.shortcut]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual({g.key: g.shortcut for g in navigation.PRIMARY if g.key in ('projects', 'schedule')},
                         {'projects': 'p', 'schedule': 'e'})

    def test_pages_light_their_new_group(self):
        for name, group in (('psa:project_list', 'projects'), ('psa:project_detail', 'projects'),
                            ('scheduling:task_list', 'schedule'), ('psa:ticket_list', 'service_desk'),
                            ('psa:dispatch_board', 'service_desk'), ('reports:home', 'reports')):
            with self.subTest(name=name):
                self.assertEqual(navigation.group_for(name), group)

    def test_sidebar_toggle_event_is_announced(self):
        js = (ROOT / 'static' / 'js' / 'app_nav.js').read_text()
        self.assertIn("'clientst0r:sidebar-toggled'", js)
        self.assertIn('window.dispatchEvent(ev)', js)

    def test_initials(self):
        User = get_user_model()
        self.assertEqual(navigation._initials(User(first_name='Dewey', last_name='Finn'), 'Dewey Finn'), 'DF')
        self.assertEqual(navigation._initials(User(username='jane.doe'), 'jane.doe'), 'JD')
        self.assertEqual(navigation._initials(User(username='rogan'), 'rogan'), 'RO')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SidebarShellTests(NavbarTestBase):

    def setUp(self):
        super().setUp()
        self.su = self.make_superuser()
        self.su.first_name, self.su.last_name = 'Dewey', 'Finn'
        self.su.save()
        self.html = self.page(self.su, 'psa:project_list')
        self.aside = aside_of(self.html)

    def test_group_order_and_one_divider_before_business(self):
        keys = list(sidebar(self.html))
        self.assertEqual(keys[:8], ['dashboard', 'my_work', 'service_desk', 'clients', 'assets',
                                    'projects', 'schedule', 'reports'])
        self.assertEqual(self.aside.count('class="app-nav__divider"'), 1)
        before, after = self.aside.split('class="app-nav__divider"', 1)
        self.assertNotIn('data-group="business"', before)
        self.assertIn('data-group="business"', after.split('data-group="knowledge"', 1)[0])

    def test_group_of_one_page_is_a_link_not_a_disclosure(self):
        self.assertNotIn('id="appNavBtn-projects"', self.aside)
        self.assertNotIn('id="appNavBtn-reports"', self.aside)
        self.assertIn('data-group="projects"', self.aside)
        # The current page's group is selected (the primary-colour row).
        self.assertRegex(self.aside, r'class="app-nav__link app-nav__direct active" href="%s"'
                         % re.escape(reverse('psa:project_list')))

    def test_brand_settings_and_user_in_the_sidebar(self):
        self.assertIn('class="app-nav__brand', self.aside)
        self.assertIn(f'href="{reverse("home")}"', self.aside.split('app-nav__brandrow', 1)[1][:400])
        pinned = self.aside.split('<nav class="app-nav__pinned"', 1)[1]
        self.assertIn('>Settings</span>', pinned)
        user = self.aside.split('class="app-nav__user"', 1)[1]
        self.assertIn(f'href="{reverse("accounts:profile")}"', user)
        self.assertIn('>DF</span>', user)
        self.assertIn('>Dewey Finn</span>', user)
        self.assertIn('>Administrator</span>', user)

    def test_collapse_control_and_rail_state_kept(self):
        self.assertIn('id="appNavCollapse"', self.aside)
        self.assertIn("localStorage.getItem('appnav.rail')", self.html)

    def test_top_bar_sits_beside_the_sidebar(self):
        layout = self.html.split('class="app-layout has-app-nav"', 1)[1]
        main = layout.split('class="app-main"', 1)[1]
        self.assertIn('app-topbar--shell', main.split('id="main-content"', 1)[0])
        self.assertIn('id="topbarPageHead"', self.html)

    def test_technician_role_label_and_customer_role_label(self):
        tech = self.make_technician()
        html = self.page(tech)
        # MSP staff: the global role's name (the fixture gives one), else Technician.
        role = tech.profile.global_role_template
        expected = role.name if role is not None and role.name.strip() else 'Technician'
        self.assertIn(f'class="app-nav__user-role">{expected}</span>', html)
        cust = self.make_customer(role='editor', username='shell_cust')
        html = self.page(cust)
        if 'id="appNav"' in html:
            self.assertIn('class="app-nav__user-role">', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class NewTicketButtonTests(NavbarTestBase):

    def select(self, org):
        s = self.client.session
        s['current_organization_id'] = org.pk
        s.save()

    def test_superuser_in_a_customer_gets_the_button(self):
        self.page(self.make_superuser())
        self.select(self.org)
        html = self.client.get(reverse('core:dashboard'), follow=True).content.decode()
        self.assertRegex(html, r'href="%s" id="topbarNewTicket"' % re.escape(reverse('psa:ticket_create')))
        self.assertEqual(self.client.get(reverse('psa:ticket_create')).status_code, 200)

    def test_psa_off_hides_it(self):
        self.flags(psa_enabled=False)
        self.page(self.make_superuser())
        self.select(self.org)
        html = self.client.get(reverse('core:dashboard'), follow=True).content.decode()
        self.assertNotIn('id="topbarNewTicket"', html)

    def test_read_only_customer_gets_no_button(self):
        user = self.make_customer(role='readonly', username='nt_ro')
        html = self.page(user)
        self.assertNotIn('id="topbarNewTicket"', html)

    def test_role_switch_removes_it(self):
        """An administrator's Role Dashboards switch for the header's New
        Ticket applies here too (core.dashboard_widgets.action_enabled)."""
        from unittest import mock
        self.page(self.make_superuser())
        self.select(self.org)
        with mock.patch('core.dashboard_widgets.action_enabled', return_value=False):
            html = self.client.get(reverse('core:dashboard'), follow=True).content.decode()
        self.assertNotIn('id="topbarNewTicket"', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageHeaderBlockTests(TestCase):
    """A page fills page_header / header_actions in the bar and may replace the
    client switcher (the dashboard draws its own context switcher)."""

    def setUp(self):
        cache.clear()
        self.su = get_user_model().objects.create_user('hdr_su', 'h@x.com', 'pw', is_superuser=True,
                                                         is_staff=True)

    def render(self, body):
        request = RequestFactory().get(reverse('core:dashboard'))
        request.resolver_match = resolve(request.path)
        request.user = self.su
        request.session = {}
        return Template('{% extends "base.html" %}' + body).render(RequestContext(request, {}))

    def bar(self, html):
        return html.split('<nav class="navbar', 1)[1].split('</nav>\n', 1)[0]

    def test_blocks_land_in_the_bar(self):
        html = self.render('{% block page_header %}<h1 id="ph">Dashboard</h1>{% endblock %}'
                           '{% block header_actions %}<li id="ha">Customise</li>{% endblock %}')
        bar = self.bar(html)
        self.assertIn('<div class="topbar-page-head" id="topbarPageHead"><h1 id="ph">Dashboard</h1></div>', bar)
        self.assertIn('<li id="ha">Customise</li>', bar)
        # Customise sits after the client switcher and before the account menu.
        self.assertLess(bar.index('id="orgDropdown"'), bar.index('id="ha"'))
        self.assertLess(bar.index('id="ha"'), bar.index('id="userDropdown"'))

    def test_empty_by_default(self):
        bar = self.bar(self.render(''))
        self.assertIn('<div class="topbar-page-head" id="topbarPageHead"></div>', bar)
        self.assertIn('id="orgDropdown"', bar)

    def test_client_switcher_can_be_replaced(self):
        bar = self.bar(self.render('{% block topbar_client_switcher %}{% endblock %}'))
        self.assertNotIn('id="orgDropdown"', bar)
