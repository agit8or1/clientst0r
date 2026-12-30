"""Prevent exception and provider content escaping through recurring billing."""
import io
from datetime import date
from unittest import TestCase, mock

from django.core.management.base import CommandError

from psa.billing import recurring
from psa.management.commands import psa_generate_recurring_invoices as generator


class RecurringDiagnosticsTests(TestCase):
    marker = 'private-billing-detail'

    def setUp(self):
        self.out = io.StringIO()
        self.command = generator.Command(stdout=self.out, no_color=True)
        self.period = date(2026, 12, 1)
        self.contract = mock.Mock(pk=17, organization_id=23, next_billing_date=self.period,
                                  status='active',
                                  bill_in_arrears=False, billing_frequency='monthly')
        self.contract.name = 'Agreement'
        self.contract.billing_due_on.return_value = self.period
        self.contract.esign_status.return_value = {'satisfied': True}
        self.invoice = self.contract.generate_invoice.return_value
        self.invoice.configure_mock(invoice_number='INV-17', requires_approval=False,
                                    source_contract=self.contract, source_contract_id=17,
                                    billing_period_start=self.period)
        self.issue = self.enterContext(mock.patch.object(recurring, 'raise_issue'))
        self.record = self.enterContext(mock.patch.object(recurring, 'record_live_run'))
        self.enterContext(mock.patch.object(recurring, 'resolve_for_period'))
        self.enterContext(mock.patch.object(recurring, '_row', side_effect=lambda c, **data: data))
        self.enterContext(mock.patch('psa.feature_flags.skip_job_while_psa_off', return_value=False))
        self.enterContext(mock.patch('core.models.SystemSetting.get_settings',
                                     return_value=mock.Mock(psa_auto_push_recurring_invoices=True)))
        self.enterContext(mock.patch.object(generator.timezone, 'localdate', return_value=self.period))
        self.enterContext(mock.patch.object(generator, 'transaction'))
        model = self.enterContext(mock.patch.object(generator, 'Contract'))
        model._advance_billing.return_value = date(2027, 1, 1)
        qs = model.objects.filter.return_value.filter.return_value.exclude.return_value.exclude.return_value
        qs.__iter__.return_value = [self.contract]
        qs.count.return_value = 1

    def generate(self):
        self.command.handle(dry_run=False, max_per_contract=1, no_catch_up=False)

    def test_generation_failure_keeps_issue_and_run_without_exception(self):
        self.contract.generate_invoice.side_effect = RuntimeError(self.marker)
        with self.assertLogs(generator.logger, level='ERROR') as logs:
            with self.assertRaises(CommandError) as failure:
                self.generate()
        self.assertIn('not generated', str(failure.exception))
        self.assertIn('#17', str(failure.exception))
        self.assertNotIn(self.marker, str(failure.exception))
        self.assertNotIn(self.marker, self.out.getvalue())
        self.assertNotIn(self.marker, str(logs.output))
        self.assertTrue(all(record.exc_info is None for record in logs.records))
        self.issue.assert_called_once_with(self.contract, 'failed', self.period, mock.ANY)
        reason = self.issue.call_args.args[-1]
        self.assertTrue(reason)
        self.assertNotIn(self.marker, reason)
        self.assertEqual(self.record.call_args.args[0][0]['reason'], reason)
        self.contract.save.assert_not_called()

    def test_push_exception_does_not_copy_details_or_undo_billing(self):
        with mock.patch.object(self.command, '_auto_push', side_effect=RuntimeError(self.marker)):
            self.generate()
        self.contract.save.assert_called_once()
        self.issue.assert_called_once_with(self.contract, 'push_failed', self.period, mock.ANY)
        self.assertNotIn(self.marker, self.issue.call_args.args[-1])
        self.assertNotIn(self.marker, self.out.getvalue())

    def test_unknown_push_still_queues_reconciliation_without_provider_text(self):
        result = {'success': False, 'outcome': 'unknown', 'error': self.marker}
        with (mock.patch('integrations.providers.accounting.get_accounting_provider'),
              mock.patch('integrations.services.invoice_push.push_invoice_safely', return_value=result),
              mock.patch('integrations.services.accounting_queue.enqueue_invoice_push') as enqueue):
            self.generate()
        enqueue.assert_called_once_with(self.invoice, self.invoice.target_connection)
        self.issue.assert_called_once_with(self.contract, 'push_failed', self.period, mock.ANY)
        self.assertNotIn(self.marker, self.issue.call_args.args[-1])
        self.assertNotIn(self.marker, self.out.getvalue())

    def test_approval_hold_does_not_log_details_or_push(self):
        self.invoice.requires_approval = True
        self.invoice.approval_reason = self.marker
        with mock.patch.object(self.command, '_auto_push') as push:
            with self.assertLogs(generator.logger, level='WARNING') as logs:
                self.generate()
        push.assert_not_called()
        self.issue.assert_called_once_with(self.contract, 'held', self.period, mock.ANY)
        self.assertNotIn(self.marker, str(logs.output))

    def test_unsigned_agreement_does_not_log_signature_details(self):
        self.contract.esign_status.return_value = {'satisfied': False, 'message': self.marker}
        with self.assertLogs(generator.logger, level='WARNING') as logs:
            with self.assertRaises(CommandError):
                self.generate()
        self.contract.generate_invoice.assert_not_called()
        self.issue.assert_called_once_with(self.contract, 'unsigned', self.period, mock.ANY)
        self.assertNotIn(self.marker, str(logs.output))
        self.assertIn('contract 17 (org 23) not billed', str(logs.output))

    def test_behind_warning_identifies_records_without_names(self):
        self.contract.name = self.marker
        self.contract.billing_periods_due.return_value = 3
        with self.assertLogs(generator.logger, level='WARNING') as logs:
            with self.assertRaises(CommandError):
                self.command.handle(dry_run=False, max_per_contract=1, no_catch_up=True)
        self.contract.generate_invoice.assert_not_called()
        self.issue.assert_called_once_with(self.contract, 'behind', self.period, mock.ANY)
        self.assertIn('skipped contract 17 (org 23)', str(logs.output))
        self.assertNotIn(self.marker, str(logs.output))

    def test_invalid_identifier_never_becomes_log_text(self):
        self.contract.organization_id = self.marker
        self.contract.esign_status.return_value = {'satisfied': False, 'message': self.marker}
        with self.assertLogs(generator.logger, level='WARNING') as logs:
            with self.assertRaises(CommandError):
                self.generate()
        self.assertNotIn(self.marker, str(logs.output))
        self.assertIn('signature', str(logs.output))
