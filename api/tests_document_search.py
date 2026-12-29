"""117.177: the REST document search matches only what the caller may read."""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from accounts.models import Membership, Role
from core.models import Organization
from docs.models import Document
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

BODY = 'Public intro.\n\n:::internal\nBreakglassword is tangerine\n:::\n\nPublic end.'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DocumentSearchTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Search Co', slug='search-co')
        self.tech = _make_msp_tech(User.objects.create_user('ds-tech', 't@x.test', 'pw'))
        self.ed = User.objects.create_user('ds-ed', 'e@x.test', 'pw')
        for user, role in ((self.tech, Role.OWNER), (self.ed, Role.EDITOR)):
            Membership.objects.create(user=user, organization=self.org, role=role, is_active=True)
        Document.objects.create(organization=self.org, title='Guide', slug='guide', body=BODY, created_by=self.tech,
                                content_type='markdown', is_published=True, is_draft=False, is_client_visible=True)

    def count(self, user, search):
        self.client.force_login(user)
        r = self.client.get('/api/documents/', {'search': search})
        self.assertEqual(r.status_code, 200)
        return r.json()['count']

    def test_customer_cannot_probe_an_internal_block(self):
        self.assertEqual(self.count(self.ed, 'Public'), 1)
        self.assertEqual(self.count(self.ed, 'Guide intro'), 1)
        self.assertEqual(self.count(self.ed, 'tangerine'), 0)
        self.assertEqual(self.count(self.ed, 'Public tang'), 0)

    def test_staff_still_find_it(self):
        self.assertEqual(self.count(self.tech, 'tangerine'), 1)
