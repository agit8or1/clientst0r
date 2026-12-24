"""73.7 vendor bills (three-way match, approval, accounting push), vendor
returns and credit, received goods billed to the customer once; 73.3 Ingram
environment paths and the TD Synnex catalog.

Provider HTTP is faked (integrations.tests_accounting_completion.Router and
mocked requests sessions); nothing here calls a real distributor or
accounting system.
"""
import time
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import SystemSetting
from integrations.tests_accounting_completion import Router, _Resp
from psa.tests._base import TEST_MIDDLEWARE
from psa.tests.test_procurement_73 import FULL, _Base, _role

BILLING = {'billing_approve_invoices': True, 'billing_manage_charges': True, 'billing_view_invoices': True}


class _BillBase(_Base):
    def setUp(self):
        super().setUp()
        from psa.models import POReceipt, POReceiptLine
        self.receipt = POReceipt.objects.create(po=self.po, received_by=self.user)
        self.rl1 = POReceiptLine.objects.create(receipt=self.receipt, po_line=self.l1, quantity_received=Decimal(2))
        self.rl2 = POReceiptLine.objects.create(receipt=self.receipt, po_line=self.l2, quantity_received=Decimal(6))
        for line, qty in ((self.l1, 2), (self.l2, 6)):
            line.received_quantity = Decimal(qty)
            line.save()
        self.po.status = 'partial'
        self.po.save()
        self.approver = self._user('approver', {**FULL, **BILLING})

    def _input(self, number='INV-1', lines=None, **kw):
        from psa.vendor_bills import BillInput, LineInput
        lines = lines if lines is not None else [
            LineInput('Laptop', Decimal(2), Decimal(900), po_line=self.l1, receipt_line=self.rl1),
            LineInput('Cable', Decimal(6), Decimal(3), po_line=self.l2)]
        return BillInput(vendor_invoice_number=number, bill_date=date(2026, 12, 1), lines=lines, **kw)

    def _bill(self, number='INV-1', lines=None, user=None, **kw):
        from psa.vendor_bills import save_bill
        return save_bill(self.po, self._input(number, lines, **kw), user or self.user)

    def _tolerance(self, **values):
        ss = SystemSetting.get_settings()
        for k, v in values.items():
            setattr(ss, k, Decimal(v))
        ss.save()


