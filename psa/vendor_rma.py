"""73.7 Vendor returns (RMA) and vendor credit.

A return names receipt lines of a purchase order and the quantity going back
(never more than was received less what other open returns take back). Its
status follows the vendor's process: requested -> authorized -> shipped ->
credited -> closed (or rejected / cancelled). `credit_expected` is computed
from the lines; `credit_received` is what the vendor confirmed, entered when
the return is marked credited.

Received credit is used against a later draft bill from the same vendor
(VendorCreditApplication); a bill's total is net of the credit applied, and
the credit available on a return never goes below zero. Voiding a bill
releases its credit (psa.vendor_bills.void_bill).

Permissions: `procurement_create_po` for the order's organization, MSP staff
only. Every change is audited. Money is Decimal (core.money).
"""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from core.money import line_total, money

from .vendor_bills import ENTER_PERM, BillError, _require, parse_decimal

NEXT_STATES = {
    'requested': ('authorized', 'rejected', 'cancelled'),
    'authorized': ('shipped', 'cancelled'),
    'shipped': ('credited', 'rejected'),
    'credited': ('closed',),
    'closed': (),
    'rejected': (),
    'cancelled': (),
}
CREDIT_STATES = ('credited', 'closed')


def _audit(user, rma, description, extra=None, action='update'):
    from audit.models import AuditLog
    AuditLog.log(user=user, action=action, organization=rma.organization, object_type='psa.VendorRMA',
                 object_id=rma.pk, object_repr=rma.rma_number, description=description[:1000],
                 extra_data={'event': 'vendor_rma', **(extra or {})})


def returned_quantity(receipt_line, exclude_rma=None):
    from .models import VendorRMA, VendorRMALine
    qs = VendorRMALine.objects.filter(receipt_line=receipt_line).exclude(rma__status__in=VendorRMA.INACTIVE_STATES)
    if exclude_rma is not None:
        qs = qs.exclude(rma=exclude_rma)
    return qs.aggregate(n=Sum('quantity'))['n'] or Decimal(0)


def returnable_quantity(receipt_line):
    return (receipt_line.quantity_received or Decimal(0)) - returned_quantity(receipt_line)


def _parse_rma_lines(po, data):
    from .models import POReceiptLine
    rows = []
    for rl in POReceiptLine.objects.filter(receipt__po=po).select_related('po_line'):
        raw = (data.get(f'return_qty_{rl.pk}') or '').strip()
        if not raw:
            continue
        qty = parse_decimal(raw, f'Return quantity for "{rl.po_line.description[:40]}"')
        if qty == 0:
            continue
        if qty > returnable_quantity(rl):
            raise BillError(f'"{rl.po_line.description[:40]}": only {returnable_quantity(rl)} can still be returned.')
        unit = parse_decimal(data.get(f'return_credit_{rl.pk}') or rl.po_line.unit_price,
                             f'Credit per unit for "{rl.po_line.description[:40]}"')
        rows.append((rl, qty, money(unit)))
    if not rows:
        raise BillError('Enter the quantity to return on at least one received line.')
    return rows


def create_rma(po, user, data):
    """A return request from a posted form. Returns the VendorRMA."""
    from .models import PurchaseOrder, VendorRMA, VendorRMALine
    _require(user, po.organization, ENTER_PERM)
    reason = (data.get('reason') or '').strip()[:4000]
    if not reason:
        raise BillError('Give the reason for the return.')
    with transaction.atomic():
        PurchaseOrder.objects.select_for_update().filter(pk=po.pk).first()  # returnable qty is read under lock
        rows = _parse_rma_lines(po, data)
        rma = VendorRMA.objects.create(
            organization=po.organization, po=po, vendor_name=po.vendor_name, reason=reason, created_by=user,
            vendor_reference=(data.get('vendor_reference') or '').strip()[:80])
        for rl, qty, unit in rows:
            VendorRMALine.objects.create(rma=rma, receipt_line=rl, quantity=qty, unit_credit=unit)
        rma.credit_expected = money(sum((line_total(q, u) for _rl, q, u in rows), Decimal(0)))
        rma.save(update_fields=['credit_expected', 'updated_at'])
        _audit(user, rma, f'Return {rma.rma_number} requested on {po.po_number}: credit expected '
                          f'{rma.credit_expected}', {'po': po.pk, 'lines': len(rows)}, action='create')
    return rma


