"""Bundle billing and recurring charges (roadmap 70.4), quote-to-contract
terms (70.1) and the generator's idempotency for bundle lines."""
from datetime import date
from decimal import Decimal as D
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from core.models import Organization
from pricing.models import PriceBook, PriceBookItem, ServicePlan
from psa import quote_contracting as qc
from psa.models import Contract, ContractBundleItem, Invoice, InvoiceLineItem, Quote, QuoteLineItem, QuoteSignature

from ._base import _enable_psa_global, _make_msp_tech


def _contract(org, **kw):
    kw.setdefault('name', 'Managed')
    kw.setdefault('status', 'active')
    kw.setdefault('contract_type', 'managed_services')
    kw.setdefault('start_date', date(2027, 1, 1))
    kw.setdefault('billing_frequency', 'monthly')
    kw.setdefault('next_billing_date', date(2027, 1, 1))
    return Contract.objects.create(organization=org, client_org=org, **kw)


class BundleBillingTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = Organization.objects.create(name='Bundle Co', slug='bb-co')
        book = PriceBook.objects.create(name='Std')
        self.pbi = PriceBookItem.objects.create(price_book=book, sku='AV', name='AV', default_price=D('4'),
                                                cost=D('1.50'), is_recurring=True, billing_frequency='monthly')

    def add(self, c, name, qty, price, period='monthly', **kw):
        return ContractBundleItem.objects.create(contract=c, name=name, quantity=D(qty), unit_price=D(price),
                                                 recurring_period=period, **kw)

    def test_off_by_default_bills_nothing_extra(self):
        c = _contract(self.org, recurring_amount=D('100'))
        self.add(c, 'AV', '10', '4')
        inv = c.generate_invoice(on_date=date(2027, 1, 1))
        self.assertEqual(inv.total, D('100.00'))
        self.assertEqual(c.effective_recurring_amount, D('100'))

    def test_bills_each_bundle_line_with_catalog_snapshot(self):
        c = _contract(self.org, recurring_amount=D('100'), bill_bundle_items=True)
        b = self.add(c, 'AV', '10', '4', price_book_item=self.pbi, unit_cost=D('1.50'),
                     price_source='pricing:price_book')
        self.add(c, 'Setup', '1', '250', 'one_time')
        self.assertEqual(c.effective_recurring_amount, D('140.00'))
        inv = c.generate_invoice(on_date=date(2027, 1, 1))
        self.assertEqual(inv.subtotal, D('390.00'))
        line = inv.line_items.get(source_id=f'bundle:{b.pk}')
        self.assertEqual((line.quantity, line.unit_price, line.price_book_item, line.unit_cost),
                         (D('10.00'), D('4.00'), self.pbi, D('1.50')))
        # Same period again: the same invoice, nothing added (idempotent).
        self.assertEqual(c.generate_invoice(on_date=date(2027, 1, 1)).pk, inv.pk)
        # Next period: the one-time setup is not billed again.
        nxt = c.generate_invoice(on_date=date(2027, 2, 1))
        self.assertEqual(nxt.subtotal, D('140.00'))

    def test_void_releases_a_one_time_item(self):
        c = _contract(self.org, bill_bundle_items=True)
        self.add(c, 'Setup', '1', '250', 'one_time')
        self.add(c, 'AV', '10', '4')
        first = c.generate_invoice(on_date=date(2027, 1, 1))
        self.assertEqual(first.subtotal, D('290.00'))
        Invoice.objects.filter(pk=first.pk).update(status='void')
        again = c.generate_invoice(on_date=date(2027, 2, 1))
        self.assertEqual(again.subtotal, D('290.00'))

    def test_no_hours_fallback_when_billing_the_bundle(self):
        c = _contract(self.org, bill_bundle_items=True, total_hours=D('10'), hourly_rate=D('100'))
        self.add(c, 'AV', '10', '4')
        self.assertEqual(c.effective_recurring_amount, D('40.00'))
        self.assertEqual(c.generate_invoice(on_date=date(2027, 1, 1)).subtotal, D('40.00'))

    def test_frequencies(self):
        c = _contract(self.org, billing_frequency='quarterly', bill_bundle_items=True)
        self.add(c, 'Monthly seat', '2', '10')            # x3 on a quarterly contract
        self.add(c, 'Yearly domain', '1', '12', 'yearly')  # billed on the anniversary only
        self.assertEqual(c.effective_recurring_amount, D('60.00'))
        self.assertEqual(c.generate_invoice(on_date=date(2027, 1, 1)).subtotal, D('72.00'))
        self.assertEqual(c.generate_invoice(on_date=date(2027, 4, 1)).subtotal, D('60.00'))
        self.assertEqual(c.generate_invoice(on_date=date(2028, 1, 1)).subtotal, D('72.00'))

    def test_proration_applies_to_bundle_lines(self):
        c = _contract(self.org, bill_bundle_items=True, proration_enabled=True, start_date=date(2027, 1, 16))
        self.add(c, 'AV', '10', '4')
        inv = c.generate_invoice(on_date=date(2027, 1, 1))
        # 16 of 31 days, half-up to the cent.
        self.assertEqual(inv.subtotal, (D('40') * D(str(16 / 31))).quantize(D('0.01')))

    def test_generator_bills_once(self):
        c = _contract(self.org, bill_bundle_items=True, next_billing_date=date.today())
        self.add(c, 'AV', '10', '4')
        call_command('psa_generate_recurring_invoices', '--no-catch-up', stdout=StringIO())
        call_command('psa_generate_recurring_invoices', '--no-catch-up', stdout=StringIO())
        self.assertEqual(Invoice.objects.filter(source_contract=c).count(), 1)
        self.assertEqual(InvoiceLineItem.objects.filter(invoice__source_contract=c, source='contract').count(), 1)

    def test_legacy_contract_needs_signature_when_bundle_billing_is_switched_on(self):
        from psa.contract_terms import terms_hash
        c = _contract(self.org, term_type='annual', term_months=12, status='draft', recurring_amount=D('10'))
        Contract.objects.filter(pk=c.pk).update(status='active', legacy_terms_hash=terms_hash(c))
        c.refresh_from_db()
        self.assertTrue(c.esign_status(for_billing=True)['satisfied'])
        c.bill_bundle_items = True
        self.assertFalse(c.esign_status(for_billing=True)['satisfied'])

    def test_renewal_keeps_bundle_billing_and_drops_billed_one_time_items(self):
        c = _contract(self.org, bill_bundle_items=True, auto_renew=True, end_date=date(2026, 1, 31),
                      start_date=date(2025, 2, 1), next_billing_date=date(2026, 2, 1), payment_terms_days=14)
        self.add(c, 'AV', '10', '4')
        self.add(c, 'Setup', '1', '250', 'one_time')
        call_command('psa_auto_renew_contracts', stdout=StringIO())
        new = Contract.objects.get(parent_contract=c)
        self.assertEqual((new.status, new.bill_bundle_items, new.payment_terms_days), ('active', True, 14))
        self.assertEqual(list(new.bundle_items.values_list('name', flat=True)), ['AV'])


