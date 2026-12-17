"""
Pulseway provider (63.31): devices, device notifications (alerts) and
installed software from the Pulseway REST API v3, read-only.

API documentation (checked 2026-12-16): https://api.pulseway.com/
  - Base URL https://api.pulseway.com/v3/; a self-hosted Pulseway Enterprise
    Server uses https://<server>/api/v3/.
  - Basic authentication: the API token ID and token secret
    (TOKEN_ID:TOKEN_SECRET, Base64), HTTPS only.
  - Rate limits: about 3600 requests per hour per token and endpoint, plus
    100 failed requests per minute per IP; a 429 carries Retry-After.
  - Paging: OData $top / $skip ($count=true adds Meta.TotalCount).
      GET /devices                        Identifier, Name, GroupId/Name,
                                          IsOnline, SiteId/Name,
                                          OrganizationId/Name
      GET /devices/{id}                   device details
      GET /devices/{id}/notifications     Id, Message, DateTime, Priority
      GET /notifications                  account-wide, no device field
      GET /assets?include=...             $top max 100: Description, Type,
                                          LastSeenOnline, ExternalUrl,
                                          AssetInfo (System / BIOS /
                                          Operating System), IpAddresses,
                                          LocalIpAddresses, Disks
      GET /assets/{id}?include=InstalledSoftware
      GET /organizations                  Id, Name, Type

A device is the /devices row (online state, organization and site) merged
with its /assets row (hardware, OS, addresses, last seen). Notifications
name no device on the account-wide list, so they are read per device; the
account-wide list is read first and the per-device reads stop once every
open notification is attributed (and are skipped when there are none).
Pulseway notifications have no resolved state: one that exists is active.

Read-only: nothing here runs scripts, tasks or workflows, moves devices or
deletes notifications. The token ID and secret come from the connection's
encrypted credentials and travel only in the Authorization header.
"""
import base64
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from ..rmm_base import BaseRMMProvider, AuthenticationError, ProviderError, RateLimitError

logger = logging.getLogger('integrations')

PULSEWAY_CLOUD_HOST = 'api.pulseway.com'
PAGE_SIZE = 100            # /assets and /organizations cap $top at 100
MAX_PAGES = 1000           # 100,000 devices
# Per-device notification reads in one sync (each is a request against the
# hourly per-endpoint limit).
MAX_NOTIFICATION_DEVICE_READS = 1000
ASSET_SECTIONS = 'AssetInfo,IpAddresses,LocalIpAddresses,Disks'


