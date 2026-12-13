"""The mobile API follows Settings -> Modules like the web pages (117.96).

Service desk off: ticket endpoints answer 404 and the combined views
(dashboard, dispatch board, calendar, agenda, active ticket, customer
counts) leave tickets out. Scheduling off: task writes answer 404 and the
board, calendar and agenda leave tasks out. Global knowledge base off: its
articles are gone from the app's knowledge base. Monitoring and security
alerts off: their dashboard numbers read zero. Inventory and vehicles off:
the code scanner no longer resolves their items. Turning a module back on
restores every answer.
"""
from __future__ import annotations

import json
from datetime import timedelta

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import _setup_seed

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]
NO_THROTTLE_REST = dict(django_settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[])
API = '/api/mobile/v1/'


def _set(**values):
    s = SystemSetting.get_settings()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class MobileModuleSwitchTests(TestCase):

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        _setup_seed()
        from scheduling.models import ScheduledTask, TaskAssignment
        self.org = Organization.objects.create(name='Mob Mod', slug='mob-mod')
        self.user = User.objects.create_superuser('mobmod', 'm@x.test', 'hunter2')
        Membership.objects.create(user=self.user, organization=self.org,
                                  role=Role.OWNER, is_active=True)
        now = timezone.now()
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='Printer down', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first(), assigned_to=self.user,
            resolution_due_at=now + timedelta(hours=2))
        self.task = ScheduledTask.objects.create(
            organization=self.org, title='Patch window', due_date=now + timedelta(hours=1),
            status='pending')
        TaskAssignment.objects.create(task=self.task, user=self.user)
        self.client = Client()
        resp = self.client.post(API + 'auth/login/',
                                data={'username': 'mobmod', 'password': 'hunter2'},
                                content_type='application/json')
        self.token = resp.json()['token']

    def _get(self, path):
        return self.client.get(API + path, HTTP_AUTHORIZATION=f'Token {self.token}')

    def _post(self, path, payload=None):
        return self.client.post(API + path, data=json.dumps(payload or {}),
                                content_type='application/json',
                                HTTP_AUTHORIZATION=f'Token {self.token}')

    # --- Service desk -------------------------------------------------

    def test_service_desk_off_refuses_ticket_endpoints(self):
        pk = self.ticket.pk
        self.assertEqual(self._get('tickets/').status_code, 200)
        _set(psa_enabled=False)
        for path in ('tickets/', f'tickets/{pk}/', f'tickets/{pk}/time/',
                     f'tickets/{pk}/billing/', f'tickets/{pk}/checklist/'):
            with self.subTest(path=path):
                self.assertEqual(self._get(path).status_code, 404)
        self.assertEqual(self._post(f'tickets/{pk}/comments/', {'body': 'x'}).status_code, 404)
        _set(psa_enabled=True)
        self.assertEqual(self._get(f'tickets/{pk}/').status_code, 200)

    def test_service_desk_off_leaves_tickets_out_of_combined_views(self):
        board = self._get('dispatch/').json()
        self.assertEqual(board['tickets']['open_count'], 1)
        self.assertEqual(self._get('dashboard/').json()['open_tickets'], 1)
        _set(psa_enabled=False)
        board = self._get('dispatch/').json()
        self.assertEqual(board['tickets'], {'open_count': 0, 'recent': []})
        dash = self._get('dashboard/').json()
        self.assertEqual(dash['open_tickets'], 0)
        self.assertEqual(dash['recent_tickets'], [])
        upcoming = self._get('dispatch/upcoming/').json()
        kinds = {i['kind'] for d in upcoming['days'] for i in d['items']}
        self.assertNotIn('ticket', kinds)
        cal = self._get('dispatch/calendar/').json()
        kinds = {i['kind'] for items in cal['days'].values() for i in items}
        self.assertNotIn('ticket', kinds)
        self.assertEqual(self._get(f'organizations/{self.org.pk}/').json()['open_ticket_count'], 0)
        self.assertIsNone(self._get('active-ticket/').json()['ticket'])

    # --- Scheduling -----------------------------------------------------

    @override_settings(TIME_ZONE='America/New_York')
    def test_dispatch_today_is_the_local_day(self):
        """At 18:30 in New York (23:30 UTC) a task due at 19:30 local is due
        today, although that is already the next day in UTC."""
        from datetime import datetime, timezone as dt_tz
        from unittest import mock
        fixed = datetime(2026, 12, 11, 23, 30, tzinfo=dt_tz.utc)
        self.task.due_date = fixed + timedelta(hours=1)
        self.task.save(update_fields=['due_date'])
        with mock.patch('django.utils.timezone.now', return_value=fixed):
            board = self._get('dispatch/').json()
        self.assertEqual([a['task_title'] for a in board['today']], ['Patch window'])
        self.assertEqual(board['upcoming'], [])

    def test_scheduling_off_hides_tasks_and_refuses_task_writes(self):
        # Fix the clock at local midday: with the real clock, a task due "now + 1 hour" lands on
        # tomorrow during the last hour before local midnight, and the first assertion failed.
        from datetime import datetime, time as dt_time
        from unittest import mock
        from django.utils import timezone as dj_tz
        midday = dj_tz.make_aware(datetime.combine(dj_tz.localdate(), dt_time(12, 0)))
        self.task.due_date = midday + timedelta(hours=1)
        self.task.save(update_fields=['due_date'])
        with mock.patch('django.utils.timezone.now', return_value=midday):
            self._scheduling_off_hides_tasks_and_refuses_task_writes()

    def _scheduling_off_hides_tasks_and_refuses_task_writes(self):
        self.assertEqual(len(self._get('dispatch/').json()['today']), 1)
        _set(scheduling_enabled=False)
        board = self._get('dispatch/').json()
        self.assertEqual(board['today'] + board['overdue'] + board['upcoming'], [])
        upcoming = self._get('dispatch/upcoming/').json()
        kinds = {i['kind'] for d in upcoming['days'] for i in d['items']}
        self.assertNotIn('task', kinds)
        cal = self._get('dispatch/calendar/').json()
        kinds = {i['kind'] for items in cal['days'].values() for i in items}
        self.assertNotIn('task', kinds)
        self.assertEqual(self._post('dispatch/tasks/', {
            'organization_id': self.org.pk, 'title': 'New'}).status_code, 404)
        self.assertEqual(self._post(f'dispatch/tasks/{self.task.pk}/comments/',
                                    {'body': 'x'}).status_code, 404)
        _set(scheduling_enabled=True)
        self.assertEqual(len(self._get('dispatch/').json()['today']), 1)

    # --- Knowledge base -----------------------------------------------

    def test_global_kb_off_removes_global_articles(self):
        from docs.models import Document
        art = Document.objects.create(organization=None, title='Global how-to', slug='g-howto',
                                      body='x', is_published=True, is_global=True)
        titles = {r['title'] for r in self._get('kb/').json()['results']}
        self.assertIn('Global how-to', titles)
        _set(global_kb_enabled=False)
        titles = {r['title'] for r in self._get('kb/').json()['results']}
        self.assertNotIn('Global how-to', titles)
        self.assertEqual(self._get(f'kb/{art.pk}/').status_code, 404)

    # --- Monitoring and security alerts ----------------------------------

    def test_monitoring_off_zeroes_dashboard_numbers(self):
        from monitoring.models import WebsiteMonitor
        WebsiteMonitor.objects.create(organization=self.org, name='Site',
                                      url='https://example.com', status='down')
        self.assertEqual(self._get('dashboard/').json()['monitors_down'], 1)
        _set(monitoring_enabled=False)
        self.assertEqual(self._get('dashboard/').json()['monitors_down'], 0)

    def test_security_alerts_off_zeroes_dashboard_block(self):
        _set(security_alerts_enabled=False)
        sec = self._get('dashboard/').json()['security']
        self.assertEqual(sec['open_alert_count'], 0)
        self.assertEqual(sec['recent_alerts'], [])

    # --- Code scan ------------------------------------------------------

    def test_inventory_off_scan_does_not_resolve_inventory(self):
        from inventory.models import InventoryItem
        InventoryItem.objects.create(organization=self.org, name='Toner', qr_code='INV-QR-1')
        hit = self._get('scan/?code=INV-QR-1')
        self.assertEqual(hit.status_code, 200)
        self.assertEqual(hit.json()['kind'], 'inventory')
        _set(inventory_enabled=False)
        self.assertEqual(self._get('scan/?code=INV-QR-1').status_code, 404)
