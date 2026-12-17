"""
N-able N-central RMM provider (63.27). Read-only.

API documentation (N-able developer portal, read 2026-12-16):
- Authentication: https://developer.n-able.com/n-central/docs/managing-authentication
  and https://developer.n-able.com/n-central/reference/authenticate
  POST /api/auth/authenticate with ``Authorization: Bearer <User-API token (JWT)>``
  returns ``{"tokens": {"access": {"token", "type": "Bearer", "expirySeconds": 3600},
  "refresh": {"token", "type": "Body", "expirySeconds": 90000}}}``.
- Devices: https://developer.n-able.com/n-central/docs/retrieve-device-details and
  https://developer.n-able.com/n-central/reference/listdevices
  GET /api/devices?pageNumber=&pageSize= → ``{data: [Device], pageNumber, pageSize, itemCount,
  totalItems, totalPages, _links}``; GET /api/devices/{deviceId}; GET /api/devices/{deviceId}/assets.
- Active issues: https://developer.n-able.com/n-central/docs/active-issues-api
  GET /api/org-units/{orgUnitId}/active-issues (customer and site org units only; marked preview).
- Customers and sites: GET /api/customers, GET /api/sites (paged like devices).
- Limits and known issues: https://developer.n-able.com/n-central/docs/rest-api-known-issues-and-limitations
  (per-endpoint concurrency limits, HTTP 429 when exceeded; some errors arrive as an "Error Message"
  field inside a 200 response; the token exchange has to be repeated after an N-central restart).

Not documented by N-able (and so handled conservatively here):
- The meaning of ``notificationState`` in active issues. The values used below are N-central's
  service state ids from its older SOAP API (3 Normal, 4 Warning, 5 Failed, ...); an unknown value
  becomes a warning, never "info".
- An online flag: the device list has none. A device counts as online only when its
  ``lastApplianceCheckinTime`` is recent (ONLINE_WINDOW); no check-in time means offline, never green.

The stored User-API token (JWT) is exchanged for a short-lived access token held only in this
provider instance. No remote control, scripts, patching or other actions are called.
"""
import logging
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional

import requests

from ..rmm_base import AuthenticationError, BaseRMMProvider, ProviderError

logger = logging.getLogger('integrations')


