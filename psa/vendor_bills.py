"""73.7 Vendor bills: entry, three-way match, approval and accounting push.

A vendor bill (psa.VendorBill) is the vendor's invoice for goods on one
purchase order. Its lines point at the purchase order lines they charge for
and, optionally, the receipt lines.

Three-way match (`match_problems`): for every line, the billed unit price
against the purchase order price, and the quantity billed for that purchase
order line (on every bill that is not void) against the quantity received and
the quantity ordered. Tolerances come from Settings → Billing → Vendor bills
(core.SystemSetting); 0 means exact. A line that is not on the purchase order
never matches.

Approval (`approve_bill`): a draft bill that matches is approved by someone
holding `procurement_approve_pr` for the order's organization. A bill that
does not match is blocked unless that person also holds
`billing_approve_invoices` and gives a reason; the reason and the problems
overridden are kept on the bill and in the audit log.

Accounting push (`queue_push`): an approved bill is queued once on the
accounting outbox (integrations.services.accounting_queue, kind
push_vendor_bill). The event key makes a second click or a replay return the
same job; the worker reconciles by push key before it creates anything, so a
retry never books the bill twice. Nothing calls a provider while a page
renders.

Money is Decimal throughout (core.money).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from core.money import money

ENTER_PERM = 'procurement_create_po'
APPROVE_PERM = 'procurement_approve_pr'
OVERRIDE_PERM = 'billing_approve_invoices'
BILLABLE_PO_STATES = ('sent', 'acknowledged', 'partial', 'received')
MAX_AMOUNT = Decimal('9999999999.99')


class BillError(Exception):
    """The bill cannot be saved, approved or pushed as asked. Safe to show."""


@dataclass
class LineInput:
    description: str
    quantity: Decimal
    unit_price: Decimal
    po_line: object = None
    receipt_line: object = None
    sku: str = ''
    gl_account_code: str = ''


@dataclass
class BillInput:
    vendor_invoice_number: str
    bill_date: date
    due_date: date | None = None
    tax_amount: Decimal = Decimal('0.00')
    shipping_amount: Decimal = Decimal('0.00')
    notes: str = ''
    lines: list = field(default_factory=list)


# --- permissions ---------------------------------------------------------------------

def can(user, organization, perm):
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    if not (user and user.is_authenticated and (user.is_superuser or is_msp_staff(user))):
        return False
    return has_perm_for_org(user, getattr(organization, 'pk', organization), perm)


def _require(user, organization, perm):
    if not can(user, organization, perm):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied(f"You don't have the '{perm}' permission for this organization.")


def _audit(user, bill, description, extra=None, action='update'):
    from audit.models import AuditLog
    AuditLog.log(user=user, action=action, organization=bill.organization,
                 object_type='psa.VendorBill', object_id=bill.pk,
                 object_repr=f'{bill.vendor_name} {bill.vendor_invoice_number}'[:200],
                 description=description[:1000], extra_data={'event': 'vendor_bill', **(extra or {})})


# --- parsing -------------------------------------------------------------------------

def parse_decimal(raw, label, *, allow_blank_zero=True, positive=False):
    text = str(raw if raw is not None else '').strip().replace(',', '')
    if text == '' and allow_blank_zero:
        return Decimal('0.00')
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        raise BillError(f'{label}: enter a number.')
    if not value.is_finite() or value < 0 or value > MAX_AMOUNT:
        raise BillError(f'{label}: enter a number of 0 or more.')
    if positive and value == 0:
        raise BillError(f'{label}: must be more than 0.')
    return value


def parse_date(raw, label, *, required=True):
    text = str(raw or '').strip()
    if not text:
        if required:
            raise BillError(f'{label} is required.')
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise BillError(f'{label}: use YYYY-MM-DD.')


def _po_line_lookup(po):
    return {str(li.pk): li for li in po.line_items.all()}


def _receipt_line(po_line, raw):
    from .models import POReceiptLine
    text = str(raw or '').strip()
    if not text:
        return None
    rl = POReceiptLine.objects.filter(pk=text if text.isdigit() else 0, po_line=po_line).first()
    if rl is None:
        raise BillError('A bill line names a receipt that is not for its purchase order line.')
    return rl


def _line_po_line(po_lines, row, n):
    if not row.get('po_line'):
        return None
    po_line = po_lines.get(str(row['po_line']).strip())
    if po_line is None:
        raise BillError(f'Line {n}: that purchase order line is not on this order.')
    return po_line


def _parse_line(po_lines, row, n):
    po_line = _line_po_line(po_lines, row, n)
    desc = (row.get('description') or '').strip() or (po_line.description if po_line else '')
    if not desc:
        raise BillError(f'Line {n}: a description is required.')
    return LineInput(
        description=desc[:300],
        quantity=parse_decimal(row.get('quantity'), f'Line {n} quantity', allow_blank_zero=False, positive=True),
        unit_price=parse_decimal(row.get('unit_price'), f'Line {n} unit price', allow_blank_zero=False),
        po_line=po_line,
        receipt_line=_receipt_line(po_line, row.get('receipt_line')) if po_line else None,
        sku=(row.get('sku') or getattr(po_line, 'sku', '') or '')[:80],
        gl_account_code=(row.get('gl_account_code') or '').strip()[:40],
    )


def _rows_from_post(data):
    cols = {k: data.getlist(f'li_{k}') for k in ('po_line', 'description', 'sku', 'quantity', 'unit_price',
                                                  'gl_account_code', 'receipt_line')}
    n = len(cols['quantity'])
    if any(len(v) not in (0, n) for v in cols.values()):
        raise BillError('The bill lines did not line up; nothing was saved.')
    rows = []
    for i in range(n):
        row = {k: (v[i] if v else '') for k, v in cols.items()}
        if _is_zero(row['quantity']):
            continue  # a pre-filled line with nothing received yet, or an empty extra row
        rows.append(row)
    return rows


def _is_zero(raw):
    text = str(raw or '').strip()
    if not text:
        return True
    try:
        return Decimal(text.replace(',', '')) == 0
    except (InvalidOperation, ValueError):
        return False


def parse_bill(po, data) -> BillInput:
    """BillInput from a posted bill form; raises BillError naming the field."""
    number = (data.get('vendor_invoice_number') or '').strip()[:80]
    if not number:
        raise BillError("The vendor's invoice number is required.")
    po_lines = _po_line_lookup(po)
    lines = [_parse_line(po_lines, row, i + 1) for i, row in enumerate(_rows_from_post(data))]
    if not lines:
        raise BillError('A bill needs at least one line.')
    return BillInput(
        vendor_invoice_number=number,
        bill_date=parse_date(data.get('bill_date'), 'Bill date'),
        due_date=parse_date(data.get('due_date'), 'Due date', required=False),
        tax_amount=money(parse_decimal(data.get('tax_amount'), 'Tax')),
        shipping_amount=money(parse_decimal(data.get('shipping_amount'), 'Shipping')),
        notes=(data.get('notes') or '').strip()[:4000],
        lines=lines,
    )


# --- saving --------------------------------------------------------------------------

def _check_duplicate(po, number, exclude_pk=None):
    from .models import VendorBill
    qs = (VendorBill.objects.filter(organization=po.organization, vendor_name__iexact=po.vendor_name,
                                    vendor_invoice_number__iexact=number)
          .exclude(status='void'))
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise BillError(f'{po.vendor_name} invoice {number} is already entered. Void that bill first '
                        'if it was entered by mistake.')


def _write_lines(bill, lines):
    from .models import VendorBillLine
    bill.lines.all().delete()
    for i, li in enumerate(lines):
        VendorBillLine.objects.create(
            bill=bill, po_line=li.po_line, receipt_line=li.receipt_line, description=li.description,
            sku=li.sku, quantity=li.quantity, unit_price=money(li.unit_price),
            gl_account_code=li.gl_account_code, sort_order=i)


def save_bill(po, data: BillInput, user, *, bill=None, source='manual', distributor_order=None):
    """Create (bill=None) or replace a draft bill. Checks the match and
    returns the bill. Raises BillError / PermissionDenied."""
    from .models import PurchaseOrder, VendorBill
    _require(user, po.organization, ENTER_PERM)
    if po.status not in BILLABLE_PO_STATES:
        raise BillError(f'{po.po_number} is {po.get_status_display().lower()}; it cannot be billed.')
    with transaction.atomic():
        PurchaseOrder.objects.select_for_update().filter(pk=po.pk).first()  # one entry at a time per order
        if bill is not None:
            bill = VendorBill.objects.select_for_update().get(pk=bill.pk)
            if bill.status != 'draft':
                raise BillError('Only a draft bill can be changed.')
        _check_duplicate(po, data.vendor_invoice_number, exclude_pk=getattr(bill, 'pk', None))
        created = bill is None
        if created:
            bill = VendorBill(organization=po.organization, po=po, vendor=po.vendor, vendor_name=po.vendor_name,
                              currency=po.currency, created_by=user, source=source,
                              distributor_order=distributor_order)
        for attr in ('vendor_invoice_number', 'bill_date', 'due_date', 'tax_amount', 'shipping_amount', 'notes'):
            setattr(bill, attr, getattr(data, attr))
        bill.save()
        _write_lines(bill, data.lines)
        bill.recompute_totals()
        bill.save()
        check_match(bill)
        _audit(user, bill, f'{"Entered" if created else "Changed"} vendor bill {bill.vendor_invoice_number} '
                           f'for {po.po_number}: total {bill.total}, {bill.get_match_status_display().lower()}',
               {'po': po.pk, 'total': str(bill.total), 'match': bill.match_status, 'source': bill.source},
               action='create' if created else 'update')
    return bill


# --- three-way match -----------------------------------------------------------------

@dataclass(frozen=True)
class Tolerance:
    price_pct: Decimal
    price_amount: Decimal
    qty_pct: Decimal

    def price_ok(self, billed, ordered):
        allowed = max(ordered * self.price_pct / Decimal(100), self.price_amount)
        return abs(billed - ordered) <= allowed

    def qty_limit(self, base):
        return base + base * self.qty_pct / Decimal(100)


def tolerance():
    from core.models import SystemSetting
    ss = SystemSetting.get_settings()
    return Tolerance(price_pct=Decimal(str(ss.vendor_bill_price_tolerance_pct or 0)),
                     price_amount=Decimal(str(ss.vendor_bill_price_tolerance_amount or 0)),
                     qty_pct=Decimal(str(ss.vendor_bill_qty_tolerance_pct or 0)))


def billed_quantity(po_line):
    """Quantity billed for a purchase order line on every bill that is not void."""
    from django.db.models import Sum

    from .models import VendorBillLine
    total = (VendorBillLine.objects.filter(po_line=po_line).exclude(bill__status='void')
             .aggregate(n=Sum('quantity'))['n'])
    return total or Decimal(0)


def _line_problems(bill, li, tol):
    where = f'"{li.description[:60]}"'
    if li.po_line_id is None:
        return [{'line': li.pk, 'kind': 'not_on_po', 'message': f'{where} is not on {bill.po.po_number}.'}]
    po_line = li.po_line
    out = []
    if not tol.price_ok(li.unit_price, po_line.unit_price):
        out.append({'line': li.pk, 'kind': 'price',
                    'message': f'{where}: billed {li.unit_price} a unit, ordered at {po_line.unit_price}.'})
    billed = billed_quantity(po_line)
    received = po_line.received_quantity or Decimal(0)
    if billed > tol.qty_limit(received):
        out.append({'line': li.pk, 'kind': 'quantity_received',
                    'message': f'{where}: {billed} billed in all, {received} received.'})
    if billed > tol.qty_limit(po_line.quantity or Decimal(0)):
        out.append({'line': li.pk, 'kind': 'quantity_ordered',
                    'message': f'{where}: {billed} billed in all, {po_line.quantity} ordered.'})
    return out


def match_problems(bill, tol=None):
    """The three-way match of `bill`: a list of {line, kind, message}; empty
    when everything matches within tolerance."""
    tol = tol or tolerance()
    problems = []
    for li in bill.lines.select_related('po_line'):
        problems.extend(_line_problems(bill, li, tol))
    if not problems and not bill.lines.exists():
        problems.append({'line': None, 'kind': 'empty', 'message': 'The bill has no lines.'})
    return problems


def check_match(bill):
    problems = match_problems(bill)
    bill.match_problems = problems
    bill.match_status = 'mismatch' if problems else 'matched'
    bill.match_checked_at = timezone.now()
    bill.save(update_fields=['match_problems', 'match_status', 'match_checked_at', 'updated_at'])
    return problems


# --- approval, void, push ------------------------------------------------------------

def _locked_draft(bill):
    from .models import VendorBill
    locked = VendorBill.objects.select_for_update().select_related('po', 'organization').get(pk=bill.pk)
    if locked.status != 'draft':
        raise BillError(f'The bill is {locked.get_status_display().lower()}; only a draft can be approved.')
    return locked


def _approve_mismatch(bill, user, reason, problems):
    if not can(user, bill.organization, OVERRIDE_PERM):
        raise BillError('This bill does not match the purchase order and receipts. Approving it anyway needs '
                        f"the '{OVERRIDE_PERM}' permission and a reason.")
    if not reason:
        raise BillError('This bill does not match the purchase order and receipts: give the reason it is '
                        'approved anyway.')
    bill.override_reason = reason
    return f'Approved vendor bill {bill.vendor_invoice_number} despite {len(problems)} mismatch(es): {reason}'


def approve_bill(bill, user, *, reason=''):
    """Approve a draft bill (see module doc). Returns the bill."""
    _require(user, bill.organization, APPROVE_PERM)
    reason = (reason or '').strip()[:2000]
    with transaction.atomic():
        bill = _locked_draft(bill)
        problems = check_match(bill)
        if problems:
            description = _approve_mismatch(bill, user, reason, problems)
        else:
            description = f'Approved vendor bill {bill.vendor_invoice_number} (matched)'
        bill.status, bill.approved_by, bill.approved_at = 'approved', user, timezone.now()
        bill.save(update_fields=['status', 'approved_by', 'approved_at', 'override_reason', 'updated_at'])
        _audit(user, bill, description, {'match': bill.match_status, 'override': bool(problems),
                                         'problems': [p['message'] for p in problems][:20], 'reason': reason})
    return bill


def void_bill(bill, user, *, reason=''):
    """Void a draft, or an approved bill that is not in the accounting system.
    Credit applied to it is released back to its return."""
    from .models import VendorBill
    _require(user, bill.organization, ENTER_PERM)
    reason = (reason or '').strip()[:2000]
    if not reason:
        raise BillError('Give the reason the bill is voided.')
    with transaction.atomic():
        bill = VendorBill.objects.select_for_update().get(pk=bill.pk)
        if bill.status == 'void':
            raise BillError('The bill is already void.')
        if bill.accounting_external_id or _open_push(bill):
            raise BillError('The bill is in (or on its way to) the accounting system; void it there and '
                            'record the correction there.')
        released = list(bill.credit_applications.values_list('rma__rma_number', 'amount'))
        bill.credit_applications.all().delete()
        bill.status = 'void'
        bill.recompute_totals()
        bill.save()
        _audit(user, bill, f'Voided vendor bill {bill.vendor_invoice_number}: {reason}',
               {'reason': reason, 'released_credit': [[n, str(a)] for n, a in released]})
    return bill


def _open_push(bill):
    from integrations.models import AccountingSyncJob
    return AccountingSyncJob.objects.filter(
        kind=AccountingSyncJob.KIND_PUSH_VENDOR_BILL, source_type='psa.VendorBill', source_id=str(bill.pk),
        state__in=AccountingSyncJob.OPEN_STATES + (AccountingSyncJob.STATE_SUCCEEDED,)).exists()


def push_job(bill):
    from integrations.models import AccountingSyncJob
    return (AccountingSyncJob.objects.filter(kind=AccountingSyncJob.KIND_PUSH_VENDOR_BILL,
                                             source_type='psa.VendorBill', source_id=str(bill.pk))
            .order_by('-pk').first())


def queue_push(bill, user):
    """Queue the accounting push of an approved bill; returns (job, created).
    A second call returns the job already queued."""
    from integrations.ownership import accounting_connection_for
    from integrations.services.accounting_queue import enqueue_vendor_bill_push
    _require(user, bill.organization, APPROVE_PERM)
    if bill.status != 'approved':
        raise BillError('Only an approved bill is sent to the accounting system.')
    existing = push_job(bill)
    if existing is not None:  # one push per bill: a failed one is retried from the accounting queue
        return existing, False
    conn = accounting_connection_for(bill.organization, platform_fallback=True)
    if conn is None:
        raise BillError('No active accounting connection with live push enabled.')
    job = enqueue_vendor_bill_push(bill, conn, user=user)
    _audit(user, bill, f'Queued vendor bill {bill.vendor_invoice_number} for {conn.name}',
           {'job': job.pk, 'connection': conn.name})
    return job, True


# --- distributor invoice data ----------------------------------------------------------

def _match_po_line(po_lines, sku):
    sku = (sku or '').strip().lower()
    if not sku:
        return None
    return next((li for li in po_lines if (li.sku or '').strip().lower() == sku), None)


def _distributor_line(po_lines, row, n):
    po_line = _match_po_line(po_lines, row.get('sku'))
    description = row.get('description') or getattr(po_line, 'description', '') or row.get('sku') or f'Line {n}'
    return LineInput(
        description=description[:300],
        quantity=parse_decimal(row.get('quantity'), f'Invoice line {n} quantity', positive=True),
        unit_price=parse_decimal(row.get('unit_price'), f'Invoice line {n} unit price'),
        po_line=po_line, sku=(row.get('sku') or '')[:80])


def bill_input_from_distributor(po, data) -> BillInput:
    """BillInput from a provider's normalised invoice data (get_invoice)."""
    po_lines = list(po.line_items.all())
    lines = [_distributor_line(po_lines, row, n) for n, row in enumerate(data.get('lines') or [], start=1)]
    if not lines:
        raise BillError('The distributor returned no invoice lines.')
    return BillInput(
        vendor_invoice_number=str(data.get('invoice_number') or '')[:80],
        bill_date=parse_date(data.get('invoice_date'), 'Invoice date', required=False) or timezone.localdate(),
        due_date=parse_date(data.get('due_date'), 'Due date', required=False),
        tax_amount=money(parse_decimal(data.get('tax'), 'Tax')),
        shipping_amount=money(parse_decimal(data.get('shipping'), 'Shipping')),
        lines=lines)


