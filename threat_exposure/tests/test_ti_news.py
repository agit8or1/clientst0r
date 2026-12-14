"""119.8: security newsfeeds (RSS 2.0 / RSS 1.0 / Atom, metadata only),
HTML sanitisation, deduplication and clustering, CVE linking, non-CVE threat
records (TI- ids) and the generic TAXII 2.1 client.

Fixture tests only: every HTTP exchange is answered by the fake transport of
test_ti_sources from hand-made samples in tests/fixtures/ti/b4/ (synthetic
content); nothing is downloaded. The full path runs: the 119.4 safe client,
the connector, the runner (fetch run, checkpoint), the news store and the
119.9 advisory store."""
import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from core import safe_http
from threat_exposure import http as ti_http
from threat_exposure import jobs
from threat_exposure.feeds import rss, taxii
from threat_exposure.intel import sanitize, store
from threat_exposure.intel.threats_noncve import classify, name_alias
from threat_exposure.models import Advisory, IntelFetchRun, IntelSource, NewsItem, Threat
from threat_exposure.sources import builtin, registry, runner
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.tests.test_ti_sources import fake_http, settings_on

FIX = os.path.join(os.path.dirname(__file__), 'fixtures', 'ti', 'b4')
RSS = {'Content-Type': 'application/rss+xml; charset=utf-8'}
ATOM = {'Content-Type': 'application/atom+xml'}
TAXII = {'Content-Type': 'application/taxii+json;version=2.1'}
COLLECTION = 'https://taxii.example.com/api1/collections/abc/'
OBJECTS = COLLECTION + 'objects/'


def fx(name):
    with open(os.path.join(FIX, name), 'rb') as fh:
        return fh.read()


class Routes(dict):
    """Exact URLs, plus (predicate, response) matchers for URLs with dynamic queries."""

    def __init__(self, exact=None, matchers=()):
        super().__init__(exact or {})
        self.matchers = list(matchers)

    def __missing__(self, url):
        for pred, response in self.matchers:
            if pred(url):
                return response
        raise KeyError(url)


# --- sanitising ---------------------------------------------------------------------------------------------------

class SanitizeTests(SimpleTestCase):
    def test_allowlist_html(self):
        out = sanitize.sanitize_html(
            '<p onclick="steal()" style="x">Hi <a href="javascript:alert(1)">j</a> '
            '<a href="https://e.example.com/a?utm_source=x&b=1" onmouseover="x">ok</a>'
            '<img src="https://t.example.net/p.gif" width="1"><script>bad()</script><style>p{}</style>'
            '<iframe src="https://e.example.com"></iframe><svg><script>x()</script></svg><b>bold<i>open')
        self.assertNotIn('script', out)
        self.assertNotIn('style', out)
        self.assertNotIn('onclick', out)
        self.assertNotIn('<img', out)
        self.assertNotIn('iframe', out)
        self.assertNotIn('javascript', out)
        self.assertNotIn('utm_source', out)
        self.assertIn('<a href="https://e.example.com/a?b=1" rel="noopener noreferrer nofollow" target="_blank">ok</a>',
                      out)
        self.assertTrue(out.endswith('</i></b></p>'))   # unclosed tags closed

    def test_text_strips_everything_and_truncates(self):
        self.assertEqual(sanitize.to_text('&lt;script&gt;alert(1)&lt;/script&gt;Hello <style>x</style>world'),
                         'Hello world')
        self.assertEqual(sanitize.to_text('<!-- c --><p>a</p><p>b</p>\x00‮'), 'a b')
        long = sanitize.to_text('word ' * 300, 100)
        self.assertLessEqual(len(long), 100)
        self.assertTrue(long.endswith('…'))
        self.assertEqual(sanitize.to_text(None), '')
        self.assertEqual(sanitize.to_text(b'<b>x</b>'), 'x')

    def test_urls(self):
        for bad in ('javascript:alert(1)', 'data:text/html,x', '//e.example.com/', '/relative', 'ftp://e.example.com',
                    'https://user:pw@e.example.com/', 'https://e.example.com/a b', 'https://e.example.com:99999/',
                    'https://exa\x00mple.com/', None, 7):
            with self.subTest(url=bad):
                self.assertEqual(sanitize.safe_url(bad), '')
        self.assertEqual(sanitize.safe_url('https://E.example.com/x?fbclid=1&id=2&gclid=3'),
                         'https://e.example.com/x?id=2')
        self.assertEqual(sanitize.canonical_url('http://www.E.example.com/a/?b=2&a=1&utm_x=3#f'),
                         sanitize.canonical_url('https://e.example.com/a?a=1&b=2'))

    def test_cves_and_hostile_size(self):
        self.assertEqual(sanitize.extract_cves('cve-2026-1234 and CVE-2026-1234, CVE-2025-99999'),
                         ['CVE-2026-1234', 'CVE-2025-99999'])
        huge = '<div>' * 100000 + 'x'
        self.assertLessEqual(len(sanitize.sanitize_html(huge)), 20000)
        # Input beyond MAX_INPUT is cut before parsing, so text past it never appears.
        self.assertEqual(sanitize.to_text(huge), '')
        deep = '<div>' * 40000 + 'x'  # under MAX_INPUT: deep nesting is flattened, the text survives
        self.assertLess(len(deep), sanitize.MAX_INPUT)
        self.assertEqual(sanitize.to_text(deep), 'x')


