"""Deposits, payment schedules and partial billing (roadmap 104.2).

A quote or project has a payment schedule of psa.BillingScheduleItem rows:

* deposit - a fixed amount or a percentage of the agreed price before tax,
  billed on a deposit invoice of its own. The deposit invoice's line is not
  taxed and carries `provenance.revenue_treatment = "liability"` and the
  deposit liability account code (Settings -> Billing) as its accounting
  account, so a provider that maps per-line accounts records a liability,
  not income. A paid deposit is applied to a later invoice as a negative,
  untaxed credit line with the same account code (`apply_deposit`), at most
  once: one DepositApplication per deposit (unique), written under the
  customer's billing lock, and the line is a single-source line checked by
  psa.billing.billed.assert_billed_once. A paid deposit not yet applied can
  be refunded through a credit memo on the deposit invoice
  (Invoice.create_credit_memo); returning the money itself goes through the
  payment provider's refund path, outside this module.
* installment - a part of the price billed on its due date or milestone.
  The final project invoice bills only what remains of the fixed fee.

`project_balance(project)` is the single computation of contract value
(fixed fee or milestone total + approved change orders), billed to date and
the remaining balance before tax.

Limits: the accounting push sends the account code per line; providers or
connections that ignore line account codes post deposits as ordinary
income, and the liability treatment then has to be made in the accounting
system. Payments are never submitted to providers from here.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.money import money, quantize_cents

MAX_AMOUNT = Decimal('99999999.99')
HUNDRED = Decimal(100)
LIABILITY = 'liability'


class DepositError(ValueError):
    """The action is not possible; the message is for the user."""


def _audit(actor, client_org, obj_type, obj_id, obj_repr, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(user=actor if getattr(actor, 'pk', None) else None, action='update', organization=client_org,
                 object_type=obj_type, object_id=obj_id, object_repr=str(obj_repr)[:255],
                 description=description[:500], extra_data=extra or {})


def parse_amount(raw, label='amount'):
    if raw is None or not str(raw).strip():
        return None
    try:
        v = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise DepositError(f'Enter the {label} as a number.')
    if not v.is_finite() or v <= 0 or v > MAX_AMOUNT:
        raise DepositError(f'The {label} must be more than zero.')
    return quantize_cents(v)


def liability_account() -> str:
    from core.models import SystemSetting
    return (getattr(SystemSetting.get_settings(), 'deposit_liability_account_code', '') or '').strip()


# --- base amounts ------------------------------------------------------------------

def project_base(project):
    """The agreed price before change orders, or None when it has none
    (time and materials)."""
    if project.billing_type == project.BILLING_FIXED_FEE and project.fixed_fee_amount:
        return money(project.fixed_fee_amount)
    if project.billing_type == project.BILLING_MILESTONE:
        total = sum((money(m.billing_amount) for m in project.tasks.filter(is_milestone=True, billing_amount__isnull=False)),
                    Decimal('0.00'))
        return total or None
    return None


def owner_base(*, quote=None, project=None):
    if project is not None:
        base = project_base(project)
        if base is None and quote is None:
            q = project.source_quotes.filter(status='accepted').first()
            base = money(q.subtotal) if q is not None else None
        if base is not None:
            return base + approved_change_total(project)
    if quote is not None:
        return money(quote.subtotal)
    return None


def approved_change_total(project) -> Decimal:
    from psa.models import ChangeOrder
    return sum((money(co.amount) for co in ChangeOrder.objects.filter(project=project, status='approved')),
               Decimal('0.00'))


# --- schedule ---------------------------------------------------------------------------

def _scheduled_total(quote, project):
    from psa.models import BillingScheduleItem
    qs = BillingScheduleItem.objects.filter(cancelled_at__isnull=True, refunded_at__isnull=True)
    qs = qs.filter(project=project) if project is not None else qs.filter(quote=quote)
    return sum((money(i.amount) for i in qs), Decimal('0.00'))


def _resolve_amount(base, amount, percent):
    if (amount is None) == (percent is None):
        raise DepositError('Enter either an amount or a percentage.')
    if percent is not None:
        if percent > HUNDRED:
            raise DepositError('A percentage is at most 100.')
        if base is None:
            raise DepositError('This has no agreed price to take a percentage of; enter an amount.')
        return quantize_cents(base * percent / HUNDRED)
    return amount


@transaction.atomic
def _check_owner(kind, quote, project, milestone):
    from psa.models import BillingScheduleItem
    owner = project or quote
    if owner is None:
        raise DepositError('A schedule belongs to a quote or a project.')
    if kind not in (BillingScheduleItem.DEPOSIT, BillingScheduleItem.INSTALLMENT):
        raise DepositError('Choose deposit or installment.')
    if owner.client_org is None:
        raise DepositError('An internal project has no customer to bill.')
    if milestone is not None and (project is None or milestone.project_id != project.pk):
        raise DepositError('That milestone belongs to another project.')
    return owner


def _checked_amount(quote, project, amount, percent):
    base = owner_base(quote=quote, project=project)
    value = _resolve_amount(base, amount, percent)
    if value <= 0:
        raise DepositError('The amount must be more than zero.')
    if base is not None and _scheduled_total(quote, project) + value > base:
        raise DepositError(f'The schedule would exceed the agreed price of {base}.')
    return base, value


def add_item(*, kind, label, user, quote=None, project=None, amount=None, percent=None, due_date=None,
             milestone=None):
    """Add a deposit or installment to a quote's or project's schedule."""
    from psa.billing.billed import lock_customer
    from psa.models import BillingScheduleItem
    owner = _check_owner(kind, quote, project, milestone)
    client = owner.client_org
    lock_customer(client)
    base, value = _checked_amount(quote, project, amount, percent)
    seq = (BillingScheduleItem.objects.filter(quote=quote, project=project).count() + 1)
    item = BillingScheduleItem.objects.create(
        organization=owner.organization, client_org=client, quote=quote, project=project, kind=kind,
        sequence=seq, label=(label or kind.title()).strip()[:200], percent=percent,
        base_amount=base if percent is not None else None, amount=value, due_date=due_date, milestone=milestone,
        created_by=user if getattr(user, 'pk', None) else None)
    _audit(user, client, 'psa.BillingScheduleItem', item.pk, item,
           f'{item.get_kind_display()} "{item.label}" of {value} added to the payment schedule of {owner}',
           {'percent': str(percent) if percent is not None else None, 'base': str(base) if base else None})
    return item


def _line_fields(item):
    deposit = item.is_deposit
    return {
        'description': f'{"Deposit" if deposit else "Installment"}: {item.label}'[:300],
        'quantity': Decimal(1), 'unit_price': money(item.amount), 'is_taxable': not deposit,
        'source': item.kind, 'source_id': str(item.pk),
        'gl_account_code': liability_account() if deposit else '',
        'provenance': {'schedule_item': item.pk, 'kind': item.kind,
                       'revenue_treatment': LIABILITY if deposit else 'revenue'},
    }


@transaction.atomic
def invoice_item(item, user):
    """(invoice, created): the draft invoice for a deposit or installment."""
    from psa.billing.billed import assert_billed_once, lock_customer
    from psa.models import BillingScheduleItem, Invoice, InvoiceLineItem
    lock_customer(item.client_org)
    item = BillingScheduleItem.objects.select_for_update().get(pk=item.pk)
    if item.live_invoice is not None:
        return item.invoice, False
    if item.cancelled_at or item.refunded_at:
        raise DepositError('This schedule entry is cancelled or refunded.')
    tax_rate = item.quote.tax_rate if (item.quote_id and not item.is_deposit) else 0
    owner = item.project or item.quote
    inv = Invoice.objects.create(
        organization=item.organization, client_org=item.client_org, project=item.project,
        source_quote=item.quote, title=f'{owner}: {item.label}'[:300], status='draft',
        invoice_date=timezone.localdate(), due_date=item.due_date, tax_rate=tax_rate,
        created_by=user if getattr(user, 'pk', None) else None)
    InvoiceLineItem.objects.create(invoice=inv, sort_order=0, **_line_fields(item))
    inv.recompute_totals()
    assert_billed_once(inv)
    BillingScheduleItem.objects.filter(pk=item.pk).update(invoice=inv)
    _audit(user, item.client_org, 'psa.Invoice', inv.pk, inv.invoice_number,
           f'Draft {item.get_kind_display().lower()} invoice {inv.invoice_number} for "{item.label}" ({item.amount})',
           {'schedule_item': item.pk, 'revenue_treatment': LIABILITY if item.is_deposit else 'revenue'})
    return inv, True


def _check_apply(item, invoice):
    if not item.is_deposit:
        raise DepositError('Only a deposit is applied to an invoice.')
    if item.refunded_at or item.cancelled_at:
        raise DepositError('This deposit was refunded or cancelled.')
    if invoice.client_org_id != item.client_org_id:
        raise DepositError('The invoice is for another customer.')
    if invoice.is_credit_memo or invoice.status != 'draft':
        raise DepositError('A deposit is applied to a draft invoice only.')
    if item.invoice_id == invoice.pk:
        raise DepositError('A deposit cannot be applied to its own invoice.')
    paid = item.amount_paid
    if paid <= 0:
        raise DepositError('The deposit has not been paid yet.')
    if money(invoice.subtotal) < paid:
        raise DepositError(f'The invoice subtotal ({invoice.subtotal}) is less than the deposit ({paid}); apply '
                           'it to a larger invoice.')
    return paid


@transaction.atomic
def apply_deposit(item, invoice, user):
    """Apply a paid deposit to a draft invoice as a credit line. Returns the
    DepositApplication. Refused when it was applied before (any invoice)."""
    from psa.billing.billed import assert_billed_once, lock_customer
    from psa.models import (
        BillingScheduleItem,
        DepositApplication,
        Invoice,
        InvoiceLineItem,
    )
    lock_customer(item.client_org)
    item = BillingScheduleItem.objects.select_for_update().get(pk=item.pk)
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if DepositApplication.objects.filter(schedule_item=item).exists():
        raise DepositError('This deposit has already been applied.')
    paid = _check_apply(item, invoice)
    line = InvoiceLineItem.objects.create(
        invoice=invoice, sort_order=invoice.line_items.count(), description=f'Deposit applied: {item.label}'[:300],
        quantity=Decimal(1), unit_price=-paid, is_taxable=False, source='deposit_applied', source_id=str(item.pk),
        gl_account_code=liability_account(),
        provenance={'schedule_item': item.pk, 'deposit_invoice': item.invoice_id, 'revenue_treatment': LIABILITY})
    try:
        with transaction.atomic():
            app = DepositApplication.objects.create(schedule_item=item, invoice=invoice, invoice_line=line,
                                                    amount=paid,
                                                    applied_by=user if getattr(user, 'pk', None) else None)
    except IntegrityError:
        raise DepositError('This deposit has already been applied.')
    assert_billed_once(invoice)
    invoice.recompute_totals()
    _audit(user, item.client_org, 'psa.Invoice', invoice.pk, invoice.invoice_number,
           f'Deposit "{item.label}" ({paid}) applied to {invoice.invoice_number}',
           {'schedule_item': item.pk, 'amount': str(paid)})
    return app


@transaction.atomic
def refund_deposit(item, user, reason=''):
    """Credit memo for a paid, unapplied deposit. Returns the memo."""
    from psa.billing.billed import lock_customer
    from psa.models import BillingScheduleItem, DepositApplication
    lock_customer(item.client_org)
    item = BillingScheduleItem.objects.select_for_update().get(pk=item.pk)
    if not item.is_deposit:
        raise DepositError('Only a deposit is refunded here.')
    if item.refunded_at:
        raise DepositError('This deposit was already refunded.')
    if DepositApplication.objects.filter(schedule_item=item).exists():
        raise DepositError('This deposit was applied to an invoice; credit that invoice instead.')
    paid = item.amount_paid
    if paid <= 0:
        raise DepositError('Nothing was paid on this deposit; void its invoice instead.')
    memo = item.invoice.create_credit_memo(user=user, reason=f'Deposit refund: {reason}'.strip()[:500],
                                           amount=paid)
    memo.line_items.update(gl_account_code=liability_account(), is_taxable=False)
    memo.recompute_totals()
    BillingScheduleItem.objects.filter(pk=item.pk).update(refund_memo=memo, refunded_at=timezone.now())
    _audit(user, item.client_org, 'psa.Invoice', memo.pk, memo.invoice_number,
           f'Deposit "{item.label}" ({paid}) refunded by credit memo {memo.invoice_number}',
           {'schedule_item': item.pk, 'reason': reason[:300]})
    return memo


@transaction.atomic
def cancel_item(item, user):
    from psa.models import BillingScheduleItem
    item = BillingScheduleItem.objects.select_for_update().get(pk=item.pk)
    if item.live_invoice is not None:
        raise DepositError('This entry is invoiced; void or credit the invoice instead.')
    BillingScheduleItem.objects.filter(pk=item.pk).update(cancelled_at=timezone.now())
    _audit(user, item.client_org, 'psa.BillingScheduleItem', item.pk, item, f'Schedule entry "{item.label}" cancelled')


# --- project invoice integration ---------------------------------------------------------

def billed_installments(project) -> Decimal:
    from psa.models import BillingScheduleItem
    return sum((money(i.amount) for i in BillingScheduleItem.objects.filter(
        project=project, kind=BillingScheduleItem.INSTALLMENT).select_related('invoice') if i.live_invoice),
        Decimal('0.00'))


def unbilled_change_orders(project):
    from psa.billing.billed import live_lines
    from psa.models import ChangeOrder
    billed = set(live_lines('change_order').values_list('source_id', flat=True))
    return [co for co in ChangeOrder.objects.filter(project=project, status='approved').order_by('effective_date', 'pk')
            if str(co.pk) not in billed]


def change_order_lines(project):
    return [{'description': f'Change order {co.number}: {co.title}'[:300], 'quantity': Decimal(1),
             'unit_price': money(co.amount), 'source': 'change_order', 'source_id': str(co.pk),
             'provenance': {'change_order': co.pk, 'revision': co.revision, 'content_hash': co.decided_content_hash}}
            for co in unbilled_change_orders(project)]


def unapplied_paid_deposits(project):
    from psa.models import BillingScheduleItem, DepositApplication
    applied = set(DepositApplication.objects.values_list('schedule_item_id', flat=True))
    return [i for i in BillingScheduleItem.objects.filter(project=project, kind=BillingScheduleItem.DEPOSIT,
                                                          cancelled_at__isnull=True, refunded_at__isnull=True)
            .select_related('invoice') if i.pk not in applied and i.amount_paid > 0]


def apply_project_deposits(project, invoice, user):
    """Apply every paid, unapplied deposit of the project (final invoice).
    A deposit larger than what is left on the invoice stays unapplied."""
    done = []
    for item in unapplied_paid_deposits(project):
        invoice.refresh_from_db()
        try:
            done.append(apply_deposit(item, invoice, user))
        except DepositError:
            continue
    return done


def _project_lines_billed(project) -> Decimal:
    from psa.billing.billed import live_lines
    total = Decimal('0.00')
    for li in live_lines().filter(invoice__project=project).exclude(source__in=('deposit', 'installment')):
        if (li.source in ('change_order', 'deposit_applied')
                or (li.source == 'manual' and li.source_id.startswith(('fixed_fee:', 'milestone:')))):
            total += li.line_total
    return total


def project_balance(project) -> dict:
    """Contract value, billed to date and remaining balance before tax."""
    from psa.models import BillingScheduleItem
    base = project_base(project)
    changes = approved_change_total(project)
    items = list(BillingScheduleItem.objects.filter(project=project).select_related('invoice', 'refund_memo'))
    schedule_billed = sum((money(i.live_invoice.subtotal) for i in items if i.live_invoice), Decimal('0.00'))
    refunded = sum((-money(i.refund_memo.subtotal) for i in items if i.refund_memo_id), Decimal('0.00'))
    deposits_received = sum((i.amount_paid for i in items if i.is_deposit and not i.refunded_at), Decimal('0.00'))
    billed = schedule_billed - refunded + _project_lines_billed(project)
    value = (base + changes) if base is not None else None
    return {'base': base, 'change_orders': changes, 'contract_value': value, 'billed': billed,
            'deposits_received': deposits_received,
            'remaining_before_tax': (value - billed) if value is not None else None, 'items': items}
