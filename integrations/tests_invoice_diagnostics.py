"""Keep untrusted provider diagnostics out of invoice push records and retries."""
from unittest import TestCase, mock

from integrations.models import InvoicePushAttempt
from integrations.services import invoice_push as push


class PushDiagnosticsTests(TestCase):
    marker = 'private-provider-detail'

    def setUp(self):
        self.inv = mock.Mock(pk=7, invoice_number='INV-7', accounting_external_id='',
                             accounting_provider='', last_push_error='')
        self.attempt = mock.Mock(open_slot='7', state=InvoicePushAttempt.STATE_PENDING,
                                 idempotency_key='synthetic-push-key', request_id='test-request')
        self.provider = mock.Mock()
        self.connection = mock.Mock()
        self.connection.get_provider_type_display.return_value = 'Accounting'
        self.audit = self.enterContext(mock.patch.object(push, 'log_accounting_call'))

    def dispatch(self, *, retry=False, force=False):
        return push._run(self.inv, self.attempt, self.connection, self.provider,
                         reconcile=retry or force, was_unknown=retry, force=force)

    def assert_private(self, result):
        self.assertFalse(result['success'])
        self.assertTrue(result['error'])
        self.assertNotIn(self.marker, str(result))
        self.assertNotIn(self.marker, self.attempt.error)
        self.assertNotIn(self.marker, self.inv.last_push_error)
        self.assertNotIn(self.marker, str(self.audit.call_args))

    def test_exception_is_unknown_and_audited_without_private_details(self):
        self.provider.push_invoice.side_effect = RuntimeError(self.marker)
        with self.assertLogs(push.logger, level='ERROR') as logs:
            result = self.dispatch()
        self.assertEqual(result['outcome'], 'unknown')
        self.assertEqual(self.attempt.state, InvoicePushAttempt.STATE_UNKNOWN)
        self.assertEqual(self.attempt.open_slot, '7')
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.kwargs['resource_id'], 7)
        self.assertFalse(self.audit.call_args.kwargs['success'])
        self.assert_private(result)
        self.assertNotIn(self.attempt.idempotency_key, str(self.audit.call_args))
        self.assertNotIn(self.marker, str(logs.output))
        self.assertTrue(all(record.exc_info is None for record in logs.records))

    def test_ambiguous_response_preserves_reconciliation(self):
        self.provider.push_invoice.return_value = {'ambiguous': True, 'error': self.marker}
        result = self.dispatch()
        self.assertEqual(result['outcome'], 'unknown')
        self.assertEqual(self.attempt.state, InvoicePushAttempt.STATE_UNKNOWN)
        self.assertEqual(self.attempt.open_slot, '7')
        self.assert_private(result)

    def test_search_errors_keep_the_existing_slot(self):
        for response in (RuntimeError(self.marker), {'status': 'error', 'error': self.marker}):
            with self.subTest(response=type(response).__name__):
                self.provider.find_invoice_by_key.side_effect = [response]
                result = self.dispatch(retry=True)
                self.assertEqual(result['outcome'], 'reconcile_error')
                self.assertEqual(self.attempt.state, InvoicePushAttempt.STATE_UNKNOWN)
                self.assertEqual(self.attempt.open_slot, '7')
                self.provider.push_invoice.assert_not_called()
                self.assert_private(result)

    def test_fetch_exception_is_not_confirmation_of_absence(self):
        self.inv.accounting_external_id = 'existing'
        self.provider.fetch_invoice.side_effect = RuntimeError('HTTP 404 ' + self.marker)
        self.provider.find_invoice_by_key.return_value = {'status': 'absent'}
        self.provider.push_invoice.return_value = {'success': True, 'invoice_id': 'new'}
        result = self.dispatch(force=True)
        self.provider.find_invoice_by_key.assert_not_called()
        self.provider.push_invoice.assert_not_called()
        self.assertEqual(result['outcome'], 'reconcile_error')
        self.assert_private(result)

    def test_confirmed_absence_still_reconciles_before_creation(self):
        self.inv.accounting_external_id = 'old'
        self.provider.fetch_invoice.return_value = {'success': False, 'error': 'HTTP 404'}
        self.provider.find_invoice_by_key.return_value = {'status': 'absent'}
        self.provider.push_invoice.return_value = {'success': True, 'invoice_id': 'new'}
        result = self.dispatch(force=True)
        self.assertEqual(result['outcome'], 'created')
        self.provider.find_invoice_by_key.assert_called_once_with(self.inv, self.attempt.idempotency_key)
        self.provider.push_invoice.assert_called_once_with(
            self.inv, idempotency_key=self.attempt.idempotency_key, request_id=self.attempt.request_id)
