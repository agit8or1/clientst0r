"""Phase 71.4-71.10: accounting completion for QuickBooks Online and Xero.

Provider HTTP is faked at the requests.Session level (as in
tests_invoice_push_safety), so the real retry / ambiguity handling in
BaseAccountingProvider runs. The request shapes follow the providers'
documented APIs; they have not been exercised against a real sandbox company
(roadmap 71.11).
"""
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock
from urllib.parse import parse_qs, urlparse

import requests
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Organization
from integrations.models import (
    AccountingConnection,
    AccountingCustomerLink,
    AccountingSyncJob,
    AccountingWebhookEvent,
    InvoicePushAttempt,
)
from integrations.providers.accounting import get_accounting_provider
from integrations.services import accounting_queue as q
from integrations.services.invoice_push import push_invoice_safely

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]


class _Resp:
    def __init__(self, status=200, payload=None, text=''):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)
        self.headers = {}

    def json(self):
        return self._payload


class Router:
    """Scripted provider API. `on(method, pattern, *responses)`: the pattern
    is a regex searched in 'path?query'; responses are served in order, the
    last one repeating. An Exception instance is raised instead."""

    def __init__(self):
        self.routes = []
        self.calls = []

    def on(self, method, pattern, *responses):
        self.routes.append((method, re.compile(pattern), list(responses)))
        return self

    def request(self, method, url, headers=None, timeout=None, json=None, **kw):
        parsed = urlparse(url)
        full = parsed.path + ('?' + parsed.query if parsed.query else '')
        self.calls.append({'method': method, 'path': parsed.path, 'full': full,
                           'query': parse_qs(parsed.query), 'json': json,
                           'headers': dict(headers or {}), 'timeout': timeout})
        for m, rx, responses in self.routes:
            if m == method and rx.search(full):
                r = responses[0] if len(responses) == 1 else responses.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError(f'unexpected {method} {full}')

    def find(self, method, pattern):
        rx = re.compile(pattern)
        return [c for c in self.calls if c['method'] == method and rx.search(c['full'])]


class _Base(TestCase):
    provider_type = 'quickbooks_online'

    def setUp(self):
        from psa.models import Invoice, InvoiceLineItem
        self.org = Organization.objects.create(name='AcctMSP', slug='acct-msp')
        self.client_org = Organization.objects.create(name='AcctClient', slug='acct-client')
        self.conn = AccountingConnection.objects.create(
            organization=self.org, provider_type=self.provider_type,
            name='Books', sync_enabled=True, is_active=True,
            payment_account_code='090', default_item_id='1')
        self.conn.set_credentials({
            'client_id': 'cid', 'client_secret': 'sec', 'access_token': 'tok',
            'refresh_token': 'ref', 'expires_at': time.time() + 3600,
            'realm_id': 'realm-1', 'tenant_id': 'tenant-1', 'webhook_key': 'hook-secret',
        })
        self.conn.save()
        AccountingCustomerLink.objects.create(
            organization=self.org, connection=self.conn, client_org=self.client_org,
            provider_customer_id='CUST-1')
        self.invoice = Invoice.objects.create(
            organization=self.org, client_org=self.client_org, title='Monthly',
            invoice_date=date(2026, 11, 1), status='sent')
        InvoiceLineItem.objects.create(invoice=self.invoice, description='Managed services',
                                       quantity=1, unit_price=Decimal('500'), is_taxable=False)
        self.invoice.recompute_totals()
        self.invoice.accounting_provider = self.provider_type
        self.invoice.accounting_external_id = '100' if self.provider_type == 'quickbooks_online' else 'XINV-1'
        self.invoice.save()
        self.router = Router()
        patcher = mock.patch.object(q, 'get_accounting_provider', side_effect=lambda c: self.provider())
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = mock.patch('time.sleep')
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def provider(self):
        self.conn.refresh_from_db()
        p = get_accounting_provider(self.conn)
        p.session = mock.MagicMock()
        p.session.request.side_effect = self.router.request
        return p

    def run_all(self):
        return q.process_due(now=timezone.now() + timedelta(days=2))


# ---------------------------------------------------------------------------
# 71.5 — tax mapping in the pushes
# ---------------------------------------------------------------------------

