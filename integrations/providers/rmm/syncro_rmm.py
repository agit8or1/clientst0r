"""
Syncro RMM provider (63.26): agent-managed assets, RMM alerts and installed
software from a Syncro account, read-only.

API documentation (checked 2026-12-16):
  - OpenAPI reference: https://api-docs.syncromsp.com/ (machine-readable at
    https://api-docs.syncromsp.com/swagger.json, "v1"). Server
    https://{subdomain}.syncromsp.com/api/v1, bearer authentication with the
    user's API token, 180 requests per minute per IP address.
      GET /me                                         test_connection
      GET /customer_assets?page=N                     25 per page
      GET /customer_assets/{id}                       {"asset": {...}}
      GET /customer_assets/{id}/installed_applications?page&per_page (max 100)
      GET /rmm_alerts?status=active|resolved|all&page&created_after
      GET /customers?page=N
  - Data the Syncro agent stores on an asset:
    https://docs.syncrosecure.com/agents-alerts-automations/stored-syncro-agent-data

What the reference documents and what it does not:
  - An asset's documented fields are id, name, customer_id, customer{...},
    asset_type, asset_serial, properties, rmm_store{triggers{...}},
    external_rmm_link, created_at and updated_at (the asset's last sync).
    Online state is read from rmm_store.triggers.agent_offline_triggered.
  - The agent's inventory (OS, manufacturer, model, IP, MAC, last boot,
    last user) sits under properties.kabuto_information, which the OpenAPI
    examples don't spell out; the agent-data page lists the facts by name
    only. Those facts are read when present under the names that page uses
    and stay blank otherwise; they are never taken from another vendor's
    key names. Not verified against a live Syncro tenant.
  - The asset list's paging metadata is not in the example; the client
    stops on meta.total_pages when it is there, else on a short page.
  - An RMM alert has no severity field, so alerts are stored as warnings.

Assets without a Syncro agent (no rmm_store and no agent inventory) are
documentation-only assets that the PSA side owns; they are not devices.

Read-only: nothing here runs scripts, schedules jobs, mutes or deletes
alerts. The API key comes from the connection's encrypted credentials and is
sent only in the Authorization header, never in a URL.
"""
import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from ..rmm_base import BaseRMMProvider, ProviderError
from ..syncro import SYNCRO_API_PREFIX, syncro_api_key

logger = logging.getLogger('integrations')

# A runaway or looping page counter stops here (25 per page -> 50,000 assets).
MAX_PAGES = 2000
SYNCRO_PAGE_SIZE = 25


