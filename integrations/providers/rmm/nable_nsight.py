"""
N-able N-sight RMM provider (63.28). Read-only, through the Data Extraction API.

API documentation (N-able developer portal, read 2026-12-16):
- Overview: https://developer.n-able.com/n-sight/docs/getting-started-with-the-n-sight-api
  ``GET https://{server}/api/?apikey={key}&service={service}&{parameters}``; XML responses
  ``<result created=".." host=".." status="OK"><items>…</items></result>``; at most 60 calls a minute.
- Regional servers: https://developer.n-able.com/n-sight/docs/determine-server-for-api-query
- list_clients: https://developer.n-able.com/n-sight/docs/listing-clients (clientid, name, …)
- list_sites: https://developer.n-able.com/n-sight/docs/listing-sites (clientid → siteid, name, …)
- list_servers: https://developer.n-able.com/n-sight/docs/listing-servers (siteid → server: serverid,
  name, os, ip, mac1, online, utc_time_247, manufacturer, model, device_serial, wins_name, …)
- list_workstations: https://developer.n-able.com/n-sight/docs/listing-workstations (siteid →
  workstation: workstationid, the same asset fields, chassis_type)
- list_failing_checks: https://developer.n-able.com/n-sight/docs/listing-failing-checks
  (clientid → client/site/servers|workstations/…/failed_checks/check, plus offline/overdue/unreachable)

The vendor requires the API key in the query string (``apikey=``); there is no header form. The key
is therefore kept out of everything this module produces: requests are sent with
``allow_redirects=False`` (a redirect would carry the key to another address), transport errors are
reported by exception type only (requests/urllib3 messages quote the full URL), the vendor's error
text is scrubbed, the stored connection holds only the server address, and a logging filter masks
``apikey=`` in urllib3's debug lines. The error document format (a ``status`` other than "OK") is
not published; the message is taken from the first ``error``/``message``/``errormessage`` element.

No API route is called that changes anything in N-sight (no clear_check, no tasks, no scripts).
"""
import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

from core.safe_http import BlockedDestinationError

from ..base import INTERACTIVE_TIMEOUT
from ..rmm_base import AuthenticationError, BaseRMMProvider, ProviderError, RateLimitError

logger = logging.getLogger('integrations')

_KEY_IN_TEXT = re.compile(r'(?i)(apikey=)[^&\s"\'<>]+')


