"""Customer isolation on calls, screen pop, matches and tickets; settings
access; no billing side effects (roadmap 99.4 / 99.6)."""
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, override_settings

from accounts.models import Membership, Role
from assets.models import Contact
from psa.models import Ticket, TicketTimeEntry
from telephony.matching import rebuild_all
from telephony.models import CallRecord, TelephonyConnection, TelephonyExtension

from ._helpers import (
    TEST_MIDDLEWARE,
    TelephonyTestCase,
    enable,
    login,
    org,
    post_twilio,
    scoped_tech,
    superuser,
    twilio_connection,
    twilio_params,
)


class _Base(TelephonyTestCase):
    def setUp(self):
        call_command('psa_seed_defaults', verbosity=0)
        enable()
        self.conn = twilio_connection()
        self.a, self.b = org('Iso A'), org('Iso B')
        self.ca = Contact.objects.create(organization=self.a, first_name='Alice', last_name='A', phone='3122010001')
        self.cb = Contact.objects.create(organization=self.b, first_name='Bob', last_name='B', phone='3122010002')
        rebuild_all()
        self.tech_a = scoped_tech('iso-tech-a', self.a)
        self.c = Client()
        login(self.c, self.tech_a, self.a)

    def _inbound(self, n, number, **over):
        post_twilio(Client(), self.conn, twilio_params(CallSid='CA' + f'{n:032x}', From=number, **over))
        return CallRecord.objects.get(provider_call_id='CA' + f'{n:032x}')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CallIsolationTests(_Base):
    def test_other_customers_calls_hidden_from_list_detail_and_log(self):
        call_a, call_b = self._inbound(1, '+13122010001'), self._inbound(2, '+13122010002')
        self.assertEqual((call_a.client_org, call_b.client_org), (self.a, self.b))
        listing = self.c.get('/telephony/calls/')
        self.assertContains(listing, 'Iso A')
        self.assertNotContains(listing, 'Iso B')
        self.assertEqual(self.c.get(f'/telephony/calls/{call_b.pk}/').status_code, 404)
        self.assertEqual(self.c.get(f'/telephony/calls/{call_a.pk}/').status_code, 200)
        self.assertEqual(self.c.post(f'/telephony/calls/{call_b.pk}/notes/', {'notes': 'x'}).status_code, 404)

    def test_unmatched_calls_hidden_from_scoped_tech_unless_their_own(self):
        unknown = self._inbound(3, '+13122019999')
        self.assertEqual(self.c.get(f'/telephony/calls/{unknown.pk}/').status_code, 404)
        TelephonyExtension.objects.create(connection=self.conn, user=self.tech_a, address='client:alice')
        mine = self._inbound(4, '+13122019998')
        mine.user = self.tech_a
        mine.save()
        self.assertEqual(self.c.get(f'/telephony/calls/{mine.pk}/').status_code, 200)

    def test_popup_hides_names_of_customers_outside_scope(self):
        TelephonyExtension.objects.create(connection=self.conn, user=self.tech_a, address='client:alice')
        call = self._inbound(5, '+13122010002')
        call.user = self.tech_a
        call.save()
        poll = self.c.get('/telephony/me/active/').json()
        self.assertEqual(poll['calls'][0]['match'], 'A customer you do not have access to')
        page = self.c.get(f'/telephony/calls/{call.pk}/')
        self.assertNotContains(page, 'Iso B')
        self.assertNotContains(page, 'Bob')

    def test_ambiguous_match_lists_only_visible_candidates_and_never_auto_picks(self):
        Contact.objects.create(organization=self.b, first_name='Carol', last_name='B', phone='3122010001')
        rebuild_all()
        call = self._inbound(6, '+13122010001')
        self.assertEqual((call.match_state, call.client_org_id, call.contact_id), ('ambiguous', None, None))
        su = superuser()
        login(self.c, su)
        page = self.c.get(f'/telephony/calls/{call.pk}/')
        self.assertContains(page, 'Alice')
        self.assertContains(page, 'Carol')
        login(self.c, self.tech_a, self.a)
        call.user = self.tech_a
        call.save()
        page = self.c.get(f'/telephony/calls/{call.pk}/')
        self.assertContains(page, 'Alice')
        self.assertNotContains(page, 'Carol')
        self.assertContains(page, '1 match(es) at customers you do not have access to')
        resp = self.c.post(f'/telephony/calls/{call.pk}/confirm/', {'kind': 'contact', 'id': self.cb.pk})
        call.refresh_from_db()
        self.assertEqual((resp.status_code, call.match_state), (302, 'ambiguous'))
        self.c.post(f'/telephony/calls/{call.pk}/confirm/', {'kind': 'contact', 'id': self.ca.pk})
        call.refresh_from_db()
        self.assertEqual((call.match_state, call.contact, call.confirmed_by), ('confirmed', self.ca, self.tech_a))

    def test_cannot_link_another_customers_ticket_or_create_ticket_there(self):
        ticket_b = _ticket(self.b)
        call_a = self._inbound(7, '+13122010001')
        self.c.post(f'/telephony/calls/{call_a.pk}/link/', {'ticket_number': ticket_b.ticket_number})
        call_a.refresh_from_db()
        self.assertIsNone(call_a.ticket)
        su_call = self._inbound(8, '+13122010002')
        su_call.user = self.tech_a
        su_call.save()
        self.c.post(f'/telephony/calls/{su_call.pk}/ticket/', {'subject': 'x'})
        self.assertFalse(Ticket.objects.filter(organization=self.b, subject='x').exists())

    def test_customer_users_get_nothing(self):
        customer = User.objects.create_user('iso-customer', 'c@example.test', 'pw')
        Membership.objects.create(user=customer, organization=self.a, role=Role.ADMIN)
        login(self.c, customer, self.a)
        call_a = self._inbound(9, '+13122010001')
        self.assertEqual(self.c.get('/telephony/calls/').status_code, 403)
        self.assertEqual(self.c.get(f'/telephony/calls/{call_a.pk}/').status_code, 403)
        self.assertEqual(self.c.get('/telephony/me/active/').json()['calls'], [])

    def test_settings_need_integration_management(self):
        self.assertEqual(self.c.get('/telephony/settings/').status_code, 403)
        self.assertEqual(self.c.post('/telephony/settings/connections/new/', {}).status_code, 403)
        self.assertEqual(self.c.post(f'/telephony/settings/connections/{self.conn.pk}/extensions/add/',
                                     {'user': self.tech_a.pk, 'address': '201'}).status_code, 403)
        self.assertFalse(TelephonyExtension.objects.exists())


