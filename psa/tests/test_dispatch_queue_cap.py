"""Phase 114.4 — the dispatch queue counts every open ticket in scope, shows the
first QUEUE_LIMIT of a tab in its sort order and says when it holds back the
rest, instead of quietly dropping the oldest tickets."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa import dispatch_board as db
from psa.models import Ticket
from psa.routing.tests import _login, _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from psa.tests.test_dispatch_shifts_geo import _ticket


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QueueCapTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('cap-admin', 'cap@msp.example', 'pw')
        cls.tech = _tech('cap-tech')
        cls.org = Organization.objects.create(name='Cap Co', slug='cap-co')
        now = timezone.now()
        cls.tickets = []
        for i in range(6):
            t = _ticket(cls.org, subject=f'Cap ticket {i}')
            # The oldest ticket is the most overdue: it must not be the one left out.
            Ticket.objects.filter(pk=t.pk).update(created_at=now - timedelta(days=30 - i),
                                                  resolution_due_at=now - timedelta(days=10 - i))
            cls.tickets.append(t)

    def setUp(self):
        _login(self.client, self.admin)

    def _board(self, **params):
        r = self.client.get(reverse('psa:dispatch_board'), {'view': 'week', **params})
        self.assertEqual(r.status_code, 200)
        return r

    def _tab(self, r, key):
        return next(t for t in r.context['queue_tabs'] if t['key'] == key)

    def test_counts_cover_tickets_past_the_display_limit(self):
        with mock.patch.object(db, 'QUEUE_LIMIT', 2):
            r = self._board(queue='overdue', queue_sort='due')
        tab = self._tab(r, 'overdue')
        self.assertEqual((tab['count'], tab['shown']), (6, 2))
        self.assertEqual(r.context['summary']['overdue'], 6)
        self.assertEqual(r.context['summary']['unassigned'], 6)
        # Due-date order: the two most overdue are the ones shown.
        shown = [t.pk for t in r.context['queue_tickets'] if 'overdue' in t.queue_tabs.split()]
        self.assertEqual(shown, [self.tickets[0].pk, self.tickets[1].pk])
        self.assertContains(r, 'Showing the first 2 of 6 in this sort order.')

    def test_no_note_when_everything_fits(self):
        r = self._board(queue='overdue')
        tab = self._tab(r, 'overdue')
        self.assertEqual((tab['count'], tab['shown']), (6, 6))
        self.assertNotContains(r, 'in this sort order')
        self.assertFalse(r.context['open_scan_capped'])

    def test_scan_limit_is_stated(self):
        with mock.patch.object(db, 'OPEN_SCAN_LIMIT', 4):
            r = self._board()
        self.assertTrue(r.context['open_scan_capped'])
        self.assertEqual(self._tab(r, 'unassigned')['count'], 4)
        self.assertContains(r, 'More than 4 open tickets match')

    def test_priority_order_matches_the_ticket_sort_key(self):
        from psa.views import _dispatch_priority_key
        r = self._board(queue='unassigned', queue_sort='priority')
        shown = [t for t in r.context['queue_tickets'] if 'unassigned' in t.queue_tabs.split()]
        self.assertEqual([t.pk for t in shown], [t.pk for t in sorted(shown, key=_dispatch_priority_key)])
