"""73.4 Receiving to inventory and assets.

`parse_receipt` validates everything posted for a delivery before anything is
written, so a bad quantity, too many serial numbers or a fractional quantity
for stock is reported to the person receiving instead of being skipped.
`record_receipt` then writes the receipt in one transaction:

  * receipt lines, cumulative received quantities and back-orders,
  * a stock movement (inventory.InventoryTransaction, `stock_in`) for every
    line received into stock, against the MSP's inventory item for the SKU
    (created on first receipt),
  * a complete asset record for every serial received as an asset: purchase
    cost, supplier, PO number and purchase date, with the customer as owner.
    A serial the customer already has an asset for is not duplicated; blank
    purchase fields on that asset are filled in instead.

Any failure rolls the whole receipt back and raises ReceivingError with a
message that is safe to show; nothing is swallowed.
"""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import List

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone


class ReceivingError(Exception):
    """A receipt could not be recorded. The message is safe to show."""


@dataclass
class LinePlan:
    line: object
    qty: Decimal
    serials: List[str]
    destination: str
    capped_from: Decimal = None


@dataclass
class ReceiptPlan:
    lines: List[LinePlan] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    notices: List[str] = field(default_factory=list)


DESTINATIONS = ('stock', 'asset', 'none')


def default_destination(po, line, serials):
    if serials:
        return 'asset'
    if po.is_drop_ship:
        return 'none'
    return 'stock' if (line.sku or '').strip() else 'none'


def parse_receipt(po, data) -> ReceiptPlan:
    plan = ReceiptPlan()
    for line in po.line_items.all():
        qty_str = (data.get(f'qty_line_{line.pk}') or '').strip()
        if not qty_str:
            continue
        label = line.description[:60]
        try:
            qty = Decimal(qty_str)
        except (InvalidOperation, ValueError):
            plan.errors.append(f'"{label}": "{qty_str[:20]}" is not a quantity.')
            continue
        if not qty.is_finite() or qty < 0:
            plan.errors.append(f'"{label}": the quantity must be zero or more.')
            continue
        if qty == 0:
            continue
        remaining = (line.quantity or Decimal('0')) - (line.received_quantity or Decimal('0'))
        if remaining <= 0:
            plan.errors.append(f'"{label}" is already fully received.')
            continue
        capped_from = None
        if qty > remaining:
            capped_from, qty = qty, remaining
            plan.notices.append(f'"{label}": {capped_from.normalize()} entered, only '
                                f'{remaining.normalize()} outstanding; {remaining.normalize()} recorded.')
        serials_raw = (data.get(f'serials_line_{line.pk}') or '').strip()
        serials = [s.strip()[:255] for s in serials_raw.replace('\n', ',').split(',') if s.strip()]
        if len(set(serials)) != len(serials):
            plan.errors.append(f'"{label}": a serial number is listed twice.')
            continue
        if len(serials) > qty:
            plan.errors.append(f'"{label}": {len(serials)} serial numbers for {qty.normalize()} unit(s).')
            continue
        destination = (data.get(f'dest_line_{line.pk}') or '').strip() or default_destination(po, line, serials)
        if destination not in DESTINATIONS:
            plan.errors.append(f'"{label}": unknown destination.')
            continue
        if destination == 'stock':
            if qty != qty.to_integral_value():
                plan.errors.append(f'"{label}": stock is counted in whole units; '
                                   f'{qty.normalize()} cannot be added to inventory.')
                continue
            if serials:
                plan.errors.append(f'"{label}": serialised units are received as assets, not stock.')
                continue
        if destination == 'asset' and not serials:
            plan.errors.append(f'"{label}": enter the serial numbers to record these units as assets.')
            continue
        plan.lines.append(LinePlan(line, qty, serials, destination, capped_from))
    if not plan.lines and not plan.errors:
        plan.errors.append('Enter a quantity for at least one line.')
    return plan


def _inventory_item_for(po, line):
    from inventory.models import InventoryItem
    sku = (line.sku or '').strip()
    if not sku:
        raise ReceivingError(f'"{line.description[:60]}" has no SKU, so it cannot be matched to stock. '
                             'Add the SKU to the order line or receive it as receipt only.')
    item = (InventoryItem.objects.select_for_update()
            .filter(organization=po.organization)
            .filter(Q(sku__iexact=sku) | Q(manufacturer_part_number__iexact=sku))
            .order_by('pk').first())
    if item is None:
        item = InventoryItem.objects.create(
            organization=po.organization, name=line.description[:255], sku=sku[:100],
            item_type='hardware', unit_cost=line.unit_price or None, preferred_vendor=po.vendor,
            notes=f'Created when {po.po_number} was received.')
    return item