class ClassifyTests(SimpleTestCase):
    def test_categories(self):
        cases = {
            'LockBit ransomware gang hits hospitals': ('campaign', 'ransomware'),
            'New phishing lure abuses calendar invites': ('phishing', 'phishing'),
            'Business email compromise scams target payroll': ('bec', 'bec'),
            'MFA fatigue attacks hit help desks': ('identity', 'mfa_fatigue'),
            'Malicious npm packages steal tokens in supply-chain attack': ('supply_chain', 'supply_chain'),
            'ScreenConnect servers abused in attacks': ('rmm_compromise', 'rmm_compromise'),
            'Malicious Chrome extensions hijack sessions': ('browser_extension', 'browser_extension'),
            'Okta discloses support system breach': ('auth_provider_incident', 'auth_provider_incident'),
            'Windows 10 reaches end of support': ('eol', 'end_of_life'),
            'Vendor pulls firmware update': ('update_withdrawn', 'update_withdrawn'),
            'Security update causes boot loops on servers': ('update_defective', 'update_defective'),
            'Agency urges admins to disable legacy authentication': ('config_recommendation', 'config_guidance'),
            'Global outage hits cloud email': ('outage', 'outage'),
        }
        for text, (kind, tag) in cases.items():
            with self.subTest(text=text):
                c = classify(text)
                self.assertEqual(c.kind, kind)
                self.assertIn(tag, c.tags)
        c = classify('Ransomware targets hospitals and schools in Germany and the US')
        self.assertEqual(set(c.industries), {'healthcare', 'education'})
        self.assertEqual(set(c.regions), {'europe', 'north_america'})
        self.assertEqual(classify('Quarterly earnings call').kind, '')
        self.assertEqual(name_alias('Operation  Frozen-Ledger!'), 'name:operation-frozen-ledger')
        self.assertEqual(name_alias('x'), '')


# --- news parsing -------------------------------------------------------------------------------------------------