class SyncroRMMProvider(BaseRMMProvider):
    """Syncro RMM: customer assets with the Syncro agent, RMM alerts and
    installed applications."""

    provider_name = 'Syncro RMM'
    supports_software = True

    FORM_FACTOR_MAP = {
        'laptop': 'laptop', 'notebook': 'laptop', 'portable': 'laptop',
        'desktop': 'workstation', 'workstation': 'workstation', 'tower': 'workstation',
        'server': 'server', 'virtual': 'virtual', 'virtual machine': 'virtual',
    }

    def __init__(self, connection):
        super().__init__(connection)
        # The base URL is the account address (https://acme.syncromsp.com);
        # tolerate one pasted with the API path.
        if self.base_url.lower().endswith(SYNCRO_API_PREFIX):
            self.base_url = self.base_url[:-len(SYNCRO_API_PREFIX)]
        self._assets_by_id = None

    def _get_auth_headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {syncro_api_key(self.credentials)}',
            'Accept': 'application/json',
        }

    # -- HTTP helpers -----------------------------------------------------------

    def _get_json(self, path: str, params: Optional[dict] = None) -> Dict[str, Any]:
        response = self._make_request('GET', f'{SYNCRO_API_PREFIX}{path}', params=params or {})
        try:
            data = response.json()
        except ValueError:
            raise ProviderError(f'Syncro returned a response that is not JSON for {path}') from None
        if not isinstance(data, dict):
            raise ProviderError(f'Syncro returned an unexpected response shape for {path}')
        return data

    def _pages(self, path: str, key: str, params: Optional[dict] = None, page_size: int = SYNCRO_PAGE_SIZE):
        """Yield the items under `key` page by page (Syncro's page/meta paging)."""
        page = 1
        while page <= MAX_PAGES:
            data = self._get_json(path, dict(params or {}, page=page))
            items = data.get(key) or []
            if not isinstance(items, list):
                raise ProviderError(f'Syncro returned an unexpected "{key}" list for {path}')
            for item in items:
                if isinstance(item, dict):
                    yield item
            meta = data.get('meta') if isinstance(data.get('meta'), dict) else {}
            total_pages = meta.get('total_pages')
            if isinstance(total_pages, int):
                if page >= total_pages:
                    return
            elif len(items) < page_size:
                return
            if not items:
                return
            page += 1
        logger.warning(f'Syncro RMM: stopped paging {path} after {MAX_PAGES} pages')

    # -- connection -------------------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._get_json('/me')
            return True
        except Exception as e:
            logger.error(f'Syncro RMM connection test failed: {type(e).__name__}: {e}')
            return False

    # -- customers ---------------------------------------------------------------

    def list_organizations(self) -> List[Dict[str, Any]]:
        """Syncro customers as {external_id, name} for organization mapping."""
        return [{'external_id': str(c.get('id')), 'name': self._customer_name(c), 'raw_data': c}
                for c in self._pages('/customers', 'customers') if c.get('id') is not None]

    @staticmethod
    def _customer_name(customer: Dict[str, Any]) -> str:
        if not isinstance(customer, dict):
            return ''
        return (customer.get('business_then_name') or customer.get('business_name')
                or customer.get('fullname')
                or f"{customer.get('firstname') or ''} {customer.get('lastname') or ''}".strip() or '')

    # -- devices -----------------------------------------------------------------

    @staticmethod
    def _agent_info(raw: Dict[str, Any]) -> Dict[str, Any]:
        """The agent's data: `properties.kabuto_information` where the agent
        writes it, else the RMM store's `general` object. The OpenAPI
        reference (checked 2026-12-20) documents `properties` as the asset's
        custom fields and `rmm_store.general` as an object without listing
        either one's keys, so every key read from here is optional."""
        props = raw.get('properties') if isinstance(raw.get('properties'), dict) else {}
        info = props.get('kabuto_information')
        if isinstance(info, dict) and info:
            return info
        store = raw.get('rmm_store') if isinstance(raw.get('rmm_store'), dict) else {}
        general = store.get('general')
        return {'general': general} if isinstance(general, dict) and general else {}

    @classmethod
    def is_agent_asset(cls, raw: Dict[str, Any]) -> bool:
        """An asset with the Syncro agent: it has an RMM store or agent data."""
        return bool(raw.get('rmm_store')) or bool(cls._agent_info(raw))

    def list_devices(self, page_size: int = SYNCRO_PAGE_SIZE,
                     updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Every agent-managed asset. Syncro's asset list has no updated-since
        filter, so the whole list is read each time."""
        devices = []
        self._assets_by_id = {}
        try:
            for raw in self._pages('/customer_assets', 'assets'):
                if raw.get('id') is None or not self.is_agent_asset(raw):
                    continue
                self._remember_asset(raw)
                try:
                    devices.append(self.normalize_device(raw))
                except Exception as e:
                    logger.error(f"Error normalizing Syncro asset {raw.get('id')}: {type(e).__name__}")
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list Syncro assets: {e}') from None
        logger.info(f'Syncro RMM: retrieved {len(devices)} agent assets')
        return devices

    def get_device(self, device_id: str) -> Dict[str, Any]:
        data = self._get_json(f'/customer_assets/{self._asset_id(device_id)}')
        asset = data.get('asset')
        if not isinstance(asset, dict):
            raise ProviderError(f'Syncro asset {device_id} not found')
        return self.normalize_device(asset)

    @staticmethod
    def _asset_id(device_id) -> int:
        try:
            return int(str(device_id).strip())
        except (TypeError, ValueError):
            raise ProviderError(f'Not a Syncro asset ID: {device_id!r}') from None

    def _remember_asset(self, raw):
        self._assets_by_id[str(raw['id'])] = str(raw.get('customer_id') if raw.get('customer_id') is not None else '')

    def _asset_lookup(self):
        """Asset ID -> customer ID, from this sync's asset list or one paged read."""
        if self._assets_by_id is None:
            self._assets_by_id = {}
            for raw in self._pages('/customer_assets', 'assets'):
                if raw.get('id') is not None and self.is_agent_asset(raw):
                    self._remember_asset(raw)
        return self._assets_by_id

    @staticmethod
    def _dig(info: Dict[str, Any], *paths: str):
        for path in paths:
            cur: Any = info
            for part in path.split('.'):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, '', [], {}):
                return cur
        return None

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        A Syncro asset (GET /customer_assets):

            {"id": 7, "name": "FRONTDESK", "customer_id": 1,
             "customer": {"id": 1, "business_then_name": "Acme Ltd", ...},
             "asset_type": "Syncro Device", "asset_serial": "ABC123",
             "properties": {"kabuto_information": {...agent data...}},
             "rmm_store": {"triggers": {"agent_offline_triggered": "false", ...}},
             "updated_at": "2019-10-20T21:40:27.190-07:00"}

        The customer is Syncro's own customer ID. Syncro has no site level.
        """
        info = self._agent_info(raw_data)
        name = raw_data.get('name') or self._dig(info, 'device_name', 'general.name', 'name') or ''
        os_name = str(self._dig(info, 'os.name', 'os_name', 'general.os_name') or '')
        os_build = str(self._dig(info, 'os.build', 'build', 'windows_release_version') or '')
        form_factor = str(self._dig(info, 'general.form_factor', 'form_factor') or '').lower()
        mac = str(self._dig(info, 'mac_address', 'general.mac_address', 'primary_adapter.physical_address') or '')
        mac = mac.replace('-', ':')

        triggers = ((raw_data.get('rmm_store') or {}).get('triggers') or {}) \
            if isinstance(raw_data.get('rmm_store'), dict) else {}
        offline = str(triggers.get('agent_offline_triggered', '')).strip().lower() == 'true'
        is_online = bool(triggers) and not offline

        customer = raw_data.get('customer') if isinstance(raw_data.get('customer'), dict) else {}
        customer_id = raw_data.get('customer_id')
        if customer_id is None:
            customer_id = customer.get('id')

        return {
            'external_id': str(raw_data.get('id') if raw_data.get('id') is not None else ''),
            'device_name': name,
            'device_type': self._device_type(form_factor, os_name),
            'manufacturer': str(self._dig(info, 'general.manufacturer', 'computer_manufacturer',
                                          'manufacturer') or ''),
            'model': str(self._dig(info, 'general.model', 'model', 'model_system') or ''),
            'serial_number': str(raw_data.get('asset_serial')
                                 or self._dig(info, 'general.serial_number', 'serial_number') or ''),
            'os_type': self._map_os_type(os_name),
            'os_version': f'{os_name} {os_build}'.strip() if os_build and os_build not in os_name else os_name,
            'hostname': str(self._dig(info, 'device_name', 'general.name') or name),
            'ip_address': self._dig(info, 'ip', 'general.ip', 'primary_adapter.ipv4') or None,
            'mac_address': mac,
            'is_online': is_online,
            'last_seen': self._parse_datetime(raw_data.get('updated_at')),
            'client_id': str(customer_id) if customer_id is not None else '',
            'client_name': self._customer_name(customer),
            'site_id': '',
            'site_name': '',
            'raw_data': raw_data,
        }

    def _device_type(self, form_factor: str, os_name: str) -> str:
        if 'server' in os_name.lower():
            return 'server'
        for word, kind in self.FORM_FACTOR_MAP.items():
            if word in form_factor:
                return kind
        return 'workstation' if os_name else 'unknown'

    # -- alerts ------------------------------------------------------------------

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=SYNCRO_PAGE_SIZE):
        """
        GET /rmm_alerts. Open alerts are read in full each time (so an old
        alert that is still open stays current); resolved alerts are read
        back to `updated_since` (30 days on a first sync). An alert is tied
        to a device only when its asset_id is an agent asset of this account
        and both carry the same customer_id.
        """
        if status == 'active':
            queries = [{'status': 'active'}]
        else:
            since = updated_since or (datetime.now(dt_timezone.utc) - timedelta(days=30))
            resolved = {'status': 'resolved', 'created_after': since.isoformat()}
            queries = [resolved] if status == 'resolved' else [{'status': 'active'}, resolved]
        alerts, seen = [], set()
        try:
            assets = self._asset_lookup()
            for params in queries:
                for raw in self._pages('/rmm_alerts', 'rmm_alerts', params):
                    key = str(raw.get('id'))
                    if raw.get('id') is None or key in seen:
                        continue
                    seen.add(key)
                    alert = self.normalize_alert(raw)
                    asset_id = str(raw.get('asset_id') if raw.get('asset_id') is not None else '')
                    alert_customer = str(raw.get('customer_id') if raw.get('customer_id') is not None else '')
                    asset_customer = assets.get(asset_id) if asset_id else None
                    if asset_customer is not None and (not alert_customer or not asset_customer
                                                       or alert_customer == asset_customer):
                        alert['device_id'] = asset_id
                    if device_id and alert['device_id'] != str(device_id):
                        continue
                    alerts.append(alert)
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list Syncro RMM alerts: {e}') from None
        logger.info(f'Syncro RMM: retrieved {len(alerts)} alerts')
        return alerts

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A Syncro RMM alert: id, asset_id, customer_id, computer_name,
        description, formatted_output, status, resolved, created_at,
        updated_at, properties. No severity field: stored as a warning."""
        resolved = bool(raw_data.get('resolved'))
        props = raw_data.get('properties') if isinstance(raw_data.get('properties'), dict) else {}
        alert_type = props.get('trigger') if isinstance(props.get('trigger'), str) else ''
        return {
            'external_id': str(raw_data.get('id') if raw_data.get('id') is not None else ''),
            'device_id': '',
            'alert_type': (alert_type or 'rmm_alert')[:100],
            'message': raw_data.get('description') or raw_data.get('formatted_output') or '',
            'severity': 'warning',
            'status': 'resolved' if resolved else 'active',
            'triggered_at': self._parse_datetime(raw_data.get('created_at')),
            'resolved_at': self._parse_datetime(raw_data.get('updated_at')) if resolved else None,
            'raw_data': raw_data,
        }

    # -- software ----------------------------------------------------------------

    def list_software(self, device_id: str) -> List[Dict[str, Any]]:
        try:
            items = list(self._pages(f'/customer_assets/{self._asset_id(device_id)}/installed_applications',
                                     'installed_applications', {'per_page': 100}, page_size=100))
        except ProviderError:
            raise
        except Exception as e:
            # Raise so the sync keeps this device's stored software instead
            # of reading the failure as "nothing installed".
            raise ProviderError(f'Failed to list Syncro software: {e}') from None
        return [self.normalize_software(i) for i in items if i.get('name')]

    def normalize_software(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'external_id': '',
            'name': raw_data.get('name') or '',
            'version': raw_data.get('version') or '',
            'vendor': raw_data.get('vendor') or '',
            'install_date': self._parse_datetime(raw_data.get('installed_at')),
            'raw_data': raw_data,
        }

    @staticmethod
    def _map_os_type(os_name: str) -> str:
        low = (os_name or '').lower()
        if 'windows' in low:
            return 'windows'
        if 'mac' in low or 'darwin' in low:
            return 'macos'
        if 'linux' in low or 'ubuntu' in low or 'debian' in low or 'centos' in low:
            return 'linux'
        return 'other' if low else ''
