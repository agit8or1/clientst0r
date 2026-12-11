"""116.33: the customer switcher lists only customers the user may open.

A technician with a client scope used to see every active customer in the
switcher, and opening one outside the scope was refused. The list now uses the
switch view's rule (accounts.permission_utils.navigable_org_ids via
core.client_switcher.authorized_organizations); superusers and unscoped MSP
staff keep seeing every customer.
"""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import Organization
from core.tests.test_client_switcher import PROBE, TEST_MIDDLEWARE, URLCONF, _switch_links
from psa.tests._base import _make_msp_tech


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, ROOT_URLCONF=URLCONF)
class ClientSwitcherScopeTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Scope A', slug='swscope-a')
        cls.b = Organization.objects.create(name='Scope B', slug='swscope-b')
        cls.c = Organization.objects.create(name='Scope C', slug='swscope-c')
        cls.all_ids = set(Organization.objects.filter(is_active=True).values_list('pk', flat=True))

        # A technician whose explicit global role (117.1) is bounded by the
        # client scope: the scope, not the membership, decides the customers.
        from accounts.testing import technician_role
        cls.scoped = _make_msp_tech(User.objects.create_user('swscope-tech', 't@x.test', 'pw'),
                                    global_role=technician_role())
        profile = cls.scoped.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.add(cls.a)
        Membership.objects.create(user=cls.scoped, organization=cls.a, role=Role.EDITOR)

        cls.unscoped = _make_msp_tech(User.objects.create_user('swscope-all', 'u@x.test', 'pw'))
        cls.admin = User.objects.create_superuser('swscope-root', 'r@x.test', 'pw')

    def _html(self, user):
        self.client.force_login(user)
        return self.client.get(PROBE).content.decode()

    def test_scoped_technician_sees_only_customers_in_scope(self):
        html = self._html(self.scoped)
        self.assertEqual(_switch_links(html), {self.a.pk})
        self.assertNotIn('Scope B', html)
        self.assertNotIn(reverse('accounts:switch_to_global_view'), html)

    def test_list_and_refusal_use_one_rule(self):
        self.client.force_login(self.scoped)
        resp = self.client.get(reverse('accounts:switch_organization', args=[self.b.pk]))
        self.assertRedirects(resp, reverse('core:dashboard'), fetch_redirect_response=False)
        self.assertNotEqual(self.client.session.get('current_organization_id'), self.b.pk)
        resp = self.client.get(reverse('accounts:switch_organization', args=[self.a.pk]))
        self.assertEqual(self.client.session.get('current_organization_id'), self.a.pk)

    def test_scope_change_shows_up_at_once(self):
        self.scoped.profile.scope_organizations.add(self.b)
        self.assertEqual(_switch_links(self._html(self.scoped)), {self.a.pk, self.b.pk})

    def test_unscoped_staff_and_superuser_see_every_customer(self):
        self.assertEqual(_switch_links(self._html(self.unscoped)), self.all_ids)
        self.client.logout()
        self.assertEqual(_switch_links(self._html(self.admin)), self.all_ids)

    def test_context_list_is_scoped(self):
        self.client.force_login(self.scoped)
        resp = self.client.get(reverse('core:dashboard'))
        self.assertEqual({o.pk for o in resp.context['user_organizations']}, {self.a.pk})
