"""Dell TechDirect warranty (asset entitlements API).

Credentials: an OAuth client (client_id + client_secret) issued by
TechDirect, or a legacy API key (sent as the `apikey` header; keys moved over
from the old System Settings fields keep working).
  POST /auth/oauth/v2/token                     (client credentials)
  GET  /PROD/sbil/eapi/v5/asset-entitlements?servicetags=<serial>
The latest entitlement endDate is the warranty expiry.
"""
from __future__ import annotations

from typing import Any, Dict

from .base import BaseWarrantyProvider, latest_date, result


class DellWarrantyProvider(BaseWarrantyProvider):
    provider_type = 'dell'
    provider_name = 'Dell TechDirect'
    DEFAULT_BASE_URL = 'https://apigtwb2c.us.dell.com'

    def _auth_headers(self):
        creds = self.credentials
        if creds.get('client_id') and creds.get('client_secret'):
            resp, err = self._request('POST', f'{self.base_url}/auth/oauth/v2/token', data={
                'grant_type': 'client_credentials', 'client_id': creds['client_id'],
                'client_secret': creds['client_secret']})
            if err:
                return None, err
            if resp.status_code != 200:
                return None, f'Dell refused the OAuth client (HTTP {resp.status_code}).'
            try:
                token = resp.json().get('access_token') or ''
            except ValueError:
                token = ''
            if not token:
                return None, 'Dell returned no access token.'
            return {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}, None
        if creds.get('api_key'):
            return {'apikey': creds['api_key'], 'Accept': 'application/json'}, None
        return None, 'Dell TechDirect credentials missing'

    def lookup_warranty(self, serial_number: str) -> Dict[str, Any]:
        headers, err = self._auth_headers()
        if err:
            return result(error=err)
        resp, err = self._request('GET', f'{self.base_url}/PROD/sbil/eapi/v5/asset-entitlements',
                                  params={'servicetags': serial_number}, headers=headers)
        if err:
            return result(error=err)
        if resp.status_code != 200:
            return result(error=f'Dell returned HTTP {resp.status_code}.')
        try:
            data = resp.json()
        except ValueError:
            return result(error='Dell returned a response that is not JSON.')
        if not data:
            return result(success=True, service_level='Not found at Dell')
        ents = (data[0] if isinstance(data, list) else data).get('entitlements') or []
        if not ents:
            return result(success=True, service_level='No entitlements found')
        levels = sorted({e.get('serviceLevelDescription') for e in ents if e.get('serviceLevelDescription')})
        return result(success=True, expires_on=latest_date(e.get('endDate') for e in ents),
                      service_level=', '.join(levels[:2]) or 'Dell warranty')
