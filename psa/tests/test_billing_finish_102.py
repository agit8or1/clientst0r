"""Phase 102.3 / 102.4 / 102.6 / 102.9 and 1.3 follow-ups.

102.9  out-of-scope time under a flat-fee agreement, customer approval of
       extra work (portal and recorded), the stock picker, items and the
       billing summary in the mobile API.
102.3  recurring fees and customer-approved work in the Ready for Billing queue.
102.4  project milestones on a consolidated draft.
102.6  billing in arrears, failed-billing alerts, the in-app dry run and the
       automatic billing switch.
1.3    per-cycle rollover of prepaid hours.
"""
import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, ScheduledTask
from inventory.models import InventoryItem
from psa.billing import billed, consolidated, extra_work as xw, invoicing, ledger
from psa.billing import queue as bq
from psa.billing import recurring as rb
from psa.billing import ticket_charges as tc
from psa.models import (
    Contract, ExtraWorkRequest, Invoice, InvoiceLineItem, PrepaidBlock, PrepaidPosting, Project, ProjectTask,
    PSAApproval, RecurringBillingIssue, RecurringBillingRun, TicketExpense, TicketTimeEntry,
)
from psa.tests._base import TEST_MIDDLEWARE, grant_portal
from psa.tests.test_billing_102_consolidated import _ConsBase
from psa.tests.test_ticket_time_charges_101_5 import _login

D = Decimal


class _Base(_ConsBase):

    def _out_of_scope_entry(self, minutes=60, ticket=None):
        e = self._entry(minutes, ticket=ticket)
        TicketTimeEntry.objects.filter(pk=e.pk).update(classification='out_of_scope')
        e.refresh_from_db()
        return e


# --- 102.9 out of scope ---------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OutOfScopeTests(_Base):

    def test_out_of_scope_bills_under_a_flat_fee_agreement(self):
        self._managed(hourly_rate=D('120'))
        covered = self._entry(60)
        extra = self._out_of_scope_entry(90)
        lines, _info = invoicing.ticket_billing_lines(self.ticket)
        by_id = {ln['source_id']: ln for ln in lines}
        self.assertEqual(D(str(by_id[str(covered.pk)]['unit_price'])), D('0'))
        self.assertEqual(D(str(by_id[str(extra.pk)]['unit_price'])), D('120'))
        self.assertIn('[out of scope]', by_id[str(extra.pk)]['description'])

    def test_out_of_scope_never_consumes_prepaid_hours(self):
        c = self._contract()
        e = self._out_of_scope_entry(60)
        self._approve(e)
        self.assertFalse(PrepaidPosting.objects.filter(time_entry_ref=e.pk).exists())
        self.assertEqual(ledger.summary(Contract.objects.get(pk=c.pk)).remaining_hours, D('10.00'))
        lines, _info = invoicing.ticket_billing_lines(self.ticket)
        self.assertEqual([D(str(ln['unit_price'])) for ln in lines if ln['source'] == 'time'], [D('100')])

    def test_out_of_scope_is_a_form_choice(self):
        self.assertIn('out_of_scope', tc.CLASSIFICATION_CODES)


