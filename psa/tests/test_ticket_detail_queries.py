"""153.72 / OPT-004: the ticket page's query count does not grow with the ticket's rows.

With a prepaid (block) agreement, the ticket page's billing estimate planned every pending time entry against the
agreement's blocks and read, per entry, the hours that entry already held (ledger.plan(exclude_entry=...)): one
query per time entry. Those postings are already read for all the entries in one query
(ledger.active_postings_by_entry); inside the page's read-only pass (coverage.agreements_read_once) plan() now
sums them from those rows, and ledger.summary() reuses the blocks and account plan() read.

* the ticket page runs the same number of queries with 1 or 6 time entries under a prepaid agreement, and with
  1 or 6 comments, attachments, watchers and expenses, for a superuser and a technician;
* plan() gives the same allocations from the pre-read rows as from its own query, for an entry that holds
  prepaid hours and for one that holds none; summary() gives the same figures inside and outside the pass.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone

from core.tests.test_page_budgets import PageBudgetBase

User = get_user_model()


class TicketPageQueriesDoNotGrowTests(PageBudgetBase):

    def _rows(self, ticket, n):
        from psa.models import TicketAttachment, TicketExpense, TicketWatcher
        self.work(ticket, n)
        for i in range(n):
            u = User.objects.create_user(f'watch_{ticket.pk}_{TicketWatcher.objects.count()}_{i}', 'w@x.com', 'pw')
            TicketWatcher.objects.create(ticket=ticket, user=u)
            TicketExpense.objects.create(ticket=ticket, user=self.superuser, amount=Decimal('5.00'),
                                         description=f'Cable {i}', incurred_on=timezone.localdate())
            TicketAttachment.objects.create(ticket=ticket, uploaded_by=self.superuser, filename=f'log{i}.txt',
                                            file=ContentFile(b'x', name=f'log{i}.txt'))

    def _check(self, user, org):
        tickets = self.realistic(org)       # the rich ticket has a prepaid block agreement with approved time
        rich = tickets[0]
        self._rows(rich, 1)                 # every kind present once (time, expenses: one read per kind)
        self.login(user, org)
        path = reverse('psa:ticket_detail', args=[rich.ticket_number])
        r, few = self.warm_count(path)
        self.assertEqual(r.status_code, 200)
        self.assertIsNotNone(r.context['charges'])
        self._rows(rich, 5)
        r, many = self.warm_count(path)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(few, many)

    def test_superuser(self):
        self._check(self.superuser, None)

    def test_technician(self):
        self._check(self.technician(), self.orgs[0])


class PlanFromPreReadPostingsTests(PageBudgetBase):

    def _contract_and_entries(self):
        from psa.models import Contract, TicketTimeEntry
        ticket = self.tickets(1, org=self.orgs[0])[0]
        self.agreement(self.orgs[0], ticket)       # one approved entry: it holds prepaid hours
        start = timezone.now() - timedelta(hours=1)
        pending = TicketTimeEntry.objects.create(ticket=ticket, user=self.superuser, started_at=start,
                                                 ended_at=start + timedelta(minutes=30), is_billable=True)
        held = TicketTimeEntry.objects.filter(ticket=ticket).exclude(pk=pending.pk).get()
        return Contract.objects.get(client_org=self.orgs[0]), held, pending

    def test_same_allocations(self):
        from psa.billing import coverage, ledger
        from psa.models import PrepaidPosting
        contract, held, pending = self._contract_and_entries()
        self.assertTrue(PrepaidPosting.objects.filter(time_entry_ref=held.pk, kind='consumption').exists())
        on = timezone.localdate()
        for entry in (held, pending):
            for minutes in (30, 90, 900):
                with self.subTest(entry=entry.pk, minutes=minutes):
                    direct = ledger.plan(contract, on, minutes, exclude_entry=entry)
                    with coverage.agreements_read_once():
                        ledger.active_postings_by_entry([held.pk, pending.pk])
                        with self.assertNumQueries(3):   # blocks, account, balances; no per-entry read
                            ledger.plan(contract, on, 1, exclude_entry=held)
                        with self.assertNumQueries(0):
                            memo = ledger.plan(contract, on, minutes, exclude_entry=entry)
                    self.assertEqual([(getattr(b, 'pk', None), m) for b, m in direct[0]],
                                     [(getattr(b, 'pk', None), m) for b, m in memo[0]])
                    self.assertEqual(direct[1:], memo[1:])

    def test_same_summary(self):
        from psa.billing import coverage, ledger
        contract, held, _pending = self._contract_and_entries()
        direct = ledger.summary(contract)
        with coverage.agreements_read_once():
            ledger.plan(contract, timezone.localdate(), 30, exclude_entry=held)
            memo = ledger.summary(contract)
        self.assertEqual(vars(direct), vars(memo))
