"""119.6: the core vulnerability feeds (CISA KEV, NVD API 2.0, FIRST EPSS,
CISA Vulnrichment, CVE List), their checkpoints and rate limits, the feed
job (switch off = idle, run now, continuation), the store-failure rule, and
the source registry additions (custom source, run now, trust / priority /
category, the NVD notice).

Fixture tests: every HTTP answer comes from hand-made samples in
fixtures/ti/core/ through a fake transport under core.safe_http; nothing is
downloaded and threat_exposure.http refuses the network under tests."""
import gzip
import io
import json
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from requests.adapters import BaseAdapter
from urllib3.response import HTTPResponse

from audit.models import AuditLog
from core import safe_http
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import http as ti_http
from threat_exposure import jobs
from threat_exposure.feeds import cvelist, epss, kev, nvd, registry as feed_registry, vulnrichment
from threat_exposure.models import Advisory, AdvisoryAffected, IntelFetchRun, IntelSource, Threat
from threat_exposure.sources import builtin, registry, runner
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system
from threat_exposure.tests.test_ti_sources import settings_on

FIX = Path(__file__).resolve().parent / 'fixtures' / 'ti' / 'core'
RAW = 'https://raw.githubusercontent.com/CVEProject/cvelistV5/main'
KEV_URL = builtin.BUILTIN_BY_KEY['cisa_kev']['url']
NVD_URL = builtin.BUILTIN_BY_KEY['nvd']['url']
EPSS_URL = builtin.BUILTIN_BY_KEY['epss']['url']
JSON = {'Content-Type': 'application/json'}
KEY = 'nvd-key-0123456789abcdef-SECRET'


def fixture(name):
    return (FIX / name).read_bytes()


class Router(BaseAdapter):
    """Answers by URL (exact, else without the query) from `routes`: a
    (status, headers, body) tuple or a callable(request) returning one.
    Anything else is a 404. Records every request."""

    def __init__(self, routes):
        super().__init__()
        self.routes = routes
        self.seen = []

    def send(self, request, **kw):
        self.seen.append((request.url, dict(request.headers)))
        route = self.routes.get(request.url) or self.routes.get(request.url.split('?', 1)[0])
        status, headers, body = route(request) if callable(route) else (route or (404, {}, b''))
        resp = requests.models.Response()
        resp.status_code = status
        resp.headers = requests.structures.CaseInsensitiveDict(headers)
        resp.raw = HTTPResponse(body=io.BytesIO(body), headers=headers, status=status, preload_content=False,
                                decode_content=False)
        resp.url = request.url
        resp.request = request
        return resp

    def close(self):
        pass

    def urls(self, prefix=''):
        return [u for u, _h in self.seen if u.startswith(prefix)]


def network(routes):
    router = Router(routes)

    def factory(*a, **k):
        s = requests.Session()
        s.mount('http://', router)
        s.mount('https://', router)
        return s
    stack = ExitStack()
    stack.enter_context(mock.patch.object(safe_http, '_download_session', factory))
    stack.enter_context(mock.patch.object(ti_http, '_network_allowed', return_value=True))
    stack.enter_context(mock.patch.object(nvd.CONNECTOR, '_sleep', lambda s: None))
    return router, stack


def no_network(*a, **k):
    raise AssertionError('outbound call')


class FeedBase(_Base):
    def setUp(self):
        super().setUp()
        safe_http.reset_host_buckets()
        feed_registry.register()     # other suites may have swapped the sinks
        nvd.CONNECTOR._last = None

    def source(self, key, **kw):
        src = builtin.ensure_source(key)
        src.enabled = True
        for k, v in kw.items():
            setattr(src, k, v)
        src.save()
        return src

    def fetch(self, src, routes, **kw):
        router, stack = network(routes)
        with stack:
            run = runner.run_source(src, **kw)
        src.refresh_from_db()
        return run, router


# --- CISA KEV ---------------------------------------------------------------------------------------------------

