"""8.17 mobile write flows: time-entry corrections and the ticket form
options the app's close / time forms read.

PATCH /api/mobile/v1/tickets/<id>/time/<entry_id>/ follows the web Time &
Charges edit: MSP staff with tickets_edit at the ticket's customer, nothing on
an invoice or an approved timesheet, other customers' tickets 404.
"""
import json
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from api_mobile.models import MobileAuthToken
from api_mobile.tests import NO_THROTTLE_REST, TEST_MIDDLEWARE, _clear_throttle_cache, _make_msp_tech
from core.models import Organization


def _auth(client, method, path, token, data=None):
    kwargs = {'HTTP_AUTHORIZATION': f'Token {token}'}
    if data is not None:
        kwargs.update(data=json.dumps(data), content_type='application/json')
    return getattr(client, method)(path, **kwargs)


def _ticket(org, subject='Write flow'):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    st, _ = TicketStatus.objects.get_or_create(slug='new', defaults={'name': 'New', 'sort_order': 1})
    TicketStatus.objects.get_or_create(slug='closed', defaults={'name': 'Closed', 'sort_order': 9,
                                                                'is_terminal': True})
    pr, _ = TicketPriority.objects.get_or_create(code='P3', defaults={'name': 'Normal'})
    tt, _ = TicketType.objects.get_or_create(slug='incident', defaults={'name': 'Incident'})
    qu, _ = Queue.objects.get_or_create(slug='default', defaults={'name': 'Default'})
    return Ticket.objects.create(organization=org, subject=subject, status=st, priority=pr,
                                 ticket_type=tt, queue=qu)


