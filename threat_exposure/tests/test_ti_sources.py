"""119.4: the safe outbound client (SSRF, redirects, DNS rebinding,
download caps, decompression bombs, token bucket, User-Agent, credentials
never logged), the connector SDK and fetch-run lifecycle (stale and failing
sources never healthy), the capability registry (declared versus live
tested), per-adapter switches, built-in sources (disabled, no SANS ISC) and
the administration pages (switch off, permission, isolation, audit, no
outbound call while a page renders). Every network access is mocked."""
import gzip
import io
import logging
import os
import zipfile
from datetime import timedelta
from unittest import mock

import requests
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests.adapters import BaseAdapter
from urllib3.response import HTTPResponse

from audit.models import AuditLog
from core import safe_http
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import adapters
from threat_exposure import http as ti_http
from threat_exposure.feeds.base import FeedRecord, FetchResult
from threat_exposure.models import (AdapterSetting, CapabilityDeclaration, IntelFetchRun, IntelHostAllowance,
                                    IntelSource, ThreatExposureSettings)
from threat_exposure.sources import builtin, capabilities, connector, health, registry, runner
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system

SECRET = 'sk-SUPERSECRET-0123456789abcdef'


# --- fakes ------------------------------------------------------------------------------------------------

class FakeAdapter(BaseAdapter):
    """Answers from a {url: (status, headers, body)} table and records each request."""

    def __init__(self, routes):
        super().__init__()
        self.routes = routes
        self.seen = []

    def send(self, request, **kw):
        self.seen.append((request.url, dict(request.headers)))
        status, headers, body = self.routes[request.url]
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


def fake_http(routes):
    adapter = FakeAdapter(routes)

    def factory(*args, **kwargs):
        s = requests.Session()
        s.mount('http://', adapter)
        s.mount('https://', adapter)
        return s
    return adapter, mock.patch.object(safe_http, '_download_session', factory)


def settings_on(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


def make_source(key='src-a', **kw):
    kw.setdefault('label', key)
    kw.setdefault('kind', 'vuln_catalog')
    kw.setdefault('url', f'https://{key}.example.com/feed.json')
    return IntelSource.objects.create(key=key, **kw)


# --- the safe client (core.safe_http.download_to_file) -------------------------------------------------

class SSRFTests(SimpleTestCase):
    def test_private_link_local_and_metadata_literals_refused(self):
        for url in ('http://10.0.0.1/x', 'http://127.0.0.1/x', 'http://169.254.169.254/latest/meta-data/',
                    'http://[::1]/x', 'http://192.168.1.10/feed', 'http://metadata.google.internal/x'):
            with self.subTest(url=url), self.assertRaises(safe_http.UnsafeURLError):
                safe_http.download_to_file(url)

    def test_redirect_to_a_private_address_refused(self):
        _a, patch = fake_http({'https://feed.example.com/r': (302, {'Location': 'http://192.168.1.5/x'}, b'')})
        with patch, self.assertRaises(safe_http.UnsafeURLError):
            safe_http.download_to_file('https://feed.example.com/r')

    def test_redirect_outside_the_allowed_hosts_refused(self):
        _a, patch = fake_http({'https://feed.example.com/r': (302, {'Location': 'https://evil.example.net/'}, b'')})
        with patch, self.assertRaises(safe_http.UnsafeURLError):
            safe_http.download_to_file('https://feed.example.com/r', allowed_hosts={'feed.example.com'})

    def test_too_many_redirects(self):
        _a, patch = fake_http({'https://feed.example.com/r': (302, {'Location': 'https://feed.example.com/r'}, b'')})
        with patch, self.assertRaises(safe_http.DownloadError):
            safe_http.download_to_file('https://feed.example.com/r')

    def test_credentials_dropped_on_a_redirect_to_another_host(self):
        adapter, patch = fake_http({
            'https://feed.example.com/r': (302, {'Location': 'https://cdn.example.org/y'}, b''),
            'https://cdn.example.org/y': (200, {'Content-Type': 'application/json'}, b'{}')})
        with patch, safe_http.download_to_file('https://feed.example.com/r',
                                               headers={'Authorization': f'Bearer {SECRET}', 'apiKey': SECRET,
                                                        'User-Agent': 'Clientst0r/1'}):
            pass
        first, second = adapter.seen[0][1], adapter.seen[1][1]
        self.assertEqual(first['Authorization'], f'Bearer {SECRET}')
        self.assertNotIn('Authorization', second)
        self.assertNotIn('apiKey', second)
        self.assertEqual(second['User-Agent'], 'Clientst0r/1')

    def test_hostname_resolving_to_a_private_address_refused_at_connect(self):
        with mock.patch('core.safe_http.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.1.2.3', 443))]), \
                self.assertRaises(safe_http.UnsafeURLError):
            safe_http.download_to_file('https://feed.example.com/x', retries=0)

    def test_dns_rebinding_resolve_then_connect(self):
        """One resolution per connection; the socket goes to the validated
        address, so a second (rebound) answer is never used."""
        calls = []

        def gai(host, port, *a, **k):
            calls.append(('dns', host))
            ip = '93.184.216.34' if sum(1 for c in calls if c[0] == 'dns') == 1 else '10.0.0.9'
            return [(2, 1, 6, '', (ip, port))]

        def connect(addr, *a, **k):
            calls.append(('connect', addr))
            raise OSError('stopped by the test')
        with mock.patch('core.safe_http.socket.getaddrinfo', side_effect=gai), \
                mock.patch('core.safe_http.urllib3_connection.create_connection', side_effect=connect), \
                self.assertRaises(safe_http.DownloadError):
            safe_http.download_to_file('https://feed.example.com/x', retries=0)
        self.assertEqual(calls, [('dns', 'feed.example.com'), ('connect', ('93.184.216.34', 443))])

    def test_lan_allowance_policy_still_refuses_metadata_and_loopback(self):
        lan = safe_http.OutboundPolicy(allow_lan=True, allowed_ports=None)
        safe_http.validate_url('http://10.0.0.5:8080/feed', lan)
        for url in ('http://169.254.169.254/', 'http://127.0.0.1/'):
            with self.subTest(url=url), self.assertRaises(safe_http.UnsafeURLError):
                safe_http.validate_url(url, lan)