class TaxMappingPushTests(_Base):

    def _qbo_push_body(self):
        from psa.models import Invoice
        inv = Invoice.objects.create(organization=self.org, client_org=self.client_org, title='Tax',
                                     invoice_date=date(2026, 11, 2), tax_rate=Decimal('0.1'))
        from psa.models import InvoiceLineItem
        InvoiceLineItem.objects.create(invoice=inv, description='Laptop', quantity=1,
                                       unit_price=Decimal('100'), is_taxable=True)
        inv.recompute_totals()
        inv.refresh_from_db()
        self.router.on('POST', r'/invoice\?requestid=', _Resp(200, {'Invoice': {'Id': '201'}}))
        res = push_invoice_safely(inv, self.conn, self.provider())
        self.assertTrue(res['success'], res)
        return inv, self.router.find('POST', r'/invoice\?')[0]['json']

    def test_no_tax_configuration_sends_no_tax_fields(self):
        _inv, body = self._qbo_push_body()
        self.assertNotIn('TxnTaxDetail', body)
        self.assertNotIn('TaxCodeRef', body['Line'][0]['SalesItemLineDetail'])

    def test_configured_tax_sends_codes_and_the_billed_total(self):
        from tax.models import TaxCategory, TaxSettings
        TaxSettings.objects.create(organization=None, mode='flat')
        TaxCategory.objects.create(organization=None, code='goods', name='Goods', kind='goods',
                                   is_default=True, qbo_tax_code_id='7', xero_tax_type='OUTPUT2')
        inv, body = self._qbo_push_body()
        self.assertEqual(body['Line'][0]['SalesItemLineDetail']['TaxCodeRef'], {'value': '7'})
        self.assertEqual(body['TxnTaxDetail'], {'TotalTax': float(inv.tax_amount)})
        self.assertEqual(float(inv.tax_amount), 10.0)

    def test_accounting_system_authoritative_sends_codes_but_no_amount(self):
        from tax.models import TaxCategory, TaxSettings
        TaxSettings.objects.create(organization=None, mode='flat', authoritative_system='accounting')
        TaxCategory.objects.create(organization=None, code='goods', name='Goods', kind='goods',
                                   is_default=True, qbo_tax_code_id='7')
        _inv, body = self._qbo_push_body()
        self.assertEqual(body['Line'][0]['SalesItemLineDetail']['TaxCodeRef'], {'value': '7'})
        self.assertNotIn('TxnTaxDetail', body)

    def test_stale_calculation_is_refused_before_anything_is_sent(self):
        from psa.models import Invoice, InvoiceLineItem
        from tax import services
        from tax.models import ManualTaxRate, TaxCategory, TaxSettings
        TaxSettings.objects.create(organization=None, mode='manual')
        TaxCategory.objects.create(organization=None, code='goods', name='Goods', kind='goods',
                                   is_default=True, qbo_tax_code_id='3')
        ManualTaxRate.objects.create(organization=None, name='CA', rate=Decimal('0.1'), state='CA')
        self.client_org.state, self.client_org.country = 'CA', 'United States'
        self.client_org.street_address, self.client_org.city = '1 Main St', 'San Francisco'
        self.client_org.postal_code = '94105'
        self.client_org.save()
        inv = Invoice.objects.create(organization=self.client_org, client_org=self.client_org, title='S',
                                     invoice_date=date(2026, 11, 3))
        li = InvoiceLineItem.objects.create(invoice=inv, description='Laptop', quantity=1,
                                            unit_price=Decimal('100'))
        inv.recompute_totals()
        services.calculate_tax(inv)
        li.unit_price = Decimal('150')
        li.save()
        provider = self.provider()
        conn_for = self.conn
        res = push_invoice_safely(inv, conn_for, provider)
        self.assertEqual(res['outcome'], 'refused', res)
        self.assertIn('Recalculate tax', res['error'])
        self.assertEqual(self.router.find('POST', r'.'), [])


class XeroTaxMappingTests(_Base):
    provider_type = 'xero'

    def test_line_tax_type_and_exclusive_amounts(self):
        from psa.models import Invoice, InvoiceLineItem
        from tax.models import TaxCategory, TaxSettings
        TaxSettings.objects.create(organization=None, mode='flat')
        TaxCategory.objects.create(organization=None, code='goods', name='Goods', kind='goods',
                                   is_default=True, xero_tax_type='OUTPUT2')
        inv = Invoice.objects.create(organization=self.org, client_org=self.client_org, title='Tax',
                                     invoice_date=date(2026, 11, 2), tax_rate=Decimal('0.1'))
        InvoiceLineItem.objects.create(invoice=inv, description='Laptop', quantity=1,
                                       unit_price=Decimal('100'))
        inv.recompute_totals()
        self.router.on('POST', r'/Invoices$', _Resp(200, {'Invoices': [{'InvoiceID': 'XNEW'}]}))
        res = push_invoice_safely(inv, self.conn, self.provider())
        self.assertTrue(res['success'], res)
        body = self.router.find('POST', r'/Invoices$')[0]['json']['Invoices'][0]
        self.assertEqual(body['LineAmountTypes'], 'Exclusive')
        self.assertEqual(body['LineItems'][0]['TaxType'], 'OUTPUT2')


# ---------------------------------------------------------------------------
# 71.4 — invoice update and void (QBO), with 71.8 retry behaviour
# ---------------------------------------------------------------------------

