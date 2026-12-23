"""Code-scanning follow-ups (roadmap 117.80-117.81).

Each class covers one triaged CodeQL / Semgrep result that was fixed in code:
redirects built from the request path go through core.safe_redirect, the media
path check, the reflected upload error, the AI settings .env writer, the Snyk
failure text, URL host checks, the monitor's TLS floor, the portal phone link
and the office blank-file lookup.
"""
import os
import re
import ssl
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

ROOT = Path(django_settings.BASE_DIR)
TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]
OFFSITE_PATHS = ('//evil.example/x', '/\\evil.example/x')


class RequestPathRedirectSourceTests(SimpleTestCase):
    """No view redirects to the raw request path any more (Semgrep open-redirect,
    CodeQL py/url-redirection): they use redirect_to_current_path / safe_redirect."""

    RAW = re.compile(r"""\bredirect\(\s*(?:f?['"][^'"]*\{\s*request\.(?:path|get_full_path)|request\.(?:path|get_full_path))""")

    def test_no_raw_request_path_redirects_in_app_code(self):
        offenders = []
        for path in ROOT.rglob('*.py'):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(('venv/', 'node_modules/', 'staticfiles/', 'mobile')) or '/tests' in rel \
                    or rel.split('/')[-1].startswith('test') or '/migrations/' in rel:
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if self.RAW.search(line):
                    offenders.append(f'{rel}:{n}')
        self.assertEqual(offenders, [])


@override_settings(ALLOWED_HOSTS=['testserver'])
class PathBasedRedirectTests(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_path_with_query_or_fragment_stays_on_site(self):
        from core.safe_redirect import safe_redirect
        req = self.rf.post('/field-ops/settings/')
        self.assertEqual(safe_redirect(req, f'{req.path}?org=4')['Location'], '/field-ops/settings/?org=4')
        self.assertEqual(safe_redirect(req, f'{req.path}#module-psa')['Location'], '/field-ops/settings/#module-psa')
        for bad in OFFSITE_PATHS:
            with self.subTest(path=bad):
                req = self.rf.post('/')
                req.path = bad
                self.assertEqual(safe_redirect(req, f'{req.path}?org=4', '/home/')['Location'], '/home/')

    def test_hardware_sign_in_redirect_encodes_next(self):
        from hardware.access import catalog_view
        view = catalog_view(lambda request: None)
        req = self.rf.get('/hardware/catalog/')
        req.user = mock.Mock(is_authenticated=False)
        r = view(req)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/account/login/?next=/hardware/catalog/')

    def test_tech_access_section_fragment_is_a_plain_name(self):
        src = (ROOT / 'tech_access' / 'views.py').read_text()
        self.assertIn("re.fullmatch(r'[A-Za-z0-9_-]{1,40}', section)", src)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FormErrorRedirectTests(TestCase):
    """A form error sends the user back to the same page (unchanged behaviour)."""

    def setUp(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.user = get_user_model().objects.create_superuser('redir_su', 'r@example.com', 'pw')
        self.client.force_login(self.user)
        session = self.client.session
        session['2fa_prompted'] = True
        session.save()

    def test_catalog_form_error_returns_to_the_same_page(self):
        url = reverse('psa:service_catalog_create')
        r = self.client.post(url, {'name': ''})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], url)

    def test_external_landing_page_is_never_followed(self):
        with mock.patch('core.dashboard_views.take_landing_redirect', return_value='https://evil.example/'), \
                mock.patch('core.setup_assistant.offer_redirect', return_value=''):
            r = self.client.get(reverse('core:dashboard'))
        self.assertNotIn('evil.example', r.get('Location', ''))

    def test_same_site_landing_page_is_followed(self):
        with mock.patch('core.dashboard_views.take_landing_redirect', return_value='/psa/tickets/'), \
                mock.patch('core.setup_assistant.offer_redirect', return_value=''):
            r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/psa/tickets/')


class MediaPathContainmentTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.media = self.tmp / 'media'
        (self.media / 'docs').mkdir(parents=True)
        (self.media / 'docs' / 'a.txt').write_text('x')
        (self.tmp / 'secret.txt').write_text('s')
        os.symlink(self.tmp / 'secret.txt', self.media / 'docs' / 'link.txt')
        self.addCleanup(lambda: __import__('shutil').rmtree(self.tmp, True))

    def test_inside_is_served_and_escapes_are_refused(self):
        from core.media_views import resolve_under_media_root
        with override_settings(MEDIA_ROOT=str(self.media)):
            self.assertEqual(resolve_under_media_root('docs/a.txt'), (self.media / 'docs' / 'a.txt').resolve())
            for name in ('../secret.txt', 'docs/../../secret.txt', str(self.tmp / 'secret.txt'),
                         'docs/link.txt', 'docs', '.', '', 'docs/a.txt\x00', 'docs/missing.txt'):
                with self.subTest(name=name), self.assertRaises(Http404):
                    resolve_under_media_root(name)

    def test_sibling_directory_with_the_same_prefix_is_refused(self):
        from core.media_views import resolve_under_media_root
        (self.tmp / 'media2').mkdir()
        (self.tmp / 'media2' / 'b.txt').write_text('b')
        with override_settings(MEDIA_ROOT=str(self.media)), self.assertRaises(Http404):
            resolve_under_media_root('../media2/b.txt')


