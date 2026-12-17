"""
ConnectWise RMM provider (the cloud ConnectWise RMM on the ConnectWise Asio
platform), read-only. Distinct from ConnectWise Automate (connectwise_automate.py).

Documentation and sources (checked 2026-12-16):
  * ConnectWise's own API reference is on the ConnectWise Developer Network
    (https://developer.connectwise.com/Products/ConnectWise_Platform), which
    is behind a partner login: it could not be read for this client.
  * The platform's OpenAPI document as published with a partner tool
    (https://github.com/tfournet/asio-cli/blob/main/openapi.yml, "ConnectWise
    Asio APIs", servers openapi.service.itsupport247.net / .euplatform /
    .auplatform): POST /v1/token (JSON body, client credentials),
    GET /api/platform/v1/device/endpoints (scope platform.asset.read),
    GET /api/platform/v1/device/endpoints/{endpointID},
    GET /api/platform/v1/company/companies (platform.companies.read),
    GET /api/platform/v1/company/sites (platform.sites.read).
  * The token request format was confirmed against the public token route on
    2026-12-16 without credentials: a form-encoded body is refused with
    "failed to decode request invalid JSON"; a JSON body without values names
    grant_type, client_id and client_secret as required.
  * Agent availability (GET /api/platform/v2/device/endpoints/heartbeat,
    resourceType=endpoints, up to 400 endpoint IDs per call, answering
    successfulRecords[].endpoints[] with endpointID / Availability /
    DcDateTimeUTC) is not in that OpenAPI document; it is taken from two
    public partner clients (github.com/servosity/msp-skills
    skills/connectwise-rmm, github.com/MSPbotsAIFramework/connectwise-asio-mcp).
    It is read best effort: when it fails, online state is unknown (shown
    offline), never guessed.

Authentication: an API client (ConnectWise RMM → Integrations → API Access)
gives a client ID and secret. The region comes from the client ID prefix
(0e30 North America, 0e31 Europe, 0e32 Australia) and is the base URL here.

Alerts: the platform API only lets integrators create, update and delete
alerts (/v1/alerts PUT/POST/DELETE); there is no route that lists RMM alerts,
so this provider supplies none (supports_alerts = False). Nothing here writes
to the RMM: no automation, agent, policy, ticket or alert route is called.
"""
import logging
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..rmm_base import AuthenticationError, BaseRMMProvider, ProviderError, RateLimitError

logger = logging.getLogger('integrations')