class NableNcentralProvider(BaseRMMProvider):
    provider_name = 'N-able N-central'
    supports_software = False
    supports_alerts = True

    AUTH_PATH = '/api/auth/authenticate'
    PAGE_SIZE = 100
    MAX_PAGES = 10000
    # Renew this long before the access token says it expires.
    TOKEN_MARGIN_SECONDS = 60
    # A device that checked in within this window counts as online.
    ONLINE_WINDOW = timedelta(minutes=30)

    # The detail route (GET /api/devices/{id}) leaves these out; a single-device
    # refresh keeps them from the stored list record.
    refresh_keep_raw_keys = ('customerName', 'siteId', 'siteName', 'soId', 'soName',
                             'lastLoggedInUser', 'stillLoggedIn', 'deviceClassLabel', 'supportedOsLabel',
                             'discoveredName')

    # Service state ids (N-central SOAP API) → normalised severity.
    NOTIFICATION_STATES = {
        1: ('No Data', 'warning'),
        2: ('Stale', 'warning'),
        3: ('Normal', 'info'),
        4: ('Warning', 'warning'),
        5: ('Failed', 'error'),
        6: ('Misconfigured', 'warning'),
        7: ('Disconnected', 'error'),
    }

    _access_token = None
    _token_expires_at = 0.0

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def _get_auth_headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {self._token()}',
            'Accept': 'application/json',
        }

    def _token(self) -> str:
        if self._access_token and time.monotonic() < self._token_expires_at:
            return self._access_token
        credentials = self.connection.get_credentials() or {}
        jwt = (credentials.get('api_token') or '').strip()
        if not jwt:
            raise AuthenticationError('N-central User-API token (JWT) is not configured')
        self._authenticate(jwt)
        return self._access_token

    def _authenticate(self, jwt):
        """Exchange the User-API token through the guarded session (same
        address policy and timeouts as every other call). Errors name the
        HTTP status only, never the token or the response body."""
        try:
            response = self.session.post(
                f'{self.base_url}{self.AUTH_PATH}', allow_redirects=False,
                headers={'Authorization': f'Bearer {jwt}', 'Accept': 'application/json'},
                timeout=self._timeout())
        except requests.exceptions.Timeout:
            raise ProviderError('N-central sign-in timed out') from None
        except requests.exceptions.RequestException as e:
            raise ProviderError(f'N-central sign-in failed: {type(e).__name__}') from None
        if response.status_code == 429:
            raise ProviderError('N-central is rate limiting sign-in (HTTP 429); try again later')
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        access = ((body.get('tokens') or {}).get('access') or {}) if isinstance(body.get('tokens'), dict) else {}
        token = access.get('token') if isinstance(access, dict) else None
        if response.status_code != 200 or not token:
            raise AuthenticationError(
                f'N-central refused the sign-in (HTTP {response.status_code}). Check the server URL and the '
                'User-API token (Administration → User Management → Users → API Access); a regenerated '
                'token replaces the old one, and the API user\'s password expires after 90 days by default.')
        try:
            lifetime = max(int(access.get('expirySeconds') or 3600), 0)
        except (TypeError, ValueError):
            lifetime = 3600
        self._access_token = token
        self._token_expires_at = time.monotonic() + max(lifetime - self.TOKEN_MARGIN_SECONDS, 0)

    def _make_request(self, method, endpoint, **kwargs):
        """One fresh sign-in when N-central answers 401 with a token this
        instance obtained (tokens are lost when N-central restarts)."""
        had_token = bool(self._access_token)
        try:
            return super()._make_request(method, endpoint, **kwargs)
        except AuthenticationError:
            if not had_token:
                raise
            self._access_token = None
            self._token_expires_at = 0.0
            return super()._make_request(method, endpoint, **kwargs)

    def _get_json(self, endpoint, params=None):
        response = self._make_request('GET', endpoint, params=params)
        try:
            data = response.json()
        except ValueError:
            raise ProviderError(f'N-central returned a response that is not JSON ({endpoint.split("?")[0]})') from None
        if isinstance(data, dict):
            # Known issue: some errors come back inside a 200 response.
            err = data.get('Error Message') or data.get('errorMessage')
            if err:
                raise ProviderError(f'N-central error: {str(err)[:200]}')
        return data

    # ------------------------------------------------------------------
    # Paging
    # ------------------------------------------------------------------

    def _paged(self, endpoint, page_size=None, extra=None):
        """``pageNumber`` from 1 with ``pageSize``; stops on the last page
        (``totalPages``), a short page or an empty page."""
        size = page_size or self.PAGE_SIZE
        page = 1
        while page <= self.MAX_PAGES:
            params = {'pageNumber': page, 'pageSize': size}
            if extra:
                params.update(extra)
            data = self._get_json(endpoint, params)
            if isinstance(data, list):
                items = data
                data = {}
            elif isinstance(data, dict):
                items = data.get('data')
                if not isinstance(items, list):
                    raise ProviderError(f'Unexpected N-central response shape from {endpoint}')
            else:
                raise ProviderError(f'Unexpected N-central response shape from {endpoint}')
            for item in items:
                if isinstance(item, dict):
                    yield item
            total_pages = data.get('totalPages')
            try:
                total_pages = int(total_pages) if total_pages is not None else None
            except (TypeError, ValueError):
                total_pages = None
            if not items or len(items) < size or (total_pages is not None and page >= total_pages):
                return
            page += 1

    # ------------------------------------------------------------------
    # Contract
    # ------------------------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._get_json('/api/devices', {'pageNumber': 1, 'pageSize': 1})
            return True
        except Exception as e:
            logger.error(f'N-central connection test failed: {type(e).__name__}: {e}')
            return False

    def list_devices(self, page_size: int = 100, updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Every device from GET /api/devices. There is no "changed since"
        filter, so each sync reads the full list."""
        devices = []
        try:
            for raw in self._paged('/api/devices', min(max(int(page_size or 100), 1), 1000)):
                try:
                    devices.append(self.normalize_device(raw))
                except Exception as e:
                    logger.error(f'Error normalizing N-central device {raw.get("deviceId")}: {e}')
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list devices: {type(e).__name__}') from None
        logger.info(f'N-central: retrieved {len(devices)} devices')
        return devices

    def get_device(self, device_id: str) -> Dict[str, Any]:
        """GET /api/devices/{id}, plus its asset record for serial, make,
        model and network details (no assets for probes: 404, ignored)."""
        data = self._get_json(f'/api/devices/{device_id}')
        raw = data.get('data') if isinstance(data, dict) and isinstance(data.get('data'), dict) else data
        if not isinstance(raw, dict) or raw.get('deviceId') is None:
            raise ProviderError('N-central returned no device')
        raw = dict(raw)
        try:
            assets = self._get_json(f'/api/devices/{device_id}/assets')
            if isinstance(assets, dict):
                assets = assets.get('data') if isinstance(assets.get('data'), dict) else assets
                raw['_assets'] = assets
        except ProviderError as e:
            logger.info(f'N-central: no asset record for device {device_id} ({type(e).__name__})')
        return self.normalize_device(raw)

    def _org_units(self):
        """Customer and site org unit ids (the active-issues route takes these)."""
        ids = []
        for endpoint, key in (('/api/customers', 'customerId'), ('/api/sites', 'siteId')):
            for row in self._paged(endpoint):
                value = row.get(key) if row.get(key) is not None else row.get('orgUnitId')
                if value is not None and str(value) not in ids:
                    ids.append(str(value))
        return ids

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict[str, Any]]:
        """Active issues of every customer and site. The route lists current
        issues only, so a request for resolved alerts returns none."""
        if status in ('resolved', 'closed'):
            return []
        alerts, seen = [], set()
        try:
            for unit in self._org_units():
                for raw in self._paged(f'/api/org-units/{unit}/active-issues', min(page_size or 100, 1000)):
                    try:
                        alert = self.normalize_alert(raw)
                    except Exception as e:
                        logger.error(f'Error normalizing N-central active issue: {e}')
                        continue
                    if alert['external_id'] in seen:
                        continue
                    if device_id and alert['device_id'] != str(device_id):
                        continue
                    seen.add(alert['external_id'])
                    alerts.append(alert)
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list alerts: {type(e).__name__}') from None
        logger.info(f'N-central: retrieved {len(alerts)} active issues')
        return alerts

    # ------------------------------------------------------------------
    # Normalisation
    # ------------------------------------------------------------------

    @staticmethod
    def _device_type(label: str, is_probe=False) -> str:
        text = (label or '').lower()
        if 'laptop' in text:
            return 'laptop'
        if 'server' in text or is_probe:
            return 'server'
        if 'workstation' in text or 'desktop' in text:
            return 'workstation'
        if any(word in text for word in ('switch', 'router', 'firewall', 'network', 'printer', 'access point',
                                         'ups', 'nas')):
            return 'network'
        if 'mobile' in text or 'phone' in text or 'tablet' in text:
            return 'mobile'
        if 'virtual' in text or 'esx' in text or 'hyper-v' in text:
            return 'virtual'
        return 'unknown'

    @staticmethod
    def _os_type(os_name: str) -> str:
        text = (os_name or '').lower()
        if 'windows' in text:
            return 'windows'
        if 'mac' in text or 'darwin' in text or 'os x' in text:
            return 'macos'
        if any(w in text for w in ('linux', 'ubuntu', 'centos', 'debian', 'red hat', 'rhel', 'suse')):
            return 'linux'
        if 'ios' in text or 'iphone' in text or 'ipad' in text:
            return 'ios'
        if 'android' in text:
            return 'android'
        return 'other'

    def _first(self, value):
        if isinstance(value, list):
            return value[0] if value and isinstance(value[0], dict) else {}
        return value if isinstance(value, dict) else {}

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A device from GET /api/devices (schema ``Device``)::

            {"deviceId": 1299930810, "longName": "WS_01", "discoveredName": "ws01.corp.local",
             "deviceClass": "Workstations - Windows", "deviceClassLabel": "Workstations - Windows",
             "supportedOs": "Microsoft Windows 11 Pro", "supportedOsLabel": "Windows 11 Pro",
             "isProbe": false, "lastLoggedInUser": "CORP\\\\jo", "orgUnitId": 120,
             "soId": 50, "soName": "MSP", "customerId": 101, "customerName": "Acme",
             "siteId": 120, "siteName": "Main office",
             "lastApplianceCheckinTime": "2024-10-15T08:47:50.823Z"}

        The customer is the client; the site (when the device sits under one)
        is its site. ``_assets`` (single-device refresh) adds serial, make,
        model, IP and MAC from GET /api/devices/{id}/assets.
        """
        assets = raw_data.get('_assets') or {}
        system = self._first(assets.get('computersystem'))
        adapter = self._first(assets.get('networkadapter'))
        os_asset = self._first(assets.get('os'))

        device_id = raw_data.get('deviceId')
        label = raw_data.get('deviceClassLabel') or raw_data.get('deviceClass') or ''
        os_name = (raw_data.get('supportedOsLabel') or raw_data.get('supportedOs')
                   or os_asset.get('reportedos') or '')
        last_seen = self._parse_datetime(raw_data.get('lastApplianceCheckinTime'))
        is_online = bool(last_seen and datetime.now(dt_timezone.utc) - last_seen <= self.ONLINE_WINDOW)
        hostname = (raw_data.get('discoveredName') or system.get('netbiosname')
                    or raw_data.get('longName') or '')
        customer_id = raw_data.get('customerId')
        site_id = raw_data.get('siteId')
        ip = adapter.get('ipaddress') or ''
        if isinstance(ip, str) and ',' in ip:
            ip = ip.split(',')[0].strip()

        return {
            'external_id': str(device_id) if device_id is not None else '',
            'device_name': raw_data.get('longName') or hostname,
            'device_type': self._device_type(label, bool(raw_data.get('isProbe'))),
            'manufacturer': system.get('manufacturer') or '',
            'model': system.get('model') or '',
            'serial_number': system.get('serialnumber') or '',
            'os_type': self._os_type(os_name),
            'os_version': os_name,
            'hostname': hostname,
            'ip_address': ip or None,
            'mac_address': adapter.get('macaddress') or '',
            'is_online': is_online,
            'last_seen': last_seen,
            'client_id': str(customer_id) if customer_id is not None else '',
            'client_name': raw_data.get('customerName') or '',
            'site_id': str(site_id) if site_id is not None else '',
            'site_name': raw_data.get('siteName') or '',
            'raw_data': {k: v for k, v in raw_data.items()},
        }

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """An active issue::

            {"orgUnitId": 102, "deviceId": 576589254, "notificationState": 5,
             "serviceId": 1, "serviceName": "Windows UAC Status", "serviceType": "AMP",
             "taskId": 98765, "serviceItemId": 3, "_extra": {"deviceName": "WS-01", ...}}

        One issue per device service task; its ID is the device and task.
        """
        device_id = raw_data.get('deviceId')
        task = raw_data.get('taskId')
        if task is None:
            task = f"{raw_data.get('serviceId')}-{raw_data.get('serviceItemId')}"
        try:
            state = int(raw_data.get('notificationState'))
        except (TypeError, ValueError):
            state = None
        state_name, severity = self.NOTIFICATION_STATES.get(state, ('State %s' % state, 'warning'))
        service = raw_data.get('serviceName') or 'Service'
        extra = raw_data.get('_extra') or {}
        device_name = extra.get('deviceName') if isinstance(extra, dict) else ''
        message = f'{service}: {state_name}' + (f' on {device_name}' if device_name else '')
        return {
            'external_id': f'{device_id}-{task}' if device_id is not None else '',
            'device_id': str(device_id) if device_id is not None else '',
            'alert_type': raw_data.get('serviceType') or 'service',
            'message': message,
            'severity': severity,
            'status': 'active',
            'triggered_at': None,
            'resolved_at': None,
            'raw_data': raw_data,
        }
