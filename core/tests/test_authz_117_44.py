"""
117.44: the remaining places that treated the Django admin-site flag
(`is_staff`) as MSP staff or as a write grant follow User Type Staff and
explicit grants: write-permission emulation (quick actions, the ticket
workspace, the client workspace, documentation and vault buttons), readiness,
the global KB, resourcing, the platform integration pages (accounting,
distributors, warranty lookups), scheduled-task actions, reports, field ops,
assignment pools and the remaining staff classifications.

Each class checks that an account holding only the Django admin-site flag
gets no staff capability, and that a User Type Staff technician holding the
right grant keeps it.
"""
from datetime import date

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from accounts.testing import technician_role
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _role(name, *keys):
    role = RoleTemplate(name=name, organization=None, audience='internal')
    for f in RoleTemplate.permission_field_names():
        setattr(role, f, f in keys)
    role.save()
    return role


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()


def _request(user, org=None):
    req = RequestFactory().get('/')
    req.user = user
    req.session = {'current_organization_id': org.pk} if org is not None else {}
    req.current_organization = org
    req.is_staff_user = bool(getattr(getattr(user, 'profile', None), 'is_staff_user', lambda: False)())
    return req


class _Fixture(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Flag 44 Co', slug='flag-44-co')
        # Django admin-site flag only, with a read-only membership (enough to
        # open the customer's pages, never a write grant).
        cls.flag_only = User.objects.create_user('flag44-only', password='pw', is_staff=True)
        Membership.objects.create(user=cls.flag_only, organization=cls.org, role=Role.READONLY, is_active=True)
        # User Type Staff with the ordinary technician role.
        cls.tech = _make_msp_tech(User.objects.create_user('flag44-tech', password='pw'),
                                  global_role=technician_role())


class WriteEmulationTests(_Fixture):
    """Quick actions / dashboard widgets, the ticket workspace and the client
    workspace emulate require_write / require_admin."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin_tech = _make_msp_tech(
            User.objects.create_user('flag44-admin', password='pw'),
            global_role=_role('117.44 org admin', 'org_manage_settings', 'docs_view'))

    def test_flag_only_has_no_write_or_admin(self):
        from accounts.client_workspace import passes_require_write as cw_write
        from core import dashboard_widgets as dw
        from core.decorators import passes_require_admin, passes_require_write
        from psa.ticket_workspace import _write_ok
        for check in (passes_require_write, passes_require_admin, dw.write_ok, dw.admin_ok,
                      _write_ok, cw_write):
            with self.subTest(check=check.__qualname__):
                self.assertFalse(check(_request(self.flag_only, self.org)))

    def test_technician_with_grants_keeps_them(self):
        from accounts.client_workspace import passes_require_write as cw_write
        from core import dashboard_widgets as dw
        from core.decorators import passes_require_admin
        from psa.ticket_workspace import _write_ok
        for check in (dw.write_ok, _write_ok, cw_write):
            with self.subTest(check=check.__qualname__):
                self.assertTrue(check(_request(self.tech, self.org)))
        self.assertTrue(passes_require_admin(_request(self.admin_tech, self.org)))
        self.assertTrue(dw.admin_ok(_request(self.admin_tech, self.org)))
        # The technician role carries no admin permission.
        self.assertFalse(passes_require_admin(_request(self.tech, self.org)))

    def test_dashboard_preset_has_no_flag_shortcut(self):
        from core.dashboard_widgets import PRESET_CUSTOMER, preset_for_user
        self.assertEqual(preset_for_user(self.flag_only), PRESET_CUSTOMER)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DocumentationWriteButtonTests(_Fixture):

    def test_list_write_buttons(self):
        _login(self.client, self.flag_only, self.org)
        resp = self.client.get(reverse('docs:document_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['has_write_permission'])
        _login(self.client, self.tech, self.org)
        resp = self.client.get(reverse('docs:document_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['has_write_permission'])

    def test_eligible_owners(self):
        from docs.permissions import eligible_owners
        owners = set(eligible_owners(None).values_list('username', flat=True))
        self.assertIn('flag44-tech', owners)
        self.assertNotIn('flag44-only', owners)


class ReadinessReachTests(_Fixture):

    def test_staff_classification(self):
        from readiness.permissions import LinkPerms, is_msp_staff
        self.assertFalse(is_msp_staff(self.flag_only))
        self.assertTrue(is_msp_staff(self.tech))
        self.assertFalse(LinkPerms(self.flag_only)._staff)
        self.assertTrue(LinkPerms(self.tech)._staff)


class GlobalKbTests(_Fixture):

    def test_global_kb_permission(self):
        from psa.views import _check_kb_perm
        self.assertFalse(_check_kb_perm(self.flag_only, 'kb_edit_articles'))
        self.assertTrue(_check_kb_perm(self.tech, 'kb_edit_articles'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ResourcingTests(_Fixture):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other = _make_msp_tech(User.objects.create_user('flag44-other', password='pw'),
                                   global_role=technician_role())
        from resourcing.models import LeaveRequest
        cls.leave = LeaveRequest.objects.create(user=cls.other, start_date=date(2027, 1, 4),
                                                end_date=date(2027, 1, 5))

    def test_view_as_another_technician(self):
        url = reverse('resourcing:my_resourcing') + f'?user={self.other.pk}'
        _login(self.client, self.flag_only)
        resp = self.client.get(url)
        self.assertEqual(resp.context['target'], self.flag_only)
        self.assertFalse(resp.context['viewing_as_admin'])
        self.assertFalse(resp.context['can_view_roster'])
        _login(self.client, self.tech)
        resp = self.client.get(url)
        self.assertEqual(resp.context['target'], self.other)
        self.assertTrue(resp.context['viewing_as_admin'])
        self.assertTrue(resp.context['can_view_roster'])

    def test_cancel_another_technicians_leave(self):
        url = reverse('resourcing:leave_request_cancel', args=[self.leave.pk])
        _login(self.client, self.flag_only)
        self.assertEqual(self.client.post(url).status_code, 403)
        _login(self.client, self.tech)  # technician role holds resourcing_approve_leave
        self.assertNotEqual(self.client.post(url).status_code, 403)

    def test_roster_lists_msp_staff_only(self):
        _login(self.client, self.tech)
        resp = self.client.get(reverse('resourcing:tech_roster'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('flag44-other', body)
        self.assertNotIn('flag44-only', body)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlatformIntegrationPageTests(_Fixture):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.integrator = _make_msp_tech(
            User.objects.create_user('flag44-int', password='pw'),
            global_role=_role('117.44 integrations', 'integrations_configure', 'integrations_view'))

    def test_platform_admin_rule(self):
        from integrations.ownership import can_manage_platform
        self.assertFalse(can_manage_platform(self.flag_only))
        self.assertFalse(can_manage_platform(self.tech))
        self.assertTrue(can_manage_platform(self.integrator))

    def test_accounting_distributor_warranty_pages(self):
        for name in ('integrations:accounting_list', 'integrations:distributor_list',
                     'integrations:warranty_list'):
            with self.subTest(page=name):
                _login(self.client, self.flag_only)
                self.assertNotEqual(self.client.get(reverse(name)).status_code, 200)
                _login(self.client, self.integrator)
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TaskPageTests(_Fixture):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from scheduling.models import ScheduledTask
        cls.task = ScheduledTask.objects.create(organization=cls.org, title='Rotate keys')
        cls.admin_tech = _make_msp_tech(
            User.objects.create_user('flag44-sched', password='pw'),
            global_role=_role('117.44 scheduler', 'org_manage_settings', 'docs_view'))

    def test_task_action_buttons(self):
        url = reverse('scheduling:task_detail', args=[self.task.pk])
        _login(self.client, self.flag_only, self.org)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['can_manage_task'])
        _login(self.client, self.admin_tech, self.org)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['can_manage_task'])


class ReportsTests(_Fixture):

    def test_global_templates_and_wallboards(self):
        from reports.views import _global_templates_ok, _global_wallboards_ok
        self.assertFalse(_global_templates_ok(self.flag_only))
        self.assertFalse(_global_wallboards_ok(self.flag_only))
        self.assertTrue(_global_templates_ok(self.tech))
        self.assertTrue(_global_wallboards_ok(self.tech))

    def test_saved_query_of_someone_else(self):
        from reports.models import SavedQuery
        q = SavedQuery.objects.create(owner=self.tech, organization=self.org, name='Mine',
                                      target_model=SavedQuery._meta.get_field('target_model').choices[0][0])
        self.assertFalse(q.visible_to(self.flag_only))


class FieldOpsTests(_Fixture):

    def test_payroll_and_settings(self):
        from field_ops.views import _admin_org_ids, _payroll_ok
        self.assertFalse(_payroll_ok(self.flag_only))
        self.assertTrue(_payroll_ok(self.tech))
        self.assertEqual(_admin_org_ids(self.flag_only), set())
        admin_tech = _make_msp_tech(User.objects.create_user('flag44-fo', password='pw'),
                                    global_role=_role('117.44 fo', 'org_manage_settings'))
        self.assertIsNone(_admin_org_ids(admin_tech))


class AssignmentPoolTests(_Fixture):

    def test_pools_and_staff_activity(self):
        from psa.my_work import staff_author_q
        from psa.workflow_engine import _staff_q
        pool = set(User.objects.filter(_staff_q()).values_list('username', flat=True))
        self.assertIn('flag44-tech', pool)
        self.assertNotIn('flag44-only', pool)
        authors = set(User.objects.filter(staff_author_q('')).values_list('username', flat=True))
        self.assertIn('flag44-tech', authors)
        self.assertNotIn('flag44-only', authors)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaffClassificationTests(_Fixture):

    def test_classifications(self):
        from accounts.session_epoch import _is_customer_user
        from integrations.ownership import can_manage_platform  # noqa: F401
        from service_intelligence.workflows import can_manage_templates
        from vehicles.views import _may_use_fleet
        self.assertTrue(_is_customer_user(self.flag_only))
        self.assertFalse(_is_customer_user(self.tech))
        self.assertFalse(_may_use_fleet(self.flag_only))
        self.assertTrue(_may_use_fleet(self.tech))
        self.assertFalse(can_manage_templates(self.flag_only))

    def test_python_scanner_and_mobile_admin(self):
        _login(self.client, self.flag_only)
        self.assertEqual(self.client.get(reverse('core:python_scanner_dashboard')).status_code, 302)
        self.assertNotEqual(self.client.get(reverse('core:mobile_apps_admin')).status_code, 200)
        # Mobile Apps is superuser-only now; no technician grant covers it.
        _login(self.client, self.tech)
        self.assertNotEqual(self.client.get(reverse('core:mobile_apps_admin')).status_code, 200)
        _login(self.client, User.objects.create_superuser('flag44-su', 'su44@x.test', 'pw'))
        self.assertEqual(self.client.get(reverse('core:mobile_apps_admin')).status_code, 200)

    def test_navigation_gates(self):
        from core.navigation import _msp_staff, _platform_admin
        self.assertFalse(_msp_staff({'user': self.flag_only, 'is_staff_user': False}))
        self.assertTrue(_msp_staff({'user': self.tech, 'is_staff_user': True}))
        self.assertFalse(_platform_admin({'user': self.flag_only}))
