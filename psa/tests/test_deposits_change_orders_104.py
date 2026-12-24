"""Roadmap 104.2 / 104.3: deposits, payment schedules, partial billing,
deposit application and refund, change orders with customer approval and
dispute, revenue treatment, customer isolation."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.billing import change_orders as cos
from psa.billing import deposits as dep
from psa.billing.billed import DoubleBilling
from psa.models import (
    BillingScheduleItem,
    Charge,
    Contract,
    DepositApplication,
    Invoice,
    InvoiceLineItem,
    Payment,
    Project,
    PSAApproval,
    Quote,
    QuoteLineItem,
)

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, grant_portal


def _login(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()
    return c


def _pay(invoice, amount=None):
    invoice.refresh_from_db()
    if invoice.status == 'draft':
        Invoice.objects.filter(pk=invoice.pk).update(status='sent')
        invoice.refresh_from_db()
    Payment.objects.create(invoice=invoice, amount=amount if amount is not None else invoice.total,
                           paid_on=timezone.localdate(), method='ach')
    invoice.refresh_from_db()


class _ProjectBase(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.cust = Organization.objects.create(name='Acme', slug='d104-acme')
        self.admin = _make_msp_tech(User.objects.create_superuser('d104-admin', 'a@msp.test', 'pw'))
        s = SystemSetting.get_settings()
        s.deposit_liability_account_code = '2400'
        s.save()
        self.project = Project.objects.create(organization=self.cust, client_org=self.cust, name='Network rebuild',
                                              billing_type=Project.BILLING_FIXED_FEE, fixed_fee_amount=D(10000))

    def deposit(self, amount=D(2000), **kw):
        return dep.add_item(kind='deposit', label='Deposit', user=self.admin, project=self.project, amount=amount,
                            **kw)

    def paid_deposit(self):
        item = self.deposit()
        inv, _ = dep.invoice_item(item, self.admin)
        _pay(inv)
        item.refresh_from_db()
        return item

    def approved_change_order(self, amount='500'):
        co = cos.create(user=self.admin, title='Extra access points', amount=amount,
                        effective_date=timezone.localdate(), project=self.project)
        co = cos.submit(co, self.admin)
        portal_user = User.objects.create_user(f'd104-cust-{co.pk}', 'c@acme.test', 'pw')
        self.assertTrue(cos.on_approval_decided(co.approval, portal_user, True, 'ok'))
        co.refresh_from_db()
        return co


class DepositAcceptanceTests(_ProjectBase):

    def test_10000_project_2000_deposit_500_change_order_leaves_8500(self):
        self.paid_deposit()
        co = self.approved_change_order('500')
        self.assertEqual(co.status, 'approved')
        bal = dep.project_balance(self.project)
        self.assertEqual(bal['contract_value'], D('10500.00'))
        self.assertEqual(bal['remaining_before_tax'], D('8500.00'))
        invoice, _msg = self.project.generate_invoice(created_by=self.admin)
        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, D('8500.00'))
        sources = sorted(invoice.line_items.values_list('source', flat=True))
        self.assertEqual(sources, ['change_order', 'deposit_applied', 'manual'])
        credit = invoice.line_items.get(source='deposit_applied')
        self.assertEqual((credit.unit_price, credit.is_taxable, credit.gl_account_code), (D('-2000.00'), False, '2400'))
        self.assertEqual(dep.project_balance(self.project)['remaining_before_tax'], D('0.00'))
        # Nothing left to bill: a second run neither bills the fee nor the change order again.
        again, _ = self.project.generate_invoice(created_by=self.admin)
        self.assertIsNone(again)

    def test_percentage_deposit_and_installments(self):
        item = self.deposit(amount=None, percent=D(25))
        self.assertEqual(item.amount, D('2500.00'))
        inst = dep.add_item(kind='installment', label='Halfway', user=self.admin, project=self.project,
                            amount=D(3000), due_date=timezone.localdate() + timedelta(days=30))
        with self.assertRaises(dep.DepositError):
            dep.add_item(kind='installment', label='Too much', user=self.admin, project=self.project,
                         amount=D(5000))
        dep.invoice_item(inst, self.admin)
        invoice, _ = self.project.generate_invoice(created_by=self.admin)
        fee = invoice.line_items.get(source_id=f'fixed_fee:{self.project.pk}')
        self.assertEqual(fee.unit_price, D('7000.00'))  # 10,000 less the billed installment

    def test_deposit_invoice_is_a_liability(self):
        item = self.deposit()
        inv, created = dep.invoice_item(item, self.admin)
        self.assertTrue(created)
        line = inv.line_items.get()
        self.assertEqual((line.source, line.is_taxable, line.gl_account_code), ('deposit', False, '2400'))
        self.assertEqual(line.provenance['revenue_treatment'], 'liability')
        self.assertEqual(dep.invoice_item(item, self.admin), (inv, False))


class DepositNeverTwiceTests(_ProjectBase):

    def setUp(self):
        super().setUp()
        self.item = self.paid_deposit()
        self.final = Invoice.objects.create(organization=self.cust, client_org=self.cust, title='Final',
                                            status='draft', invoice_date=timezone.localdate())
        InvoiceLineItem.objects.create(invoice=self.final, description='Work', quantity=1, unit_price=D(6000))
        self.final.recompute_totals()

    def test_replay_refused(self):
        dep.apply_deposit(self.item, self.final, self.admin)
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(self.item, self.final, self.admin)
        other = Invoice.objects.create(organization=self.cust, client_org=self.cust, title='Other',
                                       status='draft', invoice_date=timezone.localdate())
        InvoiceLineItem.objects.create(invoice=other, description='Work', quantity=1, unit_price=D(6000))
        other.recompute_totals()
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(self.item, other, self.admin)
        self.assertEqual(DepositApplication.objects.count(), 1)
        self.assertEqual(InvoiceLineItem.objects.filter(source='deposit_applied').count(), 1)
        self.final.refresh_from_db()
        self.assertEqual(self.final.subtotal, D('4000.00'))

    def test_concurrent_application_stopped_by_the_database(self):
        # A second writer that got past the checks still cannot write a
        # second application: the deposit is unique on DepositApplication.
        DepositApplication.objects.create(schedule_item=self.item, invoice=self.final, amount=D(2000))
        with self.assertRaises(IntegrityError), transaction.atomic():
            DepositApplication.objects.create(schedule_item=self.item, invoice=self.final, amount=D(2000))
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(self.item, self.final, self.admin)

    def test_credit_line_cannot_be_copied_to_another_invoice(self):
        dep.apply_deposit(self.item, self.final, self.admin)
        other = Invoice.objects.create(organization=self.cust, client_org=self.cust, title='Other',
                                       status='draft', invoice_date=timezone.localdate())
        InvoiceLineItem.objects.create(invoice=other, description='Copy', quantity=1, unit_price=D(-2000),
                                       source='deposit_applied', source_id=str(self.item.pk))
        from psa.billing.billed import assert_billed_once
        with self.assertRaises(DoubleBilling):
            assert_billed_once(other)

    def test_refund_of_unapplied_deposit(self):
        memo = dep.refund_deposit(self.item, self.admin, 'project cancelled')
        self.assertTrue(memo.is_credit_memo)
        self.assertEqual(memo.total, D('-2000.00'))
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(self.item, self.final, self.admin)
        with self.assertRaises(dep.DepositError):
            dep.refund_deposit(self.item, self.admin)
        self.assertEqual(dep.project_balance(self.project)['remaining_before_tax'], D('10000.00'))

    def test_applied_deposit_is_not_refunded(self):
        dep.apply_deposit(self.item, self.final, self.admin)
        with self.assertRaises(dep.DepositError):
            dep.refund_deposit(self.item, self.admin)

    def test_unpaid_deposit_is_not_applied(self):
        unpaid = self.deposit(amount=D(100))
        dep.invoice_item(unpaid, self.admin)
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(unpaid, self.final, self.admin)


class ChangeOrderTests(_ProjectBase):

    def test_revisions_dispute_and_content_lock(self):
        co = cos.create(user=self.admin, title='More cabling', amount='800', effective_date=date(2027, 1, 1),
                        project=self.project)
        co = cos.submit(co, self.admin)
        co.amount = D(900)
        with self.assertRaises(cos.ChangeOrderError):
            co.save()
        new = cos.revise(co, self.admin, amount='700')
        co.refresh_from_db()
        self.assertEqual((co.status, new.previous, new.revision, new.amount), ('superseded', co, 2, D('700.00')))
        self.assertEqual(PSAApproval.objects.get(pk=co.approval_id).status, 'cancelled')
        new = cos.submit(new, self.admin)
        cust = User.objects.create_user('d104-cust-x', 'x@acme.test', 'pw')
        cos.on_approval_decided(new.approval, cust, True)
        new.refresh_from_db()
        self.assertEqual((new.status, new.decided_content_hash), ('approved', new.content_hash))
        with self.assertRaises(cos.ChangeOrderError):
            cos.revise(new, self.admin, amount='1')
        cos.dispute(new, cust, 'We agreed 600')
        new.refresh_from_db()
        self.assertEqual(new.status, 'disputed')
        self.assertEqual(dep.approved_change_total(self.project), D('0.00'))
        cos.resolve_dispute(new, self.admin, reinstate=True, note='Call on 2027-01-02, customer agreed')
        self.assertEqual(dep.approved_change_total(self.project), D('700.00'))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.ChangeOrder', object_id=new.pk).exists())

    def test_agreement_change_order_becomes_one_charge(self):
        contract = Contract.objects.create(organization=self.cust, client_org=self.cust, name='Managed',
                                           contract_type='managed_services', status='active',
                                           start_date=date(2026, 1, 1), billing_frequency='monthly')
        co = cos.submit(cos.create(user=self.admin, title='Add site', amount='250', effective_date=date(2027, 2, 1),
                                   contract=contract), self.admin)
        cos.record_decision(co, self.admin, approved=True, note='Signed paper copy received')
        co.refresh_from_db()
        self.assertEqual(co.status, 'approved')
        charge = Charge.objects.get(pk=co.charge_id)
        self.assertEqual((charge.amount, charge.charge_date, charge.client_org), (D('250.00'), date(2027, 2, 1),
                                                                                  self.cust))
        self.assertFalse(cos._apply_decision(co, self.admin, True, '', 'again'))
        self.assertEqual(Charge.objects.filter(client_org=self.cust).count(), 1)

    def test_declined_change_order_not_billed(self):
        co = cos.submit(cos.create(user=self.admin, title='Rack', amount='300', effective_date=date(2027, 1, 1),
                                   project=self.project), self.admin)
        cos.on_approval_decided(co.approval, self.admin, False, 'no')
        self.assertEqual(dep.change_order_lines(self.project), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalAndIsolationTests(_ProjectBase):

    def setUp(self):
        super().setUp()
        s = SystemSetting.get_settings()
        s.psa_portal_customer_approvals_enabled = True
        s.save()
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.update_or_create(organization=self.cust, defaults={'portal_enabled': True})
        self.cust_user = User.objects.create_user('d104-portal', 'p@acme.test', 'pw')
        grant_portal(Membership.objects.create(user=self.cust_user, organization=self.cust, role=Role.READONLY,
                                               is_active=True, is_org_admin=True))
        self.other = Organization.objects.create(name='Globex', slug='d104-globex')
        ClientPSASettings.objects.update_or_create(organization=self.other, defaults={'portal_enabled': True})
        self.other_user = User.objects.create_user('d104-other', 'o@globex.test', 'pw')
        grant_portal(Membership.objects.create(user=self.other_user, organization=self.other, role=Role.ADMIN,
                                               is_active=True, is_org_admin=True))

    def test_customer_approves_in_portal_and_other_customer_cannot(self):
        co = cos.submit(cos.create(user=self.admin, title='Extra floor', amount='500',
                                   effective_date=timezone.localdate(), project=self.project), self.admin)
        r = _login(self.other_user, self.other).post(f'/portal/approvals/{co.approval_id}/decide/',
                                                     {'decision': 'approve'})
        self.assertIn(r.status_code, (302, 403, 404))
        co.refresh_from_db()
        self.assertEqual(co.status, 'pending')
        r = _login(self.cust_user, self.cust).post(f'/portal/approvals/{co.approval_id}/decide/',
                                                   {'decision': 'approve', 'comment': 'go'})
        self.assertEqual(r.status_code, 302)
        co.refresh_from_db()
        self.assertEqual((co.status, co.decision_via), ('approved', 'customer portal'))
        page = _login(self.cust_user, self.cust).get('/portal/change-orders/')
        self.assertContains(page, co.number)
        self.assertNotContains(page, 'margin')
        # Another customer can neither see nor dispute it.
        self.assertNotContains(_login(self.other_user, self.other).get('/portal/change-orders/'), co.number)
        r = _login(self.other_user, self.other).post('/portal/change-orders/', {'change_order': co.pk,
                                                                                'reason': 'x'})
        self.assertEqual(r.status_code, 404)
        _login(self.cust_user, self.cust).post('/portal/change-orders/', {'change_order': co.pk,
                                                                          'reason': 'Not what we agreed'})
        co.refresh_from_db()
        self.assertEqual(co.status, 'disputed')

    def test_deposit_cannot_be_applied_to_another_customers_invoice(self):
        item = self.paid_deposit()
        foreign = Invoice.objects.create(organization=self.other, client_org=self.other, title='Globex',
                                         status='draft', invoice_date=timezone.localdate())
        InvoiceLineItem.objects.create(invoice=foreign, description='Work', quantity=1, unit_price=D(5000))
        foreign.recompute_totals()
        with self.assertRaises(dep.DepositError):
            dep.apply_deposit(item, foreign, self.admin)
        r = _login(self.admin, self.cust).post(f'/psa/billing/schedule/item/{item.pk}/apply/',
                                               {'invoice': foreign.pk})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(DepositApplication.objects.exists())

    def test_staff_pages_and_customer_refusal(self):
        r = _login(self.admin, self.cust).get(f'/psa/projects/{self.project.pk}/billing/')
        self.assertContains(r, 'Remaining balance before tax')
        r = _login(self.admin, self.cust).post(f'/psa/billing/schedule/project/{self.project.pk}/add/',
                                               {'kind': 'deposit', 'label': 'Upfront', 'percent': '20'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(BillingScheduleItem.objects.get(project=self.project).amount, D('2000.00'))
        r = _login(self.cust_user, self.cust).post(f'/psa/billing/schedule/project/{self.project.pk}/add/',
                                                   {'kind': 'deposit', 'label': 'Mine', 'amount': '1'})
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertEqual(BillingScheduleItem.objects.filter(project=self.project).count(), 1)

    def test_quote_deposit_follows_to_project(self):
        q = Quote.objects.create(organization=self.cust, client_org=self.cust, title='Rebuild')
        QuoteLineItem.objects.create(quote=q, description='Fee', quantity=1, unit_price=D(4000))
        q.recompute_totals()
        item = dep.add_item(kind='deposit', label='Deposit', user=self.admin, quote=q, percent=D(50))
        self.assertEqual(item.amount, D('2000.00'))
        from psa.models import QuoteSignature
        QuoteSignature.objects.create(quote=q, signed_by_name='Pat', signed_by_email='p@a.test',
                                      signature_data='data:image/png;base64,AA', content_hash=q.content_hash(),
                                      content_json=q.content_json().decode())
        project = q.convert_to_project(user=self.admin)
        item.refresh_from_db()
        self.assertEqual(item.project, project)
