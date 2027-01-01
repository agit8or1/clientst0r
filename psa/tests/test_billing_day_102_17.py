"""Roadmap 102.17: a contract billed on the 29th, 30th or 31st keeps that day
after a shorter month."""
from datetime import date
from decimal import Decimal
from importlib import import_module
from io import StringIO
from unittest import mock

from django.apps import apps
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from core.models import Organization
from psa.models import Contract, Invoice


class BillingDayTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Month End Co', slug='month-end-co')

    def contract(self, start=date(2026, 1, 31), nxt=None, **kw):
        return Contract.objects.create(**dict(dict(
            organization=self.org, client_org=self.org, name='Care', status='active',
            contract_type='managed_services', start_date=start, next_billing_date=nxt or start,
            billing_frequency='monthly', recurring_amount=Decimal('100')), **kw))

    def starts(self, c, n):
        out, on = [], c.next_billing_date
        for _ in range(n):
            out.append(on)
            on = c.next_period_start(on)
        return out

    def test_the_31st_comes_back_after_each_shorter_month(self):
        self.assertEqual(self.starts(self.contract(), 5), [
            date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31)])

    def test_the_29th_30th_and_leap_years(self):
        self.assertEqual(self.starts(self.contract(date(2028, 1, 30)), 3),
                         [date(2028, 1, 30), date(2028, 2, 29), date(2028, 3, 30)])
        self.assertEqual(self.starts(self.contract(date(2027, 1, 29)), 3),
                         [date(2027, 1, 29), date(2027, 2, 28), date(2027, 3, 29)])
        yearly = self.contract(date(2024, 2, 29), billing_frequency='yearly')
        self.assertEqual(self.starts(yearly, 5)[-2:], [date(2027, 2, 28), date(2028, 2, 29)])

    def test_quarterly(self):
        c = self.contract(date(2026, 8, 31), billing_frequency='quarterly')
        self.assertEqual(self.starts(c, 4),
                         [date(2026, 8, 31), date(2026, 11, 30), date(2027, 2, 28), date(2027, 5, 31)])

    def test_other_days_and_no_billing_are_unchanged(self):
        self.assertEqual(self.starts(self.contract(date(2026, 1, 15)), 3),
                         [date(2026, 1, 15), date(2026, 2, 15), date(2026, 3, 15)])
        # The last day of a short month is not a wish for the last day of every month.
        self.assertEqual(self.starts(self.contract(date(2026, 4, 30)), 2), [date(2026, 4, 30), date(2026, 5, 30)])
        self.assertIsNone(self.contract(billing_frequency='none').next_period_start(date(2026, 1, 31)))

    def test_first_billed_in_a_shorter_month(self):
        c = self.contract(date(2026, 1, 31), date(2026, 2, 28))
        self.assertEqual(c.next_period_start(c.next_billing_date), date(2026, 3, 31))

    def test_the_generator_bills_every_period_on_the_agreed_day(self):
        c = self.contract()
        with mock.patch.object(timezone, 'localdate', return_value=date(2026, 5, 31)):
            call_command('psa_generate_recurring_invoices', stdout=StringIO())
        c.refresh_from_db()
        self.assertEqual(list(Invoice.objects.filter(source_contract=c).order_by('billing_period_start')
                              .values_list('billing_period_start', flat=True)),
                         [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30),
                          date(2026, 5, 31)])
        self.assertEqual((c.next_billing_date, c.billing_day), (date(2026, 6, 30), 31))

    def test_arrears_and_proration_use_the_same_period_end(self):
        c = self.contract(bill_in_arrears=True, proration_enabled=True, end_date=date(2026, 3, 14))
        self.assertEqual(c.billing_due_on(date(2026, 2, 28)), date(2026, 3, 31))
        # 28 February to 30 March is 31 days, 15 of them active.
        self.assertAlmostEqual(c._proration_factor(date(2026, 2, 28), 'monthly'), 15 / 31)

    def test_a_new_date_sets_a_new_day(self):
        c = self.contract()
        c.next_billing_date = date(2026, 3, 10)
        c.save(update_fields=['next_billing_date'])
        c.refresh_from_db()
        self.assertEqual((c.billing_day, c.next_period_start(c.next_billing_date)), (10, date(2026, 4, 10)))
        # Also when the date was changed without save().
        Contract.objects.filter(pk=c.pk).update(next_billing_date=date(2026, 5, 20))
        c.refresh_from_db()
        self.assertEqual(c.next_period_start(c.next_billing_date), date(2026, 6, 20))

    def test_a_renewal_keeps_the_day(self):
        c = self.contract(date(2026, 1, 31), date(2026, 1, 31), end_date=date(2026, 2, 27), auto_renew=True,
                          auto_renew_period_months=12, last_billed_at=date(2026, 1, 31))
        c.next_billing_date = date(2026, 2, 28)
        c.save()
        with mock.patch.object(timezone, 'localdate', return_value=date(2026, 2, 28)):
            call_command('psa_auto_renew_contracts', stdout=StringIO())
        new = Contract.objects.get(parent_contract=c)
        self.assertEqual((new.next_billing_date, new.billing_day), (date(2026, 2, 28), 31))
        self.assertEqual(new.next_period_start(new.next_billing_date), date(2026, 3, 31))


class UpgradeTests(TestCase):
    """The migration gives a day back only where the contract never left it."""

    def check(self, start, nxt, last, expected):
        org = Organization.objects.create(name=f'Up {start} {nxt} {last}', slug=f'up-{Organization.objects.count()}')
        c = Contract.objects.create(organization=org, client_org=org, name='C', status='active',
                                    contract_type='managed_services', start_date=start, next_billing_date=nxt,
                                    billing_frequency='monthly', recurring_amount=Decimal('10'))
        Contract.objects.filter(pk=c.pk).update(billing_day=None)
        if last:
            Invoice.objects.create(organization=org, client_org=org, title='x', invoice_date=last,
                                   source_contract=c, billing_period_start=last)
        import_module('psa.migrations.0131_contract_billing_day').keep_day(apps, mock.Mock(connection=connection))
        c.refresh_from_db()
        self.assertEqual(c.billing_day, expected)
        return c

    def test_between_two_long_months(self):
        self.check(date(2026, 1, 31), date(2027, 2, 28), date(2027, 1, 31), 31)
        self.check(date(2027, 1, 31), date(2027, 2, 28), None, 31)

    def test_a_contract_that_already_moved_stays(self):
        self.check(date(2025, 1, 31), date(2027, 2, 28), date(2027, 1, 28), None)
        c = self.check(date(2025, 1, 31), date(2027, 3, 28), date(2027, 2, 28), None)
        c.save()      # a later save doesn't move it either
        self.assertEqual(c.next_period_start(c.next_billing_date), date(2027, 4, 28))