class NewsParseTests(SimpleTestCase):
    def test_rss_metadata_only(self):
        items, skipped, ttl = rss.parse_feed(fx('news_rss.xml'))
        self.assertEqual(ttl, 60)
        self.assertEqual(skipped, 2)                      # javascript: link, no headline
        self.assertEqual(len(items), 2)                   # the repeated guid is kept once
        vpn = items[0]
        self.assertEqual(vpn['guid'], 'news-7001')
        self.assertEqual(vpn['headline'], 'Critical ExampleVPN flaw CVE-2026-7001 exploited in attacks')
        self.assertEqual(vpn['url'], 'https://news.example.com/2026/12/examplevpn-flaw/?id=7')
        self.assertEqual(vpn['cve_ids'], ['CVE-2026-7001'])
        self.assertNotIn('FULL ARTICLE', vpn['summary'])  # content:encoded is never read
        self.assertNotIn('alert', vpn['summary'])
        self.assertNotIn('pixel', vpn['summary'])
        self.assertNotIn('<', vpn['summary'])
        self.assertLessEqual(len(vpn['summary']), rss.SUMMARY_LIMIT)
        self.assertTrue(vpn['published_at'].startswith('2026-12-11T09:30'))
        self.assertIn('vulnerabilities', vpn['tags'])
        lockbit = items[1]
        self.assertEqual(lockbit['threat_kind'], 'campaign')
        self.assertIn('ransomware', lockbit['tags'])
        self.assertIn('healthcare', lockbit['industries'])

    def test_atom_and_rdf(self):
        items, _s, _t = rss.parse_feed(fx('news_atom.xml'))
        self.assertEqual([i['guid'] for i in items], ['urn:example:other:lockbit-1', 'urn:example:other:vpn'])
        self.assertNotIn('FULL ATOM', items[0]['summary'])
        self.assertEqual(items[0]['summary'], 'Hospitals in Germany report ransomware intrusions.')
        self.assertTrue(items[0]['updated_at'].startswith('2026-12-11T09:45'))
        items, _s, _t = rss.parse_feed(fx('news_rdf.xml'))
        self.assertEqual(items[0]['url'], 'https://rdf.example.com/a')
        self.assertIn('update_withdrawn', items[0]['tags'])

    def test_hostile_and_malformed_feeds_refused(self):
        for name in ('hostile_entities.xml', 'hostile_xxe.xml'):
            with self.subTest(name=name), self.assertRaises(rss.ParseError):
                rss.parse_feed(fx(name))
        for body in (b'', b'<html><body>not a feed</body></html>', b'<rss><channel><item>', b'\xff\xfe junk'):
            with self.subTest(body=body), self.assertRaises(rss.ParseError):
                rss.parse_feed(body)

    def test_item_cap_and_bad_dates(self):
        items = ''.join(f'<item><title>Story {n}</title><link>https://n.example.com/{n}</link>'
                        f'<pubDate>not a date</pubDate></item>' for n in range(rss.MAX_ITEMS + 50))
        parsed, _s, _t = rss.parse_feed(f'<rss version="2.0"><channel>{items}</channel></rss>'.encode())
        self.assertEqual(len(parsed), rss.MAX_ITEMS)
        self.assertEqual(parsed[0]['published_at'], '')
        self.assertIsNone(rss.parse_dt('Fri, 11 Dec 2099 09:30:00 GMT'))   # far future: left empty


# --- the news pipeline --------------------------------------------------------------------------------------------

class _NewsBase(_Base):
    def setUp(self):
        super().setUp()
        safe_http.reset_host_buckets()
        rss.register()   # other modules unregister sinks in tearDown
        self.net = mock.patch.object(ti_http, '_network_allowed', return_value=True)
        self.net.start()

    def tearDown(self):
        self.net.stop()
        super().tearDown()

    def source(self, key, **kw):
        src = builtin.ensure_source(key)
        src.enabled = True
        src.rate_limit_per_minute = 600
        for k, v in kw.items():
            setattr(src, k, v)
        src.save()
        return src

    def run_with(self, src, routes):
        adapter, patch = fake_http(routes)
        with patch:
            run = runner.run_source(src)
        src.refresh_from_db()
        return run, adapter


