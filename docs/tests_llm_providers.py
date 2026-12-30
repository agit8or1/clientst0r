"""Characterization tests for docs.services.llm_providers (153.50).

Every provider is exercised with a mocked HTTP session or SDK client, never the
network: the request each one sends (URL, headers, payload, timeout), how the
answer is parsed, how failures are reported, and that the API key never shows up
in an error message or a log line.
"""
import logging
from unittest import mock

import anthropic
import requests
from django.test import SimpleTestCase, TestCase, override_settings

from docs.services import llm_providers as lp

KEY = 'test-' + 'x' * 8  # placeholder API key, built at runtime
GUNICORN_WORKER_TIMEOUT = 300


def _http(status=200, payload=None, text=''):
    resp = mock.Mock(status_code=status, text=text or '')
    resp.json.return_value = payload if payload is not None else {}
    resp.headers = {}
    return resp


def _chat_ok(content='hello'):
    return _http(200, {'choices': [{'message': {'content': content}}],
                       'usage': {'prompt_tokens': 3, 'completion_tokens': 5}})


CHAT_USAGE = {'input_tokens': 3, 'output_tokens': 5}   # what _chat_ok reports


class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _SDKError(anthropic.AnthropicError):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        if status_code is not None:
            self.status_code = status_code


def _total_timeout(timeout):
    """Worst-case seconds a requests timeout value allows for one attempt."""
    if isinstance(timeout, tuple):
        return sum(timeout)
    return timeout


class _AnthropicClientMixin:
    def _provider(self, cls, **kw):
        with mock.patch('anthropic.Anthropic') as client_cls:
            provider = cls(api_key=KEY, **kw)
        self.client_kwargs = client_cls.call_args.kwargs
        return provider