class KevFeedTests(FeedBase):
    def test_catalog_creates_known_exploited_threats_without_product_text(self):
        src = self.source('cisa_kev')
        run, _r = self.fetch(src, {KEV_URL: (200, dict(JSON, ETag='"v1"'), fixture('kev_v1.json'))})
        self.assertTrue(run.ok, run.error)
        self.assertEqual((run.records_in, run.records_new, run.records_failed), (3, 3, 1))   # the malformed row
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertTrue(t.kev_listed)
        self.assertEqual(str(t.kev_date_added), '2026-11-20')
        self.assertEqual(str(t.kev_due_date), '2026-12-11')
        self.assertEqual(t.kev_ransomware, 'known')
        self.assertEqual(t.exploitation_status, 'active')
        adv = Advisory.objects.get(intel_source=src, key='CVE-2099-0001')
        self.assertEqual((adv.vendor, adv.product), ('', ''))       # a KEV row never matches inventory by itself
        self.assertFalse(adv.affected_products.exists())
        self.assertEqual(src.checkpoint['catalog_version'], '2026.12.01')
        self.assertEqual(src.checkpoint['listed'], ['CVE-2099-0001', 'CVE-2099-0002', 'CVE-2099-0003'])
        self.assertEqual(src.checkpoint['http'][KEV_URL]['etag'], '"v1"')

    def test_unchanged_catalog_is_not_parsed_or_downloaded_again(self):
        src = self.source('cisa_kev')
        self.fetch(src, {KEV_URL: (200, dict(JSON, ETag='"v1"'), fixture('kev_v1.json'))})
        run, _r = self.fetch(src, {KEV_URL: (200, JSON, fixture('kev_v1.json'))})   # same catalogVersion
        self.assertEqual((run.records_in, run.records_new, run.records_updated), (0, 0, 0))

        def conditional(request):
            self.assertEqual(request.headers.get('If-None-Match'), '"v1"')
            return 304, {}, b''
        run, _r = self.fetch(src, {KEV_URL: conditional})
        self.assertTrue(run.ok)
        self.assertEqual(run.records_in, 0)
        self.assertEqual(Advisory.objects.filter(intel_source=src).count(), 3)

    def test_delisted_cve_lowers_only_the_kev_flag(self):
        src = self.source('cisa_kev')
        self.fetch(src, {KEV_URL: (200, JSON, fixture('kev_v1.json'))})
        run, _r = self.fetch(src, {KEV_URL: (200, JSON, fixture('kev_v2.json'))})
        self.assertTrue(run.ok, run.error)
        t = Threat.objects.get(canonical_key='CVE-2099-0002')
        self.assertFalse(t.kev_listed)
        self.assertFalse(t.withdrawn)            # delisted is not withdrawn
        self.assertTrue(Threat.objects.get(canonical_key='CVE-2099-0001').kev_listed)
        self.assertNotIn('CVE-2099-0002', src.checkpoint['listed'])

    def test_invalid_catalog_fails_visibly_and_keeps_the_checkpoint(self):
        src = self.source('cisa_kev', checkpoint={'catalog_version': 'old'})
        run, _r = self.fetch(src, {KEV_URL: (200, JSON, b'{"unexpected": true}')})
        self.assertFalse(run.ok)
        self.assertIn('invalid_response', run.error)
        self.assertEqual(src.checkpoint, {'catalog_version': 'old'})
        self.assertEqual(src.consecutive_failures, 1)
        self.assertIsNotNone(src.last_error)


# --- NVD --------------------------------------------------------------------------------------------------------

