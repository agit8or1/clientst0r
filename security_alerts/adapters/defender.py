"""Microsoft Defender for Endpoint — alert polling and isolation requests
(roadmap 84.5, 86.2). Replaces the reference stub.

Built from Microsoft's published Defender for Endpoint API documentation
(learn.microsoft.com/defender-endpoint/api, pages checked 2026-12-24):

* token: OAuth 2.0 client credentials at
  ``https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token`` with scope
  ``https://api.securitycenter.microsoft.com/.default`` (the documented
  resource; the API host itself is ``api.security.microsoft.com``);
* alerts: ``GET /api/alerts`` with ``$filter=lastUpdateTime ge …``, ``$top``
  and ``$skip`` (application permission Alert.ReadWrite.All; Alert.Read.All
  suffices for reading);
* isolation: ``POST /api/machines/{id}/isolate`` (body Comment,
  IsolationType) and ``POST /api/machines/{id}/unisolate`` (Comment), both
  answering 201 with a machineAction (Machine.Isolate permission);
* read-back: ``GET /api/machineactions?$filter=machineId eq '{id}'`` — the
  device's Isolate / Unisolate actions and their status (Pending,
  InProgress, Succeeded, Failed, TimeOut, Cancelled). The machine entity has
  no documented isolation field, so the newest finished Isolate or
  Unisolate action on the device is its isolation state as Defender
  reports it.

Clientst0r only *requests* isolation: Defender authorizes and executes it.
Credentials live in the connection's encrypted credential field as JSON
``{"tenant_id": …, "client_id": …, "client_secret": …}``; the bearer token is
fetched per run and never stored. Not run against a live tenant: the tests
replay recorded shapes from the documentation.
"""
from datetime import timedelta
from typing import ClassVar
from urllib.parse import quote

from integrations.sdk.registry import register

from . import http
from .base import SecurityProvider

LABEL = 'Microsoft Defender for Endpoint'
DEFAULT_API = 'https://api.security.microsoft.com'
TOKEN_URL = 'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token'
TOKEN_SCOPE = 'https://api.securitycenter.microsoft.com/.default'
# Commercial cloud API hosts (api., api-us., api-eu., api-uk. …).
API_HOSTS = ('.security.microsoft.com', '.securitycenter.microsoft.com')
LOGIN_HOSTS = ('login.microsoftonline.com',)
PAGE_SIZE = 500
MAX_PAGES = 20
FIRST_POLL_LOOKBACK = timedelta(hours=24)
ACTION_HISTORY = 50

SEVERITY = {'unspecified': 'medium', 'informational': 'info', 'low': 'low', 'medium': 'medium', 'high': 'high'}
# Kept from each alert: enough to triage and to find the device, no evidence blobs.
KEEP = ('id', 'incidentId', 'severity', 'status', 'category', 'detectionSource', 'threatName', 'title',
        'alertCreationTime', 'lastUpdateTime', 'machineId', 'computerDnsName', 'mitreTechniques')

FINISHED_OK = 'Succeeded'
IN_FLIGHT = ('Pending', 'InProgress')
FAILED = ('Failed', 'TimeOut', 'Cancelled')


class CredentialsMissing(http.VendorHTTPError):
    health_reason = 'configuration_error'


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