def _invoice_provider(order):
    from integrations.providers.distributors import get_distributor_provider
    conn = order.connection
    if conn is None or not conn.is_active:
        raise BillError('That distributor connection is gone or inactive.')
    provider = get_distributor_provider(conn)
    if provider is None:
        raise BillError(f'{conn.get_provider_type_display()} has no adapter.')
    return provider


def _fetch_invoice(provider, invoice_number):
    try:
        data = provider.get_invoice(invoice_number)
    except Exception as exc:  # noqa: BLE001 - provider bug or auth failure: show the class only
        raise BillError(f'The distributor call failed ({exc.__class__.__name__}).')
    if not isinstance(data, dict):
        raise BillError('The distributor returned an unexpected response.')
    if data.get('error'):
        raise BillError(str(data['error']))
    return data


def import_from_distributor(po, order, invoice_number, user):
    """73.7: a draft bill from the distributor's invoice data for one of the
    order's distributor submissions. Reads only; the bill is checked like any
    other. Raises BillError when the distributor supplies nothing usable."""
    _require(user, po.organization, ENTER_PERM)
    invoice_number = (invoice_number or '').strip()[:80]
    if not invoice_number:
        raise BillError("Enter the distributor's invoice number to import.")
    data = _fetch_invoice(_invoice_provider(order), invoice_number)
    data = {**data, 'invoice_number': data.get('invoice_number') or invoice_number}
    return save_bill(po, bill_input_from_distributor(po, data), user, source='distributor',
                     distributor_order=order)
