"""Phase 114.1 — technician appointments: scheduling a ticket with a technician
through psa.dispatch and its JSON endpoints (permissions and customer boundary
on the server, conflicts needing confirmation, duplicates, concurrent changes,
undo, audit)."""
import json
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from locations.models import Location
from psa.models import ClientPSASettings, Ticket, TicketAppointment, TicketStatus
from psa.routing.tests import _login, _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from psa.tests.test_dispatch_shifts_geo import _ticket, _utc
from resourcing.models import Holiday, LeaveRequest, ShiftAssignment, ShiftTemplate

UTC = dt_timezone.utc
DAY = date(2030, 1, 8)  # a Tuesday


def _at(hh, mm=0, day=DAY):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AppointmentTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('appt-admin', 'aa@msp.example', 'pw')
        cls.tech = _utc(_tech('appt-tech'))
        cls.tech2 = _utc(_tech('appt-tech2'))
        cls.org = Organization.objects.create(name='Appt Co', slug='appt-co')
        cls.other = Organization.objects.create(name='Other Co', slug='other-co')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True)
        cls.site = Location.objects.create(organization=cls.org, name='HQ')
        cls.other_site = Location.objects.create(organization=cls.other, name='Elsewhere')
        cls.customer = User.objects.create_user('appt-customer', 'c@appt.example', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)

    def setUp(self):
        self.ticket = _ticket(self.org, subject='Replace switch')
        _login(self.client, self.admin)

    def _post(self, name, data, *args):
        return self.client.post(reverse(f'psa:{name}', args=args), json.dumps(data),
                                content_type='application/json')

    def _create(self, **kw):
        data = {'ticket': self.ticket.ticket_number, 'technician': self.tech.pk,
                'start': _at(10).isoformat(), 'end': _at(11).isoformat(), 'mode': 'onsite',
                'site': self.site.pk, 'notes': 'Bring the spare'}
        data.update(kw)
        return self._post('dispatch_appointment_create', data)

    def test_schedule_creates_appointment_assigns_and_audits(self):
        due_before = self.ticket.resolution_due_at
        r = self._create()
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        appt = TicketAppointment.objects.get(pk=body['appointment']['id'])
        self.assertEqual((appt.technician, appt.start, appt.end, appt.mode, appt.site),
                         (self.tech, _at(10), _at(11), 'onsite', self.site))
        self.assertEqual(appt.duration_minutes, 60)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.tech)
        # The due date is untouched: an appointment is not a deadline.
        self.assertEqual(self.ticket.resolution_due_at, due_before)
        self.assertTrue(AuditLog.objects.filter(object_type='psa.TicketAppointment', object_id=appt.pk,
                                                description__startswith='Scheduled').exists())
        self.assertEqual(body['undo']['action'], 'unschedule')

    def test_end_must_follow_start_and_duration_bounded(self):
        self.assertEqual(self._create(end=_at(9).isoformat()).status_code, 400)
        self.assertEqual(self._create(end=_at(10, 2).isoformat()).status_code, 400)
        self.assertEqual(self._create(end=(_at(10) + timedelta(hours=25)).isoformat()).status_code, 400)
        self.assertFalse(TicketAppointment.objects.exists())

    def test_overlap_needs_confirmation_and_duplicate_refused(self):
        self.assertEqual(self._create().status_code, 200)
        dup = self._create()
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.json()['error'], 'duplicate')
        other = _ticket(self.org, subject='Second job')
        r = self._create(ticket=other.ticket_number, start=_at(10, 30).isoformat(), end=_at(11, 30).isoformat())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['error'], 'conflict')
        self.assertIn(self.ticket.ticket_number, r.json()['warnings'][0])
        r = self._create(ticket=other.ticket_number, start=_at(10, 30).isoformat(),
                         end=_at(11, 30).isoformat(), confirm=True)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['warnings'])
        self.assertIn('conflicts confirmed', AuditLog.objects.filter(
            object_type='psa.TicketAppointment').order_by('-pk').first().description)

    def test_leave_holiday_and_shift_conflicts(self):
        LeaveRequest.objects.create(user=self.tech, start_date=DAY, end_date=DAY, status='approved')
        Holiday.objects.create(name='Founders day', date=DAY)
        tpl = ShiftTemplate.objects.create(name='Early', start_time=time(6), end_time=time(9))
        ShiftAssignment.objects.create(template=tpl, user=self.tech, weekdays=[0, 1, 2, 3, 4],
                                       effective_from=DAY - timedelta(days=7))
        r = self._create()
        self.assertEqual(r.status_code, 409)
        text = ' | '.join(r.json()['warnings'])
        self.assertIn('approved leave', text)
        self.assertIn('holiday', text)
        self.assertIn('outside their scheduled shifts', text)

    def test_move_resize_and_stale_version(self):
        appt_id = self._create().json()['appointment']['id']
        r = self._post('dispatch_appointment_update',
                       {'version': 1, 'technician': self.tech2.pk, 'start': _at(13).isoformat(),
                        'end': _at(15).isoformat()}, appt_id)
        self.assertEqual(r.status_code, 200, r.content)
        appt = TicketAppointment.objects.get(pk=appt_id)
        self.assertEqual((appt.technician, appt.start, appt.end, appt.version), (self.tech2, _at(13), _at(15), 2))
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.tech2)
        # A dispatcher still holding version 1 is told, and nothing changes.
        r = self._post('dispatch_appointment_update', {'version': 1, 'end': _at(16).isoformat()}, appt_id)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['error'], 'stale')
        appt.refresh_from_db()
        self.assertEqual(appt.end, _at(15))

    def test_unschedule_and_undo(self):
        appt_id = self._create().json()['appointment']['id']
        r = self._post('dispatch_appointment_unschedule', {'version': 1}, appt_id)
        self.assertEqual(r.status_code, 200)
        appt = TicketAppointment.objects.get(pk=appt_id)
        self.assertEqual(appt.status, TicketAppointment.STATUS_CANCELLED)
        undo = r.json()['undo']
        r = self._post('dispatch_appointment_undo', undo, appt_id)
        self.assertEqual(r.status_code, 200, r.content)
        appt.refresh_from_db()
        self.assertEqual((appt.status, appt.start, appt.technician), ('scheduled', _at(10), self.tech))
        # Undo of the original scheduling cancels it and puts the assignee back.
        r = self._post('dispatch_appointment_undo',
                       {'action': 'unschedule', 'version': appt.version, 'restore_assignee': 0}, appt_id)
        self.assertEqual(r.status_code, 200)
        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.assigned_to)

    def test_site_must_belong_to_customer(self):
        r = self._create(site=self.other_site.pk)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(TicketAppointment.objects.exists())

    def test_technician_must_be_msp_technician(self):
        r = self._create(technician=self.customer.pk)
        self.assertEqual(r.status_code, 400)

    def test_customer_user_cannot_schedule(self):
        _login(self.client, self.customer)
        r = self._create()
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertFalse(TicketAppointment.objects.exists())

    def test_appointment_outside_scope_is_not_found(self):
        appt_id = self._create().json()['appointment']['id']
        _login(self.client, self.customer)
        r = self._post('dispatch_appointment_update', {'version': 1, 'end': _at(12).isoformat()}, appt_id)
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertEqual(TicketAppointment.objects.get(pk=appt_id).end, _at(11))

    def test_closed_ticket_cannot_be_scheduled(self):
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        self.ticket.status = closed
        self.ticket.save()
        self.assertEqual(self._create().status_code, 400)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse('psa:dispatch_appointment_create')).status_code, 405)
