"""Roadmap 153.31: characterization tests for the financial calculations.

These pin what every money calculation returns TODAY, so the refactoring in
Phase 153 (one shared line-total helper, 153.30) and any later change can be
proved byte-identical, and so every behaviour change is a deliberate, visible
edit to this file. A test here that pins a questionable result says so in its
docstring and names the register row in docs/optimization/FINANCIAL.md.

Covered calculations (rule in brackets; HU = quantize to 0.01 ROUND_HALF_UP):
  A  QuoteLineItem / InvoiceLineItem.line_total            [HU, invalid -> 0.00]
  B  Quote / Invoice.recompute_totals (subtotal, tax, total, payments, status)
  C  Invoice.balance / credited_amount / net_balance_due, create_credit_memo
  D  ContractBundleItem.line_total, Contract.bundled_subtotal,
     bundle_period_total, base_recurring_amount, bundle_period_lines
  E  PurchaseRequisition / PurchaseOrder line_total + recompute_totals
  F  rounding helpers: tax._money, providers.tax.base.money, _q2 (pricing,
     billing queue, ticket charges), ticket_charges._line_total,
     invoicing.lines_total / _hours2, advisor q2, contracts.content,
     itflow import money, executive _money
  G  payments: Stripe to_minor / from_minor
  H  pricing.resolve_price (fixed, cost + markup, graduated tiers)
  I  accounting push amounts (QuickBooks Online, Xero)
  J  billing integrity reconciliation expected amount
  K  money typed into the payment / charge / expense forms
"""
from datetime import date
from decimal import Decimal as D, InvalidOperation

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from psa.models import (Charge, Contract, ContractBundleItem, Invoice, InvoiceLineItem, Payment,
                        PurchaseOrder, PurchaseOrderLineItem, PurchaseRequisition,
                        PurchaseRequisitionLineItem, Quote, QuoteLineItem)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed

LINE_CLASSES = (QuoteLineItem, InvoiceLineItem)


def _org(slug):
    return Organization.objects.create(name=slug.title(), slug=slug)


def _invoice(org, lines, *, tax_rate='0', status='sent', **kw):
    inv = Invoice.objects.create(organization=org, client_org=org, title='Work', invoice_date=date(2026, 1, 1),
                                 due_date=date(2026, 1, 31), status=status, currency='USD',
                                 tax_rate=D(tax_rate), **kw)
    for qty, price, taxable in lines:
        InvoiceLineItem.objects.create(invoice=inv, description='line', quantity=D(qty), unit_price=D(price),
                                       is_taxable=taxable)
    inv.recompute_totals()
    return inv


# ---------------------------------------------------------------------------
# A  Quote / invoice line totals
# ---------------------------------------------------------------------------

class LineTotalTests(SimpleTestCase):
    """QuoteLineItem.line_total and InvoiceLineItem.line_total: Decimal(str())
    of quantity and unit price, product quantized to the cent ROUND_HALF_UP;
    blank is 0; anything Decimal cannot read gives Decimal('0.00')."""

    CASES = [
        # (quantity, unit_price, expected string)
        ('0.25', '10.10', '2.53'),          # exact half cent: half-up, banker's gave 2.52
        ('1.5', '33.33', '50.00'),          # 49.995
        ('3', '0.335', '1.01'),             # 1.005 (unsaved, 3 places)
        ('1', '0.005', '0.01'),
        ('1', '0.004', '0.00'),
        ('2', '0.0049', '0.01'),            # 0.0098
        ('0', '19.99', '0.00'),
        ('5', '0', '0.00'),
        ('0.333', '3', '1.00'),             # 0.999
        ('-1', '10.005', '-10.01'),         # half-up rounds away from zero
        ('-0.25', '10.10', '-2.53'),        # a credit-memo line
        ('1', '-0.005', '-0.01'),
        ('99999999.99', '99999999.99', '9999999998000000.00'),  # both fields at max_digits
        ('1', '12345678.995', '12345679.00'),
    ]

    def test_cases(self):
        for cls in LINE_CLASSES:
            for qty, price, expected in self.CASES:
                with self.subTest(cls=cls.__name__, qty=qty, price=price):
                    li = cls(quantity=D(qty), unit_price=D(price))
                    self.assertEqual(str(li.line_total), expected)
                    self.assertIsInstance(li.line_total, D)

    def test_blank_and_invalid(self):
        for cls in LINE_CLASSES:
            for qty, price in ((None, D('5')), (D('2'), None), (None, None), ('', ''), ('abc', '1'),
                               ('1', 'x'), ([], '1')):
                with self.subTest(cls=cls.__name__, qty=qty, price=price):
                    li = cls(quantity=qty, unit_price=price)
                    self.assertEqual(str(li.line_total), '0.00')

    def test_non_finite_and_float_inputs(self):
        for cls in LINE_CLASSES:
            with self.subTest(cls=cls.__name__):
                # float goes through str(): 0.1 is read as '0.1', not its binary value
                self.assertEqual(str(cls(quantity=3, unit_price=0.1).line_total), '0.30')
                self.assertEqual(str(cls(quantity=1.005, unit_price=1).line_total), '1.01')
                # 'NaN' parses and a quiet NaN quantizes to NaN: returned as is.
                # Only reachable on an unsaved line (DecimalField refuses NaN on save).
                self.assertTrue(cls(quantity='NaN', unit_price='1').line_total.is_nan())
                # 'Infinity' parses; quantize then raises outside the try
                with self.assertRaises(InvalidOperation):
                    cls(quantity='Infinity', unit_price='1').line_total


