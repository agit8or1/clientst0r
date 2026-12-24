"""
Ingram Micro Xvantage adapter — first concrete distributor provider.

Production-ready for the catalog, pricing, stock, and webhook surfaces.
Order placement is implemented but disabled-by-default per
DistributorConnection.sync_enabled — set the connection live and call
place_order() when you're ready to issue real POs.

API docs: https://developer.ingrammicro.com (Xvantage API).
Auth: OAuth2 client-credentials → bearer token (cached for 50 min).

Endpoints used (73.3: the reseller paths take a /sandbox prefix only when the
connection's environment is "sandbox"; they used to carry it always):
  POST   /oauth/oauth30/token                         — token
  GET    [/sandbox]/resellers/v6/catalog              — product catalog
  POST   [/sandbox]/resellers/v6.1/catalog/priceandavailability — price + stock
  POST   [/sandbox]/resellers/v6/orders               — order placement
  GET    [/sandbox]/resellers/v6/orders/{n}           — order status
  GET    [/sandbox]/resellers/v6.1/invoices/{n}       — invoice details (73.7 vendor bills)

Webhook signature header: `X-Ingram-Signature: sha256=<hex>` over the
raw body, HMAC'd with the connection's webhook_secret.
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


logger = logging.getLogger('integrations.distributors.ingram')


# Production host. The sandbox is on the same host under /sandbox, chosen by
# DistributorConnection.api_environment; base_url still overrides the host.
DEFAULT_BASE_URL = 'https://api.ingrammicro.com:443'
TOKEN_TTL_SECONDS = 50 * 60  # tokens are valid 60min, refresh at 50


class IngramXvantageProvider(BaseDistributorProvider):
    provider_name = 'Ingram Micro Xvantage'
    DEFAULT_BASE_URL = DEFAULT_BASE_URL

    def __init__(self, connection):
        super().__init__(connection)
        self._token = None
        self._token_expires_at = 0

    # ---- paths -------------------------------------------------------------

    @property
    def is_sandbox(self) -> bool:
        return getattr(self.connection, 'api_environment', 'production') == 'sandbox'

    def _url(self, path: str) -> str:
        """Full URL of a reseller API path ('/resellers/...') in the
        connection's configured environment."""
        prefix = '/sandbox' if self.is_sandbox else ''
        return f'{self.base_url}{prefix}{path}'

    # ---- auth --------------------------------------------------------------

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires_at:
            return self._token
        client_id = self.credentials.get('client_id') or ''
        client_secret = self.credentials.get('client_secret') or ''
        if not client_id or not client_secret:
            raise AuthenticationError('Ingram client_id / client_secret missing')
        try:
            resp = self.session.post(
                f'{self.base_url}/oauth/oauth30/token',
                data={
                    'grant_type': 'client_credentials',
                    'client_id': client_id,
                    'client_secret': client_secret,
                },
                timeout=15,
            )
        except requests.RequestException as e:
            raise ProviderError(f'Ingram token endpoint unreachable: {e}')
        if resp.status_code != 200:
            raise AuthenticationError(f'Ingram token request failed: {resp.status_code}')
        data = resp.json()
        self._token = data.get('access_token') or ''
        self._token_expires_at = time.time() + TOKEN_TTL_SECONDS
        return self._token

    def _auth_headers(self, customer_id: str | None = None) -> dict[str, str]:
        creds = self.credentials
        h = {
            'Authorization': f'Bearer {self._get_token()}',
            'Accept': 'application/json',
            'IM-CustomerNumber': customer_id or creds.get('customer_number') or '',
            'IM-CountryCode': creds.get('country', 'US'),
            'IM-CorrelationID': f'clientst0r-{int(time.time())}',
        }
        return {k: v for k, v in h.items() if v}

    # ---- public interface --------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._get_token()
            return True
        except Exception as exc:
            logger.warning('Ingram test_connection failed: %s', exc)
            return False

    def list_products(self, *, search: str | None = None,
                      page_size: int = 50, **kwargs) -> list[dict[str, Any]]:
        params = {'pageSize': min(page_size, 100)}
        if search:
            params['keyword'] = search
        try:
            r = self.session.get(
                self._url('/resellers/v6/catalog'),
                headers=self._auth_headers(),
                params=params, timeout=30,
            )
        except requests.RequestException as e:
            raise ProviderError(f'Ingram catalog call failed: {e}')
        if r.status_code != 200:
            return []
        items = r.json().get('catalog') or []
        rows = []
        for it in items:
            rows.append({
                'sku': it.get('ingramPartNumber') or '',
                'name': it.get('description') or '',
                'manufacturer': it.get('vendorName') or '',
                'manufacturer_part_number': it.get('vendorPartNumber') or '',
                'category': it.get('category') or '',
                'upc': it.get('upcCode') or '',
            })
        return rows

    def get_pricing(self, sku: str, *, qty: int = 1,
                    customer_id: str | None = None) -> dict[str, Any]:
        body = {
            'products': [{'ingramPartNumber': sku, 'quantityRequested': qty}],
        }
        try:
            r = self.session.post(
                self._url('/resellers/v6.1/catalog/priceandavailability'),
                headers={**self._auth_headers(customer_id), 'Content-Type': 'application/json'},
                data=json.dumps(body), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'Ingram pricing call failed: {e}'}
        if r.status_code != 200:
            return {'error': f'HTTP {r.status_code}'}
        try:
            payload = r.json()
        except ValueError:
            return {'error': 'unparseable JSON'}
        first = (payload or [{}])[0] if isinstance(payload, list) else payload
        return {
            'sku': sku,
            'currency': first.get('currencyCode') or 'USD',
            'unit_price': float(first.get('customerPrice') or 0),
            'list_price': float(first.get('retailPrice') or 0),
            'qty': qty,
            'available_qty': int(first.get('availability', {}).get('totalAvailability') or 0),
            'valid_until': first.get('priceExpirationDate') or '',
        }

    def check_stock(self, sku: str, *,
                    location: str | None = None) -> dict[str, Any]:
        # Re-uses the price-and-availability endpoint and pulls just stock.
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
            'orderType': 'Standard Order',
            'shipToInfo': ship_to,
            'lines': [
                {
                    'lineNumber': i + 1,
                    'ingramPartNumber': it.get('sku'),
                    'quantity': int(it.get('qty') or 1),
                }
                for i, it in enumerate(items)
            ],
        }
        try:
            r = self.session.post(
                self._url('/resellers/v6/orders'),
                headers={**self._auth_headers(customer_id), 'Content-Type': 'application/json'},
                data=json.dumps(body), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'Ingram order call failed: {e}'}
        if r.status_code not in (200, 201):
            return {'error': f'HTTP {r.status_code}: {r.text[:300]}'}
        data = r.json()
        return {
            'order_id': data.get('ingramOrderNumber') or '',
            'status': data.get('orderStatus') or '',
            'total': data.get('totalOrderValue') or 0,
            'items': data.get('lines') or [],
        }

    def get_order_status(self, order_id: str, *,
                         customer_id: str | None = None) -> dict[str, Any]:
        if not order_id:
            return {'error': 'No distributor order number recorded'}
        try:
            r = self.session.get(
                self._url(f'/resellers/v6/orders/{requests.utils.quote(str(order_id), safe="")}'),
                headers=self._auth_headers(customer_id), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'Ingram order status call failed: {e.__class__.__name__}'}
        if r.status_code != 200:
            return {'error': f'HTTP {r.status_code}'}
        try:
            data = r.json()
        except ValueError:
            return {'error': 'unparseable JSON'}
        lines = data.get('lines') or []
        return {
            'order_id': data.get('ingramOrderNumber') or order_id,
            'status': data.get('orderStatus') or '',
            'items': lines,
            'tracking': [p.get('trackingNumber') for ln in lines
                         for s in (ln.get('shipmentDetails') or [])
                         for p in (s.get('carrierDetails') or []) if p.get('trackingNumber')],
        }

    def get_invoice(self, invoice_number: str, *,
                    customer_id: str | None = None) -> dict[str, Any]:
        """73.7: one invoice's details, normalised for a vendor bill:
        {invoice_number, invoice_date, order_number, currency, tax, shipping,
        lines: [{sku, description, quantity, unit_price}]} or {'error': ...}.
        Amounts are Decimal strings; nothing is created here."""
        if not invoice_number:
            return {'error': 'No invoice number given'}
        try:
            r = self.session.get(
                self._url(f'/resellers/v6.1/invoices/{requests.utils.quote(str(invoice_number), safe="")}'),
                headers=self._auth_headers(customer_id), timeout=30,
            )
        except requests.RequestException as e:
            return {'error': f'Ingram invoice call failed: {e.__class__.__name__}'}
        if r.status_code != 200:
            return {'error': f'HTTP {r.status_code}'}
        try:
            data = r.json() or {}
        except ValueError:
            return {'error': 'unparseable JSON'}
        return _normalise_invoice(data, invoice_number)

    # ---- webhook -----------------------------------------------------------

    def handle_webhook(self, *, headers: dict[str, str], raw_body: bytes) -> dict[str, Any]:
        """
        Verify the HMAC-SHA256 signature header. Returns
        {'event_type': str, 'signature_valid': bool, 'parsed': dict}.
        Caller persists the result in DistributorWebhookEvent.
        """
        secret = self.connection.get_webhook_secret()
        sig_header = headers.get('X-Ingram-Signature') or headers.get('HTTP_X_INGRAM_SIGNATURE') or ''
        # Header form: "sha256=<hex>"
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