class UploadErrorIsNotReflectedTests(TestCase):
    def test_invalid_entity_type_is_not_echoed(self):
        from core.models import Organization
        from files.views import upload_attachment
        org = Organization.objects.create(name='Up Co', slug='up-co')
        user = get_user_model().objects.create_user('up', 'u@example.com', 'pw')
        req = RequestFactory().post('/files/upload/', {
            'file': SimpleUploadedFile('a.txt', b'x'), 'entity_type': '<script>alert(1)</script>',
            'entity_id': '1'})
        req.user = user
        with mock.patch('files.views.get_request_organization', return_value=org), \
                mock.patch('accounts.permission_utils.has_perm_for_org', return_value=True), \
                mock.patch('accounts.permission_utils.user_has_org_perm', return_value=True):
            r = upload_attachment(req)
        self.assertEqual(r.status_code, 400)
        self.assertNotIn(b'<script>', r.content)
        self.assertTrue(r['Content-Type'].startswith('text/plain'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AiSettingsStorageTests(TestCase):
    """Settings -> AI & LLM is stored in the database (59.25): values stay on
    one line, keys are encrypted at rest, .env is never written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = Path(self.tmp.name) / '.env'
        override = override_settings(BASE_DIR=Path(self.tmp.name))
        override.enable()
        self.addCleanup(override.disable)
        ps = mock.patch('subprocess.run', side_effect=AssertionError('no command may run'))
        ps.start()
        self.addCleanup(ps.stop)
        user = get_user_model().objects.create_user('ai_env', 'a@x.com', 'pw', is_staff=True, is_superuser=True)
        self.client.force_login(user)

    def row(self):
        from core.models import SystemSetting
        return SystemSetting.objects.get(pk=1)

    def test_line_breaks_are_dropped(self):
        self.client.post(reverse('core:settings_ai'), {
            'openai_model': 'gpt-4o\nDEBUG=True', 'minimax_group_id': 'g\x00\nAPP_MASTER_KEY=x',
            'moonshot_model': 'm\nALLOWED_HOSTS=*'})
        row = self.row()
        self.assertEqual(row.openai_model, 'gpt-4oDEBUG=True')
        for value in (row.openai_model, row.minimax_group_id, row.moonshot_model):
            self.assertNotIn('\n', value)
            self.assertNotIn('\x00', value)

    def test_env_file_is_never_created_or_changed(self):
        self.client.post(reverse('core:settings_ai'), {'openai_model': 'gpt-4o', 'openai_api_key': 'sk-new-1'})
        self.assertFalse(self.env.exists())
        self.env.write_text('X=1\n')
        os.chmod(self.env, 0o640)
        self.client.post(reverse('core:settings_ai'), {'openai_api_key': 'sk-new-2'})
        self.assertEqual(self.env.read_text(), 'X=1\n')
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.row().openai_api_key, 'sk-new-2')

    def test_keys_are_encrypted_at_rest_and_never_audited(self):
        from django.db import connection

        from audit.models import AuditLog
        self.client.post(reverse('core:settings_ai'), {'anthropic_api_key': 'sk-ant-secret-59-25'})
        with connection.cursor() as cur:
            cur.execute('SELECT anthropic_api_key FROM system_settings WHERE id = 1')
            raw = cur.fetchone()[0]
        self.assertTrue(raw)
        self.assertNotIn('sk-ant-secret-59-25', raw)
        self.assertEqual(self.row().anthropic_api_key, 'sk-ant-secret-59-25')
        entry = AuditLog.objects.filter(object_type='ai_settings').latest('id')
        self.assertIn('anthropic_api_key', entry.description)
        self.assertNotIn('sk-ant-secret-59-25', entry.description + str(entry.extra_data))

    def test_saved_values_apply_without_a_restart(self):
        from core import ai_config
        self.client.post(reverse('core:settings_ai'), {'llm_provider': 'ollama', 'ollama_model': 'qwen3'})
        self.assertEqual((ai_config.get('LLM_PROVIDER'), ai_config.get('OLLAMA_MODEL')), ('ollama', 'qwen3'))


class SnykFailureTextTests(SimpleTestCase):
    def test_exception_text_is_not_stored(self):
        from core.management.commands.run_snyk_scan import SNYK_MISSING, failure_message
        msg = failure_message(RuntimeError('/home/x/.secret path and token abc123'))
        self.assertNotIn('abc123', msg)
        self.assertIn('RuntimeError', msg)
        self.assertEqual(failure_message(FileNotFoundError(SNYK_MISSING)), SNYK_MISSING)
        self.assertNotIn('/etc', failure_message(FileNotFoundError('/etc/x')))


class UrlHostChecksTests(SimpleTestCase):
    def _syncro(self, url):
        from integrations.forms import PSAConnectionForm
        form = PSAConnectionForm.__new__(PSAConnectionForm)
        form.cleaned_data = {'base_url': url}
        form.data = {'provider_type': 'syncro'}
        return form.clean_base_url()

    def test_syncro_host_must_be_a_syncro_subdomain(self):
        from django import forms
        self.assertEqual(self._syncro('acme.syncromsp.com/'), 'https://acme.syncromsp.com')
        for bad in ('https://evil.example/syncromsp.com', 'https://syncromsp.com.evil.example',
                    'https://evil.example/?x=acme.syncromsp.com', 'https://evilsyncromsp.com'):
            with self.subTest(url=bad), self.assertRaises(forms.ValidationError):
                self._syncro(bad)

    def test_datto_console_host_is_derived_from_the_suffix_only(self):
        from integrations.providers.rmm.datto import DattoRMMProvider
        conn = mock.Mock(base_url='https://pinotage-api.centrastage.net')
        self.assertEqual(DattoRMMProvider.console_hosts(conn), {'pinotage.centrastage.net'})
        conn = mock.Mock(base_url='https://x-api.centrastage.net.evil.example')
        self.assertEqual(DattoRMMProvider.console_hosts(conn), set())
        conn = mock.Mock(base_url='https://-api.centrastage.net')
        self.assertEqual(DattoRMMProvider.console_hosts(conn), set())

    def test_expo_build_url_needs_an_expo_host(self):
        from core.management.commands.build_mobile_app import expo_build_url
        self.assertEqual(expo_build_url('done https://expo.dev/accounts/a/builds/1\n'),
                         'https://expo.dev/accounts/a/builds/1')
        self.assertEqual(expo_build_url('see https://evil.example/https://expo.dev/builds'), '')
        self.assertEqual(expo_build_url('Build URL: /tmp/build.ipa'), '/tmp/build.ipa')
        self.assertEqual(expo_build_url(''), '')


class MonitorTlsFloorTests(TestCase):
    def test_certificate_check_refuses_tls_below_1_2(self):
        from core.models import Organization
        from monitoring.models import WebsiteMonitor
        org = Organization.objects.create(name='Mon Co', slug='mon-co')
        mon = WebsiteMonitor.objects.create(organization=org, name='m', url='https://example.com/')
        contexts = []
        real = ssl.create_default_context

        def capture(*a, **k):
            ctx = real(*a, **k)
            contexts.append(ctx)
            return ctx

        session = mock.MagicMock()
        session.__enter__.return_value.get.return_value = mock.Mock(status_code=200)
        with mock.patch('core.safe_http.validate_url'), \
                mock.patch('core.safe_http.guard_session', return_value=session), \
                mock.patch('core.safe_http.resolve_public_addresses', return_value=['203.0.113.5']), \
                mock.patch('ssl.create_default_context', side_effect=capture), \
                mock.patch('socket.create_connection', side_effect=OSError('stop here')):
            mon.check_status()
        self.assertTrue(contexts)
        self.assertEqual(contexts[-1].minimum_version, ssl.TLSVersion.TLSv1_2)


class SmallRewritesTests(SimpleTestCase):
    def test_tel_href(self):
        from core.portal_branding import tel_href
        self.assertEqual(tel_href('+1 555 123 4567'), 'tel:+15551234567')
        self.assertEqual(tel_href('(555) 123-4567 ext. 22'), 'tel:5551234567')
        self.assertEqual(tel_href('555-1234 X 9'), 'tel:5551234')
        self.assertEqual(tel_href('not a phone'), '')
        self.assertEqual(tel_href('1' * 25 + ' ' * 5000 + 'x'), '')

    def test_office_blank_file_is_chosen_from_a_fixed_table(self):
        from office.creation import BLANK_FILES, NEW_FORMATS, blank_bytes
        self.assertEqual(set(BLANK_FILES), set(NEW_FORMATS))
        self.assertTrue(blank_bytes('docx').startswith(b'PK'))
        for bad in ('../../etc/passwd', 'docx/../x', 'pdf', ''):
            with self.subTest(fmt=bad), self.assertRaises(ValueError):
                blank_bytes(bad)
