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
