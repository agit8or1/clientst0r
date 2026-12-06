"""116.27 search within one customer across its Customer 360 sections."""
import re
from urllib.parse import quote

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Vendor
from core.a11y_lint import check_html, summarize
from core.models import Organization
from customer360 import profile_search as ps
from customer360.models import (
    CustomerDomain, CustomerTerm, CustomerVendorAccount, IntrusionAlarmSystem, PhoneNumber, PhoneSystem,
    SecurityControl, TechnologyRoadmapItem,
)
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

FULL = dict(assets_view=True, assets_edit=True, monitoring_view=True, security_alerts_view=True,
            view_backup_status=True)
SECRET = 'zephyr-Alarm-Code-Never-Shown'


def _tech(username, org, **flags):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    tpl = RoleTemplate.objects.create(name=f'r-{username}', is_system_template=False, **flags)
    Membership.objects.create(user=user, organization=org, role=Role.EDITOR, role_template=tpl, is_active=True)
    return user


def _groups(html):
    return re.findall(r'data-search-section="([a-z]+)"', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360srch')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360srch')
        cls.su = User.objects.create_superuser('c360srch-su', 'su@x.test', 'pw')
        cls.tech = _tech('c360srch-tech', cls.org, **FULL)
        cls.vendor = Vendor.objects.create(name='Zephyr Telecom', slug='zephyr-c360srch')
        cls.passcode = Password.objects.create(organization=cls.org, title='Zephyr alarm passcode',
                                               username='zephyr-user')
        cls.passcode.set_password(SECRET)
        cls.passcode.save()
        org = cls.org
        CustomerVendorAccount.objects.create(organization=org, vendor=cls.vendor, notes='Main carrier',
                                             account_number='ZEPHYR-ACCT-77')
        cls.system = PhoneSystem.objects.create(organization=org, name='Front desk PBX',
                                                after_hours_routing='Forward to the Zephyr answering service')
        PhoneNumber.objects.create(organization=org, number='+1 555 0100', assigned_to='Zephyr hotline',
                                   phone_system=cls.system)
        CustomerDomain.objects.create(organization=org, name='zephyr-c360srch.com')
        SecurityControl.objects.create(organization=org, area='mfa', notes='Zephyr tokens for admins')
        TechnologyRoadmapItem.objects.create(organization=org, title='Replace zephyr firewall')
        IntrusionAlarmSystem.objects.create(organization=org, name='Warehouse alarm', passcode=cls.passcode,
                                            account_number='ZEPHYR-MON-1')
        # Another customer's records with the same word never appear.
        other_vendor = Vendor.objects.create(name='Globex Zephyr Supply', slug='globex-zephyr-c360srch')
        CustomerVendorAccount.objects.create(organization=cls.other, vendor=other_vendor)
        PhoneSystem.objects.create(organization=cls.other, name='Globex zephyr PBX')
        TechnologyRoadmapItem.objects.create(organization=cls.other, title='Globex zephyr upgrade')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        return self.client

    def search_url(self, q, org=None):
        return reverse('accounts:organization_detail', args=[(org or self.org).pk]) + f'?tab=search&q={quote(q)}'

    def search(self, user, q, org=None):
        r = self.login(user).get(self.search_url(q, org))
        self.assertEqual(r.status_code, 200)
        return r


