import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import safe_http
from crypto_security import findings, policies, sources, switches
from crypto_security.engine import policy, taxonomy
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoSecuritySettings,
    Finding,
    ScopeSwitch,
    SourceCheck,
)
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

TODAY = date(2026, 12, 31)


class RegionalPolicyTests(SimpleTestCase):
    def judge(self, key, name, purpose, on=TODAY):
        data = policies._bundled(key)
        algorithm = taxonomy.normalize(name)
        return policy.evaluate(policy.load_profile(data), algorithm, purpose, 'enabled', on)

    def status(self, *args, **kwargs):
        return self.judge(*args, **kwargs).outcome

    def test_every_rule_names_a_known_algorithm(self):
        known = {a.key for a in taxonomy.all_algorithms()}
        for key in policies.BUNDLED:
            for rule in policies._bundled(key)['rules']:
                self.assertLessEqual(set(rule['match']['keys']), known, rule['id'])

    def test_germany_asks_for_3000_bits_and_curves_of_384(self):
        self.assertEqual(self.status('bsi', 'RSA-2048', 'signature'), 'deprecated')
        self.assertEqual(self.status('bsi', 'RSA-3072', 'signature'), 'compliant')
        self.assertEqual(self.status('bsi', 'P-256', 'signature'), 'deprecated')
        self.assertEqual(self.status('bsi', 'brainpoolP384r1', 'signature'), 'compliant')
        self.assertEqual(self.status('bsi', 'P-384', 'key_establishment', on=date(2032, 1, 1)), 'deprecated')
        self.assertEqual(self.status('bsi', 'P-384', 'key_establishment', on=date(2031, 12, 31)), 'compliant')

    def test_the_uk_still_accepts_p256(self):
        self.assertEqual(self.status('ncsc', 'P-256', 'signature'), 'compliant')
        self.assertEqual(self.status('ncsc', 'P-256', 'signature', on=date(2035, 1, 1)), 'deprecated')

    def test_what_a_source_does_not_name_is_not_judged(self):
        for key in ('bsi', 'ncsc'):
            self.assertEqual(self.judge(key, 'X25519', 'key_establishment').rule_id, '')


class DigestTests(SimpleTestCase):
    def test_scripts_and_spacing_do_not_count_as_a_change(self):
        one = sources.digest(b'<p>Use  AES</p><script>nonce=1</script>', 'text/html')
        self.assertEqual(one, sources.digest(b'<p>Use AES</p>\n<script>nonce=2</script>', 'text/html'))
        self.assertNotEqual(one, sources.digest(b'<p>Use RSA</p>', 'text/html'))

    def test_an_empty_page_is_not_an_answer(self):
        with self.assertRaises(safe_http.FetchError):
            sources.digest(b'<script>x</script>', 'text/html')

    def test_every_source_is_https_on_a_listed_host(self):
        for url in sources.titles():
            self.assertEqual(urlsplit(url).scheme, 'https')
            self.assertIn(urlsplit(url).hostname, sources.HOSTS)


