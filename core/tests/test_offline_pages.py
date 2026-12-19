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

    def test_navigation_keeps_the_pages_referrer(self):
        # 117.163: fetch(request, {cache}) rebuilt the request with the worker as
        # its referrer, so the server saw Referer /sw.js on every page request.
        node = shutil.which('node')
        if not node:
            self.skipTest('node not installed')
        src = Client().get('/sw.js').content.decode()
        m = re.search(r'^function navigationInit\(request\) \{.*?^\}', src, re.M | re.S)
        self.assertIsNotNone(m)
        script = m.group(0) + '''
const page = new Request('https://h.test/accounts/switch/3/',
                         {referrer: 'https://h.test/psa/tickets/', referrerPolicy: 'same-origin'});
const sent = new Request(page, navigationInit(page));
console.log(JSON.stringify([sent.referrer, sent.referrerPolicy, sent.cache]));'''
        res = subprocess.run([node, '-e', script], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), ['https://h.test/psa/tickets/', 'same-origin', 'no-cache'])
        self.assertNotIn("fetch(event.request, { cache: 'no-cache' })", src)

    def test_opened_as_a_page_goes_home(self):
        # 117.163: a navigation to /sw.js showed the script's source.
        r = Client().get('/sw.js', HTTP_SEC_FETCH_DEST='document')
        self.assertEqual((r.status_code, r['Location']), (302, '/'))
        for dest in ('serviceworker', None):
            extra = {'HTTP_SEC_FETCH_DEST': dest} if dest else {}
            r = Client().get('/sw.js', **extra)
            self.assertEqual(r.status_code, 200, dest)
            self.assertTrue(r['Content-Type'].startswith('application/javascript'), dest)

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


def _set_mode(mode, hours=24):
    from core.models import SystemSetting
    SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(
        offline_mode=mode, offline_retention_hours=hours)