class SearchResultsTests(_Base):

    def test_results_across_sections_with_links_and_highlight(self):
        r = self.search(self.tech, 'zephyr')
        html = r.content.decode()
        groups = _groups(html)
        for key in ('domains', 'phone', 'vendors', 'lifecycle', 'security'):
            self.assertIn(key, groups)
        # in section order, each section once
        self.assertEqual(len(groups), len(set(groups)))
        self.assertIn('<mark>Zephyr</mark>', html)
        vendor_acct = CustomerVendorAccount.objects.get(organization=self.org)
        self.assertIn(reverse('customer360:vendor_account_detail', args=[self.org.pk, vendor_acct.pk]), html)
        self.assertIn(reverse('customer360:phone_system_detail', args=[self.org.pk, self.system.pk]), html)
        self.assertIn('<mark>Zephyr</mark> hotline', html)
        self.assertIn('Forward to the', html)
        # the search box keeps the query and the tab strip has no Search tab
        self.assertIn('id="cw-search-q"', html)
        self.assertIn('value="zephyr"', html)
        self.assertNotIn('data-key="search"', html)
        self.assertEqual(r.context['ws']['total'], sum(len(g['items']) for g in r.context['ws']['groups']))

    def test_other_customers_records_never_appear(self):
        ws = self.search(self.su, 'zephyr').context['ws']
        titles = [i['title'] for g in ws['groups'] for i in g['items']]
        self.assertTrue(titles)
        self.assertFalse([t for t in titles if 'Globex' in t], titles)
        items = [i for g in self.search(self.su, 'globex').context['ws']['groups'] for i in g['items']]
        self.assertEqual(items, [])

    def test_technician_outside_scope_gets_nothing(self):
        r = self.login(self.tech).get(self.search_url('zephyr', self.other))
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(b'Globex zephyr PBX', r.content)

    def test_short_query_searches_nothing(self):
        r = self.search(self.tech, 'z')
        self.assertTrue(r.context['ws']['too_short'])
        self.assertEqual(r.context['ws']['groups'], [])
        self.assertEqual(self.search(self.tech, '').context['ws']['groups'], [])

    def test_cap_per_source_says_more(self):
        for i in range(ps.PER_SOURCE + 3):
            TechnologyRoadmapItem.objects.create(organization=self.org, title=f'Zephyr item {i}')
        ws = self.search(self.tech, 'zephyr item').context['ws']
        group = next(g for g in ws['groups'] if g['key'] == 'lifecycle')
        self.assertEqual(len(group['items']), ps.PER_SOURCE)
        self.assertTrue(group['more'])


