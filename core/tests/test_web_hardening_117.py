"""Web hardening regression tests (roadmap 117.22 / 117.24, audit 2026-12-10).

Client address for rate limits and lockouts, forwarding headers, production
security settings, the shared rate-limit cache, read-once secret links,
Snyk remediation versions, fail2ban jail names, the M365 report redirect and
the client-side escaping of rack / closet / vehicle pages.
"""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import requests

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

ROOT = Path(__file__).resolve().parents[2]
TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]


def _request(peer, **meta):
    return RequestFactory().get('/', REMOTE_ADDR=peer, **meta)


@override_settings(TRUSTED_PROXY_CIDRS=['127.0.0.1/32', '::1/128'])
class ThrottleClientAddressTests(SimpleTestCase):
    """DRF throttles and axes key on the trusted-proxy-aware client address."""

    def setUp(self):
        from core import client_ip
        client_ip.reset_managed_cache()
        patcher = mock.patch('core.client_ip.managed_networks', return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_forged_forwarded_for_does_not_choose_the_throttle_bucket(self):
        from rest_framework.throttling import AnonRateThrottle
        throttle = AnonRateThrottle()
        a = throttle.get_ident(_request('203.0.113.7', HTTP_X_FORWARDED_FOR='198.51.100.1'))
        b = throttle.get_ident(_request('203.0.113.7', HTTP_X_FORWARDED_FOR='198.51.100.2'))
        self.assertEqual(a, '203.0.113.7')
        self.assertEqual(a, b)

    def test_client_behind_trusted_proxy_gets_its_own_bucket(self):
        from rest_framework.throttling import AnonRateThrottle
        ident = AnonRateThrottle().get_ident(_request('127.0.0.1', HTTP_X_FORWARDED_FOR='198.51.100.9'))
        self.assertEqual(ident, '198.51.100.9')

    def test_throttles_count_in_the_shared_rate_limit_cache(self):
        from django.core.cache import caches
        from rest_framework.throttling import SimpleRateThrottle
        # Same storage, not the same object: Django builds new cache objects after
        # any test's override_settings(CACHES=...), while the throttle keeps the one
        # it was given at import (core.proxy_headers); identity failed by test order.
        key = 'test-web-hardening-117-shared-throttle'
        SimpleRateThrottle.cache.set(key, 'seen', 30)
        try:
            self.assertEqual(caches['ratelimit'].get(key), 'seen')
            self.assertIsNone(caches['default'].get(key)
                              if django_settings.CACHES['default'] != django_settings.CACHES['ratelimit'] else None)
        finally:
            SimpleRateThrottle.cache.delete(key)
        self.assertEqual(django_settings.RATELIMIT_USE_CACHE, 'ratelimit')

    def test_axes_uses_the_trusted_proxy_client_address(self):
        from axes.helpers import get_client_ip_address
        self.assertEqual(django_settings.AXES_CLIENT_IP_CALLABLE, 'core.proxy_headers.client_ip_for_axes')
        spoofed = _request('203.0.113.7', HTTP_X_FORWARDED_FOR='198.51.100.1')
        self.assertEqual(get_client_ip_address(spoofed), '203.0.113.7')
        proxied = _request('127.0.0.1', HTTP_X_FORWARDED_FOR='198.51.100.9')
        self.assertEqual(get_client_ip_address(proxied), '198.51.100.9')


@override_settings(TRUSTED_PROXY_CIDRS=['127.0.0.1/32'])
class ForwardedProtoTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch('core.client_ip.managed_networks', return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        from core import proxy_headers
        proxy_headers._warned.clear()

    def _run(self, request):
        from core.proxy_headers import TrustedProxyHeadersMiddleware
        seen = {}

        def view(req):
            seen['proto'] = req.META.get('HTTP_X_FORWARDED_PROTO')
            return None
        TrustedProxyHeadersMiddleware(view)(request)
        return seen['proto']

    def test_middleware_runs_first(self):
        self.assertEqual(django_settings.MIDDLEWARE[0], 'core.proxy_headers.TrustedProxyHeadersMiddleware')

    @override_settings(STRICT_PROXY_HEADERS=True)
    def test_strict_mode_drops_https_claim_from_an_untrusted_peer(self):
        self.assertIsNone(self._run(_request('192.0.2.50', HTTP_X_FORWARDED_PROTO='https')))

    @override_settings(STRICT_PROXY_HEADERS=True)
    def test_strict_mode_keeps_the_header_from_a_trusted_proxy(self):
        self.assertEqual(self._run(_request('127.0.0.1', HTTP_X_FORWARDED_PROTO='https')), 'https')
        # gunicorn's unix socket: no peer address, a local process
        self.assertEqual(self._run(_request('', HTTP_X_FORWARDED_PROTO='https')), 'https')

    def test_strict_when_the_setting_is_missing(self):
        # 117.70: the middleware's own fallback is strict too (the shipped settings
        # default is pinned by ProductionSettingsTests).
        from django.conf import settings as live
        with override_settings():
            del live.STRICT_PROXY_HEADERS
            self.assertIsNone(self._run(_request('192.0.2.50', HTTP_X_FORWARDED_PROTO='https')))

    @override_settings(STRICT_PROXY_HEADERS=True)
    def test_strict_mode_keeps_headers_from_local_and_listed_proxies(self):
        # Local reverse proxy over IPv6 loopback, and a proxy listed in
        # TRUSTED_PROXY_CIDRS or in Settings > trusted proxies.
        with override_settings(TRUSTED_PROXY_CIDRS=['127.0.0.1/32', '::1/128', '192.0.2.10/32']):
            self.assertEqual(self._run(_request('::1', HTTP_X_FORWARDED_PROTO='https')), 'https')
            self.assertEqual(self._run(_request('192.0.2.10', HTTP_X_FORWARDED_PROTO='https')), 'https')
        import ipaddress
        with mock.patch('core.client_ip.managed_networks',
                        return_value=[ipaddress.ip_network('198.51.100.0/30')]):
            self.assertEqual(self._run(_request('198.51.100.2', HTTP_X_FORWARDED_PROTO='https')), 'https')

    @override_settings(STRICT_PROXY_HEADERS=True)
    def test_strict_mode_drops_every_forwarding_header_and_warns_once(self):
        from core.proxy_headers import TrustedProxyHeadersMiddleware
        seen = {}

        def view(req):
            seen.update({k: req.META.get(k) for k in ('HTTP_X_FORWARDED_HOST', 'HTTP_FORWARDED',
                                                      'HTTP_X_FORWARDED_PORT', 'HTTP_X_FORWARDED_SSL')})
        with self.assertLogs('security.proxy', level='WARNING') as logs:
            for _ in range(2):
                TrustedProxyHeadersMiddleware(view)(_request(
                    '192.0.2.51', HTTP_X_FORWARDED_HOST='evil.example', HTTP_FORWARDED='proto=https',
                    HTTP_X_FORWARDED_PORT='443', HTTP_X_FORWARDED_SSL='on'))
        self.assertEqual(set(seen.values()), {None})
        self.assertEqual(len(logs.records), 1)
        self.assertIn('Ignored', logs.output[0])
        self.assertIn('192.0.2.51', logs.output[0])

    @override_settings(STRICT_PROXY_HEADERS=False)
    def test_logging_only_mode_keeps_the_header_and_warns_once(self):
        with self.assertLogs('security.proxy', level='WARNING') as logs:
            self.assertEqual(self._run(_request('192.0.2.50', HTTP_X_FORWARDED_PROTO='https')), 'https')
            self._run(_request('192.0.2.50', HTTP_X_FORWARDED_PROTO='https'))
        self.assertEqual(len(logs.records), 1)
        self.assertIn('192.0.2.50', logs.output[0])


class ProductionSettingsTests(SimpleTestCase):
    """config/settings.py evaluated the way a production process does (DEBUG
    off, no .env), in a separate interpreter."""

    SCRIPT = r'''
import json, os, sys
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
from config import settings as s
print(json.dumps({
    'csp_report_only': s.CSP_REPORT_ONLY, 'csrf_origins': s.CSRF_TRUSTED_ORIGINS,
    'session_secure': s.SESSION_COOKIE_SECURE, 'session_httponly': s.SESSION_COOKIE_HTTPONLY,
    'session_samesite': s.SESSION_COOKIE_SAMESITE, 'csrf_secure': s.CSRF_COOKIE_SECURE,
    'hsts': s.SECURE_HSTS_SECONDS, 'ssl_redirect': s.SECURE_SSL_REDIRECT, 'xfo': s.X_FRAME_OPTIONS,
    'nosniff': s.SECURE_CONTENT_TYPE_NOSNIFF, 'referrer': s.SECURE_REFERRER_POLICY,
    'cors': s.CORS_ALLOWED_ORIGINS, 'cors_regex': s.CORS_URLS_REGEX, 'strict_proxy': s.STRICT_PROXY_HEADERS,
    'axes_ip': s.AXES_CLIENT_IP_CALLABLE, 'ratelimit_cache': s.CACHES['ratelimit'],
    'ratelimit_use': s.RATELIMIT_USE_CACHE, 'frame_ancestors': [str(v) for v in s.CSP_POLICY['frame-ancestors']],
    'script_src': [str(v) for v in s.CSP_POLICY['script-src']], 'debug': s.DEBUG,
    'first_mw': s.MIDDLEWARE[0],
}))
'''

    def _settings(self, **extra):
        tmp = tempfile.mkdtemp()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('CSP_', 'SECURE_', 'SESSION_', 'CSRF_', 'DEBUG', 'ALLOWED_HOSTS',
                                    'STRICT_PROXY', 'RATELIMIT', 'CORS'))}
        env.update({
            'DEBUG': 'False', 'SECRET_KEY': 'settings-test-only-' + 'x' * 40,
            'API_KEY_SECRET': 'settings-test-only-api-' + 'y' * 40,
            'APP_MASTER_KEY': 'ZGVtby1vbmx5LWtleS1mb3ItZG9jcy1zY3JlZW5zISE=',
            'ALLOWED_HOSTS': 'psa.example.com', 'ITDOCS_LOG_DIR': tmp,
            'RATELIMIT_CACHE_DIR': os.path.join(tmp, 'rl'),
            'PYTHONPATH': os.pathsep.join([str(ROOT)] + [p for p in sys.path if p and 'site-packages' not in p
                                                         and p.startswith('/home/')]),
        })
        env.update(extra)
        out = subprocess.run([sys.executable, '-c', self.SCRIPT], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return json.loads(out.stdout.strip().splitlines()[-1]), tmp

    def test_production_defaults(self):
        s, tmp = self._settings()
        self.assertFalse(s['debug'])
        self.assertFalse(s['csp_report_only'], 'CSP is enforced by default')
        self.assertEqual(s['script_src'][0], "'self'")
        self.assertNotIn("'unsafe-inline'", s['script_src'])
        self.assertEqual(s['frame_ancestors'], ["'none'"])
        self.assertEqual(s['csrf_origins'], ['https://psa.example.com'])
        self.assertTrue(s['session_secure'] and s['csrf_secure'] and s['session_httponly'])
        self.assertEqual(s['session_samesite'], 'Lax')
        self.assertGreaterEqual(s['hsts'], 31536000)
        self.assertTrue(s['ssl_redirect'])
        self.assertEqual(s['xfo'], 'DENY')
        self.assertTrue(s['nosniff'])
        self.assertEqual(s['referrer'], 'strict-origin-when-cross-origin')
        self.assertEqual(s['cors'], [])
        self.assertEqual(s['cors_regex'], r'^/api/')
        self.assertTrue(s['strict_proxy'], '117.70: forwarded scheme headers from untrusted peers are ignored by default')
        self.assertEqual(s['axes_ip'], 'core.proxy_headers.client_ip_for_axes')
        self.assertEqual(s['first_mw'], 'core.proxy_headers.TrustedProxyHeadersMiddleware')
        # Rate-limit counters: a private file cache shared by all workers.
        self.assertEqual(s['ratelimit_use'], 'ratelimit')
        self.assertTrue(s['ratelimit_cache']['BACKEND'].endswith('FileBasedCache'))
        mode = stat.S_IMODE(os.stat(os.path.join(tmp, 'rl')).st_mode)
        self.assertEqual(mode & 0o077, 0)

    def test_strict_proxy_headers_can_be_turned_off(self):
        for value in ('False', 'false', '0', 'off'):
            s, _ = self._settings(STRICT_PROXY_HEADERS=value)
            self.assertFalse(s['strict_proxy'], value)
        s, _ = self._settings(STRICT_PROXY_HEADERS='True')
        self.assertTrue(s['strict_proxy'])

    def test_plain_http_origins_only_without_the_https_redirect(self):
        s, _ = self._settings(SECURE_SSL_REDIRECT='False')
        self.assertIn('http://psa.example.com', s['csrf_origins'])

    def test_report_only_and_unusable_cache_dir_fall_back(self):
        tmp = tempfile.mkdtemp()
        open_dir = os.path.join(tmp, 'shared')
        os.makedirs(open_dir)
        os.chmod(open_dir, 0o777)  # group/world writable: never used for the file cache
        s, _ = self._settings(CSP_REPORT_ONLY='True', RATELIMIT_CACHE_DIR=open_dir)
        self.assertTrue(s['csp_report_only'])
        self.assertTrue(s['ratelimit_cache']['BACKEND'].endswith('LocMemCache'))


class SecureLinkRaceTests(TestCase):
    def setUp(self):
        from core.models import SecureNote
        self.sender = User.objects.create_user('sender117', password='x-Password-117')
        self.SecureNote = SecureNote

    def _note(self, **kw):
        note = self.SecureNote(sender=self.sender, title='t', link_only=True, **kw)
        note.set_content('the secret')
        note.save()
        return note

    def test_read_once_link_can_be_claimed_only_once(self):
        from core.securenotes_views import _claim_link_view
        note = self._note(read_once=True)
        first, second = self.SecureNote.objects.get(pk=note.pk), self.SecureNote.objects.get(pk=note.pk)
        self.assertTrue(_claim_link_view(first))
        self.assertFalse(_claim_link_view(second), 'a request that loaded the note at the same time is refused')
        note.refresh_from_db()
        self.assertTrue(note.is_deleted)
        self.assertEqual(note.read_count, 1)

    def test_max_views_is_never_exceeded(self):
        from core.securenotes_views import _claim_link_view
        note = self._note(max_views=2)
        copies = [self.SecureNote.objects.get(pk=note.pk) for _ in range(4)]
        self.assertEqual([_claim_link_view(c) for c in copies], [True, True, False, False])
        note.refresh_from_db()
        self.assertEqual(note.read_count, 2)
        self.assertTrue(note.is_deleted)

    def test_second_post_of_a_read_once_link_shows_nothing(self):
        note = self._note(read_once=True)
        raw = note.generate_access_token()
        note.save()
        url = reverse('core:secure_note_view_link', args=[raw])
        with override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False):
            first = self.client.post(url)
            second = self.client.post(url)
        self.assertContains(first, 'the secret')
        self.assertNotContains(second, 'the secret')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SnykRemediationVersionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root117', 'r@example.com', 'x-Password-117')
        self.client.force_login(self.admin)

    def _scan(self):
        from core.models import SnykScan
        SnykScan.objects.create(scan_id='s117', status='completed', vulnerabilities={'vulnerabilities': [
            {'moduleName': 'Pillow', 'fixedIn': ['12.1.1']}]})

    def test_version_not_reported_by_a_scan_is_refused(self):
        self._scan()
        with mock.patch('subprocess.run') as run, mock.patch('os.path.exists', return_value=True):
            r = self.client.post(reverse('core:apply_snyk_remediation'),
                                 {'package': 'Pillow', 'version': '0.0.1'})
            r2 = self.client.post(reverse('core:apply_snyk_remediation'),
                                  {'package': 'requests-evil', 'version': '1.0'})
        self.assertFalse(r.json()['success'])
        self.assertFalse(r2.json()['success'])
        run.assert_not_called()

    def test_remediation_argument_requires_a_valid_scan_pair(self):
        from core.settings_views.snyk import _reported_requirement

        index = {'pillow': {'12.1.1'}, 'other': {'9.9.9'}}
        self.assertEqual(_reported_requirement(index, 'Pillow', '12.1.1'), 'pillow==12.1.1')
        self.assertIsNone(_reported_requirement(index, 'pillow', '9.9.9'))
        for name, version in [('x\n', '1'), ('x', '1\n'), ('--help', '1'),
                              ('x', '1 --user'), ('x', ['1']), (42, '1')]:
            with self.subTest(name=name, version=version):
                self.assertIsNone(_reported_requirement({str(name): [str(version)]}, name, version))

    def test_remediation_field_errors_are_consistent(self):
        from core.settings_views.snyk import _remediation_input_error

        self.assertIsNone(_remediation_input_error('My_package-2', '1.0.1-rc1'))
        for invalid in ('--help', 'name\n', 'a b', ['1'], 42, None):
            with self.subTest(invalid=invalid):
                self.assertEqual(_remediation_input_error(invalid, '1'), 'Invalid package name')
                self.assertEqual(_remediation_input_error('x', invalid), 'Invalid version format')

    def test_reported_fix_version_is_installed(self):
        self._scan()
        done = subprocess.CompletedProcess([], 0, 'ok', '')
        # Installed version older than the reported fix, so the upgrade-only
        # rule (117.14) allows it.
        with mock.patch('subprocess.run', return_value=done) as run, \
                mock.patch('os.path.exists', return_value=True), \
                mock.patch('importlib.metadata.version', return_value='10.0.0'):
            r = self.client.post(reverse('core:apply_snyk_remediation'),
                                 {'package': 'pillow', 'version': '12.1.1'})
        self.assertTrue(r.json()['success'])
        self.assertIn('pillow==12.1.1', run.call_args[0][0])

    def test_fix_all_skips_unreported_versions(self):
        self._scan()
        with mock.patch('subprocess.run') as run, mock.patch('os.path.exists', return_value=True):
            r = self.client.post(reverse('core:fix_all_snyk_vulnerabilities'), {'vulnerabilities': json.dumps(
                [{'package': 'Pillow', 'version': '9.9.9'}])})
        run.assert_not_called()
        self.assertIn('Not a fix version', r.content.decode())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class Fail2banJailNameTests(TestCase):
    def test_jail_name_is_validated_before_the_helper(self):
        admin = User.objects.create_superuser('root117b', 'r@example.com', 'x-Password-117')
        self.client.force_login(admin)
        with mock.patch('core.fail2ban_views.run_fail2ban_command') as run:
            self.client.post(reverse('core:fail2ban_unban_ip'),
                             {'ip_address': '203.0.113.5', 'jail_name': '--help'})
        run.assert_not_called()