def _request(user, path='/psa/my-work/', cookies=None, session=None):
    from django.contrib.sessions.backends.db import SessionStore
    req = RequestFactory().get(path)
    req.user = user
    if session is None:
        session = SessionStore()
        session.create()
    req.session = session
    req.COOKIES.update(cookies or {})
    return req


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MiddlewareTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        _set_mode('all')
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
        self.assertNotEqual(r[offline_pages.KEY_HEADER], 'anon')
        self.assertEqual(r[offline_pages.USER_HEADER], offline_pages.offline_key(self.tech))
        self.assertEqual(r[offline_pages.RETENTION_HEADER], str(24 * 3600))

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
        self.assertEqual(r[offline_pages.KEY_HEADER], 'anon')

    def test_no_store_and_query_strings_respected(self):
        req = _request(self.tech)

        def view(_request):
            resp = HttpResponse('<html><body>x</body></html>')
            resp['Cache-Control'] = 'no-store, private'
            return resp
        r = offline_pages.OfflinePageMiddleware(view)(req)
        self.assertNotIn(offline_pages.CACHE_HEADER, r)
        self.assertNotEqual(r[offline_pages.KEY_HEADER], 'anon')
        ok = offline_pages.OfflinePageMiddleware(lambda _r: HttpResponse('<p>x</p>'))(_request(self.tech))
        self.assertEqual(ok[offline_pages.CACHE_HEADER], '1')
        req = _request(self.tech, '/psa/my-work/?filter=mine')
        r = offline_pages.OfflinePageMiddleware(lambda _r: HttpResponse('<p>x</p>'))(req)
        self.assertNotIn(offline_pages.CACHE_HEADER, r)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SettingsGateTests(TestCase):
    """Offline access is off by default and follows the administrator's mode,
    including approved browsers only (managed devices)."""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.tech = _make_msp_tech(User.objects.create_user('gatetech', 'g@x.com', 'pw'))
        cls.other = _make_msp_tech(User.objects.create_user('gatetech2', 'g2@x.com', 'pw'))

    def _mw(self, req):
        return offline_pages.OfflinePageMiddleware(lambda _r: HttpResponse('<p>x</p>'))(req)

    def test_default_is_off(self):
        from core.models import SystemSetting
        self.assertEqual(SystemSetting().offline_mode, 'off')
        self.assertEqual(SystemSetting.get_settings().offline_mode, 'off')
        r = self._mw(_request(self.tech))
        self.assertEqual(r[offline_pages.KEY_HEADER], 'anon')
        self.assertNotIn(offline_pages.CACHE_HEADER, r)
        self.assertEqual(offline_pages.issue_binding(_request(self.tech)), '')

    def test_all_mode(self):
        _set_mode('all')
        r = self._mw(_request(self.tech))
        self.assertEqual(r[offline_pages.CACHE_HEADER], '1')

    def _device(self, user, status):
        from core.models import OfflineDevice
        token = uuid.uuid4().hex
        OfflineDevice.objects.create(user=user, label='Van', status=status,
                                     token_hash=offline_pages.hash_device_token(token))
        return {offline_pages.DEVICE_COOKIE: token}

    def test_managed_mode_needs_an_approved_browser(self):
        from core.models import OfflineDevice
        _set_mode('managed')
        self.assertEqual(offline_pages.state(_request(self.tech)).reason, 'device_missing')
        pending = self._device(self.tech, OfflineDevice.PENDING)
        st = offline_pages.state(_request(self.tech, cookies=pending))
        self.assertEqual((st.enabled, st.reason), (False, 'device_pending'))
        approved = self._device(self.tech, OfflineDevice.APPROVED)
        r = self._mw(_request(self.tech, cookies=approved))
        self.assertEqual(r[offline_pages.CACHE_HEADER], '1')
        # Another user signing in on that browser is not enrolled by it.
        st = offline_pages.state(_request(self.other, cookies=approved))
        self.assertEqual((st.enabled, st.reason), (False, 'device_missing'))
        # Revoked: off at the next request.
        OfflineDevice.objects.filter(status=OfflineDevice.APPROVED).update(status=OfflineDevice.REVOKED)
        r = self._mw(_request(self.tech, cookies=approved))
        self.assertEqual(r[offline_pages.KEY_HEADER], 'anon')
        self.assertNotIn(offline_pages.CACHE_HEADER, r)

    def test_retention_is_clamped(self):
        self.assertEqual(offline_pages.clamp_retention(500), offline_pages.RETENTION_MAX)
        self.assertEqual(offline_pages.clamp_retention(0), 1)
        _set_mode('all', hours=999)
        self.assertEqual(offline_pages.state(_request(self.tech)).retention_hours, offline_pages.RETENTION_MAX)