class DownloadCapTests(SimpleTestCase):
    URL = 'https://feed.example.com/f'

    def get(self, headers, body, **kw):
        _a, patch = fake_http({self.URL: (200, headers, body)})
        with patch:
            return safe_http.download_to_file(self.URL, **kw)

    def test_gzip_body_decompressed_into_a_private_directory_and_cleaned_up(self):
        data = b'cve,epss\nCVE-2024-0001,0.5\n' * 100
        with self.get({'Content-Type': 'application/gzip'}, gzip.compress(data), decompress='auto') as res:
            self.assertEqual(oct(os.stat(res.directory).st_mode & 0o777), '0o700')
            self.assertEqual(oct(os.stat(res.path).st_mode & 0o077), '0o0')
            with open(res.path, 'rb') as fh:
                self.assertEqual(fh.read(), data)
            directory = res.directory
        self.assertFalse(os.path.exists(directory))

    def test_size_cap_declared_and_streamed(self):
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/json', 'Content-Length': '5000'}, b'x' * 5000, max_bytes=1000)
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/json'}, b'x' * 5000, max_bytes=1000)

    def test_gzip_bomb_refused(self):
        bomb = gzip.compress(b'\0' * (8 * 1024 * 1024))
        with self.assertRaises(safe_http.DownloadError) as cm:
            self.get({'Content-Type': 'application/gzip'}, bomb, decompress='gzip', max_decompressed_bytes=1024 * 1024)
        self.assertIn('expands', str(cm.exception))
        # The ratio cap also catches it under a generous byte cap.
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/gzip'}, bomb, decompress='gzip', max_ratio=50)

    def test_transfer_encoding_bomb_refused(self):
        bomb = gzip.compress(b'\0' * (8 * 1024 * 1024))
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/json', 'Content-Encoding': 'gzip'}, bomb,
                     max_decompressed_bytes=1024 * 1024)

    def test_invalid_gzip_refused(self):
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/gzip'}, b'not gzip at all', decompress='gzip')

    def test_zip_members_extracted_without_their_paths_and_capped(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('../../etc/evil.json', '{"a": 1}')
            z.writestr('ok.json', '[]')
        with self.get({'Content-Type': 'application/zip'}, buf.getvalue(), decompress='auto') as res:
            names = [n for n, _p in res.members]
            self.assertEqual(names, ['../../etc/evil.json', 'ok.json'])
            for _n, path in res.members:
                self.assertEqual(os.path.dirname(path), res.directory)
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('big.bin', b'\0' * (8 * 1024 * 1024))
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/zip'}, bomb.getvalue(), decompress='zip',
                     max_decompressed_bytes=1024 * 1024)
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'application/zip'}, buf.getvalue(), decompress='zip', max_zip_members=1)

    def test_content_type_allowlist(self):
        with self.assertRaises(safe_http.DownloadError):
            self.get({'Content-Type': 'text/html'}, b'<html>', allowed_types=frozenset({'application/json'}))

    def test_not_modified_and_rate_limited(self):
        adapter, patch = fake_http({self.URL: (304, {'ETag': '"v1"'}, b'')})
        with patch, safe_http.download_to_file(self.URL, etag='"v1"', last_modified='Mon, 01 Dec 2026') as res:
            self.assertTrue(res.not_modified)
        self.assertEqual(adapter.seen[0][1]['If-None-Match'], '"v1"')
        _a, patch = fake_http({self.URL: (429, {'Retry-After': '120'}, b'')})
        with patch, self.assertRaises(safe_http.RateLimitedError) as cm:
            safe_http.download_to_file(self.URL)
        self.assertEqual(cm.exception.retry_after, 120)
        _a, patch = fake_http({self.URL: (500, {}, b'')})
        with patch, self.assertRaises(safe_http.DownloadError) as cm:
            safe_http.download_to_file(self.URL)
        self.assertEqual(cm.exception.status_code, 500)

    def test_retry_pattern_is_bounded_with_backoff_and_never_sleeps_on_retry_after(self):
        session = safe_http._download_session(safe_http.PUBLIC_WEB, 3, 1.0, 60)
        retry = session.get_adapter('https://x.example.com/').max_retries
        self.assertEqual(retry.total, 3)
        self.assertEqual(retry.backoff_factor, 1.0)
        self.assertNotIn(429, retry.status_forcelist)
        self.assertFalse(retry.respect_retry_after_header)
        self.assertFalse(session.trust_env)