class ThreeWayMatchTests(_BillBase):
    def test_exact_bill_matches_and_totals_are_decimal(self):
        bill = self._bill(tax_amount=Decimal('10.00'), shipping_amount=Decimal('5.50'))
        self.assertEqual(bill.match_status, 'matched')
        self.assertEqual(bill.match_problems, [])
        self.assertEqual((bill.subtotal, bill.total), (Decimal('1818.00'), Decimal('1833.50')))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.VendorBill', action='create').exists())

    def test_price_over_tolerance_fails(self):
        from psa.vendor_bills import LineInput
        bill = self._bill(lines=[LineInput('Laptop', Decimal(2), Decimal(910), po_line=self.l1)])
        self.assertEqual(bill.match_status, 'mismatch')
        self.assertEqual([p['kind'] for p in bill.match_problems], ['price'])

    def test_price_within_percent_or_amount_tolerance_matches(self):
        from psa.vendor_bills import LineInput, check_match
        bill = self._bill(lines=[LineInput('Laptop', Decimal(2), Decimal(910), po_line=self.l1)])
        self._tolerance(vendor_bill_price_tolerance_pct='1.5')        # 13.50 allowed on 900
        self.assertEqual(check_match(bill), [])
        self._tolerance(vendor_bill_price_tolerance_pct='0', vendor_bill_price_tolerance_amount='9.99')
        self.assertEqual([p['kind'] for p in check_match(bill)], ['price'])
        self._tolerance(vendor_bill_price_tolerance_amount='10.00')
        self.assertEqual(check_match(bill), [])

    def test_billed_more_than_received_fails_and_quantity_tolerance(self):
        from psa.vendor_bills import LineInput, check_match
        bill = self._bill(lines=[LineInput('Cable', Decimal(7), Decimal(3), po_line=self.l2)])
        self.assertEqual([p['kind'] for p in bill.match_problems], ['quantity_received'])
        self._tolerance(vendor_bill_qty_tolerance_pct='20')           # 6 received -> 7.2 allowed
        self.assertEqual(check_match(bill), [])

    def test_quantity_is_cumulative_across_bills_but_void_does_not_count(self):
        from psa.vendor_bills import LineInput, void_bill
        first = self._bill('A', lines=[LineInput('Cable', Decimal(4), Decimal(3), po_line=self.l2)])
        second = self._bill('B', lines=[LineInput('Cable', Decimal(4), Decimal(3), po_line=self.l2)])
        self.assertEqual(first.match_status, 'matched')
        self.assertEqual(second.match_status, 'mismatch')            # 8 billed, 6 received
        void_bill(first, self.user, reason='entered twice')
        from psa.vendor_bills import check_match
        self.assertEqual(check_match(second), [])

    def test_line_not_on_the_order_never_matches(self):
        from psa.vendor_bills import LineInput
        bill = self._bill(lines=[LineInput('Handling fee', Decimal(1), Decimal(25))])
        self.assertEqual([p['kind'] for p in bill.match_problems], ['not_on_po'])

    def test_duplicate_vendor_invoice_and_unbillable_order_refused(self):
        from psa.vendor_bills import BillError
        self._bill('DUP')
        with self.assertRaises(BillError):
            self._bill('dup')
        self.po.status = 'draft'
        self.po.save()
        with self.assertRaises(BillError):
            self._bill('OTHER')

    def test_settings_page_saves_tolerances(self):
        from psa.billing import config as cfg
        su = User.objects.create_superuser('root', 'r@x.com', 'pw')
        changed = cfg.save_global({'vendor_bill_price_tolerance_pct': '2.5',
                                   'vendor_bill_price_tolerance_amount': '1.00',
                                   'vendor_bill_qty_tolerance_pct': '5'}, actor=su)
        self.assertLessEqual({'vendor_bill_price_tolerance_pct', 'vendor_bill_price_tolerance_amount',
                              'vendor_bill_qty_tolerance_pct'}, set(changed))
        ss = SystemSetting.get_settings()
        self.assertEqual(ss.vendor_bill_price_tolerance_pct, Decimal('2.50'))
        with self.assertRaises(cfg.SettingError):
            cfg.save_global({'vendor_bill_price_tolerance_pct': '-1'}, actor=su)


class ApprovalTests(_BillBase):
    def _mismatched(self):
        from psa.vendor_bills import LineInput
        return self._bill(lines=[LineInput('Laptop', Decimal(2), Decimal(950), po_line=self.l1)])

    def test_matched_bill_is_approved(self):
        from psa.vendor_bills import approve_bill
        bill = approve_bill(self._bill(), self.user)
        self.assertEqual((bill.status, bill.approved_by, bill.override_reason), ('approved', self.user, ''))

    def test_mismatch_blocks_approval_without_override_permission(self):
        from psa.vendor_bills import BillError, approve_bill
        bill = self._mismatched()
        with self.assertRaises(BillError):
            approve_bill(bill, self.user, reason='vendor raised prices')   # no billing_approve_invoices
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'draft')

    def test_mismatch_needs_a_reason_then_is_approved_and_audited(self):
        from psa.vendor_bills import BillError, approve_bill
        bill = self._mismatched()
        with self.assertRaises(BillError):
            approve_bill(bill, self.approver)
        bill = approve_bill(bill, self.approver, reason='Price rise agreed by phone')
        self.assertEqual((bill.status, bill.override_reason), ('approved', 'Price rise agreed by phone'))
        log = AuditLog.objects.filter(object_type='psa.VendorBill', description__contains='despite').get()
        self.assertTrue(log.extra_data['override'])

    def test_approve_needs_permission_and_a_draft(self):
        from psa.vendor_bills import BillError, approve_bill
        clerk = self._user('clerk', {'procurement_view': True, 'procurement_create_po': True})
        bill = self._bill()
        with self.assertRaises(PermissionDenied):
            approve_bill(bill, clerk)
        approve_bill(bill, self.user)
        with self.assertRaises(BillError):
            approve_bill(bill, self.user)

    def test_approved_bill_cannot_be_changed(self):
        from psa.vendor_bills import BillError, approve_bill, save_bill
        bill = approve_bill(self._bill(), self.user)
        with self.assertRaises(BillError):
            save_bill(self.po, self._input('INV-1'), self.user, bill=bill)