class NewsStoreTests(_NewsBase):
    def test_ingest_dedup_ttl_and_conditional_get(self):
        src = self.source('news_bleepingcomputer')
        run, adapter = self.run_with(src, {src.url: (200, dict(RSS, ETag='"n1"'), fx('news_rss.xml'))})
        self.assertTrue(run.ok, run.error)
        self.assertEqual((run.records_in, run.records_new, run.records_failed), (2, 2, 2))
        self.assertEqual(adapter.seen[0][1]['User-Agent'].split('/')[0], 'Clientst0r')
        vpn = NewsItem.objects.get(source=src, guid='news-7001')
        self.assertEqual(vpn.cve_ids, ['CVE-2026-7001'])
        self.assertEqual(vpn.cluster_key, 'cve:CVE-2026-7001')
        self.assertIsNone(vpn.threat)                     # news never creates a CVE threat
        self.assertNotIn('FULL ARTICLE', vpn.summary)
        self.assertEqual(src.checkpoint['ttl'], 60)
        # Inside the feed's ttl: no request at all.
        src.last_attempt_at = None
        src.save()
        run, adapter = self.run_with(src, {})
        self.assertTrue(run.ok)
        self.assertEqual(adapter.seen, [])
        self.assertEqual(run.records_in, 0)
        # After the ttl: a conditional GET; 304 stores nothing.
        src.checkpoint['fetched_at'] = (timezone.now() - timedelta(hours=2)).isoformat()
        src.last_attempt_at = None
        src.save()
        run, adapter = self.run_with(src, {src.url: (304, {'ETag': '"n1"'}, b'')})
        self.assertTrue(run.ok)
        self.assertEqual(adapter.seen[0][1].get('If-None-Match'), '"n1"')
        # A full replay is idempotent.
        src.checkpoint = {}
        src.last_attempt_at = None
        src.save()
        run, _a = self.run_with(src, {src.url: (200, RSS, fx('news_rss.xml'))})
        self.assertEqual((run.records_new, run.records_updated), (0, 0))
        self.assertEqual(NewsItem.objects.filter(source=src).count(), 2)

    def test_changed_item_updates_the_row(self):
        src = self.source('news_krebs')
        self.run_with(src, {src.url: (200, RSS, fx('news_rss.xml'))})
        changed = fx('news_rss.xml').replace(b'A ransomware gang is targeting', b'A ransomware crew is targeting')
        src.checkpoint, src.last_attempt_at = {}, None
        src.save()
        run, _a = self.run_with(src, {src.url: (200, RSS, changed)})
        self.assertEqual(run.records_updated, 1)
        self.assertIn('crew', NewsItem.objects.get(source=src, guid__contains='lockbit').summary)

    def test_clustering_cve_linking_and_noncve_promotion(self):
        a = self.source('news_bleepingcomputer')
        b = self.source('news_securityweek')
        self.run_with(a, {a.url: (200, RSS, fx('news_rss.xml'))})
        lockbit_a = NewsItem.objects.get(source=a, guid__contains='lockbit')
        self.assertIsNone(lockbit_a.threat)              # one outlet never creates a threat
        self.assertEqual(Threat.objects.count(), 0)
        run, _ad = self.run_with(b, {b.url: (200, ATOM, fx('news_atom.xml'))})
        self.assertTrue(run.ok, run.error)
        lockbit_a.refresh_from_db()
        lockbit_b = NewsItem.objects.get(source=b, guid='urn:example:other:lockbit-1')
        self.assertEqual(lockbit_a.cluster_key, lockbit_b.cluster_key)
        self.assertIsNotNone(lockbit_a.threat)
        self.assertEqual(lockbit_a.threat_id, lockbit_b.threat_id)
        t = lockbit_a.threat
        self.assertTrue(t.canonical_key.startswith('TI-'))
        self.assertEqual(t.kind, 'campaign')
        self.assertIn('healthcare', t.industries)
        self.assertEqual(t.severity, '')                 # unknown, not low
        # Both CVE stories share one cluster; once the CVE threat exists they are linked.
        vpn = NewsItem.objects.filter(cve_ids__isnull=False, cluster_key='cve:CVE-2026-7001')
        self.assertEqual(vpn.count(), 2)
        cve = Threat.objects.create(canonical_key='CVE-2026-7001', kind='vulnerability')
        self.assertIn(rss.link_pending_news, store._HOOKS)
        self.assertEqual(rss.link_pending_news({cve.pk}), 2)
        self.assertEqual(set(vpn.values_list('threat_id', flat=True)), {cve.pk})
        # A later story naming the CVE is linked at once; replays add no threat.
        before = Threat.objects.count()
        a.checkpoint, a.last_attempt_at = {}, None
        a.save()
        self.run_with(a, {a.url: (200, RSS, fx('news_rss.xml'))})
        self.assertEqual(Threat.objects.count(), before)

    def test_sink_revalidates_records(self):
        from threat_exposure.feeds.base import FeedRecord
        src = self.source('news_krebs')
        recs = [FeedRecord('news', 'g1', {'url': 'javascript:alert(1)', 'headline': 'x'}),
                FeedRecord('news', 'g2', {'url': 'https://k.example.com/a', 'headline': '<script>x</script>'}),
                FeedRecord('news', 'g3', {'url': 'https://k.example.com/b', 'headline': '<b>Real</b> story',
                                          'summary': '<img src=https://t.example.net/p.gif>Text', 'cve_ids': ['nope']})]
        self.assertEqual(rss.store_news(src, recs), (1, 0, 2))
        item = NewsItem.objects.get(guid='g3')
        self.assertEqual((item.headline, item.summary, item.cve_ids), ('Real story', 'Text', []))

    def test_failing_feed_keeps_data_and_is_not_healthy(self):
        from threat_exposure.sources import health
        src = self.source('news_bleepingcomputer')
        self.run_with(src, {src.url: (200, RSS, fx('news_rss.xml'))})
        src.checkpoint, src.last_attempt_at = {}, None
        src.save()
        run, _a = self.run_with(src, {src.url: (200, RSS, fx('hostile_entities.xml'))})
        self.assertFalse(run.ok)
        self.assertIn('refused XML', run.error)
        self.assertEqual(NewsItem.objects.filter(source=src).count(), 2)
        self.assertNotEqual(health.source_health(src, has_fetcher=True).state, health.OK)