class TokenBucketTests(SimpleTestCase):
    def test_refill_and_refusal(self):
        now = [0.0]
        bucket = safe_http.TokenBucket(6, burst=2, clock=lambda: now[0], sleep=lambda s: None)
        bucket.acquire()
        bucket.acquire()
        with self.assertRaises(safe_http.RateLimitedError) as cm:
            bucket.acquire(max_wait=0)
        self.assertGreaterEqual(cm.exception.retry_after, 10)
        now[0] += 10.0                    # 6 per minute = one token per 10 s
        bucket.acquire()
        with self.assertRaises(safe_http.RateLimitedError):
            bucket.acquire()

    def test_waits_within_max_wait(self):
        now = [0.0]
        slept = []

        def sleep(s):
            slept.append(s)
            now[0] += s
        bucket = safe_http.TokenBucket(60, burst=1, clock=lambda: now[0], sleep=sleep)
        bucket.acquire()
        bucket.acquire(max_wait=5)
        self.assertAlmostEqual(sum(slept), 1.0, places=3)

    def test_per_host_bucket_used_by_download(self):
        safe_http.reset_host_buckets()
        _a, patch = fake_http({'https://feed.example.com/f': (200, {'Content-Type': 'application/json'}, b'{}')})
        with patch:
            for _i in range(2):
                with safe_http.download_to_file('https://feed.example.com/f', rate_per_minute=60):
                    pass
        self.assertIsNotNone(safe_http._host_buckets.get('feed.example.com'))
        safe_http.reset_host_buckets()

    def test_rate_limited_when_the_bucket_is_empty(self):
        safe_http.reset_host_buckets()
        _a, patch = fake_http({'https://feed.example.com/f': (200, {'Content-Type': 'application/json'}, b'{}')})
        with patch:
            with safe_http.download_to_file('https://feed.example.com/f', rate_per_minute=1):
                pass
            with self.assertRaises(safe_http.RateLimitedError):
                safe_http.download_to_file('https://feed.example.com/f', rate_per_minute=1)
        safe_http.reset_host_buckets()


