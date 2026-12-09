"""21.1: read-only offline pages. The service worker keeps copies only of
the allow-listed technician pages (core/offline_pages.py); vault, secure
notes, secrets, settings and admin pages never match, the served /sw.js
carries exactly that policy, and responses are marked per user."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver

from core import offline_pages
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed

ALLOWED_ROUTES = {'psa:field_home', 'psa:my_work', 'psa:ticket_detail'}
SAMPLES = {'int': '7', 'str': 'PSA-2026-000001', 'slug': 'abc', 'uuid': str(uuid.uuid4()), 'path': 'a/b'}


def _route_paths():
    """(name, sample path) for every route-style URL pattern of the site."""
    out = []

    def walk(patterns, prefix, ns):
        for p in patterns:
            route = getattr(p.pattern, '_route', None)
            if route is None:
                continue  # regex patterns (none on the allow-list's prefixes)
            if isinstance(p, URLResolver):
                sub_ns = f'{ns}{p.namespace}:' if p.namespace else ns
                walk(p.url_patterns, prefix + route, sub_ns)
            elif isinstance(p, URLPattern):
                path = '/' + re.sub(r'<(?:(\w+):)?\w+>', lambda m: SAMPLES.get(m.group(1) or 'str', 'x'),
                                    prefix + route)
                out.append((f'{ns}{p.name}' if p.name else '', path))

    walk(get_resolver().url_patterns, '', '')
    return out


class AllowListTests(SimpleTestCase):

    def test_only_technician_pages_are_allowed(self):
        allowed = {name for name, path in _route_paths() if offline_pages.path_allowed(path)}
        self.assertTrue(allowed, 'no route matched the allow-list')
        self.assertLessEqual(allowed, ALLOWED_ROUTES)
        self.assertEqual(allowed, ALLOWED_ROUTES)

    def test_sensitive_routes_never_allowed(self):
        for name, path in _route_paths():
            if (path.startswith(('/vault/', '/admin/', '/settings/', '/core/secure-notes/', '/core/secret/',
                                 '/accounts/', '/account/', '/api/', '/portal/'))
                    or re.search(r'secret|secure|reveal|password|token', path)):
                self.assertFalse(offline_pages.path_allowed(path), f'{name} {path}')

    def test_examples(self):
        for good in ('/psa/field/', '/psa/my-work/', '/psa/t/PSA-2026-000123/'):
            self.assertTrue(offline_pages.path_allowed(good), good)
        for bad in ('/vault/', '/vault/7/', '/vault/7/reveal/', '/core/secure-notes/7/', '/core/secret/abc/',
                    '/admin/', '/admin/auth/user/', '/psa/t/PSA-1/secure-replies/3/reveal/',
                    '/psa/t/PSA-1/comment/', '/psa/my-work/?q=1', '/psa/t/../vault/', '/settings/',
                    '/accounts/profile/', '/psa/field/push/key/', 'psa/field/', ''):
            self.assertFalse(offline_pages.path_allowed(bad), bad)

    def test_static_worker_has_marker_and_keeps_nothing(self):
        src = (Path(settings.BASE_DIR) / 'static' / 'sw.js').read_text()
        self.assertIn(offline_pages.POLICY_MARKER, src)
        m = re.search(r'const OFFLINE_POLICY = /\*@@OFFLINE_POLICY@@\*/(\{.*?\});\n', src)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads(m.group(1))['allow'], [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ServedWorkerTests(TestCase):

    def test_served_worker_carries_the_policy(self):
        r = Client().get('/sw.js')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('application/javascript'))
        self.assertEqual(r['Service-Worker-Allowed'], '/')
        src = r.content.decode()
        self.assertNotIn(offline_pages.POLICY_MARKER, src)
        m = re.search(r'^const OFFLINE_POLICY = (\{.*\});$', src, re.M)
        policy = json.loads(m.group(1))   # the whole line is one JSON object
        self.assertEqual(policy, offline_pages.policy())
        # The JavaScript reads the same expressions: every one compiles in
        # Python too and the deny-list is checked first in both.
        for p in policy['allow'] + policy['deny']:
            re.compile(p)
        self.assertIn('if (DENY_RE.some((r) => r.test(path))) return false;', src)
        self.assertIn("no-store", src)
        node = shutil.which('node')
        if node:
            with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as fh:
                fh.write(src)
            try:
                res = subprocess.run([node, '--check', fh.name], capture_output=True, text=True, timeout=60)
                self.assertEqual(res.returncode, 0, res.stderr)
            finally:
                os.unlink(fh.name)
        # Pages are cached per user key and cleared on sign-out.
        self.assertIn('PAGE_CACHE_PREFIX + key', src)
        self.assertIn('logout', src)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MiddlewareTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.tech = _make_msp_tech(User.objects.create_user('swtech', 'sw@x.com', 'pw'))
        cls.other = _make_msp_tech(User.objects.create_user('swtech2', 'sw2@x.com', 'pw'))
        cls.customer = User.objects.create_user('swcust', 'swc@x.com', 'pw')

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_my_work_marked_for_technician(self):
        r = self._client(self.tech).get('/psa/my-work/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r[offline_pages.CACHE_HEADER], '1')
        self.assertEqual(r[offline_pages.KEY_HEADER], offline_pages.offline_key(self.tech))

    def test_keys_differ_per_user_and_anon(self):
        a, b = offline_pages.offline_key(self.tech), offline_pages.offline_key(self.other)
        self.assertNotEqual(a, b)
        r = Client().get('/account/login/')
        self.assertEqual(r[offline_pages.KEY_HEADER], 'anon')
        self.assertNotIn(offline_pages.CACHE_HEADER, r)

    def test_vault_and_secure_notes_never_marked(self):
        c = self._client(self.tech)
        for url in ('/vault/', '/core/secure-notes/'):
            r = c.get(url)
            self.assertNotIn(offline_pages.CACHE_HEADER, r, url)

    def test_customer_user_never_marked(self):
        r = self._client(self.customer).get('/psa/my-work/')
        self.assertNotIn(offline_pages.CACHE_HEADER, r)

    def test_no_store_and_query_strings_respected(self):
        rf = RequestFactory()
        req = rf.get('/psa/my-work/')
        req.user = self.tech

        def view(_request):
            resp = HttpResponse('<html><body>x</body></html>')
            resp['Cache-Control'] = 'no-store, private'
            return resp
        r = offline_pages.OfflinePageMiddleware(view)(req)
        self.assertNotIn(offline_pages.CACHE_HEADER, r)
        self.assertEqual(r[offline_pages.KEY_HEADER], offline_pages.offline_key(self.tech))
        ok = offline_pages.OfflinePageMiddleware(lambda _r: HttpResponse('<p>x</p>'))(req)
        self.assertEqual(ok[offline_pages.CACHE_HEADER], '1')
        req = rf.get('/psa/my-work/?filter=mine')
        req.user = self.tech
        r = offline_pages.OfflinePageMiddleware(lambda _r: HttpResponse('<p>x</p>'))(req)
        self.assertNotIn(offline_pages.CACHE_HEADER, r)