class QBOUpdateVoidTests(_Base):

    def _current(self, **extra):
        row = {'Id': '100', 'SyncToken': '3', 'Balance': 500, 'TotalAmt': 500, 'PrivateNote': 'Clientst0r push key: k'}
        row.update(extra)
        return _Resp(200, {'Invoice': row})

    def test_update_is_queued_and_sent_as_sparse_update(self):
        job = q.on_invoice_changed(self.invoice)
        self.assertEqual(job.kind, 'update_invoice')
        self.router.on('GET', r'/invoice/100$', self._current())
        self.router.on('POST', r'/invoice\?requestid=', _Resp(200, {'Invoice': {'Id': '100'}}))
        counts = self.run_all()
        self.assertEqual(counts['run'], 1)
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        post = self.router.find('POST', r'/invoice\?')[0]
        self.assertEqual(post['query']['requestid'], [job.request_id])
        self.assertEqual(post['json']['SyncToken'], '3')
        self.assertTrue(post['json']['sparse'])
        self.assertEqual(post['json']['Line'][0]['Amount'], 500.0)
        self.assertNotIn('PrivateNote', post['json'])

    def test_an_unchanged_invoice_is_not_sent_again(self):
        job = q.on_invoice_changed(self.invoice)
        AccountingSyncJob.objects.filter(pk=job.pk).update(state='succeeded')
        self.assertIsNone(q.on_invoice_changed(self.invoice))
        job.refresh_from_db()
        self.assertEqual(job.duplicate_hits, 0)

    def test_a_second_change_while_queued_is_coalesced(self):
        first = q.on_invoice_changed(self.invoice)
        second = q.on_invoice_changed(self.invoice)
        self.assertEqual(first.pk, second.pk)
        second.refresh_from_db()
        self.assertEqual(second.duplicate_hits, 1)
        self.assertEqual(AccountingSyncJob.objects.count(), 1)

    def test_void_supersedes_a_waiting_update_and_voids_in_qbo(self):
        update = q.on_invoice_changed(self.invoice)
        self.invoice.status = 'void'
        self.invoice.save()
        void = q.on_invoice_changed(self.invoice)
        update.refresh_from_db()
        self.assertEqual(update.state, 'cancelled')
        self.router.on('GET', r'/invoice/100$', self._current())
        self.router.on('POST', r'/invoice\?operation=void', _Resp(200, {'Invoice': {'Id': '100'}}))
        self.run_all()
        void.refresh_from_db()
        self.assertEqual(void.state, 'succeeded', void.last_error)
        post = self.router.find('POST', r'operation=void')[0]
        self.assertEqual(post['json'], {'Id': '100', 'SyncToken': '3'})
        self.assertEqual(post['query']['requestid'], [void.request_id])
        # The same void event again is refused, not queued twice.
        again = q.on_invoice_changed(self.invoice)
        self.assertEqual(again.pk, void.pk)
        self.assertEqual(AccountingSyncJob.objects.filter(kind='void_invoice').count(), 1)

    def test_already_voided_needs_no_write(self):
        self.invoice.status = 'void'
        self.invoice.save()
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/invoice/100$', self._current(PrivateNote='Voided'))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded')
        self.assertEqual(self.router.find('POST', r'.'), [])

    def test_a_refusal_stops_for_review_and_flags_the_invoice(self):
        self.invoice.status = 'void'
        self.invoice.save()
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/invoice/100$', self._current())
        self.router.on('POST', r'operation=void', _Resp(400, text='has payments applied'))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'dead')
        self.assertEqual(job.attempts, 1)
        self.invoice.refresh_from_db()
        self.assertIn('needs review', self.invoice.last_push_error)

    def test_a_5xx_waits_and_retries_with_the_same_request_id(self):
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/invoice/100$', self._current())
        self.router.on('POST', r'/invoice\?requestid=', _Resp(503, text='busy'),
                       _Resp(200, {'Invoice': {'Id': '100'}}))
        q.process_due()
        job.refresh_from_db()
        self.assertEqual(job.state, 'retry')
        self.assertGreater(job.next_attempt_at, timezone.now() + timedelta(seconds=50))
        # Not due yet: a normal run leaves it alone.
        self.assertEqual(q.process_due()['run'], 0)
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded')
        ids = [c['query']['requestid'][0] for c in self.router.find('POST', r'/invoice\?')]
        self.assertEqual(ids, [job.request_id, job.request_id])

    def test_retries_are_bounded(self):
        job = q.on_invoice_changed(self.invoice)
        job.max_attempts = 2
        job.save()
        self.router.on('GET', r'/invoice/100$', self._current())
        self.router.on('POST', r'/invoice\?requestid=', _Resp(503, text='busy'))
        self.run_all()
        self.run_all()
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'dead')
        self.assertEqual(job.attempts, 2)
        self.assertIn('gave up', job.last_error)

    def test_nothing_runs_for_a_connection_with_sync_disabled(self):
        q.on_invoice_changed(self.invoice)
        AccountingConnection.objects.filter(pk=self.conn.pk).update(sync_enabled=False)
        self.assertEqual(self.run_all()['run'], 0)

    def test_not_pushed_invoices_are_not_queued(self):
        self.invoice.accounting_external_id = ''
        self.invoice.save()
        self.assertIsNone(q.on_invoice_changed(self.invoice))

    def test_stale_running_job_is_released(self):
        job = q.on_invoice_changed(self.invoice)
        AccountingSyncJob.objects.filter(pk=job.pk).update(
            state='running', locked_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(q.release_stale(), 1)
        job.refresh_from_db()
        self.assertEqual(job.state, 'retry')


class XeroUpdateVoidTests(_Base):
    provider_type = 'xero'

    def _current(self, status='AUTHORISED'):
        return _Resp(200, {'Invoices': [{'InvoiceID': 'XINV-1', 'Status': status, 'AmountDue': 500,
                                         'Total': 500}]})

    def test_void_of_an_approved_invoice(self):
        self.invoice.status = 'void'
        self.invoice.save()
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/Invoices/XINV-1$', self._current())
        self.router.on('POST', r'/Invoices/XINV-1$', _Resp(200, {'Invoices': [{'InvoiceID': 'XINV-1'}]}))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        post = self.router.find('POST', r'/Invoices/XINV-1$')[0]
        self.assertEqual(post['json']['Invoices'][0]['Status'], 'VOIDED')
        self.assertEqual(post['headers']['Idempotency-Key'], job.request_id)

    def test_a_draft_is_deleted_instead(self):
        self.invoice.status = 'void'
        self.invoice.save()
        q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/Invoices/XINV-1$', self._current('DRAFT'))
        self.router.on('POST', r'/Invoices/XINV-1$', _Resp(200, {'Invoices': [{'InvoiceID': 'XINV-1'}]}))
        self.run_all()
        self.assertEqual(self.router.find('POST', r'.')[0]['json']['Invoices'][0]['Status'], 'DELETED')

    def test_update_sends_line_items(self):
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/Invoices/XINV-1$', self._current())
        self.router.on('POST', r'/Invoices/XINV-1$', _Resp(200, {'Invoices': [{'InvoiceID': 'XINV-1'}]}))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        body = self.router.find('POST', r'.')[0]['json']['Invoices'][0]
        self.assertEqual(body['LineItems'][0]['UnitAmount'], 500.0)

    def test_a_voided_xero_invoice_is_never_revived(self):
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/Invoices/XINV-1$', self._current('VOIDED'))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'dead')
        self.assertEqual(self.router.find('POST', r'.'), [])


# ---------------------------------------------------------------------------
# 71.4 — credit memos
# ---------------------------------------------------------------------------

class QBOCreditMemoTests(_Base):

    def test_memo_is_created_positive_and_applied_to_its_invoice(self):
        memo = self.invoice.create_credit_memo(amount=Decimal('100.00'), reason='goodwill')
        job = q.on_credit_memo_issued(memo)
        self.assertEqual(job.kind, 'push_credit_memo')
        self.router.on('POST', r'/creditmemo\?requestid=', _Resp(200, {'CreditMemo': {'Id': '900'}}))
        self.router.on('GET', r'/invoice/100$', _Resp(200, {'Invoice': {'Id': '100', 'Balance': 500,
                                                                        'TotalAmt': 500}}))
        self.router.on('POST', r'/payment\?requestid=', _Resp(200, {'Payment': {'Id': '950'}}))
        self.run_all()
        job.refresh_from_db()
        memo.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.assertEqual(memo.accounting_external_id, '900')
        body = self.router.find('POST', r'/creditmemo')[0]['json']
        self.assertEqual(body['Line'][0]['Amount'], 100.0)
        self.assertEqual(body['DocNumber'], memo.invoice_number[:21])
        self.assertIn(job.payload['key'], body['PrivateNote'])
        apply = self.router.find('POST', r'/payment\?')[0]
        self.assertEqual(apply['json']['TotalAmt'], 0)
        linked = {line['LinkedTxn'][0]['TxnType']: line['LinkedTxn'][0]['TxnId'] for line in apply['json']['Line']}
        self.assertEqual(linked, {'Invoice': '100', 'CreditMemo': '900'})
        self.assertIn('applied 100', job.resolution_note)

    def test_unknown_outcome_is_reconciled_not_duplicated(self):
        memo = self.invoice.create_credit_memo(amount=Decimal('50.00'))
        job = q.on_credit_memo_issued(memo)
        self.router.on('POST', r'/creditmemo\?requestid=', requests.Timeout('read timed out'))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'retry')
        # It had landed: the search finds it by its push key.
        self.router.on('GET', r'/query', _Resp(200, {'QueryResponse': {'CreditMemo': [
            {'Id': '901', 'PrivateNote': f'Clientst0r push key: {job.payload["key"]}'}]}}))
        self.run_all()
        job.refresh_from_db()
        memo.refresh_from_db()
        self.assertEqual(job.state, 'succeeded')
        self.assertEqual(memo.accounting_external_id, '901')
        self.assertEqual(len(self.router.find('POST', r'/creditmemo')), 1)

    def test_memo_against_an_unpushed_invoice_is_not_queued(self):
        self.invoice.accounting_external_id = ''
        self.invoice.save()
        memo = self.invoice.create_credit_memo(amount=Decimal('10.00'))
        self.assertIsNone(q.on_credit_memo_issued(memo))


