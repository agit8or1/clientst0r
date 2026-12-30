"""
Multi-LLM Provider Support for Clientst0r
Supports Anthropic Claude, MiniMax Coding (Anthropic-compatible), Moonshot AI (Kimi),
MiniMax, OpenAI (chat-completions) and Ollama (on-premises)
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
import requests
import json
import time
from core import ai_config

# Ceiling for a single LLM HTTP call. Deliberately below the gunicorn worker
# --timeout (300s) so a slow/stuck model raises a caught Timeout and we return
# a JSON error, instead of the worker being killed and the browser receiving an
# HTML 500 page ("Server returned HTML instead of JSON" — issue #138).
AI_HTTP_TIMEOUT = 280


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        """
        Generate content using the LLM.

        Args:
            system_prompt: System-level instructions
            user_prompt: User's actual prompt
            max_tokens: Maximum tokens to generate

        Returns:
            dict with 'success', 'content', and optionally 'error'
        """
        pass

    @abstractmethod
    def get_model_name(self) -> str:
        """Return the current model name."""
        pass

    @abstractmethod
    def test_connection(self) -> Dict[str, Any]:
        """
        Test the API connection.

        Returns:
            dict with 'success' and 'message' or 'error'
        """
        pass

    def extract_receipt_fields(
        self,
        image_bytes: bytes,
        image_mime: str = 'image/jpeg',
        hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        v3.17.471 — vision extraction of receipt fields.

        Default impl returns success=False so providers that don't
        support vision (Moonshot text, MiniMax text) degrade
        gracefully to the manual entry path on the mobile side.

        Returns:
            {
              'success': True,
              'extracted': {
                'vendor': str|None,
                'amount_total': float|None,
                'amount_tax': float|None,
                'date': 'YYYY-MM-DD'|None,
                'gallons': float|None,
                'cost_per_gallon': float|None,
                'odometer': int|None,
                'category_hint': str|None,
                'line_items': [str, ...],
                'raw_text': str
              }
            }
            or
            {'success': False, 'error': '...', 'raw': '...optional model output...'}
        """
        return {
            'success': False,
            'error': f'{type(self).__name__} does not implement vision extraction.',
        }


# Shared system prompt + JSON schema used by every vision-capable
# implementation below. Keeping them at module scope so they're
# trivially editable when a model gets confused by the wording.
_RECEIPT_SYSTEM_PROMPT = (
    "You are a receipt-extraction service. Look at the image and respond with "
    "ONLY a single JSON object — no preamble, no markdown fences, no commentary. "
    "Use null for any field you cannot read."
)

_RECEIPT_USER_PROMPT = (
    'Extract fields from this receipt. Respond with ONLY this JSON object:\n'
    '{\n'
    '  "vendor": string or null,           // store / shop name on the receipt\n'
    '  "amount_total": number or null,      // total paid, in dollars\n'
    '  "amount_tax": number or null,        // tax portion\n'
    '  "date": "YYYY-MM-DD" or null,        // receipt date, ISO format\n'
    '  "gallons": number or null,           // only for fuel receipts\n'
    '  "cost_per_gallon": number or null,   // only for fuel receipts\n'
    '  "odometer": integer or null,         // mileage if visible on receipt\n'
    '  "category_hint": "fuel"|"maintenance"|"repair"|"insurance"|"registration"|"toll"|"cleaning"|"inspection"|"other" or null,\n'
    '  "line_items": [string, ...] or [],   // brief list of items / services\n'
    '  "raw_text": string                    // full visible text\n'
    '}\n'
    'If the receipt is not legible or not actually a receipt, return all fields as null and raw_text as best-effort.'
)