class StoredLineTotalTests(TestCase):
    """Historical rows: a line saved and read back gives the same total."""

    def test_saved_lines_read_back_identically(self):
        org = _org('fc-stored')
        inv = _invoice(org, [('0.25', '10.10', False), ('1.50', '33.33', False), ('-1', '0.01', False)])
        q = Quote.objects.create(organization=org, client_org=org, title='Q', tax_rate=D('0'))
        QuoteLineItem.objects.create(quote=q, description='x', quantity=D('0.25'), unit_price=D('10.10'))
        totals = [str(li.line_total) for li in InvoiceLineItem.objects.filter(invoice=inv).order_by('pk')]
        self.assertEqual(totals, ['2.53', '50.00', '-0.01'])
        self.assertEqual(str(QuoteLineItem.objects.get(quote=q).line_total), '2.53')


# ---------------------------------------------------------------------------
# B / C  Document totals, payments, credits
# ---------------------------------------------------------------------------

class InvoiceTotalsTests(TestCase):

    def setUp(self):
        self.org = _org('fc-inv')

    def test_mixed_taxable_lines(self):
        inv = _invoice(self.org, [('1', '100', True), ('1', '50', False)], tax_rate='0.0825')
        self.assertEqual((inv.subtotal, inv.tax_amount, inv.total), (D('150'), D('8.25'), D('158.25')))
        inv.refresh_from_db()
        self.assertEqual((str(inv.subtotal), str(inv.tax_amount), str(inv.total)), ('150.00', '8.25', '158.25'))

    def test_tax_rounds_half_up_on_the_taxable_sum(self):
        # tax is rate x (sum of rounded taxable lines), rounded once
        inv = _invoice(self.org, [('1', '5.05', True), ('1', '5.05', True)], tax_rate='0.25')
        self.assertEqual(inv.tax_amount, D('2.53'))     # 10.10 x 0.25 = 2.525
        self.assertEqual(inv.total, D('12.63'))

    def test_zero_blank_and_negative(self):
        inv = _invoice(self.org, [], tax_rate='0')
        self.assertEqual((inv.subtotal, inv.tax_amount, inv.total), (D('0'), D('0.00'), D('0.00')))
        inv = _invoice(self.org, [('1', '100', True), ('-1', '30', True)], tax_rate='0.10')
        self.assertEqual((inv.subtotal, inv.tax_amount, inv.total), (D('70.00'), D('7.00'), D('77.00')))
        inv.tax_rate = None
        inv.recompute_totals()
        self.assertEqual(inv.tax_amount, D('0.00'))

    def test_payments_and_status(self):
        inv = _invoice(self.org, [('1', '100.00', False)])
        Payment.objects.create(invoice=inv, amount=D('40.00'), paid_on=date(2026, 1, 5))
        inv.refresh_from_db()
        self.assertEqual((inv.amount_paid, inv.status, inv.balance), (D('40.00'), 'partial', D('60.00')))
        Payment.objects.create(invoice=inv, amount=D('60.00'), paid_on=date(2026, 1, 6))
        inv.refresh_from_db()
        self.assertEqual((inv.status, inv.balance), ('paid', D('0.00')))
        draft = _invoice(self.org, [('1', '10', False)], status='draft')
        Payment.objects.create(invoice=draft, amount=D('10'), paid_on=date(2026, 1, 5))
        draft.refresh_from_db()
        self.assertEqual(draft.status, 'draft')

    def test_full_and_partial_credit_memos(self):
        inv = _invoice(self.org, [('1', '1000.00', True), ('0.25', '10.10', False)], tax_rate='0.10')
        self.assertEqual(inv.total, D('1102.53'))
        memo = inv.create_credit_memo()
        self.assertEqual((memo.subtotal, memo.tax_amount, memo.total), (D('-1002.53'), D('-100.00'), D('-1102.53')))
        inv.refresh_from_db()
        self.assertEqual(inv.credited_amount, D('1102.53'))
        self.assertEqual(inv.net_balance_due, D('0.00'))
        inv2 = _invoice(self.org, [('1', '100.00', False)])
        part = inv2.create_credit_memo(amount='10.005')
        self.assertEqual(part.total, D('-10.01'))       # credit amount rounded half-up
        inv2.refresh_from_db()
        self.assertEqual((inv2.credited_amount, inv2.net_balance_due), (D('10.01'), D('89.99')))


