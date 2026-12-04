"""With no customer selected, a technician limited to some customers sees and decides only those
customers' approvals (list, decide, history, My Work queue, notification count)."""
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings

from accounts.models import Membership, Role
from core.models import Organization
from psa.models import PSAApproval
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed
from psa.visibility import scope_staff_approvals


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ApprovalScopeTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.alpha = Organization.objects.create(name='Appr Alpha', slug='appr-alpha')
        cls.bravo = Organization.objects.create(name='Appr Bravo', slug='appr-bravo')
        cls.charlie = Organization.objects.create(name='Appr Charlie', slug='appr-charlie')
        for org in (cls.alpha, cls.bravo, cls.charlie):
            _enable_psa_for(org)
        cls.tech = _make_msp_tech(User.objects.create_user('appr_scope', 'as@msp.test', 'pw-appr-123'))
        cls.tech.profile.client_scope = 'selected'
        cls.tech.profile.save()
        cls.tech.profile.scope_organizations.set([cls.alpha, cls.charlie])
        # Write access comes from a membership at an in-scope customer.
        Membership.objects.create(user=cls.tech, organization=cls.alpha, role=Role.EDITOR, is_active=True)
        cls.all_tech = _make_msp_tech(User.objects.create_user('appr_all', 'aa@msp.test', 'pw-appr-123'))
        cls.su = User.objects.create_superuser('appr_su', 'asu@msp.test', 'pw-appr-123')
        mk = dict(kind='expense', object_type='psa.Expense', object_id=1)
        cls.a_alpha = PSAApproval.objects.create(organization=cls.alpha, object_repr='Alpha hotel', **mk)
        cls.a_bravo = PSAApproval.objects.create(organization=cls.bravo, object_repr='Bravo hotel', **mk)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()
        return c

    def _no_org(self):
        return mock.patch('psa.views.get_request_organization', return_value=None)

    def test_helper(self):
        qs = PSAApproval.objects.all()
        self.assertEqual(set(scope_staff_approvals(qs, self.tech)), {self.a_alpha})
        self.assertEqual(set(scope_staff_approvals(qs, self.all_tech)), {self.a_alpha, self.a_bravo})
        self.assertEqual(set(scope_staff_approvals(qs, self.su)), {self.a_alpha, self.a_bravo})

    def test_list_shows_only_customers_in_scope(self):
        with self._no_org():
            r = self._client(self.tech).get('/psa/approvals/')
        self.assertContains(r, 'Alpha hotel')
        self.assertNotContains(r, 'Bravo hotel')
        with self._no_org():
            r = self._client(self.su).get('/psa/approvals/')
        self.assertContains(r, 'Bravo hotel')

    def test_cannot_decide_or_view_history_outside_scope(self):
        c = self._client(self.tech)
        with self._no_org():
            r = c.post(f'/psa/approvals/{self.a_bravo.pk}/decide/', {'decision': 'approve'})
            self.assertEqual(r.status_code, 404)
            self.assertEqual(c.get(f'/psa/approvals/{self.a_bravo.pk}/history/').status_code, 404)
        self.a_bravo.refresh_from_db()
        self.assertEqual(self.a_bravo.status, 'pending')
        with self._no_org():
            c.post(f'/psa/approvals/{self.a_alpha.pk}/decide/', {'decision': 'approve'})
        self.a_alpha.refresh_from_db()
        self.assertEqual(self.a_alpha.status, 'approved')

    def test_my_work_queue_counts_only_scope(self):
        from psa.views import _my_work_approvals
        req = RequestFactory().get('/psa/my-work/')
        req.user = self.tech
        req.is_staff_user = True
        req.session = {}
        with self._no_org():
            queues = _my_work_approvals(req)
        psa_q = [q for q in queues if q['key'] == 'psa'][0]
        self.assertEqual(psa_q['count'], 1)

    def test_notification_count_only_scope(self):
        from core.notifications import _psa_approvals
        ctx = {'psa_enabled': True, 'is_staff_user': True}
        with mock.patch('core.notifications._org', return_value=None):
            self.assertEqual(_psa_approvals(self.tech, ctx), 1)
            self.assertEqual(_psa_approvals(self.su, ctx), 2)