class AnthropicCompatibleProviderTests(_AnthropicClientMixin, SimpleTestCase):
    def test_anthropic_client_construction(self):
        p = self._provider(lp.AnthropicProvider)
        self.assertEqual(self.client_kwargs['api_key'], KEY)
        self.assertEqual(self.client_kwargs['timeout'].read, float(lp.AI_HTTP_TIMEOUT - lp._CONNECT_TIMEOUT))
        self.assertNotIn('base_url', self.client_kwargs)
        self.assertEqual(p.get_model_name(), 'claude-sonnet-4-5-20250929')

    def test_minimax_coding_client_construction(self):
        p = self._provider(lp.MiniMaxCodingProvider)
        self.assertEqual(self.client_kwargs['base_url'], 'https://api.minimax.io/anthropic')
        self.assertEqual(self.client_kwargs['timeout'].read, float(lp.AI_HTTP_TIMEOUT - lp._CONNECT_TIMEOUT))
        self.assertEqual(p.get_model_name(), 'MiniMax-M2.5')

    def test_sdk_attempt_fits_the_worker_timeout(self):
        # P-50c: one attempt (no SDK retries), connect + read within AI_HTTP_TIMEOUT.
        for cls in (lp.AnthropicProvider, lp.MiniMaxCodingProvider):
            self._provider(cls)
            self.assertEqual(self.client_kwargs['max_retries'], 0)
            t = self.client_kwargs['timeout']
            self.assertEqual(t.connect, lp._CONNECT_TIMEOUT)
            self.assertLessEqual(t.connect + t.read, lp.AI_HTTP_TIMEOUT)
            self.assertLess(lp.AI_HTTP_TIMEOUT, 300)          # gunicorn worker --timeout

    def test_other_anthropic_clients_use_the_same_limits(self):
        from core.services.api_key_validator import APIKeyValidator
        with mock.patch('anthropic.Anthropic') as client_cls:
            client_cls.return_value.messages.create.side_effect = _SDKError('no')
            APIKeyValidator.validate_anthropic('sk-ant-x')
        kw = client_cls.call_args.kwargs
        self.assertEqual((kw['max_retries'], kw['timeout'].read), (0, lp._TEST_READ_TIMEOUT))
        from django.test import override_settings
        from locations.services.property_url_importer import PropertyURLImporter
        with override_settings(ANTHROPIC_API_KEY='sk-ant-y'), mock.patch('anthropic.Anthropic') as client_cls, \
                mock.patch('core.ai_config.stored', return_value=''):  # nothing saved (no database here)
            PropertyURLImporter()
        kw = client_cls.call_args.kwargs
        self.assertEqual(kw['max_retries'], 0)
        self.assertLessEqual(kw['timeout'].connect + kw['timeout'].read, lp.AI_HTTP_TIMEOUT)

    def test_generate_payload_and_text_blocks_only(self):
        for cls in (lp.AnthropicProvider, lp.MiniMaxCodingProvider):
            p = self._provider(cls, model='m-1')
            p.client.messages.create.return_value = _Block(content=[
                _Block(thinking='hidden'), _Block(text='Hello '), _Block(text='world')])
            result = p.generate('SYS', 'USER', max_tokens=99)
            self.assertEqual(result, {'success': True, 'content': 'Hello world'})
            self.assertEqual(p.client.messages.create.call_args.kwargs, {
                'model': 'm-1', 'max_tokens': 99, 'system': 'SYS',
                'messages': [{'role': 'user', 'content': 'USER'}]})

    def test_generate_error_with_status_code(self):
        p = self._provider(lp.AnthropicProvider)
        p.client.messages.create.side_effect = _SDKError('overloaded', status_code=529)
        self.assertEqual(p.generate('s', 'u'),
                         {'success': False, 'error': 'API Error 529: overloaded'})

    def test_minimax_coding_html_hint(self):
        p = self._provider(lp.MiniMaxCodingProvider)
        p.client.messages.create.side_effect = _SDKError('Unexpected token < in JSON')
        result = p.generate('s', 'u')
        self.assertFalse(result['success'])
        self.assertTrue(result['error'].startswith('MiniMax API returned HTML instead of JSON'))
        self.assertIn('Original error: Unexpected token < in JSON', result['error'])

    def test_anthropic_has_no_html_hint(self):
        p = self._provider(lp.AnthropicProvider)
        p.client.messages.create.side_effect = _SDKError('Unexpected token < in JSON')
        self.assertEqual(p.generate('s', 'u'),
                         {'success': False, 'error': 'Unexpected token < in JSON'})

    def test_test_connection_messages(self):
        a = self._provider(lp.AnthropicProvider, model='claude-x')
        self.assertEqual(a.test_connection(),
                         {'success': True, 'message': 'Connected to claude-x successfully!'})
        self.assertEqual(a.client.messages.create.call_args.kwargs, {
            'model': 'claude-x', 'max_tokens': 10,
            'messages': [{'role': 'user', 'content': "Say 'ok'"}]})
        m = self._provider(lp.MiniMaxCodingProvider, model='MiniMax-M2.5')
        self.assertEqual(m.test_connection(),
                         {'success': True, 'message': 'Connected to MiniMax MiniMax-M2.5 successfully!'})
        m.client.messages.create.side_effect = _SDKError('bad key')
        self.assertEqual(m.test_connection(), {'success': False, 'error': 'bad key'})

    def test_receipt_vision_anthropic_only(self):
        a = self._provider(lp.AnthropicProvider, model='claude-x')
        a.client.messages.create.return_value = _Block(content=[_Block(text='```json\n{"vendor": "Shell"}\n```')])
        result = a.extract_receipt_fields(b'img', 'image/png', hint='fuel')
        self.assertEqual(result, {'success': True, 'extracted': {'vendor': 'Shell'}})
        kwargs = a.client.messages.create.call_args.kwargs
        self.assertEqual(kwargs['max_tokens'], 2048)
        self.assertEqual(kwargs['system'], lp._RECEIPT_SYSTEM_PROMPT)
        blocks = kwargs['messages'][0]['content']
        self.assertEqual(blocks[0]['source'], {'type': 'base64', 'media_type': 'image/png', 'data': 'aW1n'})
        self.assertTrue(blocks[1]['text'].endswith('User-supplied hint: this is a fuel receipt.'))
        m = self._provider(lp.MiniMaxCodingProvider)
        self.assertFalse(m.extract_receipt_fields(b'img')['success'])
        m.client.messages.create.assert_not_called()

    def test_key_never_in_error(self):
        for cls in (lp.AnthropicProvider, lp.MiniMaxCodingProvider):
            p = self._provider(cls)
            p.client.messages.create.side_effect = _SDKError(f'invalid x-api-key {KEY}', status_code=401)
            for result in (p.generate('s', 'u'), p.test_connection()):
                self.assertFalse(result['success'])
                self.assertNotIn(KEY, result['error'])


