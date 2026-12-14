"""Custom menu links (roadmap 113.37): Settings → General → Menu Links and
the sidebar's Links group.

core/models.py (CustomMenuLink), core/menu_links.py, core/menu_link_views.py,
templates/core/_primary_nav_links.html. What must hold:

* only http(s) addresses with a host and no credentials, or a path on this
  site starting with a single "/", are accepted (no javascript:, data:,
  protocol-relative //, backslashes, whitespace or control characters);
* the icon is one Font Awesome class name;
* a link is drawn only for the users its visibility names; disabled links
  and a URL written around the form are never drawn; no links, no group;
* a new-tab link carries target="_blank" rel="noopener noreferrer";
* the management pages are superuser-only, and every create, change and
  delete writes an audit row;
* a link on this site is a palette destination; an external one is not.
"""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.menu_links import may_see, validate_icon, validate_menu_url
from core.models import CustomMenuLink
from core.tests.test_navbar_grouping import TEST_MIDDLEWARE, NavbarTestBase, sidebar

User = get_user_model()

GOOD_URLS = [
    'https://example.com', 'https://example.com/', 'http://status.example.com:8080/path?q=1#x',
    'HTTPS://Example.com/Path', 'https://[2001:db8::1]/', '/core/guides/', '/psa/tickets/?view=sla',
    '/', 'https://wiki.example.com/a%20b',
]
BAD_URLS = [
    '', '   ', 'javascript:alert(1)', 'JavaScript:alert(1)', ' javascript:alert(1)',
    'data:text/html;base64,PHNjcmlwdD4=', 'vbscript:msgbox(1)', 'file:///etc/passwd',
    'ftp://example.com/', '//evil.example.com/', '/\\evil.example.com', '\\\\evil.example.com',
    'https:\\\\evil.example.com', 'example.com', 'www.example.com/path', 'https://', 'http:///path',
    'https://exa mple.com/', 'https://example.com/\tpath', 'https://example.com/\npath',
    'java\nscript:alert(1)', 'https://example.com/\x00', 'https://example.com/​x',
    'https://example.com/‮exe', 'https://user:pass@example.com/', 'https://user@example.com/',
    'https://example.com:99999/', 'relative/path', 'mailto:a@example.com', 'https://' + 'a' * 2000 + '.com',
]


class UrlValidationTests(SimpleTestCase):

    def test_good_urls_are_accepted_unchanged(self):
        for url in GOOD_URLS:
            with self.subTest(url=url):
                self.assertEqual(validate_menu_url(url), url)

    def test_surrounding_spaces_are_trimmed(self):
        self.assertEqual(validate_menu_url('  https://example.com/  '), 'https://example.com/')

    def test_bad_urls_are_refused(self):
        for url in BAD_URLS:
            with self.subTest(url=url):
                with self.assertRaises(ValidationError):
                    validate_menu_url(url)

    def test_icons(self):
        self.assertEqual(validate_icon(''), 'fa-link')
        self.assertEqual(validate_icon('fa-book'), 'fa-book')
        self.assertEqual(validate_icon('fas fa-chart-line'), 'fa-chart-line')
        for bad in ('book', 'fa-Book', 'fa-book" onmouseover="x', 'fa-book fa-spin', 'fa-<b>', 'fab fa-github'):
            with self.subTest(icon=bad):
                with self.assertRaises(ValidationError):
                    validate_icon(bad)