class XeroCreditMemoTests(_Base):
    provider_type = 'xero'

    def test_credit_note_is_created_and_allocated(self):
        memo = self.invoice.create_credit_memo(amount=Decimal('100.00'))
        job = q.on_credit_memo_issued(memo)
        self.router.on('POST', r'/CreditNotes$', _Resp(200, {'CreditNotes': [{'CreditNoteID': 'CN-X'}]}))
        self.router.on('GET', r'/Invoices/XINV-1$', _Resp(200, {'Invoices': [
            {'InvoiceID': 'XINV-1', 'Status': 'AUTHORISED', 'AmountDue': 500, 'Total': 500}]}))
        self.router.on('PUT', r'/CreditNotes/CN-X/Allocations$', _Resp(200, {'Allocations': [{'Amount': 100}]}))
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        note = self.router.find('POST', r'/CreditNotes$')[0]
        self.assertEqual(note['headers']['Idempotency-Key'], job.request_id)
        self.assertEqual(note['json']['CreditNotes'][0]['Type'], 'ACCRECCREDIT')
        self.assertEqual(note['json']['CreditNotes'][0]['LineItems'][0]['UnitAmount'], 100.0)
        alloc = self.router.find('PUT', r'Allocations')[0]
        self.assertEqual(alloc['json']['Allocations'][0]['Amount'], 100.0)