def page(text):
    """What the guarded download returns, without a network."""
    def fetch(url, **kwargs):
        folder = tempfile.mkdtemp()
        path = Path(folder, 'body')
        path.write_text(text)
        return safe_http.DownloadResult(url=url, status_code=200, content_type='text/html', path=str(path), directory=folder)
    return mock.patch('core.safe_http.download_to_file', side_effect=fetch)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SourceCheckTests(TestCase):
    url = PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.client.force_login(self.root)
        self.address = next(iter(sources.titles()))

    def allow(self, on=True):
        row = CryptoSecuritySettings.get()
        row.standards_updates_enabled = on
        row.save()

    def test_nothing_is_read_unless_switched_on_or_during_a_stop(self):
        self.allow(False)
        with page('x') as fetch:
            self.assertEqual(sources.run_due(), 0)
            self.allow()
            CryptoSecuritySettings.objects.update(suspended_at=timezone.now())
            self.assertEqual(sources.run_due(), 0)
        fetch.assert_not_called()

    def test_a_few_pages_a_run_and_each_once_a_week(self):
        self.allow()
        total, now = len(sources.titles()), timezone.now()
        with page('x') as fetch:
            while sources.run_due(now):
                pass
            self.assertEqual(fetch.call_count, total)
            self.assertEqual(sources.run_due(now + timedelta(days=8)), sources.PER_RUN)
        self.assertEqual(fetch.call_args.kwargs['allowed_hosts'], sources.HOSTS)

    def test_a_change_waits_for_a_person_and_changes_no_policy(self):
        policies.sync()
        before = policies.active('nist').version
        with page('old'):
            self.assertEqual(sources.check(self.address).status, SourceCheck.SAME)
        with page('new'):
            row = sources.check(self.address)
            self.assertEqual(row.status, SourceCheck.CHANGED)
            self.assertEqual(sources.check(self.address).status, SourceCheck.CHANGED)
        with mock.patch('core.safe_http.download_to_file', side_effect=safe_http.DownloadError('down')):
            self.assertEqual(sources.check(self.address).status, SourceCheck.CHANGED)
        self.assertEqual(policies.active('nist').version, before)
        self.assertContains(self.client.get(self.url('policies')), 'Changed, please read it')
        self.client.post(self.url('policies'), {'action': 'seen', 'source': row.pk})
        row.refresh_from_db()
        self.assertEqual((row.status, row.seen_by), (SourceCheck.SAME, self.root))

    def test_a_page_that_cannot_be_read_says_so(self):
        with mock.patch('core.safe_http.download_to_file', side_effect=safe_http.DownloadError('403', status_code=403)):
            row = sources.check(self.address)
        self.assertEqual((row.status, row.read_at), (SourceCheck.FAILED, None))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SiteTests(TestCase):
    url = PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)
        cls.site = Location.objects.create(organization=cls.org, name='Branch office')
        cls.foreign = Location.objects.create(organization=cls.other, name='Not theirs')

    def setUp(self):
        turn_on(self.org)
        self.client.force_login(self.root)

    def test_a_site_goes_off_and_on_again(self):
        page = self.url('customer_sites', self.org.pk)
        self.assertContains(self.client.get(page), 'Branch office')
        self.assertNotContains(self.client.get(page), 'Not theirs')
        with mock.patch('customer360.sites.site_asset_ids', return_value={self.asset.pk: 'here'}):
            self.client.post(page, {'site': self.site.pk, 'enabled': '0'})
            self.assertEqual(switches.switched_off_asset_ids(self.org.pk), {self.asset.pk})
            self.client.post(page, {'site': self.site.pk, 'enabled': '1'})
            self.assertEqual(switches.switched_off_asset_ids(self.org.pk), set())
        self.assertTrue(switches.scope_enabled(self.org.pk))

    def test_a_site_of_another_customer_is_not_found(self):
        page = self.url('customer_sites', self.org.pk)
        self.assertEqual(self.client.post(page, {'site': self.foreign.pk, 'enabled': '0'}).status_code, 404)
        self.assertFalse(ScopeSwitch.objects.exclude(site_key=0).exists())
        self.client.force_login(self.plain)
        self.assertIn(self.client.get(page).status_code, (403, 404))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BulkTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        store(self.org, [Fact('vpn', name, 'signature', 'enabled', 'high', self.asset, name) for name in ('DSA', 'P-256')],
              source='import')
        findings.refresh(self.org)
        self.client.force_login(self.root)
        self.numbers = list(Finding.objects.filter(organization=self.org).values_list('number', flat=True))
        self.assertGreater(len(self.numbers), 1)

    def send(self, **data):
        return self.client.post(self.url('finding_bulk', self.org.pk), {'finding': self.numbers, **data}, follow=True)

    def states(self):
        return set(Finding.objects.values_list('status', 'assignee'))

    def test_state_and_person_for_all_chosen(self):
        self.assertContains(self.client.get(self.url('finding_list', self.org.pk)), 'Change the chosen findings')
        self.send(status='deferred', note='After the move', assignee=self.root.pk)
        self.assertEqual(self.states(), {('deferred', self.root.pk)})
        self.send(assignee='nobody')
        self.assertEqual(self.states(), {('deferred', None)})

    def test_one_refusal_changes_nothing(self):
        before = self.states()
        self.assertContains(self.send(status='deferred'), 'Nothing was changed')
        Finding.objects.filter(number=self.numbers[-1]).update(status='accepted_risk')
        before = self.states()
        self.assertContains(self.send(status='deferred', note='x'), 'Nothing was changed')
        self.assertEqual(self.states(), before)

    def test_resolved_is_never_set_by_hand_and_strangers_are_refused(self):
        before = self.states()
        self.send(status='resolved')
        self.assertEqual(self.states(), before)
        self.client.force_login(self.plain)
        self.assertIn(self.send(status='deferred', note='x').status_code, (403, 404))
        self.assertEqual(self.states(), before)
