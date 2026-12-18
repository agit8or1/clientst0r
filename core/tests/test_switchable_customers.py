"""152.79: rendered pages no longer list every customer a user may switch to.

core.context_processors.organization_context gives templates
``user_organizations`` as a lazy AuthorizedOrganizations: the navbar switcher
reads the first INLINE_ALL_LIMIT + 1 rows and, past those, a COUNT; iterating
(the PSA scope banner) reads them all. These tests pin what each kind of user
may switch to (superuser, global staff, scoped technician, customer user),
the switcher and scope banner contents, and that the queries of a page do not
grow with the number of customers.
"""
from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.shortcuts import render
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import path, reverse
from django.utils import timezone

from accounts.models import Membership, Role, UserType
from core import context_processors
from core.client_switcher import INLINE_ALL_LIMIT
from core.context_processors import AuthorizedOrganizations
from core.models import Organization
from core.tests.test_client_switcher import TEST_MIDDLEWARE, _set_user_type, _switch_links
from psa.tests._base import _make_msp_tech


def _switcher(request):
    return render(request, 'core/_client_switcher.html')


def _banner(request):
    return render(request, 'psa/_scope_banner.html')


from config.urls import urlpatterns as _real_urlpatterns  # noqa: E402

urlpatterns = [path('__sw_probe__/', _switcher), path('__banner_probe__/', _banner)] + list(_real_urlpatterns)
URLCONF = 'core.tests.test_switchable_customers'
SWITCHER, BANNER = '/__sw_probe__/', '/__banner_probe__/'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, ROOT_URLCONF=URLCONF)
class SwitchableCustomersTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        # Names out of creation order, so the order by name is visible.
        cls.orgs = [Organization.objects.create(name=f'Sw Customer {(i * 7) % 15:02d}', slug=f'sw-cust-{i}')
                    for i in range(15)]
        cls.inactive = Organization.objects.create(name='Sw Customer Gone', slug='sw-gone', is_active=False)
        cls.admin = User.objects.create_superuser('sw-root', 'r@x.test', 'pw')
        cls.staff = _make_msp_tech(User.objects.create_user('sw-staff', 's@x.test', 'pw'))

        from accounts.testing import technician_role
        cls.scoped = _make_msp_tech(User.objects.create_user('sw-scoped', 't@x.test', 'pw'),
                                    global_role=technician_role())
        profile = cls.scoped.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.add(cls.orgs[0], cls.orgs[1])
        Membership.objects.create(user=cls.scoped, organization=cls.orgs[0], role=Role.EDITOR)

        cls.customer = User.objects.create_user('sw-cust', 'c@x.test', 'pw')
        _set_user_type(cls.customer, UserType.ORG_USER)
        Membership.objects.create(user=cls.customer, organization=cls.orgs[3], role=Role.READONLY)
        Membership.objects.create(user=cls.customer, organization=cls.orgs[4], role=Role.READONLY, is_active=False)
        Membership.objects.create(user=cls.customer, organization=cls.inactive, role=Role.READONLY)

    def active_by_name(self, orgs=None):
        qs = Organization.objects.filter(is_active=True)
        if orgs is not None:
            qs = qs.filter(pk__in=[o.pk for o in orgs])
        return list(qs.order_by('name', 'pk').values_list('pk', flat=True))

    def context(self, user, org=None):
        self.client.force_login(user)
        if org is not None:
            self.client.get(reverse('accounts:switch_organization', args=[org.pk]))
        resp = self.client.get(SWITCHER)
        self.assertEqual(resp.status_code, 200)
        return resp

    # -- who may switch to what (unchanged rules) ------------------------

    def test_superuser_and_global_staff_every_active_customer_by_name(self):
        for user in (self.admin, self.staff):
            with self.subTest(user=user.username):
                ctx = self.context(user).context
                lst = ctx['user_organizations']
                self.assertIsInstance(lst, AuthorizedOrganizations)
                self.assertEqual([o.pk for o in lst], self.active_by_name())
                self.assertEqual(len(lst), len(self.active_by_name()))
                self.assertNotIn(self.inactive.pk, [o.pk for o in lst])
                self.assertEqual([o.pk for o in lst[:10]], self.active_by_name()[:10])
                cs = ctx['client_switcher']
                self.assertEqual(cs['total'], len(self.active_by_name()))
                self.assertFalse(cs['show_all_inline'])
                self.assertTrue(cs['search_enabled'])
                self.assertTrue(cs['can_global_view'])

    def test_scoped_technician_gets_the_scope_only(self):
        ctx = self.context(self.scoped).context
        self.assertEqual([o.pk for o in ctx['user_organizations']], self.active_by_name(self.orgs[:2]))
        cs = ctx['client_switcher']
        self.assertEqual((cs['total'], cs['show_all_inline']), (2, True))
        self.assertEqual([o.pk for o in cs['inline_orgs']], self.active_by_name(self.orgs[:2]))
        self.assertFalse(cs['can_global_view'])

    def test_customer_user_gets_active_memberships_only(self):
        ctx = self.context(self.customer).context
        self.assertEqual([o.pk for o in ctx['user_organizations']], [self.orgs[3].pk])
        cs = ctx['client_switcher']
        self.assertEqual((cs['total'], [o.pk for o in cs['inline_orgs']]), (1, [self.orgs[3].pk]))

    def test_anonymous_gets_an_empty_list(self):
        self.client.logout()
        request = self.client.get(reverse('core:dashboard')).wsgi_request
        self.assertEqual(context_processors.organization_context(request)['user_organizations'], [])

    def test_switcher_markup_per_user(self):
        from core.models import RecentClient
        RecentClient.objects.create(user=self.admin, organization=self.orgs[5], switched_at=timezone.now())
        RecentClient.objects.create(user=self.admin, organization=self.inactive, switched_at=timezone.now())
        html = self.context(self.admin).content.decode()
        # Past ten customers: recents (active ones) and search, no full list.
        self.assertEqual(_switch_links(html), {self.orgs[5].pk})
        self.assertIn('id="clientSwitcherSearch"', html)
        self.assertEqual(_switch_links(self.context(self.scoped).content.decode()),
                         {self.orgs[0].pk, self.orgs[1].pk})
        self.assertEqual(_switch_links(self.context(self.customer, self.orgs[3]).content.decode()),
                         {self.orgs[3].pk})

    def test_recents_of_a_scoped_technician_stay_in_scope(self):
        from core.models import RecentClient
        extra = [Organization.objects.create(name=f'Sw Extra {i}', slug=f'sw-extra-{i}') for i in range(10)]
        self.scoped.profile.scope_organizations.add(*extra)
        RecentClient.objects.create(user=self.scoped, organization=self.orgs[1], switched_at=timezone.now())
        RecentClient.objects.create(user=self.scoped, organization=self.orgs[9],   # out of scope
                                     switched_at=timezone.now())
        cs = self.context(self.scoped).context['client_switcher']
        self.assertFalse(cs['show_all_inline'])
        self.assertEqual(cs['total'], 12)
        self.assertEqual([o.pk for o in cs['recents']], [self.orgs[1].pk])

    # -- scope banner --------------------------------------------------------

    def test_scope_banner_lists_what_the_user_may_switch_to(self):
        for user, expected in ((self.admin, self.active_by_name()), (self.staff, self.active_by_name()),
                               (self.scoped, self.active_by_name(self.orgs[:2]))):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.client.get(reverse('accounts:switch_to_global_view'))
                html = self.client.get(BANNER).content.decode()
                # Global View for those who reach every customer; a scoped
                # technician stays in a customer and gets its Switch menu.
                self.assertIn('Pick a client' if user != self.scoped else 'PSA scope', html)
                self.assertEqual(sorted(_switch_links(html)), sorted(expected))
        html = self.context(self.customer, self.orgs[3])
        html = self.client.get(BANNER).content.decode()
        self.assertIn('PSA scope', html)
        self.assertEqual(_switch_links(html), set())

    # -- cost ------------------------------------------------------------------

    def test_navbar_never_reads_every_customer(self):
        self.client.force_login(self.admin)
        with mock.patch.object(AuthorizedOrganizations, '_all', side_effect=AssertionError('read every row')):
            resp = self.client.get(SWITCHER)
            self.client.get(reverse('core:dashboard'))
        self.assertEqual(resp.status_code, 200)

    def test_queries_do_not_grow_with_customers(self):
        self.client.force_login(self.admin)

        def count():
            self.client.get(SWITCHER)
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(SWITCHER)
            return len(ctx.captured_queries)
        few = count()
        Organization.objects.bulk_create([Organization(name=f'Sw Bulk {i:03d}', slug=f'sw-bulk-{i}')
                                          for i in range(60)])
        self.assertEqual(count(), few)

    def test_lazy_list_reads_only_what_is_asked(self):
        lst = AuthorizedOrganizations(Organization.objects.filter(is_active=True).order_by('name', 'pk'))
        with CaptureQueriesContext(connection) as ctx:
            first = lst[:INLINE_ALL_LIMIT]
            n = len(lst)
        self.assertEqual(len(ctx.captured_queries), 2)
        self.assertIn('LIMIT', ctx.captured_queries[0]['sql'])
        self.assertIn('COUNT', ctx.captured_queries[1]['sql'])
        self.assertEqual([o.pk for o in first], self.active_by_name()[:INLINE_ALL_LIMIT])
        self.assertEqual(n, len(self.active_by_name()))
        self.assertTrue(lst)
        self.assertEqual(lst[-1].pk, self.active_by_name()[-1])
        self.assertFalse(AuthorizedOrganizations(None))
        self.assertEqual(list(AuthorizedOrganizations(None)), [])
