"""117.176: portal accounts get the customer side of the mobile API only."""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import get_resolver

from accounts.models import Membership, Role
from api_mobile.authentication import PORTAL_USER_ENDPOINTS
from api_mobile.models import MobileAuthToken
from assets.models import Asset
from core.models import Organization, SystemSetting
from processes.models import Process
from psa.models import ClientPSASettings, Project, Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed

BASE = '/api/mobile/v1/'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobilePortalUserTests(TestCase):
    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.birch = Organization.objects.create(name='Birch', slug='birch-m')
        self.cedar = Organization.objects.create(name='Cedar', slug='cedar-m')
        ClientPSASettings.objects.update_or_create(organization=self.birch, defaults={'portal_enabled': True})
        self.tech = _make_msp_tech(User.objects.create_user('mp-tech', 't@x.test', 'pw'))
        self.pat = User.objects.create_user('mp-pat', 'pat@x.test', 'pw')
        self.ed = User.objects.create_user('mp-ed', 'ed@x.test', 'pw')
        for user, org, role in ((self.tech, self.birch, Role.OWNER), (self.pat, self.birch, Role.READONLY),
                                (self.ed, self.cedar, Role.READONLY)):
            Membership.objects.create(user=user, organization=org, role=role, is_active=True)
        self.runbook = self._process(self.birch, 'Birch runbook')
        self.asset = Asset.objects.create(organization=self.birch, name='FW', asset_type='firewall', notes='internal')
        self.project = Project.objects.create(organization=self.birch, name='Move', description='internal')
        self.ticket = Ticket.objects.create(
            organization=self.birch, subject='Help', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first(), visibility='client', client_can_view=True,
            created_by=self.pat, assigned_to=self.tech)

    def _process(self, org, title):
        return Process.objects.create(organization=org, title=title, slug=title.lower().replace(' ', '-'),
                                      is_published=True, created_by=self.tech)

    def call(self, user, path, method='get', data=None):
        raw, _row = MobileAuthToken.issue(user, device_label='t')
        return getattr(self.client, method)(BASE + path, data, content_type='application/json',
                                            HTTP_AUTHORIZATION=f'Token {raw}')

    def test_portal_user_is_kept_from_staff_records(self):
        for path in (f'workflows/{self.runbook.pk}/', 'workflows/', f'assets/{self.asset.pk}/', 'assets/',
                     f'projects/{self.project.pk}/', 'projects/', f'organizations/{self.birch.pk}/',
                     f'tickets/{self.ticket.pk}/time/', 'users/assignable/'):
            with self.subTest(path):
                self.assertEqual(self.call(self.pat, path).status_code, 403)
        for path in (f'workflows/{self.runbook.pk}/', f'assets/{self.asset.pk}/', f'projects/{self.project.pk}/'):
            with self.subTest(tech=path):
                self.assertEqual(self.call(self.tech, path).status_code, 200)

    def test_portal_user_keeps_tickets_and_session(self):
        for path in ('auth/me/', 'tickets/', f'tickets/{self.ticket.pk}/', 'kb/', 'organizations/', 'dashboard/'):
            with self.subTest(path):
                self.assertEqual(self.call(self.pat, path).status_code, 200)
        self.assertEqual(self.call(self.pat, 'dashboard/').json()['recent_assets'], [])
        self.assertEqual(len(self.call(self.tech, 'dashboard/').json()['recent_assets']), 1)

    def test_listed_endpoints_exist(self):
        import api_mobile.urls
        self.assertTrue(get_resolver())
        self.assertLessEqual(PORTAL_USER_ENDPOINTS, {p.name for p in api_mobile.urls.urlpatterns})

    def test_only_staff_remove_the_technician(self):
        path = f'tickets/{self.ticket.pk}/'
        self.assertEqual(self.call(self.pat, path, 'patch', {'assigned_to_id': None}).status_code, 403)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.tech)
        self.assertEqual(self.call(self.tech, path, 'patch', {'assigned_to_id': None}).status_code, 200)

    def test_runbooks_need_docs_view(self):
        from accounts.models import RoleTemplate
        cedar_runbook = self._process(self.cedar, 'Cedar runbook')
        world = self._process(self.birch, 'World runbook')
        Process.objects.filter(pk=world.pk).update(is_global=True)
        self.assertEqual(self.call(self.ed, f'workflows/{cedar_runbook.pk}/').status_code, 200)
        role = RoleTemplate.objects.create(name='No docs', organization=self.cedar, docs_view=False)
        Membership.objects.filter(user=self.ed).update(role_template=role)
        for pk in (cedar_runbook.pk, world.pk):
            self.assertEqual(self.call(self.ed, f'workflows/{pk}/').status_code, 404)
            self.assertEqual(self.call(self.ed, f'workflows/{pk}/start/', 'post', {}).status_code, 404)
        self.assertEqual(self.call(self.ed, 'workflows/').json()['count'], 0)