# --- 102.9 customer approval of extra work ---------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExtraWorkTests(_Base):

    def _request(self, **kw):
        e = self._out_of_scope_entry(60)
        item, _w = tc.add_item(self.ticket, self.admin, category='parts', description='Switch', unit_price='200')
        req = xw.request_approval(self.ticket, self.admin, title='Replace switch', estimate_amount='300',
                                  entry_ids=[e.pk], item_ids=[item.pk], **kw)
        return req, e, item

    def test_pending_request_withholds_its_lines(self):
        req, e, item = self._request()
        self.assertEqual(req.approval.object_type, 'psa.ExtraWorkRequest')
        self.assertTrue(req.approval.is_client_approval)
        lines, info = invoicing.ticket_billing_lines(self.ticket)
        self.assertEqual(lines, [])
        self.assertEqual([x.pk for x in info['awaiting_customer']], [e.pk])
        self.assertEqual([x.pk for x in info['awaiting_customer_items']], [item.pk])
        est = tc.ticket_estimate(self.ticket)
        self.assertEqual({r['state'] for r in est.entries}, {'awaiting_customer'})
        self.assertEqual({r['state'] for r in est.items}, {'awaiting_customer'})
        self.assertTrue(any('approve extra work' in b for b in est.blockers))
        inv, _info, _c = billed.draft_ticket_invoice(self.ticket, actor=self.admin)
        self.assertIsNone(inv)
        self.assertTrue(AuditLog.objects.filter(object_type='psa.ExtraWorkRequest', action='create').exists())

    def test_portal_hook_approves_and_lines_bill_once(self):
        req, e, item = self._request()
        portal_user = User.objects.create_user('xw_cust', 'c@x.test', 'pw')
        self.assertTrue(xw.on_approval_decided(req.approval, portal_user, True, 'go ahead'))
        self.assertFalse(xw.on_approval_decided(req.approval, portal_user, False, 'changed mind'))
        req.refresh_from_db()
        self.assertEqual((req.status, req.decided_by), ('approved', portal_user))
        lines, _info = invoicing.ticket_billing_lines(self.ticket)
        self.assertEqual(sorted((ln['source'], ln['source_id']) for ln in lines),
                         sorted([('time', str(e.pk)), ('expense', str(item.pk))]))
        self.assertTrue(all('customer-approved extra work' in ln['description'] for ln in lines))
        self._sent()
        g = {x.client.pk: x for x in bq.build_queue(self.admin)}[self.cust.pk]
        self.assertEqual(g.customer_approved_count, 2)
        self.assertEqual({ln.coverage for ln in g.tickets[0].lines}, {'customer_approved'})
        inv, _i, _c = billed.draft_ticket_invoice(self.ticket, actor=self.admin)
        self.assertEqual(inv.subtotal, D('300.00'))
        again, _i, _c = billed.draft_ticket_invoice(self.ticket, actor=self.admin)
        self.assertIsNone(again)

    def test_declined_keeps_lines_off_until_unlinked(self):
        req, e, item = self._request()
        xw.on_approval_decided(req.approval, self.admin, False, 'too expensive')
        self.assertEqual(invoicing.ticket_billing_lines(self.ticket)[0], [])
        self.assertEqual(xw.unlink(req, self.admin, item_ids=[item.pk]), 1)
        lines, _info = invoicing.ticket_billing_lines(self.ticket)
        self.assertEqual([ln['source_id'] for ln in lines], [str(item.pk)])

    def test_recording_needs_permission_and_a_note(self):
        req, _e, _i = self._request()
        tech = self._tech_with(scope=[self.cust])
        with self.assertRaises(PermissionDenied):
            xw.record_customer_decision(req, tech, approved=True, note='phone')
        with self.assertRaises(xw.ExtraWorkError):
            xw.record_customer_decision(req, self.admin, approved=True, note='')
        xw.record_customer_decision(req, self.admin, approved=True, note='Phoned Ann 10:00')
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        self.assertEqual(PSAApproval.objects.get(pk=req.approval_id).status, 'approved')
        with self.assertRaises(xw.ExtraWorkError):
            xw.record_customer_decision(req, self.admin, approved=False, note='again')

    def test_withdraw_and_invoiced_lines_cannot_be_linked(self):
        req, _e, _i = self._request()
        xw.withdraw(req, self.admin, 'not needed')
        self.assertEqual(PSAApproval.objects.get(pk=req.approval_id).status, 'cancelled')
        with self.assertRaises(xw.ExtraWorkError):
            xw.withdraw(req, self.admin)
        e2 = self._entry(30)
        self._sent()
        billed.draft_ticket_invoice(self.ticket, actor=self.admin)
        self.assertTrue(InvoiceLineItem.objects.filter(source='time', source_id=str(e2.pk)).exists())
        with self.assertRaises(xw.ExtraWorkError):
            xw.request_approval(self.ticket, self.admin, title='Late', entry_ids=[e2.pk])

    def test_views_permissions_and_boundaries(self):
        e = self._entry(60)
        url = reverse('psa:ticket_extra_work_request', args=[self.ticket.ticket_number])
        r = self._client().post(url, {'title': 'More work', 'estimate_amount': '50', 'entry': [e.pk]})
        self.assertEqual(r.status_code, 302)
        req = ExtraWorkRequest.objects.get()
        self.assertEqual(list(req.time_entries.all()), [e])
        # A technician without tickets_edit cannot ask.
        viewer = self._tech_with(scope=[self.cust], tickets_edit=False)
        r = _login(viewer, self.cust).post(url, {'title': 'x'})
        self.assertIn(r.status_code, (403, 404))
        # A technician outside the customer's scope cannot reach the ticket.
        other = Organization.objects.create(name='Other', slug='xw-other')
        outsider = self._tech_with(scope=[other])
        r = _login(outsider, other).post(
            reverse('psa:ticket_extra_work_withdraw', args=[self.ticket.ticket_number, req.pk]))
        self.assertIn(r.status_code, (403, 404))
        # A customer user cannot use the staff endpoints.
        cust_user = User.objects.create_user('xw_c', 'c@x.test', 'pw')
        Membership.objects.create(user=cust_user, organization=self.cust, role=Role.ADMIN, is_active=True)
        r = _login(cust_user, self.cust).post(
            reverse('psa:ticket_extra_work_record', args=[self.ticket.ticket_number, req.pk]),
            {'decision': 'approve', 'note': 'me'})
        self.assertIn(r.status_code, (403, 404))
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')
        # Recording through the view (superuser) with a note.
        r = self._client().post(reverse('psa:ticket_extra_work_record', args=[self.ticket.ticket_number, req.pk]),
                                {'decision': 'approve', 'note': 'email 9 Dec'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')

    def test_item_added_waiting_for_a_request(self):
        req = xw.request_approval(self.ticket, self.admin, title='Parts')
        r = self._client().post(reverse('psa:ticket_item_add', args=[self.ticket.ticket_number]), {
            'category': 'parts', 'description': 'Cable', 'unit_price': '9', 'quantity': '1', 'extra_work': req.pk,
            'is_billable': '1'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(TicketExpense.objects.get().extra_work_id, req.pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExtraWorkPortalTests(_Base):
    """The customer decides in the portal (client approvals)."""

    def setUp(self):
        super().setUp()
        from core.models import SystemSetting
        from psa.models import ClientPSASettings
        s = SystemSetting.get_settings()
        s.psa_portal_customer_approvals_enabled = True
        s.save()
        ClientPSASettings.objects.update_or_create(organization=self.cust, defaults={'portal_enabled': True})
        self.cust_user = User.objects.create_user('xw_portal', 'p@x.test', 'pw')
        grant_portal(Membership.objects.create(user=self.cust_user, organization=self.cust, role=Role.READONLY,
                                  is_active=True, is_org_admin=True))

    def test_customer_approves_in_the_portal(self):
        e = self._out_of_scope_entry(60)
        req = xw.request_approval(self.ticket, self.admin, title='Extra cabling', entry_ids=[e.pk])
        c = _login(self.cust_user, self.cust)
        r = c.post(f'/portal/approvals/{req.approval_id}/decide/', {'decision': 'approve', 'comment': 'ok'})
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        lines, _info = invoicing.ticket_billing_lines(self.ticket)
        self.assertEqual([ln['source_id'] for ln in lines], [str(e.pk)])

    def test_other_customer_cannot_decide(self):
        req = xw.request_approval(self.ticket, self.admin, title='Extra')
        other = Organization.objects.create(name='Elsewhere', slug='xw-elsewhere')
        u = User.objects.create_user('xw_other', 'o@x.test', 'pw')
        Membership.objects.create(user=u, organization=other, role=Role.ADMIN, is_active=True, is_org_admin=True)
        r = _login(u, other).post(f'/portal/approvals/{req.approval_id}/decide/', {'decision': 'approve'})
        self.assertIn(r.status_code, (302, 403, 404))
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')


# --- 102.9 stock picker and mobile API --------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StockPickerTests(_Base):

    def setUp(self):
        super().setUp()
        self.msp = Organization.objects.create(name='Our MSP', slug='xw-msp')
        self.msp_item = InventoryItem.objects.create(organization=self.msp, name='Spare PSU', quantity=3)
        self.cust_item = InventoryItem.objects.create(organization=self.cust, name='Onsite drive', quantity=1)
        other = Organization.objects.create(name='Third', slug='xw-third')
        self.other_item = InventoryItem.objects.create(organization=other, name='Theirs', quantity=9)

    def test_choices_include_customer_and_msp_stock_only(self):
        items, _locs = tc.stock_choices(self.ticket, self.msp)
        self.assertEqual({i.pk for i in items}, {self.msp_item.pk, self.cust_item.pk})
        self.assertTrue(any('MSP stock' in i.picker_label for i in items))
        from inventory.models import InventoryLocation
        loc = InventoryLocation.objects.create(organization=self.msp, name='Van 1')
        InventoryItem.objects.filter(pk=self.msp_item.pk).update(storage_location=loc)
        items, locs = tc.stock_choices(self.ticket, self.msp, loc.pk)
        self.assertEqual([i.pk for i in items], [self.msp_item.pk])
        self.assertIn(loc, locs)

    def test_add_item_from_msp_stock_and_not_from_others(self):
        c = _login(self.admin, self.msp)
        url = reverse('psa:ticket_item_add', args=[self.ticket.ticket_number])
        r = c.post(url, {'category': 'parts', 'inventory_item': self.msp_item.pk, 'quantity': '1', 'unit_price': '80',
                         'is_billable': '1'})
        self.assertEqual(r.status_code, 302)
        row = TicketExpense.objects.get()
        self.assertEqual((row.inventory_item_id, row.inventory_state), (self.msp_item.pk, 'reserved'))
        r = c.post(url, {'category': 'parts', 'inventory_item': self.other_item.pk, 'quantity': '1',
                         'unit_price': '1'})
        self.assertEqual(r.status_code, 404)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobileBillingApiTests(_Base):
    """The mobile API scopes tickets to the user's memberships."""

    def _member(self, user, org=None):
        Membership.objects.get_or_create(user=user, organization=org or self.cust,
                                         defaults={'role': Role.READONLY, 'is_active': True})
        return user

    def _api(self, user, method='get', data=None):
        import json

        from api_mobile.models import MobileAuthToken
        token, _row = MobileAuthToken.issue(user)
        kw = {'HTTP_AUTHORIZATION': f'Token {token}'}
        if data is not None:
            kw.update(data=json.dumps(data), content_type='application/json')
        from django.test import Client
        return getattr(Client(), method)(f'/api/mobile/v1/tickets/{self.ticket.pk}/billing/', **kw)

    def test_summary_items_and_cost_only_with_permission(self):
        self._entry(60)
        tc.add_item(self.ticket, self.admin, category='parts', description='Cable', unit_price='5', unit_cost='2')
        r = self._api(self._member(self.admin))
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body['ready_total'], '105.00')
        self.assertEqual(len(body['items']), 1)
        self.assertIn('cost_total', body)
        tech = self._member(self._tech_with(scope=[self.cust]))
        body = self._api(tech).json()
        self.assertNotIn('cost_total', body)
        self.assertNotIn('unit_cost', body['items'][0])

    def test_add_item_needs_tickets_edit_and_customers_are_refused(self):
        r = self._api(self._member(self.admin), 'post',
                      {'category': 'parts', 'description': 'Patch lead', 'unit_price': '3'})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(TicketExpense.objects.get().description, 'Patch lead')
        viewer = self._member(self._tech_with(scope=[self.cust], tickets_edit=False))
        r = self._api(viewer, 'post', {'category': 'parts', 'description': 'x', 'unit_price': '1'})
        self.assertEqual(r.status_code, 403)
        cust_user = User.objects.create_user('mob_c', 'c@x.test', 'pw')
        Membership.objects.create(user=cust_user, organization=self.cust, role=Role.ADMIN, is_active=True)
        r = self._api(cust_user)
        self.assertIn(r.status_code, (403, 404))
        other = Organization.objects.create(name='Far', slug='mob-far')
        outsider = self._member(self._tech_with(scope=[other]), other)
        self.assertEqual(self._api(outsider).status_code, 404)


# --- 102.4 milestones on a consolidated draft -----------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConsolidatedMilestoneTests(_Base):

    def setUp(self):
        super().setUp()
        self.project = Project.objects.create(organization=self.cust, client_org=self.cust, name='Move',
                                              billing_type=Project.BILLING_MILESTONE)
        self.m1 = ProjectTask.objects.create(project=self.project, title='Phase 1', is_milestone=True,
                                             status='done', billing_amount=D('500'))
        self.m2 = ProjectTask.objects.create(project=self.project, title='Phase 2', is_milestone=True,
                                             status='todo', billing_amount=D('700'))

    def test_milestone_with_tickets_on_one_draft_once(self):
        self._work(self.ticket)
        res = consolidated.draft_consolidated(self.cust, actor=self.admin, ticket_ids=[self.ticket.pk],
                                              milestone_ids=[self.m1.pk, self.m2.pk])
        inv = res.invoice
        self.assertIn(('manual', f'milestone:{self.m1.pk}'), set(inv.line_items.values_list('source', 'source_id')))
        self.assertEqual(inv.subtotal, D('100') + D('5') + D('500'))
        self.assertTrue(any('milestone' in n for n in res.notes))   # m2 is not done
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.billed_on_invoice_id, inv.pk)
        again = consolidated.draft_consolidated(self.cust, actor=self.admin, milestone_ids=[self.m1.pk])
        self.assertIsNone(again.invoice)
        none, msg = self.project.generate_invoice()
        self.assertIsNone(none)

    def test_stale_milestone_read_bills_nothing_twice(self):
        stale = consolidated._read_milestones(self.cust, [self.m1.pk])
        self.project.generate_invoice()
        with mock.patch.object(consolidated, '_read_milestones', return_value=stale):
            with self.assertRaises(billed.DoubleBilling):
                consolidated.draft_consolidated(self.cust, actor=self.admin, milestone_ids=[self.m1.pk])
        self.assertEqual(Invoice.objects.count(), 1)

    def test_queue_view_posts_milestones(self):
        url = reverse('psa:billing_queue_draft', args=[self.cust.pk])
        r = self._client().post(url, {'consolidated': '1', 'milestone': [self.m1.pk]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Invoice.objects.get().line_items.get().source_id, f'milestone:{self.m1.pk}')

    def test_other_customers_milestone_is_ignored(self):
        other = Organization.objects.create(name='Else', slug='ms-else')
        p = Project.objects.create(organization=other, client_org=other, name='Theirs',
                                   billing_type=Project.BILLING_MILESTONE)
        m = ProjectTask.objects.create(project=p, title='X', is_milestone=True, status='done', billing_amount=D('1'))
        res = consolidated.draft_consolidated(self.cust, actor=self.admin, milestone_ids=[m.pk])
        self.assertIsNone(res.invoice)


# --- 102.3 recurring fees in the queue ------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QueueRecurringTests(_Base):

    def test_due_agreement_fee_is_listed_without_other_work(self):
        c = self._managed()
        groups = {g.client.pk: g for g in bq.build_queue(self.admin)}
        g = groups[self.cust.pk]
        self.assertEqual([ln.source_id for ln in g.recurring], [f'{c.pk}:{self.today.isoformat()}'])
        self.assertEqual(g.recurring_total, D('500.00'))
        self.assertEqual(bq.summary(list(groups.values()))['recurring_total'], D('500.00'))
        # Billed by the recurring run, it leaves the queue.
        call_command('psa_generate_recurring_invoices', '--no-catch-up', stdout=io.StringIO())
        self.assertFalse(any(g.recurring for g in bq.build_queue(self.admin)))

    def test_not_due_or_out_of_reach_fee_is_not_listed(self):
        self._managed(next_billing_date=self.today + timedelta(days=3))
        self.assertEqual(bq.build_queue(self.admin), [])
        self._managed(name='Due')
        other = Organization.objects.create(name='Away', slug='q-away')
        tech = self._tech_with(scope=[other], billing_view_invoices=True)
        self.assertEqual(bq.build_queue(tech), [])


# --- 102.6 recurring billing gaps -----------------------------------------------------

def _run(*args):
    out = io.StringIO()
    call_command('psa_generate_recurring_invoices', '--no-catch-up', *args, stdout=out)
    return out.getvalue()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ArrearsTests(_Base):

    def test_billed_after_the_period_ends(self):
        start = self.today - relativedelta(months=1)
        end = start + relativedelta(months=1)   # the day before today at the end of some months
        c = self._managed(bill_in_arrears=True, next_billing_date=self.today)
        _run()
        self.assertFalse(Invoice.objects.exists())                   # current period not over
        Contract.objects.filter(pk=c.pk).update(next_billing_date=start)
        _run()
        inv = Invoice.objects.get()
        self.assertEqual((inv.billing_period_start, inv.invoice_date), (start, end))
        self.assertIn('in arrears', inv.title)
        c.refresh_from_db()
        self.assertEqual(c.next_billing_date, end)
        _run()
        self.assertEqual(Invoice.objects.count(), 1)

    def test_cancel_at_period_end_bills_last_period_then_cancels(self):
        start = self.today - relativedelta(months=1)
        c = self._managed(bill_in_arrears=True, next_billing_date=start, cancel_at_period_end=True)
        call_command('psa_advance_subscription_lifecycle', stdout=io.StringIO())
        c.refresh_from_db()
        self.assertEqual(c.status, 'active')                       # lifecycle leaves it to billing
        _run()
        c.refresh_from_db()
        self.assertEqual((c.status, Invoice.objects.count()), ('cancelled', 1))
        _run()
        self.assertEqual(Invoice.objects.count(), 1)

    def test_consolidated_fee_follows_arrears(self):
        c = self._managed(bill_in_arrears=True, next_billing_date=self.today)
        st = consolidated.contract_fee_status(c, self.today)
        self.assertFalse(st.ok)
        self.assertIn('due on', st.reason)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FailedBillingAlertTests(_Base):

    def test_failure_is_an_issue_and_others_still_bill(self):
        bad = self._managed(name='Bad')
        good = self._managed(name='Good')
        real = Contract.generate_invoice

        def flaky(self_, *a, **kw):
            if self_.pk == bad.pk:
                raise RuntimeError('tax service down')
            return real(self_, *a, **kw)
        with mock.patch.object(Contract, 'generate_invoice', flaky):
            with self.assertRaises(CommandError) as ctx:
                _run()
        self.assertIn('not generated', str(ctx.exception))
        self.assertEqual(list(Invoice.objects.values_list('source_contract_id', flat=True)), [good.pk])
        issue = RecurringBillingIssue.objects.get()
        self.assertEqual((issue.kind, issue.contract_id, issue.resolved_at), ('failed', bad.pk, None))
        warn = rb.system_warnings()
        self.assertEqual(len(warn), 1)
        self.assertEqual(warn[0]['severity'], 'high')
        from core.system_warnings import collect_system_warnings
        self.assertTrue(any(w['category'] == 'recurring_billing' for w in collect_system_warnings()))
        run = RecurringBillingRun.objects.get(kind='live')
        self.assertEqual((run.billed_count, run.failed_count), (1, 1))
        # Fixed: the next run bills the period and resolves the issue.
        _run()
        issue.refresh_from_db()
        self.assertIsNotNone(issue.resolved_at)
        self.assertEqual(rb.system_warnings(), [])

    def test_repeated_failure_updates_one_issue(self):
        c = self._managed()
        with mock.patch.object(Contract, 'generate_invoice', side_effect=RuntimeError('x')):
            for _ in range(2):
                with self.assertRaises(CommandError):
                    _run()
        issue = RecurringBillingIssue.objects.get(contract=c)
        self.assertEqual(issue.occurrences, 2)

    def test_behind_agreement_is_an_issue(self):
        c = self._managed(next_billing_date=self.today - relativedelta(months=3))
        with self.assertRaises(CommandError):
            _run()
        self.assertEqual(RecurringBillingIssue.objects.get(contract=c).kind, 'behind')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DryRunAndSwitchTests(_Base):

    def setUp(self):
        super().setUp()
        ScheduledTask.get_or_create_defaults()
        ScheduledTask.objects.filter(task_type=rb.TASK_TYPE).update(enabled=False)

    def test_dry_run_writes_nothing_but_the_run(self):
        c = self._managed()
        self._managed(name='Behind', next_billing_date=self.today - relativedelta(months=3))
        run = rb.dry_run(self.admin)
        self.assertFalse(Invoice.objects.exists())
        c.refresh_from_db()
        self.assertEqual(c.next_billing_date, self.today)
        self.assertEqual((run.billed_count, run.skipped_count, run.total), (1, 1, D('500.00')))
        kinds = {r['contract']: (r['action'], r['kind']) for r in run.plan}
        self.assertEqual(kinds, {'Managed': ('bill', ''), 'Behind': ('skip', 'behind')})
        # What the dry run said is what the run bills.
        with self.assertRaises(CommandError):
            _run()
        self.assertEqual(Invoice.objects.get().total, D('500.00'))

    def test_switch_on_needs_a_recent_dry_run(self):
        with self.assertRaises(ValueError):
            rb.set_automatic(self.admin, True)
        run = rb.dry_run(self.admin)
        RecurringBillingRun.objects.filter(pk=run.pk).update(started_at=timezone.now() - timedelta(hours=30))
        with self.assertRaises(ValueError):
            rb.set_automatic(self.admin, True)
        run = rb.dry_run(self.admin)
        self.assertTrue(rb.set_automatic(self.admin, True, dry_run_id=run.pk))
        self.assertTrue(rb.task().enabled)
        self.assertTrue(rb.set_automatic(self.admin, False))
        self.assertFalse(rb.task().enabled)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='recurring_billing').exists())

    def test_page_and_actions_permissions(self):
        url = reverse('psa:recurring_billing')
        self.assertEqual(self._client().get(url).status_code, 200)
        r = self._client().post(reverse('psa:recurring_billing_action'), {'action': 'dry_run'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(RecurringBillingRun.objects.filter(kind='dry_run').count(), 1)
        self.assertEqual(self._client().get(url).status_code, 200)
        # Scoped technician (not every customer) and customer users: 404.
        tech = self._tech_with(scope=[self.cust], billing_send_invoices=True, billing_view_invoices=True)
        self.assertEqual(_login(tech, self.cust).get(url).status_code, 404)
        self.assertEqual(_login(tech, self.cust).post(reverse('psa:recurring_billing_action'),
                                                      {'action': 'switch_on'}).status_code, 404)
        cust_user = User.objects.create_user('rb_c', 'c@x.test', 'pw')
        Membership.objects.create(user=cust_user, organization=self.cust, role=Role.ADMIN, is_active=True)
        self.assertEqual(_login(cust_user, self.cust).get(url).status_code, 404)

    def test_resolve_issue_by_hand(self):
        c = self._managed()
        issue = rb.raise_issue(c, 'push_failed', self.today, 'QBO 500')
        r = self._client().post(reverse('psa:recurring_billing_action'),
                                {'action': 'resolve', 'issue': issue.pk, 'note': 'pushed by hand'})
        self.assertEqual(r.status_code, 302)
        issue.refresh_from_db()
        self.assertEqual((issue.resolution, issue.resolved_by), ('pushed by hand', self.admin))


# --- 1.3 per-cycle rollover -----------------------------------------------------------

class CycleRolloverTests(_Base):

    def _retainer(self, **kw):
        start = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        d = dict(contract_type='retainer', total_hours=D('5'), billing_frequency='monthly', start_date=start,
                 end_date=None, rollover_percent=D('50'), rollover_expiry_days=60)
        d.update(kw)
        return self._contract(**d), start

    def test_unused_cycle_hours_roll_over_once(self):
        c, start = self._retainer()
        last = self._entry(60, days_ago=(self.today - start).days - 1)   # 1h in the previous cycle
        self._approve(last)
        self.assertEqual(ledger.rollover_cycles(), 1)
        self.assertEqual(ledger.rollover_cycles(), 0)
        roll = PrepaidBlock.objects.get(contract=c, kind='rollover')
        this_cycle_start = start + relativedelta(months=1)
        self.assertEqual((roll.starts_on, roll.expires_on), (this_cycle_start, this_cycle_start + timedelta(days=60)))
        self.assertEqual(ledger.block_balances(c)[roll.pk], D('2'))          # 50% of 4h
        prev = PrepaidBlock.objects.get(contract=c, kind='cycle', starts_on=start)
        self.assertEqual(ledger.block_balances(c)[prev.pk], D('2'))
        s = ledger.summary(Contract.objects.get(pk=c.pk))
        self.assertEqual((s.remaining_hours, s.total_hours), (D('7.00'), D('7.00')))
        # Rolled hours are used first this cycle (earliest expiry first is the cycle; the
        # rollover expires later, so the cycle's own hours go first).
        e = self._entry(360)
        self._approve(e)
        self.assertEqual(ledger.summary(Contract.objects.get(pk=c.pk)).remaining_hours, D('1.00'))
        posts = PrepaidPosting.objects.filter(kind='rollover', contract=c)
        self.assertEqual(sorted(p.hours for p in posts), [D('-2'), D('2')])
        self.assertTrue(AuditLog.objects.filter(object_type='psa.PrepaidPosting',
                                                extra_data__kind='rollover').exists())

    def test_no_rollover_without_percent_and_lifecycle_runs_it(self):
        c, start = self._retainer(rollover_percent=D('0'))
        ledger.open_ledger(c)
        self.assertEqual(ledger.due_cycle_rollovers(), [])
        c2, _s = self._retainer(name='Second', rollover_percent=D('100'))
        ledger.open_ledger(c2)
        out = io.StringIO()
        call_command('psa_advance_subscription_lifecycle', stdout=out)
        self.assertIn('1 billing cycle(s) rolled over', out.getvalue())
        roll = PrepaidBlock.objects.get(contract=c2, kind='rollover')
        self.assertEqual(ledger.block_balances(c2)[roll.pk], D('5'))
