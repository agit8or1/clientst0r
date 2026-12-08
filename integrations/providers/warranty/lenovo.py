"""Lenovo PC Support API warranty lookup.

Credentials: the ClientID token Lenovo issues to partners (stored as
`client_id`; `api_key` is accepted as an alias).
  GET https://supportapi.lenovo.com/v2.5/warranty?Serial=<serial>   header ClientID
"""
from __future__ import annotations

from typing import Any, Dict

from .base import BaseWarrantyProvider, latest_date, result


class LenovoWarrantyProvider(BaseWarrantyProvider):
    provider_type = 'lenovo'
    provider_name = 'Lenovo Support'
    DEFAULT_BASE_URL = 'https://supportapi.lenovo.com'

    def lookup_warranty(self, serial_number: str) -> Dict[str, Any]:
        creds = self.credentials
        client = creds.get('client_id') or creds.get('api_key')
        if not client:
            return result(error='Lenovo ClientID missing')
        resp, err = self._request('GET', f'{self.base_url}/v2.5/warranty', params={'Serial': serial_number},
                                  headers={'ClientID': client, 'Accept': 'application/json'})
        if err:
            return result(error=err)
        if resp.status_code != 200:
            return result(error=f'Lenovo returned HTTP {resp.status_code}.')
        try:
            data = resp.json()
        except ValueError:
            return result(error='Lenovo returned a response that is not JSON.')
        if isinstance(data, list):
            data = data[0] if data else {}
        warranties = data.get('Warranty') or []
        if not warranties:
            return result(success=True, service_level='No Lenovo warranty found')
        names = sorted({w.get('Name') for w in warranties if w.get('Name')})
        return result(success=True, expires_on=latest_date(w.get('End') for w in warranties),
                      service_level=', '.join(names[:2]) or 'Lenovo warranty')