class QuoteTotalsTests(TestCase):

    def test_quote_totals(self):
        org = _org('fc-quote')
        q = Quote.objects.create(organization=org, client_org=org, title='Q', tax_rate=D('0.0825'))
        for qty, price, taxable in (('3', '33.33', True), ('0.25', '10.10', False), ('1', '0.05', True)):
            QuoteLineItem.objects.create(quote=q, description='x', quantity=D(qty), unit_price=D(price),
                                         is_taxable=taxable)
        q.recompute_totals()
        # taxable 99.99 + 0.05 = 100.04 x 0.0825 = 8.2533 -> 8.25
        self.assertEqual((q.subtotal, q.tax_amount, q.total), (D('102.57'), D('8.25'), D('110.82')))


# ---------------------------------------------------------------------------
# D  Contracts: bundle items and recurring amounts
# ---------------------------------------------------------------------------

def _contract(org, **kw):
    kw.setdefault('name', 'Managed')
    kw.setdefault('status', 'active')
    kw.setdefault('contract_type', 'managed_services')
    kw.setdefault('start_date', date(2027, 1, 1))
    kw.setdefault('billing_frequency', 'monthly')
    kw.setdefault('next_billing_date', date(2027, 1, 1))
    return Contract.objects.create(organization=org, client_org=org, **kw)


class ContractBundleTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = _org('fc-bundle')

    def test_bundle_item_line_total_rounds_like_an_invoice_line(self):
        """153.32 (FIN-03, behaviour change): the invoice line rule. Before:
        the unrounded product ('4.9950', '0.0250', int 0 when blank)."""
        self.assertEqual(str(ContractBundleItem(quantity=D('1.50'), unit_price=D('3.33')).line_total), '5.00')
        self.assertEqual(str(ContractBundleItem(quantity=D('0.50'), unit_price=D('0.05')).line_total), '0.03')
        self.assertEqual(str(ContractBundleItem(quantity=None, unit_price=None).line_total), '0.00')
        self.assertEqual(str(ContractBundleItem(quantity=D('2'), unit_price=None).line_total), '0.00')

    def test_bundled_subtotal_against_what_is_billed(self):
        """FIN-03 (fixed in 153.32): the page subtotal is the sum of its rounded
        lines and equals what one period bills. Before: '0.0500' (shown 0.05)."""
        c = _contract(self.org, bill_bundle_items=True)
        for name in ('A', 'B'):
            ContractBundleItem.objects.create(contract=c, name=name, quantity=D('0.50'), unit_price=D('0.05'),
                                              recurring_period='monthly')
        self.assertEqual(str(c.bundled_subtotal()), '0.06')
        self.assertEqual(c.bundle_period_total(), D('0.06'))
        self.assertEqual(c.effective_recurring_amount, D('0.06'))

    def test_bundle_period_total_and_lines(self):
        c = _contract(self.org, bill_bundle_items=True, billing_frequency='quarterly')
        ContractBundleItem.objects.create(contract=c, name='AV', quantity=D('1.50'), unit_price=D('3.33'),
                                          recurring_period='monthly')
        # 1.50 x 3.33 x 3 months = 14.985 -> 14.99
        self.assertEqual(c.bundle_period_total(), D('14.99'))
        lines = c.bundle_period_lines(date(2027, 1, 1))
        self.assertEqual([(ln['quantity'], ln['unit_price']) for ln in lines], [(D('4.50'), D('3.33'))])
        prorated = c.bundle_period_lines(date(2027, 1, 1), proration=0.5)
        # 4.50 x 3.33 x 0.5 = 7.4925 -> 7.49
        self.assertEqual([(ln['quantity'], ln['unit_price']) for ln in prorated], [(D('1'), D('7.49'))])

    def test_base_recurring_amount(self):
        c = Contract(organization=self.org, client_org=self.org, name='R', start_date=date(2026, 1, 1),
                     total_hours=D('0.25'), hourly_rate=D('10.10'))
        self.assertEqual(c.base_recurring_amount, D('2.53'))
        c.recurring_amount = D('99.995')
        self.assertEqual(str(c.base_recurring_amount), '99.995')   # an explicit amount is used as given


