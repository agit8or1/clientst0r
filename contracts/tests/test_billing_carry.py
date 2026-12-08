"""Signed document to billing contract (roadmap 70.3): line items, hours,
rates, payment terms and the next billing date are carried; the amount billed
is exactly what was signed; creating twice gives one billing contract."""
from datetime import date
from decimal import Decimal

from contracts import services
from contracts.models import ContractDocument as D
from psa.models import Contract

from .base import ContractTestCase, links_in_outbox


class SignedDocumentCarryTests(ContractTestCase):

    def _signed(self, **fields):
        fields.setdefault('term_type', 'annual')
        fields.setdefault('duration_months', 12)
        fields.setdefault('effective_date', date(2027, 3, 1))
        c = self.new_contract(**fields)
        self.issue_and_send(c)
        inv = c.invitations.get()
        cl, _page = self.signer_client(links_in_outbox('pat@acme.test')[-1])
        self.sign_post(cl, inv)
        c.refresh_from_db()
        self.assertEqual(c.status, D.SIGNED)
        return c

    def test_lines_hours_rates_terms_and_next_billing_date(self):
        c = self._signed(included_hours=Decimal('10'), hourly_rate=Decimal('120'), overage_rate=Decimal('150'),
                         payment_terms='Net 15')
        bc = services.create_billing_contract(c, self.staff)
        self.assertEqual((bc.total_hours, bc.hourly_rate, bc.overage_rate, bc.payment_terms_days),
                         (Decimal('10.00'), Decimal('120.00'), Decimal('150.00'), 15))
        self.assertEqual((bc.start_date, bc.next_billing_date, bc.billing_frequency), (date(2027, 3, 1),
                                                                                       date(2027, 3, 1), 'monthly'))
        self.assertTrue(bc.bill_bundle_items)
        self.assertEqual(bc.recurring_amount, Decimal('0'))
        rows = sorted((b.name, b.quantity, b.unit_price, b.recurring_period) for b in bc.bundle_items.all())
        self.assertEqual(rows, [('Per user', Decimal('10.00'), Decimal('25.00'), 'monthly'),
                                ('Setup', Decimal('1.00'), Decimal('500.00'), 'one_time')])
        # The hours x rate fallback never adds to a line-billed contract.
        self.assertEqual(bc.effective_recurring_amount, Decimal('250.00'))
        self.assertTrue(bc.esign_status()['satisfied'])
        bc.status = 'active'
        bc.save()
        inv = bc.generate_invoice(on_date=date(2027, 3, 1))
        self.assertEqual(inv.due_date, date(2027, 3, 16))
        self.assertEqual(inv.total, Decimal('750.00'))
        # Signed hours and rates appear in the signed content.
        terms = c.current_version.content['terms']
        self.assertEqual((terms['included_hours'], terms['hourly_rate']), ('10.00', '120.00'))

    def test_idempotent(self):
        c = self._signed()
        first = services.create_billing_contract(c, self.staff)
        c.refresh_from_db()
        again = services.create_billing_contract(c, self.staff)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(Contract.objects.filter(contract_documents=c).count(), 1)

    def test_taxed_lines_keep_the_signed_total_as_the_recurring_amount(self):
        c = self._signed(tax_rate=Decimal('10'), items=[
            {'description': 'Per user', 'kind': 'recurring', 'quantity': '10', 'unit_price': '25',
             'taxable': True}])
        bc = services.create_billing_contract(c, self.staff)
        self.assertFalse(bc.bill_bundle_items)
        self.assertEqual(bc.recurring_amount, Decimal('275.00'))
        self.assertEqual(bc.bundle_items.count(), 1)          # carried for reference, not billed
        self.assertEqual(bc.effective_recurring_amount, Decimal('275.00'))
        self.assertTrue(bc.esign_status()['satisfied'])

    def test_discounted_line_carried_at_its_signed_net_total(self):
        c = self._signed(items=[{'description': 'Seats', 'kind': 'recurring', 'quantity': '3',
                                 'unit_price': '10', 'discount_percent': '10'}])
        bc = services.create_billing_contract(c, self.staff)
        b = bc.bundle_items.get()
        self.assertEqual((b.quantity, b.unit_price), (Decimal('3.00'), Decimal('9.00')))
        c2 = self._signed(title='Odd discount', items=[{'description': 'Seats', 'kind': 'recurring',
                                                         'quantity': '3', 'unit_price': '10.02',
                                                         'discount_percent': '10'}])
        bc2 = services.create_billing_contract(c2, self.staff)
        b2 = bc2.bundle_items.get()
        # 3 × 10.02 at 10% off nets 27.05, not a whole-cent unit price: one line at the net total.
        self.assertEqual((b2.quantity, b2.unit_price), (Decimal('1.00'), Decimal('27.05')))
        self.assertEqual(bc2.effective_recurring_amount, Decimal(c2.current_version.content['totals']
                                                                 ['recurring']['total']))

    def test_payment_terms_text(self):
        self.assertEqual(services.payment_terms_days('Net 30'), 30)
        self.assertEqual(services.payment_terms_days('Due on receipt'), 0)
        self.assertEqual(services.payment_terms_days('45 days'), 45)
        self.assertIsNone(services.payment_terms_days('Quarterly in advance'))
