"""Characterization of the accounting reconciliation shared by QuickBooks
Online and Xero (153.51): the logged find_invoice_by_key outcome and the
credit-memo adoption. Recorded before the copies were merged into
BaseAccountingProvider and unchanged after.
"""
from unittest import mock

import requests

from integrations.models import AccountingAuditLog
from integrations.tests_invoice_push_safety import _Base, _Resp


class _ReconcileContract:
    def _log(self):
        row = AccountingAuditLog.objects.get(action='reconcile_invoice')
        return {f: getattr(row, f) for f in ('provider_type', 'resource_type', 'resource_id', 'external_id',
                                              'success', 'http_status', 'error_message', 'request_summary',
                                              'response_summary')}

    def _expected_log(self, status, external_id='', success=True, http_status=None, error=''):
        return {'provider_type': self.provider_type, 'resource_type': 'invoice',
                'resource_id': str(self.invoice.pk), 'external_id': external_id, 'success': success,
                'http_status': http_status, 'error_message': error,
                'request_summary': f'invoice={self.invoice.invoice_number} key=KEY-1',
                'response_summary': f'status={status}'}

    def _find(self, *responses):
        fake = mock.MagicMock()
        fake.request.side_effect = list(responses)
        with mock.patch('time.sleep'):
            return self.provider(fake).find_invoice_by_key(self.invoice, 'KEY-1')

    def test_found(self):
        r = self._find(_Resp(200, self.found_payload))
        self.assertEqual(r, {'status': 'found', 'external_id': 'EXT-9', 'data': self.found_row, 'error': ''})
        self.assertEqual(self._log(), self._expected_log('found', external_id='EXT-9'))

    def test_absent(self):
        r = self._find(*[_Resp(200, {})] * 3)
        self.assertEqual(r, {'status': 'absent', 'external_id': '', 'data': {}, 'error': ''})
        self.assertEqual(self._log(), self._expected_log('absent'))

    def test_http_error(self):
        r = self._find(*[_Resp(500, text='boom')] * 6)
        self.assertEqual(r, {'status': 'error', 'external_id': '', 'data': {}, 'error': 'HTTP 500: boom'})
        self.assertEqual(self._log(), self._expected_log('error', success=False, http_status=500,
                                                         error='HTTP 500: boom'))

    def test_adopt_memo(self):
        p = self.provider(mock.MagicMock())
        self.invoice.last_push_error = 'old failure'
        self.invoice.save()
        p._adopt_memo(self.invoice, 77)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_provider, self.provider_type)
        self.assertEqual(self.invoice.accounting_external_id, '77')
        self.assertIsNotNone(self.invoice.pushed_to_accounting_at)
        self.assertEqual(self.invoice.last_push_error, '')


class QBOReconcileContractTests(_ReconcileContract, _Base):
    provider_type = 'quickbooks_online'

    def setUp(self):
        super().setUp()
        self.found_row = {'Id': 'EXT-9', 'PrivateNote': 'clientst0r KEY-1'}
        self.found_payload = {'QueryResponse': {'Invoice': [
            {'Id': 'V-1', 'PrivateNote': 'VOIDED clientst0r KEY-1'}, self.found_row]}}

    def test_exception_is_error(self):
        r = self._find(*[requests.ConnectionError('down')] * 6)
        self.assertEqual(r['status'], 'error')
        self.assertFalse(self._log()['success'])


class XeroReconcileContractTests(_ReconcileContract, _Base):
    provider_type = 'xero'

    def setUp(self):
        super().setUp()
        self.found_row = {'InvoiceID': 'EXT-9', 'Reference': 'KEY-1', 'Status': 'AUTHORISED'}
        self.found_payload = {'Invoices': [{'InvoiceID': 'V-1', 'Reference': 'KEY-1', 'Status': 'VOIDED'},
                                           self.found_row]}