# ---------------------------------------------------------------------------
# E  Procurement
# ---------------------------------------------------------------------------

class ProcurementTotalsTests(TestCase):
    """Requisition and purchase order (tax_rate is a percent). FIN-04, fixed:
    lines and tax round to the cent half-up, so the stored value no longer
    depends on how the database rounds. Before: unrounded products ('4.9950',
    tax '0.4120875', PO tax '2.525000' stored by SQLite as 2.52)."""

    def setUp(self):
        self.org = _org('fc-proc')

    def test_line_totals(self):
        for cls in (PurchaseRequisitionLineItem, PurchaseOrderLineItem):
            with self.subTest(cls=cls.__name__):
                self.assertEqual(str(cls(quantity=D('1.50'), unit_price=D('3.33')).line_total), '5.00')
                self.assertEqual(str(cls(quantity=None, unit_price=None).line_total), '0.00')

    def test_requisition_totals_in_memory(self):
        pr = PurchaseRequisition.objects.create(organization=self.org, title='PR', tax_rate=D('8.25'))
        PurchaseRequisitionLineItem.objects.create(requisition=pr, description='x', quantity=D('1.50'),
                                                   unit_price=D('3.33'))
        total = pr.recompute_totals()
        self.assertEqual((str(pr.subtotal), str(pr.tax_amount), str(total)),
                         ('5.00', '0.41', '5.41'))

    def test_purchase_order_totals_in_memory_and_stored(self):
        po = PurchaseOrder.objects.create(organization=self.org, title='PO', vendor_name='V',
                                          tax_rate=D('25.00'), shipping_cost=D('1.00'))
        PurchaseOrderLineItem.objects.create(po=po, description='x', quantity=D('1'), unit_price=D('10.10'))
        po.recompute_totals()
        self.assertEqual((str(po.subtotal), str(po.tax_amount), str(po.total)), ('10.10', '2.53', '13.63'))
        po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])
        po.refresh_from_db()
        self.assertEqual((po.subtotal, po.tax_amount, po.total), (D('10.10'), D('2.53'), D('13.63')))


# ---------------------------------------------------------------------------
# F  Rounding helpers
# ---------------------------------------------------------------------------

