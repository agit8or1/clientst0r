"""
Kaseya VSA 10 RMM provider (read-only).

API documentation (checked 2026-12-16):
  * VSA 10 API guide (authentication, rate limits, error codes, tokens):
    https://help.vsa10.kaseya.com/help/Content/2-Administration/configuration/api.htm
  * VSA 10 REST API reference (endpoints, OData paging, response fields):
    https://api.vsax.net  (the same reference is served by every tenant at
    https://<tenant>.vsax.net/api)

Authentication: a Third-Party Token (Configuration > API Access > Third-Party
Tokens) gives a token ID and a token secret. Every request carries
`Authorization: Basic base64(TOKEN_ID:TOKEN_SECRET)` over HTTPS. VSA 10 has no
OAuth flow for customers (Trusted Applications are reserved for Kaseya
products and approved vendors), and none of VSA 9's session-token routes
(/auth) exist in VSA 10.

Routes used (all GET, all under https://<tenant>.vsax.net/api/v3):
  /devices                  device list: Identifier, Name, GroupId/GroupName,
                            IsOnline, OrganizationId/Name, SiteId/Name.
                            OData $top/$skip/$count; Meta.TotalCount.
  /assets                   asset list ($top at most 100): Type, Description,
                            LastSeenOnline, ExternalUrl, AssetInfo (System,
                            BIOS, Operating System), IpAddresses,
                            LocalIpAddresses, InstalledSoftware.
  /devices/{id}             one device (refresh), /assets/{id} its asset record.
  /devices/{id}/notifications  a device's notifications (Id, Message,
                            DateTime, Priority). The partner-wide
                            /notifications list does not name the device, so
                            alerts are read per device (bounded per sync).

Rate limit: 3,600 requests per hour for these routes. The session retries
429/5xx with backoff (BaseProvider); alerts stop after ALERT_DEVICE_LIMIT
devices per sync. Nothing here writes to VSA: no publish, move, notify,
workflow, task or script route is called.
"""
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..rmm_base import AuthenticationError, BaseRMMProvider, ProviderError

logger = logging.getLogger('integrations')

API = '/api/v3'


def _mac(value) -> str:
    """VSA returns MACs as bare hex ('0A0027000010'): show them as 00:11:..."""
    text = re.sub(r'[^0-9A-Fa-f]', '', str(value or ''))
    if len(text) != 12:
        return str(value or '')[:17]
    return ':'.join(text[i:i + 2] for i in range(0, 12, 2)).upper()