class BindingTests(TestCase):
    """Keys are bound to the verified session; forged, foreign, expired and
    earlier-session tokens do not replay automatically."""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        _set_mode('all', hours=2)
        cls.tech = _make_msp_tech(User.objects.create_user('bindtech', 'b@x.com', 'pw'))
        cls.other = _make_msp_tech(User.objects.create_user('bindtech2', 'b2@x.com', 'pw'))

    def test_session_key_rotates_with_the_session_and_org_switch_changes_page_key(self):
        a, b = _request(self.tech), _request(self.tech)
        self.assertNotEqual(offline_pages.session_key(a), offline_pages.session_key(b))
        self.assertEqual(len(offline_pages.session_key(a)), 32)
        before = offline_pages.page_key(a)
        a.session['current_organization_id'] = 99
        self.assertNotEqual(offline_pages.page_key(a), before)
        self.assertEqual(offline_pages.session_key(a), offline_pages.session_key(_request(self.tech, session=a.session)))

    def test_password_change_rotates_the_session_key(self):
        req = _request(self.tech)
        before = offline_pages.session_key(req)
        self.tech.set_password('another-pw-123!')
        self.assertNotEqual(offline_pages.session_key(_request(self.tech, session=req.session)), before)

    def test_verify(self):
        req = _request(self.tech)
        token = offline_pages.issue_binding(req)
        self.assertTrue(offline_pages.verify_binding(_request(self.tech, session=req.session), token).ok)
        # forged / tampered
        for bad in ('', 'abc', token[:-2] + 'xx', f'{self.tech.pk}:{"0" * 32}:1:sig'):
            res = offline_pages.verify_binding(_request(self.tech, session=req.session), bad)
            self.assertFalse(res.ok, bad)
            self.assertEqual(res.code, 'unverified')
        # another user replaying it
        self.assertEqual(offline_pages.verify_binding(_request(self.other), token).code, 'wrong_user')
        # same user, new sign-in: only with an explicit Send
        later = _request(self.tech)
        self.assertEqual(offline_pages.verify_binding(later, token).code, 'earlier_session')
        self.assertTrue(offline_pages.verify_binding(_request(self.tech), token, confirmed=True).ok)

    def test_expired(self):
        import time
        from unittest import mock
        req = _request(self.tech)
        with mock.patch('django.core.signing.time.time', return_value=time.time() - 3 * 3600):
            token = offline_pages.issue_binding(req)
        res = offline_pages.verify_binding(_request(self.tech, session=req.session), token, confirmed=True)
        self.assertEqual(res.code, 'expired')

    def test_replay_refusal_only_for_replays(self):
        req = RequestFactory().post('/x/', {'client_id': 'a' * 16})
        req.user, req.session = self.tech, _request(self.tech).session
        self.assertIsNone(offline_pages.replay_refusal(req))
        req = RequestFactory().post('/x/', {'offline_replay': '1', 'offline_binding': 'forged'})
        req.user, req.session = self.tech, _request(self.tech).session
        self.assertEqual(offline_pages.replay_refusal(req).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineSettingsViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('offadmin', 'oa@x.com', 'pw')
        cls.tech = _make_msp_tech(User.objects.create_user('offsettech', 'os@x.com', 'pw'))

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_superuser_only(self):
        r = self._client(self.tech).get('/core/settings/offline/')
        self.assertNotEqual(r.status_code, 200)
        r = self._client(self.tech).post('/core/settings/offline/', {'offline_mode': 'all',
                                                                     'offline_retention_hours': '24'})
        from core.models import SystemSetting
        self.assertEqual(SystemSetting.get_settings().offline_mode, 'off')
        self.assertEqual(self._client(self.admin).get('/core/settings/offline/').status_code, 200)

    def test_save_is_audited_and_bounded(self):
        from audit.models import AuditLog
        from core.models import SystemSetting
        c = self._client(self.admin)
        r = c.post('/core/settings/offline/', {'action': 'save', 'offline_mode': 'managed',
                                               'offline_retention_hours': '12'})
        self.assertEqual(r.status_code, 302)
        s = SystemSetting.get_settings()
        self.assertEqual((s.offline_mode, s.offline_retention_hours), ('managed', 12))
        log = AuditLog.objects.filter(extra_data__event='offline_settings').get()
        self.assertEqual(log.extra_data['after']['offline_mode'], 'managed')
        c.post('/core/settings/offline/', {'action': 'save', 'offline_mode': 'all',
                                           'offline_retention_hours': '500'})
        c.post('/core/settings/offline/', {'action': 'save', 'offline_mode': 'bogus',
                                           'offline_retention_hours': '5'})
        s = SystemSetting.get_settings()
        self.assertEqual((s.offline_mode, s.offline_retention_hours), ('managed', 12))

    def test_enrol_approve_revoke(self):
        from audit.models import AuditLog
        from core.models import OfflineDevice
        _set_mode('managed')
        tc = self._client(self.tech)
        r = tc.post('/core/offline/device/request/', {'label': 'Van tablet'})
        self.assertEqual(r.status_code, 302)
        token = r.cookies[offline_pages.DEVICE_COOKIE]
        self.assertTrue(token['httponly'])
        dev = OfflineDevice.objects.get()
        self.assertEqual((dev.user, dev.status, dev.label), (self.tech, 'pending', 'Van tablet'))
        self.assertEqual(dev.token_hash, offline_pages.hash_device_token(token.value))
        self.assertNotEqual(dev.token_hash, token.value)
        self.assertEqual(tc.get('/psa/my-work/')[offline_pages.KEY_HEADER], 'anon')
        ac = self._client(self.admin)
        ac.post('/core/settings/offline/', {'action': 'approve', 'device': dev.pk})
        self.assertEqual(tc.get('/psa/my-work/')[offline_pages.CACHE_HEADER], '1')
        ac.post('/core/settings/offline/', {'action': 'revoke', 'device': dev.pk})
        self.assertEqual(tc.get('/psa/my-work/')[offline_pages.KEY_HEADER], 'anon')
        events = set(AuditLog.objects.values_list('extra_data__event', flat=True))
        self.assertTrue({'offline_device_request', 'offline_device_approve', 'offline_device_revoke'} <= events)
        # A technician cannot approve their own browser.
        tc.post('/core/settings/offline/', {'action': 'approve', 'device': dev.pk})
        dev.refresh_from_db()
        self.assertEqual(dev.status, 'revoked')

    def test_customer_cannot_enrol(self):
        from core.models import OfflineDevice
        cust = User.objects.create_user('offcust2', 'c2@x.com', 'pw')
        self._client(cust).post('/core/offline/device/request/', {'label': 'x'})
        self.assertFalse(OfflineDevice.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReconnectCheckTests(TestCase):
    """On reconnect the server says which saved pages may stay."""

    def setUp(self):
        from accounts.models import Membership, Role
        from core.models import Organization
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        from psa.tests._base import _enable_psa_for
        _setup_seed()
        _enable_psa_global()
        _set_mode('all')
        self.org = Organization.objects.create(name='Chk', slug='chk-off')
        self.other_org = Organization.objects.create(name='Chk2', slug='chk2-off')
        _enable_psa_for(self.org)
        _enable_psa_for(self.other_org)
        self.tech = _make_msp_tech(User.objects.create_user('chktech', 'ck@x.com', 'pw'))
        Membership.objects.update_or_create(user=self.tech, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        kw = dict(queue=Queue.objects.first(), status=TicketStatus.objects.filter(is_terminal=False).first(),
                  priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first())
        self.mine = Ticket.objects.create(organization=self.org, subject='Mine', **kw)
        self.theirs = Ticket.objects.create(organization=self.other_org, subject='Theirs', **kw)
        self.client.force_login(self.tech)

    def _check(self, paths):
        return self.client.post('/core/offline/check/', json.dumps({'paths': paths}),
                                content_type='application/json').json()

    def test_revoked_access_dropped(self):
        mine, theirs = f'/psa/t/{self.mine.ticket_number}/', f'/psa/t/{self.theirs.ticket_number}/'
        d = self._check(['/psa/my-work/', mine, theirs, '/vault/'])
        self.assertTrue(d['enabled'])
        self.assertIn(mine, d['allowed'])
        self.assertIn('/psa/my-work/', d['allowed'])
        self.assertNotIn('/vault/', d['allowed'])
        self.assertTrue(d['binding'])
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.org])
        d = self._check(['/psa/my-work/', mine, theirs])
        self.assertIn(mine, d['allowed'])
        self.assertNotIn(theirs, d['allowed'])

    def test_turned_off_drops_everything(self):
        _set_mode('off')
        d = self._check(['/psa/my-work/'])
        self.assertEqual((d['enabled'], d['allowed'], d['page_key'], d['binding']), (False, [], 'anon', ''))

    def test_anonymous_refused(self):
        from django.test import Client as C
        r = C().post('/core/offline/check/', '{}', content_type='application/json')
        self.assertEqual(r.status_code, 302)