class RoundingHelperTests(SimpleTestCase):

    def test_half_up_str_helpers(self):
        """tax.services._money and integrations.providers.tax.base.money:
        Decimal(str(v or '0')) quantized HU; invalid raises InvalidOperation."""
        from integrations.providers.tax.base import money as tax_provider_money
        from tax.services import _money as tax_money
        for fn in (tax_money, tax_provider_money):
            with self.subTest(fn=fn.__module__):
                self.assertEqual(str(fn('2.525')), '2.53')
                self.assertEqual(str(fn(None)), '0.00')
                self.assertEqual(str(fn('')), '0.00')
                self.assertEqual(str(fn(0)), '0.00')
                self.assertEqual(str(fn('-2.525')), '-2.53')
                self.assertEqual(str(fn(2.675)), '2.68')     # str(2.675) == '2.675'
                with self.assertRaises(InvalidOperation):
                    fn('abc')

    def test_q2_helpers(self):
        """_q2 in pricing.services, psa.billing.queue, psa.billing.ticket_charges:
        Decimal(v) (no str()) quantized HU."""
        from pricing.services import _q2 as pricing_q2
        from psa.billing.queue import _q2 as queue_q2
        from psa.billing.ticket_charges import _q2 as tc_q2
        for fn in (pricing_q2, queue_q2, tc_q2):
            with self.subTest(fn=fn.__module__):
                self.assertEqual(str(fn(D('2.525'))), '2.53')
                self.assertEqual(str(fn('2.525')), '2.53')
                self.assertEqual(str(fn(0)), '0.00')
                self.assertEqual(str(fn(D('-0.005'))), '-0.01')
                self.assertEqual(str(fn(2.675)), '2.67')     # a float's binary value: 2.67499...
                with self.assertRaises(TypeError):
                    fn(None)

    def test_ticket_charge_and_invoicing_line_totals(self):
        from psa.billing.invoicing import _hours2, lines_total
        from psa.billing.ticket_charges import _line_total
        self.assertEqual(_line_total({'quantity': '0.25', 'unit_price': '10.10'}), D('2.53'))
        self.assertEqual(_line_total({'quantity': 1.5, 'unit_price': D('33.33')}), D('50.00'))
        self.assertEqual(lines_total([{'quantity': '0.25', 'unit_price': '10.10'},
                                      {'quantity': '0.25', 'unit_price': '10.10'}]), D('5.06'))
        self.assertEqual(lines_total([]), D('0'))
        self.assertEqual([_hours2(m) for m in (0, 1, 7, 15, 20, 61)],
                         [D('0.00'), D('0.02'), D('0.12'), D('0.25'), D('0.33'), D('1.02')])

    def test_report_and_import_helpers(self):
        from advisor.facts import q2
        from contracts.content import line_total, money, totals
        from executive.providers import _money as exec_money
        from imports.migration.itflow import money as itflow_money
        self.assertEqual((q2('2.525'), q2(None)), (D('2.53'), None))
        self.assertEqual(money('2.525'), D('2.53'))
        # FIN-08: no rounding= -> banker's
        self.assertEqual((itflow_money('2.525'), itflow_money('2.535'), itflow_money('bad')),
                         (D('2.52'), D('2.54'), D('0.00')))
        self.assertEqual((exec_money('2.525'), exec_money(None)), (D('2.52'), D('0.00')))
        # contracts documents: the total is the sum of the rounded lines (FIN-09, owner
        # decision 2026-12-19; it was 0.05 from unrounded figures while the lines showed 0.06)
        lines = [{'kind': 'one_time', 'quantity': '1', 'unit_price': '0.03', 'discount_percent': '50',
                  'taxable': True}] * 3
        self.assertEqual([line_total(li) for li in lines], [D('0.02')] * 3)
        self.assertEqual(totals(lines, '0')['one_time'],
                         {'subtotal': '0.09', 'discount': '0.03', 'tax': '0.00', 'total': '0.06'})
        t = totals(lines, '8.25')['one_time']                  # tax rounded once on the line totals
        self.assertEqual((t['tax'], t['total']), ('0.00', '0.06'))
        lines = [{'kind': 'recurring', 'quantity': '3', 'unit_price': '33.335', 'discount_percent': '0',
                  'taxable': True}, {'kind': 'recurring', 'quantity': '1', 'unit_price': '10', 'discount_percent':
                  '10', 'taxable': False}]
        t = totals(lines, '7.5')['recurring']
        self.assertEqual(D(t['subtotal']) - D(t['discount']), sum(line_total(li) for li in lines))
        self.assertEqual(t, {'subtotal': '110.01', 'discount': '1.00', 'tax': '7.50', 'total': '116.51'})


# ---------------------------------------------------------------------------
# G  Payments
# ---------------------------------------------------------------------------