class _MaskApiKey(logging.Filter):
    """urllib3 logs the request line (with its query string) at DEBUG."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — never break logging
            return True
        if 'apikey=' in message.lower():
            record.msg = _KEY_IN_TEXT.sub(r'\1***', message)
            record.args = ()
        return True


_MASK = _MaskApiKey()
for _name in ('urllib3.connectionpool', 'urllib3.util.retry', 'requests'):
    if not any(isinstance(f, _MaskApiKey) for f in logging.getLogger(_name).filters):
        logging.getLogger(_name).addFilter(_MASK)


def _element_dict(element) -> Dict[str, str]:
    """Child elements with plain text, as a dict (nested containers skipped)."""
    out = {}
    for child in list(element):
        if len(child):
            continue
        out[child.tag] = (child.text or '').strip()
    return out


class NableNsightProvider(BaseRMMProvider):
    provider_name = 'N-able N-sight'
    supports_software = False
    supports_alerts = True

    API_PATH = '/api/'
    # 60 calls a minute at most (vendor guidance).
    MIN_INTERVAL_SECONDS = 1.0
    REQUEST_TIMEOUT = 60
    MAX_ERROR_TEXT = 200

    # Windows chassis types that are portable (listing workstations: 8, 9, 10, 11, 14 = laptop).
    LAPTOP_CHASSIS = {'8', '9', '10', '11', '14'}

    _last_call = 0.0

    def _get_auth_headers(self) -> Dict[str, str]:
        # Never used for the key: the vendor reads it from the query string only.
        return {'Accept': 'application/xml, text/xml'}

    def _api_key(self) -> str:
        key = ((self.connection.get_credentials() or {}).get('api_key') or '').strip()
        if not key:
            raise AuthenticationError('N-sight API key is not configured')
        return key

    def _scrub(self, text, key='') -> str:
        out = str(text or '')
        if key:
            out = out.replace(key, '***')
        out = _KEY_IN_TEXT.sub(r'\1***', out)
        return out[:self.MAX_ERROR_TEXT]

    def _pace(self):
        wait = self.MIN_INTERVAL_SECONDS - (time.monotonic() - self._last_call)
        if wait > 0 and self._interactive_deadline is None:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _call(self, service: str, **params):
        """One Data Extraction API call; returns the parsed <result> element."""
        from defusedxml import ElementTree as SafeET
        from defusedxml.common import DefusedXmlException

        key = self._api_key()
        timeout = self.REQUEST_TIMEOUT
        if self._interactive_deadline is not None:
            remaining = self._interactive_deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderError('Request timeout')
            timeout = (min(INTERACTIVE_TIMEOUT[0], remaining), min(INTERACTIVE_TIMEOUT[1], remaining))
        self._pace()
        query = {'apikey': key, 'service': service}
        query.update({k: v for k, v in params.items() if v is not None})
        try:
            response = self.session.get(f'{self.base_url}{self.API_PATH}', params=query,
                                        headers=self._get_auth_headers(), timeout=timeout,
                                        allow_redirects=False)
        except requests.exceptions.Timeout:
            logger.error(f'N-sight {service}: timeout')
            raise ProviderError(f'N-sight request timed out ({service})') from None
        except BlockedDestinationError:
            logger.error(f'N-sight {service}: refused by the outbound address policy')
            raise ProviderError('Connection refused by address policy') from None
        except requests.exceptions.RequestException as e:
            logger.error(f'N-sight {service}: {type(e).__name__}')
            raise ProviderError(f'N-sight connection failed ({type(e).__name__})') from None

        status = response.status_code
        if status == 429:
            raise RateLimitError('Rate limit exceeded')
        if status in (401, 403):
            raise AuthenticationError(f'N-sight refused the API key (HTTP {status})')
        if 300 <= status < 400:
            raise ProviderError(f'N-sight answered with a redirect (HTTP {status}); check the server address '
                                'for your region')
        if status >= 400:
            raise ProviderError(f'N-sight HTTP error {status} ({service})')
        try:
            root = SafeET.fromstring(response.content or b'')
        except (SafeET.ParseError, DefusedXmlException, ValueError, TypeError):
            raise ProviderError(f'N-sight returned a response that is not valid XML ({service})') from None
        if root.tag != 'result':
            raise ProviderError(f'Unexpected N-sight response ({service})')
        if (root.get('status') or '').upper() != 'OK':
            text = ''
            for tag in ('error/message', 'error/errormessage', 'error', 'message', 'errormessage'):
                found = root.find(tag)
                if found is not None and (found.text or '').strip():
                    text = found.text.strip()
                    break
            text = self._scrub(text or root.get('status') or 'unknown error', key)
            if any(word in text.lower() for word in ('key', 'auth', 'permission', 'denied')):
                raise AuthenticationError(f'N-sight refused the request: {text}')
            raise ProviderError(f'N-sight error ({service}): {text}')
        return root

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------

    def _clients(self):
        root = self._call('list_clients')
        return [_element_dict(c) for c in root.findall('./items/client')]

    def _sites(self, client_id):
        root = self._call('list_sites', clientid=client_id)
        return [_element_dict(s) for s in root.findall('./items/site')]

    def _site_devices(self, site, client):
        rows = []
        for service, tag in (('list_servers', 'server'), ('list_workstations', 'workstation')):
            root = self._call(service, siteid=site.get('siteid'))
            for element in root.findall(f'./items/{tag}'):
                raw = _element_dict(element)
                raw.update({'_kind': tag, '_client_id': client.get('clientid', ''),
                            '_client_name': client.get('name', ''), '_site_id': site.get('siteid', ''),
                            '_site_name': site.get('name', '')})
                rows.append(raw)
        return rows

    def test_connection(self) -> bool:
        try:
            self._call('list_clients')
            return True
        except Exception as e:
            logger.error(f'N-sight connection test failed: {type(e).__name__}: {self._scrub(e)}')
            return False

    def list_devices(self, page_size: int = 100, updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Servers and workstations of every site of every client
        (list_clients → list_sites → list_servers + list_workstations).
        The API has no paging or "changed since" filter."""
        devices = []
        try:
            for client in self._clients():
                if not client.get('clientid'):
                    continue
                for site in self._sites(client['clientid']):
                    if not site.get('siteid'):
                        continue
                    for raw in self._site_devices(site, client):
                        try:
                            devices.append(self.normalize_device(raw))
                        except Exception as e:
                            logger.error(f'Error normalizing an N-sight device: {type(e).__name__}')
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list devices: {type(e).__name__}') from None
        logger.info(f'N-sight: retrieved {len(devices)} devices')
        return devices

    def get_device(self, device_id: str) -> Dict[str, Any]:
        """Re-read one device from its site's server or workstation list
        (the API has no single-device route with these fields). The site
        comes from the stored record of this connection."""
        from integrations.models import RMMDevice
        stored = (RMMDevice.objects.filter(connection=self.connection, external_id=str(device_id))
                  .values_list('raw_data', flat=True).first())
        raw = stored or {}
        site = {'siteid': raw.get('_site_id'), 'name': raw.get('_site_name', '')}
        client = {'clientid': raw.get('_client_id', ''), 'name': raw.get('_client_name', '')}
        if not site['siteid']:
            raise ProviderError('This device has not been synced from N-sight yet')
        for row in self._site_devices(site, client):
            if str(row.get('serverid') or row.get('workstationid') or '') == str(device_id):
                return self.normalize_device(row)
        raise ProviderError('N-sight no longer lists this device at its site')

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict[str, Any]]:
        """Failing checks and offline/overdue/unreachable devices, per client
        (list_failing_checks with clientid, as N-able advises for large
        accounts). Only current failures are listed: no resolved alerts."""
        if status in ('resolved', 'closed'):
            return []
        alerts, seen = [], set()
        try:
            for client in self._clients():
                if not client.get('clientid'):
                    continue
                root = self._call('list_failing_checks', clientid=client['clientid'])
                for raw in self._failing(root):
                    alert = self.normalize_alert(raw)
                    if not alert['external_id'] or alert['external_id'] in seen:
                        continue
                    if device_id and alert['device_id'] != str(device_id):
                        continue
                    seen.add(alert['external_id'])
                    alerts.append(alert)
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f'Failed to list alerts: {type(e).__name__}') from None
        logger.info(f'N-sight: retrieved {len(alerts)} alerts')
        return alerts

    def _failing(self, root):
        """Flatten list_failing_checks into one dict per failed check or
        device state."""
        for client in root.findall('./items/client'):
            client_id = (client.findtext('clientid') or '').strip()
            for site in client.findall('site'):
                for kind, group in (('server', 'servers'), ('workstation', 'workstations')):
                    for device in site.findall(f'{group}/{kind}'):
                        dev_id = (device.findtext('id') or '').strip()
                        dev_name = (device.findtext('name') or '').strip()
                        base = {'_kind': kind, '_device_id': dev_id, '_device_name': dev_name,
                                '_client_id': client_id}
                        for state in ('offline', 'overdue', 'unreachable'):
                            node = device.find(state)
                            if node is not None:
                                yield dict(base, _state=state, **_element_dict(node))
                        for check in device.findall('failed_checks/check'):
                            yield dict(base, _state='check', **_element_dict(check))

    # ------------------------------------------------------------------
    # Normalisation
    # ------------------------------------------------------------------

    @staticmethod
    def _os_type(os_name: str) -> str:
        text = (os_name or '').lower()
        if 'windows' in text:
            return 'windows'
        if 'mac' in text or 'darwin' in text or 'os x' in text:
            return 'macos'
        if any(w in text for w in ('linux', 'ubuntu', 'centos', 'debian', 'red hat', 'suse')):
            return 'linux'
        return 'other'

    def _when(self, *values):
        for value in values:
            parsed = self._parse_datetime(value) if value else None
            if parsed:
                return parsed
        return None

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A server or workstation element as a dict::

            {"serverid": "1201", "name": "DC01", "wins_name": "DC01", "os": "Windows Server 2022",
             "os_details": "…", "ip": "10.0.0.5", "mac1": "00:11:…", "online": "1",
             "utc_time_247": "2026-12-16 10:00:00", "manufacturer": "Dell Inc.",
             "model": "PowerEdge R650", "device_serial": "ABC123", "chassis_type": "",
             "_kind": "server", "_client_id": "11", "_client_name": "Acme",
             "_site_id": "21", "_site_name": "Main office"}

        The client is the customer and the site its site. ``online`` is 0
        both offline and in maintenance mode; the last 24x7 upload (UTC) is
        the last-seen time, falling back to the last Daily Safety Check
        upload and the last asset scan.
        """
        kind = raw_data.get('_kind') or ('server' if raw_data.get('serverid') else 'workstation')
        device_id = raw_data.get('serverid') if kind == 'server' else raw_data.get('workstationid')
        if kind == 'server':
            device_type = 'server'
        elif (raw_data.get('chassis_type') or '').strip() in self.LAPTOP_CHASSIS:
            device_type = 'laptop'
        else:
            device_type = 'workstation'
        os_name = raw_data.get('os') or ''
        name = raw_data.get('name') or raw_data.get('wins_name') or ''
        return {
            'external_id': str(device_id or ''),
            'device_name': name,
            'device_type': device_type,
            'manufacturer': raw_data.get('manufacturer') or '',
            'model': raw_data.get('model') or '',
            'serial_number': raw_data.get('device_serial') or '',
            'os_type': self._os_type(os_name),
            'os_version': raw_data.get('os_details') or os_name,
            'hostname': raw_data.get('wins_name') or name,
            'ip_address': raw_data.get('ip') or None,
            'mac_address': raw_data.get('mac1') or '',
            'is_online': (raw_data.get('online') or '').strip() == '1',
            'last_seen': self._when(raw_data.get('utc_time_247'), raw_data.get('dsc_utc_time'),
                                    raw_data.get('last_scan_time')),
            'client_id': str(raw_data.get('_client_id') or ''),
            'client_name': raw_data.get('_client_name') or '',
            'site_id': str(raw_data.get('_site_id') or ''),
            'site_name': raw_data.get('_site_name') or '',
            'raw_data': dict(raw_data),
        }

    def normalize_alert(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """A failed check (checkid, description, date, time, formatted_output,
        dsc_247: 1 = 24x7, 2 = Daily Safety Check, 3 = scheduled task) or a
        device state (offline, overdue, unreachable: description, startdate,
        starttime). Dates are as N-sight reports them (no zone given; read as UTC)."""
        state = raw_data.get('_state') or 'check'
        device_id = raw_data.get('_device_id') or ''
        kind = raw_data.get('_kind') or ''
        if state == 'check':
            check_id = raw_data.get('checkid') or ''
            dsc = (raw_data.get('dsc_247') or '').strip()
            alert_type = {'1': '24x7 check', '2': 'Daily Safety Check', '3': 'Scheduled task'}.get(dsc, 'check')
            severity = 'warning' if dsc in ('2', '3') else 'error'
            text = raw_data.get('description') or 'Failing check'
            output = raw_data.get('formatted_output') or ''
            message = f'{text}: {output}' if output else text
            triggered = self._when(f"{raw_data.get('date', '')} {raw_data.get('time', '')}".strip(),
                                   f"{raw_data.get('startdate', '')} {raw_data.get('starttime', '')}".strip())
            external_id = f'check-{check_id}' if check_id else ''
        else:
            alert_type = state
            severity = 'error' if (state == 'unreachable' or (state == 'offline' and kind == 'server')) else 'warning'
            message = raw_data.get('description') or f'Device {state}'
            triggered = self._when(f"{raw_data.get('startdate', '')} {raw_data.get('starttime', '')}".strip())
            external_id = f'{state}-{device_id}' if device_id else ''
        return {
            'external_id': external_id,
            'device_id': str(device_id),
            'alert_type': alert_type,
            'message': message[:1000],
            'severity': severity,
            'status': 'active',
            'triggered_at': triggered,
            'resolved_at': None,
            'raw_data': dict(raw_data),
        }