def _dec(value) -> str:
    from decimal import Decimal, InvalidOperation
    try:
        d = Decimal(str(value if value not in (None, '') else '0'))
    except (InvalidOperation, ValueError):
        return '0'
    return str(d) if d.is_finite() else '0'


def _invoice_header(data) -> dict[str, Any]:
    header = data if isinstance(data, dict) else {}
    for key in ('serviceresponse', 'invoiceDetailsResponse'):
        inner = header.get(key)
        if isinstance(inner, dict):
            header = inner
    return header


def _invoice_line(ln: dict[str, Any]) -> dict[str, str]:
    return {
        'sku': str(ln.get('ingramPartNumber') or ln.get('vendorPartNumber') or '')[:80],
        'description': str(ln.get('productDescription') or ln.get('description') or '')[:300],
        'quantity': _dec(ln.get('quantity') or ln.get('quantityShipped')),
        'unit_price': _dec(ln.get('unitPrice')),
    }


def _invoice_shipping(summary: dict[str, Any]) -> str:
    from decimal import Decimal
    totals = summary.get('totals') or {}
    if totals.get('freightAmount'):
        return _dec(totals['freightAmount'])
    charges = [m for m in summary.get('miscCharges') or []
               if any(w in str(m.get('chargeDescription') or '').lower() for w in ('freight', 'ship'))]
    return _dec(sum((Decimal(_dec(m.get('chargeAmount'))) for m in charges), Decimal(0)))


def _normalise_invoice(data: dict[str, Any], invoice_number: str) -> dict[str, Any]:
    """Ingram's invoice details response -> the vendor-bill shape. Tolerates
    missing sections (an absent total is 0); the person entering the bill
    sees and checks every line before it is approved."""
    header = _invoice_header(data)
    summary = header.get('summary') or {}

    def text(*keys, default='', size=80):
        return str(next((header[k] for k in keys if header.get(k)), default))[:size]

    return {
        'invoice_number': text('invoiceNumber', default=invoice_number),
        'invoice_date': text('invoiceDate', size=10),
        'due_date': text('invoiceDueDate', size=10),
        'order_number': text('orderNumber', 'customerOrderNumber', size=120),
        'currency': text('currencyCode', default='USD', size=8),
        'tax': _dec((summary.get('totals') or {}).get('totalTaxAmount')),
        'shipping': _invoice_shipping(summary),
        'lines': [_invoice_line(ln) for ln in header.get('lines') or header.get('invoiceLines') or []],
    }