class PaymentMinorUnitTests(SimpleTestCase):

    def test_to_and_from_minor(self):
        from integrations.providers.payment.stripe import from_minor, to_minor
        self.assertEqual([to_minor(v, 'usd') for v in ('10.005', '10.004', '0', '-10.005', 10.1, D('1234567.89'))],
                         [1001, 1000, 0, -1001, 1010, 123456789])
        self.assertEqual([to_minor(v, 'JPY') for v in ('1000', '1000.5', '999.4')], [1000, 1001, 999])
        self.assertEqual((from_minor(1001, 'usd'), from_minor(1000, 'jpy'), from_minor(None, 'usd')),
                         (D('10.01'), D('1000.00'), None))


# ---------------------------------------------------------------------------
# H  Pricing
# ---------------------------------------------------------------------------

class PricingResolveTests(TestCase):

    def setUp(self):
        from pricing.models import PriceBook, PriceBookItem
        self.client_org = _org('fc-price')
        self.book = PriceBook.objects.create(name='FC book')
        self.item = PriceBookItem.objects.create(price_book=self.book, sku='FC-1', name='Item',
                                                 cost=D('3.00'), default_price=D('8.00'))

    def test_fixed_price_fractional_quantity(self):
        from pricing.services import resolve_price
        r = resolve_price(self.item, qty=D('0.25'), on_date=date(2026, 6, 1))
        self.assertEqual((r.unit_price, r.total), (D('8.00'), D('2.00')))

    def test_markup_override_rounds_unit_to_four_places(self):
        from pricing.models import CustomerPriceOverride
        from pricing.services import apply_price_to_line, resolve_price
        self.item.cost = D('3.33')
        self.item.save()
        CustomerPriceOverride.objects.create(client_org=self.client_org, item=self.item, markup_pct=D('15'))
        r = resolve_price(self.item, client=self.client_org, qty=D('3'), on_date=date(2026, 6, 1))
        # 3.33 x 1.15 = 3.8295 (4 places), total 11.4885 -> 11.49
        self.assertEqual((r.unit_price, r.total), (D('3.8295'), D('11.49')))
        li = InvoiceLineItem(quantity=D('3'), description='x')
        apply_price_to_line(li, self.item, client=self.client_org, on_date=date(2026, 6, 1))
        # FIN-10: the line keeps a 2-place unit price, 3 x 3.83 = 11.49 here
        self.assertEqual((li.unit_price, li.line_total), (D('3.83'), D('11.49')))

    def test_graduated_tiers_line_differs_from_resolved_total(self):
        """FIN-10: total of the bands vs quantity x the 2-place unit price."""
        from pricing.models import PriceTier
        from pricing.services import apply_price_to_line, resolve_price
        self.item.pricing_model = 'tiered'
        self.item.save()
        PriceTier.objects.create(item=self.item, min_quantity=D('1'), max_quantity=D('1'), unit_price=D('1.00'))
        PriceTier.objects.create(item=self.item, min_quantity=D('2'), unit_price=D('0.50'))
        r = resolve_price(self.item, qty=D('3'), on_date=date(2026, 6, 1))
        # Owner decision 2026-12-19: the line bills quantity x the shown unit price;
        # the band total is reported next to it.
        self.assertEqual((r.unit_price, r.total, r.line_total), (D('0.6667'), D('2.00'), D('2.01')))
        self.assertIn('The tiers total 2.00; at the unit price 0.67 the line bills 3 x 0.67 = 2.01.', r.warnings)
        li = InvoiceLineItem(quantity=D('3'), description='x')
        apply_price_to_line(li, self.item, on_date=date(2026, 6, 1))
        self.assertEqual((li.unit_price, li.line_total), (D('0.67'), r.line_total))
        r = resolve_price(self.item, qty=D('2'), on_date=date(2026, 6, 1))     # bands 1.50 = 2 x 0.75
        self.assertEqual((r.total, r.line_total, r.warnings), (D('1.50'), D('1.50'), []))


# ---------------------------------------------------------------------------
# I  Accounting push amounts
# ---------------------------------------------------------------------------

