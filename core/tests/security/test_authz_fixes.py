"""Regression tests for the customer-boundary fixes found with the
authorization inventory (117.45-117.48). Each test fails on the code before
the fix. Technicians here have a client scope of Alpha only; Bravo is the
other customer."""
from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, builtin, staff


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, RATELIMIT_ENABLE=False)
class _Fixes(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from accounts.models import Membership
        from docs.models import Document

        def scoped(username, role):
            u = staff(username, role)
            u.profile.client_scope = 'selected'
            u.profile.save()
            u.profile.scope_organizations.set([cls.a])
            return u

        cls.r_l2 = scoped('rmf_l2', 'tech_l2')
        cls.r_admin = scoped('rmf_admin', 'org_admin')
        cls.r_mgr = scoped('rmf_mgr', 'service_manager')
        cls.r_sales = scoped('rmf_sales', 'sales_rep')
        Membership.objects.create(user=cls.r_sales, organization=cls.a, role='readonly',
                                  role_template=builtin('customer_user'))
        cls.draft_b = Document.objects.create(organization=cls.b, title='qzx bravo pending draft',
                                              is_published=False, is_draft=True, body='x')
        cls.tpl_b = Document.objects.create(organization=cls.b, title='qzx bravo template', is_template=True,
                                            body='qzxbravotemplatebody')


class NoCustomerTechnicianTests(_Fixes):
    """117.45: no customer in reach is not Global View."""

    def test_is_cross_tenant_user_rules(self):
        from django.test import RequestFactory
        from core.tenancy import is_cross_tenant_user
        req = RequestFactory().get('/')
        for user, expected in ((self.su, True), (self.l2, True), (self.r_l2, False), (self.cust_admin, False)):
            req.user = user
            req.is_staff_user = user.profile.is_staff_user() if hasattr(user, 'profile') else False
            self.assertEqual(is_cross_tenant_user(req), expected, user.username)

    def test_scoped_technician_global_view_lists(self):
        from locations.models import Location
        Location.objects.create(organization=self.b, name='qzx bravo site')
        for name in ('assets:asset_list', 'docs:document_list', 'locations:location_list',
                     'processes:execution_list'):
            with self.subTest(page=name):
                r = self.login(self.r_l2, None).get(reverse(name))
                body = r.content.decode(errors='replace') if r.status_code == 200 else ''
                self.assertNotIn('qzx-bravo-fw', body)
                self.assertNotIn('qzx bravo runbook', body)
                self.assertNotIn('qzx bravo site', body)

    def test_locations_helper_empty_without_customer(self):
        from locations.models import Location
        from locations.views import _org_locations
        Location.objects.create(organization=None, name='qzx shared site')
        self.assertFalse(_org_locations(None).exists())


class ApiReachTests(_Fixes):
    """117.46: REST and GraphQL reach of a scoped technician."""

    def test_reach_ids(self):
        from api.scoping import _user_reach_ids
        reach = set(_user_reach_ids(self.r_l2))
        self.assertIn(self.a.pk, reach)
        self.assertNotIn(self.b.pk, reach)
        self.assertIn(self.b.pk, set(_user_reach_ids(self.l2)))

    def test_organizations_endpoint(self):
        r = self.login(self.r_l2, self.a).get('/api/organizations/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b'Bravo Qzx Co', r.content)

    def test_global_kb_rules_through_api(self):
        from rest_framework.exceptions import PermissionDenied
        from api.views import DocumentViewSet
        view = DocumentViewSet()
        view.request = type('R', (), {'user': self.cust_admin})()
        for action in ('edit', 'publish', 'delete'):
            with self.assertRaises(PermissionDenied):
                view._require_kb_rights(self.kb, action)
        view._require_kb_rights(self.doc_a_public, 'edit')  # customer documents: unchanged
        view.request = type('R', (), {'user': self.su})()
        view._require_kb_rights(self.kb, 'delete')


class DocsAndWidgetReachTests(_Fixes):
    """117.47: documentation and dashboard widgets follow the client scope."""

    def test_document_by_pk_outside_scope(self):
        c = self.login(self.r_l2, self.a)
        self.assertEqual(c.get(reverse('docs:document_versions', args=[self.doc_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('docs:document_versions', args=[self.doc_a_public.pk])).status_code, 200)

    def test_approval_and_review_queues(self):
        c = self.login(self.r_admin, self.a)
        r = c.get(reverse('docs:kb_approval_queue'))
        self.assertNotIn(b'qzx bravo pending draft', r.content)
        r = c.get(reverse('docs:kb_review_queue'), {'scope': 'all'})
        self.assertNotIn(b'qzx bravo runbook', r.content)

    def test_kb_template_outside_scope(self):
        r = self.login(self.r_admin, self.a).get(reverse('docs:global_kb_create'), {'template': self.tpl_b.pk})
        self.assertNotIn(b'qzxbravotemplatebody', r.content)
        self.assertNotIn(b'qzx bravo template', r.content)

    def test_widget_viewer_scope(self):
        from reports.widget_sources import viewer_for
        viewer = viewer_for(self.r_admin, is_staff_user=True)
        self.assertIsNotNone(viewer['org_ids'])
        self.assertIn(self.a.pk, viewer['org_ids'])
        self.assertNotIn(self.b.pk, viewer['org_ids'])
        for held in viewer['perm_orgs'].values():
            self.assertTrue(held is not None and self.b.pk not in held)
        self.assertIsNone(viewer_for(self.msp_admin, is_staff_user=True)['org_ids'])


class BoundaryFixTests(_Fixes):
    """117.48: service desk, routing, CRM, processes, webhooks, service info."""

    def _contract(self, org):
        from psa.models import Contract
        return Contract.objects.create(organization=org, client_org=org, name=f'qzx contract {org.slug}',
                                       contract_type='managed_services', status='active',
                                       start_date=date(2026, 1, 1), billing_frequency='monthly',
                                       recurring_amount=Decimal('10'), next_billing_date=date(2026, 11, 1))

    def test_contracts_outside_scope(self):
        k = self._contract(self.b)
        c = self.login(self.r_admin, None)
        self.assertEqual(c.get(reverse('psa:contract_detail', args=[k.pk])).status_code, 404)
        r = c.get(reverse('psa:contract_list'))
        self.assertNotIn(b'qzx contract r681-bravo', r.content)
        r = self.login(self.r_admin, self.a).get(reverse('psa:contract_edit', args=[k.pk]))
        self.assertEqual(r.status_code, 404)

    def test_customer_picker_scope(self):
        from django.test import RequestFactory
        from psa.views import _customer_orgs
        req = RequestFactory().get('/')
        req.user = self.r_admin
        req.is_staff_user = True
        req.current_organization = self.a
        ids = set(_customer_orgs(req).values_list('pk', flat=True))
        self.assertIn(self.a.pk, ids)
        self.assertNotIn(self.b.pk, ids)

    def test_routing_alert_rules_outside_scope(self):
        from psa.routing.models import AlertPolicyRule
        rule_b = AlertPolicyRule.objects.create(name='qzx bravo rule', organization=self.b, conditions={})
        c = self.login(self.r_mgr, self.a)
        self.assertEqual(c.get(reverse('ticket_routing:alert_rule_edit', args=[rule_b.pk])).status_code, 404)
        self.assertNotIn(b'qzx bravo rule', c.get(reverse('ticket_routing:alerts')).content)
        c.post(reverse('ticket_routing:alert_rule_new'), {'name': 'qzx sneaky', 'organization': self.b.pk})
        self.assertFalse(AlertPolicyRule.objects.filter(name='qzx sneaky').exists())
        c.post(reverse('ticket_routing:alert_rule_edit', args=[rule_b.pk]), {'delete': '1'})
        self.assertTrue(AlertPolicyRule.objects.filter(pk=rule_b.pk).exists())

    def test_routing_maintenance_outside_scope(self):
        from psa.routing.models import AlertMaintenanceWindow
        c = self.login(self.r_mgr, self.a)
        c.post(reverse('ticket_routing:alert_maintenance'), {
            'organization': self.b.pk, 'starts_at': '2026-12-01T10:00', 'ends_at': '2026-12-01T12:00'})
        self.assertFalse(AlertMaintenanceWindow.objects.filter(organization=self.b).exists())

    def test_crm_activity_on_customer_outside_scope(self):
        c = self.login(self.r_sales, self.a)
        self.assertEqual(c.get(reverse('crm:activity_add', args=['org', self.b.pk])).status_code, 404)
        self.assertNotEqual(c.get(reverse('crm:activity_add', args=['org', self.a.pk])).status_code, 404)

    def test_runbook_dashboard_outside_scope(self):
        c = self.login(self.r_l2, self.a)
        self.assertEqual(c.get(reverse('processes:runbook_dashboard_org', args=[self.b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('processes:runbook_dashboard_org', args=[self.a.pk])).status_code, 200)

    def test_service_info_lists_readable_documents_only(self):
        from docs.models import Document
        Document.objects.create(organization=self.a, title='qzx voip internal plan', is_published=True,
                                is_client_visible=False, body='voip')
        Document.objects.create(organization=self.a, title='qzx voip draft plan', is_published=False,
                                is_draft=True, is_client_visible=True, body='voip')
        r = self.login(self.cust_user, self.a).get(
            reverse('accounts:organization_service_info', args=[self.a.pk, 'voip']))
        self.assertNotIn(b'qzx voip internal plan', r.content)
        self.assertNotIn(b'qzx voip draft plan', r.content)
