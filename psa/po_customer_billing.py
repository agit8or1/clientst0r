"""73.7 Received goods billed to the customer, once.

Received purchase order lines reach the customer only through the existing
account-charge path: each receipt line becomes one psa.Charge for the order's
customer, which the Ready for Billing queue drafts like any other account
charge. POReceiptLine.customer_charge is one-to-one, so a receipt line is
billed at most once, whatever is clicked or retried; the work runs under the
customer billing lock (psa.billing.billed.lock_customer).

Not billed here:
* an order created from an accepted quote: the quote's own invoice
  (psa.quote_invoicing) bills those goods, so a second charge would bill them
  twice;
* units already sent back to the vendor (open or completed returns) before
  billing.

The person sets the sell price per line (default: the purchase order unit
price); it needs `billing_manage_charges` for the customer.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.money import line_total, money

from .vendor_bills import BillError, parse_decimal

PERM = 'billing_manage_charges'


@dataclass
class BillableLine:
    receipt_line: object
    quantity: Decimal
    default_price: Decimal


def refusal(po) -> str:
    """'' when received goods on `po` can be billed here, else why not."""
    if po.client_org_id is None:
        return 'The order has no customer; there is nobody to bill.'
    if po.source_quote_id:
        return (f'{po.po_number} came from quote {po.source_quote}; its goods are billed through the '
                'quote\'s invoice, not here.')
    return ''


def billable_lines(po):
    """Receipt lines not billed yet, with the quantity still to bill (received
    less returned)."""
    from .models import POReceiptLine
    from .vendor_rma import returned_quantity
    out = []
    qs = (POReceiptLine.objects.filter(receipt__po=po, customer_charge__isnull=True)
          .select_related('po_line', 'receipt').order_by('receipt__received_at', 'pk'))
    for rl in qs:
        qty = (rl.quantity_received or Decimal(0)) - returned_quantity(rl)
        if qty > 0:
            out.append(BillableLine(rl, qty, rl.po_line.unit_price))
    return out


def _can(user, client):
    from .billing.queue import can
    return can(user, client, PERM)


def _charge_for(po, row, price, user):
    from .models import Charge
    rl = row.receipt_line
    return Charge.objects.create(
        organization=po.organization, client_org=po.client_org, currency=po.currency,
        description=f'{rl.po_line.description[:200]} x{row.quantity} ({po.po_number})',
        amount=line_total(row.quantity, price), charge_date=timezone.localdate(),
        notes=f'Received on {po.po_number}, receipt #{rl.receipt_id} line #{rl.pk}: {row.quantity} at {price}.',
        created_by=user)


def bill_received(po, user, prices):
    """Charge the customer for the received lines named in `prices`
    ({receipt_line_id: raw price}). Returns the charges created; lines billed
    meanwhile are skipped, never billed again."""
    from django.core.exceptions import PermissionDenied

    from .billing.billed import lock_customer
    from .models import POReceiptLine
    why = refusal(po)
    if why:
        raise BillError(why)
    if not _can(user, po.client_org):
        raise PermissionDenied(f"You don't have the '{PERM}' permission for this customer.")
    created = []
    with transaction.atomic():
        lock_customer(po.client_org)
        wanted = {str(k): v for k, v in prices.items()}
        for row in billable_lines(po):
            raw = wanted.get(str(row.receipt_line.pk))
            if raw is None:
                continue
            price = money(parse_decimal(raw, f'Price for "{row.receipt_line.po_line.description[:40]}"',
                                        allow_blank_zero=False))
            rl = POReceiptLine.objects.select_for_update().get(pk=row.receipt_line.pk)
            if rl.customer_charge_id:
                continue
            rl.customer_charge = _charge_for(po, row, price, user)
            rl.save(update_fields=['customer_charge'])
            created.append(rl.customer_charge)
        if created:
            _audit(po, user, created)
    return created


def _audit(po, user, charges):
    from audit.models import AuditLog
    total = sum((c.amount for c in charges), Decimal(0))
    AuditLog.log(user=user, action='create', organization=po.organization, object_type='psa.PurchaseOrder',
                 object_id=po.pk, object_repr=po.po_number,
                 description=f'Billed {len(charges)} received line(s) of {po.po_number} to {po.client_org.name} '
                             f'as account charges ({total}); they appear on Ready for Billing',
                 extra_data={'event': 'po_customer_billing', 'charges': [c.pk for c in charges],
                             'total': str(total)})
