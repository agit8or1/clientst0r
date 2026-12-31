from django.test import TestCase, override_settings

from crypto_security import guide, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    BusinessContext,
    CollectionAuthorization,
    CryptoSecuritySettings,
    ScopeSwitch,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_reports import ReportTests
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GuideTests(TestCase):
    draft, approved, url, technician = PageTests.draft, PageTests.approved, PageTests.url, ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(collection_enabled=False)
        self.client.force_login(self.root)

    def following(self):
        step = guide.setup(self.root, self.org)[2]
        return step.title if step else None

    def test_the_steps_follow_what_is_really_set_up(self):
        self.assertIn('Switch the module on', self.following())
        ScopeSwitch.objects.create(organization=self.org, enabled=True)
        self.assertIn('Allow collecting', self.following())
        CryptoSecuritySettings.objects.update(collection_enabled=True)
        self.assertIn('approve what may be collected', self.following())
        self.approved(all_assets=True)
        self.assertIn('important', self.following())
        BusinessContext.objects.create(organization=self.org, exposure='internet')
        self.assertIn('first inventory', self.following())
        store(self.org, [Fact('vpn', 'AES-256')], source='import')
        self.assertIn('Assess', self.following())
        snapshots.assess(self.org)
        self.assertIsNone(self.following())
        CollectionAuthorization.objects.update(status='revoked')
        self.assertIn('approve what may be collected', self.following())

    def test_every_address_opens(self):
        ScopeSwitch.objects.create(organization=self.org, enabled=True)
        self.assertEqual(self.client.get(self.url('guide', self.org.pk)).status_code, 200)
        steps, found = guide.setup(self.root, self.org)[0], list(guide.tasks(self.root, self.org))
        self.assertEqual(len(found), len(guide.TASKS))
        for url in {step.url for step in steps} | {url for _task, url in found}:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_a_person_gets_only_links_they_can_open(self):
        ScopeSwitch.objects.create(organization=self.org, enabled=True)
        user = self.technician('crypto_view', 'crypto_view_findings')
        self.client.force_login(user)
        urls = {step.url for step in guide.setup(user, self.org)[0]} | {url for _task, url in guide.tasks(user, self.org)}
        for url in urls - {''}:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertContains(self.client.get(self.url('guide', self.org.pk)), 'Someone with more permissions')
        self.assertEqual(self.client.get(self.url('guide', self.other.pk)).status_code, 404)
