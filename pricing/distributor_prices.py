"""Copy a distributor's current price into a price book item's cost
(roadmap 68.4).

Only the internal `cost` changes; the sell price, minimum price and margin
stay decisions for a person. Each change is written to PriceChangeHistory
with source ``distributor`` and a note naming the connection and SKU.

The call goes out only when someone asks for it (the price book admin's
"Refresh cost from distributor" action), never while a page renders, and is
bounded by the provider's own timeouts and by MAX_ITEMS per run.
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

logger = logging.getLogger(__name__)

MAX_ITEMS = 25
NOTE_LIMIT = 300


def connection_for(item):
    """The active distributor connection matching the item's distributor:
    the item's own customer first, then an install-wide one. None if none."""
    from integrations.models import DistributorConnection
    if not item.distributor or item.distributor == 'other':
        return None
    qs = DistributorConnection.objects.filter(provider_type=item.distributor, is_active=True)
    org_id = item.price_book.organization_id
    if org_id is not None:
        own = qs.filter(organization_id=org_id).order_by('name').first()
        if own is not None:
            return own
    return qs.filter(organization__isnull=True).order_by('name').first()


def _price(value):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not d.is_finite() or d <= 0:
        return None          # providers report a missing price as 0
    return d.quantize(Decimal('0.01'))


def refresh_cost(item, user=None, *, provider_for=None):
    """Look up the item's vendor SKU at its distributor and store the price
    as the item's cost. Returns {'status': updated|unchanged|skipped|error,
    'message': str, 'old': Decimal|None, 'new': Decimal|None}."""
    def out(status, message, new=None):
        return {'status': status, 'message': message, 'old': item.cost, 'new': new}

    if not item.distributor or item.distributor == 'other':
        return out('skipped', 'No distributor is set.')
    sku = (item.vendor_sku or '').strip()
    if not sku:
        return out('skipped', 'No vendor SKU is set.')
    conn = connection_for(item)
    if conn is None:
        return out('skipped', f'No active {item.get_distributor_display()} connection.')
    if provider_for is None:
        from integrations.providers.distributors import get_distributor_provider as provider_for
    try:
        provider = provider_for(conn)
    except Exception:  # noqa: BLE001
        logger.exception('distributor provider for %s failed to start', conn.pk)
        return out('error', f'{conn.name}: the connection could not be used.')
    if provider is None:
        return out('skipped', f'{item.get_distributor_display()} has no price lookup.')
    try:
        answer = provider.get_pricing(sku, qty=1) or {}
    except Exception:  # noqa: BLE001
        logger.exception('distributor price lookup failed for item %s', item.pk)
        return out('error', f'{conn.name}: the price lookup failed.')
    if answer.get('error'):
        return out('error', f'{conn.name}: {str(answer["error"])[:200]}')
    price = _price(answer.get('unit_price'))
    if price is None:
        return out('skipped', f'{conn.name} returned no price for {sku}.')
    currency = (answer.get('currency') or '').upper()
    if currency and currency != (item.effective_currency or '').upper():
        return out('skipped', f'{conn.name} prices {sku} in {currency}, the item is in '
                              f'{item.effective_currency}; nothing was changed.')
    if item.cost is not None and Decimal(str(item.cost)).quantize(Decimal('0.01')) == price:
        return out('unchanged', f'{conn.name}: cost {price} is current.', price)
    note = f'{conn.name} ({conn.get_provider_type_display()}): {sku}'
    if answer.get('valid_until'):
        note += f', valid until {answer["valid_until"]}'
    old = item.cost
    item.cost = price
    item.save(update_fields=['cost', 'updated_at'], _changed_by=user, _history_source='distributor',
              _history_note=note[:NOTE_LIMIT])
    return {'status': 'updated', 'message': f'{conn.name}: cost {old if old is not None else "unknown"} → {price}.',
            'old': old, 'new': price}