def _parse_receipt_json(text: str) -> Dict[str, Any]:
    """
    Parse an LLM's JSON output. Tolerates ```json fences, leading/trailing
    whitespace, and small junk before/after the JSON object.
    """
    text = (text or '').strip()
    # Strip markdown fences if model added them
    if text.startswith('```'):
        # Drop the first line ```json (or whatever) and the trailing ```
        lines = text.split('\n')
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    # Find the first `{` and last `}` and slice — handles "Here's the JSON: {...}"
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    try:
        return {'success': True, 'extracted': json.loads(text)}
    except json.JSONDecodeError as e:
        return {
            'success': False,
            'error': f'Model returned non-JSON: {e}',
            'raw': text[:500],
        }


# ---------------------------------------------------------------------------
# Shared request/response handling (153.50)
# ---------------------------------------------------------------------------

# Seconds to open a TCP/TLS connection to a cloud provider. Separate from the
# read timeout so an unreachable host fails fast and a retry stays inside the
# worker budget.
_CONNECT_TIMEOUT = 10
# Read timeouts per call type (seconds). Every connect + read total, retry
# included, stays below AI_HTTP_TIMEOUT (asserted in docs.tests_llm_providers).
_GENERATE_READ_TIMEOUT = 120
_TEST_READ_TIMEOUT = 30
_VISION_READ_TIMEOUT = 60
# Retries the Anthropic SDK may make: none (owner decision 2026-12-19, P-50c).
# With its default of 2, three attempts of up to AI_HTTP_TIMEOUT each could run
# far past the gunicorn worker timeout, and on a 429 the SDK also sleeps for the
# provider's Retry-After (up to 60 s), so no retry fits the worker budget
# reliably. One attempt; the caller shows the error and the user retries.
_SDK_MAX_RETRIES = 0


def anthropic_client_kwargs(api_key, read_timeout=AI_HTTP_TIMEOUT - _CONNECT_TIMEOUT):
    """Keyword arguments for anthropic.Anthropic() with this module's limits:
    connect within _CONNECT_TIMEOUT, the whole attempt within AI_HTTP_TIMEOUT,
    no SDK retries. Every Anthropic client in the app is built from these."""
    import httpx
    return {'api_key': api_key, 'max_retries': _SDK_MAX_RETRIES,
            'timeout': httpx.Timeout(float(read_timeout), connect=float(_CONNECT_TIMEOUT))}
# HTTP providers: one retry, only when the provider certainly did not run the
# request (connection never opened, rate limited, temporarily unavailable).
_HTTP_RETRY_STATUSES = frozenset({429, 503})
_HTTP_RETRY_BACKOFF = 1.0
# Provider error bodies are echoed to the administrator; keep them short.
_ERROR_BODY_LIMIT = 500
_REDACTED = '[redacted]'


def _redact(text, *secrets) -> str:
    """`text` as a string with every secret (API key, group id …) replaced."""
    text = str(text)
    for secret in secrets:
        if secret and len(str(secret)) >= 4:
            text = text.replace(str(secret), _REDACTED)
    return text


def _with_usage(result, tokens_in, tokens_out):
    """`result` with the token counts the provider reported (None when it did not)."""
    def _count(value):
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    counts = {'input_tokens': _count(tokens_in), 'output_tokens': _count(tokens_out)}
    return {**result, 'usage': counts} if None not in counts.values() else result


def _sdk_usage(response):
    usage = getattr(response, 'usage', None)
    return getattr(usage, 'input_tokens', None), getattr(usage, 'output_tokens', None)