class _PushBase(_BillBase):
    provider_type = 'quickbooks_online'

    def setUp(self):
        super().setUp()
        from integrations.models import AccountingConnection
        from integrations.services import accounting_queue as q
        self.q = q
        self.conn = AccountingConnection.objects.create(
            organization=self.org, provider_type=self.provider_type, name='Books', sync_enabled=True,
            is_active=True, bill_expense_account_code='60')
        self.conn.set_credentials({'client_id': 'c', 'client_secret': 's', 'access_token': 't', 'refresh_token': 'r',
                                   'expires_at': time.time() + 3600, 'realm_id': 'realm-1',
                                   'tenant_id': 'tenant-1'})
        self.conn.save()
        self.router = Router()
        p = mock.patch.object(q, 'get_accounting_provider', side_effect=lambda c: self._provider())
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch('time.sleep')
        s.start()
        self.addCleanup(s.stop)
        from psa.vendor_bills import approve_bill
        self.bill = approve_bill(self._bill(shipping_amount=Decimal('12.00')), self.user)

    def _provider(self):
        from integrations.providers.accounting import get_accounting_provider
        self.conn.refresh_from_db()
        p = get_accounting_provider(self.conn)
        p.session = mock.MagicMock()
        p.session.request.side_effect = self.router.request
        return p

    def run_all(self):
        return self.q.process_due(now=timezone.now() + timedelta(days=2))


