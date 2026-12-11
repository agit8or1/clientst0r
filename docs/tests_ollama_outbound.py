"""117.94: the install-wide Ollama provider (test connection, generate,
receipt reading) goes through the outbound guard under the same local-AI
exception the AI gateway uses for an approved Ollama profile."""
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from core.safe_http import GuardedHTTPAdapter
from docs.services.llm_providers import OllamaProvider, ollama_policy, validate_ollama_url
from docs.tests import _TEST_MIDDLEWARE


class OllamaOutboundPolicyTests(TestCase):
    def test_policy_matches_gateway_exception(self):
        self.assertTrue(ollama_policy('http://10.0.0.5:11434').allow_lan)
        self.assertFalse(ollama_policy('http://10.0.0.5:11434').allow_local)
        self.assertTrue(ollama_policy('http://localhost:11434').allow_local)
        self.assertTrue(ollama_policy('http://127.0.0.1:11434').allow_local)
        self.assertIsNone(ollama_policy('http://ollama.lan:11434').allowed_ports)

    def test_refused_addresses(self):
        from core.safe_http import UnsafeURLError
        for url in ('http://169.254.169.254/', 'http://metadata.google.internal/', 'file:///etc/passwd',
                    'http://user:pw@ollama.lan:11434', 'gopher://ollama:70/'):
            with self.subTest(url=url), self.assertRaises(UnsafeURLError):
                validate_ollama_url(url)
        for url in ('http://localhost:11434', 'http://192.168.1.20:11434', 'https://ollama.example.com'):
            with self.subTest(url=url):
                validate_ollama_url(url)

    def test_test_connection_refuses_metadata_without_a_request(self):
        provider = OllamaProvider(base_url='http://169.254.169.254', model='x')
        with mock.patch('requests.adapters.HTTPAdapter.send') as send:
            result = provider.test_connection()
        send.assert_not_called()
        self.assertFalse(result['success'])
        self.assertIn('not allowed', result['error'])

    def test_requests_use_a_guarded_session_without_redirects(self):
        provider = OllamaProvider(base_url='http://ollama.lan:11434', model='x')
        seen = {}

        def fake_get(session, url, **kw):
            seen['adapter'] = session.get_adapter(url)
            seen['kw'] = kw
            seen['trust_env'] = session.trust_env
            r = mock.Mock(status_code=200)
            r.json.return_value = {'models': [{'name': 'llama3.2'}]}
            r.raise_for_status.return_value = None
            return r

        with mock.patch.object(requests.Session, 'get', autospec=True, side_effect=fake_get):
            result = provider.test_connection()
        self.assertTrue(result['success'], result)
        self.assertIsInstance(seen['adapter'], GuardedHTTPAdapter)
        self.assertFalse(seen['kw']['allow_redirects'])
        self.assertFalse(seen['trust_env'])

    def test_redirect_is_not_followed(self):
        provider = OllamaProvider(base_url='http://ollama.lan:11434', model='x')
        with mock.patch.object(requests.Session, 'get', return_value=mock.Mock(status_code=302)):
            result = provider.test_connection()
        self.assertFalse(result['success'])
        self.assertIn('redirect', result['error'])


@override_settings(MIDDLEWARE=_TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OllamaTestConnectionViewTests(TestCase):
    def test_view_refuses_metadata_address(self):
        su = User.objects.create_superuser('ollama-su', 'su@example.test', 'pw-ollama-su!')
        c = Client()
        c.force_login(su)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        from django.urls import reverse
        url = reverse('core:test_llm_connection')
        with mock.patch('requests.adapters.HTTPAdapter.send') as send:
            r = c.post(url, data='{"provider": "ollama", "base_url": "http://169.254.169.254"}',
                       content_type='application/json')
        send.assert_not_called()
        self.assertFalse(r.json()['success'])

