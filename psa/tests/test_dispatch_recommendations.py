"""Phase 114.9 — dispatch recommendations weigh the customer's technician
preferences and the ticket's SLA, and preferences are set per customer on the
PSA settings page (superuser, audited)."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from psa.models import CustomerTechnicianPreference as Pref, Ticket
from psa.routing.tests import _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from psa.tests.test_dispatch_shifts_geo import _ticket
from resourcing.views import RankingFacts, rank_techs_for_ticket, sla_urgency


def _by_user(ranking):
    return {r['user'].pk: r for r in ranking}


class RankingTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Rec Co', slug='rec-co')
        cls.a = _tech('rec-a')
        cls.b = _tech('rec-b')
        cls.c = _tech('rec-c')

    def setUp(self):
        self.ticket = _ticket(self.org, subject='Plain job')
        # A ticket without deadlines (new ones get the priority SLA on create, 93.3).
        Ticket.objects.filter(pk=self.ticket.pk).update(first_response_due_at=None, resolution_due_at=None)
        self.ticket.refresh_from_db()

    def test_preferred_ranks_higher_and_avoided_last(self):
        base = _by_user(rank_techs_for_ticket(self.ticket))
        Pref.objects.create(organization=self.org, technician=self.a, kind=Pref.KIND_PREFERRED)
        Pref.objects.create(organization=self.org, technician=self.b, kind=Pref.KIND_AVOID)
        ranking = rank_techs_for_ticket(self.ticket)
        rows = _by_user(ranking)
        self.assertEqual(rows[self.a.pk]['score'], base[self.a.pk]['score'] + 40)
        self.assertEqual(rows[self.a.pk]['reasons'][0], 'preferred by the customer')
        self.assertEqual(rows[self.b.pk]['score'], base[self.b.pk]['score'] - 100)
        self.assertEqual(rows[self.b.pk]['reasons'][0], 'customer asked for someone else')
        self.assertEqual(rows[self.c.pk]['score'], base[self.c.pk]['score'])
        self.assertEqual(ranking[-1]['user'], self.b)

    def test_preferences_of_another_customer_do_not_count(self):
        other = Organization.objects.create(name='Other Rec', slug='other-rec')
        Pref.objects.create(organization=other, technician=self.a, kind=Pref.KIND_PREFERRED)
        rows = _by_user(rank_techs_for_ticket(self.ticket))
        self.assertNotIn('preferred by the customer', rows[self.a.pk]['reasons'])

    def test_sla_urgency(self):
        now = timezone.now()
        self.assertEqual(sla_urgency(self.ticket, now), '')
        self.ticket.resolution_due_at = now - timedelta(minutes=5)
        self.assertEqual(sla_urgency(self.ticket, now), 'SLA overdue')
        self.ticket.resolution_due_at = now + timedelta(hours=1)
        self.assertEqual(sla_urgency(self.ticket, now), 'SLA due within 2 h')
        # Same two-hour at-risk window as the ticket list and the dispatch tabs.
        self.ticket.resolution_due_at = now + timedelta(hours=3)
        self.assertEqual(sla_urgency(self.ticket, now), '')
        self.ticket.resolution_due_at = now + timedelta(hours=8)
        self.assertEqual(sla_urgency(self.ticket, now), '')
        # The first-response target counts only until the first response.
        self.ticket.first_response_due_at = now - timedelta(minutes=1)
        self.assertEqual(sla_urgency(self.ticket, now), 'SLA overdue')
        self.ticket.first_response_at = now - timedelta(minutes=30)
        self.assertEqual(sla_urgency(self.ticket, now), '')
        # A paused SLA is not urgent.
        self.ticket.resolution_due_at = now - timedelta(minutes=5)
        self.ticket.sla_paused_at = now
        self.assertEqual(sla_urgency(self.ticket, now), '')

    def test_urgent_ticket_weighs_who_is_working_now(self):
        base = _by_user(rank_techs_for_ticket(self.ticket))
        self.ticket.resolution_due_at = timezone.now() - timedelta(minutes=10)
        self.ticket.save(update_fields=['resolution_due_at'])
        rows = _by_user(rank_techs_for_ticket(self.ticket))
        for uid, row in rows.items():
            expected = 20 if row['available_now'] else -20
            self.assertEqual(row['score'], base[uid]['score'] + expected)
            self.assertTrue(row['reasons'][0].startswith('SLA overdue: '))

    def test_shared_facts_give_the_same_ranking(self):
        Pref.objects.create(organization=self.org, technician=self.a, kind=Pref.KIND_PREFERRED)
        Pref.objects.create(organization=self.org, technician=self.c, kind=Pref.KIND_AVOID)
        self.ticket.resolution_due_at = timezone.now() + timedelta(hours=1)
        self.ticket.save(update_fields=['resolution_due_at'])
        facts = RankingFacts()
        flat = lambda rs: [(r['user'].pk, r['score'], r['reasons'], r['available_now']) for r in rs]  # noqa: E731
        self.assertEqual(flat(rank_techs_for_ticket(self.ticket, facts=facts)),
                         flat(rank_techs_for_ticket(self.ticket)))

    def test_facts_read_preferences_in_one_query(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                RankingFacts()
            return len(ctx.captured_queries)
        before = count()
        for i in range(6):
            o = Organization.objects.create(name=f'Pref {i}', slug=f'pref-{i}')
            Pref.objects.create(organization=o, technician=self.a, kind=Pref.KIND_PREFERRED)
        self.assertEqual(count(), before)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PreferenceSettingsTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Pref Co', slug='pref-co')
        cls.admin = User.objects.create_superuser('pref-admin', 'p@msp.example', 'pw')
        cls.a = _tech('pref-a')
        cls.b = _tech('pref-b')
        cls.customer = User.objects.create_user('pref-cust', 'c@pref.example', 'pw')
        cls.url = reverse('psa:client_settings')

    def _login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def test_page_lists_technicians(self):
        self._login(self.admin)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="technician-preferences"')
        self.assertContains(r, f'value="{self.a.pk}"')
        self.assertNotContains(r, f'value="{self.customer.pk}"')

    def test_save_replace_and_audit(self):
        self._login(self.admin)
        r = self.client.post(self.url, {'section': 'technicians', 'preferred': [self.a.pk], 'avoid': [self.b.pk]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(dict(Pref.objects.filter(organization=self.org).values_list('technician_id', 'kind')),
                         {self.a.pk: 'preferred', self.b.pk: 'avoid'})
        log = AuditLog.objects.filter(object_type='psa.CustomerTechnicianPreference').latest('pk')
        self.assertIn('preferred pref-a', log.description)
        self.assertIn('avoid pref-b', log.description)
        # Saving again replaces the lists.
        self.client.post(self.url, {'section': 'technicians', 'preferred': [self.b.pk]})
        self.assertEqual(dict(Pref.objects.filter(organization=self.org).values_list('technician_id', 'kind')),
                         {self.b.pk: 'preferred'})

    def test_both_lists_refused_and_non_technicians_ignored(self):
        self._login(self.admin)
        self.client.post(self.url, {'section': 'technicians', 'preferred': [self.a.pk], 'avoid': [self.a.pk]})
        self.assertFalse(Pref.objects.exists())
        self.client.post(self.url, {'section': 'technicians', 'preferred': [self.customer.pk, 'x']})
        self.assertFalse(Pref.objects.exists())

    def test_saving_preferences_leaves_the_switches_alone(self):
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.create(organization=self.org, portal_enabled=True)
        self._login(self.admin)
        self.client.post(self.url, {'section': 'technicians', 'preferred': [self.a.pk]})
        self.assertTrue(ClientPSASettings.objects.get(organization=self.org).portal_enabled)

    def test_non_superuser_refused(self):
        self._login(_tech('pref-plain'))
        r = self.client.post(self.url, {'section': 'technicians', 'preferred': [self.a.pk]})
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertFalse(Pref.objects.exists())
