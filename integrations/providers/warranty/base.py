"""BaseWarrantyProvider: the one interface for vendor warranty lookups (73.5).

Every warranty lookup in Clientst0r goes through these adapters, with
credentials from `integrations.WarrantyConnection` (sealed). The scheduler,
the asset page and the connection test all call
`integrations.warranty_lookup`, which picks the connection and adapter.

lookup_warranty(serial) returns
  {success: bool, expires_on: date|None, service_level: str, error: str|None}
and never raises for an HTTP or network failure. Error text is written by the
adapter (never exception text or the vendor's response body), so it is safe to
show and to store on the connection.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any
from collections.abc import Iterable

import requests

logger = logging.getLogger('integrations.warranty')

TIMEOUT = 15


class WarrantyProviderError(Exception):
    pass


def latest_date(values: Iterable) -> date | None:
    out = []
    for v in values:
        if not v:
            continue
        try:
            out.append(date.fromisoformat(str(v)[:10]))
        except ValueError:
            continue
    return max(out) if out else None


def result(success=False, expires_on=None, service_level='', error=None):
    return {'success': success, 'expires_on': expires_on, 'service_level': service_level[:100],
            'error': error}


class BaseWarrantyProvider:
    provider_type = 'base'
    provider_name = 'Base Warranty Provider'
    DEFAULT_BASE_URL = ''
    supported = True

    def __init__(self, connection):
        self.connection = connection
        if not connection.base_url and self.DEFAULT_BASE_URL:
            connection.base_url = self.DEFAULT_BASE_URL
        self.base_url = (connection.base_url or '').rstrip('/')
        self.session = requests.Session()
        self.session.trust_env = False

    @property
    def credentials(self) -> dict[str, Any]:
        return self.connection.get_credentials()

    def has_credentials(self) -> bool:
        creds = self.credentials
        return bool(creds.get('api_key') or creds.get('client_id'))

    def test_connection(self) -> bool:
        return self.has_credentials()

    def lookup_warranty(self, serial_number: str) -> dict[str, Any]:
        raise NotImplementedError

    # -- helpers -----------------------------------------------------------
    def _request(self, method, url, **kwargs):
        """(response, error). Network failures become an error string."""
        try:
            return self.session.request(method, url, timeout=TIMEOUT, **kwargs), None
        except requests.RequestException as exc:
            logger.warning('%s warranty call failed: %s', self.provider_name, exc.__class__.__name__)
            return None, f'{self.provider_name} could not be reached ({exc.__class__.__name__}).'