class SearchPermissionTests(_Base):

    def test_missing_section_permission_hides_its_results(self):
        limited = _tech('c360srch-limited', self.org, assets_view=True, assets_edit=True, monitoring_view=False,
                        security_alerts_view=False)
        groups = [g['key'] for g in self.search(limited, 'zephyr').context['ws']['groups']]
        self.assertIn('vendors', groups)
        self.assertIn('phone', groups)
        self.assertNotIn('domains', groups)     # needs View monitors
        self.assertNotIn('security', groups)    # needs View security alerts

    def test_each_group_is_a_visible_section(self):
        from customer360.sections import visible_sections
        limited = _tech('c360srch-ro', self.org, assets_view=True)
        r = self.search(limited, 'zephyr')
        visible = {s.key for s in visible_sections(r.wsgi_request, self.org)}
        groups = {g['key'] for g in r.context['ws']['groups']}
        self.assertTrue(groups)
        self.assertLessEqual(groups, visible)

    def test_customer_user_has_no_search(self):
        customer = User.objects.create_user('c360srch-cust', 'c@x.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        c = self.login(customer)
        base = reverse('accounts:organization_detail', args=[self.org.pk])
        self.assertNotIn('id="cw-search-q"', c.get(base).content.decode())
        self.assertEqual(c.get(self.search_url('zephyr')).status_code, 404)

    def test_no_searchable_section_no_search_box(self):
        empty = Organization.objects.create(name='Initech', slug='initech-c360srch')
        nothing = _tech('c360srch-none', empty, assets_view=False, monitoring_view=False,
                        security_alerts_view=False)
        html = self.login(nothing).get(reverse('accounts:organization_detail', args=[empty.pk])).content.decode()
        self.assertNotIn('id="cw-search-q"', html)


class SearchSecretsTests(_Base):

    def test_vault_and_account_identifiers_never_matched_or_shown(self):
        for q in (SECRET, 'Alarm-Code', 'passcode', 'ZEPHYR-ACCT', 'ZEPHYR-MON', 'zephyr-user'):
            ws = self.search(self.su, q).context['ws']
            self.assertEqual(ws['groups'], [], q)
        html = self.search(self.su, 'zephyr').content.decode()
        for text in (SECRET, 'Zephyr alarm passcode', 'ZEPHYR-ACCT-77', 'ZEPHYR-MON-1', 'zephyr-user'):
            self.assertNotIn(text, html)

    def test_registry_refuses_secret_fields(self):
        from customer360.models import CloudService, HostingService, PhoneNumber as PN
        bad = [(PN, 'porting_pin'), (PN, 'porting_pin__title'), (IntrusionAlarmSystem, 'passcode__title'),
               (IntrusionAlarmSystem, 'account_number'), (HostingService, 'credential__username'),
               (HostingService, 'account_id'), (CloudService, 'credential'), (CustomerDomain, 'ownership')]
        for model, lookup in bad:
            with self.assertRaises(ValueError, msg=lookup):
                ps.register_source('t', 'phone', 'T', model, (lookup,), title=str, url=lambda o, org: '')
        self.assertIsNone(next((s for s in ps.all_sources() if s.key == 't'), None))
        for source in ps.all_sources():
            for lookup in source.fields:
                self.assertNotRegex(lookup, r'credential|passcode|pin\b|password|account_(number|id)')


class SearchEscapingTests(_Base):

    def test_record_text_is_escaped(self):
        CustomerTerm.objects.create(organization=self.org, term='<script>alert("zephyr")</script>',
                                    meaning='<img src=x onerror=alert(1)> zephyr')
        html = self.search(self.tech, 'zephyr').content.decode()
        pane = html.split('id="cw-pane-search"', 1)[1]
        self.assertNotIn('<script>alert', pane)
        self.assertNotIn('<img src=x', pane)
        self.assertIn('&lt;script&gt;', pane)
        self.assertIn('profile', _groups(html))
        # the query itself is escaped too
        html = self.search(self.tech, '"><b>zephyr').content.decode()
        self.assertNotIn('"><b>zephyr', html)


class SearchBudgetTests(_Base):

    def count(self, c, path):
        """Lower of two counts (a timed cache can expire between visits under a
        loaded run; a per-row query is paid on every visit)."""
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(c.get(path).status_code, 200)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def fill(self, n, start):
        for i in range(start, start + n):
            TechnologyRoadmapItem.objects.create(organization=self.org, title=f'Zephyr roadmap {i}')
            PhoneSystem.objects.create(organization=self.org, name=f'Zephyr PBX {i}')
            PhoneNumber.objects.create(organization=self.org, number=f'+1 555 02{i:02d}', phone_system=self.system,
                                       assigned_to=f'Zephyr desk {i}')
            CustomerTerm.objects.create(organization=self.org, term=f'Zephyr {i}', meaning='a zephyr word')
            SecurityControl.objects.get_or_create(organization=self.org, area='mfa')

    def test_queries_do_not_grow_with_rows(self):
        c = self.login(self.tech)
        path = self.search_url('zephyr')
        self.fill(1, 0)
        self.count(c, path)  # warm caches
        small = self.count(c, path)
        self.fill(ps.PER_SOURCE * 2, 10)
        self.assertEqual(self.count(c, path), small)


class SearchA11yTests(_Base):

    def test_search_page_and_box(self):
        problems = {}
        for user in (self.su, self.tech):
            c = self.login(user)
            for q in ('zephyr', 'z', 'nothing-matches-this'):
                r = c.get(self.search_url(q))
                self.assertEqual(r.status_code, 200)
                found = check_html(r.content.decode())
                if found:
                    problems[f'{user.username} {q}'] = summarize(found)
        html = self.login(self.tech).get(reverse('accounts:organization_detail', args=[self.org.pk])).content.decode()
        self.assertIn('role="search"', html)
        found = check_html(html)
        if found:
            problems['overview'] = summarize(found)
        self.assertEqual(problems, {})
