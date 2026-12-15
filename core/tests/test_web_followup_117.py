"""Web hardening follow-ups (roadmap 117.71, 117.73, 117.74, 117.85-117.88).

Settings pages show server text as text; mobile second-factor tokens live in
the cross-worker cache; the Content Security Policy's image sources and
reporting; network-scan upload permissions; audit rows record the client
address behind a trusted proxy; two functional fixes found by the DAST scan;
test runs keep out of the deployment's log files.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

ROOT = Path(__file__).resolve().parents[2]
TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SETTINGS_PAGES = ('core/settings_ai.html', 'core/settings_kb_import.html', 'core/settings_snyk.html',
                  'core/settings_sms.html', 'integrations/integration_detail.html')


class SettingsPageEscapingTests(SimpleTestCase):
    """117.71: server and error text reaches innerHTML only through _e() -- or, since 117.83 on the
    SMS page, is set with textContent."""

    def test_every_interpolation_in_markup_is_escaped(self):
        for name in SETTINGS_PAGES:
            text = (ROOT / 'templates' / name).read_text()
            self.assertTrue('function _e(v)' in text or 'textContent' in text, name)
            for m in re.finditer(r'\$\{([^}]*)\}', text):
                expr = m.group(1).strip()
                if re.match(r'(data|error|status|stats|provider)\b', expr) and ' ? ' not in expr:
                    self.fail(f'{name}: unescaped ${{{expr}}}')
            for raw in ("' + data.message + '", "' + error.message + '", "' + stats.errors + '"):
                self.assertNotIn(raw, text, name)

    def test_escaper_covers_markup_characters(self):
        text = (ROOT / 'templates' / 'core' / 'settings_ai.html').read_text()
        m = re.search(r'function _e\(v\) \{.*\}', text)
        if m is None:
            # 113.15: the AI pages build alerts with textContent and set no
            # markup from script at all.
            self.assertIn('createTextNode', text)
            self.assertNotIn('innerHTML', text)
            return
        for ch in ('&amp;', '&lt;', '&gt;', '&quot;', '&#39;'):
            self.assertIn(ch, m.group(0))


class MobileMfaTokenCacheTests(TestCase):
    """117.73: MFA challenge tokens use the shared counter cache."""

    def setUp(self):
        self.user = User.objects.create_user('mfa-cache-117', password='x-Password-117')

    def test_tokens_use_the_shared_counter_cache(self):
        from api_mobile import auth_utils
        from core.proxy_headers import shared_counter_cache
        store = mock.MagicMock(wraps=shared_counter_cache())
        with mock.patch('core.proxy_headers.shared_counter_cache', return_value=store):
            token = auth_utils.issue_mfa_token(self.user)
            self.assertEqual(auth_utils.consume_mfa_token(token), self.user)
        store.set.assert_called_once()
        self.assertTrue(store.set.call_args[0][0].startswith(auth_utils.MFA_CACHE_PREFIX))

    def test_token_is_single_use(self):
        from api_mobile import auth_utils
        token = auth_utils.issue_mfa_token(self.user)
        self.assertEqual(auth_utils.consume_mfa_token(token), self.user)
        self.assertIsNone(auth_utils.consume_mfa_token(token))

    def test_concurrent_use_loses_when_the_delete_found_nothing(self):
        """Two workers read the token; only the one whose delete removed it wins."""
        from api_mobile import auth_utils
        store = mock.MagicMock()
        store.get.return_value = self.user.pk
        store.delete.return_value = False
        with mock.patch('core.proxy_headers.shared_counter_cache', return_value=store):
            self.assertIsNone(auth_utils.consume_mfa_token('t'))

    def test_file_cache_is_used_across_processes(self):
        """With the file cache configured, a token issued in one process is
        visible to another (what two gunicorn workers do)."""
        from django.core.cache.backends.filebased import FileBasedCache
        tmp = tempfile.mkdtemp()
        os.chmod(tmp, 0o700)
        a = FileBasedCache(tmp, {})
        a.set('mobile_mfa_token:x', 5, 60)
        b = FileBasedCache(tmp, {})
        self.assertEqual(b.get('mobile_mfa_token:x'), 5)
        self.assertTrue(b.delete('mobile_mfa_token:x'))
        self.assertFalse(a.delete('mobile_mfa_token:x'))


class CspPolicyTests(SimpleTestCase):
    """117.74: image sources narrowed; Reporting API endpoint next to report-uri."""

    def test_img_src_has_no_blanket_https(self):
        img = [str(v) for v in django_settings.CSP_POLICY['img-src']]
        self.assertNotIn('https:', img)
        self.assertNotIn('*', img)
        self.assertIn("'self'", img)
        self.assertIn('https://*.tile.openstreetmap.org', img)
        self.assertIn('https://server.arcgisonline.com', img)

    def test_extra_image_hosts_accept_only_https_hosts(self):
        from config.settings import _csp_hosts
        self.assertEqual(
            _csp_hosts("https://images.example.com, https:, *, http://x.example.com, 'unsafe-inline', "
                       "https://*.cdn.example.net:8443/, https://a.example.com/path, data:"),
            ['https://images.example.com', 'https://*.cdn.example.net:8443'])
        self.assertEqual(_csp_hosts(''), [])

    def test_scripts_allow_no_inline_code(self):
        self.assertNotIn("'unsafe-inline'", [str(v) for v in django_settings.CSP_POLICY['script-src']])
        self.assertEqual([str(v) for v in django_settings.CSP_POLICY['script-src-attr']], ["'none'"])

    @override_settings(CSP_REPORT_URI='/csp-report/', CSP_REPORT_ONLY=False, ALLOWED_HOSTS=['psa.example.com'])
    def test_secure_response_names_a_reporting_endpoint(self):
        from core.csp_middleware import REPORT_GROUP, build_csp_header
        request = RequestFactory().get('/', secure=True, HTTP_HOST='psa.example.com')
        response = HttpResponse('<html></html>')
        header, value, extra = build_csp_header(request, response)
        self.assertEqual(header, 'Content-Security-Policy')
        self.assertIn('report-uri /csp-report/', value)
        self.assertIn(f'report-to {REPORT_GROUP}', value)
        self.assertEqual(extra['Reporting-Endpoints'], f'{REPORT_GROUP}="https://psa.example.com/csp-report/"')
        self.assertNotIn('img-src https:', value)

    def test_base_template_has_no_static_style_attributes(self):
        text = (ROOT / 'templates' / 'base.html').read_text()
        attrs = re.findall(r'style="[^"]*"', text)
        # Only the user's own background image / colour remains.
        self.assertTrue(all('user_background' in a or 'background' in a for a in attrs), attrs)
        self.assertLessEqual(len(attrs), 2)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RoadmapPageImageTests(TestCase):
    """117.74: the in-app roadmap shows the release badge as text."""

    def test_roadmap_page_loads_no_remote_images(self):
        from django.core.cache import cache
        cache.clear()
        c = Client()
        c.force_login(User.objects.create_user('roadmap-117', password='x-Password-117'))
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        response = c.get('/core/roadmap/')
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn('img.shields.io', body)
        self.assertIsNone(re.search(r'<img[^>]+src="https?://', body))
        self.assertIn('Latest release', body)


@override_settings(TRUSTED_PROXY_CIDRS=['127.0.0.1/32', '::1/128'])
class AuditClientAddressTests(TestCase):
    """117.86: audit rows record the client behind a trusted proxy, not the proxy."""

    def setUp(self):
        from core import client_ip
        client_ip.reset_managed_cache()

    def test_no_audit_call_takes_remote_addr_directly(self):
        offenders = []
        pattern = re.compile(r"ip_address\s*=\s*\(?\s*(request\.)?META\.get\(\s*['\"]REMOTE_ADDR|"
                             r"ip_address\s*=\s*\(?\s*meta\.get\(\s*['\"]REMOTE_ADDR")
        for path in ROOT.glob('*/**/*.py'):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(('venv/', 'scripts/', 'node_modules/')) or '/tests' in rel or 'test' in path.name:
                continue
            if pattern.search(path.read_text(errors='ignore')):
                offenders.append(rel)
        self.assertEqual(offenders, [])

    def test_customer360_audit_records_the_forwarded_client(self):
        from audit.models import AuditLog
        from core.models import Organization
        from customer360.policies import _audit
        org = Organization.objects.create(name='Audit IP Co', slug='audit-ip-117')
        user = User.objects.create_user('audit-ip-117', password='x-Password-117')
        request = RequestFactory().post('/x/', REMOTE_ADDR='127.0.0.1', HTTP_X_FORWARDED_FOR='203.0.113.9')
        _audit(user, 'update', org, 'policy', org, 'changed', request=request)
        self.assertEqual(AuditLog.objects.latest('pk').ip_address, '203.0.113.9')

    def test_guard_write_records_the_forwarded_client(self):
        from audit.guard import require_audit
        user = User.objects.create_user('audit-ip-117b', password='x-Password-117')
        request = RequestFactory().post('/x/', REMOTE_ADDR='127.0.0.1', HTTP_X_FORWARDED_FOR='198.51.100.7')
        row = require_audit('test', user=user, action='update', request=request, description='x')
        self.assertEqual(row.ip_address, '198.51.100.7')

    def test_forged_prefix_from_an_untrusted_peer_is_ignored(self):
        from audit.guard import require_audit
        user = User.objects.create_user('audit-ip-117c', password='x-Password-117')
        request = RequestFactory().post('/x/', REMOTE_ADDR='192.0.2.10', HTTP_X_FORWARDED_FOR='10.0.0.1')
        row = require_audit('test', user=user, action='update', request=request, description='x')
        self.assertEqual(row.ip_address, '192.0.2.10')


class NetworkScanUploadPermissionTests(TestCase):
    """117.85: the scan upload needs asset create/edit rights in a customer in reach."""

    def setUp(self):
        from accounts.models import Membership, Role
        from core.models import Organization
        self.org = Organization.objects.create(name='Scan Perm Co', slug='scan-perm-117')
        self.other = Organization.objects.create(name='Scan Other Co', slug='scan-perm-117-other')
        self.reader = User.objects.create_user('scan-reader-117', password='x-Password-117')
        Membership.objects.create(user=self.reader, organization=self.org, role=Role.READONLY, is_active=True)
        self.editor = User.objects.create_user('scan-editor-117', password='x-Password-117')
        Membership.objects.create(user=self.editor, organization=self.org, role=Role.EDITOR, is_active=True)

    def _post(self, user, org):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = org.pk
        s.save()
        upload = SimpleUploadedFile('scan.json', b'{"devices": []}', content_type='application/json')
        with override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False):
            response = c.post('/assets/network-scan/upload/', {'scan_file': upload})
        return response, c.session

    def test_read_only_member_is_refused(self):
        response, _ = self._post(self.reader, self.org)
        self.assertEqual(response.status_code, 403)

    def test_editor_may_upload(self):
        response, session = self._post(self.editor, self.org)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(session['pending_scan_import']['organization_id'], self.org.pk)

    def test_customer_out_of_reach_is_refused(self):
        # The selected customer is never one outside the user's reach: the
        # middleware falls back to a reachable one, or the view refuses.
        response, session = self._post(self.editor, self.other)
        pending = session.get('pending_scan_import')
        self.assertTrue(pending is None or pending['organization_id'] != self.other.pk)
        # And the view's own check refuses a customer out of reach.
        from assets.views import _scan_org_in_scope
        request = RequestFactory().get('/')
        request.user = self.editor
        self.assertFalse(_scan_org_in_scope(request, self.other))
        self.assertTrue(_scan_org_in_scope(request, self.org))

    def test_preview_ignores_a_scan_uploaded_for_another_customer(self):
        from assets.views import _pending_scan_for
        request = RequestFactory().get('/')
        request.session = SessionStore()
        request.session['pending_scan_import'] = {'organization_id': self.other.pk, 'devices': []}
        self.assertIsNone(_pending_scan_for(request, self.org))
        self.assertIsNotNone(_pending_scan_for(request, self.other))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DastFunctionalFixTests(TestCase):
    """117.87: catalog model add page on GET; duplicate preset names."""

    def setUp(self):
        self.admin = User.objects.create_superuser('dast-fix-117', 'd@example.test', 'x-Password-117')

    def _client(self):
        c = Client()
        c.force_login(self.admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_model_add_renders_without_a_source_model(self):
        c = self._client()
        r = c.get('/hardware/catalog/models/add/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.get('/hardware/catalog/models/add/?request=abc&from=x').status_code, 200)

    def test_duplicate_preset_name_is_a_validation_message(self):
        from tech_access import services
        services.seed_presets()
        src = services.builtin('l2')
        services.clone_preset(src, 'Dup preset 117', self.admin)
        with self.assertRaises(ValueError):
            services.clone_preset(src, 'Dup preset 117', self.admin)
        with self.assertRaises(ValueError):
            services.clone_preset(src, '   ', self.admin)

    def test_clone_view_reports_a_duplicate_instead_of_failing(self):
        from tech_access import services
        from tech_access.models import AccessPreset
        services.seed_presets()
        src = services.builtin('l2')
        services.clone_preset(src, 'Dup view 117', self.admin)
        with mock.patch('tech_access.views.services.clone_preset',
                        side_effect=ValueError('A preset named "Dup view 117" already exists.')):
            from tech_access import views
            request = RequestFactory().post('/', {'action': 'clone', 'preset': src.pk, 'name': 'Dup view 117'})
            request.user = self.admin
            request.session = SessionStore()
            from django.contrib.messages.storage.fallback import FallbackStorage
            request._messages = FallbackStorage(request)
            self.assertIsNone(views._handle(request))
            msgs = [str(m) for m in request._messages]
        self.assertTrue(any('already exists' in m for m in msgs), msgs)
        self.assertEqual(AccessPreset.objects.filter(name='Dup view 117').count(), 1)


class TestRunLoggingTests(SimpleTestCase):
    """117.88: `manage.py test` does not write to the deployment's log files."""

    SCRIPT = r'''
import json, os, sys
sys.argv = sys.argv[1:]
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
from config import settings as s
print(json.dumps({'file': s.LOGGING['handlers']['file'], 'vault': s.LOGGING['handlers']['vault_file']}))
'''

    def _run(self, argv, **env_extra):
        env = {k: v for k, v in os.environ.items() if k != 'ITDOCS_LOG_DIR'}
        env.update({'DEBUG': 'True', 'SECRET_KEY': 'settings-test-only-' + 'x' * 40,
                    'PYTHONPATH': os.pathsep.join([str(ROOT)] + [p for p in sys.path if p and p.startswith('/home/')
                                                                 and 'site-packages' not in p])})
        env.update(env_extra)
        out = subprocess.run([sys.executable, '-c', self.SCRIPT, *argv], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_test_runs_drop_the_file_handlers(self):
        h = self._run(['manage.py', 'test'])
        self.assertEqual(h['file'], {'class': 'logging.NullHandler'})
        self.assertEqual(h['vault'], {'class': 'logging.NullHandler'})

    def test_other_commands_keep_the_log_files(self):
        tmp = tempfile.mkdtemp()
        h = self._run(['manage.py', 'runserver'], ITDOCS_LOG_DIR=tmp)
        self.assertEqual(h['file']['filename'], os.path.join(tmp, 'django.log'))

    def test_explicit_log_dir_is_kept_under_test(self):
        tmp = tempfile.mkdtemp()
        h = self._run(['manage.py', 'test'], ITDOCS_LOG_DIR=tmp)
        self.assertEqual(h['file']['filename'], os.path.join(tmp, 'django.log'))

    def test_this_process_is_not_writing_to_the_deployment_log(self):
        handler = django_settings.LOGGING['handlers']['file']
        explicit = os.getenv('ITDOCS_LOG_DIR')
        if explicit:  # CI jobs set a log directory of their own: kept, and only there
            self.assertTrue(handler['filename'].startswith(os.path.join(explicit, '')), handler)
        else:
            self.assertEqual(handler.get('class'), 'logging.NullHandler')
