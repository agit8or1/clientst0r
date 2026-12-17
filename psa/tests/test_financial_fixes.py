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