@register
class DefenderForEndpoint(SecurityProvider):
    slug = 'security_defender'
    label = LABEL
    category = 'security_edr'
    icon = 'fa-shield-virus'
    supports_polling = True
    supports_isolation = True
    supports_empty_window_probe = True
    ordering_guaranteed = False
    capabilities: ClassVar[dict] = {'security_alerts': 'fully_implemented'}
    capability_tests = ('security_alerts/tests_defender.py::DefenderPollTests',)
    capability_note = ('Alerts polled from the Defender for Endpoint API and isolation requests with read-back; '
                       'tested against documented response shapes, not a live tenant.')

    # --- plumbing ---------------------------------------------------------------------

    def _base(self, connection):
        base = (connection.base_url or DEFAULT_API).rstrip('/')
        return http.check_url(base, API_HOSTS)

    def _token(self, connection):
        creds = connection.get_credentials()
        tenant, client_id, secret = (creds.get('tenant_id'), creds.get('client_id'), creds.get('client_secret'))
        if not (tenant and client_id and secret):
            raise CredentialsMissing('Defender credentials need tenant_id, client_id and client_secret.')
        url = TOKEN_URL.format(tenant=quote(str(tenant), safe=''))
        resp = http.request('POST', url, allowed_hosts=LOGIN_HOSTS, label='Microsoft sign-in', data={
            'grant_type': 'client_credentials', 'client_id': client_id, 'client_secret': secret,
            'scope': TOKEN_SCOPE})
        token = http.json_of(resp, 'Microsoft sign-in').get('access_token')
        if not token:
            raise http.VendorHTTPError('Microsoft sign-in returned no access token', health_reason='auth_failed')
        return token

    def _get(self, connection, token, path, params=None):
        resp = http.request('GET', self._base(connection) + path, allowed_hosts=API_HOSTS, label=LABEL,
                            headers={'Authorization': f'Bearer {token}'}, params=params)
        body = http.json_of(resp, LABEL)
        return body

    def _values(self, body):
        value = body.get('value')
        if not isinstance(value, list):
            raise http.VendorHTTPError(f'{LABEL} answered without a value list', health_reason='invalid_response')
        return value

    # --- connection test and alerts ---------------------------------------------------

    def test_connection(self, connection):
        try:
            token = self._token(connection)
            self._values(self._get(connection, token, '/api/alerts', {'$top': 1}))
        except http.VendorHTTPError as exc:
            from integrations.health import redact_for
            return {'ok': False, 'message': redact_for(connection, exc)}
        return {'ok': True, 'message': 'Signed in and read alerts from Defender for Endpoint.'}

    def poll_alerts(self, connection, since=None):
        from django.utils import timezone
        since = since or (timezone.now() - FIRST_POLL_LOOKBACK)
        token = self._token(connection)
        out = []
        for page in range(MAX_PAGES):
            params = {'$filter': f'lastUpdateTime ge {_iso(since)}', '$top': PAGE_SIZE, '$skip': page * PAGE_SIZE}
            rows = self._values(self._get(connection, token, '/api/alerts', params))
            out.extend(self.normalize(r) for r in rows if isinstance(r, dict))
            if len(rows) < PAGE_SIZE:
                return out
        raise http.VendorHTTPError(f'More than {PAGE_SIZE * MAX_PAGES} alerts changed in one window; '
                                   f'shorten the poll interval', health_reason='invalid_response')

    def probe_empty_window(self, connection, window_start, window_end):
        token = self._token(connection)
        self._values(self._get(connection, token, '/api/alerts', {'$top': 1}))
        return True

    @staticmethod
    def normalize(row):
        sev = SEVERITY.get(str(row.get('severity') or '').lower(), 'medium')
        return {
            'external_id': str(row.get('id') or ''),
            'severity': sev,
            'title': row.get('title') or 'Defender alert',
            'description': row.get('description') or '',
            'asset_hint': row.get('computerDnsName') or '',
            'occurred_at': row.get('alertCreationTime'),
            'raw_payload': {k: row.get(k) for k in KEEP if k in row},
        }

    # --- isolation (requested here, executed by Defender) -----------------------------

    @staticmethod
    def device_id_from_alert(alert):
        payload = alert.raw_payload if isinstance(alert.raw_payload, dict) else {}
        return str(payload.get('machineId') or '')[:120]

    def _post_action(self, connection, device_id, verb, body):
        token = self._token(connection)
        url = f'{self._base(connection)}/api/machines/{quote(device_id, safe="")}/{verb}'
        resp = http.request('POST', url, allowed_hosts=API_HOSTS, label=LABEL,
                            headers={'Authorization': f'Bearer {token}'}, json=body)
        action = http.json_of(resp, LABEL)
        return {'vendor_action_id': str(action.get('id') or '')[:120], 'vendor_status': str(action.get('status') or '')}

    def request_isolation(self, connection, device_id, comment):
        return self._post_action(connection, device_id, 'isolate', {'Comment': comment[:900], 'IsolationType': 'Full'})

    def request_release(self, connection, device_id, comment):
        return self._post_action(connection, device_id, 'unisolate', {'Comment': comment[:900]})

    def read_isolation_state(self, connection, device_id):
        """The device's isolation state as Defender reports it (see
        ``isolation_state_from_actions``)."""
        token = self._token(connection)
        safe_id = str(device_id).replace("'", "''")
        rows = self._values(self._get(connection, token, '/api/machineactions', {
            '$filter': f"machineId eq '{safe_id}'", '$top': ACTION_HISTORY}))
        return isolation_state_from_actions(rows)


def _isolation_actions(rows):
    """Isolate / Unisolate actions, newest first."""
    actions = [r for r in rows if isinstance(r, dict) and r.get('type') in ('Isolate', 'Unisolate')]
    return sorted(actions, key=lambda r: str(r.get('creationDateTimeUtc') or ''), reverse=True)


def isolation_state_from_actions(rows):
    """From a device's machine actions: ``state`` is isolated / not_isolated
    from the newest *succeeded* Isolate or Unisolate action (unknown when
    there is none); ``as_of`` is that action's last update time;
    ``statuses`` maps every Isolate / Unisolate action id to Defender's
    status and ``outcomes`` to pending / succeeded / failed / unknown, so a
    caller can tell whether its own request is pending, failed or done."""
    actions = _isolation_actions(rows)
    statuses = {str(r.get('id') or ''): str(r.get('status') or '') for r in actions}
    out = {'state': 'unknown', 'as_of': None, 'action_id': '', 'action_created': None, 'statuses': statuses,
           'outcomes': {k: outcome_of(v) for k, v in statuses.items()}}
    done = next((r for r in actions if r.get('status') == FINISHED_OK), None)
    if done is not None:
        out.update(_finished_state(done))
    return out


def _finished_state(done):
    return {'state': 'isolated' if done.get('type') == 'Isolate' else 'not_isolated',
            'as_of': done.get('lastUpdateDateTimeUtc') or done.get('creationDateTimeUtc'),
            'action_id': str(done.get('id') or ''), 'action_created': done.get('creationDateTimeUtc')}


def outcome_of(status):
    if status == FINISHED_OK:
        return 'succeeded'
    if status in IN_FLIGHT:
        return 'pending'
    if status in FAILED:
        return 'failed'
    return 'unknown'