class AccountingAmountTests(TestCase):
    """QBO and Xero lines carry float(line_total), float(unit_price) and
    float(quantity); credit notes send absolute values. JSON has no decimal
    type; every value here has at most 12 significant digits, which a float
    represents to the cent (FIN-11, open: no rounding at the boundary)."""

    def _provider(self, provider_type):
        from integrations.models import AccountingConnection
        from integrations.providers.accounting import get_accounting_provider
        org = _org(f'fc-acct-{provider_type[:4]}')
        conn = AccountingConnection.objects.create(organization=org, provider_type=provider_type, name='Books',
                                                   sync_enabled=True, is_active=True, default_item_id='1')
        inv = _invoice(org, [('0.25', '10.10', False), ('1.5', '33.33', False), ('1', '99999999.99', False)])
        return get_accounting_provider(conn), inv

    def test_quickbooks_lines(self):
        p, inv = self._provider('quickbooks_online')
        lines, tax = p._sales_lines(inv)
        self.assertIsNone(tax)
        self.assertEqual([(ln['Amount'], ln['SalesItemLineDetail']['Qty'], ln['SalesItemLineDetail']['UnitPrice'])
                          for ln in lines],
                         [(2.53, 0.25, 10.1), (50.0, 1.5, 33.33), (99999999.99, 1.0, 99999999.99)])
        memo = inv.create_credit_memo()
        lines, _ = p._sales_lines(memo, credit=True)
        self.assertEqual([ln['Amount'] for ln in lines], [2.53, 50.0, 99999999.99])

    def test_xero_lines(self):
        p, inv = self._provider('xero')
        rows, amount_types = p._line_items(inv)
        self.assertIsNone(amount_types)
        self.assertEqual([(r['Quantity'], r['UnitAmount']) for r in rows],
                         [(0.25, 10.1), (1.5, 33.33), (1.0, 99999999.99)])


# ---------------------------------------------------------------------------
# J  Billing integrity reconciliation
# ---------------------------------------------------------------------------

class IntegrityExpectedTests(TestCase):

    def test_fixed_expected_against_invoice_lines(self):
        """FIN-05 (fixed): expected is the sum of the lines rounded half-up,
        as the invoice rounds them. Before: the unrounded sum rounded once,
        banker's (0.05 here)."""
        from psa.billing.integrity import _fixed_expected
        from psa.billing.invoicing import lines_total
        _enable_psa_global()
        org = _org('fc-integrity')
        c = _contract(org, bill_bundle_items=True)
        for name in ('A', 'B'):
            ContractBundleItem.objects.create(contract=c, name=name, quantity=D('0.50'), unit_price=D('0.05'),
                                              recurring_period='monthly')
        period = date(2027, 1, 1)
        self.assertEqual(_fixed_expected(c, period), D('0.06'))
        self.assertEqual(lines_total(c.recurring_period_lines(period)), D('0.06'))


# ---------------------------------------------------------------------------
# K  Money typed into forms
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MoneyFormInputTests(TestCase):
    """payment_add / charge_add parse the amount with core.money.parse_amount
    (FIN-06, fixed). Before: float(), so '0.005' was stored as 0.00 (float,
    then the database's half-even rounding) and 'nan' raised a 500."""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = _org('fc-forms')
        _enable_psa_for(cls.org)
        cls.admin = User.objects.create_superuser('fc_admin', 'fc@x.test', 'pw-fc-123')

    def _c(self):
        c = Client()
        c.force_login(self.admin)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def test_payment_amounts(self):
        inv = _invoice(self.org, [('1', '100.00', False)])
        c = self._c()
        url = reverse('psa:payment_add', args=[inv.pk])
        for raw in ('12.34', '0.005', '1e1', 'abc', '-5', '0', 'nan', 'inf', '0.004'):
            c.post(url, {'amount': raw, 'method': 'ach'})
        self.assertEqual(sorted(str(p.amount) for p in Payment.objects.filter(invoice=inv)),
                         ['0.01', '10.00', '12.34'])

    def test_charge_amounts(self):
        c = self._c()
        url = reverse('psa:charge_add', args=[self.org.pk])
        for raw in ('12.34', '0.015', 'abc'):
            c.post(url, {'description': 'Thing', 'amount': raw})
        self.assertEqual(sorted(str(ch.amount) for ch in Charge.objects.filter(client_org=self.org)),
                         ['0.02', '12.34'])   # 0.015 half-up (also 0.02 before, by float + half-even)
