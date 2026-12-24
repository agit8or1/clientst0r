"""
TD Synnex distributor adapter — Stellr API.

Price-and-availability, order placement and status, and webhook surfaces are
wired (not yet verified against a live account). Catalog listing is NOT
available: the API has no catalog enumeration this adapter uses, so
list_products raises instead of returning an empty list that would look like
an empty catalog (73.3). Order placement is disabled-by-default per
DistributorConnection.sync_enabled.

API docs: https://developer.tdsynnex.com (Stellr API).
Auth: OAuth2 client-credentials → bearer token (cached).

Endpoints used:
  POST   /apis/v2/oauth/token            — token
  POST   /apis/v2/price-availability     — pricing + stock for SKUs
  POST   /apis/v2/orders                 — order placement

Webhook signature header: `X-TDS-Signature: <hex>` over the raw body,
HMAC'd with the connection's webhook_secret.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import requests

from .base import BaseDistributorProvider
from ..base import AuthenticationError, ProviderError


logger = logging.getLogger('integrations.distributors.synnex')


DEFAULT_BASE_URL = 'https://apis.tdsynnex.com'
TOKEN_TTL_SECONDS = 50 * 60


class TDSynnexProvider(BaseDistributorProvider):
    provider_name = 'TD Synnex'
    supports_catalog = False  # 73.3: see list_products
    DEFAULT_BASE_URL = DEFAULT_BASE_URL

    def __init__(self, connection):
        super().__init__(connection)
        self._token = None
        self._token_expires_at = 0

    # ---- auth --------------------------------------------------------------

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires_at:
            return self._token
        client_id = self.credentials.get('client_id') or ''
        client_secret = self.credentials.get('client_secret') or ''
        if not client_id or not client_secret:
            raise AuthenticationError('TD Synnex client_id / client_secret missing')
        try:
            resp = self.session.post(
                f'{self.base_url}/apis/v2/oauth/token',
                data={
                    'grant_type': 'client_credentials',
                    'client_id': client_id,
                    'client_secret': client_secret,
                },
                timeout=15,
            )
        except requests.RequestException as e:
            raise ProviderError(f'TD Synnex token endpoint unreachable: {e}')
        if resp.status_code != 200:
            raise AuthenticationError(f'TD Synnex token request failed: {resp.status_code}')
        data = resp.json()
        self._token = data.get('access_token') or ''
        self._token_expires_at = time.time() + TOKEN_TTL_SECONDS
        return self._token

    def _auth_headers(self, customer_id: str | None = None) -> dict[str, str]:
        creds = self.credentials
        h = {
            'Authorization': f'Bearer {self._get_token()}',
            'Accept': 'application/json',
            'Customer-Number': customer_id or creds.get('customer_number') or '',
            'Country-Code': creds.get('country', 'US'),
        }
        return {k: v for k, v in h.items() if v}

    # ---- public interface --------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._get_token()
            return True
        except Exception as exc:
            logger.warning('TD Synnex test_connection failed: %s', exc)
            return False

    def list_products(self, *, search: str | None = None,
                      page_size: int = 50, **kwargs) -> list[dict[str, Any]]:
        # 73.3: not available. There is no catalog enumeration in the API
        # this adapter uses; look up price and availability by part number.
        raise ProviderError('TD Synnex catalog listing is not available; look up price and availability '
                            'by part number instead.')

    def get_pricing(self, sku: str, *, qty: int = 1,
                    customer_id: str | None = None) -> dict[str, Any]:
        body = {
            'priceAvailability': [
                {
                    'manufacturerPartNumber': sku,
                    'quantity': qty,
                }
            ],
        }
        try:
            r = self.session.post(
                f'{self.base_url}/apis/v2/price-availability',
                headers={**self._auth_headers(customer_id), 'Content-Type': 'application/json'},
                data=json.dumps(body), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'TD Synnex pricing call failed: {e}'}
        if r.status_code != 200:
            return {'error': f'HTTP {r.status_code}'}
        try:
            payload = r.json()
        except ValueError:
            return {'error': 'unparseable JSON'}
        rows = payload.get('priceAvailabilityResponse') or []
        first = rows[0] if rows else {}
        return {
            'sku': sku,
            'currency': first.get('currency') or 'USD',
            'unit_price': float(first.get('customerPrice') or 0),
            'list_price': float(first.get('listPrice') or 0),
            'qty': qty,
            'available_qty': int(first.get('availableQty') or 0),
            'valid_until': first.get('priceExpirationDate') or '',
        }

    def check_stock(self, sku: str, *,
                    location: str | None = None) -> dict[str, Any]:
        out = self.get_pricing(sku, qty=1)
        if 'error' in out:
            return {'error': out['error']}
        return {'sku': sku, 'total_qty': out['available_qty']}

    def place_order(self, *, items: list[dict[str, Any]],
                    ship_to: dict[str, Any],
                    purchase_order: str | None = None,
                    customer_id: str | None = None) -> dict[str, Any]:
        if not self.connection.sync_enabled:
            return {'error': 'Distributor connection is disabled — enable sync_enabled first'}
        body = {
            'customerOrderNumber': purchase_order or f'CS{int(time.time())}',
            'shipTo': ship_to,
            'items': [
                {
                    'manufacturerPartNumber': it.get('sku'),
                    'quantity': int(it.get('qty') or 1),
                }
                for it in items
            ],
        }
        try:
            r = self.session.post(
                f'{self.base_url}/apis/v2/orders',
                headers={**self._auth_headers(customer_id), 'Content-Type': 'application/json'},
                data=json.dumps(body), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'TD Synnex order call failed: {e}'}
        if r.status_code not in (200, 201):
            return {'error': f'HTTP {r.status_code}: {r.text[:300]}'}
        data = r.json()
        return {
            'order_id': data.get('orderNumber') or '',
            'status': data.get('orderStatus') or '',
            'total': data.get('totalOrderValue') or 0,
            'items': data.get('items') or [],
        }

    def get_order_status(self, order_id: str, *,
                         customer_id: str | None = None) -> dict[str, Any]:
        if not order_id:
            return {'error': 'No distributor order number recorded'}
        try:
            r = self.session.get(
                f'{self.base_url}/apis/v2/orders/{requests.utils.quote(str(order_id), safe="")}',
                headers=self._auth_headers(customer_id), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'TD Synnex order status call failed: {e.__class__.__name__}'}
        if r.status_code != 200:
            return {'error': f'HTTP {r.status_code}'}
        try:
            data = r.json()
        except ValueError:
            return {'error': 'unparseable JSON'}
        return {
            'order_id': data.get('orderNumber') or order_id,
            'status': data.get('orderStatus') or '',
            'items': data.get('items') or [],
            'tracking': [t for it in (data.get('items') or []) for t in (it.get('trackingNumbers') or [])],
        }

    # ---- webhook -----------------------------------------------------------

    def handle_webhook(self, *, headers: dict[str, str], raw_body: bytes) -> dict[str, Any]:
        secret = self.connection.get_webhook_secret()
        sig_header = (
            headers.get('X-TDS-Signature')
            or headers.get('HTTP_X_TDS_SIGNATURE')
            or ''
        )
        sig_header = sig_header.split('=', 1)[-1].strip()
        valid = False
        if secret and sig_header:
            expected = hmac.new(
                secret.encode('utf-8'), raw_body or b'', hashlib.sha256
            ).hexdigest()
            valid = hmac.compare_digest(expected, sig_header)
        try:
            parsed = json.loads(raw_body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, ValueError):
            parsed = {}
        event_type = (parsed.get('eventType') or parsed.get('event_type') or '')[:80]
        return {'event_type': event_type, 'signature_valid': valid, 'parsed': parsed}
