"""Common interface and HTTP plumbing for MDM providers.

A provider turns one MdmConnection into plain DeviceInfo records and a test
result; it never writes to the database (mdm.sync does).

Read-only by construction (106.1 / acceptance 4): `ProviderHTTP` sends only
GET requests to the provider's API. The one exception is the OAuth token
request, a POST to the token endpoint the provider class names explicitly
(`token_post`). No device command, policy change or other write exists in
this package — approved device actions are 106.4, later, and will need their
own permission, fresh authentication and typed confirmation.

Every call has a bounded timeout; HTTP 429 / 503 is retried once after a short
bounded wait (Retry-After capped), then reported. Pagination is bounded.
"""
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from typing import List, Optional

import requests
from django.utils.dateparse import parse_datetime

from core.safe_http import OutboundPolicy, UnsafeURLError, configured_service_policy, guard_session, validate_url

TIMEOUT = 20
MAX_PAGES = 200
MAX_DEVICES = 20000
MAX_RETRY_WAIT = 5


class ProviderError(Exception):
    """A provider call failed. Messages are written here (never raw exception
    text or response bodies), so they are safe to show."""

    def __init__(self, message='The MDM provider call failed.', reason=''):
        super().__init__(message)
        self.public_message = str(message)[:1000]
        self.reason = reason


@dataclass
class DeviceInfo:
    provider_id: str
    name: str = ''
    scope_key: str = ''
    scope_label: str = ''
    platform: str = 'other'
    manufacturer: str = ''
    model: str = ''
    serial_number: str = ''
    os_name: str = ''
    os_version: str = ''
    enrollment: str = ''
    enrolled_at: Optional[datetime] = None
    last_checkin_at: Optional[datetime] = None
    compliance: str = 'unknown'
    compliance_detail: str = ''
    encrypted: Optional[bool] = None
    policy_state: str = ''
    ownership: str = 'unknown'
    assigned_user_name: str = ''
    assigned_user_email: str = ''
    apps: Optional[list] = None          # None = the provider did not return apps
    extra: dict = field(default_factory=dict)


@dataclass
class TestResult:
    ok: bool
    message: str
    version: str = ''
    permissions: list = field(default_factory=list)
    capabilities: dict = field(default_factory=dict)
    excess: list = field(default_factory=list)


def as_dt(value) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = float(value) / (1000.0 if value > 10 ** 11 else 1.0)
        try:
            return datetime.fromtimestamp(secs, tz=dt_timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()[:40]
    if text.startswith('0001-01-01'):
        return None     # Graph's "never"
    dt = parse_datetime(text.replace('Z', '+00:00')) if 'T' in text or ' ' in text else None
    if dt is None:
        try:
            dt = datetime.strptime(text[:10], '%Y-%m-%d').replace(tzinfo=dt_timezone.utc)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt


def platform_of(text) -> str:
    t = (text or '').lower()
    if 'windows' in t:
        return 'windows'
    if 'ipad' in t:
        return 'ipados'
    if 'iphone' in t or t in ('ios', 'ipod'):
        return 'ios'
    if 'mac' in t:
        return 'macos'
    if 'android' in t:
        return 'android'
    if 'linux' in t or 'ubuntu' in t:
        return 'linux'
    return 'other'


class ProviderHTTP:
    """Bounded, GET-only HTTP for one connection (plus explicit token POSTs)."""

    def __init__(self, label, policy: Optional[OutboundPolicy] = None):
        self.label = label
        self.policy = policy or configured_service_policy()
        self.calls = 0

    def _session(self):
        s = guard_session(requests.Session(), self.policy)
        s.trust_env = False
        return s

    def _send(self, method, url, **kw):
        try:
            validate_url(url, self.policy)
        except UnsafeURLError as exc:
            raise ProviderError(f'The {self.label} address is not allowed ({exc}).', 'configuration_error') from exc
        for attempt in (1, 2):
            self.calls += 1
            try:
                resp = self._session().request(method, url, timeout=TIMEOUT, verify=True, **kw)
            except UnsafeURLError as exc:
                raise ProviderError(f'The {self.label} address is not allowed ({exc}).',
                                    'configuration_error') from exc
            except requests.RequestException as exc:
                kind = 'timeout' if 'Timeout' in exc.__class__.__name__ else 'endpoint_unavailable'
                raise ProviderError(f'Cannot reach {self.label}: {exc.__class__.__name__}.', kind) from exc
            if resp.status_code in (429, 503):
                if attempt == 2:
                    break
                try:
                    wait = float(resp.headers.get('Retry-After') or 1)
                except ValueError:
                    wait = 1
                time.sleep(min(max(wait, 0), MAX_RETRY_WAIT))
                continue
            return resp
        raise ProviderError(f'{self.label} is rate limiting requests (HTTP {resp.status_code}); '
                            f'the next sync tries again.', 'rate_limited')

    def token_post(self, url, data):
        resp = self._send('POST', url, data=data, headers={'Accept': 'application/json'})
        if resp.status_code in (400, 401, 403):
            raise ProviderError(f'{self.label} refused the credentials (HTTP {resp.status_code}). Check the '
                                f'client ID, secret or key and that consent was granted.', 'authentication_failure')
        if resp.status_code != 200:
            raise ProviderError(f'{self.label} token endpoint returned HTTP {resp.status_code}.', 'invalid_response')
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f'{self.label} returned a token response that is not JSON.',
                                'invalid_response') from exc
        if not data.get('access_token'):
            raise ProviderError(f'{self.label} returned no access token.', 'invalid_response')
        return data

    def get(self, url, headers=None, params=None, allow=(200,)):
        resp = self._send('GET', url, headers=headers or {}, params=params)
        if resp.status_code in (401,):
            raise ProviderError(f'{self.label} refused the access token (HTTP 401).', 'authentication_failure')
        if resp.status_code == 403:
            raise ProviderError(f'{self.label} denied the request (HTTP 403): the credential lacks a read '
                                f'permission.', 'permission_denied')
        if resp.status_code not in allow:
            raise ProviderError(f'{self.label} returned HTTP {resp.status_code}.', 'invalid_response')
        if resp.status_code != 200:
            return resp.status_code, None
        try:
            return resp.status_code, resp.json()
        except ValueError as exc:
            raise ProviderError(f'{self.label} returned a response that is not JSON.', 'invalid_response') from exc

    def probe(self, url, headers=None, params=None):
        """True when a read is allowed, False on 403/404; raises otherwise."""
        try:
            status, _ = self.get(url, headers=headers, params=params, allow=(200, 404))
        except ProviderError as exc:
            if exc.reason == 'permission_denied':
                return False
            raise
        return status == 200


class BaseMdmProvider:
    kind = ''
    label = ''
    available = True
    apps_supported = False

    def __init__(self, connection):
        self.connection = connection
        self.http = ProviderHTTP(self.label, self._policy())

    def _policy(self):
        return configured_service_policy()

    def creds(self):
        return self.connection.get_credentials() or {}

    def need(self, *keys):
        c = self.creds()
        missing = [k for k in keys if not c.get(k)]
        if missing:
            raise ProviderError(f'Missing credential: {", ".join(missing)}.', 'configuration_error')
        return c

    def test_connection(self) -> TestResult:
        raise NotImplementedError

    def list_devices(self) -> List[DeviceInfo]:
        raise NotImplementedError


def cap(items, limit=MAX_DEVICES):
    if len(items) > limit:
        raise ProviderError(f'More than {limit} devices returned; narrow the connection.', 'invalid_response')
    return items
