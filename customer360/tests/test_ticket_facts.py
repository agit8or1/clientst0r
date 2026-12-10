"""116.40 Customer 360 facts on the ticket: source, last verification and
freshness per value, stale values never shown as current, permissions and
customer scope, "not collected" lines, and nothing on the ticket page itself."""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from customer360 import ticket_facts, verification
from customer360.models import CustomerDomain, CustomerProfile, HostingService
from integrations.models import M365Connection
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

SECRET = 'GLOBEX-FACTS-ONLY'


def _scoped_tech(username, orgs, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@msp.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    for org in orgs:
        profile.scope_organizations.add(org)
        Membership.objects.create(user=user, organization=org, role=role, is_active=True)
    return user


def _ticket(org, subject='Website down'):
    return Ticket.objects.create(organization=org, subject=subject, queue=Queue.objects.first(),
                                 status=TicketStatus.objects.first(), priority=TicketPriority.objects.first(),
                                 ticket_type=TicketType.objects.first())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketFactsTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Acme Facts', slug='acme-facts')
        cls.other = Organization.objects.create(name='Globex Facts', slug='globex-facts')
        _enable_psa_for(cls.org)
        _enable_psa_for(cls.other)
        cls.tech = _scoped_tech('facts-tech', [cls.org])
        cls.outsider = _scoped_tech('facts-outsider', [cls.other])
        cls.customer = User.objects.create_user('facts-cust', 'cust@acme.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER, is_active=True)
        now = timezone.now()
        cls.domain = CustomerDomain.objects.create(
            organization=cls.org, name='acme-facts.example', registrar='Example Registrar Inc',
            dns_host='Example DNS', website_host='Example Web', expires_on=date.today() + timedelta(days=20),
            auto_renew=False, discovery_enabled=True, last_discovery_ok_at=now - timedelta(days=10),
            last_discovery_at=now - timedelta(days=10))
        CustomerDomain.objects.create(organization=cls.other, name='globex-facts.example', registrar=SECRET)
        cls.fresh_host = HostingService.objects.create(organization=cls.org, name='Shop VPS', service_type='vps')
        cls.stale_host = HostingService.objects.create(organization=cls.org, name='Old shared', service_type='shared')
        CustomerProfile.objects.create(organization=cls.org, dba='Acme Smiles')
        cls.ticket = _ticket(cls.org)
        cls.other_ticket = _ticket(cls.other, f'{SECRET} ticket')

    def _get(self, user, ticket=None):
        self.client.force_login(user)
        return self.client.get(reverse('customer360:ticket_facts', args=[(ticket or self.ticket).ticket_number]))

    def test_values_carry_source_and_freshness(self):
        verification.verify(self.fresh_host, self.tech, source='manual')
        verification.verify(self.stale_host, self.tech, source='manual', frequency_days=30,
                            when=timezone.now() - timedelta(days=90))
        r = self._get(self.tech)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Example Registrar Inc', html)
        self.assertIn('Example DNS', html)
        self.assertIn('Acme Smiles', html)
        self.assertIn('no auto-renew', html)
        self.assertIn('Discovered (RDAP / public DNS)', html)
        # Discovery 10 days old and a lapsed verification: Stale, never Current.
        self.assertGreaterEqual(html.count('data-fresh="stale"'), 2)
        self.assertIn('data-fresh="verified"', html)
        self.assertIn('Renewals in the next 120 days', html)
        self.assertNotIn(SECRET, html)
        self.assertIn(reverse('accounts:organization_detail', args=[self.org.pk]), html)

    def test_freshness_from_verification(self):
        info = verification.verification_for(self.fresh_host)
        f = ticket_facts.from_verification(info)
        self.assertEqual(f.label, 'Not verified')
        verification.verify(self.fresh_host, self.tech, source='manual')
        f = ticket_facts.from_verification(verification.verification_for(self.fresh_host))
        self.assertEqual((f.label, f.stale), ('Verified', False))

    def test_secure_score_stale_after_a_week(self):
        conn = M365Connection(organization=self.org, name='Acme 365', tenant_id='t-1',
                              last_sync_at=timezone.now() - timedelta(days=12), last_sync_status='ok',
                              cached_data={'secure_score': {'currentScore': 42, 'maxScore': 84,
                                                            'createdDateTime': '2026-11-28T00:00:00Z'}})
        conn.save()
        req = type('R', (), {'user': User.objects.create_superuser('facts-su', 's@x.test', 'pw')})()
        out = ticket_facts._secure_score(req, self.org, timezone.now())
        self.assertEqual(len(out['rows']), 1)
        self.assertTrue(out['rows'][0]['fresh'].stale)
        self.assertEqual(out['rows'][0]['pct'], 50.0)

    def test_not_collected_lines(self):
        empty = Organization.objects.create(name='Empty Facts', slug='empty-facts')
        _enable_psa_for(empty)
        self.tech.profile.scope_organizations.add(empty)
        Membership.objects.create(user=self.tech, organization=empty, role=Role.OWNER, is_active=True)
        html = self._get(self.tech, _ticket(empty)).content.decode()
        self.assertIn('Not collected', html)
        self.assertIn('Full Customer 360 profile', html)

    def test_out_of_scope_and_customers_get_404(self):
        self.assertEqual(self._get(self.outsider).status_code, 404)
        self.assertEqual(self._get(self.tech, self.other_ticket).status_code, 404)
        self.assertEqual(self._get(self.customer).status_code, 404)

    def test_ticket_page_has_the_lazy_card(self):
        self.client.force_login(self.tech)
        html = self.client.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number])).content.decode()
        self.assertIn('id="ticket-c360-card"', html)
        self.assertIn(reverse('customer360:ticket_facts', args=[self.ticket.ticket_number]), html)
        self.assertNotIn('Example Registrar Inc', html)   # loaded afterwards, not on the page