# ---------------------------------------------------------------------------
# 71.6 — gateway payments and refunds posted to the provider
# ---------------------------------------------------------------------------

class _PaymentsBase(_Base):

    def setUp(self):
        super().setUp()
        from integrations.models import PaymentConnection
        from payments.models import PaymentAttempt
        from psa.models import Payment
        self.gateway = PaymentConnection.objects.create(provider_type='stripe', name='Stripe', sync_enabled=True)
        self.payment = Payment.objects.create(invoice=self.invoice, amount=Decimal('500.00'),
                                              paid_on=date(2026, 11, 5), method='credit_card',
                                              reference='pi_1')
        self.attempt = PaymentAttempt.objects.create(
            invoice=self.invoice, client_org=self.client_org, connection=self.gateway, provider='stripe',
            amount=Decimal('500.00'), idempotency_key='att-1', status='succeeded',
            local_payment=self.payment, accounting_post_status='pending')

    def refund(self, amount='-100.00'):
        from payments.models import Refund
        from psa.models import Payment
        neg = Payment.objects.create(invoice=self.invoice, amount=Decimal(amount),
                                     paid_on=date(2026, 11, 6), method='credit_card', reference='re_1')
        return Refund.objects.create(attempt=self.attempt, amount=abs(Decimal(amount)), idempotency_key='rf-1',
                                     status='succeeded', local_payment=neg, accounting_post_status='pending')


class QBOPaymentPostingTests(_PaymentsBase):

    def test_pending_payment_is_posted_once_and_linked(self):
        self.assertEqual(q.enqueue_pending_payment_posts(), 1)
        self.assertEqual(q.enqueue_pending_payment_posts(), 0)  # already queued
        self.router.on('POST', r'/payment\?requestid=', _Resp(200, {'Payment': {'Id': 'P-77'}}))
        self.run_all()
        job = AccountingSyncJob.objects.get(kind='post_payment')
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.payment.refresh_from_db()
        self.attempt.refresh_from_db()
        self.assertEqual(self.payment.accounting_external_id, 'P-77')
        self.assertEqual(self.attempt.accounting_post_status, 'posted')
        body = self.router.find('POST', r'/payment')[0]['json']
        self.assertEqual(body['TotalAmt'], 500.0)
        self.assertEqual(body['Line'][0]['LinkedTxn'][0]['TxnId'], '100')

    def test_a_posted_payment_is_not_imported_back_by_the_pull(self):
        from integrations.services.accounting_sync import sync_payments
        from psa.models import Payment
        q.enqueue_pending_payment_posts()
        self.router.on('POST', r'/payment\?requestid=', _Resp(200, {'Payment': {'Id': 'P-77'}}))
        self.run_all()
        self.router.on('GET', r'/query', _Resp(200, {'QueryResponse': {'Payment': [
            {'Id': 'P-77', 'TotalAmt': 500, 'TxnDate': '2026-11-05',
             'Line': [{'LinkedTxn': [{'TxnId': '100', 'TxnType': 'Invoice'}]}]}]}}))
        result = sync_payments(self.conn, self.provider())
        self.assertEqual(result.payments_created, 0)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 1)

    def test_waits_until_the_invoice_is_in_the_accounting_system(self):
        self.invoice.accounting_external_id = ''
        self.invoice.save()
        self.assertEqual(q.enqueue_pending_payment_posts(), 0)
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.accounting_post_status, 'pending')

    def test_a_payment_that_came_from_the_provider_is_not_posted_back(self):
        from psa.models import Payment
        Payment.objects.filter(pk=self.payment.pk).update(accounting_provider='quickbooks_online',
                                                          accounting_external_id='P-1')
        self.assertEqual(q.enqueue_pending_payment_posts(), 0)
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.accounting_post_status, 'posted')

    def test_refund_without_a_refund_account_is_refused_and_marked_failed(self):
        AccountingConnection.objects.filter(pk=self.conn.pk).update(payment_account_code='')
        self.attempt.accounting_post_status = 'posted'
        self.attempt.save()
        refund = self.refund()
        q.enqueue_pending_payment_posts()
        self.run_all()
        job = AccountingSyncJob.objects.get(kind='post_refund')
        self.assertEqual(job.state, 'dead')
        refund.refresh_from_db()
        self.assertEqual(refund.accounting_post_status, 'failed')
        self.assertEqual(self.router.find('POST', r'.'), [])

    def test_refund_is_a_refund_receipt(self):
        self.attempt.accounting_post_status = 'posted'
        self.attempt.save()
        refund = self.refund()
        q.enqueue_pending_payment_posts()
        self.router.on('POST', r'/refundreceipt\?requestid=', _Resp(200, {'RefundReceipt': {'Id': 'R-1'}}))
        self.run_all()
        refund.refresh_from_db()
        self.assertEqual(refund.accounting_post_status, 'posted')
        body = self.router.find('POST', r'/refundreceipt')[0]['json']
        self.assertEqual(body['Line'][0]['Amount'], 100.0)
        self.assertEqual(body['DepositToAccountRef'], {'value': '090'})