class ConnectWiseRMMProvider(BaseRMMProvider):
    """ConnectWise RMM (Asio): endpoints, companies/sites, software."""

    provider_name = 'ConnectWise RMM'
    supports_alerts = False
    supports_software = True

    TOKEN_PATH = '/v1/token'
    # Read scopes for the routes above. One scope the API client was not
    # granted fails the whole token request, so the connection can override
    # them (credential 'scope').
    DEFAULT_SCOPE = 'platform.companies.read platform.sites.read platform.asset.read'
    TOKEN_MARGIN_SECONDS = 60
    HEARTBEAT_BATCH = 400

    ENDPOINTS = '/api/platform/v1/device/endpoints'
    COMPANIES = '/api/platform/v1/company/companies'
    SITES = '/api/platform/v1/company/sites'
    HEARTBEAT = '/api/platform/v2/device/endpoints/heartbeat'

    _access_token = None
    _token_expires_at = 0.0

    def __init__(self, connection):
        super().__init__(connection)
        self._software = {}

    # -- authentication -------------------------------------------------

    def _get_auth_headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {self._token()}',
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-Request-ID': str(uuid.uuid4()),
        }

    def _token(self) -> str:
        if self._access_token and time.monotonic() < self._token_expires_at:
            return self._access_token
        credentials = self.connection.get_credentials() or {}
        client_id = (credentials.get('client_id') or '').strip()
        client_secret = credentials.get('client_secret') or ''
        if not client_id or not client_secret:
            raise AuthenticationError('ConnectWise RMM client ID and client secret are not configured')
        scope = ' '.join((credentials.get('scope') or '').split()) or self.DEFAULT_SCOPE
        self._exchange_token(client_id, client_secret, scope)
        return self._access_token

    def _exchange_token(self, client_id, client_secret, scope):
        """POST {base}/v1/token with a JSON body through the guarded session
        (no redirects, the same timeouts). Errors name ConnectWise's error
        text only, never the secret or the token."""
        import requests
        body = {'grant_type': 'client_credentials', 'client_id': client_id,
                'client_secret': client_secret, 'scope': scope}
        try:
            response = self.session.post(
                f'{self.base_url}{self.TOKEN_PATH}', json=body, allow_redirects=False,
                headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
                timeout=self._timeout())
        except requests.exceptions.RequestException as e:
            raise ProviderError(f'ConnectWise RMM token request failed: {type(e).__name__}') from None
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        if not isinstance(answer, dict):
            answer = {}
        token = answer.get('access_token')
        if response.status_code == 429:
            raise RateLimitError('ConnectWise RMM rate limit reached while signing in')
        if response.status_code != 200 or not token:
            code = str(answer.get('description') or answer.get('error') or f'HTTP {response.status_code}')
            code = code.replace(client_secret, '***') if client_secret else code
            raise AuthenticationError(
                f'ConnectWise RMM refused the client credentials sign-in ({code[:80]}). Check the client ID, '
                'secret and region URL, and that the API client was granted the scopes '
                f'"{scope}".')
        try:
            lifetime = max(int(answer.get('expires_in') or 3600), 0)
        except (TypeError, ValueError):
            lifetime = 3600
        self._access_token = token
        self._token_expires_at = time.monotonic() + max(lifetime - self.TOKEN_MARGIN_SECONDS, 0)

    # -- HTTP helpers ---------------------------------------------------

    def _json(self, endpoint, params=None):
        response = self._make_request('GET', endpoint, params=params, allow_redirects=False)
        try:
            return response.json()
        except ValueError:
            raise ProviderError(f'ConnectWise RMM returned a response that is not JSON for {endpoint}') from None

    def test_connection(self) -> bool:
        try:
            return isinstance(self._json(self.COMPANIES), list)
        except Exception as e:
            logger.error(f'ConnectWise RMM connection test failed: {e}')
            return False

    # -- lookups --------------------------------------------------------

    def _names(self):
        """Company and site names by ID (display only; identity is the ID)."""
        companies, sites = {}, {}
        try:
            for row in self._json(self.COMPANIES) or []:
                if isinstance(row, dict) and row.get('id'):
                    companies[str(row['id'])] = row.get('friendlyName') or row.get('name') or ''
            for row in self._json(self.SITES) or []:
                if isinstance(row, dict) and row.get('id'):
                    sites[str(row['id'])] = row.get('friendlyName') or row.get('name') or ''
        except Exception as e:
            logger.warning(f'ConnectWise RMM: company/site names unavailable: {e}')
        return companies, sites

    def _heartbeats(self, ids):
        """{endpointID: (available, last_seen)} from the v2 heartbeat route,
        400 IDs per call. A batch that fails leaves its endpoints unknown."""
        out = {}
        for start in range(0, len(ids), self.HEARTBEAT_BATCH):
            batch = ids[start:start + self.HEARTBEAT_BATCH]
            try:
                body = self._json(self.HEARTBEAT, {'resourceType': 'endpoints', 'resources': ','.join(batch)})
            except Exception as e:
                logger.warning(f'ConnectWise RMM: agent availability unavailable for {len(batch)} endpoints: {e}')
                continue
            records = body.get('successfulRecords') if isinstance(body, dict) else None
            for rec in records if isinstance(records, list) else []:
                for ep in (rec.get('endpoints') if isinstance(rec, dict) else None) or []:
                    if not isinstance(ep, dict):
                        continue
                    ident = ep.get('endpointID') or ep.get('endpointId') or ep.get('EndpointID')
                    if ident:
                        available = ep.get('Availability', ep.get('availability'))
                        seen = ep.get('DcDateTimeUTC') or ep.get('dcDateTimeUTC')
                        out[str(ident)] = (available is True, seen)
        return out

    # -- devices --------------------------------------------------------

    def _endpoint_list(self):
        body = self._json(self.ENDPOINTS)
        rows = body.get('endpoints') if isinstance(body, dict) else None
        if not isinstance(rows, list):
            # Never read an unknown payload as "no endpoints".
            raise ProviderError('ConnectWise RMM returned an unexpected payload for the endpoint list')
        return [r for r in rows if isinstance(r, dict) and (r.get('endpointId') or r.get('endpointID'))]

    def _detail(self, endpoint_id):
        body = self._json(f'{self.ENDPOINTS}/{endpoint_id}')
        if not isinstance(body, dict):
            raise ProviderError('unexpected payload')
        return body

    def list_devices(self, page_size: int = 100, updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """The partner's endpoint list (one unpaged call, as documented),
        then each endpoint's details (name, OS, hardware, network, software)
        and agent availability. The API has no "changed since" filter.

        An endpoint whose detail read fails is left out of this sync (its
        stored record is kept rather than blanked); when every detail read
        fails the sync fails."""
        try:
            rows = self._endpoint_list()
            self._company_names, self._site_names = self._names()
            ids = [str(r.get('endpointId') or r.get('endpointID')) for r in rows]
            heartbeats = self._heartbeats(ids)
            devices, failed = [], 0
            self._software = {}
            for row in rows:
                ident = str(row.get('endpointId') or row.get('endpointID'))
                try:
                    detail = self._detail(ident)
                except Exception as e:
                    failed += 1
                    logger.error(f'ConnectWise RMM: details of endpoint {ident} unavailable: {e}')
                    continue
                merged = dict(row, **detail)
                software = merged.pop('installedSoftwares', None)
                if isinstance(software, list):
                    self._software[ident] = software
                if ident in heartbeats:
                    merged['_availability'], merged['_last_seen'] = heartbeats[ident]
                try:
                    devices.append(self.normalize_device(merged))
                except Exception as e:
                    logger.error(f'Error normalizing ConnectWise RMM endpoint {ident}: {e}')
            if rows and failed == len(rows):
                raise ProviderError('ConnectWise RMM: no endpoint details could be read')
            if failed:
                logger.warning(f'ConnectWise RMM: {failed} of {len(rows)} endpoints skipped this sync')
            logger.info(f'ConnectWise RMM: retrieved {len(devices)} endpoints')
            return devices
        except ProviderError:
            raise
        except Exception as e:
            logger.error(f'Error listing ConnectWise RMM endpoints: {e}')
            raise ProviderError(f'Failed to list devices: {e}')

    def get_device(self, device_id: str) -> Dict[str, Any]:
        try:
            detail = dict(self._detail(device_id))
            detail.pop('installedSoftwares', None)
            beat = self._heartbeats([str(device_id)]).get(str(device_id))
            if beat:
                detail['_availability'], detail['_last_seen'] = beat
            if not hasattr(self, '_company_names'):
                self._company_names, self._site_names = self._names()
            return self.normalize_device(detail)
        except Exception as e:
            logger.error(f'Error getting ConnectWise RMM endpoint {device_id}: {e}')
            raise ProviderError(f'Failed to get device: {e}')

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict[str, Any]]:
        """The platform API has no route that lists RMM alerts."""
        return []

    def list_software(self, device_id: str) -> List[Dict[str, Any]]:
        rows = self._software.get(str(device_id))
        if rows is None:
            try:
                rows = self._detail(device_id).get('installedSoftwares')
                if not isinstance(rows, list):
                    raise ProviderError('unexpected payload')
            except Exception as e:
                logger.error(f'Error listing ConnectWise RMM software for {device_id}: {e}')
                raise ProviderError(f'Failed to list software: {e}')
        return [self.normalize_software(r) for r in rows if isinstance(r, dict) and r.get('name')]

    # -- normalisation ----------------------------------------------------

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        An endpoint list row merged with its details (OpenAPI example):

            {"endpointId": "b1ba…", "clientId": "436f…", "siteId": "436f…", "regId": "…",
             "endpointType": "Desktop", "osType": "windows",
             "friendlyName": "FRONTDESK", "createTimeUTC": "2023-12-26T17:12:11.994Z",
             "system": {"systemName": "FRONTDESK", "model": "OptiPlex 7090", "serialNumber": "…",
                        "domain": "corp.local", "category": "…"},
             "bios": {"manufacturer": "Dell Inc.", "serialNumber": "ABC123"},
             "baseBoard": {"manufacturer": "…", "model": "…", "serialNumber": "…"},
             "os": {"product": "Windows 11 Pro", "version": "10.0.22631", "type": "…"},
             "networks": [{"ipv4": "192.168.1.10", "macAddress": "00:11:22:33:44:55"}]}

        plus `_availability` / `_last_seen` from the heartbeat route when it
        answered. clientId is the customer, siteId its site.
        """
        system = raw_data.get('system') if isinstance(raw_data.get('system'), dict) else {}
        bios = raw_data.get('bios') if isinstance(raw_data.get('bios'), dict) else {}
        board = raw_data.get('baseBoard') if isinstance(raw_data.get('baseBoard'), dict) else {}
        os_info = raw_data.get('os') if isinstance(raw_data.get('os'), dict) else {}

        ident = raw_data.get('endpointId') or raw_data.get('endpointID') or ''
        client_id = raw_data.get('clientId') or raw_data.get('clientID') or ''
        site_id = raw_data.get('siteId') or raw_data.get('siteID') or ''
        os_name = os_info.get('product') or raw_data.get('osType') or ''
        os_version = f"{os_name} {os_info['version']}".strip() if os_info.get('version') else os_name

        ip_address, mac = None, ''
        for nic in raw_data.get('networks') or []:
            if not isinstance(nic, dict):
                continue
            v4 = nic.get('ipv4') or next((a for a in nic.get('ipv4List') or [] if a), None)
            if v4 and not self._unspecified(v4):
                ip_address, mac = v4, (nic.get('macAddress') or '')[:17]
                break

        name = raw_data.get('friendlyName') or system.get('systemName') or ''
        hostname = system.get('systemName') or name
        return {
            'external_id': str(ident),
            'device_name': name,
            'device_type': self._device_type(raw_data.get('endpointType'), os_name, raw_data.get('resourceType')),
            'manufacturer': bios.get('manufacturer') or board.get('manufacturer') or system.get('product') or '',
            'model': system.get('model') or board.get('model') or '',
            'serial_number': system.get('serialNumber') or bios.get('serialNumber') or board.get('serialNumber') or '',
            'os_type': self._map_os_type(f"{raw_data.get('osType') or ''} {os_name}"),
            'os_version': os_version,
            'hostname': hostname,
            'ip_address': ip_address,
            'mac_address': mac,
            # Unknown availability (no heartbeat answer) is never shown online.
            'is_online': raw_data.get('_availability') is True,
            'last_seen': self._parse_datetime(raw_data.get('_last_seen')),
            'client_id': str(client_id),
            'client_name': getattr(self, '_company_names', {}).get(str(client_id), ''),
            'site_id': str(site_id),
            'site_name': getattr(self, '_site_names', {}).get(str(site_id), ''),
            'raw_data': raw_data,
        }

    @staticmethod
    def _unspecified(address):
        import ipaddress
        try:
            return ipaddress.ip_address(str(address).strip()).is_unspecified
        except ValueError:
            return True  # not an address: not used

    @staticmethod
    def _device_type(endpoint_type, os_name, resource_type):
        text = f'{endpoint_type or ""} {resource_type or ""}'.lower()
        if 'server' in text or 'server' in str(os_name).lower():
            return 'server'
        if 'laptop' in text or 'notebook' in text:
            return 'laptop'
        if 'desktop' in text or 'workstation' in text:
            return 'workstation'
        if 'virtual' in text or 'guest' in text or 'hypervisor' in text:
            return 'virtual'
        if 'network' in text:
            return 'network'
        if 'mobile' in text:
            return 'mobile'
        return 'unknown'

    @staticmethod
    def _map_os_type(text):
        text = (text or '').lower()
        if 'windows' in text:
            return 'windows'
        if 'mac' in text or 'darwin' in text or 'os x' in text:
            return 'macos'
        if any(w in text for w in ('linux', 'ubuntu', 'debian', 'centos', 'red hat', 'rhel', 'suse')):
            return 'linux'
        return 'other'

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError('ConnectWise RMM has no alert list in its API')

    def normalize_software(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """{"name": "…", "version": "…", "publisher": "…", "installDate": "2019-01-16T14:01:12.884Z"}"""
        return {
            'external_id': '',
            'name': raw_data.get('name') or '',
            'version': raw_data.get('version') or '',
            'vendor': raw_data.get('publisher') or '',
            'install_date': self._parse_datetime(raw_data.get('installDate')),
            'raw_data': raw_data,
        }
