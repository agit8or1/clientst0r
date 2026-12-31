"""117.185: an address on a look-alike domain is a different person, also on
MariaDB, whose usual collation ignores accents."""
from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import Membership, Role
from assets.models import Contact
from core.address_match import ascii_lower, same_address
from core.models import Organization
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import _setup_seed
from psa.visibility import user_can_view_ticket


class LookAlikeAddressTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.org = Organization.objects.create(name='Acme', slug='acme-look')
        self.contact = Contact.objects.create(organization=self.org, first_name='Carol', email='Carol@acme.test')

    def ticket(self, **who):
        return Ticket.objects.create(
            organization=self.org, subject='HR case', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.first(), visibility='client', client_can_view=True, **who)

    def member(self, name, address):
        user = User.objects.create_user(name, address, 'pw')
        Membership.objects.create(user=user, organization=self.org, role=Role.READONLY, is_active=True)
        return user

    def test_only_the_same_address_opens_the_ticket(self):
        tickets = [self.ticket(requester_email='Carol@acme.test'), self.ticket(contact=self.contact)]
        carol = self.member('carol', 'carol@ACME.test')
        others = [self.member('m1', 'carol@acme.tést'), self.member('m2', 'cárol@acme.test'),
                  self.member('m3', 'ｃarol@acme.test')]
        for ticket in tickets:
            self.assertTrue(user_can_view_ticket(carol, ticket))
            for other in others:
                with self.subTest(other.email):
                    self.assertFalse(user_can_view_ticket(other, ticket))

    def test_lookup(self):
        def found(address):
            return Contact.objects.filter(same_address('email', address)).count()
        self.assertEqual(found('CAROL@acme.TEST'), 1)
        for address in ('carol@acme.tést', 'carol_acme.test', 'c%', '', None):
            with self.subTest(address):
                self.assertEqual(found(address), 0)

    def test_other_letters_never_become_ascii(self):
        self.assertEqual(ascii_lower(' MAR\u212a@Acme.test '), 'mar\u212a@acme.test')
