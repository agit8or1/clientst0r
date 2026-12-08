"""116.31: tenant-isolation matrix over every Customer 360 page and API
endpoint, and a standalone pass with no integration configured.

Every customer360 URL that takes a customer id is requested (GET and POST)
by a technician whose reach is another customer, and by a customer user of
the customer itself: each answer must be 404 (or 405 for a method the view
does not take) — never a page, a redirect after a change, or a 403 that
confirms the customer exists. The pattern list is read from the URL
configuration, so a new page is covered the day it is added.
"""
import re

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from accounts.models import Membership, Role
from api.models import APIKey, APIKeyScope
from assets.models import Asset, Contact
from core.models import Organization
from customer360.api import ROUTES
from customer360.api_sites import SITE_ROUTES
from customer360.models import DHCPScope, LocationFacility
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

ALLOWED = (404, 405)


def _tech(username, org):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=Role.OWNER)
    return user


def customer360_patterns():
    """(name, route, converters) of every customer360 URL with an org_id."""
    resolver = get_resolver()
    out = []

    def walk(patterns, prefix, ns):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern), p.namespace or ns)
            elif isinstance(p, URLPattern) and ns == 'customer360' and p.name:
                route = prefix + str(p.pattern)
                if '<int:org_id>' in route:
                    out.append((p.name, route))
    walk(resolver.url_patterns, '', None)
    return out


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IsolationMatrixTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Matrix', slug='acme-c360matrix')
        cls.other = Organization.objects.create(name='Globex Matrix', slug='globex-c360matrix')
        cls.outsider = _tech('c360matrix-out', cls.other)
        cls.tech = _tech('c360matrix-tech', cls.org)
        cls.customer = User.objects.create_user('c360matrix-cust', 'mc@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)
        cls.loc = Location.objects.create(organization=cls.org, name='HQ', street_address='1 Main', city='S',
                                          postal_code='1')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='A', last_name='B')
        cls.asset = Asset.objects.create(organization=cls.org, name='A-1', asset_type='server')
        LocationFacility.objects.create(organization=cls.org, location=cls.loc, parking='P')
        cls.scope = DHCPScope.objects.create(organization=cls.org, name='LAN', range_start='10.0.0.10',
                                             range_end='10.0.0.20')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = user.memberships.first().organization_id
        s.save()

    def fill(self, route):
        values = {'org_id': self.org.pk, 'location_id': self.loc.pk, 'contact_id': self.contact.pk,
                  'pk': self.scope.pk, 'asset_id': self.asset.pk, 'term_id': 1, 'kind': 'dhcp',
                  'slug': 'x', 'section': 'x', 'tab': 'x'}

        def repl(m):
            name = m.group(2)
            return str(values.get(name, 1))
        path = re.sub(r'<(?:(\w+):)?(\w+)>', repl, route)
        return '/' + path.lstrip('^').replace('\\Z', '').replace('$', '')

    def test_pattern_list_is_complete_enough(self):
        names = {n for n, _r in customer360_patterns()}
        for expected in ('site_sheet', 'infrastructure', 'reconciliation', 'intelligence', 'vendor_account_list',
                         'domain_list', 'export'):
            self.assertIn(expected, names)
        self.assertGreater(len(names), 40)

    def _matrix(self, user):
        self.login(user)
        failures = []
        for name, route in customer360_patterns():
            url = self.fill(route)
            for method in ('get', 'post'):
                status = getattr(self.client, method)(url).status_code
                if status not in ALLOWED:
                    failures.append(f'{method.upper()} {url} ({name}) -> {status}')
        self.assertEqual(failures, [], '\n'.join(failures))

    def test_out_of_reach_technician_gets_404_everywhere(self):
        self._matrix(self.outsider)

    def test_customer_user_gets_404_everywhere(self):
        self._matrix(self.customer)

    def test_own_technician_reaches_the_pages(self):
        self.login(self.tech)
        for name in ('infrastructure', 'reconciliation', 'intelligence'):
            self.assertEqual(self.client.get(reverse(f'customer360:{name}', args=[self.org.pk])).status_code, 200)

    def test_api_customer_user_key_403_on_every_endpoint(self):
        _, raw = APIKey.create_key(organization=self.org, user=self.customer, name='m', role=Role.OWNER,
                                   scope=APIKeyScope.ALL)
        for segment, _v, _b in ROUTES + SITE_ROUTES:
            with self.subTest(segment=segment):
                r = self.client.get(f'/api/customer360/{segment}/', HTTP_AUTHORIZATION=f'Bearer {raw}')
                self.assertEqual(r.status_code, 403)

    def test_api_out_of_reach_key_never_sees_rows(self):
        _, raw = APIKey.create_key(organization=self.other, user=self.outsider, name='m', role=Role.OWNER,
                                   scope=APIKeyScope.ALL)
        for segment, _v, _b in ROUTES + SITE_ROUTES:
            with self.subTest(segment=segment):
                r = self.client.get(f'/api/customer360/{segment}/?organization=all',
                                    HTTP_AUTHORIZATION=f'Bearer {raw}')
                self.assertIn(r.status_code, (200, 403))
                if r.status_code == 200:
                    for row in r.json()['results']:
                        self.assertNotEqual(row.get('organization'), self.org.pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StandaloneTests(TestCase):
    """No RMM, controller, Microsoft 365 or peer app configured, AI off."""

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Solo Co', slug='solo-c360')
        cls.tech = _tech('c360solo-tech', cls.org)
        cls.loc = Location.objects.create(organization=cls.org, name='HQ', street_address='1 Main', city='S',
                                          postal_code='1')

    def test_pages_work_without_integration_controls(self):
        self.client.force_login(self.tech)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        from integrations.models import M365Connection, RMMConnection, UnifiConnection
        self.assertFalse(RMMConnection.objects.exists() or UnifiConnection.objects.exists()
                         or M365Connection.objects.exists())
        urls = [reverse('customer360:infrastructure', args=[self.org.pk]),
                reverse('customer360:site_sheet', args=[self.org.pk, self.loc.pk]),
                reverse('customer360:site_infrastructure', args=[self.org.pk, self.loc.pk]),
                reverse('customer360:reconciliation', args=[self.org.pk]),
                reverse('customer360:intelligence', args=[self.org.pk]),
                reverse('accounts:organization_detail', args=[self.org.pk])]
        for url in urls:
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                html = r.content.decode()
                self.assertNotIn('Fill from integrations', html)
                self.assertNotIn('Rem0te', html)
        page = self.client.get(urls[0]).content.decode()
        self.assertNotIn('Sync review', page)
        intel = self.client.get(urls[4])
        self.assertContains(intel, 'Facts (no AI)')
        self.assertNotContains(intel, 'Suggest with AI')