def _ticket(organization, subject='Existing'):
    from psa.models import Queue, TicketPriority, TicketStatus, TicketType
    return Ticket.objects.create(organization=organization, subject=subject, queue=Queue.objects.first(),
                                 status=TicketStatus.objects.filter(is_terminal=False).first(),
                                 priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CallTicketAndBillingTests(_Base):
    def test_create_ticket_from_matched_call_without_billing(self):
        call = self._inbound(1, '+13122010001', CallStatus='completed', CallDuration='300')
        resp = self.c.post(f'/telephony/calls/{call.pk}/ticket/', {'subject': ''})
        self.assertEqual(resp.status_code, 302)
        call.refresh_from_db()
        ticket = call.ticket
        self.assertEqual((ticket.organization, ticket.contact, ticket.client_can_view), (self.a, self.ca, False))
        self.assertIn('Caller ID is unverified', ticket.description)
        self.assertFalse(TicketTimeEntry.objects.exists())

    def test_link_open_ticket_and_time_entry_is_only_a_draft(self):
        ticket = _ticket(self.a)
        call = self._inbound(2, '+13122010001', CallStatus='completed', CallDuration='61')
        self.c.post(f'/telephony/calls/{call.pk}/link/', {'ticket_number': ticket.ticket_number})
        call.refresh_from_db()
        self.assertEqual(call.ticket, ticket)
        page = self.c.get(f'/telephony/calls/{call.pk}/')
        self.assertContains(page, 'Time entry from this call (draft)')
        self.assertContains(page, 'value="2"')         # 61 s rounds up to 2 minutes
        self.assertFalse(TicketTimeEntry.objects.exists())   # nothing logged until the technician submits

    def test_ingest_and_call_pages_create_no_charges(self):
        from django.apps import apps
        before = {m._meta.label: m.objects.count() for m in apps.get_app_config('psa').get_models()}
        call = self._inbound(3, '+13122010001', CallStatus='completed', CallDuration='900')
        self.c.get(f'/telephony/calls/{call.pk}/')
        self.c.get('/telephony/calls/')
        after = {m._meta.label: m.objects.count() for m in apps.get_app_config('psa').get_models()}
        self.assertEqual(before, after)

    def test_call_log_on_contact_customer_and_ticket_pages(self):
        from django.test import RequestFactory

        from telephony.templatetags.telephony import telephony_call_log
        call = self._inbound(4, '+13122010001')
        call.ticket = _ticket(self.a)
        call.save()
        request = RequestFactory().get('/')
        request.user = self.tech_a
        for kwargs in ({'contact': self.ca}, {'organization': self.a}, {'ticket': call.ticket}):
            with self.subTest(kwargs):
                self.assertEqual(telephony_call_log({'request': request}, **kwargs)['calls'], [call])
        self._inbound(5, '+13122010002')
        self.assertEqual(telephony_call_log({'request': request}, organization=self.b)['calls'], [])

    def test_tags_render_nothing_while_off(self):
        from django.test import RequestFactory

        from telephony.models import TelephonySettings
        from telephony.templatetags.telephony import (
            telephony_call_log,
            telephony_phone,
            telephony_popup,
        )
        row = TelephonySettings.load()
        row.enabled = False
        row.save()
        request = RequestFactory().get('/')
        request.user = self.tech_a
        self.assertEqual(telephony_call_log({'request': request}, contact=self.ca), {'on': False})
        self.assertEqual(telephony_popup({'request': request}), {'on': False})
        self.assertFalse(telephony_phone({'request': request}, '3122010001')['can_call'])
        self.assertTrue(TelephonyConnection.objects.exists())

    def test_submitted_draft_follows_the_existing_time_entry_path(self):
        from django.urls import reverse
        ticket = _ticket(self.a)
        call = self._inbound(6, '+13122010001', CallStatus='completed', CallDuration='120')
        self.c.post(f'/telephony/calls/{call.pk}/link/', {'ticket_number': ticket.ticket_number})
        resp = self.c.post(reverse('psa:time_entry_manual', args=[ticket.ticket_number]),
                           {'minutes': '2', 'notes': 'Phone call'})
        self.assertEqual(resp.status_code, 302)
        entry = TicketTimeEntry.objects.get()
        # Not billable unless the technician ticks it; unsubmitted, so it waits for timesheet approval.
        self.assertEqual((entry.duration_minutes, entry.is_billable, entry.submission_id, entry.user),
                         (2, False, None, self.tech_a))