class M365ReportRedirectTests(SimpleTestCase):
    def test_redirect_target_goes_through_the_guard(self):
        from core.safe_http import UnsafeURLError
        from integrations.providers.m365 import _fetch_report_redirect
        with self.assertRaises(UnsafeURLError):
            _fetch_report_redirect('http://reports.example.com/file.csv')
        with mock.patch('core.safe_http.socket.getaddrinfo',
                        return_value=[(2, 1, 6, '', ('169.254.169.254', 443))]):
            with self.assertRaises((UnsafeURLError, requests.exceptions.ConnectionError)):
                _fetch_report_redirect('https://blob.example.com/report.csv')


class ClientSideEscapingTests(SimpleTestCase):
    """Server data reaches innerHTML only through an escaping helper."""

    def _template(self, name):
        return (ROOT / 'templates' / name).read_text()

    def test_rack_page_escapes_device_and_connection_fields(self):
        t = self._template('monitoring/rack_detail.html')
        for raw in ('padding-bottom:4px;">${device.name}', '>${device.name} (U', 'italic;">${device.notes}',
                    'Host&nbsp;</span>${device.hostname}', '▊</span> ${conn.from_device_name}',
                    '▊</span> ${conn.to_device_name}', '${deviceInfo.asset_name}', '${asset.name ||',
                    '<div class="toast-body">${message}', "': ' + port.description", '${e.message}'):
            self.assertNotIn(raw, t)
        self.assertIn('const _e = v => RackElevation.esc(v);', t)

    def test_closet_page_escapes_port_and_asset_fields(self):
        t = self._template('monitoring/network_closet_detail.html')
        for raw in ('${deviceInfo.asset_name}', '${asset.name ||', '${data.error}', '${e.message}',
                    "': '+port.description"):
            self.assertNotIn(raw, t)

    def test_vehicle_damage_tooltip_escapes_description(self):
        t = self._template('vehicles/vehicle_detail.html')
        for raw in ('${d.description}', '${d.severityLabel}', '${p.filename}', '${p.url}'):
            self.assertNotIn(raw, t)

    def test_markup_dispatcher_refuses_code_evaluation_and_script_urls(self):
        js = (ROOT / 'static' / 'js' / 'csp-events.js').read_text()
        self.assertIn('REFUSED_NAMES', js)
        for name in ('eval', 'Function', 'setTimeout', 'constructor', '__proto__'):
            self.assertRegex(js, r'var REFUSED_NAMES = /[^\n]*\b' + re.escape(name) + r'\b')
        self.assertIn("openTo.protocol === 'https:'", js)