def _sign(q):
    QuoteSignature.objects.create(quote=q, signed_by_name='Pat', signed_by_email='pat@acme.test',
                                  signature_data='data:image/png;base64,AA', content_hash=q.content_hash(),
                                  content_json=q.content_json().decode())


class QuoteTermsToContractTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = Organization.objects.create(name='Terms Co', slug='qt-co')
        self.owner = _make_msp_tech(User.objects.create_superuser('qt-owner', 'o@msp.test', 'pw'))
        self.plan = ServicePlan.objects.create(name='Complete', included_support_hours=D('5'),
                                               sla_matrix={'p1': {'response_minutes': 15}})
        book = PriceBook.objects.create(name='Standard')
        self.pbi = PriceBookItem.objects.create(price_book=book, sku='SEAT', name='Seat', default_price=D('50'),
                                                cost=D('20'), is_recurring=True, billing_frequency='monthly')
        self.q = Quote.objects.create(organization=self.org, client_org=self.org, title='Managed',
                                      service_plan=self.plan,
                                      contract_terms={'included_hours': '5', 'hourly_rate': '120',
                                                      'overage_rate': '150', 'payment_terms_days': 30,
                                                      'inclusions': 'Help desk', 'exclusions': 'Projects',
                                                      'sla_matrix': {'p1': {'response_minutes': 15}}})
        self.line = QuoteLineItem.objects.create(quote=self.q, description='Seats', quantity=D('10'),
                                                 unit_price=D('50'), price_book_item=self.pbi, unit_cost=D('20'),
                                                 price_source='pricing:price_book')
        self.q.recompute_totals()
        self.q.save()
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)

    def test_terms_are_part_of_the_signed_content(self):
        snap = self.q.content_snapshot()
        self.assertEqual(snap['contract_terms']['hourly_rate'], '120.00')
        self.assertEqual(snap['service_plan'], {'id': self.plan.pk})
        # A quote without terms keeps the content shape it had before (hash unchanged).
        plain = Quote(organization=self.org, client_org=self.org, title='x')
        self.assertNotIn('contract_terms', plain.content_snapshot())

    def test_terms_carried(self):
        bc, created = qc.create_contract(self.q, self.owner, [self.line.pk], start_date=date(2027, 1, 1))
        self.assertTrue(created)
        self.assertEqual((bc.service_plan, bc.total_hours, bc.hourly_rate, bc.overage_rate, bc.payment_terms_days),
                         (self.plan, D('5.00'), D('120.00'), D('150.00'), 30))
        self.assertEqual((bc.inclusions, bc.exclusions, bc.sla_matrix),
                         ('Help desk', 'Projects', {'p1': {'response_minutes': 15}}))
        b = bc.bundle_items.get()
        self.assertEqual((b.price_book_item, b.unit_cost, b.quantity, b.unit_price),
                         (self.pbi, D('20.00'), D('10.00'), D('50.00')))
        self.assertEqual(bc.effective_recurring_amount, D('500.00'))
        self.assertEqual(bc.next_billing_date, date(2027, 1, 1))
        # Idempotent.
        again, created = qc.create_contract(self.q, self.owner, [self.line.pk])
        self.assertEqual((again.pk, created), (bc.pk, False))
