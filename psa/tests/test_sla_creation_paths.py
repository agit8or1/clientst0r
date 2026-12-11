"""Roadmap 93.3 — every ticket creation path sets SLA due dates.

`Ticket.save` fills `first_response_due_at` / `resolution_due_at` from
`psa.sla.compute_due_dates` (priority targets, contract SLA matrix, customer
SLA overrides) when a new ticket is inserted without either. Before this, only
the staff form, alert policy, workflows and Connect incidents set them; tickets
from the portal, e-mail, recurring schedules, the mobile API, service requests
and the security / backup / Rem0te alert integrations had no deadline and fell
out of every SLA view and breach report.
"""
import json

from psa import imap_guard
from io import StringIO
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa.models import (
    ClientPSASettings, Queue, RecurringTicketSchedule, ServiceCatalogItem, Ticket, TicketPriority,
    TicketStatus, TicketType,
)
from psa.routing.tests import _login
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed, grant_portal

SLACK = timedelta(seconds=5)


def _fields(**kw):
    data = dict(queue=Queue.objects.first(), status=TicketStatus.objects.get(slug='new'),
                ticket_type=TicketType.objects.first(), priority=TicketPriority.objects.get(code='P3'))
    data.update(kw)
    return data


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SlaCreationPathTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Due Co', slug='due-co')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True, enabled=True)
        cls.p2 = TicketPriority.objects.get(code='P2')
        cls.p3 = TicketPriority.objects.get(code='P3')

    def assertDue(self, ticket, priority=None):
        """Both deadlines present and anchored at the ticket's creation."""
        ticket.refresh_from_db()
        priority = priority or ticket.priority
        self.assertIsNotNone(ticket.first_response_due_at, f'{ticket.source}: no first response due')
        self.assertIsNotNone(ticket.resolution_due_at, f'{ticket.source}: no resolution due')
        self.assertAlmostEqual(ticket.first_response_due_at,
                               ticket.created_at + timedelta(minutes=priority.response_target_minutes),
                               delta=SLACK)
        self.assertAlmostEqual(ticket.resolution_due_at,
                               ticket.created_at + timedelta(minutes=priority.resolution_target_minutes),
                               delta=SLACK)

    # ----- the model hook ---------------------------------------------------

    def test_plain_create_gets_due_dates_in_the_insert(self):
        from psa import sla
        with mock.patch('psa.sla.apply_due_dates', wraps=sla.apply_due_dates) as m:
            t = Ticket.objects.create(organization=self.org, subject='plain', **_fields())
        self.assertEqual(m.call_count, 1)
        self.assertIs(m.call_args.kwargs.get('save'), False)  # no second write
        self.assertDue(t)

    def test_customer_override_is_used_on_create(self):
        self.org.sla_overrides = {'P3': {'response_minutes': 5, 'resolution_minutes': 50}}
        self.org.save()
        t = Ticket.objects.create(organization=self.org, subject='override', **_fields())
        t.refresh_from_db()
        self.assertAlmostEqual(t.first_response_due_at, t.created_at + timedelta(minutes=5), delta=SLACK)
        self.assertAlmostEqual(t.resolution_due_at, t.created_at + timedelta(minutes=50), delta=SLACK)

    def test_deliberate_due_date_is_left_alone(self):
        when = timezone.now() + timedelta(days=9)
        t = Ticket.objects.create(organization=self.org, subject='set by caller', resolution_due_at=when,
                                  **_fields())
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, when)
        self.assertIsNone(t.first_response_due_at)

    def test_later_saves_do_not_recompute(self):
        t = Ticket.objects.create(organization=self.org, subject='once', **_fields())
        t.first_response_due_at = t.resolution_due_at = None
        t.save()
        t.refresh_from_db()
        self.assertIsNone(t.first_response_due_at)
        self.assertIsNone(t.resolution_due_at)

    def test_sla_failure_does_not_block_intake(self):
        with mock.patch('psa.sla.compute_due_dates', side_effect=RuntimeError('boom')):
            t = Ticket.objects.create(organization=self.org, subject='still saved', **_fields())
        self.assertTrue(Ticket.objects.filter(pk=t.pk).exists())

    # ----- paths that had no due dates --------------------------------------

    def test_portal_form(self):
        portal = User.objects.create_user('due-portal', 'p@due.example', 'pw')
        grant_portal(Membership.objects.create(user=portal, organization=self.org, role=Role.READONLY, is_active=True), 'customer_ticket_contributor')
        c = Client()
        _login(c, portal)
        with self.captureOnCommitCallbacks(execute=True):
            c.post(reverse('portal:ticket_create'), {'subject': 'Portal printer', 'description': 'x'})
        self.assertDue(Ticket.objects.get(subject='Portal printer'))

    def test_email_poll(self):
        from psa.management.commands import psa_poll_email
        from psa.models import EmailIngestionConfig
        from psa.tests.test_phase10_email import _FakeIMAP, _build_raw_email
        cfg = EmailIngestionConfig.objects.create(
            organization=self.org, name='due-helpdesk', imap_host='imap.example.com',
            username='help@due.example.com', default_queue=Queue.objects.first(),
            default_priority=self.p2, default_type=TicketType.objects.first())
        cfg.set_password('imap-pw')
        cfg.save()
        raw = _build_raw_email(message_id='<due-1@example.com>', from_addr='ann@due.example',
                               to_addr='help@due.example.com', subject='Mailed in')
        with mock.patch.object(imap_guard, 'open_mailbox', lambda *a, **k: _FakeIMAP([(b'1', raw)])):
            call_command('psa_poll_email', config_id=cfg.pk, verbosity=0)
        t = Ticket.objects.get(source='email')
        self.assertEqual(t.priority, self.p2)
        self.assertDue(t)

    def test_recurring_schedule(self):
        RecurringTicketSchedule.objects.create(
            organization=self.org, name='Monthly check', template_subject='Monthly check',
            queue=Queue.objects.first(), priority=self.p2, ticket_type=TicketType.objects.first(),
            next_run_at=timezone.now() - timedelta(minutes=1))
        call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.assertDue(Ticket.objects.get(source='recurring'))

    def _mobile(self):
        from api_mobile.models import MobileAuthToken
        tech = _make_msp_tech(User.objects.create_user('due-tech', password='pw'))
        Membership.objects.create(user=tech, organization=self.org, role=Role.EDITOR, is_active=True)
        token, _ = MobileAuthToken.issue(tech)
        return lambda method, path, data: getattr(Client(), method)(
            path, data=json.dumps(data), content_type='application/json', HTTP_AUTHORIZATION=f'Token {token}')

    def test_mobile_create(self):
        call = self._mobile()
        r = call('post', '/api/mobile/v1/tickets/', {'organization_id': self.org.pk, 'subject': 'From phone'})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertDue(Ticket.objects.get(pk=r.json()['id']))

    def test_mobile_priority_patch_recomputes(self):
        call = self._mobile()
        t = Ticket.objects.create(organization=self.org, subject='Reprioritise', **_fields())
        r = call('patch', f'/api/mobile/v1/tickets/{t.pk}/', {'priority': 'high'})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertDue(t, self.p2)
        self.assertEqual(t.priority, self.p2)

    def test_mobile_patch_explicit_due_date_wins_over_priority(self):
        call = self._mobile()
        t = Ticket.objects.create(organization=self.org, subject='Both', **_fields())
        when = (timezone.now() + timedelta(days=3)).replace(microsecond=0)
        r = call('patch', f'/api/mobile/v1/tickets/{t.pk}/', {'priority': 'high', 'due_at': when.isoformat()})
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, when)
        self.assertAlmostEqual(t.first_response_due_at, t.created_at + timedelta(minutes=30), delta=SLACK)

    def test_mobile_patch_without_priority_change_keeps_dates(self):
        call = self._mobile()
        t = Ticket.objects.create(organization=self.org, subject='Status only', **_fields())
        before = (t.first_response_due_at, t.resolution_due_at)
        with mock.patch('psa.sla.apply_due_dates') as m:
            r = call('patch', f'/api/mobile/v1/tickets/{t.pk}/', {'priority': 'medium'})  # P3 already
        self.assertEqual(r.status_code, 200, r.content)
        m.assert_not_called()
        t.refresh_from_db()
        self.assertEqual((t.first_response_due_at, t.resolution_due_at), before)

    def test_service_request(self):
        from psa.service_requests import submit_request
        user = User.objects.create_user('due-requester', 'r@due.example', 'pw')
        item = ServiceCatalogItem.objects.create(name='New laptop', slug='due-laptop', default_priority=self.p2)
        t = submit_request(item=item, organization=self.org, user=user, answers={})
        self.assertDue(t, self.p2)

    def test_security_playbook_ticket(self):
        from security_alerts.models import _run_playbook_step
        step = SimpleNamespace(config={}, action='create_ticket')
        incident = SimpleNamespace(severity='high', client_org=self.org, organization=self.org,
                                   title='Impossible travel', description='x')
        status, _msg = _run_playbook_step(step, incident)
        self.assertEqual(status, 'ok')
        self.assertDue(Ticket.objects.get(subject__startswith='[Security Incident]'), self.p2)

    def test_backup_alert_ticket(self):
        from backup_monitoring.models import BackupAlert
        from backup_monitoring.tests import make_push
        from backup_monitoring.tickets import create_ticket_for_alert
        conn, _ = make_push(self.org)
        alert = BackupAlert.objects.create(organization=self.org, connection=conn, kind='failed',
                                           severity='critical', title='Nightly job failed', dedup_key='k')
        ticket, created = create_ticket_for_alert(alert)
        self.assertTrue(created)
        self.assertDue(ticket, self.p2)

    def test_rem0te_alert_ticket(self):
        from integrations.rem0te.alerts import _open_ticket
        alert = {'title': 'Disk full', 'kind': 'disk', 'severity': 'critical', 'state': 'open',
                 'first_seen_at': timezone.now().isoformat(), 'occurrences': 1, 'alert_id': 'a1'}
        t = _open_ticket(SimpleNamespace(organization=self.org, organization_id=self.org.pk), alert)
        self.assertDue(t)

    # ----- paths that already set them are not applied twice ----------------

    def test_staff_form_applies_once(self):
        admin = User.objects.create_superuser('due-admin', 'a@due.example', 'pw')
        c = Client()
        _login(c, admin)
        from psa import sla
        with mock.patch('psa.sla.apply_due_dates', wraps=sla.apply_due_dates) as hook, \
                mock.patch('psa.views.recompute_for_priority_change') as view_call:
            c.post(reverse('psa:ticket_create'), {
                'client': self.org.pk, 'subject': 'Staff made', 'description': 'd',
                'queue': Queue.objects.first().pk, 'status': TicketStatus.objects.get(slug='new').pk,
                'priority': self.p2.pk, 'ticket_type': TicketType.objects.first().pk})
        t = Ticket.objects.get(subject='Staff made')
        self.assertEqual(hook.call_count, 1)
        view_call.assert_not_called()
        self.assertDue(t, self.p2)

    def test_connect_incident_and_alert_policy_do_not_reapply(self):
        """The four paths that used to call apply_due_dates after the insert
        (staff form, alert policy, workflow tickets, Connect incidents) rely on
        the insert now; none of their modules calls it on create any more."""
        import inspect

        from connect import incidents
        from psa.routing import alert_policy
        self.assertNotIn('apply_due_dates', inspect.getsource(incidents._create_ticket))
        self.assertNotIn('apply_due_dates', inspect.getsource(alert_policy._create_ticket))