class QBOVendorBillPushTests(_PushBase):
    def _vendor_routes(self):
        self.router.on('GET', r'/query\?query=select.*Vendor', _Resp(200, {'QueryResponse': {'Vendor': [{'Id': '55'}]}}))

    def test_push_is_queued_once_and_creates_one_bill(self):
        from psa.vendor_bills import queue_push
        job, created = queue_push(self.bill, self.user)
        again, created_again = queue_push(self.bill, self.user)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(job.pk, again.pk)
        self._vendor_routes()
        self.router.on('POST', r'/bill\?requestid=', _Resp(200, {'Bill': {'Id': '777'}}))
        self.run_all()
        job.refresh_from_db()
        self.bill.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.assertEqual((self.bill.accounting_external_id, self.bill.accounting_provider),
                         ('777', 'quickbooks_online'))
        body = self.router.find('POST', r'/bill')[0]['json']
        self.assertEqual(body['VendorRef'], {'value': '55'})
        self.assertEqual(body['DocNumber'], 'INV-1')
        self.assertEqual([ln['Amount'] for ln in body['Line']], [1800.0, 18.0, 12.0])
        self.assertEqual({ln['AccountBasedExpenseLineDetail']['AccountRef']['value'] for ln in body['Line']}, {'60'})
        self.assertIn(job.payload['key'], body['PrivateNote'])
        # Replays: the job is done, a new queue call returns it, nothing is sent again.
        queue_push(self.bill, self.user)
        self.run_all()
        self.assertEqual(len(self.router.find('POST', r'/bill')), 1)

    def test_unknown_outcome_is_reconciled_not_duplicated(self):
        from psa.vendor_bills import queue_push
        job, _ = queue_push(self.bill, self.user)
        self._vendor_routes()
        self.router.on('POST', r'/bill\?requestid=', requests.Timeout('read timed out'))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'retry')
        self.router.on('GET', r'/query\?query=select.*Bill', _Resp(200, {'QueryResponse': {'Bill': [
            {'Id': '778', 'PrivateNote': f'Clientst0r push key: {job.payload["key"]}'}]}}))
        self.run_all()
        job.refresh_from_db()
        self.bill.refresh_from_db()
        self.assertEqual(job.state, 'succeeded')
        self.assertEqual(self.bill.accounting_external_id, '778')
        self.assertEqual(len(self.router.find('POST', r'/bill')), 1)

    def test_refusal_is_recorded_and_retryable(self):
        from psa.vendor_bills import queue_push
        job, _ = queue_push(self.bill, self.user)
        self._vendor_routes()
        self.router.on('POST', r'/bill\?requestid=', _Resp(400, {'Fault': 'bad account'}), _Resp(200, {'Bill': {'Id': '9'}}))
        self.run_all()
        job.refresh_from_db()
        self.bill.refresh_from_db()
        self.assertEqual(job.state, 'dead')
        self.assertIn('needs review', self.bill.last_push_error)
        self.assertTrue(self.q.retry_job(job, user=self.user))
        self.router.on('GET', r'/query\?query=select.*Bill', _Resp(200, {'QueryResponse': {}}))
        self.run_all()
        job.refresh_from_db()
        self.bill.refresh_from_db()
        self.assertEqual((job.state, self.bill.accounting_external_id, self.bill.last_push_error),
                         ('succeeded', '9', ''))

    def test_missing_expense_account_stops_before_anything_is_sent(self):
        from psa.vendor_bills import queue_push
        self.conn.bill_expense_account_code = ''
        self.conn.save()
        job, _ = queue_push(self.bill, self.user)
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'dead')
        self.assertIn('expense account', job.last_error)
        self.assertEqual(self.router.calls, [])

    def test_only_approved_bills_with_a_connection_are_queued(self):
        from psa.models import VendorBill
        from psa.vendor_bills import BillError, queue_push
        VendorBill.objects.filter(pk=self.bill.pk).update(status='draft')
        self.bill.refresh_from_db()
        with self.assertRaises(BillError):
            queue_push(self.bill, self.user)
        VendorBill.objects.filter(pk=self.bill.pk).update(status='approved')
        self.bill.refresh_from_db()
        self.conn.sync_enabled = False
        self.conn.save()
        with self.assertRaises(BillError):
            queue_push(self.bill, self.user)


class XeroVendorBillPushTests(_PushBase):
    provider_type = 'xero'

    def test_bill_is_an_accpay_invoice_with_idempotency_key(self):
        from psa.vendor_bills import queue_push
        job, _ = queue_push(self.bill, self.user)
        self.router.on('GET', r'/Contacts\?where=', _Resp(200, {'Contacts': [{'ContactID': 'SUP-1'}]}))
        self.router.on('POST', r'/Invoices$', _Resp(200, {'Invoices': [{'InvoiceID': 'XB-1'}]}))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        call = self.router.find('POST', r'/Invoices$')[0]
        inv = call['json']['Invoices'][0]
        self.assertEqual(call['headers']['Idempotency-Key'], job.request_id)
        self.assertEqual((inv['Type'], inv['InvoiceNumber'], inv['Contact']['ContactID']), ('ACCPAY', 'INV-1', 'SUP-1'))
        self.assertIn(job.payload['key'], inv['Reference'])
        self.assertEqual([li['AccountCode'] for li in inv['LineItems']], ['60', '60', '60'])


