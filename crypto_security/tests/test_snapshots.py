from django.test import TestCase, override_settings

from crypto_security import jobs, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import ScopeSwitch, Snapshot, SnapshotContent
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SnapshotTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)

    def put(self, name, state='enabled', component='Tunnel'):
        store(self.org, [Fact('vpn', name, 'signature', state, 'high', self.asset, component,
                              source_record='row 7')], source='import')

    def taken(self):
        snapshots.assess(self.org)
        return Snapshot.objects.first()

    def test_unchanged_content_is_stored_once(self):
        self.put('RSA-1024')
        first, second = self.taken(), self.taken()
        self.assertEqual((first.content_id, SnapshotContent.objects.count()), (second.content_id, 1))
        self.assertEqual(snapshots.compare(first, second),
                         {'added': [], 'removed': [], 'changed': [], 'policy_changed': False})
        self.assertNotIn('row 7', str(first.content.rows))

    def test_comparison(self):
        self.put('RSA-1024')
        self.put('RSA-1024', component='Portal')
        old = self.taken()
        self.put('RSA-1024', 'disabled')
        self.put('ML-DSA-65')
        self.asset.delete()                         # history must not follow the asset
        got = snapshots.compare(old, self.taken())
        self.assertEqual([row['algorithm'] for row in got['added']], ['ML-DSA-65'])
        self.assertEqual([(r['component'], r['changes'][0]) for r in got['changed']], [('Tunnel', ('Enabled', 'Disabled'))])
        self.assertEqual(snapshots.compare(Snapshot.objects.first(), old)['removed'][0]['algorithm'], 'ML-DSA-65')
        self.assertEqual(old.figures['findings']['high'] + old.figures['findings']['critical'], 1)

    def test_another_policy_is_said(self):
        self.put('RSA-2048')
        old = self.taken()
        Snapshot.objects.filter(pk=old.pk).update(profile_version='1999')
        old.refresh_from_db()
        self.assertTrue(snapshots.compare(old, self.taken())['policy_changed'])

    def test_scheduled_run_takes_one(self):
        jobs.assess_due()
        jobs.assess_due()
        self.assertEqual(Snapshot.objects.count(), 1)

    def test_pages(self):
        self.put('RSA-1024')
        old = self.taken()
        self.put('RSA-1024', 'disabled')
        new = self.taken()
        self.assertContains(self.client.get(self.url('history', self.org.pk)), 'Left to migrate')
        page = self.url('compare', self.org.pk)
        self.assertContains(self.client.get(page, {'from': new.pk, 'to': old.pk}), 'Enabled to Disabled')
        ScopeSwitch.objects.create(organization=self.other, enabled=True)
        snapshots.assess(self.other)
        theirs = Snapshot.objects.get(organization=self.other).pk
        for value in (theirs, '', 'x', '9' * 40, '²'):
            self.assertEqual(self.client.get(page, {'from': value, 'to': new.pk}).status_code, 404, value)
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('history', self.org.pk)).status_code, 404)
