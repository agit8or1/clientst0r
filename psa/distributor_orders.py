"""73.2 Distributor ordering: submit a purchase order to a distributor and
follow its status.

A submission sends every order line with a SKU to the distributor's order API
(`place_order` on the provider in integrations/providers/distributors) and
records a DistributorOrder with what was sent and what came back. Lines
without a SKU are refused up front (nothing is sent), as is a second
submission while one is live for the same order and connection. Status
refreshes call the provider's `get_order_status`; they are run by hand from
the order page and by the scheduled distributor probe (`sync_distributors`).

Provider calls carry their own bounded timeouts; they never run while a page
is rendered, only on an explicit POST or in the scheduler.
"""
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger('psa.distributor_orders')

SUBMITTABLE_PO_STATES = ('draft', 'sent', 'acknowledged')


class OrderError(Exception):
    """Submission refused or failed. The message is safe to show."""


def available_connections(po=None):
    """Active connections with an ordering adapter. For an order: the
    platform-owned ones plus any owned by the order's own organizations, never
    another customer's account."""
    from django.db.models import Q
    from integrations.models import DistributorConnection
    from integrations.providers.distributors import PROVIDER_REGISTRY
    qs = DistributorConnection.objects.filter(is_active=True, provider_type__in=list(PROVIDER_REGISTRY))
    if po is not None:
        owners = [pk for pk in (po.organization_id, po.client_org_id) if pk]
        qs = qs.filter(Q(organization__isnull=True) | Q(organization_id__in=owners))
    return qs.order_by('name')


def _ship_to(po):
    if po.is_drop_ship and po.client_org_id:
        name = po.ship_to_name or po.client_org.name
    else:
        name = po.ship_to_name or po.organization.name
    return {'name': name[:200], 'address': (po.ship_to_address or '').strip()[:1000]}


def _customer_id(po, connection):
    """The distributor-side customer id an order is placed for, or None.
    Pax8 orders are placed for the end customer's Pax8 company, taken from
    the license customer mapping; the others use the account's customer
    number from the connection credentials (the provider reads it)."""
    if connection.provider_type != 'pax8':
        return None
    from licensing.models import ExternalCustomerMap
    org = po.client_org or None
    if org is None:
        raise OrderError('A Pax8 order needs the order\'s customer, and that customer mapped to a Pax8 company '
                         '(Licensing → Mappings).')
    m = ExternalCustomerMap.objects.filter(source='pax8', organization=org).first()
    if m is None:
        raise OrderError(f'{org.name} is not mapped to a Pax8 company yet (Licensing → Mappings).')
    return m.external_id


def order_lines(po):
    lines, missing = [], []
    for li in po.line_items.all():
        if not (li.sku or '').strip():
            missing.append(li.description[:60])
            continue
        if li.quantity != li.quantity.to_integral_value() or li.quantity <= 0:
            raise OrderError(f'"{li.description[:60]}": distributors take whole quantities.')
        lines.append({'line_id': li.pk, 'sku': li.sku.strip(), 'qty': int(li.quantity)})
    if missing:
        raise OrderError('Every line needs a distributor SKU before the order can be submitted: '
                         + ', '.join(f'"{m}"' for m in missing) + '.')
    if not lines:
        raise OrderError('The order has no lines.')
    return lines