def _json_usage(answer):
    usage = answer.get('usage') if isinstance(answer, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    return usage.get('prompt_tokens'), usage.get('completion_tokens')


def _receipt_user_text(hint) -> str:
    return _RECEIPT_USER_PROMPT + (f'\n\nUser-supplied hint: this is a {hint} receipt.' if hint else '')


def _b64(image_bytes: bytes) -> str:
    import base64
    return base64.standard_b64encode(image_bytes).decode('ascii')


class _AnthropicCompatibleProvider(LLMProvider):
    """Providers speaking the Anthropic Messages API through the `anthropic` SDK."""

    base_url = None             # None = the SDK's default endpoint
    connected_label = ''        # 'MiniMax ' → "Connected to MiniMax <model> …"

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        # Imported only when this provider is used. Explicit timeout (below the
        # gunicorn worker --timeout) so a stuck request surfaces as a caught
        # error instead of a killed worker (#138).
        import anthropic
        kwargs = anthropic_client_kwargs(api_key)
        if self.base_url:
            kwargs['base_url'] = self.base_url
        self.client = anthropic.Anthropic(**kwargs)

    @staticmethod
    def _sdk_errors():
        import anthropic
        # AnthropicError covers API, status, connection and timeout errors; the
        # rest are malformed-response errors raised while reading the answer.
        return (anthropic.AnthropicError, ValueError, TypeError, AttributeError, KeyError)

    def _error(self, exc) -> str:
        error_msg = str(exc)
        if hasattr(exc, 'status_code'):
            error_msg = f'API Error {exc.status_code}: {error_msg}'
        return _redact(self._explain(error_msg), self.api_key)

    def _explain(self, error_msg: str) -> str:
        return error_msg

    def _create(self, **kwargs):
        return self.client.messages.create(model=self.model, **kwargs)

    def generate(self, system_prompt: str, user_prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        try:
            response = self._create(max_tokens=max_tokens, system=system_prompt,
                                    messages=[{'role': 'user', 'content': user_prompt}])
            # Text blocks only; thinking and other block types are skipped.
            content = ''.join(b.text for b in response.content if hasattr(b, 'text'))
            return _with_usage({'success': True, 'content': content}, *_sdk_usage(response))
        except self._sdk_errors() as e:
            return {'success': False, 'error': self._error(e)}

    def get_model_name(self) -> str:
        return self.model

    def test_connection(self) -> Dict[str, Any]:
        try:
            self._create(max_tokens=10, messages=[{'role': 'user', 'content': "Say 'ok'"}])
            return {'success': True, 'message': f'Connected to {self.connected_label}{self.model} successfully!'}
        except self._sdk_errors() as e:
            return {'success': False, 'error': _redact(e, self.api_key)}


class AnthropicProvider(_AnthropicCompatibleProvider):
    """Anthropic Claude provider."""

    def __init__(self, api_key: str, model: str = 'claude-sonnet-4-5-20250929'):
        super().__init__(api_key, model)

    def extract_receipt_fields(self, image_bytes, image_mime='image/jpeg', hint=None):
        """v3.17.471 — Anthropic multimodal vision. All Claude 3+ models support it."""
        user_blocks = [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': image_mime, 'data': _b64(image_bytes)}},
            {'type': 'text', 'text': _receipt_user_text(hint)},
        ]
        try:
            response = self._create(max_tokens=2048, system=_RECEIPT_SYSTEM_PROMPT,
                                    messages=[{'role': 'user', 'content': user_blocks}])
            return _with_usage(_parse_receipt_json(''.join(b.text for b in response.content if hasattr(b, 'text'))),
                               *_sdk_usage(response))
        except self._sdk_errors() as exc:
            return {'success': False, 'error': self._error(exc)}


class MiniMaxCodingProvider(_AnthropicCompatibleProvider):
    """MiniMax Coding Plan (M2.5) provider - uses Anthropic-compatible API."""

    base_url = 'https://api.minimax.io/anthropic'
    connected_label = 'MiniMax '

    def __init__(self, api_key: str, model: str = 'MiniMax-M2.5', group_id: Optional[str] = None):
        # group_id is not used by the Coding Plan API; accepted because
        # get_configured_provider() passes the MiniMax settings to both MiniMax
        # providers (it raised TypeError before 153.50).
        super().__init__(api_key, model)

    def _explain(self, error_msg: str) -> str:
        if 'Unexpected token' in error_msg or 'not valid JSON' in error_msg:
            return ('MiniMax API returned HTML instead of JSON - likely authentication or API error. '
                    f'Check API key and model name. Original error: {error_msg}')
        return error_msg


class _ChatCompletionsProvider(LLMProvider):
    """Providers speaking an OpenAI-style chat-completions protocol over HTTPS."""

    base_url = ''
    connected_label = ''        # "Connected to <label> <model> successfully!"
    probe_text = 'test'         # user message of the connection test
    max_tokens_field = 'max_tokens'

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model

    # -- protocol hooks ------------------------------------------------------
    def _url(self) -> str:
        return f'{self.base_url}/chat/completions'

    def _secrets(self):
        return (self.api_key,)

    def _answer_error(self, result) -> Optional[str]:
        """An error message when a 200 answer reports a failure, else None."""
        return None

    # -- shared plumbing -----------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        return {'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'}

    def _post(self, body, read_timeout):
        """POST with bounded timeouts and at most one retry with backoff."""
        timeout = (_CONNECT_TIMEOUT, read_timeout)
        for attempt in (1, 2):
            try:
                response = requests.post(self._url(), headers=self._headers(), json=body, timeout=timeout)
            except requests.exceptions.ConnectTimeout:
                if attempt == 2:
                    raise
            else:
                if attempt == 2 or response.status_code not in _HTTP_RETRY_STATUSES:
                    return response
            time.sleep(_HTTP_RETRY_BACKOFF)

    def _http_error(self, response, limit=_ERROR_BODY_LIMIT) -> str:
        return _redact(f'API error: {response.status_code} - {(response.text or "")[:limit]}', *self._secrets())

    def _call(self, body, read_timeout):
        """(answer JSON, None) on success, else (None, error message)."""
        try:
            response = self._post(body, read_timeout)
            if response.status_code != 200:
                return None, self._http_error(response)
            result = response.json()
            error = self._answer_error(result)
            return (None, error) if error else (result, None)
        except (requests.exceptions.RequestException, ValueError, AttributeError) as e:
            return None, _redact(e, *self._secrets())

    def generate(self, system_prompt: str, user_prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        body = {
            'model': self.model,
            'messages': [{'role': 'system', 'content': system_prompt},
                         {'role': 'user', 'content': user_prompt}],
            self.max_tokens_field: max_tokens,
            'temperature': 0.7,
        }
        result, error = self._call(body, _GENERATE_READ_TIMEOUT)
        if error:
            return {'success': False, 'error': error}
        try:
            return _with_usage({'success': True, 'content': result['choices'][0]['message']['content']},
                               *_json_usage(result))
        except (KeyError, IndexError, TypeError) as e:
            return {'success': False, 'error': _redact(e, *self._secrets())}

    def get_model_name(self) -> str:
        return self.model

    def test_connection(self) -> Dict[str, Any]:
        body = {'model': self.model, 'messages': [{'role': 'user', 'content': self.probe_text}],
                self.max_tokens_field: 10}
        _result, error = self._call(body, _TEST_READ_TIMEOUT)
        if error:
            return {'success': False, 'error': error}
        return {'success': True, 'message': f'Connected to {self.connected_label} {self.model} successfully!'}


class MoonshotProvider(_ChatCompletionsProvider):
    """Moonshot AI (Kimi) provider."""

    base_url = 'https://api.moonshot.cn/v1'
    connected_label = 'Moonshot'
    probe_text = '测试'

    def __init__(self, api_key: str, model: str = 'moonshot-v1-8k'):
        super().__init__(api_key, model)


class MiniMaxProvider(_ChatCompletionsProvider):
    """MiniMax provider (chat completion v2: group id in the URL, own token field and status block)."""

    base_url = 'https://api.minimax.chat/v1'
    connected_label = 'MiniMax'
    probe_text = '测试'
    max_tokens_field = 'tokens_to_generate'

    def __init__(self, api_key: str, group_id: str, model: str = 'abab6.5-chat'):
        super().__init__(api_key, model)
        self.group_id = group_id

    def _url(self) -> str:
        return f'{self.base_url}/text/chatcompletion_v2?GroupId={self.group_id}'

    def _answer_error(self, result) -> Optional[str]:
        base = (result or {}).get('base_resp', {})
        if base.get('status_code') == 0:
            return None
        return _redact(f"MiniMax error: {base.get('status_msg', 'Unknown error')}", *self._secrets())


class OpenAIProvider(_ChatCompletionsProvider):
    """OpenAI provider."""

    base_url = 'https://api.openai.com/v1'
    connected_label = 'OpenAI'

    def __init__(self, api_key: str, model: str = 'gpt-4o'):
        super().__init__(api_key, model)

    def extract_receipt_fields(self, image_bytes, image_mime='image/jpeg', hint=None):
        """v3.17.471 — OpenAI vision via data URL. Requires a vision-capable model
        (gpt-4o, gpt-4o-mini, gpt-4-turbo, gpt-4-vision-preview).
        Older text-only models will return an error from OpenAI."""
        body = {
            'model': self.model,
            'max_tokens': 2048,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': _RECEIPT_SYSTEM_PROMPT},
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': _receipt_user_text(hint)},
                    {'type': 'image_url', 'image_url': {'url': f'data:{image_mime};base64,{_b64(image_bytes)}'}},
                ]},
            ],
        }
        try:
            resp = self._post(body, _VISION_READ_TIMEOUT)
            if resp.status_code != 200:
                return {'success': False, 'error': self._http_error(resp, limit=300)}
            answer = resp.json()
            return _with_usage(_parse_receipt_json(answer['choices'][0]['message']['content']), *_json_usage(answer))
        except (requests.exceptions.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            return {'success': False, 'error': _redact(exc, self.api_key)}


# Hostnames that make the loopback range reachable for Ollama — the same
# set the AI gateway uses (psa_ai.services.gateway._LOOPBACK).
OLLAMA_LOOPBACK_HOSTS = frozenset({'localhost', '127.0.0.1', '::1', '[::1]'})


def ollama_policy(base_url):
    """Outbound policy for the install-wide Ollama address (117.94).

    The local-AI exception the AI gateway applies to an approved Ollama
    profile: public and LAN addresses on any port; loopback only when the
    address itself names the local host. Cloud metadata endpoints and
    non-unicast addresses stay refused (core.safe_http).
    """
    from urllib.parse import urlsplit
    from core.safe_http import OutboundPolicy
    try:
        host = (urlsplit(base_url or '').hostname or '').lower()
    except ValueError:
        host = ''
    return OutboundPolicy(allow_lan=True, allow_local=host in OLLAMA_LOOPBACK_HOSTS,
                          allowed_ports=None)


def validate_ollama_url(base_url):
    """The URL if the Ollama policy allows it; raises core.safe_http.UnsafeURLError."""
    from core.safe_http import validate_url
    return validate_url(base_url, ollama_policy(base_url))


class OllamaProvider(LLMProvider):
    """Ollama on-premises LLM provider. No API key required — just a base URL.

    Every request goes through the outbound guard (core.safe_http) under
    `ollama_policy`; redirects are not followed and proxies are ignored.
    """

    def __init__(self, base_url: str = 'http://localhost:11434', model: str = 'llama3.2', **kwargs):
        self.base_url = (base_url or '').strip().rstrip('/')
        self.model = model

    def _session(self):
        """A guarded session, after checking the address text. Raises UnsafeURLError."""
        from core.safe_http import guard_session
        policy = ollama_policy(self.base_url)
        validate_ollama_url(self.base_url)
        session = requests.Session()
        session.trust_env = False
        session.max_redirects = 0
        return guard_session(session, policy)

    @staticmethod
    def _refused():
        return {'success': False,
                'error': 'This Ollama address is not allowed (cloud metadata, non-http(s) and '
                         'unusual addresses are refused).'}

    def generate(self, system_prompt: str, user_prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        from core.safe_http import UnsafeURLError
        try:
            resp = self._session().post(
                f'{self.base_url}/api/chat',
                json={
                    'model': self.model,
                    'messages': [
                        {'role': 'system', 'content': system_prompt},
                        {'role': 'user', 'content': user_prompt},
                    ],
                    'stream': False,
                    'options': {'num_predict': max_tokens},
                },
                # Kept below the gunicorn worker --timeout (300s) so a slow
                # model surfaces as this caught Timeout → clean JSON error,
                # rather than the worker being SIGKILLed and the browser
                # getting an HTML 500 ("returned HTML instead of JSON" — #138).
                timeout=AI_HTTP_TIMEOUT,
                allow_redirects=False,
            )
            if 300 <= resp.status_code < 400:
                return {'success': False, 'error': 'Ollama answered with a redirect; not followed.'}
            resp.raise_for_status()
            answer = resp.json()
            content = answer.get('message', {}).get('content', '')
            return _with_usage({'success': True, 'content': content},
                               answer.get('prompt_eval_count'), answer.get('eval_count'))
        except UnsafeURLError:
            return self._refused()
        except requests.exceptions.ConnectionError:
            return {'success': False, 'error': f'Cannot reach Ollama at {self.base_url} — is it running?'}
        except requests.exceptions.Timeout:
            return {'success': False, 'error': f'Ollama did not respond within {AI_HTTP_TIMEOUT}s. The model may be too large/slow for this host — try a smaller model or a shorter prompt.'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def get_model_name(self) -> str:
        return self.model

    def test_connection(self) -> Dict[str, Any]:
        from core.safe_http import UnsafeURLError
        try:
            resp = self._session().get(f'{self.base_url}/api/tags', timeout=10,
                                       allow_redirects=False)
            if 300 <= resp.status_code < 400:
                return {'success': False, 'error': 'Ollama answered with a redirect; not followed.'}
            resp.raise_for_status()
            models = [m.get('name', '') for m in resp.json().get('models', [])]
            model_list = ', '.join(models[:8]) if models else 'none found'
            return {'success': True, 'message': f'Connected to Ollama. Available models: {model_list}'}
        except UnsafeURLError:
            return self._refused()
        except requests.exceptions.ConnectionError:
            return {'success': False, 'error': f'Cannot reach Ollama at {self.base_url} — ensure Ollama is running and accessible.'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def extract_receipt_fields(self, image_bytes, image_mime='image/jpeg', hint=None):
        """v3.17.471 — Ollama vision. Requires a vision-capable model
        (llava, llava-llama3, llama3.2-vision, bakllava, etc.). Text-only
        models will refuse / hallucinate."""
        import base64
        b64 = base64.standard_b64encode(image_bytes).decode('ascii')
        user_text = _RECEIPT_USER_PROMPT + (
            f'\n\nUser-supplied hint: this is a {hint} receipt.' if hint else ''
        )
        body = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': _RECEIPT_SYSTEM_PROMPT},
                {'role': 'user', 'content': user_text, 'images': [b64]},
            ],
            'stream': False,
            'format': 'json',  # Ollama JSON-mode — forces parseable output
            'options': {'temperature': 0.1, 'num_predict': 2048},
        }
        from core.safe_http import UnsafeURLError
        try:
            resp = self._session().post(
                f'{self.base_url}/api/chat', json=body, timeout=120,
                allow_redirects=False,
            )
            if resp.status_code != 200:
                return {
                    'success': False,
                    'error': f'Ollama HTTP {resp.status_code}: {resp.text[:300]}',
                }
            answer = resp.json()
            text = answer.get('message', {}).get('content', '')
            return _with_usage(_parse_receipt_json(text), answer.get('prompt_eval_count'), answer.get('eval_count'))
        except UnsafeURLError:
            return self._refused()
        except requests.exceptions.ConnectionError:
            return {'success': False, 'error': f'Cannot reach Ollama at {self.base_url}'}
        except Exception as exc:
            return {'success': False, 'error': str(exc)}


def get_llm_provider(provider_name: str, **kwargs) -> Optional[LLMProvider]:
    """
    Factory function to get the appropriate LLM provider.

    Args:
        provider_name: Name of the provider ('anthropic', 'moonshot', 'minimax', 'minimax_coding', 'openai', 'ollama')
        **kwargs: Provider-specific configuration (api_key, model, etc.)

    Returns:
        LLMProvider instance or None if provider not found
    """
    providers = {
        'anthropic': AnthropicProvider,
        'moonshot': MoonshotProvider,
        'minimax': MiniMaxProvider,
        'minimax_coding': MiniMaxCodingProvider,
        'openai': OpenAIProvider,
        'ollama': OllamaProvider,
    }

    provider_class = providers.get(provider_name.lower())
    if provider_class:
        return provider_class(**kwargs)
    return None


def get_configured_provider() -> Optional[LLMProvider]:
    """
    v3.17.471 — return an instantiated LLMProvider built from Django
    settings, or None if the configured provider is missing credentials.

    Mirrors the provider selection in `AIDocumentationGenerator._init_provider`
    so receipt OCR and AI doc generation hit the same backend.
    """

    provider_name = (ai_config.get('LLM_PROVIDER') or '').lower()

    if provider_name == 'anthropic':
        key = ai_config.get('ANTHROPIC_API_KEY')
        if not key:
            return None
        return get_llm_provider('anthropic',
            api_key=key,
            model=ai_config.get('CLAUDE_MODEL'),
        )

    if provider_name == 'openai':
        key = ai_config.get('OPENAI_API_KEY')
        if not key:
            return None
        return get_llm_provider('openai',
            api_key=key,
            model=ai_config.get('OPENAI_MODEL'),
        )

    if provider_name == 'ollama':
        base = ai_config.get('OLLAMA_BASE_URL')
        if not base:
            return None
        return get_llm_provider('ollama',
            base_url=base,
            model=ai_config.get('OLLAMA_MODEL'),
        )

    if provider_name == 'moonshot':
        key = ai_config.get('MOONSHOT_API_KEY')
        if not key:
            return None
        return get_llm_provider('moonshot',
            api_key=key,
            model=ai_config.get('MOONSHOT_MODEL'),
        )

    if provider_name in ('minimax', 'minimax_coding'):
        key = ai_config.get('MINIMAX_API_KEY')
        if not key:
            return None
        return get_llm_provider(provider_name,
            api_key=key,
            group_id=ai_config.get('MINIMAX_GROUP_ID'),
            model=ai_config.get('MINIMAX_MODEL'),
        )

    return None


def is_llm_configured() -> tuple[bool, str]:
    """
    Check if any LLM provider is properly configured.

    Returns:
        tuple: (is_configured: bool, provider_name: str)
    """

    provider_name = ai_config.get('LLM_PROVIDER').lower()

    # Check if the selected provider has its required credentials
    if provider_name == 'anthropic':
        api_key = ai_config.get('ANTHROPIC_API_KEY')
        return (bool(api_key), 'Anthropic Claude')
    elif provider_name == 'moonshot':
        api_key = ai_config.get('MOONSHOT_API_KEY')
        return (bool(api_key), 'Moonshot AI (Kimi)')
    elif provider_name == 'minimax':
        api_key = ai_config.get('MINIMAX_API_KEY')
        group_id = ai_config.get('MINIMAX_GROUP_ID')
        return (bool(api_key and group_id), 'MiniMax Chat')
    elif provider_name == 'minimax_coding':
        api_key = ai_config.get('MINIMAX_CODING_API_KEY')
        return (bool(api_key), 'MiniMax Coding Plan (M2.5)')
    elif provider_name == 'openai':
        api_key = ai_config.get('OPENAI_API_KEY')
        return (bool(api_key), 'OpenAI')
    elif provider_name == 'ollama':
        base_url = ai_config.get('OLLAMA_BASE_URL')
        return (bool(base_url), 'Ollama (On-Premises)')
    else:
        return (False, 'Unknown')