class VendorRMATests(_BillBase):
    def _rma(self, qty='1', **extra):
        from psa.vendor_rma import create_rma
        return create_rma(self.po, self.user, {f'return_qty_{self.rl1.pk}': qty, 'reason': 'Dead on arrival',
                                               **extra})

    def _credited(self, amount='900.00'):
        from psa.vendor_rma import set_status
        rma = self._rma()
        for status in ('authorized', 'shipped'):
            rma = set_status(rma, self.user, status)
        return set_status(rma, self.user, 'credited', credit_received=amount)

    def test_return_records_expected_credit_and_cannot_exceed_received(self):
        from psa.vendor_bills import BillError
        rma = self._rma('1')
        self.assertEqual((rma.credit_expected, rma.status), (Decimal('900.00'), 'requested'))
        self.assertTrue(rma.rma_number.startswith('RMA-'))
        with self.assertRaises(BillError):
            self._rma('2')                      # 2 received, 1 already being returned
        self.assertTrue(AuditLog.objects.filter(object_type='psa.VendorRMA').exists())

    def test_status_flow_and_credit_needs_an_amount(self):
        from psa.vendor_bills import BillError
        from psa.vendor_rma import set_status
        rma = self._rma()
        with self.assertRaises(BillError):
            set_status(rma, self.user, 'credited', credit_received='900')   # not shipped yet
        rma = set_status(rma, self.user, 'authorized', vendor_reference='V-RMA-9')
        rma = set_status(rma, self.user, 'shipped')
        with self.assertRaises(BillError):
            set_status(rma, self.user, 'credited', credit_received='')
        rma = set_status(rma, self.user, 'credited', credit_received='850.00')
        self.assertEqual((rma.status, rma.credit_received, rma.vendor_reference),
                         ('credited', Decimal('850.00'), 'V-RMA-9'))

    def test_credit_applied_to_a_later_bill_and_used_up(self):
        from psa.vendor_bills import BillError
        from psa.vendor_rma import apply_credit
        rma = self._credited('900.00')
        bill = self._bill('LATER')
        apply_credit(rma, bill, self.user, '500.00')
        bill.refresh_from_db()
        self.assertEqual((bill.credit_applied, bill.total), (Decimal('500.00'), Decimal('1318.00')))
        rma.refresh_from_db()
        self.assertEqual(rma.credit_available, Decimal('400.00'))
        with self.assertRaises(BillError):
            apply_credit(rma, bill, self.user, '100.00')      # one application per return and bill
        with self.assertRaises(BillError):
            apply_credit(rma, self._bill('THIRD', lines=self._input().lines[1:]), self.user, '400.01')

    def test_credit_from_another_vendor_refused_and_void_releases_credit(self):
        from psa.vendor_bills import BillError, void_bill
        from psa.vendor_rma import apply_credit
        rma = self._credited('900.00')
        bill = self._bill('LATER')
        from psa.models import VendorRMA
        VendorRMA.objects.filter(pk=rma.pk).update(vendor_name='Someone Else')
        rma.refresh_from_db()
        with self.assertRaises(BillError):
            apply_credit(rma, bill, self.user, '10')
        VendorRMA.objects.filter(pk=rma.pk).update(vendor_name=self.po.vendor_name)
        rma.refresh_from_db()
        apply_credit(rma, bill, self.user, '900')
        rma.refresh_from_db()
        self.assertEqual(rma.credit_available, Decimal('0.00'))
        void_bill(bill, self.user, reason='wrong invoice')
        rma.refresh_from_db()
        self.assertEqual(rma.credit_available, Decimal('900.00'))

    def test_credit_on_a_bill_is_pushed_as_a_negative_line(self):
        from integrations.providers.accounting.base import BaseAccountingProvider
        from psa.vendor_rma import apply_credit
        rma = self._credited('100.00')
        bill = self._bill('LATER')
        apply_credit(rma, bill, self.user, '100')
        bill.refresh_from_db()
        conn = mock.Mock(bill_expense_account_code='60')
        conn.name = 'Books'
        rows = BaseAccountingProvider.vendor_bill_rows(mock.Mock(connection=conn), bill)
        self.assertEqual(rows[-1]['amount'], Decimal('-100.00'))


