"""117.165: these log lines name records by ID, never by customer or contract name."""
import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

from core.models import Organization


class LogCustomerNamesTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Quasar Freight', slug='quasar-freight')

    def assertNamesNotLogged(self, cm):
        text = '\n'.join(cm.output)
        self.assertNotIn('Quasar', text)
        self.assertNotIn('Managed plan', text)
        return text

    def test_import_match(self):
        from imports.org_matcher import OrganizationMatcher
        with self.assertLogs('imports', 'INFO') as cm:
            org, created, _score = OrganizationMatcher().match_or_create('Quasar Freight LLC', source_id='77')
        self.assertEqual((org.pk, created), (self.org.pk, False))
        text = self.assertNamesNotLogged(cm)
        self.assertIn(f'organization {self.org.pk} ', text)
        self.assertIn('source ID 77', text)

    def _contract(self, start):
        from psa.models import Contract
        return Contract.objects.create(
            organization=self.org, client_org=self.org, name='Managed plan', start_date=start,
            total_hours=Decimal('0'), status='active', billing_frequency='monthly',
            recurring_amount=Decimal('100.00'), next_billing_date=start)

    def _run(self, *args, signed):
        from psa.models import Contract
        esign = {'satisfied': signed, 'message': '' if signed else 'needs a signature'}
        with mock.patch.object(Contract, 'esign_status', return_value=esign), self.assertLogs('psa', 'WARNING') as cm:
            with self.assertRaises(CommandError):   # skipped contracts make the run exit with an error
                call_command('psa_generate_recurring_invoices', *args, stdout=io.StringIO(), stderr=io.StringIO())
        return self.assertNamesNotLogged(cm)

    def test_contract_behind_on_billing(self):
        c = self._contract(timezone.localdate() - timedelta(days=100))
        text = self._run('--no-catch-up', signed=True)
        self.assertIn(f'skipped contract {c.pk} (org {self.org.pk})', text)

    def test_unsigned_contract(self):
        c = self._contract(timezone.localdate())
        text = self._run(signed=False)
        self.assertIn(f'contract {c.pk} (org {self.org.pk}) not billed', text)


class PrivateDiagnosticsTests(TestCase):
    """117.165: exercise the view bodies with synthetic input and no privileged operation."""

    def test_helper_failure_discards_output_but_keeps_audit(self):
        from inspect import unwrap
        from core.views import updates

        request = mock.Mock(POST={'sudo_password': 'synthetic-value'})
        with (
            mock.patch.object(updates, 'root_helper') as helper,
            mock.patch.object(updates, 'AuditLog') as audit,
            mock.patch.object(updates, 'messages') as messages,
            mock.patch.object(updates, 'logger') as logger,
            mock.patch.object(updates, 'redirect'),
        ):
            helper.is_installed.return_value = False
            helper.bootstrap_with_password.return_value = False, 'stderr: synthetic-value'
            unwrap(updates.root_helper_install)(request)
        helper.bootstrap_with_password.assert_called_once_with('synthetic-value')
        audit.objects.create.assert_called_once()
        self.assertEqual(audit.objects.create.call_args.kwargs['action'], 'system_update_failed')
        logger.error.assert_called_once_with('Root helper install failed.')
        messages.error.assert_called_once_with(request, 'Root helper install failed. Check the password and try again.')
        self.assertNotIn('synthetic-value', repr(audit.mock_calls))

    def test_mapping_diagnostics_omit_names_and_rejected_input(self):
        from inspect import unwrap
        from integrations.views import psa
        from integrations.models import ExternalObjectMap

        connection = mock.Mock(pk=5, organization_id=1)
        request = mock.Mock(method='POST', POST={'mapping_1': '1', 'mapping_2': '1', 'mapping_private': 'invalid'})
        with (
            mock.patch.object(psa, 'get_connection_or_404', return_value=connection),
            mock.patch('integrations.psa_assignment.mapping_targets') as targets,
            mock.patch.object(psa.PSACompany.objects, 'get') as company,
            mock.patch.object(ExternalObjectMap.objects, 'update_or_create', side_effect=[(None, True), (None, False)]),
            mock.patch.object(psa, 'messages') as messages,
            mock.patch.object(psa, 'logger') as logger,
            mock.patch.object(psa, 'redirect'),
        ):
            targets.return_value.get.return_value.name = 'Quasar'
            company.return_value.name = 'Freight'
            unwrap(psa.psa_organization_mapping)(request, connection.pk)
        messages.success.assert_called_once()
        self.assertIn('Created 1 new mappings, updated 1 existing mappings', messages.success.call_args.args[1])
        self.assertEqual(logger.mock_calls, [
            mock.call.info('Created PSA organization mapping.'),
            mock.call.info('Updated PSA organization mapping.'),
            mock.call.warning('Skipped invalid PSA organization mapping.'),
        ])

    def test_mapping_failure_keeps_exception_out_of_logs_and_response(self):
        from inspect import unwrap
        from integrations.views import psa

        request = mock.Mock(method='POST', POST={'mapping_1': '1'})
        with (
            mock.patch.object(psa, 'get_connection_or_404', return_value=mock.Mock(pk=5)),
            mock.patch('integrations.psa_assignment.mapping_targets') as targets,
            mock.patch.object(psa.PSACompany.objects, 'filter') as companies,
            mock.patch('integrations.org_import._eom_filter', return_value=[]),
            mock.patch.object(psa, 'render'),
            mock.patch.object(psa, 'messages') as messages,
            mock.patch.object(psa, 'logger') as logger,
        ):
            targets.return_value.get.side_effect = RuntimeError('private diagnostic')
            companies.return_value.order_by.return_value = []
            unwrap(psa.psa_organization_mapping)(request, 5)
        self.assertEqual(logger.mock_calls, [mock.call.error('Could not save PSA organization mappings.')])
        messages.error.assert_called_once_with(request, 'Could not save organization mappings. Please try again.')
