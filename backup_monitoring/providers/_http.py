"""Guarded outbound HTTP for API backup providers (Comet, Veeam).

Same rules as the Proxmox Backup Server provider: SR-02 address policy (a
private address only when the connection is marked as on a private
network), TLS verification per connection, bounded timeouts, no proxy from
the environment, and error messages written here (never exception text).
"""
import requests

from core.safe_http import OutboundPolicy, UnsafeURLError, configured_service_policy, guard_session, validate_url

from .base import ProviderError

TIMEOUT = (5, 20)   # connect, read


def policy_for(connection) -> OutboundPolicy:
    base = configured_service_policy()
    if getattr(connection, 'allow_private_address', False):
        return OutboundPolicy(allow_lan=True, allow_local=base.allow_local, allowed_ports=None)
    return base


def _refusal(exc) -> str:
    return ('The backup server address is not allowed: ' + str(exc) + '. A server on a private network '
            'needs "Server is on a private network" on the connection.')


def request(connection, method, path, *, label, headers=None, params=None, data=None, timeout=TIMEOUT):
    """One request to ``connection.base_url + path``. Returns the response for
    any HTTP status (callers interpret 4xx); raises ProviderError for an
    address refusal or a network failure."""
    base = (connection.base_url or '').rstrip('/')
    if not base:
        raise ProviderError('No base URL configured.', 'configuration_error')
    url = f'{base}{path}'
    policy = policy_for(connection)
    try:
        validate_url(url, policy)
    except UnsafeURLError as exc:
        raise ProviderError(_refusal(exc), 'configuration_error') from exc
    session = guard_session(requests.Session(), policy)
    session.trust_env = False
    try:
        return session.request(method, url, headers=headers, params=params, data=data, timeout=timeout,
                               verify=connection.verify_tls, allow_redirects=False)
    except UnsafeURLError as exc:
        raise ProviderError(_refusal(exc), 'configuration_error') from exc
    except requests.RequestException as exc:
        raise ProviderError(f'Cannot reach {base}: {exc.__class__.__name__}',
                            'timeout' if 'Timeout' in exc.__class__.__name__ else 'endpoint_unavailable') from exc
    finally:
        session.close()


def check_status(resp, label, path):
    if resp.status_code in (401, 403):
        raise ProviderError(f'{label} refused the credentials (HTTP {resp.status_code}).',
                            'authentication_failure' if resp.status_code == 401 else 'permission_denied')
    if resp.status_code != 200:
        from events.source_health import classify_status
        raise ProviderError(f'{label} returned HTTP {resp.status_code} for {path}.',
                            classify_status(resp.status_code) or 'invalid_response',
                            retry_after=resp.headers.get('Retry-After'))


def json_of(resp, label):
    try:
        return resp.json()
    except ValueError as exc:
        raise ProviderError(f'{label} returned a response that is not JSON.', 'invalid_response') from exc