# --- threat_exposure.http ----------------------------------------------------------------------------------

class HttpClientTests(_Base):
    def test_user_agent_is_generic(self):
        from config.version import get_version
        self.assertEqual(ti_http.user_agent(), f'Clientst0r/{get_version()}')
        self.assertNotIn('@', ti_http.user_agent())

    def test_refuses_under_tests(self):
        with self.assertRaises(ti_http.NetworkRefused):
            ti_http.download('https://feed.example.com/x')

    def test_sends_user_agent_credentials_in_headers_and_conditional_validators(self):
        src = make_source(auth_mode='api_key', credential=SECRET,
                          checkpoint={'http': {'https://src-a.example.com/feed.json': {'etag': '"e1"'}}})
        adapter, patch = fake_http({'https://src-a.example.com/feed.json':
                                    (200, {'Content-Type': 'application/json', 'ETag': '"e2"'}, b'{"ok": 1}')})
        with patch, mock.patch.object(ti_http, '_network_allowed', return_value=True):
            data, res = ti_http.get_json(src.url, src, api_key_header='apiKey', headers={'User-Agent': 'x@y.z'})
        self.assertEqual(data, {'ok': 1})
        url, headers = adapter.seen[0]
        self.assertNotIn(SECRET, url)
        self.assertEqual(headers['apiKey'], SECRET)
        self.assertEqual(headers['User-Agent'], ti_http.user_agent())   # a caller cannot override it
        self.assertEqual(headers['If-None-Match'], '"e1"')
        cp = ti_http.remember_validators(src.checkpoint, src.url, res)
        self.assertEqual(cp['http'][src.url]['etag'], '"e2"')

    def test_credentials_never_logged_or_in_errors(self):
        src = make_source(auth_mode='bearer', credential=SECRET)

        def boom(*a, **k):
            raise safe_http.DownloadError(f'upstream said Authorization: Bearer {SECRET} token={SECRET}')
        with mock.patch.object(ti_http, '_network_allowed', return_value=True), \
                mock.patch.object(safe_http, 'download_to_file', side_effect=boom), \
                self.assertLogs('threat_exposure.http', level=logging.WARNING) as logs, \
                self.assertRaises(safe_http.DownloadError) as cm:
            ti_http.download(src.url, src)
        self.assertNotIn(SECRET, '\n'.join(logs.output))
        self.assertNotIn(SECRET, str(cm.exception))

    def test_redact_patterns(self):
        text = ti_http.redact(f'apiKey={SECRET}&x=1 Authorization: Basic dXNlcjpwYXNz password: hunter2')
        for leaked in (SECRET, 'dXNlcjpwYXNz', 'hunter2'):
            self.assertNotIn(leaked, text)

    def test_private_hosts_only_when_an_administrator_allows_them(self):
        self.assertEqual(ti_http.policy_for('http://mirror.lan.example/feed'), safe_http.PUBLIC_WEB)
        IntelHostAllowance.objects.create(host='Mirror.LAN.example', reason='local mirror')
        policy = ti_http.policy_for('http://mirror.lan.example:8080/feed')
        self.assertTrue(policy.allow_lan)
        self.assertFalse(policy.allow_local)


# --- connector SDK, runner and health -----------------------------------------------------------------------

class FakeFetcher(connector.FeedConnector):
    kinds = ('vuln_catalog',)
    supplies = ('advisory',)

    def __init__(self, key, pages=None, error=None):
        self.key = key
        self.pages = pages or []
        self.error = error

    def fetch_page(self, source, checkpoint, cursor):
        if self.error is not None:
            raise self.error
        return self.pages[cursor or 0]