# --- TAXII --------------------------------------------------------------------------------------------------------

class TaxiiTests(_NewsBase):
    def taxii_source(self, key='taxii-a', url=COLLECTION, **kw):
        kw.setdefault('auth_mode', 'basic')
        kw.setdefault('credential', 'reader:s3cret-pass-0123')
        return IntelSource.objects.create(key=key, label=key, kind='taxii', url=url, enabled=True,
                                          rate_limit_per_minute=600, checkpoint={'fetcher': 'taxii'}, **kw)

    def first_pass(self, src):
        routes = Routes({OBJECTS + '?limit=1000': (200, TAXII, fx('taxii_page1.json')),
                         OBJECTS + '?limit=1000&next=page-2-token': (200, TAXII, fx('taxii_page2.json'))})
        return self.run_with(src, routes)

    def test_paged_collection_into_threats(self):
        src = self.taxii_source()
        run, adapter = self.first_pass(src)
        self.assertTrue(run.ok, run.error)
        for url, headers in adapter.seen:
            self.assertNotIn('s3cret', url)
            self.assertTrue(headers['Authorization'].startswith('Basic '))
            self.assertEqual(headers['Accept'], taxii.TAXII_ACCEPT)
        self.assertEqual(run.records_in, 4)              # campaign, CVE vulnerability, malware family, revoked
        camp = Advisory.objects.get(intel_source=src, source_advisory_id__startswith='campaign--0b7c')
        t = camp.threat
        self.assertTrue(t.canonical_key.startswith('TI-'))
        self.assertEqual(t.kind, 'phishing')
        self.assertIn('financial-services', t.industries)
        self.assertEqual(set(t.regions) & {'northern-america', 'US'}, {'northern-america', 'US'})
        self.assertIn('name:operation-frozen-ledger', t.aliases)
        self.assertNotIn('script', camp.description)
        self.assertIn('1 indicator(s)', camp.description)
        self.assertEqual(camp.references, ['https://intel.example.com/frozen-ledger'])
        vuln = Advisory.objects.get(intel_source=src, source_advisory_id__startswith='vulnerability--')
        self.assertEqual(vuln.threat.canonical_key, 'CVE-2026-7001')
        self.assertEqual(vuln.threat.kind, 'vulnerability')
        ice = Advisory.objects.get(intel_source=src, title='IceVault')
        self.assertEqual(ice.threat.kind, 'campaign')
        self.assertEqual(Advisory.objects.get(intel_source=src, title='Old Retired Campaign').status, 'withdrawn')
        self.assertFalse(Advisory.objects.filter(title__in=('Amber Only', 'IceVault sample 42',
                                                            'Frozen Ledger C2 domain')).exists())
        self.assertNotIn('cursor', src.checkpoint)
        self.assertIn('added_after', src.checkpoint)
        self.assertNotIn('pending_added_after', src.checkpoint)
        # The next run asks only for what was added since.
        src.last_attempt_at = None
        src.save()
        routes = Routes(matchers=[(lambda u: u.startswith(OBJECTS) and 'added_after=' in u,
                                   (200, TAXII, b'{"more": false, "objects": []}'))])
        run, adapter = self.run_with(src, routes)
        self.assertTrue(run.ok, run.error)
        self.assertEqual(len(adapter.seen), 1)
        # Replaying the collection changes nothing.
        src.checkpoint, src.last_attempt_at = {'fetcher': 'taxii'}, None
        src.save()
        run, _a = self.first_pass(src)
        self.assertEqual((run.records_new, run.records_updated), (0, 0))

    def test_static_bundle_tlp_and_name_merge(self):
        first = self.taxii_source()
        self.first_pass(first)
        bundle_url = 'https://other.example.org/feeds/bundle.json'
        second = self.taxii_source('taxii-b', url=bundle_url, auth_mode='none', credential='')
        run, _a = self.run_with(second, {bundle_url: (200, {'Content-Type': 'application/json'},
                                                      fx('stix_bundle.json'))})
        self.assertTrue(run.ok, run.error)
        self.assertFalse(Advisory.objects.filter(title='Red Secret Campaign').exists())
        a = Advisory.objects.get(intel_source=first, title='Operation Frozen Ledger')
        b = Advisory.objects.get(intel_source=second, title='Operation Frozen Ledger')
        self.assertEqual(a.threat_id, b.threat_id)       # same named threat from two collections
        merged = Threat.objects.filter(merged_into=a.threat)
        self.assertEqual(merged.count(), 1)              # the duplicate is kept, pointing at the survivor
        report = Advisory.objects.get(intel_source=second, source_advisory_id__startswith='report--')
        self.assertEqual(report.threat.canonical_key, 'CVE-2026-7002')
        self.assertNotIn('added_after', second.checkpoint)

    def test_malformed_and_oversized_fail_visibly(self):
        src = self.taxii_source()
        run, _a = self.run_with(src, Routes({OBJECTS + '?limit=1000': (200, TAXII, b'[1, 2, 3]')}))
        self.assertFalse(run.ok)
        self.assertIn('not an object', run.error)
        src.last_attempt_at = None
        src.save()
        run, _a = self.run_with(src, Routes({OBJECTS + '?limit=1000': (200, TAXII, b'{"objects": {"a": 1}}')}))
        self.assertFalse(run.ok)
        src.last_attempt_at = None
        src.save()
        with mock.patch.object(taxii, 'PAGE_MAX_BYTES', 200):
            run, _a = self.run_with(src, Routes({OBJECTS + '?limit=1000': (200, TAXII, fx('taxii_page1.json'))}))
        self.assertFalse(run.ok)
        self.assertNotIn('s3cret', run.error)
        self.assertFalse(Advisory.objects.filter(intel_source=src).exists())
        self.assertEqual(IntelFetchRun.objects.filter(source=src, ok=False).count(), 3)

    def test_page_cap_keeps_the_cursor(self):
        src = self.taxii_source()
        with mock.patch.object(taxii.TaxiiConnector, 'max_pages', 1):
            run, _a = self.first_pass(src)
        self.assertTrue(run.ok, run.error)
        self.assertEqual(src.checkpoint['cursor'], 'page-2-token')
        self.assertNotIn('added_after', src.checkpoint)
        src.last_attempt_at = None
        src.save()
        run, _a = self.first_pass(src)
        self.assertNotIn('cursor', src.checkpoint)
        self.assertIn('added_after', src.checkpoint)

    def test_threat_records_are_install_wide(self):
        self.first_pass(self.taxii_source())
        for f in Threat._meta.get_fields():
            self.assertNotEqual(f.name, 'organization')
        self.assertFalse(any(f.name == 'organization' for f in NewsItem._meta.get_fields()))


