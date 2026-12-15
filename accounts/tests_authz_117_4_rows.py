"""117.4: record pages give their list's answer; views that returned every
customer's rows to any MSP staff member are limited to the customers the
user's grants (and client scope) reach.

Every test proves another customer's record is refused (or left out of a
list) for a technician whose client scope does not reach it, and that a
legitimate holder still gets in.
"""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.tests_authz_117_49 import _client, _ticket
from accounts.tests_authz_explicit_grants import PW, role, staff
from accounts.tests_roles_access import TEST_MIDDLEWARE
from core.models import Organization

User = get_user_model()


def _global(user):
    """A signed-in client in Global View (no customer selected)."""
    c = _client(user)
    s = c.session
    s.pop('current_organization_id', None)
    s['global_view_mode'] = True
    s.save()
    return c


class _Orgs(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='F1 Alpha Co', slug='f1-alpha')
        cls.b = Organization.objects.create(name='F1 Bravo Co', slug='f1-bravo')
        cls.root = User.objects.create_superuser('f1_root', 'f1root@example.com', PW)

    def _scoped(self, username, rt):
        """A technician whose global role holds `rt` at customer A only."""
        u = staff(username, global_role=rt, client_scope='selected')
        u.profile.scope_organizations.set([self.a])
        return u


# --------------------------------------------------------------------------- monitoring

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MonitoringRecordPageTests(_Orgs):
    KEYS = ('monitoring_view', 'monitoring_create', 'monitoring_edit', 'monitoring_delete', 'assets_view')

    def setUp(self):
        from assets.models import Asset
        from monitoring.models import Rack, RackDevice, Subnet
        self.rt = role('F1 monitoring', *self.KEYS)
        self.scoped = self._scoped('f1_mon_scoped', self.rt)
        self.everyone = staff('f1_mon_all', global_role=self.rt)
        self.rack_a = Rack.objects.create(organization=self.a, name='f1-rack-a', units=12)
        self.rack_b = Rack.objects.create(organization=self.b, name='f1-rack-b', units=12)
        self.dev_a = RackDevice.objects.create(rack=self.rack_a, name='f1-dev-a', start_unit=1)
        self.dev_b = RackDevice.objects.create(rack=self.rack_b, name='f1-dev-b', start_unit=1)
        self.subnet_b = Subnet.objects.create(organization=self.b, name='f1-net-b', network='10.9.9.0/24')
        self.asset_a = Asset.objects.create(organization=self.a, name='f1-asset-a', asset_type='server')
        self.asset_b = Asset.objects.create(organization=self.b, name='f1-asset-b', asset_type='server')

    def test_scoped_technician_detail_pages_refuse_other_customer(self):
        for c in (_global(self.scoped), _client(self.scoped, self.a)):
            self.assertEqual(c.get(reverse('monitoring:rack_detail', args=[self.rack_b.pk])).status_code, 404)
            self.assertEqual(c.get(reverse('monitoring:subnet_detail', args=[self.subnet_b.pk])).status_code, 404)
            self.assertEqual(c.get(reverse('monitoring:api_rack_devices_list', args=[self.rack_b.pk])).status_code,
                             404)
            self.assertEqual(c.get(reverse('monitoring:api_rack_connections_list',
                                           args=[self.rack_b.pk])).status_code, 404)
            r = c.get(reverse('monitoring:rack_list'))
            self.assertNotContains(r, 'f1-rack-b')

    def test_scoped_technician_opens_own_customer_rack(self):
        c = _client(self.scoped, self.a)
        self.assertEqual(c.get(reverse('monitoring:rack_detail', args=[self.rack_a.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('monitoring:api_rack_devices_list', args=[self.rack_a.pk])).status_code, 200)

    def test_global_view_detail_matches_global_list(self):
        # Every-customer reach: global view lists and opens both customers'
        # racks (rack_detail used to raise on org.pk with no customer).
        c = _global(self.everyone)
        r = c.get(reverse('monitoring:rack_list'))
        self.assertContains(r, 'f1-rack-a')
        self.assertContains(r, 'f1-rack-b')
        self.assertEqual(c.get(reverse('monitoring:rack_detail', args=[self.rack_b.pk])).status_code, 200)
        self.assertEqual(_global(self.root).get(
            reverse('monitoring:rack_detail', args=[self.rack_b.pk])).status_code, 200)

    def test_global_view_cannot_place_another_customers_asset(self):
        c = _global(self.everyone)
        r = c.patch(reverse('monitoring:api_rack_device_detail', args=[self.dev_a.pk]),
                    json.dumps({'asset_id': self.asset_b.pk}), content_type='application/json')
        self.assertEqual(r.status_code, 404, r.content[:300])
        self.dev_a.refresh_from_db()
        self.assertIsNone(self.dev_a.asset_id)
        r = c.patch(reverse('monitoring:api_rack_device_detail', args=[self.dev_a.pk]),
                    json.dumps({'asset_id': self.asset_a.pk}), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.dev_a.refresh_from_db()
        self.assertEqual(self.dev_a.asset_id, self.asset_a.pk)

    def test_global_view_create_device_refuses_other_customer_asset(self):
        from monitoring.models import RackDevice
        c = _global(self.everyone)
        r = c.post(reverse('monitoring:api_create_rack_device', args=[self.rack_a.pk]),
                   json.dumps({'asset_id': self.asset_b.pk, 'start_unit': 5, 'units': 1}),
                   content_type='application/json')
        self.assertEqual(r.status_code, 404, r.content[:300])
        self.assertFalse(RackDevice.objects.filter(rack=self.rack_a, asset=self.asset_b).exists())

    def test_device_ports_need_the_asset(self):
        from monitoring.models import RackDevice
        RackDevice.objects.filter(pk=self.dev_a.pk).update(asset=self.asset_a)
        no_assets = role('F1 monitoring only', 'monitoring_view')
        u = staff('f1_mon_noassets', global_role=no_assets)
        r = _client(u, self.a).get(reverse('monitoring:api_rack_device_ports', args=[self.dev_a.pk]))
        self.assertEqual(r.status_code, 404)
        r = _client(self.everyone, self.a).get(reverse('monitoring:api_rack_device_ports',
                                                       args=[self.dev_a.pk]))
        self.assertEqual(r.status_code, 200)


# --------------------------------------------------------------------------- PSA change / problem / release

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ItilListScopeTests(_Orgs):
    KEYS = ('tickets_view', 'tickets_edit', 'tickets_create', 'change_view', 'problem_view', 'problem_create',
            'release_view', 'release_manage')

    def setUp(self):
        from psa.tests._base import _enable_psa_for, _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        self.rt = role('F1 itil', *self.KEYS)
        self.scoped = self._scoped('f1_itil_scoped', self.rt)
        self.everyone = staff('f1_itil_all', global_role=self.rt)

    def test_problem_list_and_create(self):
        from psa.models import Problem
        Problem.objects.create(organization=self.a, title='f1-problem-alpha')
        p_b = Problem.objects.create(organization=self.b, title='f1-problem-bravo')
        r = _client(self.scoped, self.a).get(reverse('psa:problem_list'))
        self.assertContains(r, 'f1-problem-alpha')
        self.assertNotContains(r, 'f1-problem-bravo')
        self.assertEqual(_client(self.scoped, self.a).get(
            reverse('psa:problem_detail', args=[p_b.pk])).status_code, 404)
        r = _client(self.everyone, self.a).get(reverse('psa:problem_list'))
        self.assertContains(r, 'f1-problem-bravo')
        # Filing a problem against a customer out of reach is refused.
        _client(self.scoped, self.a).post(reverse('psa:problem_create'),
                                          {'title': 'f1-sneaky', 'organization': str(self.b.pk)})
        self.assertFalse(Problem.objects.filter(title='f1-sneaky').exists())

    def test_release_list(self):
        from datetime import timedelta
        from django.utils import timezone
        from psa.models import ReleaseWindow
        start = timezone.now() + timedelta(days=1)
        ReleaseWindow.objects.create(organization=self.a, title='f1-release-alpha', scheduled_start=start,
                                     scheduled_end=start + timedelta(hours=2))
        ReleaseWindow.objects.create(organization=self.b, title='f1-release-bravo', scheduled_start=start,
                                     scheduled_end=start + timedelta(hours=2))
        r = _client(self.scoped, self.a).get(reverse('psa:release_list'))
        self.assertContains(r, 'f1-release-alpha')
        self.assertNotContains(r, 'f1-release-bravo')
        self.assertContains(_client(self.everyone, self.a).get(reverse('psa:release_list')), 'f1-release-bravo')

    def test_change_request_list(self):
        from psa.models import ChangeRequest
        from psa.tests.test_procurement_itil import _make_change_ticket
        _make_change_ticket(self.a, subject='f1-change-alpha')
        _make_change_ticket(self.b, subject='f1-change-bravo')
        self.assertEqual(ChangeRequest.objects.count(), 2)
        r = _client(self.scoped, self.a).get(reverse('psa:change_request_list'))
        self.assertContains(r, 'f1-change-alpha')
        self.assertNotContains(r, 'f1-change-bravo')
        self.assertContains(_client(self.everyone, self.a).get(reverse('psa:change_request_list')),
                            'f1-change-bravo')


# --------------------------------------------------------------------------- PSA canned replies, pickers, catalog

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PsaPickerScopeTests(_Orgs):
    def setUp(self):
        from psa.tests._base import _enable_psa_for, _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        # docs_create: a write permission, so @require_write passes and the record check decides.
        self.rt = role('F1 desk', 'tickets_view', 'tickets_edit', 'tickets_create', 'assets_view', 'docs_create')
        self.scoped = self._scoped('f1_desk_scoped', self.rt)
        self.everyone = staff('f1_desk_all', global_role=self.rt)

    def test_canned_replies(self):
        from psa.models import CannedReply
        CannedReply.objects.create(name='f1-reply-global', body='x')
        CannedReply.objects.create(name='f1-reply-alpha', body='x', organization=self.a)
        r_b = CannedReply.objects.create(name='f1-reply-bravo', body='x', organization=self.b)
        r = _client(self.scoped, self.a).get(reverse('psa:canned_reply_list'))
        self.assertContains(r, 'f1-reply-global')
        self.assertContains(r, 'f1-reply-alpha')
        self.assertNotContains(r, 'f1-reply-bravo')
        self.assertEqual(_client(self.scoped, self.a).get(
            reverse('psa:canned_reply_edit', args=[r_b.pk])).status_code, 404)
        self.assertContains(_client(self.everyone, self.a).get(reverse('psa:canned_reply_list')),
                            'f1-reply-bravo')

    def test_new_ticket_asset_picker(self):
        from assets.models import Asset
        Asset.objects.create(organization=self.b, name='f1-picker-bravo', asset_type='server')
        r = _client(self.scoped, self.a).get(reverse('psa:ticket_client_assets'), {'client': self.b.pk})
        self.assertEqual(r.status_code, 404)
        r = _client(self.everyone, self.a).get(reverse('psa:ticket_client_assets'), {'client': self.b.pk})
        self.assertContains(r, 'f1-picker-bravo')

    def test_new_ticket_customer_choices(self):
        from psa.feature_flags import clients_eligible_for_native_psa
        self.assertEqual(set(clients_eligible_for_native_psa(self.scoped)), {self.a})
        self.assertTrue({self.a, self.b} <= set(clients_eligible_for_native_psa(self.everyone)))

    def test_ticket_list_client_filter(self):
        from django.test import RequestFactory
        from psa.views import _ticket_list_clients
        req = RequestFactory().get('/')
        req.user, req.is_staff_user = self.scoped, True
        self.assertEqual(set(_ticket_list_clients(req)), {self.a})
        req.user = self.everyone
        self.assertTrue({self.a, self.b} <= set(_ticket_list_clients(req)))

    def test_catalog_customer_copies(self):
        from psa.models import ServiceCatalogItem
        ServiceCatalogItem.objects.create(name='f1-cat-global', slug='f1-cat-global')
        copy_b = ServiceCatalogItem.objects.create(name='f1-cat-bravo', slug='f1-cat-bravo', organization=self.b)
        r = _client(self.scoped, self.a).get(reverse('psa:service_catalog'))
        self.assertContains(r, 'f1-cat-global')
        self.assertNotContains(r, 'f1-cat-bravo')
        self.assertEqual(_client(self.scoped, self.a).get(
            reverse('psa:service_catalog_edit', args=[copy_b.pk])).status_code, 404)
        self.assertContains(_client(self.everyone, self.a).get(reverse('psa:service_catalog')), 'f1-cat-bravo')


# --------------------------------------------------------------------------- MSP-wide reports

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReportClientScopeTests(_Orgs):
    def setUp(self):
        from psa.tests._base import _enable_psa_for, _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        self.rt = role('F1 reports', 'tickets_view', 'reports_view_sla', 'reports_view_financial',
                       'reports_view_capacity', 'reports_view_dashboards')
        self.scoped = self._scoped('f1_rep_scoped', self.rt)
        self.everyone = staff('f1_rep_all', global_role=self.rt)
        self.t_a = _ticket(self.a, 'f1-rep-alpha-ticket')
        self.t_b = _ticket(self.b, 'f1-rep-bravo-ticket')

    def test_psa_report_rows_follow_client_scope(self):
        url = reverse('reports:psa_report_run', args=['psa_open_tickets_by_client'])
        r = _client(self.scoped, self.a).get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'F1 Alpha Co')
        self.assertNotContains(r, 'F1 Bravo Co')
        # Picking a customer outside the scope is refused.
        r = _client(self.scoped, self.a).get(url, {'client': self.b.pk})
        self.assertEqual(r.status_code, 302)
        self.assertContains(_client(self.everyone, self.a).get(url), 'F1 Bravo Co')

    def test_report_scope_ids(self):
        from django.test import RequestFactory
        from reports.access import report_scope_ids, scope_report_qs
        from psa.models import Ticket
        req = RequestFactory().get('/')
        req.user, req.is_staff_user = self.scoped, True
        self.assertEqual(report_scope_ids(req), {self.a.pk})
        self.assertEqual(set(scope_report_qs(req, Ticket.objects.all(), 'organization')), {self.t_a})
        req.user = self.everyone
        self.assertIsNone(report_scope_ids(req))
        req.user, req.is_staff_user = self.root, False
        self.assertIsNone(report_scope_ids(req))

    def test_sla_forecast_rows_follow_client_scope(self):
        r = _client(self.scoped, self.a).get(reverse('reports:sla_forecast_report'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'F1 Bravo Co')


# --------------------------------------------------------------------------- device workspace

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DeviceWorkspaceScopeTests(_Orgs):
    def test_scoped_technician_cannot_open_other_customer_asset(self):
        from assets.models import Asset
        rt = role('F1 ws', 'assets_view', 'tickets_view')
        scoped = self._scoped('f1_ws_scoped', rt)
        asset_a = Asset.objects.create(organization=self.a, name='f1-ws-a', asset_type='server')
        asset_b = Asset.objects.create(organization=self.b, name='f1-ws-b', asset_type='server')
        everyone = staff('f1_ws_all', global_role=rt)
        for c in (_global(scoped), _client(scoped, self.a)):
            self.assertEqual(c.get(reverse('assets:device_workspace', args=[asset_b.pk])).status_code, 404)
        self.assertEqual(_client(scoped, self.a).get(
            reverse('assets:device_workspace', args=[asset_a.pk])).status_code, 200)
        self.assertEqual(_global(everyone).get(
            reverse('assets:device_workspace', args=[asset_b.pk])).status_code, 200)