class RunnerTests(_Base):
    def setUp(self):
        super().setUp()
        self.stored = []
        self._kept_sink = registry.sink_for('advisory')   # 119.6 registers the advisory store; restored below
        registry.register_sink('advisory', lambda src, recs, run: (self.stored.extend(recs) or (len(recs), 0, 0)))

    def tearDown(self):
        registry.unregister_sink('advisory')
        if self._kept_sink is not None:
            registry.register_sink('advisory', self._kept_sink)
        for key in ('src-a', 'src-b'):
            registry.unregister_fetcher(key)
        super().tearDown()

    def test_paginated_success_advances_checkpoint(self):
        src = make_source(enabled=True, checkpoint={'since': 'old'})
        rec = FeedRecord('advisory', 'CVE-2026-0001', {'title': 'x'})
        registry.register_fetcher(FakeFetcher('src-a', pages=[
            connector.Page(records=[rec, 'garbage'], next_cursor=1, checkpoint={'since': 'mid'}, http_status=200),
            connector.Page(records=[rec], next_cursor=None, checkpoint={'since': 'new'}, http_status=200)]))
        run = runner.run_source(src)
        src.refresh_from_db()
        self.assertTrue(run.ok)
        self.assertEqual((run.records_in, run.records_new, run.records_failed), (2, 2, 1))
        self.assertEqual(src.checkpoint, {'since': 'new'})
        self.assertEqual(run.checkpoint_before, {'since': 'old'})
        self.assertIsNotNone(src.last_success_at)
        self.assertEqual(health.source_health(src, has_fetcher=True).state, health.OK)

    def test_failure_is_redacted_keeps_checkpoint_and_is_never_healthy(self):
        src = make_source(enabled=True, auth_mode='bearer', credential=SECRET, checkpoint={'since': 'old'})
        registry.register_fetcher(FakeFetcher('src-a', error=safe_http.DownloadError(
            f'HTTP 401 for Bearer {SECRET}', status_code=401)))
        run = runner.run_source(src)
        src.refresh_from_db()
        self.assertFalse(run.ok)
        self.assertNotIn(SECRET, run.error + src.last_error)
        self.assertEqual(src.checkpoint, {'since': 'old'})
        self.assertEqual(src.consecutive_failures, 1)
        self.assertEqual(run.http_status, 401)
        h = health.source_health(src, has_fetcher=True)
        self.assertEqual(h.state, health.FAILING)
        self.assertFalse(h.healthy)

    def test_rate_limited_backs_off(self):
        src = make_source(enabled=True)
        registry.register_fetcher(FakeFetcher('src-a', error=safe_http.RateLimitedError('429', retry_after=600)))
        now = timezone.now()
        run = runner.run_source(src, now=now)
        src.refresh_from_db()
        self.assertEqual(src.rate_limited_until, now + timedelta(seconds=600))
        self.assertEqual(run.rate_limited_until, src.rate_limited_until)
        self.assertFalse(runner.due(src, now + timedelta(seconds=300)))
        self.assertEqual(health.source_health(src, now, has_fetcher=True).state, health.RATE_LIMITED)

    def test_disabled_source_never_runs_and_failures_back_off(self):
        src = make_source()
        registry.register_fetcher(FakeFetcher('src-a', pages=[connector.Page()]))
        with self.assertRaises(PermissionError):
            runner.run_source(src)
        self.assertFalse(IntelFetchRun.objects.exists())
        self.assertEqual(runner.run_due()['ran'], 0)
        src.enabled = True
        src.last_attempt_at = timezone.now()
        src.consecutive_failures = 3
        src.poll_interval_minutes = 60
        self.assertEqual(runner.next_due(src), src.last_attempt_at + timedelta(minutes=480))

    def test_stale_source_shows_its_last_success(self):
        now = timezone.now()
        src = make_source(enabled=True, poll_interval_minutes=60, last_success_at=now - timedelta(hours=5),
                          last_attempt_at=now - timedelta(hours=5))
        h = health.source_health(src, now, has_fetcher=True)
        self.assertEqual(h.state, health.STALE)
        self.assertEqual(h.last_success, src.last_success_at)
        self.assertEqual(health.source_health(make_source('src-b'), now).state, health.DISABLED)

    def test_run_due_isolates_failures_and_skips_sources_without_a_fetcher(self):
        make_source('src-a', enabled=True)
        make_source('src-b', enabled=True)
        registry.register_fetcher(FakeFetcher('src-a', error=RuntimeError('boom')))
        out = runner.run_due()
        self.assertEqual(out, {'ran': 1, 'skipped': 1, 'failed': 1})

    def test_fetcher_contract_and_dry_run_stores_nothing(self):
        with self.assertRaises(TypeError):
            registry.register_fetcher(object())
        src = make_source(enabled=True)
        registry.register_fetcher(FakeFetcher('src-a', pages=[connector.Page(
            records=[FeedRecord('advisory', 'A-1')])]))
        result = runner.run_source(src, dry_run=True)
        self.assertIsInstance(result, FetchResult)
        self.assertEqual(self.stored, [])
        self.assertFalse(IntelFetchRun.objects.exists())

    def test_connection_test_is_one_bounded_get(self):
        src = make_source()
        adapter, patch = fake_http({src.url: (200, {'Content-Type': 'application/json'}, b'{}')})
        with patch, mock.patch.object(ti_http, '_network_allowed', return_value=True):
            result = connector.GenericFeedConnector().test_connection(src)
        self.assertTrue(result.ok)
        self.assertEqual(len(adapter.seen), 1)
        self.assertNotIn('If-None-Match', adapter.seen[0][1])
        with mock.patch.object(ti_http, '_network_allowed', return_value=True):
            bad = connector.GenericFeedConnector().test_connection(make_source('src-b', url='http://10.0.0.1/x'))
        self.assertFalse(bad.ok)