class XeroRefundTests(_PaymentsBase):
    provider_type = 'xero'

    def test_two_step_refund_resumes_after_the_second_step_failed(self):
        self.attempt.accounting_post_status = 'posted'
        self.attempt.save()
        refund = self.refund()
        q.enqueue_pending_payment_posts()
        self.router.on('POST', r'/CreditNotes$', _Resp(200, {'CreditNotes': [{'CreditNoteID': 'CN-R'}]}))
        self.router.on('PUT', r'/Payments$', _Resp(503, text='busy'),
                       _Resp(200, {'Payments': [{'PaymentID': 'XP-9'}]}))
        self.run_all()
        job = AccountingSyncJob.objects.get(kind='post_refund')
        self.assertEqual(job.state, 'retry')
        self.assertEqual(job.payload['state']['credit_note_id'], 'CN-R')
        self.run_all()
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.assertEqual(len(self.router.find('POST', r'/CreditNotes$')), 1)
        pays = self.router.find('PUT', r'/Payments$')
        self.assertEqual(pays[0]['json']['Payments'][0]['CreditNote'], {'CreditNoteID': 'CN-R'})
        self.assertEqual(pays[0]['headers']['Idempotency-Key'], pays[1]['headers']['Idempotency-Key'])
        refund.refresh_from_db()
        self.assertEqual(refund.accounting_post_status, 'posted')

    def test_payment_post_sends_an_idempotency_key(self):
        q.enqueue_pending_payment_posts()
        self.router.on('POST', r'/Payments$', _Resp(200, {'Payments': [{'PaymentID': 'XP-1'}]}))
        self.run_all()
        job = AccountingSyncJob.objects.get(kind='post_payment')
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.assertEqual(self.router.find('POST', r'/Payments$')[0]['headers']['Idempotency-Key'],
                         job.request_id)


# ---------------------------------------------------------------------------
# 71.7 — webhooks
# ---------------------------------------------------------------------------

def _sig(key, body):
    return base64.b64encode(hmac.new(key.encode(), body, hashlib.sha256).digest()).decode()


@override_settings(SECURE_SSL_REDIRECT=False)
class WebhookTests(_Base):

    def url(self, conn=None):
        conn = conn or self.conn
        return f'/integrations/accounting/webhooks/{conn.provider_type}/{conn.pk}/'

    def qbo_body(self, realm='realm-1', entity='Invoice', ext='100'):
        return json.dumps({'eventNotifications': [{'realmId': realm, 'dataChangeEvent': {'entities': [
            {'name': entity, 'id': ext, 'operation': 'Update', 'lastUpdated': '2026-12-08T10:00:00Z'}]}}]}).encode()

    def post(self, body, sig, conn=None):
        return self.client.post(self.url(conn), data=body, content_type='application/json',
                                HTTP_INTUIT_SIGNATURE=sig, HTTP_X_XERO_SIGNATURE=sig)

    def test_valid_qbo_signature_queues_a_refresh(self):
        body = self.qbo_body()
        r = self.post(body, _sig('hook-secret', body))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b'')
        event = AccountingWebhookEvent.objects.get()
        self.assertEqual(event.jobs_created, 1)
        job = AccountingSyncJob.objects.get(kind='webhook_refresh')
        self.assertEqual(job.payload['entity'], 'Invoice')
        self.assertEqual(job.payload['id'], '100')

    def test_bad_or_missing_signature_is_refused_and_not_stored(self):
        body = self.qbo_body()
        self.assertEqual(self.post(body, _sig('wrong', body)).status_code, 401)
        self.assertEqual(self.client.post(self.url(), data=body, content_type='application/json').status_code, 401)
        self.assertEqual(AccountingWebhookEvent.objects.count(), 0)
        self.assertEqual(AccountingSyncJob.objects.count(), 0)

    def test_no_key_configured_accepts_nothing(self):
        creds = self.conn.get_credentials()
        creds.pop('webhook_key')
        self.conn.set_credentials(creds)
        self.conn.save()
        body = self.qbo_body()
        self.assertEqual(self.post(body, _sig('', body)).status_code, 401)

    def test_unknown_or_mismatched_connection_is_401(self):
        body = self.qbo_body()
        r = self.client.post('/integrations/accounting/webhooks/quickbooks_online/99999/', data=body,
                             content_type='application/json', HTTP_INTUIT_SIGNATURE=_sig('hook-secret', body))
        self.assertEqual(r.status_code, 401)
        r = self.client.post(f'/integrations/accounting/webhooks/xero/{self.conn.pk}/', data=body,
                             content_type='application/json', HTTP_X_XERO_SIGNATURE=_sig('hook-secret', body))
        self.assertEqual(r.status_code, 401)

    def test_another_company_is_ignored(self):
        body = self.qbo_body(realm='someone-else')
        self.assertEqual(self.post(body, _sig('hook-secret', body)).status_code, 200)
        event = AccountingWebhookEvent.objects.get()
        self.assertEqual((event.jobs_created, event.ignored), (0, 1))

    def test_redelivery_is_acknowledged_but_processed_once(self):
        body = self.qbo_body()
        for _ in range(2):
            self.assertEqual(self.post(body, _sig('hook-secret', body)).status_code, 200)
        self.assertEqual(AccountingWebhookEvent.objects.count(), 1)
        self.assertEqual(AccountingSyncJob.objects.count(), 1)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url()).status_code, 405)

    def test_refresh_job_applies_a_void_made_in_qbo(self):
        body = self.qbo_body()
        self.post(body, _sig('hook-secret', body))
        self.router.on('GET', r'/invoice/100$', _Resp(200, {'Invoice': {
            'Id': '100', 'Balance': 0, 'TotalAmt': 0, 'PrivateNote': 'Voided'}}))
        self.router.on('GET', r'/query', _Resp(200, {'QueryResponse': {}}))
        self.run_all()
        job = AccountingSyncJob.objects.get()
        self.assertEqual(job.state, 'succeeded', job.last_error)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, 'void')
        # A void that came from the provider is not pushed back to it.
        self.assertFalse(AccountingSyncJob.objects.filter(kind='void_invoice').exists())

    def test_routing_and_firewall_cover_the_receiver(self):
        from api_access.groups import classify
        from core.firewall_middleware import FirewallMiddleware
        route = classify(self.url())
        self.assertEqual((route.group, route.integration), ('accounting_webhook', 'accounting'))
        self.assertTrue(FirewallMiddleware.PAYMENT_WEBHOOK_RE.match(self.url()))
        self.assertFalse(FirewallMiddleware.PAYMENT_WEBHOOK_RE.match('/integrations/accounting/queue/'))