def set_status(rma, user, status, *, credit_received=None, vendor_reference=None):
    """Move a return to its next status. Marking it credited needs the credit
    the vendor confirmed (more than 0)."""
    from .models import VendorRMA
    _require(user, rma.organization, ENTER_PERM)
    with transaction.atomic():
        rma = VendorRMA.objects.select_for_update().get(pk=rma.pk)
        if status not in NEXT_STATES.get(rma.status, ()):
            raise BillError(f'{rma.rma_number} is {rma.get_status_display().lower()}; it cannot become '
                            f'{dict(VendorRMA.STATUS_CHOICES).get(status, status).lower()}.')
        before = rma.status
        if status == 'credited':
            amount = money(parse_decimal(credit_received, 'Credit received', allow_blank_zero=False, positive=True))
            rma.credit_received = amount
        if vendor_reference:
            rma.vendor_reference = vendor_reference.strip()[:80]
        rma.status = status
        rma.save()
        _audit(user, rma, f'Return {rma.rma_number}: {before} -> {status}'
                          + (f', credit received {rma.credit_received}' if status == 'credited' else ''),
               {'before': before, 'after': status, 'credit_received': str(rma.credit_received)})
    return rma


def _check_application(rma, bill, amount):
    if rma.status not in CREDIT_STATES:
        raise BillError(f'{rma.rma_number} has no credit received yet.')
    if bill.status != 'draft':
        raise BillError('Credit is applied to a draft bill only.')
    if rma.organization_id != bill.organization_id or \
            rma.vendor_name.strip().lower() != bill.vendor_name.strip().lower():
        raise BillError(f'{rma.rma_number} is credit from another vendor.')
    if bill.credit_applications.filter(rma=rma).exists():
        raise BillError(f'Credit from {rma.rma_number} is already applied to this bill.')
    if amount > rma.credit_available:
        raise BillError(f'Only {rma.credit_available} of {rma.rma_number}\'s credit is left.')
    if amount > bill.total:
        raise BillError(f'The bill is {bill.total}; the credit cannot exceed it.')


def apply_credit(rma, bill, user, amount):
    """Use `amount` of a return's received credit on a later draft bill from
    the same vendor. Returns the VendorCreditApplication."""
    from .models import VendorBill, VendorCreditApplication, VendorRMA
    _require(user, bill.organization, ENTER_PERM)
    amount = money(parse_decimal(amount, 'Credit to apply', allow_blank_zero=False, positive=True))
    with transaction.atomic():
        rma = VendorRMA.objects.select_for_update().get(pk=rma.pk)
        bill = VendorBill.objects.select_for_update().get(pk=bill.pk)
        _check_application(rma, bill, amount)
        app = VendorCreditApplication.objects.create(rma=rma, bill=bill, amount=amount, applied_by=user)
        bill.recompute_totals()
        bill.save(update_fields=['subtotal', 'credit_applied', 'total', 'updated_at'])
        _audit(user, rma, f'Applied {amount} of {rma.rma_number} credit to {bill.vendor_name} bill '
                          f'{bill.vendor_invoice_number}; {rma.credit_available} left',
               {'bill': bill.pk, 'amount': str(amount)})
    return app


def available_credit(bill):
    """Returns from the bill's vendor with credit left to apply."""
    from .models import VendorRMA
    rows = (VendorRMA.objects.filter(organization=bill.organization, vendor_name__iexact=bill.vendor_name,
                                     status__in=CREDIT_STATES)
            .prefetch_related('credit_applications'))
    return [r for r in rows if r.credit_available > 0]