class CustomerBillingTests(_BillBase):
    def setUp(self):
        super().setUp()
        self.biller = self._user('biller', {**FULL, **BILLING})
        Membership.objects.create(user=self.biller, organization=self.client_org, role=Role.ADMIN,
                                  role_template=_role('r-biller-client', **BILLING), is_active=True)

    def test_received_lines_become_charges_once(self):
        from psa.models import Charge
        from psa.po_customer_billing import bill_received
        charges = bill_received(self.po, self.biller, {self.rl1.pk: '1100.00', self.rl2.pk: '5'})
        self.assertEqual(len(charges), 2)
        self.assertEqual(sorted(c.amount for c in charges), [Decimal('30.00'), Decimal('2200.00')])
        self.assertTrue(all(c.client_org == self.client_org and not c.invoiced for c in charges))
        # A second click, a retry: nothing more.
        self.assertEqual(bill_received(self.po, self.biller, {self.rl1.pk: '1100.00', self.rl2.pk: '5'}), [])
        self.assertEqual(Charge.objects.filter(client_org=self.client_org).count(), 2)
        self.rl1.refresh_from_db()
        self.assertIsNotNone(self.rl1.customer_charge_id)

    def test_returned_units_are_not_billed(self):
        from psa.po_customer_billing import bill_received
        from psa.vendor_rma import create_rma
        create_rma(self.po, self.user, {f'return_qty_{self.rl1.pk}': '1', 'reason': 'DOA'})
        charges = bill_received(self.po, self.biller, {self.rl1.pk: '1000'})
        self.assertEqual(charges[0].amount, Decimal('1000.00'))     # 1 of 2 units

    def test_quote_sourced_order_is_billed_by_its_quote_not_here(self):
        from psa.models import Quote
        from psa.po_customer_billing import bill_received
        from psa.vendor_bills import BillError
        quote = Quote.objects.create(organization=self.org, client_org=self.client_org, title='Q')
        self.po.source_quote = quote
        self.po.save()
        with self.assertRaises(BillError):
            bill_received(self.po, self.biller, {self.rl1.pk: '1000'})

    def test_needs_billing_permission_for_the_customer(self):
        from psa.po_customer_billing import bill_received
        with self.assertRaises(PermissionDenied):
            bill_received(self.po, self.user, {self.rl1.pk: '1000'})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorBillViewTests(_BillBase):
    def _post_bill(self, client):
        return client.post(f'/psa/purchase-orders/{self.po.pk}/bills/new/', {
            'vendor_invoice_number': 'WEB-1', 'bill_date': '2026-12-02', 'tax_amount': '', 'shipping_amount': '',
            'li_po_line': [str(self.l1.pk), str(self.l2.pk)], 'li_description': ['', ''], 'li_sku': ['', ''],
            'li_quantity': ['2', '6'], 'li_unit_price': ['900', '3'], 'li_gl_account_code': ['', ''],
            'li_receipt_line': ['', '']})

    def test_enter_approve_and_see_a_bill(self):
        from psa.models import VendorBill
        c = self._client()
        self.assertEqual(c.get(f'/psa/purchase-orders/{self.po.pk}/bills/new/').status_code, 200)
        r = self._post_bill(c)
        bill = VendorBill.objects.get()
        self.assertRedirects(r, f'/psa/vendor-bills/{bill.pk}/', fetch_redirect_response=False)
        self.assertEqual(bill.match_status, 'matched')
        self.assertEqual(c.get(f'/psa/vendor-bills/{bill.pk}/').status_code, 200)
        self.assertEqual(c.get('/psa/vendor-bills/').status_code, 200)
        self.assertEqual(c.get(f'/psa/purchase-orders/{self.po.pk}/').status_code, 200)
        c.post(f'/psa/vendor-bills/{bill.pk}/approve/')
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'approved')

    def test_bad_input_is_shown_and_nothing_saved(self):
        from psa.models import VendorBill
        r = self._client().post(f'/psa/purchase-orders/{self.po.pk}/bills/new/', {
            'vendor_invoice_number': 'X', 'bill_date': '2026-12-02', 'li_po_line': [str(self.l1.pk)],
            'li_description': [''], 'li_sku': [''], 'li_quantity': ['abc'], 'li_unit_price': ['1'],
            'li_gl_account_code': [''], 'li_receipt_line': ['']})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(VendorBill.objects.exists())

    def test_another_organization_cannot_reach_the_bill(self):
        bill = self._bill()
        outsider = self._user('outsider', {**FULL, **BILLING}, org=self.other)
        c = self._client(outsider, current=self.other)
        self.assertEqual(c.get(f'/psa/vendor-bills/{bill.pk}/').status_code, 404)
        self.assertEqual(c.post(f'/psa/vendor-bills/{bill.pk}/approve/').status_code, 404)
        self.assertEqual(c.get(f'/psa/purchase-orders/{self.po.pk}/bills/new/').status_code, 404)
        self.assertNotContains(c.get('/psa/vendor-bills/'), 'INV-1')
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'draft')

    def test_customer_users_are_refused(self):
        bill = self._bill()
        customer = User.objects.create_user('cust', 'c@x.com', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN,
                                  role_template=_role('r-cust', **FULL, **BILLING), is_active=True)
        c = self._client(customer)
        self.assertEqual(c.get(f'/psa/vendor-bills/{bill.pk}/').status_code, 403)
        self.assertEqual(c.get('/psa/vendor-bills/').status_code, 403)

    def test_viewer_without_entry_permission_cannot_enter_bills(self):
        viewer = self._user('viewer', {'procurement_view': True})
        self.assertEqual(self._post_bill(self._client(viewer)).status_code, 403)

    def test_return_and_customer_billing_pages(self):
        c = self._client()
        self.assertEqual(c.get(f'/psa/purchase-orders/{self.po.pk}/returns/new/').status_code, 200)
        r = c.post(f'/psa/purchase-orders/{self.po.pk}/returns/new/', {f'return_qty_{self.rl2.pk}': '2',
                                                                         'reason': 'Wrong length'})
        from psa.models import VendorRMA
        rma = VendorRMA.objects.get()
        self.assertRedirects(r, f'/psa/vendor-returns/{rma.pk}/', fetch_redirect_response=False)
        self.assertEqual(c.get(f'/psa/vendor-returns/{rma.pk}/').status_code, 200)
        self.assertEqual(c.get(f'/psa/purchase-orders/{self.po.pk}/bill-customer/').status_code, 200)