@override_settings(SECURE_SSL_REDIRECT=False)
class XeroWebhookTests(_Base):
    provider_type = 'xero'

    def url(self):
        return f'/integrations/accounting/webhooks/xero/{self.conn.pk}/'

    def test_intent_to_receive(self):
        body = json.dumps({'events': [], 'firstEventSequence': 0, 'lastEventSequence': 0,
                           'entropy': 'ABC'}).encode()
        good = self.client.post(self.url(), data=body, content_type='application/json',
                                HTTP_X_XERO_SIGNATURE=_sig('hook-secret', body))
        bad = self.client.post(self.url(), data=body + b' ', content_type='application/json',
                               HTTP_X_XERO_SIGNATURE=_sig('hook-secret', body))
        self.assertEqual((good.status_code, good.content), (200, b''))
        self.assertEqual((bad.status_code, bad.content), (401, b''))

    def test_invoice_event_for_this_tenant_queues_a_refresh(self):
        body = json.dumps({'events': [
            {'resourceId': 'XINV-1', 'eventCategory': 'INVOICE', 'eventType': 'UPDATE',
             'tenantId': 'tenant-1', 'eventDateUtc': '2026-12-08T10:00:00'},
            {'resourceId': 'C-1', 'eventCategory': 'CONTACT', 'eventType': 'UPDATE',
             'tenantId': 'tenant-1', 'eventDateUtc': '2026-12-08T10:00:00'},
            {'resourceId': 'XINV-2', 'eventCategory': 'INVOICE', 'eventType': 'UPDATE',
             'tenantId': 'other-tenant', 'eventDateUtc': '2026-12-08T10:00:00'},
        ], 'entropy': 'X'}).encode()
        r = self.client.post(self.url(), data=body, content_type='application/json',
                             HTTP_X_XERO_SIGNATURE=_sig('hook-secret', body))
        self.assertEqual(r.status_code, 200)
        event = AccountingWebhookEvent.objects.get()
        self.assertEqual((event.jobs_created, event.ignored), (1, 2))


# ---------------------------------------------------------------------------
# 71.8 / 71.10 — queue page, actions, integrity report
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QueueViewTests(_Base):

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('acct-admin', 'a@example.com', 'pw')
        self.customer = User.objects.create_user('acct-customer', 'c@example.com', 'pw')
        from accounts.models import Membership
        Membership.objects.create(user=self.customer, organization=self.client_org)
        self.invoice.status = 'void'
        self.invoice.save()
        self.job = q.on_invoice_changed(self.invoice)

    def test_staff_sees_jobs_and_the_integrity_report(self):
        self.client.force_login(self.admin)
        r = self.client.get('/integrations/accounting/queue/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Void invoice')
        self.assertContains(r, 'Billing-event integrity')

    def test_customer_users_are_refused(self):
        self.client.force_login(self.customer)
        for method, url in (('get', '/integrations/accounting/queue/'),
                            ('post', '/integrations/accounting/queue/process/'),
                            ('post', f'/integrations/accounting/queue/{self.job.pk}/cancel/')):
            r = getattr(self.client, method)(url)
            self.assertIn(r.status_code, (403, 404), url)
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'queued')

    def test_anonymous_is_sent_to_sign_in(self):
        r = self.client.post(f'/integrations/accounting/queue/{self.job.pk}/cancel/')
        self.assertEqual(r.status_code, 302)
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'queued')

    def test_cancel_and_resolve(self):
        self.client.force_login(self.admin)
        r = self.client.post(f'/integrations/accounting/queue/{self.job.pk}/resolve/')
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'queued')  # a note is required
        self.client.post(f'/integrations/accounting/queue/{self.job.pk}/resolve/',
                         {'note': 'voided by hand in QBO'})
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'resolved')
        self.assertEqual(self.job.resolved_by, self.admin)
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='integrations.AccountingSyncJob',
                                                object_id=self.job.pk).exists())

    def test_retry_now_runs_a_dead_job(self):
        AccountingSyncJob.objects.filter(pk=self.job.pk).update(state='dead', attempts=6, last_error='x')
        self.router.on('GET', r'/invoice/100$', _Resp(200, {'Invoice': {'Id': '100', 'SyncToken': '1'}}))
        self.router.on('POST', r'operation=void', _Resp(200, {'Invoice': {'Id': '100'}}))
        self.client.force_login(self.admin)
        r = self.client.post(f'/integrations/accounting/queue/{self.job.pk}/retry/')
        self.assertEqual(r.status_code, 302)
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'succeeded')

    def test_process_now(self):
        self.router.on('GET', r'/invoice/100$', _Resp(200, {'Invoice': {'Id': '100', 'SyncToken': '1'}}))
        self.router.on('POST', r'operation=void', _Resp(200, {'Invoice': {'Id': '100'}}))
        self.client.force_login(self.admin)
        r = self.client.post('/integrations/accounting/queue/process/')
        self.assertEqual(r.status_code, 302)
        self.job.refresh_from_db()
        self.assertEqual(self.job.state, 'succeeded')

    def test_unknown_action_is_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(f'/integrations/accounting/queue/{self.job.pk}/explode/').status_code, 404)