# --- capability registry, adapters, built-in sources -------------------------------------------------------

class CapabilityTests(_Base):
    def test_migration_seeded_honest_declarations(self):
        row = CapabilityDeclaration.objects.get(provider_key='ninjaone', capability='device_inventory')
        self.assertEqual(row.status, 'partial')
        self.assertTrue(row.fixture_tested)
        self.assertFalse(row.live_tested)
        omada = CapabilityDeclaration.objects.get(provider_key='omada', capability='firmware_versions')
        self.assertFalse(omada.fixture_tested)        # no client tests: never claimed
        self.assertEqual(CapabilityDeclaration.objects.filter(live_tested_on__isnull=False).count(), 0)
        planned = CapabilityDeclaration.objects.get(provider_key='opnmgr', capability='firewall_inventory')
        self.assertEqual(planned.status, 'planned')
        self.assertFalse(planned.fixture_tested)

    def test_sync_is_idempotent_keeps_live_records_and_adds_adapters(self):
        row = CapabilityDeclaration.objects.get(provider_key='ninjaone', capability='device_inventory')
        row.live_tested_on, row.live_tested_by, row.live_test_note = timezone.localdate(), 'ops', 'tenant X'
        row.save()
        capabilities.sync_declarations()
        again = capabilities.sync_declarations()
        self.assertEqual((again['created'], again['updated']), (0, 0))
        row.refresh_from_db()
        self.assertTrue(row.live_tested)
        self.assertTrue(CapabilityDeclaration.objects.filter(provider_key='adapter:endpoint_local',
                                                             capability='endpoint_protection').exists())

    def test_live_tested_needs_by_and_note(self):
        row = CapabilityDeclaration.objects.get(provider_key='ninjaone', capability='device_inventory')
        row.live_tested_on = timezone.localdate()
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.save()

    def test_every_adapter_declares_capabilities(self):
        for a in adapters.registered():
            with self.subTest(adapter=a.key):
                self.assertTrue(a.capabilities)
                from threat_exposure.models.sources import CAPABILITIES
                self.assertTrue({c for c, _s in a.capabilities} <= {k for k, _l in CAPABILITIES})

    def test_adapter_setting_switches_an_adapter_off(self):
        keys = {a.key for a in adapters.available()}
        self.assertIn('website_monitor', keys)
        AdapterSetting.objects.create(adapter_key='website_monitor', enabled=False)
        self.assertNotIn('website_monitor', {a.key for a in adapters.available()})
        self.assertIn('website_monitor', {a.key for a in adapters.registered()})
        from threat_exposure.adapters import runner as adapter_runner
        result = adapter_runner.run_customer(self.a)
        self.assertNotIn('website_monitor', result)

    def test_connections_discovered_from_local_rows(self):
        found = {c['model']: c for c in capabilities.discover_connections()}
        self.assertIn('integrations.RMMConnection', found)
        self.assertEqual(found['integrations.RMMConnection']['total'], 0)