def _q(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class NvdFeedTests(FeedBase):
    def pages(self, request):
        start = _q(request.url).get('startIndex')
        return 200, JSON, fixture('nvd_page1.json' if start == '0' else 'nvd_page2.json')

    def test_backfill_pages_through_the_catalog_then_switches_to_incremental(self):
        src = self.source('nvd')
        slept = []
        with mock.patch.object(nvd.CONNECTOR, '_clock', lambda: 100.0):
            router, stack = network({NVD_URL: self.pages})
            with stack, mock.patch.object(nvd.CONNECTOR, '_sleep', slept.append):
                run = runner.run_source(src)
        src.refresh_from_db()
        self.assertTrue(run.ok, run.error)
        self.assertEqual([_q(u)['startIndex'] for u in router.urls(NVD_URL)], ['0', '2'])
        self.assertEqual(_q(router.urls(NVD_URL)[0])['resultsPerPage'], '2000')
        self.assertNotIn('lastModStartDate', _q(router.urls(NVD_URL)[0]))
        self.assertEqual(slept, [nvd.INTERVAL_NO_KEY])        # 5 requests / 30 s without a key
        self.assertEqual(run.records_in, 3)
        self.assertEqual(src.checkpoint['mode'], 'incremental')
        self.assertIn('last_modified_through', src.checkpoint)
        self.assertNotIn('cursor', src.checkpoint)
        self.assertNotIn('backfill_started', src.checkpoint)

        adv = Advisory.objects.get(intel_source=src, key='CVE-2099-0001')
        self.assertEqual(str(adv.cvss_score), '7.5')        # NVD's primary score, not the CNA's 10.0
        self.assertEqual(adv.cvss_version, '3.1')
        self.assertEqual(adv.severity, 'high')
        self.assertEqual(adv.raw_ref, 'https://nvd.nist.gov/vuln/detail/CVE-2099-0001')
        self.assertEqual(adv.references, ['https://vendor.example.com/advisory/1'])   # javascript: dropped
        rows = {(r.cpe, json.dumps(r.version_ranges, sort_keys=True)): r for r in adv.affected_products.all()}
        self.assertEqual(len(rows), 3)
        self.assertIn(('cpe:2.3:a:examplesoft:gateway:*:*:*:*:*:*:*:*',
                       json.dumps([{'fixed': '4.2.1', 'introduced': '4.0'}], sort_keys=True)), rows)
        self.assertIn(('cpe:2.3:a:examplesoft:gateway:3.9.7:*:*:*:*:*:*:*',
                       json.dumps([{'introduced': '3.9.7', 'last_affected': '3.9.7'}], sort_keys=True)), rows)
        fw = adv.affected_products.get(cpe__contains='gateway_firmware')
        self.assertEqual(fw.configuration_prerequisites, ['running on cpe:2.3:h:examplesoft:gw-100:-:*:*:*:*:*:*:*'])
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertTrue(t.kev_listed)                       # NVD republishes CISA's KEV dates
        self.assertTrue(Threat.objects.get(canonical_key='CVE-2099-0004').rejected)
        v4 = Advisory.objects.get(intel_source=src, key='CVE-2099-0005')
        self.assertEqual((str(v4.cvss_score), v4.cvss_version), ('9.3', '4.0'))

    def test_api_key_goes_in_the_apikey_header_and_raises_the_pace(self):
        src = self.source('nvd', auth_mode='api_key', credential=KEY)
        slept = []
        with mock.patch.object(nvd.CONNECTOR, '_clock', lambda: 100.0):
            router, stack = network({NVD_URL: self.pages})
            with stack, mock.patch.object(nvd.CONNECTOR, '_sleep', slept.append):
                run = runner.run_source(src)
        self.assertTrue(run.ok, run.error)
        for url, headers in router.seen:
            self.assertEqual(headers.get('apiKey'), KEY)
            self.assertNotIn(KEY, url)
        self.assertEqual(slept, [nvd.INTERVAL_KEY])
        self.assertEqual(nvd.CONNECTOR.rate_per_minute(src), 100.0)
        src.credential = ''
        self.assertEqual(nvd.CONNECTOR.rate_per_minute(src), 10.0)

    def test_incremental_windows_never_exceed_120_days(self):
        through = timezone.now() - timedelta(days=300)
        src = self.source('nvd', checkpoint={'mode': 'incremental', 'last_modified_through': nvd._iso(through)})
        run, router = self.fetch(src, {NVD_URL: (200, JSON, fixture('nvd_empty.json'))})
        self.assertTrue(run.ok, run.error)
        windows = [_q(u) for u in router.urls(NVD_URL)]
        self.assertEqual(len(windows), 3)
        for w in windows:
            start, end = nvd._parse(w['lastModStartDate']), nvd._parse(w['lastModEndDate'])
            self.assertLessEqual(end - start, nvd.MAX_WINDOW)
        self.assertEqual(nvd._parse(windows[0]['lastModStartDate']), through.replace(microsecond=0) - nvd.OVERLAP)
        self.assertGreater(nvd._parse(src.checkpoint['last_modified_through']), timezone.now() - timedelta(minutes=5))

    def test_rate_limit_answer_backs_off_and_keeps_the_checkpoint(self):
        cp = {'mode': 'incremental', 'last_modified_through': nvd._iso(timezone.now() - timedelta(days=1))}
        src = self.source('nvd', checkpoint=dict(cp))
        run, _r = self.fetch(src, {NVD_URL: (403, {}, b'')})
        self.assertFalse(run.ok)
        self.assertIsNotNone(src.rate_limited_until)
        self.assertEqual(src.checkpoint, cp)
        self.assertFalse(runner.due(src))

    def test_a_stopped_backfill_resumes_from_its_cursor(self):
        src = self.source('nvd')
        with mock.patch.object(nvd.NvdConnector, 'max_pages', 1):
            run, router = self.fetch(src, {NVD_URL: self.pages})
        self.assertTrue(run.ok, run.error)
        self.assertEqual(src.checkpoint['cursor'], 2)
        self.assertEqual(src.checkpoint['mode'], 'backfill')
        self.assertTrue(nvd.NvdConnector.has_more(src.checkpoint))
        run, router = self.fetch(src, {NVD_URL: self.pages})
        self.assertEqual([_q(u)['startIndex'] for u in router.urls(NVD_URL)], ['2'])
        self.assertEqual(src.checkpoint['mode'], 'incremental')
        self.assertEqual(Advisory.objects.filter(intel_source=src).count(), 3)


# --- EPSS -------------------------------------------------------------------------------------------------------

def _gz(text):
    return gzip.compress(text.encode() if isinstance(text, str) else text)


class EpssFeedTests(FeedBase):
    def setUp(self):
        super().setUp()
        for key in ('CVE-2099-0001', 'CVE-2099-0002', 'CVE-2099-0003'):
            Threat.objects.create(canonical_key=key, title=key)

    def routes(self, body):
        return {EPSS_URL: (302, {'Location': 'epss_scores-2026-12-12.csv.gz'}, b''),
                'https://epss.empiricalsecurity.com/epss_scores-2026-12-12.csv.gz':
                    (200, {'Content-Type': 'application/gzip', 'ETag': '"d12"'}, _gz(body))}

    def test_scores_only_known_threats_and_never_creates_one(self):
        src = self.source('epss')
        before = Threat.objects.count()
        run, _r = self.fetch(src, self.routes(fixture('epss_scores.csv')))
        self.assertTrue(run.ok, run.error)
        self.assertEqual(Threat.objects.count(), before)          # CVE-2099-0005 / -9999 have no threat
        self.assertFalse(Advisory.objects.filter(key__in=['CVE-2099-0005', 'CVE-2099-9999']).exists())
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertAlmostEqual(t.epss_probability, 0.9431)
        self.assertAlmostEqual(t.epss_percentile, 0.9995)
        self.assertEqual(str(t.epss_date), '2026-12-12')
        self.assertEqual(run.records_failed, 1)                   # the unreadable score of CVE-2099-0003
        self.assertEqual(src.checkpoint['score_date'], '2026-12-12')
        self.assertEqual(src.checkpoint['model_version'], 'v2026.06.15')

    def test_store_skips_a_score_only_signal_for_an_unknown_cve(self):
        from threat_exposure.intel.store import ingest
        src = self.source('epss')
        rec = epss.CONNECTOR.normalize({'cve': 'CVE-2099-7777', 'epss': 0.9, 'percentile': 0.99, 'date': '2026-12-12'})
        result = ingest(src, [rec])
        self.assertEqual(result.skipped, 1)
        self.assertFalse(Threat.objects.filter(canonical_key='CVE-2099-7777').exists())

    def test_same_score_date_and_small_changes_are_not_rewritten(self):
        src = self.source('epss')
        self.fetch(src, self.routes(fixture('epss_scores.csv')))
        run, _r = self.fetch(src, self.routes(fixture('epss_scores.csv')))
        self.assertEqual(run.records_in, 0)
        nxt = ('#model_version:v2026.06.15,score_date:2026-12-13T12:00:00Z\ncve,epss,percentile\n'
               'CVE-2099-0001,0.94400,0.99951\nCVE-2099-0002,0.30000,0.97000\n')
        run, _r = self.fetch(src, self.routes(nxt))
        self.assertEqual(run.records_in, 1)                       # only CVE-2099-0002 moved enough
        self.assertAlmostEqual(Threat.objects.get(canonical_key='CVE-2099-0002').epss_probability, 0.3)

    def test_a_file_without_the_header_fails(self):
        src = self.source('epss')
        run, _r = self.fetch(src, self.routes('cve,epss,percentile\nCVE-2099-0001,0.1,0.2\n'))
        self.assertFalse(run.ok)
        self.assertIn('invalid_response', run.error)


# --- CVE List and Vulnrichment ----------------------------------------------------------------------------------

def cve_routes(log_status=200):
    routes = {f'{RAW}/cves/deltaLog.json': (log_status, {'Content-Type': 'text/plain', 'ETag': '"log1"'},
                                            fixture('cve_deltaLog.json') if log_status == 200 else b'')}
    for cve in ('CVE-2099-0001', 'CVE-2099-0005', 'CVE-2099-0007'):
        routes[f'{RAW}/{cvelist.record_path(cve)}'] = (200, {'Content-Type': 'text/plain'}, fixture(f'{cve}.json'))
    return routes      # CVE-2099-0006 is missing: 404


class CveListFeedTests(FeedBase):
    def test_delta_log_queue_records_and_checkpoint(self):
        src = self.source('cvelist')
        run, router = self.fetch(src, cve_routes())
        self.assertTrue(run.ok, run.error)
        self.assertEqual(router.urls()[0], f'{RAW}/cves/deltaLog.json')
        fetched = [u.rsplit('/', 1)[1] for u in router.urls(f'{RAW}/cves/2099/')]
        self.assertEqual(fetched, ['CVE-2099-0005.json', 'CVE-2099-0007.json', 'CVE-2099-0001.json',
                                   'CVE-2099-0006.json'])     # oldest log entry first
        self.assertFalse([u for u in router.urls() if 'evil.example.net' in u])   # links are never followed
        self.assertEqual((run.records_in, run.records_failed), (3, 1))
        self.assertEqual(src.checkpoint['since'], '2026-12-12T02:00:41.150Z')
        self.assertEqual(src.checkpoint['queue'], [])

        adv = Advisory.objects.get(intel_source=src, key='CVE-2099-0001')
        self.assertEqual(adv.title, 'Path traversal in Examplesoft Gateway web interface')
        self.assertEqual(adv.raw_ref, 'https://www.cve.org/CVERecord?id=CVE-2099-0001')
        aff = adv.affected_products.get()
        self.assertEqual(aff.version_ranges, [{'scheme': 'semver', 'introduced': '4.0', 'fixed': '4.2.1'},
                                              {'introduced': '3.9.7', 'last_affected': '3.9.7'}])
        self.assertEqual(aff.cpe, 'cpe:2.3:a:examplesoft:gateway:*:*:*:*:*:*:*:*')
        self.assertEqual(str(adv.cvss_score), '9.1')
        lte = Advisory.objects.get(intel_source=src, key='CVE-2099-0005').affected_products.get()
        self.assertEqual(lte.version_ranges, [{'scheme': 'custom', 'introduced': '9.0', 'last_affected': '9.4.2'}])
        self.assertTrue(Threat.objects.get(canonical_key='CVE-2099-0007').rejected)

        # Replay: the log answers 304 (conditional), nothing is fetched or changed.
        def not_modified(request):
            self.assertEqual(request.headers.get('If-None-Match'), '"log1"')
            return 304, {}, b''
        run, router = self.fetch(src, {f'{RAW}/cves/deltaLog.json': not_modified})
        self.assertEqual((run.records_in, len(router.seen)), (0, 1))

    def test_queue_survives_a_stop_and_the_feed_job_continues_it(self):
        src = self.source('cvelist')
        with mock.patch.object(cvelist, 'PAGE_FILES', 2), mock.patch.object(cvelist.CveListConnector, 'max_pages', 1):
            run, _r = self.fetch(src, cve_routes())
            self.assertEqual(src.checkpoint['queue'], ['CVE-2099-0001', 'CVE-2099-0006'])
            self.assertTrue(cvelist.CveListConnector.has_more(src.checkpoint))
            router, stack = network(cve_routes())
            with stack:
                msg = feed_registry.run_vuln_feeds(lambda m: None, now=timezone.now() - timedelta(minutes=1))
        src.refresh_from_db()
        self.assertIn('continuation', msg)
        self.assertEqual(src.checkpoint['queue'], [])
        self.assertTrue(IntelFetchRun.objects.filter(source=src, trigger='backfill', ok=True).exists())
        self.assertTrue(Advisory.objects.filter(intel_source=src, key='CVE-2099-0001').exists())

    def test_mirror_layout_uses_the_configured_base(self):
        mirror = IntelSource(key='mirror', url='https://cve-mirror.example.org/cvelistV5/')
        self.assertEqual(cvelist.CONNECTOR.delta_log_url(mirror), 'https://cve-mirror.example.org/cvelistV5/cves/deltaLog.json')
        self.assertEqual(cvelist.record_path('CVE-2024-12345'), 'cves/2024/12xxx/CVE-2024-12345.json')
        self.assertEqual(cvelist.record_path('CVE-2026-150614'), 'cves/2026/150xxx/CVE-2026-150614.json')


class VulnrichmentFeedTests(FeedBase):
    def test_only_the_cisa_adp_container_becomes_a_signal(self):
        src = self.source('vulnrichment')
        run, router = self.fetch(src, cve_routes())
        self.assertTrue(run.ok, run.error)
        self.assertEqual(router.urls()[0], f'{RAW}/cves/deltaLog.json')
        self.assertEqual((run.records_in, run.records_failed), (1, 1))   # 0005 / 0007 have no CISA ADP: skipped
        adv = Advisory.objects.get(intel_source=src)
        self.assertEqual(adv.key, 'CVE-2099-0001')
        self.assertEqual(adv.signals['exploitation_status'], 'active')
        self.assertTrue(adv.signals['kev_listed'])
        self.assertTrue(adv.raw_ref.startswith('https://github.com/cisagov/vulnrichment/blob/develop/2099/0xxx/'))
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertEqual(t.exploitation_status, 'active')
        self.assertFalse(Threat.objects.filter(canonical_key='CVE-2099-0005').exists())

    def test_ssvc_parsing(self):
        rec = vulnrichment.normalize_adp({'cve': 'CVE-2099-0001',
                                          'adp': vulnrichment.cisa_adp(json.loads(fixture('CVE-2099-0001.json')))})
        self.assertEqual(rec.payload['ssvc'], {'Exploitation': 'active', 'Automatable': 'yes',
                                               'Technical Impact': 'partial'})
        self.assertIsNone(vulnrichment.cisa_adp(json.loads(fixture('CVE-2099-0005.json'))))


# --- the feed job, the store rule and cross-source grouping -----------------------------------------------------

class FeedJobTests(FeedBase):
    def test_job_idle_while_switched_off_and_no_outbound_call(self):
        self.source('cisa_kev')
        out = []
        with mock.patch.object(ti_http, 'download', side_effect=no_network):
            jobs.run_ti_task('ti_feeds_vuln', out.append)
            settings_on(threat_intel_enabled=True)
            jobs.run_ti_task('ti_feeds_vuln', out.append)
        self.assertIn('Threat intelligence is off', out[0])
        self.assertIn('"Vulnerability feeds" is off', out[1])
        self.assertFalse(IntelFetchRun.objects.exists())

    def test_job_runs_enabled_due_sources_only(self):
        settings_on(threat_intel_enabled=True, intel_vuln_feeds_enabled=True)
        self.source('cisa_kev')
        builtin.ensure_source('nvd')            # disabled: no consent, never fetched
        self.assertEqual(jobs.TI_RUNNERS['ti_feeds_vuln'], 'threat_exposure.feeds.registry:run_vuln_feeds')
        out = []
        router, stack = network({KEV_URL: (200, JSON, fixture('kev_v1.json'))})
        with stack:
            jobs.run_ti_task('ti_feeds_vuln', out.append)
        self.assertIn('1 due source(s) fetched', out[0])
        self.assertEqual(router.urls(NVD_URL), [])
        self.assertTrue(Threat.objects.filter(kev_listed=True).exists())

    def test_requested_run_is_manual_and_cleared(self):
        src = self.source('cisa_kev', last_attempt_at=timezone.now())      # not due
        feed_registry.request_run(src, self.su)
        router, stack = network({KEV_URL: (200, JSON, fixture('kev_v1.json'))})
        with stack:
            feed_registry.run_vuln_feeds(lambda m: None)
        src.refresh_from_db()
        run = IntelFetchRun.objects.get(source=src)
        self.assertEqual((run.trigger, run.started_by), ('manual', self.su))
        self.assertNotIn('run_requested', src.checkpoint)

    def test_store_failure_fails_the_run_and_keeps_the_checkpoint(self):
        from threat_exposure.intel import store
        src = self.source('cisa_kev', checkpoint={'catalog_version': 'old'})
        failed = store.IngestResult(ok=False, error='OperationalError: database is locked')
        with mock.patch.object(store, 'ingest', return_value=failed):
            run, _r = self.fetch(src, {KEV_URL: (200, JSON, fixture('kev_v1.json'))})
        self.assertFalse(run.ok)
        self.assertIn('store_failed', run.error)
        self.assertEqual(src.checkpoint, {'catalog_version': 'old'})
        self.assertIsNone(src.last_success_at)

    def test_kev_and_nvd_records_of_one_cve_share_one_threat(self):
        kev_src, nvd_src = self.source('cisa_kev'), self.source('nvd')
        self.fetch(kev_src, {KEV_URL: (200, JSON, fixture('kev_v1.json'))})
        self.fetch(nvd_src, {NVD_URL: lambda r: (200, JSON, fixture('nvd_page1.json' if _q(r.url)['startIndex'] == '0'
                                                                  else 'nvd_page2.json'))})
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertEqual(set(t.advisories.values_list('intel_source__key', flat=True)), {'cisa_kev', 'nvd'})
        self.assertEqual(str(t.cvss_score), '7.5')
        self.assertTrue(t.kev_listed)
        self.assertTrue(AdvisoryAffected.objects.filter(advisory__threat=t).exists())

    def test_every_core_fetcher_is_registered_and_off_by_default(self):
        for key in ('cisa_kev', 'nvd', 'epss', 'vulnrichment', 'cvelist'):
            src = builtin.ensure_source(key)
            self.assertFalse(src.enabled)
            self.assertIsNotNone(registry.fetcher_for(src), key)
        self.assertIsNotNone(registry.sink_for('advisory'))
        self.assertIsNotNone(registry.sink_for('threat_signal'))


# --- pages --------------------------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FeedPageTests(FeedBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True)
        self.c = Client()
        self.c.force_login(self.su)

    def test_custom_source_created_disabled_and_validated(self):
        url = reverse('threat_exposure:ti_source_add')
        with mock.patch.object(ti_http, 'download', side_effect=no_network):
            self.assertContains(self.c.get(url), 'Add a custom intelligence source')
        base = {'label': 'KEV mirror', 'url': 'https://mirror.example.org/kev.json', 'auth_mode': 'none',
                'fetcher': 'cisa_kev', 'trust_level': 'high', 'priority': 15, 'poll_interval_minutes': 360}
        r = self.c.post(url, dict(base, key='nvd'))
        self.assertContains(r, 'reserved')
        r = self.c.post(url, dict(base, key='meta', url='http://169.254.169.254/latest'))
        self.assertContains(r, 'not allowed')
        r = self.c.post(url, dict(base, key='kev-mirror', credential_value=KEY))
        self.assertEqual(r.status_code, 302)
        src = IntelSource.objects.get(key='kev-mirror')
        self.assertFalse(src.enabled)
        self.assertFalse(src.is_builtin)
        self.assertEqual((src.kind, src.checkpoint), ('exploitation', {'fetcher': 'cisa_kev'}))
        self.assertIsInstance(registry.fetcher_for(src), kev.KevConnector)
        self.assertNotIn(KEY, ' '.join(str(e.extra_data) + e.description for e in AuditLog.objects.all()))

    def test_run_now_queues_without_calling_out(self):
        src = builtin.ensure_source('cisa_kev')
        url = reverse('threat_exposure:ti_source_run', args=[src.pk])
        with mock.patch.object(ti_http, 'download', side_effect=no_network), \
                mock.patch.object(safe_http, 'download_to_file', side_effect=no_network):
            self.c.post(url)
            src.refresh_from_db()
            self.assertNotIn('run_requested', src.checkpoint)        # disabled: refused
            src.enabled = True
            src.save()
            self.c.post(url)
            src.refresh_from_db()
            self.assertTrue(src.checkpoint['run_requested'])
            r = self.c.get(reverse('threat_exposure:ti_source', args=[src.pk]))
            self.assertContains(r, 'Run requested')
        self.assertFalse(IntelFetchRun.objects.exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_source_run_requested').exists())

    def test_permissions_and_switch(self):
        src = self.source('cisa_kev')
        for user in (make_tech('b2-l1', role_key='tech_l1'),
                     make_tech('b2-secadm', role_key='security_admin', orgs=[self.a])):
            c = Client()
            c.force_login(user)
            with self.subTest(user=user.username):
                self.assertEqual(c.get(reverse('threat_exposure:ti_source_add')).status_code, 403)
                self.assertEqual(c.post(reverse('threat_exposure:ti_source_run', args=[src.pk])).status_code, 403)
        src.refresh_from_db()
        self.assertNotIn('run_requested', src.checkpoint)
        settings_on(threat_intel_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_source_add')).status_code, 404)
        self.assertEqual(self.c.post(reverse('threat_exposure:ti_source_run', args=[src.pk])).status_code, 404)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_source_add')).status_code, 404)
        self.assertTrue(IntelSource.objects.filter(pk=src.pk).exists())     # data kept

    def test_nvd_notice_and_trust_priority_category_settings(self):
        src = builtin.ensure_source('nvd')
        self.assertContains(self.c.get(reverse('threat_exposure:ti_sources')), builtin.NVD_NOTICE)
        detail = reverse('threat_exposure:ti_source', args=[src.pk])
        self.assertContains(self.c.get(detail), builtin.NVD_NOTICE)
        r = self.c.post(detail, {'url': src.url, 'auth_mode': 'api_key', 'poll_interval_minutes': 240,
                                 'category': 'Primary catalog', 'trust_level': 'high', 'priority': 5})
        self.assertEqual(r.status_code, 302)
        src.refresh_from_db()
        self.assertEqual((src.category, src.trust_level, src.priority, src.poll_interval_minutes),
                         ('Primary catalog', 'high', 5, 240))
        builtin.sync_builtin_sources()          # a refresh never overwrites the administrator's choices
        src.refresh_from_db()
        self.assertEqual((src.category, src.trust_level, src.priority), ('Primary catalog', 'high', 5))
        r = self.c.post(detail, {'url': src.url, 'auth_mode': 'api_key', 'poll_interval_minutes': 240,
                                 'priority': 5000})
        self.assertContains(r, 'Between 0 and 1000')