class IngramEnvironmentTests(TestCase):
    def _provider(self, env):
        from integrations.models import DistributorConnection
        from integrations.providers.distributors.ingram_xvantage import (
            IngramXvantageProvider,
        )
        conn = DistributorConnection.objects.create(name=f'Ingram {env}', provider_type='ingram_xvantage',
                                                    api_environment=env)
        conn.set_credentials({'client_id': 'a', 'client_secret': 'b', 'customer_number': 'C1'})
        conn.save()
        p = IngramXvantageProvider(conn)
        p._token, p._token_expires_at = 'tok', time.time() + 600
        p.session = mock.MagicMock()
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {'catalog': []}
        p.session.get.return_value = resp
        p.session.post.return_value = resp
        return p

    def _urls(self, p):
        p.list_products(search='x')
        p.get_pricing('SKU1')
        p.get_order_status('O-1')
        return [c.args[0] for c in p.session.get.call_args_list + p.session.post.call_args_list]

    def test_production_never_calls_sandbox_paths(self):
        urls = self._urls(self._provider('production'))
        self.assertTrue(urls)
        self.assertTrue(all('/sandbox' not in u for u in urls), urls)
        self.assertIn('https://api.ingrammicro.com:443/resellers/v6/catalog', urls)

    def test_sandbox_uses_sandbox_paths(self):
        urls = self._urls(self._provider('sandbox'))
        self.assertTrue(all('/sandbox/resellers/' in u for u in urls), urls)

    def test_order_placement_follows_the_setting(self):
        p = self._provider('production')
        p.session.post.return_value.json.return_value = {'ingramOrderNumber': 'IM1'}
        p.place_order(items=[{'sku': 'S', 'qty': 1}], ship_to={})
        self.assertEqual(p.session.post.call_args.args[0], 'https://api.ingrammicro.com:443/resellers/v6/orders')

    def test_upgrade_keeps_existing_ingram_connections_on_sandbox(self):
        import importlib

        from django.apps import apps

        from integrations.models import DistributorConnection
        mig = importlib.import_module('integrations.migrations.0056_vendor_bills_distributor_environment')
        conn = DistributorConnection.objects.create(name='Old', provider_type='ingram_xvantage')
        other = DistributorConnection.objects.create(name='TDS', provider_type='synnex')
        mig.keep_ingram_on_sandbox(apps, None)
        conn.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((conn.api_environment, other.api_environment), ('sandbox', 'production'))

    def test_invoice_details_are_normalised_with_decimal_strings(self):
        p = self._provider('production')
        p.session.get.return_value.json.return_value = {'serviceresponse': {'invoiceDetailsResponse': {
            'invoiceNumber': '10-1', 'invoiceDate': '2026-12-01', 'lines': [
                {'ingramPartNumber': 'LAP-1', 'productDescription': 'Laptop', 'quantity': 2, 'unitPrice': 899.99}],
            'summary': {'totals': {'totalTaxAmount': 12.5, 'freightAmount': 0},
                        'miscCharges': [{'chargeDescription': 'Freight', 'chargeAmount': '7.25'}]}}}}
        out = p.get_invoice('10-1')
        self.assertIn('/resellers/v6.1/invoices/10-1', p.session.get.call_args.args[0])
        self.assertEqual((out['tax'], out['shipping'], out['lines'][0]['unit_price']), ('12.5', '7.25', '899.99'))

    def test_synnex_catalog_is_reported_unavailable(self):
        from integrations.models import DistributorConnection
        from integrations.providers.base import ProviderError
        from integrations.providers.distributors.synnex import TDSynnexProvider
        p = TDSynnexProvider(DistributorConnection.objects.create(name='TDS', provider_type='synnex'))
        self.assertFalse(p.supports_catalog)
        with self.assertRaises(ProviderError):
            p.list_products()


