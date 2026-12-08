"""Tickets for missing critical documentation (Phase 116.22)."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization, Tag
from docs.models import Document
from psa.models import Ticket, TicketStatus
from readiness import tickets
from readiness.models import DocumentationStandard, MissingDocumentationTicket, StandardException
from readiness.models import StandardRequirement as R
from readiness.params import validate_params

from .tests import TEST_MIDDLEWARE

PSA_ON = mock.patch('psa.feature_flags.is_psa_enabled', return_value=True)


def make_standard(open_tickets=True, critical=True, name='DR plan'):
    std = DocumentationStandard.objects.create(name=name, open_tickets=open_tickets)
    R.objects.create(standard=std, title='Disaster recovery plan', kind=R.KIND_DOCUMENT_EXISTS,
                     params=validate_params(R.KIND_DOCUMENT_EXISTS, {'tag': 'dr'}), is_critical=critical)
    R.objects.create(standard=std, title='Network diagram', kind=R.KIND_DOCUMENT_EXISTS,
                     params=validate_params(R.KIND_DOCUMENT_EXISTS, {'tag': 'net'}))
    return std


class MissingDocTicketTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('psa_seed_defaults', verbosity=0)
        cls.org = Organization.objects.create(name='Acme MDT', slug='acme-mdt')

    def run_tickets(self, **kw):
        with PSA_ON:
            return tickets.run(orgs=[self.org], **kw)

    def test_opens_one_internal_ticket_listing_critical_requirements(self):
        std = make_standard()
        s = self.run_tickets()
        self.assertEqual(len(s.opened), 1)
        row = MissingDocumentationTicket.objects.get()
        t = row.ticket
        self.assertEqual((t.organization, t.source, t.visibility, t.client_can_view),
                         (self.org, 'readiness', 'staff', False))
        self.assertIn('Missing documentation: DR plan (1 critical)', t.subject)
        self.assertIn('Disaster recovery plan', t.description)
        self.assertNotIn('Network diagram', t.description)   # not critical
        self.assertIn(reverse('readiness:org_readiness', args=[self.org.pk]), t.description)
        self.assertEqual(row.standard, std)
        self.assertEqual(row.requirement_ids, [std.requirements.get(is_critical=True).pk])

    def test_no_second_ticket_while_open(self):
        make_standard()
        self.run_tickets()
        s = self.run_tickets()
        self.assertEqual((len(s.opened), s.already_open), (0, 1))
        self.assertEqual(Ticket.objects.filter(source='readiness').count(), 1)

    def test_reopens_after_closed_ticket_and_wait(self):
        make_standard()
        self.run_tickets()
        row = MissingDocumentationTicket.objects.get()
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        Ticket.objects.filter(pk=row.ticket_id).update(status=closed)
        s = self.run_tickets()
        self.assertEqual((len(s.opened), s.waiting), (0, 1))
        later = timezone.now() + timedelta(days=tickets.REOPEN_AFTER_DAYS + 1)
        s = self.run_tickets(now=later)
        self.assertEqual(len(s.opened), 1)
        self.assertEqual(MissingDocumentationTicket.objects.count(), 2)

    def test_met_excepted_or_not_opted_in_opens_nothing(self):
        make_standard(open_tickets=False, name='Off')
        make_standard(critical=False, name='No critical')
        self.assertEqual(len(self.run_tickets().opened), 0)
        std = make_standard(name='Excepted')
        StandardException.objects.create(standard=std, organization=self.org,
                                          requirement=std.requirements.get(is_critical=True), reason='n/a')
        self.assertEqual(len(self.run_tickets().opened), 0)
        std.delete()
        make_standard(name='Met')
        doc = Document.objects.create(organization=self.org, title='DR', body='x')
        doc.tags.add(Tag.objects.create(organization=self.org, slug='dr', name='dr'))
        self.assertEqual(len(self.run_tickets().opened), 0)
        self.assertFalse(Ticket.objects.filter(source='readiness').exists())

    def test_psa_off_does_nothing(self):
        make_standard()
        with mock.patch('psa.feature_flags.is_psa_enabled', return_value=False):
            s = tickets.run(orgs=[self.org])
        self.assertEqual(s.skipped_reason, 'PSA is off.')
        self.assertFalse(Ticket.objects.exists())

    def test_customer_with_outside_psa_is_skipped(self):
        make_standard()
        with mock.patch('psa.feature_flags.client_has_external_psa', return_value=True):
            s = self.run_tickets()
        self.assertEqual((s.customers, len(s.opened)), (0, 0))

    def test_command_and_scheduler_wiring(self):
        from core.feature_gates import TASK_SWITCHES
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertEqual(TASK_SWITCHES['readiness_missing_doc_tickets'], 'psa_enabled')
        self.assertEqual(COMMAND_TASKS['readiness_missing_doc_tickets'][0], 'readiness_missing_doc_tickets')
        self.assertIn('readiness_missing_doc_tickets', dict(ScheduledTask.TASK_TYPES))
        make_standard()
        out = StringIO()
        with PSA_ON:
            call_command('readiness_missing_doc_tickets', stdout=out)
        self.assertIn('ticket(s) opened', out.getvalue())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MissingDocTicketFormTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('mdt_admin', 'a@x.com', 'pw')
        self.client.force_login(self.user)

    def test_form_saves_open_tickets_and_critical(self):
        resp = self.client.post(reverse('readiness:standard_create'), {
            'name': 'Critical docs', 'scope': 'all', 'is_active': 'on', 'open_tickets': 'on',
            'req-TOTAL_FORMS': '1', 'req-INITIAL_FORMS': '0', 'req-MIN_NUM_FORMS': '0',
            'req-MAX_NUM_FORMS': '1000',
            'req-0-title': 'DR plan', 'req-0-kind': R.KIND_DOCUMENT_EXISTS, 'req-0-weight': '1',
            'req-0-order': '0', 'req-0-is_critical': 'on', 'req-0-p_tag': 'dr',
        })
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and resp.context['formset'].errors)
        std = DocumentationStandard.objects.get(name='Critical docs')
        self.assertTrue(std.open_tickets)
        self.assertTrue(std.requirements.get().is_critical)
        page = self.client.get(reverse('readiness:standard_edit', args=[std.pk]))
        self.assertContains(page, 'name="open_tickets"')
        self.assertContains(page, 'name="req-0-is_critical"')
