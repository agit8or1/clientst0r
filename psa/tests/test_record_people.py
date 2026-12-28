"""117.174: the people a change, problem or release may name are MSP staff and the customer's own members."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa.models import ChangeRequest, ReleaseWindow
from psa.visibility import people_for

from .test_procurement_itil import TEST_MIDDLEWARE, _make_change_ticket, _make_msp_tech, _setup_seed


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RecordPeopleTests(TestCase):
    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.a = Organization.objects.create(name='People A', slug='people-a')
        self.b = Organization.objects.create(name='People B', slug='people-b')
        self.tech = _make_msp_tech(User.objects.create_user('people-tech', 'tech@msp.test', 'pw'))
        self.member_a = self._member('member-a', 'a<b@a.test', self.a)
        self.member_b = self._member('member-b', 'secret@b.test', self.b)
        self.client.force_login(User.objects.create_superuser('people-su', 'su@msp.test', 'pw'))

    def _member(self, name, email, org):
        user = User.objects.create_user(name, email, 'pw')
        Membership.objects.create(user=user, organization=org, role=Role.READONLY, is_active=True)
        return user

    def test_people_for_one_customer(self):
        people = people_for([self.a.pk])
        self.assertIn(self.tech, people)
        self.assertIn(self.member_a, people)
        self.assertNotIn(self.member_b, people)
        self.assertIn(self.member_b, people_for([self.a.pk], keep=[self.member_b.pk, None]))

    def test_change_approvers(self):
        ticket = _make_change_ticket(self.a)
        cr = ChangeRequest.objects.get(ticket=ticket)
        url = reverse('psa:change_request_form', args=[ticket.ticket_number])
        r = self.client.get(url)
        self.assertNotContains(r, 'secret@b.test')
        # The address is text, not a tag.
        self.assertContains(r, 'member-a &lt;a&lt;b@a.test&gt;')
        self.client.post(url, {'risk': cr.risk, 'required_approvers': [self.tech.pk, self.member_b.pk]})
        self.assertEqual(list(cr.required_approvers.all()), [self.tech])

    def test_problem_and_release_forms(self):
        r = self.client.get(reverse('psa:problem_create'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'secret@b.test')
        now = timezone.now()
        window = {'scheduled_start': now, 'scheduled_end': now + timedelta(hours=2)}
        release = ReleaseWindow.objects.create(organization=self.a, title='R', **window)
        url = reverse('psa:release_edit', args=[release.pk])
        self.assertNotContains(self.client.get(url), 'member-b')
        for person, saved in ((self.member_b, None), (self.tech, self.tech)):
            self.client.post(url, {'title': 'R', 'release_manager': person.pk,
                                   'scheduled_start': '2027-01-04T10:00', 'scheduled_end': '2027-01-04T12:00'})
            release.refresh_from_db()
            self.assertEqual(release.release_manager, saved)