class IntegrityReportTests(_Base):

    def test_reports_shared_ids_duplicate_payments_unknown_pushes_and_refused_events(self):
        from psa.models import Invoice, Payment
        other = Invoice.objects.create(organization=self.org, client_org=self.client_org, title='Dup',
                                       invoice_date=date(2026, 11, 1), accounting_provider='quickbooks_online',
                                       accounting_external_id='100')
        for _ in range(2):
            Payment.objects.create(invoice=self.invoice, amount=Decimal('50'), paid_on=date(2026, 11, 9),
                                   reference='chq 1')
        InvoicePushAttempt.objects.create(invoice=other, connection=self.conn, idempotency_key='k',
                                          request_id='r-unknown', state='unknown', open_slot=str(other.pk))
        self.invoice.status = 'void'
        self.invoice.save()
        q.on_invoice_changed(self.invoice)
        q.on_invoice_changed(self.invoice)
        report = q.integrity_report()
        self.assertEqual(report['shared_external_ids'][0]['accounting_external_id'], '100')
        self.assertEqual(len(report['duplicate_payments']), 1)
        self.assertEqual(len(report['unknown_pushes']), 1)
        self.assertEqual(report['refused_duplicates'], 1)
        self.assertGreaterEqual(report['problems'], 3)


class SchedulerWiringTests(_Base):

    def test_task_is_registered_and_the_command_runs(self):
        from core.feature_gates import TASK_SWITCHES
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertIn('accounting_queue', dict(ScheduledTask.TASK_TYPES))
        self.assertEqual(COMMAND_TASKS['accounting_queue'][0], 'accounting_queue')
        self.assertEqual(TASK_SWITCHES['accounting_queue'], 'psa_enabled')
        self.invoice.status = 'void'
        self.invoice.save()
        job = q.on_invoice_changed(self.invoice)
        self.router.on('GET', r'/invoice/100$', _Resp(200, {'Invoice': {'Id': '100', 'SyncToken': '1'}}))
        self.router.on('POST', r'operation=void', _Resp(200, {'Invoice': {'Id': '100'}}))
        out = StringIO()
        call_command('accounting_queue', stdout=out)
        job.refresh_from_db()
        self.assertEqual(job.state, 'succeeded')
        self.assertIn('ran 1', out.getvalue())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConnectionFormTests(TestCase):

    def test_posting_fields_and_webhook_key_are_saved(self):
        org = Organization.objects.create(name='FormMSP', slug='form-msp')
        # QuickBooks Online uses all three posting targets (Xero has no default
        # item or item mappings, so its own screen does not show them). The
        # app credentials are required, so the connection already has them.
        conn = AccountingConnection.objects.create(organization=org, provider_type='quickbooks_online', name='X')
        conn.set_credentials({'client_id': 'cid', 'client_secret': 'csecret'})
        conn.save()
        admin = User.objects.create_superuser('form-admin', 'f@example.com', 'pw')
        self.client.force_login(admin)
        r = self.client.post(f'/integrations/accounting/{conn.pk}/edit/', {
            'organization': org.pk, 'provider_type': 'quickbooks_online', 'name': 'X', 'is_active': 'on',
            'default_item_id': '12', 'payment_account_code': '090', 'item_mappings': '4100 = 12',
            'webhook_key': 'whk-1',
        })
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual((conn.default_item_id, conn.payment_account_code), ('12', '090'))
        self.assertEqual(conn.item_mappings.get().provider_item_id, '12')
        self.assertEqual(conn.get_credentials()['webhook_key'], 'whk-1')
        self.assertNotIn('whk-1', conn.encrypted_credentials)
        page = self.client.get(f'/integrations/accounting/{conn.pk}/edit/')
        self.assertContains(page, f'/integrations/accounting/webhooks/quickbooks_online/{conn.pk}/')
        self.assertNotContains(page, 'whk-1')