class InclusionTagNonceTests(SimpleTestCase):
    """With the CSP enforced, an inline script rendered by an inclusion tag
    needs the page's nonce (the Office choice on Add Document lost it)."""

    def test_office_inline_choice_carries_the_page_nonce(self):
        from office.templatetags import office_tags
        with mock.patch.object(office_tags, 'office_new_menu', return_value={'show': True}):
            data = office_tags.office_new_inline({'csp_nonce': 'n0nce117'})
        self.assertEqual(data['csp_nonce'], 'n0nce117')

    def test_inclusion_templates_with_inline_scripts_get_a_nonce(self):
        import ast
        tags = {}
        for path in ROOT.glob('*/templatetags/*.py'):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    for dec in node.decorator_list:
                        if (isinstance(dec, ast.Call) and getattr(dec.func, 'attr', '') == 'inclusion_tag'
                                and dec.args and isinstance(dec.args[0], ast.Constant)):
                            tags[dec.args[0].value] = (path, node.name)
        for template, (path, func) in tags.items():
            candidates = list(ROOT.glob(f'templates/{template}')) + list(ROOT.glob(f'*/templates/{template}'))
            if not candidates:
                continue
            body = candidates[0].read_text()
            if re.search(r'<script(?![^>]*\bsrc=)', body):
                self.assertIn('csp_nonce', path.read_text(),
                              f'{template} has an inline script; {func} must pass csp_nonce')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MalformedFilterTests(TestCase):
    """Found by the authenticated DAST run (117.23): malformed query values
    failed these pages with a server error instead of being refused or ignored."""

    def setUp(self):
        self.client.force_login(User.objects.create_superuser('root117c', 'r@example.com', 'x-Password-117'))

    def test_malformed_values_do_not_cause_server_errors(self):
        for url in ('/vehicles/inventory/?vehicle=../../etc/passwd',
                    '/settings/security/technician-access/?preview_user=1&preview_org=c:/Windows/system.ini',
                    '/security/alerts/?client=www.example.com&start=not-a-date&end=2026-02-31',
                    '/reports/asset-lifecycle/?threshold=()%20{%20:;};',
                    '/psa/ai/profiles/?edit=()%20{%20:;};',
                    '/locations/create/?organization_id=()%20{%20:;};',
                    '/assets/vendors/999999/edit/',
                    '/reports/analytics/events/'):
            response = self.client.get(url)
            self.assertLess(response.status_code, 500, url)