def submit_po(po, connection, user):
    """Place the order. Returns the DistributorOrder (state submitted or
    failed). Raises OrderError when the order is refused before any call."""
    from integrations.providers.distributors import get_distributor_provider
    from .models import DistributorOrder

    if po.status not in SUBMITTABLE_PO_STATES:
        raise OrderError(f'{po.po_number} is {po.get_status_display().lower()}; it cannot be submitted.')
    if not connection.is_active:
        raise OrderError(f'{connection.name} is not active.')
    if not connection.sync_enabled:
        raise OrderError(f'Ordering is switched off on {connection.name} (enable "Sync enabled" on the connection).')
    provider = get_distributor_provider(connection)
    if provider is None:
        raise OrderError(f'{connection.get_provider_type_display()} has no ordering adapter.')
    lines = order_lines(po)
    customer_id = _customer_id(po, connection)

    try:
        with transaction.atomic():
            order = DistributorOrder.objects.create(
                po=po, connection=connection, connection_name=connection.name[:255],
                provider_type=connection.provider_type, lines=lines, submitted_by=user)
    except IntegrityError:
        raise OrderError(f'{po.po_number} is already submitted to {connection.name}. Refresh its status, '
                         'or cancel that submission first.')

    try:
        result = provider.place_order(items=[{'sku': l['sku'], 'qty': l['qty']} for l in lines],
                                      ship_to=_ship_to(po), purchase_order=po.po_number,
                                      customer_id=customer_id)
    except Exception as exc:  # provider bug or auth failure: record it, show the class only
        logger.exception('distributor order submission failed for %s', po.po_number)
        result = {'error': f'The distributor call failed ({exc.__class__.__name__}).'}

    if not isinstance(result, dict) or result.get('error') or not result.get('order_id'):
        order.state = 'failed'
        order.error = str((result or {}).get('error') if isinstance(result, dict) else 'Unexpected response')[:2000] \
            or 'The distributor returned no order number.'
        order.response = _safe_json(result)
        order.save(update_fields=['state', 'error', 'response'])
        return order

    order.external_order_id = str(result['order_id'])[:120]
    order.distributor_status = str(result.get('status') or '')[:120]
    order.response = _safe_json(result)
    order.last_checked_at = timezone.now()
    order.save(update_fields=['external_order_id', 'distributor_status', 'response', 'last_checked_at'])
    if po.status == 'draft':
        po.status, po.sent_at = 'sent', timezone.now()
        po.save(update_fields=['status', 'sent_at', 'updated_at'])
    for li in po.line_items.all():
        if li.sku and li.distributor_provider != connection.provider_type:
            li.distributor_provider = connection.provider_type
            li.save(update_fields=['distributor_provider'])
    return order


CLOSED_WORDS = ('cancel', 'void', 'reject')
DONE_WORDS = ('shipped', 'delivered', 'invoiced', 'complete', 'closed', 'fulfilled', 'provisioned')


def refresh_order(order):
    """Read the order's status from the distributor. Returns (ok, message)."""
    from integrations.providers.distributors import get_distributor_provider
    if order.state != 'submitted':
        return False, 'Only a submitted order has a status to refresh.'
    conn = order.connection
    if conn is None or not conn.is_active:
        return False, 'The distributor connection is gone or inactive.'
    provider = get_distributor_provider(conn)
    if provider is None:
        return False, 'No adapter for this distributor.'
    try:
        customer_id = _customer_id(order.po, conn)
        result = provider.get_order_status(order.external_order_id, customer_id=customer_id)
    except OrderError as exc:
        result = {'error': str(exc)}
    except Exception as exc:
        logger.exception('distributor order status failed for order %s', order.pk)
        result = {'error': f'The distributor call failed ({exc.__class__.__name__}).'}
    order.last_checked_at = timezone.now()
    if result.get('error'):
        order.error = str(result['error'])[:2000]
        order.save(update_fields=['last_checked_at', 'error'])
        return False, order.error
    status = str(result.get('status') or '')[:120]
    order.distributor_status, order.error = status, ''
    order.tracking_numbers = [str(t)[:120] for t in (result.get('tracking') or [])][:50]
    low = status.lower()
    if any(w in low for w in CLOSED_WORDS):
        order.state = 'cancelled'
    elif any(w in low for w in DONE_WORDS):
        order.state = 'closed'
    order.save(update_fields=['last_checked_at', 'distributor_status', 'error', 'tracking_numbers', 'state'])
    po = order.po
    if order.state == 'submitted' and po.status == 'sent' and status:
        po.status = 'acknowledged'
        po.save(update_fields=['status', 'updated_at'])
    return True, status or 'No status reported.'


def refresh_live_orders(limit=200):
    from .models import DistributorOrder
    done = 0
    for order in DistributorOrder.objects.filter(state='submitted').select_related('po', 'connection')[:limit]:
        refresh_order(order)
        done += 1
    return done


def _safe_json(value):
    import json
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return {}