def _stock_in(po, line, qty, receipt, user):
    from inventory.models import InventoryItem, InventoryTransaction
    item = _inventory_item_for(po, line)
    units = int(qty)
    InventoryItem.objects.filter(pk=item.pk).update(quantity=F('quantity') + units,
                                                    last_replenished_at=timezone.now())
    item.refresh_from_db(fields=['quantity'])
    return InventoryTransaction.objects.create(
        item=item, transaction_type='stock_in', quantity_change=units, quantity_after=item.quantity,
        performed_by=user if getattr(user, 'is_authenticated', False) else None,
        reference=f'{po.po_number} receipt #{receipt.pk}'[:255],
        notes=f'Received: {line.description}'[:1000])


def _assets_for(po, line, serials, receipt, user):
    from assets.models import Asset
    org = po.client_org or po.organization
    today = timezone.localdate()
    purchase = {'purchase_cost': line.unit_price, 'purchased_from': (po.vendor_name or '')[:200],
                'purchase_reference': po.po_number[:100], 'purchase_date': today}
    out = []
    for sn in serials:
        asset = Asset.objects.filter(organization=org, serial_number=sn).order_by('pk').first()
        if asset is None:
            asset = Asset.objects.create(
                organization=org, name=f'{line.description} ({sn})'[:255], serial_number=sn,
                created_by=user if getattr(user, 'is_authenticated', False) else None,
                notes=f'Created from {po.po_number} receipt #{receipt.pk}', **purchase)
        else:
            changed = [f for f, v in purchase.items() if getattr(asset, f) in (None, '') and v not in (None, '')]
            for f in changed:
                setattr(asset, f, purchase[f])
            if changed:
                asset.save(update_fields=changed)
        out.append(asset)
    return out


def record_receipt(po, plan, user, *, carrier='', tracking='', notes='', drop_ship_confirmed=False):
    """Write the receipt. Raises ReceivingError (and writes nothing) on failure."""
    from assets import serial_lifecycle
    from .models import POBackOrder, POReceipt, POReceiptLine
    if plan.errors:
        raise ReceivingError(' '.join(plan.errors))
    summary = {'stock_units': 0, 'assets': 0, 'lines': 0}
    with transaction.atomic():
        receipt = POReceipt.objects.create(
            po=po, received_by=user, carrier=carrier, tracking_number=tracking, notes=notes,
            is_drop_ship_confirmed=drop_ship_confirmed)
        for lp in plan.lines:
            line = type(lp.line).objects.select_for_update().get(pk=lp.line.pk)
            remaining = (line.quantity or Decimal('0')) - (line.received_quantity or Decimal('0'))
            if lp.qty > remaining:
                raise ReceivingError(f'"{line.description[:60]}" changed while you were receiving; '
                                     'reload the page and try again.')
            rl = POReceiptLine.objects.create(receipt=receipt, po_line=line, quantity_received=lp.qty,
                                              serial_numbers=lp.serials, destination=lp.destination)
            for sn in lp.serials:
                serial_lifecycle.record(po.client_org or po.organization, sn, 'received', purchase_order=po,
                                        receipt_line=rl, actor=user,
                                        notes=f'{po.po_number}: {line.description}'[:500])
            if lp.destination == 'stock':
                rl.stock_transaction = _stock_in(po, line, lp.qty, receipt, user)
                rl.save(update_fields=['stock_transaction'])
                summary['stock_units'] += int(lp.qty)
            elif lp.destination == 'asset':
                assets = _assets_for(po, line, lp.serials, receipt, user)
                rl.assets.set(assets)
                summary['assets'] += len(assets)
            line.received_quantity = (line.received_quantity or Decimal('0')) + lp.qty
            line.save(update_fields=['received_quantity'])
            summary['lines'] += 1

            still_short = (line.quantity or Decimal('0')) - line.received_quantity
            if still_short > 0:
                # One open back-order per line: a later partial receipt updates
                # it rather than stacking a second one.
                open_bo = line.back_orders.filter(status='open').order_by('pk').first()
                if open_bo is not None:
                    open_bo.quantity_outstanding = still_short
                    open_bo.save(update_fields=['quantity_outstanding'])
                    line.back_orders.filter(status='open').exclude(pk=open_bo.pk).update(
                        status='cancelled', closed_at=timezone.now())
                else:
                    POBackOrder.objects.create(po=po, po_line=line, quantity_outstanding=still_short)
            else:
                line.back_orders.filter(status='open').update(status='filled', closed_at=timezone.now())
    return receipt, summary