def _entry(ticket, user, minutes=30, notes='first pass'):
    from psa.models import TicketTimeEntry
    now = timezone.now()
    return TicketTimeEntry.objects.create(
        ticket=ticket, user=user, started_at=now - timedelta(minutes=minutes), ended_at=now,
        duration_minutes=minutes, is_billable=True, notes=notes)


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class MobileTimeEntryEditTests(TestCase):
    def setUp(self):
        _clear_throttle_cache()
        self.org = Organization.objects.create(name='Write A', slug='mob817-a')
        self.other = Organization.objects.create(name='Write B', slug='mob817-b')
        self.tech = _make_msp_tech(User.objects.create_user('mob817-tech', password='pw'))
        Membership.objects.create(user=self.tech, organization=self.org, role=Role.EDITOR, is_active=True)
        self.ticket = _ticket(self.org)
        self.entry = _entry(self.ticket, self.tech)
        self.token, _ = MobileAuthToken.issue(self.tech)
        self.c = Client()

    def _url(self, ticket=None, entry=None):
        t = ticket or self.ticket
        e = entry or self.entry
        return f'/api/mobile/v1/tickets/{t.pk}/time/{e.pk}/'

    def test_tech_corrects_minutes_notes_and_classification(self):
        from audit.models import AuditLog
        resp = _auth(self.c, 'patch', self._url(), self.token,
                     {'duration_minutes': 45, 'notes': 'fixed the printer', 'classification': 'warranty'})
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body['duration_minutes'], 45)
        self.assertEqual(body['classification'], 'warranty')
        self.assertTrue(body['editable'])
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.duration_minutes, self.entry.notes, self.entry.classification),
                         (45, 'fixed the printer', 'warranty'))
        self.assertEqual(self.entry.ended_at - self.entry.started_at, timedelta(minutes=45))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.TicketTimeEntry',
                                                object_id=self.entry.pk, action='update').exists())

    def test_invalid_values_400(self):
        for payload in ({'duration_minutes': 0}, {'duration_minutes': 2000},
                        {'duration_minutes': 'abc'}, {'classification': 'bogus'}, {'work_type': 'space'}):
            resp = _auth(self.c, 'patch', self._url(), self.token, payload)
            self.assertEqual(resp.status_code, 400, payload)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.duration_minutes, 30)

    def test_readonly_member_403(self):
        ro = _make_msp_tech(User.objects.create_user('mob817-ro', password='pw'))
        Membership.objects.create(user=ro, organization=self.org, role=Role.READONLY, is_active=True)
        token, _ = MobileAuthToken.issue(ro)
        resp = _auth(self.c, 'patch', self._url(), token, {'duration_minutes': 5})
        self.assertEqual(resp.status_code, 403)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.duration_minutes, 30)

    def test_customer_user_403(self):
        cust = User.objects.create_user('mob817-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.EDITOR, is_active=True)
        token, _ = MobileAuthToken.issue(cust)
        resp = _auth(self.c, 'patch', self._url(), token, {'duration_minutes': 5})
        self.assertEqual(resp.status_code, 403)

    def test_out_of_reach_customer_404(self):
        other_ticket = _ticket(self.other, 'Other customer')
        other_entry = _entry(other_ticket, None)
        resp = _auth(self.c, 'patch', self._url(other_ticket, other_entry), self.token, {'duration_minutes': 5})
        self.assertEqual(resp.status_code, 404)
        other_entry.refresh_from_db()
        self.assertEqual(other_entry.duration_minutes, 30)

    def test_entry_of_another_ticket_404(self):
        second = _ticket(self.org, 'Second')
        resp = _auth(self.c, 'patch', self._url(second, self.entry), self.token, {'duration_minutes': 5})
        self.assertEqual(resp.status_code, 404)

    def test_approved_timesheet_entry_refused_and_flagged(self):
        from psa.models import TicketTimeEntry, TimesheetSubmission
        sub = TimesheetSubmission.objects.create(user=self.tech, period_start=date.today() - timedelta(days=7),
                                                 period_end=date.today(), status='pending')
        TicketTimeEntry.objects.filter(pk=self.entry.pk).update(submission=sub)
        TimesheetSubmission.objects.filter(pk=sub.pk).update(status='approved')
        resp = _auth(self.c, 'patch', self._url(), self.token, {'duration_minutes': 5})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('approved timesheet', resp.json()['detail'])
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.duration_minutes, 30)
        listing = _auth(self.c, 'get', f'/api/mobile/v1/tickets/{self.ticket.pk}/time/', self.token).json()
        self.assertEqual([r['editable'] for r in listing['results']], [False])

    def test_list_marks_open_entries_editable(self):
        listing = _auth(self.c, 'get', f'/api/mobile/v1/tickets/{self.ticket.pk}/time/', self.token).json()
        self.assertEqual(listing['count'], 1)
        self.assertTrue(listing['results'][0]['editable'])
        self.assertEqual(listing['results'][0]['work_type'], 'standard')


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class MobileTicketFormOptionsTests(TestCase):
    def setUp(self):
        _clear_throttle_cache()
        self.org = Organization.objects.create(name='Opts A', slug='mob817-opts')
        self.tech = _make_msp_tech(User.objects.create_user('mob817-opt-tech', password='pw'))
        Membership.objects.create(user=self.tech, organization=self.org, role=Role.EDITOR, is_active=True)
        self.ticket = _ticket(self.org)
        self.c = Client()

    def test_staff_detail_carries_form_options(self):
        token, _ = MobileAuthToken.issue(self.tech)
        body = _auth(self.c, 'get', f'/api/mobile/v1/tickets/{self.ticket.pk}/', token).json()
        self.assertEqual(body['status_slug'], 'new')
        slugs = {s['slug']: s['is_terminal'] for s in body['status_options']}
        self.assertEqual(slugs.get('closed'), True)
        self.assertIn('fixed', [c['code'] for c in body['closure_categories']])
        self.assertIn('warranty', [c['code'] for c in body['time_classifications']])
        self.assertIn('onsite', [c['code'] for c in body['work_types']])

    def test_close_from_app_needs_resolution_then_succeeds(self):
        token, _ = MobileAuthToken.issue(self.tech)
        url = f'/api/mobile/v1/tickets/{self.ticket.pk}/'
        resp = _auth(self.c, 'patch', url, token, {'status': 'closed'})
        self.assertEqual(resp.status_code, 400)
        resp = _auth(self.c, 'patch', url, token, {'status': 'closed', 'resolution_summary': 'Replaced toner',
                                                   'closure_category': 'fixed'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.ticket.refresh_from_db()
        self.assertEqual((self.ticket.status.slug, self.ticket.closure_category), ('closed', 'fixed'))

    def test_customer_user_gets_no_staff_options(self):
        cust = User.objects.create_user('mob817-opt-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.EDITOR, is_active=True)
        self.ticket.client_can_view = True
        self.ticket.save()
        token, _ = MobileAuthToken.issue(cust)
        resp = _auth(self.c, 'get', f'/api/mobile/v1/tickets/{self.ticket.pk}/', token)
        if resp.status_code == 200:
            for key in ('status_options', 'closure_categories', 'time_classifications', 'support_policy'):
                self.assertNotIn(key, resp.json())
        else:
            self.assertEqual(resp.status_code, 404)