class BuiltinSourceTests(_Base):
    def test_no_sans_isc_and_generic_user_agent_only(self):
        keys = {s['key'] for s in builtin.BUILTIN_SOURCES}
        self.assertFalse(any('sans' in k or 'isc' in k for k in keys))
        self.assertFalse(any('isc.sans.edu' in s['url'] for s in builtin.BUILTIN_SOURCES))
        self.assertFalse(IntelSource.objects.exists())   # nothing created before an administrator acts

    def test_sync_creates_disabled_rows_idempotently_and_keeps_admin_settings(self):
        first = builtin.sync_builtin_sources()
        self.assertEqual(first['created'], len(builtin.BUILTIN_SOURCES))
        self.assertFalse(IntelSource.objects.filter(enabled=True).exists())
        kev = IntelSource.objects.get(key='cisa_kev')
        kev.enabled, kev.poll_interval_minutes = True, 720
        kev.save()
        again = builtin.sync_builtin_sources()
        self.assertEqual(again, {'created': 0, 'refreshed': 0})
        kev.refresh_from_db()
        self.assertTrue(kev.enabled)
        self.assertEqual(kev.poll_interval_minutes, 720)
        self.assertEqual(builtin.ensure_source('nvd').attribution, builtin.NVD_NOTICE)
        self.assertIsNone(builtin.ensure_source('nope'))


# --- administration pages ----------------------------------------------------------------------------------

