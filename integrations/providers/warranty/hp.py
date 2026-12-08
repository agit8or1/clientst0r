"""HP Inc. warranty API (PCs and printers; not HPE servers).

Credentials: client_id + client_secret.
  POST https://warranty.api.hp.com/oauth/v1/token   (client credentials)
  GET  /productwarranty/v2/machinetypes?serial=<serial>
"""
from __future__ import annotations

from typing import Any, Dict

from .base import BaseWarrantyProvider, latest_date, result


class HPWarrantyProvider(BaseWarrantyProvider):
    provider_type = 'hp'
    provider_name = 'HP Inc. Warranty'
    DEFAULT_BASE_URL = 'https://warranty.api.hp.com'

    def lookup_warranty(self, serial_number: str) -> Dict[str, Any]:
        creds = self.credentials
        if not (creds.get('client_id') and creds.get('client_secret')):
            return result(error='HP client ID / secret missing')
        resp, err = self._request('POST', f'{self.base_url}/oauth/v1/token', data={
            'grant_type': 'client_credentials', 'client_id': creds['client_id'],
            'client_secret': creds['client_secret']})
        if err:
            return result(error=err)
        if resp.status_code != 200:
            return result(error=f'HP refused the client credentials (HTTP {resp.status_code}).')
        try:
            token = resp.json().get('access_token') or ''
        except ValueError:
            token = ''
        if not token:
            return result(error='HP returned no access token.')
        resp, err = self._request('GET', f'{self.base_url}/productwarranty/v2/machinetypes',
                                  params={'serial': serial_number},
                                  headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
        if err:
            return result(error=err)
        if resp.status_code != 200:
            return result(error=f'HP returned HTTP {resp.status_code}.')
        try:
            offers = resp.json().get('offers') or []
        except (ValueError, AttributeError):
            return result(error='HP returned a response that is not JSON.')
        if not offers:
            return result(success=True, service_level='No HP warranty found')
        levels = [o.get('offerDescription') for o in offers if o.get('offerDescription')]
        return result(success=True, expires_on=latest_date(o.get('endDate') for o in offers),
                      service_level=', '.join(levels[:2]) or 'HP warranty')