# --- registration, switches, consent ------------------------------------------------------------------------------

class RegistrationTests(_NewsBase):
    def test_every_news_source_has_a_fetcher_and_is_off_by_default(self):
        keys = [s['key'] for s in builtin.BUILTIN_SOURCES if s['owner'] == '119.8']
        self.assertGreaterEqual(len(keys), 14)
        for key in keys:
            src = builtin.ensure_source(key)
            self.assertFalse(src.enabled, key)
            self.assertIsInstance(registry.fetcher_for(src), rss.NewsRssConnector, key)
        self.assertFalse(any('sans' in s['key'] or 'isc.sans' in s['url'] for s in builtin.BUILTIN_SOURCES))
        custom = IntelSource.objects.create(key='my-feed', label='Mine', kind='news', url='https://f.example.com/rss',
                                            checkpoint={'fetcher': 'news_rss'})
        self.assertIsInstance(registry.fetcher_for(custom), rss.NewsRssConnector)
        self.assertTrue(getattr(registry.sink_for('advisory'), 'ti_noncve', False))
        self.assertIs(registry.sink_for('news'), rss.store_news)

    def test_job_idle_while_switched_off_and_disabled_sources_never_fetch(self):
        src = builtin.ensure_source('news_krebs')   # disabled
        adapter, patch = fake_http({src.url: (200, RSS, fx('news_rss.xml'))})
        out = StringIO()
        with patch:
            jobs.run_ti_task('ti_feeds_news', out.write)
        self.assertIn('off', out.getvalue())
        settings_on(threat_intel_enabled=True, intel_news_enabled=True)
        out = StringIO()
        with patch:
            msg = jobs.run_ti_task('ti_feeds_news', out.write)
        self.assertIn('0 news / TAXII source(s) fetched', msg)
        self.assertEqual(adapter.seen, [])
        src.enabled, src.rate_limit_per_minute = True, 600
        src.save()
        with patch:
            msg = jobs.run_ti_task('ti_feeds_news', StringIO().write)
        self.assertIn('1 news / TAXII source(s) fetched', msg)
        self.assertEqual(NewsItem.objects.filter(source=src).count(), 2)

    def test_no_live_network_under_tests(self):
        self.net.stop()
        try:
            src = self.source('news_krebs')
            run = runner.run_source(src)
            self.assertFalse(run.ok)
            self.assertFalse(NewsItem.objects.exists())
        finally:
            self.net.start()
