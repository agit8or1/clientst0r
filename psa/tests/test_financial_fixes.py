"""Regression tests for the money defects fixed in Phase 153 (register:
docs/optimization/FINANCIAL.md). The characterization tests in
test_financial_characterization.py pin the wider behaviour."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Organization, SystemSetting
from psa.billing import integrity
from psa.models import Contract, ContractBundleItem, Invoice
from psa.tests._base import _setup_seed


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
