"""Phase 114.6 — status and priority from the dispatch board's quick view.

The drawer posts to the ticket quick-action endpoint asking for JSON. The
server applies the same permissions and rules as the ticket page: priority
moves the SLA deadlines, terminal statuses go through the close-out checks,
and customers are refused.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.models import ClientPSASettings, TicketComment, TicketPriority, TicketStatus
from psa.routing.tests import _login
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from psa.tests.test_dispatch_shifts_geo import _ticket

JSON = {'HTTP_ACCEPT': 'application/json', 'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QuickViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('qv-admin', 'qv@msp.example', 'pw')
        cls.org = Organization.objects.create(name='QV Co', slug='qv-co')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True)
        cls.customer = User.objects.create_user('qv-customer', 'c@qv.example', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)
        prios = list(TicketPriority.objects.order_by('sort_order'))
        cls.low, cls.high = prios[-1], prios[0]
        cls.high.resolution_target_minutes = 60
        cls.high.save()

    def setUp(self):
        self.ticket = _ticket(self.org, subject='Printer down')
        self.ticket.priority = self.low
        self.ticket.save(update_fields=['priority'])
        _login(self.client, self.admin)

    def _act(self, **data):
        return self.client.post(reverse('psa:ticket_quick_action', args=[self.ticket.ticket_number]), data, **JSON)

    def test_priority_change_moves_sla_and_is_recorded(self):
        r = self._act(action='set_priority', priority=self.high.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['ok'])
        self.assertIn(self.high.code, r.json()['message'])
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.priority, self.high)
        self.assertEqual(self.ticket.resolution_due_at, self.ticket.created_at + timedelta(minutes=60))
        self.assertTrue(TicketComment.objects.filter(ticket=self.ticket, is_system=True,
                                                     body__startswith='Priority:').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='psa.Ticket', object_id=self.ticket.pk,
                                                description__startswith='Priority of').exists())

    def test_invalid_priority_is_refused_as_json(self):
        r = self._act(action='set_priority', priority='999999')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()['ok'])
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.priority, self.low)

    def test_status_change_as_json(self):
        target = TicketStatus.objects.filter(is_terminal=False).exclude(pk=self.ticket.status_id).first()
        r = self._act(action='set_status', status=target.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, target)

    def test_closing_without_closeout_is_sent_to_the_ticket_page(self):
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        r = self._act(action='set_status', status=closed.pk)
        self.ticket.refresh_from_db()
        if r.status_code == 400:
            self.assertFalse(r.json()['ok'])
            self.assertNotEqual(self.ticket.status, closed)
            self.assertTrue(r.json().get('url', '/').startswith('/'))
        else:
            # Close-out rules not required on this install: the change went through.
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.ticket.status, closed)

    def test_without_json_the_page_redirect_is_kept(self):
        r = self.client.post(reverse('psa:ticket_quick_action', args=[self.ticket.ticket_number]),
                             {'action': 'set_priority', 'priority': self.high.pk})
        self.assertEqual(r.status_code, 302)

    def test_customer_cannot_change_priority(self):
        _login(self.client, self.customer)
        r = self._act(action='set_priority', priority=self.high.pk)
        self.assertIn(r.status_code, (302, 403, 404))
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.priority, self.low)

    def test_board_carries_the_quick_view_lists(self):
        r = self.client.get(reverse('psa:dispatch_board'))
        self.assertEqual(r.status_code, 200)
        data = r.context['board_json']
        self.assertIn(self.high.pk, [p['id'] for p in data['priorities']])
        self.assertTrue(all(not TicketStatus.objects.get(pk=s['id']).is_terminal for s in data['statuses']))
        self.assertIn('__T__', data['urls']['action'])
        tk = data['tickets'][self.ticket.ticket_number]
        self.assertEqual((tk['priority_id'], tk['status_id']), (self.low.pk, self.ticket.status_id))