class ModelAndVisibilityTests(TestCase):

    def test_full_clean_refuses_a_bad_url_and_icon(self):
        link = CustomMenuLink(name='x', url='javascript:alert(1)', icon='nope')
        with self.assertRaises(ValidationError) as cm:
            link.full_clean()
        self.assertIn('url', cm.exception.message_dict)
        self.assertIn('icon', cm.exception.message_dict)

    def test_full_clean_accepts_and_trims(self):
        link = CustomMenuLink(name='Wiki', url=' https://wiki.example.com/ ', icon='fa-book')
        link.full_clean()
        self.assertEqual(link.url, 'https://wiki.example.com/')
        self.assertTrue(link.open_in_new_tab)
        self.assertEqual(link.visibility, CustomMenuLink.STAFF)

    def test_visibility_matrix(self):
        su = User.objects.create_superuser('ml-su', 'su@x.com', 'x')
        plain = User.objects.create_user('ml-plain', 'p@x.com', 'x')
        E, S, U = CustomMenuLink.EVERYONE, CustomMenuLink.STAFF, CustomMenuLink.SUPERUSERS
        cases = [
            (E, su, False, True), (S, su, False, True), (U, su, False, True),
            (E, plain, True, True), (S, plain, True, True), (U, plain, True, False),
            (E, plain, False, True), (S, plain, False, False), (U, plain, False, False),
            ('unknown', su, True, False), (E, None, False, False),
        ]
        for vis, user, staff, expected in cases:
            with self.subTest(vis=vis, user=getattr(user, 'username', None), staff=staff):
                self.assertEqual(may_see(vis, user, staff), expected)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SidebarLinksTests(NavbarTestBase):

    def setUp(self):
        super().setUp()
        self.everyone = CustomMenuLink.objects.create(
            name='Status page', url='https://status.example.com/', icon='fa-heart-pulse',
            visibility=CustomMenuLink.EVERYONE, sort_order=2)
        self.staff = CustomMenuLink.objects.create(
            name='Team wiki', url='/core/guides/', icon='fa-book', visibility=CustomMenuLink.STAFF,
            open_in_new_tab=False, sort_order=1)
        self.admins = CustomMenuLink.objects.create(
            name='Hypervisor', url='https://hv.example.com/', visibility=CustomMenuLink.SUPERUSERS, sort_order=3)
        self.off = CustomMenuLink.objects.create(
            name='Old tool', url='https://old.example.com/', visibility=CustomMenuLink.EVERYONE, enabled=False)

    def test_superuser_sees_every_enabled_link_in_order(self):
        nav = sidebar(self.page(self.make_superuser()))
        self.assertEqual(nav['links'], ['/core/guides/', 'https://status.example.com/', 'https://hv.example.com/'])

    def test_technician_sees_everyone_and_staff_links(self):
        nav = sidebar(self.page(self.make_technician()))
        self.assertEqual(nav['links'], ['/core/guides/', 'https://status.example.com/'])

    def test_customer_sees_only_everyone_links(self):
        nav = sidebar(self.page(self.make_customer()))
        self.assertEqual(nav['links'], ['https://status.example.com/'])

    def test_no_visible_links_no_group(self):
        CustomMenuLink.objects.filter(visibility=CustomMenuLink.EVERYONE).delete()
        html = self.page(self.make_customer())
        self.assertNotIn('data-group="links"', html)
        self.assertNotIn('appNavGroup-links', html)

    def test_no_links_at_all_no_group(self):
        for link in CustomMenuLink.objects.all():
            link.delete()
        html = self.page(self.make_superuser())
        self.assertNotIn('data-group="links"', html)

    def test_new_tab_rel_and_same_tab(self):
        html = self.page(self.make_superuser())
        self.assertIn('href="https://status.example.com/" target="_blank" rel="noopener noreferrer"', html)
        same = html.split('href="/core/guides/"', 1)[1].split('>', 1)[0]
        self.assertNotIn('target=', same)
        self.assertIn('fas fa-heart-pulse', html)
        self.assertNotIn('Old tool', html)

    def test_a_change_is_drawn_at_the_next_request(self):
        su = self.make_superuser()
        self.page(su)   # warm the per-process copy
        CustomMenuLink.objects.create(name='Fresh', url='https://fresh.example.com/',
                                      visibility=CustomMenuLink.EVERYONE)
        self.assertIn('https://fresh.example.com/', sidebar(self.page(su))['links'])
        self.everyone.enabled = False
        self.everyone.save()
        self.assertNotIn('https://status.example.com/', sidebar(self.page(su))['links'])

    def test_a_url_written_around_the_form_is_not_drawn(self):
        CustomMenuLink.objects.filter(pk=self.everyone.pk).update(url='javascript:alert(1)')
        from core import menu_links
        menu_links.changed()   # .update() sends no signal
        html = self.page(self.make_superuser())
        self.assertNotIn('javascript:alert(1)', html)
        self.assertNotIn('https://status.example.com/', sidebar(html)['links'])

    def test_the_name_is_escaped(self):
        CustomMenuLink.objects.create(name='<b>x</b>"', url='https://e.example.com/',
                                      visibility=CustomMenuLink.EVERYONE)
        html = self.page(self.make_superuser())
        self.assertNotIn('<b>x</b>', html)
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', html)

    def test_palette_lists_links_on_this_site_only(self):
        self.page(self.make_superuser())
        dests = self.client.get(reverse('core:palette_home')).json()['destinations']
        hrefs = {d['href'] for d in dests}
        self.assertIn('/core/guides/', hrefs)
        self.assertFalse(any(h.startswith('http') for h in hrefs))

    def test_portal_base_never_draws_the_sidebar(self):
        from pathlib import Path
        from django.conf import settings
        src = (Path(settings.BASE_DIR) / 'templates' / 'portal' / 'base.html').read_text()
        self.assertNotIn('pnav', src)
        self.assertNotIn('_primary_nav', src)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ManagePageTests(NavbarTestBase):

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_non_superusers_are_refused(self):
        link = CustomMenuLink.objects.create(name='W', url='/core/guides/')
        for user in (self.make_technician(), self.make_customer()):
            self.login(user)
            for name, args in (('core:menu_link_list', ()), ('core:menu_link_create', ()),
                               ('core:menu_link_edit', (link.pk,)), ('core:menu_link_delete', (link.pk,))):
                with self.subTest(user=user.username, page=name):
                    r = self.client.get(reverse(name, args=args))
                    self.assertIn(r.status_code, (302, 403))
                    if r.status_code == 302:
                        self.assertIn(reverse('two_factor:login'), r['Location'])
            r = self.client.post(reverse('core:menu_link_create'),
                                 {'name': 'X', 'url': 'https://x.example.com/', 'icon': 'fa-link',
                                  'visibility': 'everyone', 'sort_order': 0, 'enabled': 'on'})
            self.assertIn(r.status_code, (302, 403))
            r = self.client.post(reverse('core:menu_link_delete', args=[link.pk]))
            self.assertIn(r.status_code, (302, 403))
        self.assertEqual(CustomMenuLink.objects.count(), 1)

    def test_create_edit_delete_with_audit(self):
        su = self.make_superuser()
        self.login(su)
        self.assertEqual(self.client.get(reverse('core:menu_link_list')).status_code, 200)
        r = self.client.post(reverse('core:menu_link_create'), {
            'name': 'Docs', 'url': 'https://docs.example.com/', 'icon': 'fa-book',
            'visibility': 'staff', 'open_in_new_tab': 'on', 'sort_order': 5, 'enabled': 'on'})
        self.assertRedirects(r, reverse('core:menu_link_list'), fetch_redirect_response=False)
        link = CustomMenuLink.objects.get()
        self.assertEqual((link.name, link.created_by), ('Docs', su))
        row = AuditLog.objects.filter(object_type='core.CustomMenuLink', action='create').get()
        self.assertEqual((row.object_id, row.user), (link.pk, su))
        self.assertEqual(row.extra_data['values']['url'], 'https://docs.example.com/')

        r = self.client.post(reverse('core:menu_link_edit', args=[link.pk]), {
            'name': 'Docs', 'url': '/core/guides/', 'icon': 'fa-book',
            'visibility': 'everyone', 'sort_order': 5, 'enabled': 'on'})
        self.assertEqual(r.status_code, 302)
        link.refresh_from_db()
        self.assertEqual((link.url, link.visibility, link.open_in_new_tab), ('/core/guides/', 'everyone', False))
        row = AuditLog.objects.filter(object_type='core.CustomMenuLink', action='update').get()
        self.assertEqual(set(row.extra_data['changed_fields']), {'url', 'visibility', 'open_in_new_tab'})

        # GET only asks; POST removes.
        r = self.client.get(reverse('core:menu_link_delete', args=[link.pk]))
        self.assertContains(r, 'Delete link')
        self.assertTrue(CustomMenuLink.objects.filter(pk=link.pk).exists())
        r = self.client.post(reverse('core:menu_link_delete', args=[link.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(CustomMenuLink.objects.exists())
        row = AuditLog.objects.filter(object_type='core.CustomMenuLink', action='delete').get()
        self.assertEqual(row.object_id, link.pk)

    def test_bad_input_is_refused_with_a_message(self):
        self.login(self.make_superuser())
        for url, icon in (('javascript:alert(1)', 'fa-link'), ('//evil.example.com/', 'fa-link'),
                          ('https://ok.example.com/', 'fa-x" onclick="y')):
            with self.subTest(url=url, icon=icon):
                r = self.client.post(reverse('core:menu_link_create'), {
                    'name': 'Bad', 'url': url, 'icon': icon, 'visibility': 'everyone',
                    'sort_order': 0, 'enabled': 'on'})
                self.assertEqual(r.status_code, 200)
                self.assertContains(r, 'text-danger')
        self.assertFalse(CustomMenuLink.objects.exists())
        self.assertFalse(AuditLog.objects.filter(object_type='core.CustomMenuLink').exists())

    def test_page_is_in_the_general_settings_category(self):
        self.login(self.make_superuser())
        center = self.client.get(reverse('core:settings_home')).content.decode()
        self.assertIn(f'href="{reverse("core:menu_link_list")}"', center)
        page = self.client.get(reverse('core:menu_link_create')).content.decode()
        self.assertRegex(page, r'data-settings-group="settings_general">\s*<a class="nav-link active"')