def _no_network(*a, **k):
    raise AssertionError('outbound call during a page render')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SourcePageTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True)
        self.c = Client()
        self.c.force_login(self.su)
        self.src = builtin.ensure_source('cisa_kev')

    def test_switch_off_hides_the_pages(self):
        settings_on(threat_intel_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_sources')).status_code, 404)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_source', args=[self.src.pk])).status_code, 404)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_capabilities')).status_code, 404)
        self.assertTrue(IntelSource.objects.filter(pk=self.src.pk).exists())    # data kept

    def test_pages_render_without_any_outbound_call(self):
        IntelFetchRun.objects.create(source=self.src, started_at=timezone.now(), ok=False, error='timeout: slow')
        with mock.patch.object(safe_http, 'download_to_file', side_effect=_no_network), \
                mock.patch.object(ti_http, 'download', side_effect=_no_network):
            r = self.c.get(reverse('threat_exposure:ti_sources'))
            self.assertContains(r, 'National Vulnerability Database')
            self.assertContains(r, 'Never synchronized')
            r = self.c.get(reverse('threat_exposure:ti_source', args=[self.src.pk]))
            self.assertContains(r, 'timeout: slow')
            r = self.c.get(reverse('threat_exposure:ti_capabilities'))
            self.assertContains(r, 'Not live tested')
            self.assertContains(r, 'NinjaOne')

    def test_scoped_technician_and_missing_permission_are_refused(self):
        scoped = make_tech('ti-secadm', role_key='security_admin', orgs=[self.a])   # holds it at A only
        l1 = make_tech('ti-l1', role_key='tech_l1')
        for user in (scoped, l1):
            c = Client()
            c.force_login(user)
            with self.subTest(user=user.username):
                self.assertEqual(c.get(reverse('threat_exposure:ti_sources')).status_code, 403)
                self.assertEqual(c.post(reverse('threat_exposure:ti_source_toggle', args=[self.src.pk]),
                                        {'enabled': '1'}).status_code, 403)
                self.assertEqual(c.post(reverse('threat_exposure:ti_adapter_toggle', args=['website_monitor']),
                                        {'enabled': '0'}).status_code, 403)
        self.src.refresh_from_db()
        self.assertFalse(self.src.enabled)
        self.assertFalse(AdapterSetting.objects.exists())
        everywhere = make_tech('ti-secadm-all', role_key='security_admin')
        c = Client()
        c.force_login(everywhere)
        self.assertEqual(c.get(reverse('threat_exposure:ti_sources')).status_code, 200)

    def test_enable_disable_audited(self):
        self.c.post(reverse('threat_exposure:ti_source_toggle', args=[self.src.pk]), {'enabled': '1'})
        self.src.refresh_from_db()
        self.assertTrue(self.src.enabled)
        self.c.post(reverse('threat_exposure:ti_source_toggle', args=[self.src.pk]), {'enabled': '0'})
        self.assertEqual(AuditLog.objects.filter(extra_data__event='threat_intel_source_toggled').count(), 2)

    def test_credentials_write_only_and_never_in_the_audit_log(self):
        url = reverse('threat_exposure:ti_source', args=[self.src.pk])
        r = self.c.post(url, {'auth_mode': 'api_key', 'poll_interval_minutes': 360, 'new_credential': SECRET,
                              'url': self.src.url})
        self.assertEqual(r.status_code, 302)
        self.src.refresh_from_db()
        self.assertEqual(self.src.credential, SECRET)
        page = self.c.get(url).content.decode()
        self.assertNotIn(SECRET, page)
        self.assertIn('Stored (encrypted, never shown)', page)
        logs = ' '.join(str(e.extra_data) + e.description for e in AuditLog.objects.all())
        self.assertNotIn(SECRET, logs)
        self.assertIn('[replaced]', logs)
        self.c.post(url, {'auth_mode': 'api_key', 'poll_interval_minutes': 360, 'clear_credential': 'on'})
        self.src.refresh_from_db()
        self.assertEqual(self.src.credential, '')

    def test_custom_source_url_validated(self):
        custom = make_source('my-feed', kind='custom')
        r = self.c.post(reverse('threat_exposure:ti_source', args=[custom.pk]),
                        {'url': 'http://169.254.169.254/latest', 'auth_mode': 'none', 'poll_interval_minutes': 60})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'not allowed')

    def test_connection_test_rate_limited_and_audited(self):
        url = reverse('threat_exposure:ti_source_test', args=[self.src.pk])
        ok = connector.TestResult(True, 'Reached www.cisa.gov: HTTP 200', 200)
        with mock.patch.object(connector.FeedConnector, 'test_connection', return_value=ok) as tested:  # 119.6: KEV has its own fetcher
            for _i in range(12):
                self.c.post(url)
        self.assertEqual(tested.call_count, 10)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='threat_intel_source_test').count(), 10)

    def test_host_allowance_refuses_metadata_and_loopback(self):
        url = reverse('threat_exposure:ti_host_add')
        for host in ('169.254.169.254', '127.0.0.1', 'localhost', 'http://x/'):
            self.c.post(url, {'host': host, 'reason': 'x'})
        self.assertFalse(IntelHostAllowance.objects.exists())
        self.c.post(url, {'host': '10.0.0.5', 'reason': 'local mirror'})
        self.assertTrue(IntelHostAllowance.objects.filter(host='10.0.0.5').exists())

    def test_add_builtin_and_adapter_switch_and_live_record(self):
        self.c.post(reverse('threat_exposure:ti_sources_add_builtin'))
        self.assertEqual(IntelSource.objects.filter(is_builtin=True).count(), len(builtin.BUILTIN_SOURCES))
        self.c.post(reverse('threat_exposure:ti_adapter_toggle', args=['website_monitor']), {'enabled': '0'})
        self.assertFalse(AdapterSetting.is_enabled('website_monitor'))
        row = CapabilityDeclaration.objects.get(provider_key='ninjaone', capability='device_inventory')
        self.c.post(reverse('threat_exposure:ti_capability_live', args=[row.pk]),
                    {'live_tested_on': str(timezone.localdate()), 'live_test_note': 'Sandbox tenant, 12 devices'})
        row.refresh_from_db()
        self.assertTrue(row.live_tested)
        self.assertEqual(row.live_tested_by, self.su.get_username())
        future = timezone.localdate() + timedelta(days=3)
        other = CapabilityDeclaration.objects.get(provider_key='datto_rmm', capability='device_inventory')
        self.c.post(reverse('threat_exposure:ti_capability_live', args=[other.pk]),
                    {'live_tested_on': str(future), 'live_test_note': 'x'})
        other.refresh_from_db()
        self.assertFalse(other.live_tested)
