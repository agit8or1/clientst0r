"""Regression tests for the money defects fixed in Phase 153 (register:
docs/optimization/FINANCIAL.md). The characterization tests in
test_financial_characterization.py pin the wider behaviour."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization, SystemSetting
from psa.billing import integrity
from psa.models import Contract, ContractBundleItem, Invoice
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed


class ReconciliationHalfCentTests(TestCase):
    """FIN-05: an invoice generated from bundle lines with half-cent products
    was reported as differing from its agreement by a cent."""

    def test_generated_invoice_reconciles(self):
        _setup_seed()
        ss = SystemSetting.get_settings()
        ss.psa_enabled = True
        ss.save()
        msp = Organization.objects.create(name='Recon MSP', slug='fin-recon-msp')
        client = Organization.objects.create(name='Recon Client', slug='fin-recon-client')
        root = User.objects.create_superuser('fin_recon_root', 'r@x.test', 'pw')
        c = Contract.objects.create(organization=msp, client_org=client, name='Bundle', status='active',
                                    contract_type='managed_services', start_date=date(2026, 1, 1),
                                    billing_frequency='monthly', next_billing_date=date(2026, 11, 1),
                                    bill_bundle_items=True)
        for name in ('A', 'B'):
            ContractBundleItem.objects.create(contract=c, name=name, quantity=D('0.50'), unit_price=D('0.05'),
                                              recurring_period='monthly')
        inv = c.generate_invoice(on_date=date(2026, 11, 1))
        self.assertEqual(inv.subtotal, D('0.06'))
        Invoice.objects.filter(pk=inv.pk).update(status='sent')
        rows, _t = integrity.reconciliation(root, date(2026, 11, 1), date(2026, 12, 1), today=date(2026, 11, 20))
        self.assertEqual([(r.expected, r.invoiced) for r in rows], [(D('0.06'), D('0.06'))])
        self.assertNotEqual(rows[0].status, 'differs')


class ProcurementRoundingTests(TestCase):
    """FIN-04: purchase order and requisition totals were unrounded in memory
    and stored as the database rounded them (SQLite read a 2.525 tax back as
    2.52 through a float; MariaDB rounds it to 2.53)."""

    def test_purchase_order_stored_equals_computed(self):
        from psa.models import PurchaseOrder, PurchaseOrderLineItem
        org = Organization.objects.create(name='PO Round', slug='fin-po-round')
        po = PurchaseOrder.objects.create(organization=org, title='PO', vendor_name='V', tax_rate=D('25.00'))
        PurchaseOrderLineItem.objects.create(po=po, description='x', quantity=D('1'), unit_price=D('10.10'))
        PurchaseOrderLineItem.objects.create(po=po, description='y', quantity=D('1.50'), unit_price=D('3.33'))
        computed = po.recompute_totals()
        po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])
        po.refresh_from_db()
        # lines 10.10 + 5.00 (4.995) = 15.10; tax 3.775 -> 3.78
        self.assertEqual((po.subtotal, po.tax_amount, po.total), (D('15.10'), D('3.78'), D('18.88')))
        self.assertEqual(po.total, computed)

    def test_requisition_tax_half_up(self):
        from psa.models import PurchaseRequisition, PurchaseRequisitionLineItem
        org = Organization.objects.create(name='PR Round', slug='fin-pr-round')
        pr = PurchaseRequisition.objects.create(organization=org, title='PR', tax_rate=D('25.00'))
        PurchaseRequisitionLineItem.objects.create(requisition=pr, description='x', quantity=D('1'),
                                                   unit_price=D('10.10'))
        self.assertEqual(pr.recompute_totals(), D('12.63'))
        pr.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])
        pr.refresh_from_db()
        self.assertEqual((pr.tax_amount, pr.total), (D('2.53'), D('12.63')))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MoneyFormInputTests(TestCase):
    """FIN-06: amounts typed into the payment, charge and ticket expense forms
    were parsed with float(): 'nan' / 'inf' reached the model and raised a
    500, and a sub-cent amount was stored as the database rounded the float."""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Form Money', slug='fin-form-money')
        _enable_psa_for(cls.org)
        cls.admin = User.objects.create_superuser('fin_form_admin', 'f@x.test', 'pw-fin-123')

    def setUp(self):
        self.client.force_login(self.admin)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def test_parse_amount(self):
        from core.money import parse_amount
        self.assertEqual([parse_amount(v) for v in ('12.345', ' 0.005 ', '-2.525', '1e2', '', None, 'abc',
                                                     'nan', 'NaN', 'inf', '-Infinity', '1,000')],
                         [D('12.35'), D('0.01'), D('-2.53'), D('100.00'), None, None, None,
                          None, None, None, None, None])

    def test_payment_nan_is_refused_not_a_server_error(self):
        from psa.models import Invoice, InvoiceLineItem, Payment
        inv = Invoice.objects.create(organization=self.org, client_org=self.org, title='W',
                                     invoice_date=date(2026, 1, 1), status='sent')
        InvoiceLineItem.objects.create(invoice=inv, description='x', quantity=1, unit_price=D('100'))
        inv.recompute_totals()
        url = reverse('psa:payment_add', args=[inv.pk])
        for raw in ('nan', 'inf'):
            self.assertEqual(self.client.post(url, {'amount': raw}).status_code, 302)
        self.assertFalse(Payment.objects.filter(invoice=inv).exists())
        self.client.post(url, {'amount': '0.005'})
        self.assertEqual(Payment.objects.get(invoice=inv).amount, D('0.01'))

    def test_charge_nan_is_refused(self):
        from psa.models import Charge
        url = reverse('psa:charge_add', args=[self.org.pk])
        self.assertEqual(self.client.post(url, {'description': 'x', 'amount': 'nan'}).status_code, 302)
        self.assertFalse(Charge.objects.filter(client_org=self.org).exists())

    def test_ticket_expense_amounts(self):
        from psa.models import (Queue, Ticket, TicketExpense, TicketPriority, TicketStatus,
                                TicketType)
        t = Ticket.objects.create(organization=self.org, subject='Fix', queue=Queue.objects.first(),
                                  priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
                                  status=TicketStatus.objects.first())
        url = reverse('psa:ticket_expense_add', args=[t.ticket_number])
        for raw in ('9.995', 'nan'):
            self.assertEqual(self.client.post(url, {'description': 'Cable', 'amount': raw,
                                                    'category': 'other'}).status_code, 302)
        self.assertEqual(sorted(str(e.amount) for e in TicketExpense.objects.filter(ticket=t)),
                         ['0.00', '10.00'])   # invalid stays 0 as before; no longer a 500