class KaseyaVSAProvider(BaseRMMProvider):
    """Kaseya VSA 10: devices, notifications (alerts) and installed software."""

    provider_name = 'Kaseya VSA 10'
    supports_software = True
    supports_alerts = True

    DEVICE_PAGE = 500
    ASSET_PAGE = 100          # documented maximum for /assets
    ALERT_PAGE = 500
    # Notifications are per device; this many devices per sync at most keeps
    # one sync well inside the 3,600 requests/hour budget.
    ALERT_DEVICE_LIMIT = 1000
    MAX_PAGES = 10000
    # The asset sections Clientst0r reads. InstalledSoftware is kept for the
    # software sync of the same run and never stored in raw_data.
    ASSET_SECTIONS = 'AssetInfo,IpAddresses,LocalIpAddresses,InstalledSoftware'
    # Large sections that are not stored with the device.
    DROP_FROM_RAW = ('InstalledSoftware', 'AvailableUpdates', 'InstalledUpdates')

    PRIORITY_MAP = {
        'critical': 'critical',
        'elevated': 'error',
        'high': 'error',
        'normal': 'warning',
        'medium': 'warning',
        'low': 'info',
    }

    def __init__(self, connection):
        super().__init__(connection)
        # The tenant address may be entered with the API path: keep the host.
        self.base_url = re.sub(r'/api(?:/v3)?/?$', '', self.base_url, flags=re.I)
        self._software = {}
        self._device_ids = None

    # -- authentication -------------------------------------------------

    def _get_auth_headers(self) -> Dict[str, str]:
        import base64
        credentials = self.connection.get_credentials() or {}
        token_id = (credentials.get('token_id') or '').strip()
        token_secret = credentials.get('token_secret') or ''
        if not token_id or not token_secret:
            raise AuthenticationError('Kaseya VSA 10 token ID and token secret are not configured')
        pair = base64.b64encode(f'{token_id}:{token_secret}'.encode('utf-8')).decode('ascii')
        return {
            'Authorization': f'Basic {pair}',
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        }

    # -- HTTP helpers ---------------------------------------------------

    def _json(self, endpoint, params=None):
        response = self._make_request('GET', endpoint, params=params, allow_redirects=False)
        try:
            return response.json()
        except ValueError:
            raise ProviderError(f'Kaseya VSA 10 returned a response that is not JSON for {endpoint}') from None

    def _paged(self, endpoint, top, extra=None):
        """OData paging: $top/$skip, with $count=true so Meta.TotalCount says
        when to stop. A payload without a Data list is an error, never an
        empty page (an empty page would read as "no devices")."""
        skip = 0
        for _ in range(self.MAX_PAGES):
            params = {'$top': top, '$skip': skip, '$count': 'true'}
            params.update(extra or {})
            body = self._json(endpoint, params)
            items = body.get('Data') if isinstance(body, dict) else None
            if not isinstance(items, list):
                raise ProviderError(f'Kaseya VSA 10 returned an unexpected payload for {endpoint}')
            yield from (item for item in items if isinstance(item, dict))
            meta = body.get('Meta') if isinstance(body.get('Meta'), dict) else {}
            total = meta.get('TotalCount')
            skip += len(items)
            if not items:
                return
            if isinstance(total, int):
                if skip >= total:
                    return
            elif len(items) < top:
                return
        logger.warning(f'Kaseya VSA 10: stopped paging {endpoint} after {self.MAX_PAGES} pages')

    # -- connection test --------------------------------------------------

    def test_connection(self) -> bool:
        try:
            body = self._json(f'{API}/devices', {'$top': 1})
            return isinstance(body, dict) and isinstance(body.get('Data'), list)
        except Exception as e:
            logger.error(f'Kaseya VSA 10 connection test failed: {e}')
            return False

    # -- devices ----------------------------------------------------------

    def list_devices(self, page_size: int = 500, updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Every device (/devices) joined with its asset record (/assets).
        VSA 10 has no "changed since" filter on either list, so every sync
        reads both in full."""
        try:
            assets = {}
            for asset in self._paged(f'{API}/assets', self.ASSET_PAGE, {'include': self.ASSET_SECTIONS}):
                ident = str(asset.get('Identifier') or '')
                if ident:
                    assets[ident] = asset
            devices = []
            self._software = {}
            for row in self._paged(f'{API}/devices', min(max(int(page_size or 0), 1), self.DEVICE_PAGE)):
                ident = str(row.get('Identifier') or '')
                if ident and ident not in assets:
                    # No asset record (e.g. a device without inventory): VSA
                    # reports no installed software for it.
                    self._software[ident] = []
                try:
                    devices.append(self.normalize_device(self._merge(row, assets.get(ident))))
                except Exception as e:
                    logger.error(f'Error normalizing Kaseya VSA 10 device {ident}: {e}')
            self._device_ids = [d['external_id'] for d in devices if d.get('external_id')]
            logger.info(f'Kaseya VSA 10: retrieved {len(devices)} devices')
            return devices
        except ProviderError:
            raise
        except Exception as e:
            logger.error(f'Error listing Kaseya VSA 10 devices: {e}')
            raise ProviderError(f'Failed to list devices: {e}')

    def _merge(self, device: Dict[str, Any], asset: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """One record per device: the device row, then the asset's fields.
        Installed software is set aside for list_software()."""
        merged = dict(asset or {})
        merged.update(device or {})
        ident = str(merged.get('Identifier') or '')
        software = merged.get('InstalledSoftware')
        if ident and isinstance(software, list):
            self._software[ident] = software
        for key in self.DROP_FROM_RAW:
            merged.pop(key, None)
        return merged

    def get_device(self, device_id: str) -> Dict[str, Any]:
        try:
            device = self._json(f'{API}/devices/{device_id}')
            asset = self._json(f'{API}/assets/{device_id}', {'include': self.ASSET_SECTIONS})
            device = device.get('Data') if isinstance(device, dict) else None
            asset = asset.get('Data') if isinstance(asset, dict) else None
            if not isinstance(device, dict):
                raise ProviderError('unexpected payload')
            return self.normalize_device(self._merge(device, asset if isinstance(asset, dict) else None))
        except Exception as e:
            logger.error(f'Error getting Kaseya VSA 10 device {device_id}: {e}')
            raise ProviderError(f'Failed to get device: {e}')

    # -- alerts (notifications) -------------------------------------------

    def _alert_device_ids(self):
        if self._device_ids is not None:
            return list(self._device_ids)
        from integrations.models import RMMDevice
        return list(RMMDevice.objects.filter(connection=self.connection)
                    .order_by('external_id').values_list('external_id', flat=True))

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict[str, Any]]:
        """Notifications per device (/devices/{id}/notifications): the
        partner-wide list carries no device, so an alert from it could not be
        tied to a device. VSA lists open notifications only; `status` and
        `updated_since` have no VSA filter and are not applied."""
        ids = [device_id] if device_id else self._alert_device_ids()
        if len(ids) > self.ALERT_DEVICE_LIMIT:
            logger.warning(f'Kaseya VSA 10: reading notifications for the first {self.ALERT_DEVICE_LIMIT} '
                           f'of {len(ids)} devices (hourly API budget)')
            ids = ids[:self.ALERT_DEVICE_LIMIT]
        alerts = []
        try:
            for ident in ids:
                for row in self._paged(f'{API}/devices/{ident}/notifications', self.ALERT_PAGE):
                    try:
                        alerts.append(self.normalize_alert(dict(row, _device_id=ident)))
                    except Exception as e:
                        logger.error(f'Error normalizing Kaseya VSA 10 notification {row.get("Id")}: {e}')
        except ProviderError as e:
            logger.error(f'Error listing Kaseya VSA 10 notifications: {e}')
            raise
        except Exception as e:
            logger.error(f'Error listing Kaseya VSA 10 notifications: {e}')
            raise ProviderError(f'Failed to list alerts: {e}')
        logger.info(f'Kaseya VSA 10: retrieved {len(alerts)} notifications')
        return alerts

    # -- software -----------------------------------------------------------

    def list_software(self, device_id: str) -> List[Dict[str, Any]]:
        """From the asset list this sync already read; otherwise one
        /assets/{id}?include=InstalledSoftware call. A failed read raises so
        the stored list is kept."""
        rows = self._software.get(str(device_id))
        if rows is None:
            try:
                body = self._json(f'{API}/assets/{device_id}', {'include': 'InstalledSoftware'})
                data = body.get('Data') if isinstance(body, dict) else None
                rows = data.get('InstalledSoftware') if isinstance(data, dict) else None
                if not isinstance(rows, list):
                    raise ProviderError('unexpected payload')
            except Exception as e:
                logger.error(f'Error listing Kaseya VSA 10 software for {device_id}: {e}')
                raise ProviderError(f'Failed to list software: {e}')
        return [self.normalize_software(r) for r in rows if isinstance(r, dict) and r.get('Name')]

    # -- normalisation ------------------------------------------------------

    @staticmethod
    def _asset_category(raw, name):
        for block in raw.get('AssetInfo') or []:
            if isinstance(block, dict) and str(block.get('CategoryName') or '').lower() == name.lower():
                data = block.get('CategoryData')
                return data if isinstance(data, dict) else {}
        return {}

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        A merged /devices + /assets record (VSA 10 API reference):

            {"Identifier": "1111…", "Name": "Computer1", "GroupId": 123, "GroupName": "Group1",
             "IsOnline": true, "OrganizationId": 6978, "OrganizationName": "Acme",
             "SiteId": 6990, "SiteName": "Main", "Type": "windows",
             "Description": "Windows 10 Enterprise", "LastSeenOnline": "2017-08-11T15:10:06Z",
             "ExternalUrl": "https://<tenant>.vsax.net/app/main/systems/1111…/details",
             "AssetInfo": [{"CategoryName": "System", "CategoryData": {"Manufacturer": "…", "Model": "…",
                            "DNS Host Name": "…"}},
                           {"CategoryName": "BIOS", "CategoryData": {"Serial Number": "…"}},
                           {"CategoryName": "Operating System", "CategoryData": {"Name": "…", "Version": "…"}}],
             "IpAddresses": [{"Name": "Ethernet0", "MAC": "001122334455",
                              "IPs": [{"IP": "192.168.0.1", "V6": false}]}],
             "LocalIpAddresses": [{"PhysicalAddress": "0A0027000010", "IpV4": "192.168.1.1"}],
             "PublicIpAddress": "1.2.3.4"}

        Organization is the customer and Site its site, by ID.
        """
        system = self._asset_category(raw_data, 'System')
        bios = self._asset_category(raw_data, 'BIOS')
        os_block = self._asset_category(raw_data, 'Operating System')

        os_name = os_block.get('Name') or raw_data.get('Description') or ''
        os_version = f"{os_name} {os_block['Version']}".strip() if os_block.get('Version') else os_name
        vsa_type = str(raw_data.get('Type') or raw_data.get('ComputerType') or '').lower()

        ip_address, mac = None, ''
        for nic in raw_data.get('LocalIpAddresses') or []:
            if isinstance(nic, dict) and nic.get('IpV4'):
                ip_address, mac = nic.get('IpV4'), _mac(nic.get('PhysicalAddress'))
                break
        if not ip_address:
            for nic in raw_data.get('IpAddresses') or []:
                if not isinstance(nic, dict):
                    continue
                v4 = [i.get('IP') for i in nic.get('IPs') or [] if isinstance(i, dict) and not i.get('V6')]
                if v4 and v4[0]:
                    ip_address, mac = v4[0], _mac(nic.get('MAC'))
                    break

        org_id = raw_data.get('OrganizationId')
        site_id = raw_data.get('SiteId')
        name = raw_data.get('Name') or ''
        return {
            'external_id': str(raw_data.get('Identifier') or ''),
            'device_name': name,
            'device_type': self._device_type(vsa_type, os_name, raw_data),
            'manufacturer': system.get('Manufacturer') or '',
            'model': system.get('Model') or '',
            'serial_number': bios.get('Serial Number') or '',
            'os_type': self._map_os_type(vsa_type, os_name),
            'os_version': os_version,
            'hostname': system.get('DNS Host Name') or name,
            'ip_address': ip_address,
            'mac_address': mac,
            'is_online': bool(raw_data.get('IsOnline', False)),
            'last_seen': self._parse_datetime(raw_data.get('LastSeenOnline')),
            'client_id': str(org_id) if org_id not in (None, '') else '',
            'client_name': raw_data.get('OrganizationName') or '',
            'site_id': str(site_id) if site_id not in (None, '') else '',
            'site_name': raw_data.get('SiteName') or '',
            'raw_data': raw_data,
        }

    @staticmethod
    def _device_type(vsa_type, os_name, raw):
        text = f'{vsa_type} {os_name}'.lower()
        if 'server' in text:
            return 'server'
        if any(w in text for w in ('android', 'ios', 'ipad', 'iphone')) or raw.get('IsMdmEnrolled'):
            return 'mobile'
        if any(w in text for w in ('vmware', 'hyper-v', 'esxi')):
            return 'virtual'
        if any(w in vsa_type for w in ('windows', 'mac', 'linux')):
            return 'workstation'
        return 'unknown'

    @staticmethod
    def _map_os_type(vsa_type, os_name):
        text = f'{vsa_type} {os_name}'.lower()
        if 'windows' in text:
            return 'windows'
        if 'mac' in text or 'darwin' in text or 'os x' in text:
            return 'macos'
        if 'android' in text:
            return 'android'
        if 'ios' in text or 'ipad' in text or 'iphone' in text:
            return 'ios'
        if any(w in text for w in ('linux', 'ubuntu', 'debian', 'centos', 'red hat', 'rhel')):
            return 'linux'
        return 'other'

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A notification: {"Id": 2750, "Message": "…", "DateTime": 1463473104,
        "Priority": "critical"}. Listed notifications are open."""
        raw = dict(raw_data)
        device_id = raw.pop('_device_id', '')
        priority = str(raw.get('Priority') or '').lower()
        return {
            'external_id': str(raw.get('Id') if raw.get('Id') is not None else ''),
            'device_id': str(device_id or ''),
            'alert_type': 'notification',
            'message': raw.get('Message') or '',
            'severity': self.PRIORITY_MAP.get(priority, 'info'),
            'status': 'active',
            'triggered_at': self._parse_datetime(raw.get('DateTime')),
            'resolved_at': None,
            'raw_data': raw,
        }

    def normalize_software(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """{"Name": "Google Chrome", "Publisher": "Google Inc.", "Version": "60.0.3112.90"}"""
        return {
            'external_id': '',
            'name': raw_data.get('Name') or '',
            'version': raw_data.get('Version') or '',
            'vendor': raw_data.get('Publisher') or '',
            'install_date': None,
            'raw_data': raw_data,
        }

    # -- console links ------------------------------------------------------
    # Each asset carries ExternalUrl, the device's page in the tenant's own
    # web app; it is shown only when it is on the connection's tenant host.
    console_link_mode = 'static'

    @classmethod
    def console_hosts(cls, connection):
        from .console import host_of
        host = host_of(connection.base_url)
        return {host} if host else set()

    @classmethod
    def device_console_url(cls, connection, device):
        return (device.raw_data or {}).get('ExternalUrl') or ''