class OpenAICompatibleProviderTests(SimpleTestCase):
    """Moonshot and OpenAI (identical chat-completions protocol) and MiniMax chat v2."""

    CASES = (
        (lp.OpenAIProvider, {}, 'https://api.openai.com/v1/chat/completions', 'gpt-4o', 'OpenAI', 'test'),
        (lp.MoonshotProvider, {}, 'https://api.moonshot.cn/v1/chat/completions',
         'moonshot-v1-8k', 'Moonshot', '测试'),
    )

    def _post(self, *responses):
        return mock.patch('docs.services.llm_providers.requests.post', side_effect=list(responses))

    def test_generate_request_and_parse(self):
        for cls, kw, url, model, _label, _probe in self.CASES:
            p = cls(api_key=KEY, **kw)
            self.assertEqual(p.get_model_name(), model)
            with self._post(_chat_ok('answer')) as post:
                result = p.generate('SYS', 'USER', max_tokens=77)
            self.assertEqual(result, {'success': True, 'content': 'answer', 'usage': CHAT_USAGE})
            self.assertEqual(post.call_count, 1)
            args, kwargs = post.call_args
            self.assertEqual(args[0], url)
            self.assertEqual(kwargs['headers'], {'Authorization': f'Bearer {KEY}',
                                                 'Content-Type': 'application/json'})
            self.assertEqual(kwargs['json'], {
                'model': model,
                'messages': [{'role': 'system', 'content': 'SYS'}, {'role': 'user', 'content': 'USER'}],
                'max_tokens': 77, 'temperature': 0.7})
            self.assertLess(_total_timeout(kwargs['timeout']), lp.AI_HTTP_TIMEOUT)

    def test_generate_http_error(self):
        for cls, kw, *_ in self.CASES:
            with self._post(_http(400, text='bad request')):
                result = cls(api_key=KEY, **kw).generate('s', 'u')
            self.assertEqual(result, {'success': False, 'error': 'API error: 400 - bad request'})

    def test_generate_exception(self):
        for cls, kw, *_ in self.CASES:
            with self._post(requests.exceptions.ReadTimeout('read timed out')) as post:
                result = cls(api_key=KEY, **kw).generate('s', 'u')
            self.assertEqual(result, {'success': False, 'error': 'read timed out'})
            self.assertEqual(post.call_count, 1, 'a read timeout is never retried')

    def test_test_connection(self):
        for cls, kw, url, model, label, probe in self.CASES:
            with self._post(_chat_ok()) as post:
                result = cls(api_key=KEY, **kw).test_connection()
            self.assertEqual(result, {'success': True, 'message': f'Connected to {label} {model} successfully!'})
            kwargs = post.call_args.kwargs
            self.assertEqual(kwargs['json'], {'model': model, 'max_tokens': 10,
                                              'messages': [{'role': 'user', 'content': probe}]})
            self.assertLessEqual(_total_timeout(kwargs['timeout']), 40)
            with self._post(_http(401, text='unauthorized')):
                self.assertEqual(cls(api_key=KEY, **kw).test_connection(),
                                 {'success': False, 'error': 'API error: 401 - unauthorized'})

    def test_minimax_chat_request_and_parse(self):
        p = lp.MiniMaxProvider(api_key=KEY, group_id='G1')
        self.assertEqual(p.get_model_name(), 'abab6.5-chat')
        ok = _http(200, {'base_resp': {'status_code': 0}, 'choices': [{'message': {'content': 'hi'}}]})
        with self._post(ok) as post:
            self.assertEqual(p.generate('SYS', 'USER', max_tokens=5), {'success': True, 'content': 'hi'})
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://api.minimax.chat/v1/text/chatcompletion_v2?GroupId=G1')
        self.assertEqual(kwargs['json'], {
            'model': 'abab6.5-chat',
            'messages': [{'role': 'system', 'content': 'SYS'}, {'role': 'user', 'content': 'USER'}],
            'tokens_to_generate': 5, 'temperature': 0.7})
        refused = _http(200, {'base_resp': {'status_code': 1004, 'status_msg': 'auth failed'}})
        with self._post(refused):
            self.assertEqual(p.generate('s', 'u'), {'success': False, 'error': 'MiniMax error: auth failed'})
        with self._post(_http(200, {})):
            self.assertEqual(p.generate('s', 'u'), {'success': False, 'error': 'MiniMax error: Unknown error'})
        with self._post(ok) as post:
            self.assertEqual(p.test_connection(),
                             {'success': True, 'message': 'Connected to MiniMax abab6.5-chat successfully!'})
        self.assertEqual(post.call_args.kwargs['json'], {
            'model': 'abab6.5-chat', 'messages': [{'role': 'user', 'content': '测试'}],
            'tokens_to_generate': 10})
        with self._post(refused):
            self.assertEqual(p.test_connection(), {'success': False, 'error': 'MiniMax error: auth failed'})

    def test_openai_receipt_vision(self):
        p = lp.OpenAIProvider(api_key=KEY, model='gpt-4o-mini')
        with self._post(_chat_ok('{"amount_total": 12.5}')) as post:
            result = p.extract_receipt_fields(b'img', 'image/jpeg')
        self.assertEqual(result, {'success': True, 'extracted': {'amount_total': 12.5}, 'usage': CHAT_USAGE})
        body = post.call_args.kwargs['json']
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['max_tokens'], 2048)
        self.assertEqual(body['messages'][1]['content'][1],
                         {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,aW1n'}})
        with self._post(_http(500, text='x' * 1000)):
            err = p.extract_receipt_fields(b'img')['error']
        self.assertEqual(err, 'API error: 500 - ' + 'x' * 300)
        self.assertFalse(lp.MoonshotProvider(api_key=KEY).extract_receipt_fields(b'i')['success'])

    def test_timeouts_and_retry_fit_worker_budget(self):
        worst = 2 * (lp._CONNECT_TIMEOUT + lp._GENERATE_READ_TIMEOUT) + lp._HTTP_RETRY_BACKOFF
        self.assertLess(worst, lp.AI_HTTP_TIMEOUT)
        self.assertLess(lp.AI_HTTP_TIMEOUT, GUNICORN_WORKER_TIMEOUT)

    def test_retry_once_on_rate_limit_or_unavailable(self):
        for status in (429, 503):
            with self._post(_http(status, text='slow down'), _chat_ok('ok')) as post, \
                    mock.patch('docs.services.llm_providers.time.sleep') as sleep:
                result = lp.OpenAIProvider(api_key=KEY).generate('s', 'u')
            self.assertEqual(result, {'success': True, 'content': 'ok', 'usage': CHAT_USAGE})
            self.assertEqual(post.call_count, 2)
            sleep.assert_called_once_with(lp._HTTP_RETRY_BACKOFF)

    def test_retry_is_limited_to_one(self):
        with self._post(_http(429, text='a'), _http(429, text='b'), _chat_ok()) as post, \
                mock.patch('docs.services.llm_providers.time.sleep'):
            result = lp.MoonshotProvider(api_key=KEY).generate('s', 'u')
        self.assertEqual(result, {'success': False, 'error': 'API error: 429 - b'})
        self.assertEqual(post.call_count, 2)

    def test_connect_timeout_retried_once(self):
        ct = requests.exceptions.ConnectTimeout('connect timed out')
        with self._post(ct, ct, _chat_ok()) as post, mock.patch('docs.services.llm_providers.time.sleep'):
            result = lp.MiniMaxProvider(api_key=KEY, group_id='G').generate('s', 'u')
        self.assertEqual(result, {'success': False, 'error': 'connect timed out'})
        self.assertEqual(post.call_count, 2)

    def test_no_retry_on_server_error(self):
        with self._post(_http(500, text='boom'), _chat_ok()) as post:
            result = lp.OpenAIProvider(api_key=KEY).generate('s', 'u')
        self.assertEqual(result, {'success': False, 'error': 'API error: 500 - boom'})
        self.assertEqual(post.call_count, 1, 'a 500 may have run the request: never retried')

    def test_error_body_bounded(self):
        with self._post(_http(400, text='y' * 5000)):
            err = lp.OpenAIProvider(api_key=KEY).generate('s', 'u')['error']
        self.assertEqual(len(err), len('API error: 400 - ') + lp._ERROR_BODY_LIMIT)

    def test_malformed_answer_is_an_error_not_an_exception(self):
        with self._post(_http(200, {'choices': []})):
            self.assertFalse(lp.OpenAIProvider(api_key=KEY).generate('s', 'u')['success'])
        bad = _http(200)
        bad.json.side_effect = ValueError('not json')
        with self._post(bad):
            self.assertEqual(lp.MoonshotProvider(api_key=KEY).test_connection(),
                             {'success': False, 'error': 'not json'})

    def test_reported_tokens_are_passed_on(self):
        """The provider's own counts reach the AI guard, which does the accounting (157.9)."""
        ok = {'choices': [{'message': {'content': 'a'}}]}
        for usage, expected in (({'prompt_tokens': 7, 'completion_tokens': 2}, {'input_tokens': 7, 'output_tokens': 2}),
                                ({'prompt_tokens': 'x'}, None), (None, None)):
            with self.subTest(usage=usage), self._post(_http(200, {**ok, 'usage': usage})):
                self.assertEqual(lp.OpenAIProvider(api_key=KEY).generate('s', 'u').get('usage'), expected)

    def test_key_never_in_error_or_log(self):
        echo = _http(401, text=f'{{"error": "Incorrect API key provided: {KEY}"}}')
        providers = [cls(api_key=KEY, **kw) for cls, kw, *_ in self.CASES]
        providers.append(lp.MiniMaxProvider(api_key=KEY, group_id='G'))
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger('docs').debug('sentinel')
            for p in providers:
                for call in (lambda: p.generate('s', 'u'), p.test_connection):
                    with self._post(echo):
                        result = call()
                    self.assertFalse(result['success'])
                    self.assertNotIn(KEY, result['error'])
                    with self._post(requests.exceptions.ConnectionError(f'boom {KEY}')):
                        result = call()
                    self.assertNotIn(KEY, result['error'])
        self.assertFalse(any(KEY in line for line in logs.output))


class FactoryTests(TestCase):  # reads Settings -> AI & LLM from the database (59.25)
    def test_factory_maps_names(self):
        with mock.patch('anthropic.Anthropic'):
            for name, cls in (('anthropic', lp.AnthropicProvider), ('ANTHROPIC', lp.AnthropicProvider),
                              ('minimax_coding', lp.MiniMaxCodingProvider)):
                self.assertIsInstance(lp.get_llm_provider(name, api_key=KEY), cls)
        self.assertIsInstance(lp.get_llm_provider('moonshot', api_key=KEY), lp.MoonshotProvider)
        self.assertIsInstance(lp.get_llm_provider('openai', api_key=KEY), lp.OpenAIProvider)
        self.assertIsInstance(lp.get_llm_provider('minimax', api_key=KEY, group_id='g'), lp.MiniMaxProvider)
        self.assertIsInstance(lp.get_llm_provider('ollama'), lp.OllamaProvider)
        self.assertIsNone(lp.get_llm_provider('nope'))

    @override_settings(LLM_PROVIDER='openai', OPENAI_API_KEY=KEY, OPENAI_MODEL='gpt-4o-mini')
    def test_configured_openai(self):
        p = lp.get_configured_provider()
        self.assertIsInstance(p, lp.OpenAIProvider)
        self.assertEqual(p.get_model_name(), 'gpt-4o-mini')

    @override_settings(LLM_PROVIDER='moonshot', MOONSHOT_API_KEY='')
    def test_configured_missing_key(self):
        self.assertIsNone(lp.get_configured_provider())

    @override_settings(LLM_PROVIDER='minimax_coding', MINIMAX_API_KEY=KEY, MINIMAX_GROUP_ID='g',
                       MINIMAX_MODEL='MiniMax-M2.5')
    def test_configured_minimax_coding_builds(self):
        with mock.patch('anthropic.Anthropic'):
            p = lp.get_configured_provider()
        self.assertIsInstance(p, lp.MiniMaxCodingProvider)

    @override_settings(LLM_PROVIDER='minimax', MINIMAX_API_KEY=KEY, MINIMAX_GROUP_ID='')
    def test_is_configured(self):
        self.assertEqual(lp.is_llm_configured(), (False, 'MiniMax Chat'))