class PulsewayProvider(BaseRMMProvider):
    """Pulseway RMM: devices, notifications and installed software."""

    provider_name = 'Pulseway'
    supports_software = True

    PRIORITY_MAP = {'low': 'info', 'normal': 'warning', 'elevated': 'error', 'critical': 'critical'}

    def __init__(self, connection):
        super().__init__(connection)
        self.base_url = self.api_base(self.base_url)
        self._device_ids = None

    @staticmethod
    def api_base(url: str) -> str:
        """The v3 API root for an entered address: the cloud host gets /v3,
        an Enterprise Server's bare address gets /api/v3."""
        url = (url or '').rstrip('/')
        if url.lower().endswith('/v3'):
            return url
        try:
            parts = urlsplit(url)
            host, path = (parts.hostname or '').lower(), parts.path
        except ValueError:
            return url
        if host == PULSEWAY_CLOUD_HOST and not path:
            return f'{url}/v3'
        if not path:
            return f'{url}/api/v3'
        return url

    def _get_auth_headers(self) -> Dict[str, str]:
        token_id = (self.credentials or {}).get('token_id', '')
        token_secret = (self.credentials or {}).get('token_secret', '')
        if not token_id or not token_secret:
            raise AuthenticationError('Pulseway token ID and token secret are not configured')
        pair = base64.b64encode(f'{token_id}:{token_secret}'.encode('utf-8')).decode('ascii')
        return {'Authorization': f'Basic {pair}', 'Accept': 'application/json'}

    # -- HTTP helpers -----------------------------------------------------------

    def _get_json(self, endpoint: str, params: Optional[dict] = None) -> Dict[str, Any]:
        response = self._make_request('GET', endpoint, params=params or {})
        try:
            data = response.json()
        except ValueError:
            raise ProviderError(f'Pulseway returned a response that is not JSON for {endpoint}') from None
        if not isinstance(data, dict):
            raise ProviderError(f'Pulseway returned an unexpected response shape for {endpoint}')
        return data

    def _pages(self, endpoint: str, params: Optional[dict] = None, top: int = PAGE_SIZE):
        """Yield the Data items of an OData list ($top / $skip)."""
        skip = 0
        for _ in range(MAX_PAGES):
            data = self._get_json(endpoint, dict(params or {}, **{'$top': top, '$skip': skip}))
            items = data.get('Data')
            if items is None:
                items = []
            if not isinstance(items, list):
                raise ProviderError(f'Pulseway returned an unexpected Data list for {endpoint}')
            for item in items:
                if isinstance(item, dict):
                    yield item
            if len(items) < top:
                return
            skip += top
        logger.warning(f'Pulseway: stopped paging {endpoint} after {MAX_PAGES} pages')

    # -- connection -------------------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._get_json('devices', {'$top': 1, '$skip': 0})
            return True
        except Exception as e:
            logger.error(f'Pulseway connection test failed: {type(e).__name__}: {e}')
            return False

    def list_organizations(self) -> List[Dict[str, Any]]:
        """Pulseway organizations as {external_id, name} for organization mapping."""
        return [{'external_id': str(o['Id']), 'name': o.get('Name') or '', 'raw_data': o}
                for o in self._pages('organizations') if o.get('Id') is not None]

    # -- devices -----------------------------------------------------------------

    def list_devices(self, page_size: int = PAGE_SIZE,
                     updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Every device, read in full (the API has no updated-since filter).
        A failure on either list fails the read, so a sync never overwrites
        a device's hardware facts with blanks."""
        try:
            rows = {}
            order = []
            for row in self._pages('devices'):
                ident = str(row.get('Identifier') or '').strip()
                if ident and ident not in rows:
                    rows[ident] = dict(row)
                    order.append(ident)
            for asset in self._pages('assets', {'include': ASSET_SECTIONS}):
                ident = str(asset.get('Identifier') or '').strip()
                if not ident:
                    continue
                if ident not in rows:
                    rows[ident] = {'Identifier': ident, 'Name': asset.get('Name')}
                    order.append(ident)
                rows[ident]['Asset'] = asset
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list Pulseway devices: {e}') from None
        devices = []
        for ident in order:
            try:
                devices.append(self.normalize_device(rows[ident]))
            except Exception as e:
                logger.error(f'Error normalizing Pulseway device {ident}: {type(e).__name__}')
        self._device_ids = list(order)
        logger.info(f'Pulseway: retrieved {len(devices)} devices')
        return devices

    def get_device(self, device_id: str) -> Dict[str, Any]:
        ident = self._ident(device_id)
        row = self._get_json(f'devices/{ident}').get('Data')
        if not isinstance(row, dict):
            raise ProviderError(f'Pulseway device {device_id} not found')
        row = dict(row)
        asset = self._get_json(f'assets/{ident}', {'include': ASSET_SECTIONS}).get('Data')
        if isinstance(asset, list):
            asset = asset[0] if asset else None
        if isinstance(asset, dict):
            row['Asset'] = asset
        return self.normalize_device(row)

    @staticmethod
    def _ident(device_id) -> str:
        """A device identifier is a GUID: letters, digits and dashes only."""
        ident = str(device_id or '').strip()
        if not ident or not all(ch.isalnum() or ch == '-' for ch in ident):
            raise ProviderError(f'Not a Pulseway device identifier: {device_id!r}')
        return ident

    @staticmethod
    def _asset_info(asset: Dict[str, Any], category: str) -> Dict[str, Any]:
        for entry in asset.get('AssetInfo') or []:
            if isinstance(entry, dict) and str(entry.get('CategoryName') or '').lower() == category.lower():
                data = entry.get('CategoryData')
                return data if isinstance(data, dict) else {}
        return {}

    @staticmethod
    def _addresses(asset: Dict[str, Any], row: Dict[str, Any]):
        """(first IPv4, first MAC) from LocalIpAddresses, else IpAddresses."""
        for adapter in (asset.get('LocalIpAddresses') or row.get('LocalIpAddresses') or []):
            if isinstance(adapter, dict) and adapter.get('IpV4'):
                return adapter.get('IpV4'), adapter.get('PhysicalAddress') or ''
        for adapter in asset.get('IpAddresses') or []:
            if not isinstance(adapter, dict):
                continue
            for ip in adapter.get('IPs') or []:
                if isinstance(ip, dict) and ip.get('IP') and not ip.get('V6'):
                    return ip['IP'], adapter.get('MAC') or ''
        return None, ''

    @staticmethod
    def _format_mac(mac: str) -> str:
        mac = (mac or '').replace('-', '').replace(':', '').strip()
        if len(mac) == 12 and all(c in '0123456789abcdefABCDEF' for c in mac):
            return ':'.join(mac[i:i + 2] for i in range(0, 12, 2)).upper()
        return ''

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        A /devices row with its /assets row under "Asset":

            {"Identifier": "1111…", "Name": "FRONTDESK", "IsOnline": true,
             "GroupId": 1, "GroupName": "Workstations",
             "OrganizationId": 102, "OrganizationName": "Acme Ltd",
             "SiteId": 7, "SiteName": "Main office",
             "Asset": {"Description": "Windows 11 Pro", "Type": "windows",
                       "LastSeenOnline": "2026-12-01T10:00:00Z",
                       "ExternalUrl": "https://…/app/main/systems/1111…/details",
                       "AssetInfo": [{"CategoryName": "System", "CategoryData": {...}}, …],
                       "LocalIpAddresses": [{"IpV4": "192.168.1.10", "PhysicalAddress": "0A00…"}]}}

        The customer is Pulseway's OrganizationId; the site is SiteId.
        """
        asset = raw_data.get('Asset') if isinstance(raw_data.get('Asset'), dict) else {}
        system = self._asset_info(asset, 'System')
        bios = self._asset_info(asset, 'BIOS')
        os_info = self._asset_info(asset, 'Operating System')
        description = str(asset.get('Description') or raw_data.get('Description') or os_info.get('Name') or '')
        kind = str(asset.get('Type') or raw_data.get('ComputerType') or '')
        ip, mac = self._addresses(asset, raw_data)
        os_version = description
        if os_info.get('Version') and str(os_info['Version']) not in description:
            os_version = f"{description} {os_info['Version']}".strip()
        org_id = raw_data.get('OrganizationId', asset.get('OrganizationId'))
        site_id = raw_data.get('SiteId', asset.get('SiteId'))
        name = raw_data.get('Name') or asset.get('Name') or ''
        return {
            'external_id': str(raw_data.get('Identifier') or ''),
            'device_name': name,
            'device_type': self._device_type(kind, description, system),
            'manufacturer': system.get('Manufacturer') or '',
            'model': system.get('Model') or '',
            'serial_number': bios.get('Serial Number') or '',
            'os_type': self._map_os_type(f'{kind} {description}'),
            'os_version': os_version,
            'hostname': system.get('DNS Host Name') or name,
            'ip_address': ip,
            'mac_address': self._format_mac(mac),
            'is_online': bool(raw_data.get('IsOnline', False)),
            'last_seen': self._parse_datetime(asset.get('LastSeenOnline')),
            'client_id': str(org_id) if org_id is not None else '',
            'client_name': raw_data.get('OrganizationName') or '',
            'site_id': str(site_id) if site_id is not None else '',
            'site_name': raw_data.get('SiteName') or '',
            'raw_data': raw_data,
        }

    @staticmethod
    def _device_type(kind: str, description: str, system: Dict[str, Any]) -> str:
        text = f'{kind} {description}'.lower()
        if 'server' in text:
            return 'server'
        if any(w in text for w in ('ios', 'android', 'iphone', 'ipad')):
            return 'mobile'
        model = f"{system.get('Manufacturer') or ''} {system.get('Model') or ''}".lower()
        if any(w in model for w in ('vmware', 'virtual', 'hyper-v', 'kvm', 'qemu')):
            return 'virtual'
        if any(w in text for w in ('windows', 'mac', 'linux')):
            return 'workstation'
        return 'unknown'

    @staticmethod
    def _map_os_type(text: str) -> str:
        low = (text or '').lower()
        if 'windows' in low:
            return 'windows'
        if 'mac' in low or 'darwin' in low:
            return 'macos'
        if 'ios' in low.split() or 'iphone' in low or 'ipad' in low:
            return 'ios'
        if 'android' in low:
            return 'android'
        if 'linux' in low or 'ubuntu' in low or 'debian' in low:
            return 'linux'
        return 'other' if low.strip() else ''

    # -- alerts ------------------------------------------------------------------

    def _known_device_ids(self) -> List[str]:
        if self._device_ids is None:
            self._device_ids = [str(r.get('Identifier')) for r in self._pages('devices') if r.get('Identifier')]
        return self._device_ids

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=PAGE_SIZE):
        """Device notifications (all active: Pulseway has no resolved state)."""
        if status == 'resolved':
            return []
        alerts = []
        try:
            if device_id:
                targets = [self._ident(device_id)]
                pending = None
            else:
                pending = {str(n.get('Id')) for n in self._pages('notifications') if n.get('Id') is not None}
                if not pending:
                    return []
                targets = self._known_device_ids()
            reads = 0
            for ident in targets:
                if pending is not None and not pending:
                    break
                if reads >= MAX_NOTIFICATION_DEVICE_READS:
                    logger.warning(f'Pulseway: read notifications for {reads} devices this sync; '
                                   f'{len(pending or ())} notifications left unattributed until the next sync')
                    break
                reads += 1
                for raw in self._pages(f'devices/{self._ident(ident)}/notifications'):
                    alert = self.normalize_alert(raw)
                    alert['device_id'] = ident
                    alerts.append(alert)
                    if pending is not None:
                        pending.discard(alert['external_id'])
        except (ProviderError, RateLimitError):
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list Pulseway notifications: {e}') from None
        logger.info(f'Pulseway: retrieved {len(alerts)} device notifications')
        return alerts

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A notification: Id, Message, DateTime (ISO or epoch seconds), Priority
        (low / normal / elevated / critical)."""
        priority = str(raw_data.get('Priority') or '').lower()
        return {
            'external_id': str(raw_data.get('Id') if raw_data.get('Id') is not None else ''),
            'device_id': '',
            'alert_type': f'notification_{priority}' if priority else 'notification',
            'message': raw_data.get('Message') or '',
            'severity': self.PRIORITY_MAP.get(priority, 'warning'),
            'status': 'active',
            'triggered_at': self._parse_datetime(raw_data.get('DateTime')),
            'resolved_at': None,
            'raw_data': raw_data,
        }

    # -- software ----------------------------------------------------------------

    def list_software(self, device_id: str) -> List[Dict[str, Any]]:
        try:
            data = self._get_json(f'assets/{self._ident(device_id)}', {'include': 'InstalledSoftware'}).get('Data')
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list Pulseway software: {e}') from None
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict):
            raise ProviderError('Pulseway returned an unexpected asset record')
        items = data.get('InstalledSoftware') or []
        return [self.normalize_software(i) for i in items if isinstance(i, dict) and i.get('Name')]

    def normalize_software(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'external_id': '',
            'name': raw_data.get('Name') or '',
            'version': raw_data.get('Version') or '',
            'vendor': raw_data.get('Publisher') or '',
            'install_date': None,
            'raw_data': raw_data,
        }

    # -- console links -----------------------------------------------------------
    # The asset record carries the device's console address (ExternalUrl).
    # It is shown only on the connection's console host: the web console
    # address when set, or the Enterprise Server's own host.
    console_link_mode = 'static'

    @classmethod
    def console_hosts(cls, connection):
        from .console import host_of
        hosts = set()
        console = host_of(getattr(connection, 'console_base_url', '') or '')
        if console:
            hosts.add(console)
        api_host = host_of(connection.base_url or '')
        if api_host and api_host != PULSEWAY_CLOUD_HOST:
            hosts.add(api_host)
        return hosts

    @classmethod
    def device_console_url(cls, connection, device):
        asset = (device.raw_data or {}).get('Asset') or {}
        return asset.get('ExternalUrl') or '' if isinstance(asset, dict) else ''