class DistributorInvoiceImportTests(_BillBase):
    def test_import_builds_a_draft_bill_matched_by_sku(self):
        from integrations.models import DistributorConnection
        from psa.models import DistributorOrder
        from psa.vendor_bills import import_from_distributor
        conn = DistributorConnection.objects.create(name='Ingram', provider_type='ingram_xvantage')
        order = DistributorOrder.objects.create(po=self.po, connection=conn, connection_name='Ingram',
                                                external_order_id='IM1')
        fake = mock.Mock()
        fake.get_invoice.return_value = {'invoice_number': '10-1', 'invoice_date': '2026-12-01', 'tax': '0',
                                         'shipping': '7.25', 'lines': [
                                             {'sku': 'lap-1', 'description': 'Laptop', 'quantity': '2',
                                              'unit_price': '900'}]}
        with mock.patch('integrations.providers.distributors.get_distributor_provider', return_value=fake):
            bill = import_from_distributor(self.po, order, '10-1', self.user)
        self.assertEqual((bill.source, bill.distributor_order, bill.match_status), ('distributor', order, 'matched'))
        self.assertEqual(bill.lines.get().po_line, self.l1)
        self.assertEqual(bill.total, Decimal('1807.25'))

    def test_distributor_without_invoice_data_says_so(self):
        from integrations.models import DistributorConnection
        from psa.models import DistributorOrder
        from psa.vendor_bills import BillError, import_from_distributor
        conn = DistributorConnection.objects.create(name='Pax', provider_type='pax8')
        order = DistributorOrder.objects.create(po=self.po, connection=conn, connection_name='Pax')
        with self.assertRaises(BillError):
            import_from_distributor(self.po, order, 'X', self.user)
