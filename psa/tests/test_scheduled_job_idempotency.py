"""153.81 scheduled-job idempotency.

Late fees: the late-fee job's "already charged" check matches the invoice's
own tag, not every invoice number that starts with it. Before, the charge
"Late fee for INV-T-10 (…)" made INV-T-1 look charged, so INV-T-1 never got
its fee; a second run still adds nothing."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import Organization, SystemSetting
from psa.models import Charge, Invoice, InvoiceLineItem


def _invoice(org, number):
    inv = Invoice.objects.create(organization=org, client_org=org, title='Work', invoice_number=number,
                                 invoice_date=date(2020, 1, 1), due_date=date(2020, 1, 1), status='sent',
                                 currency='USD', tax_rate=Decimal('0'))
    InvoiceLineItem.objects.create(invoice=inv, description='line', quantity=Decimal('1'),
                                   unit_price=Decimal('100.00'), is_taxable=False)
    inv.recompute_totals()
    return inv


class LateFeeTagTests(TestCase):

    def setUp(self):
        ss = SystemSetting.get_settings()
        ss.late_fee_pct = Decimal('5.00')
        ss.late_fee_min_days_overdue = 1
        ss.save()
        self.org = Organization.objects.create(name='Late Tag Co', slug='late-tag-co')

    def test_a_longer_number_with_the_same_start_does_not_block_the_fee(self):
        _invoice(self.org, 'INV-T-1')
        ten = _invoice(self.org, 'INV-T-10')
        Charge.objects.create(organization=self.org, client_org=self.org, amount=Decimal('5.00'),
                              description=f'Late fee for {ten.invoice_number} (overdue $100.00, 5.00% applied)',
                              charge_date=date.today(), currency='USD', is_credit=False, recurrence='once')
        call_command('psa_apply_late_fees', stdout=StringIO())
        self.assertTrue(Charge.objects.filter(description__startswith='Late fee for INV-T-1 ').exists())
        self.assertEqual(Charge.objects.filter(description__startswith='Late fee for INV-T-10 ').count(), 1)

    def test_a_second_run_adds_nothing(self):
        _invoice(self.org, 'INV-T-1')
        _invoice(self.org, 'INV-T-10')
        call_command('psa_apply_late_fees', stdout=StringIO())
        call_command('psa_apply_late_fees', stdout=StringIO())
        self.assertEqual(Charge.objects.filter(description__startswith='Late fee').count(), 2)


class RecurringTicketCatchUpTests(TestCase):
    """153.81: psa_run_recurring_tickets saves the schedule's advance with each
    ticket. Before, next_run_at was saved once after the catch-up loop, so a
    run stopped part-way (killed, a reboot, the stale-run reclaim) left the
    tickets it had made and the old next_run_at, and the next run made them
    again."""

    def setUp(self):
        from psa.models import Queue, TicketPriority, TicketType
        from psa.tests._base import _setup_seed
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.org = Organization.objects.create(name='Recurring Co', slug='recurring-co')
        from psa.models import RecurringTicketSchedule
        self.sched = RecurringTicketSchedule.objects.create(
            organization=self.org, name='Daily check', template_subject='Check', template_body='b',
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), frequency='daily', interval=1,
            next_run_at=timezone.now() - timedelta(days=4, hours=1))

    def _tickets(self):
        from psa.models import Ticket
        return Ticket.objects.filter(recurring_schedule=self.sched).count()

    def test_a_run_stopped_part_way_is_not_repeated(self):
        from unittest import mock

        from psa.models import Ticket
        real = Ticket.objects.create
        calls = {'n': 0}

        def create(**kw):
            calls['n'] += 1
            if calls['n'] == 3:
                raise KeyboardInterrupt   # the process is stopped during the third cycle
            return real(**kw)
        with mock.patch.object(Ticket.objects, 'create', side_effect=create):
            with self.assertRaises(KeyboardInterrupt):
                call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.assertEqual(self._tickets(), 2)
        call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.assertEqual(self._tickets(), 5)   # 5 cycles due (4 days 1 hour ago .. today), each once
        call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.assertEqual(self._tickets(), 5)

    def test_an_error_is_kept_until_a_run_succeeds(self):
        from unittest import mock

        from psa.models import Ticket
        with mock.patch.object(Ticket.objects, 'create', side_effect=ValueError('no queue')):
            call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.sched.refresh_from_db()
        self.assertIn('no queue', self.sched.last_error)
        self.assertEqual(self._tickets(), 0)
        call_command('psa_run_recurring_tickets', stdout=StringIO())
        self.sched.refresh_from_db()
        self.assertEqual(self.sched.last_error, '')
        self.assertEqual(self._tickets(), 5)
