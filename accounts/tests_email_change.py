"""117.175: an address a user enters for themselves counts once confirmed."""
import re

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class OwnEmailChangeTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.org = Organization.objects.create(name='Mail Co', slug='mail-co')
        self.alice = self._member('mc-alice')
        self.mallory = self._member('mc-mallory')
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='HR case for Alice', description='private', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first(), visibility='client', client_can_view=True,
            requester_email=self.alice.email, created_by=self.alice)
        self.client.force_login(self.mallory)
        session = self.client.session
        session['current_organization_id'] = self.org.pk
        session.save()

    def _member(self, name):
        user = User.objects.create_user(name, f'{name}@mail.test', 'pw')
        Membership.objects.create(user=user, organization=self.org, role=Role.READONLY, is_active=True)
        return user

    def _change(self, address):
        page = self.client.get('/accounts/profile/edit/')
        data = {k: v for k, v in page.context['form'].initial.items() if v is not None}
        for name, field in page.context['form'].fields.items():
            data.setdefault(name, field.initial if field.initial is not None else '')
        data.update(first_name='M', last_name='M', email=address)
        data = {k: v for k, v in data.items() if v is not False and k not in ('background_image', 'avatar')}
        r = self.client.post('/accounts/profile/edit/', data)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        self.mallory.refresh_from_db()

    def _link(self):
        return re.search(r'https?://[^/]+(/accounts/profile/email/\S+)', mail.outbox[-1].body).group(1)

    def test_a_coworkers_address_opens_nothing(self):
        url = f'/psa/t/{self.ticket.ticket_number}/'
        self.assertEqual(self.client.get(url).status_code, 404)
        self._change(self.alice.email)
        self.assertEqual(self.mallory.email, 'mc-mallory@mail.test')
        self.assertEqual(self.client.get(url).status_code, 404)
        # Even with the link, an address of another account is refused.
        self.client.post(self._link())
        self.mallory.refresh_from_db()
        self.assertEqual(self.mallory.email, 'mc-mallory@mail.test')

    def test_the_link_changes_the_address_on_post_only(self):
        self._change('new@mail.test')
        self.assertEqual(mail.outbox[-1].to, ['new@mail.test'])
        link = self._link()
        self.assertContains(self.client.get(link), 'new@mail.test')
        self.mallory.refresh_from_db()
        self.assertEqual(self.mallory.email, 'mc-mallory@mail.test')
        self.client.post(link)
        self.mallory.refresh_from_db()
        self.assertEqual(self.mallory.email, 'new@mail.test')
        self.assertEqual(mail.outbox[-1].to, ['mc-mallory@mail.test'])

    def test_the_link_is_for_its_own_account_and_works_once(self):
        self._change('new@mail.test')
        link = self._link()
        self.client.post(link)
        User.objects.filter(pk=self.mallory.pk).update(email='third@mail.test')
        self.client.post(link)
        self.mallory.refresh_from_db()
        self.assertEqual(self.mallory.email, 'third@mail.test')
        self.client.force_login(self.alice)
        self.client.post(link)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.email, 'mc-alice@mail.test')

    def test_links_are_limited_per_hour(self):
        for i in range(7):
            self._change(f'n{i}@mail.test')
        self.assertEqual(len(mail.outbox), 5)
