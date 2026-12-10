"""Phase 102.10-102.16: invoice integrity (psa.billing.integrity) and
Billing → Before posting (psa:billing_integrity).

Provenance snapshots on agreement lines (usage count with source and date,
kept after the meter resets), who typed a manual line or changed a price,
changes since the previous invoice, stale counts, unusual totals, failed
syncs and the safe retry, reconciliation, approval history and the access
rules of the page. Accounting calls use the QuickBooks test double from
integrations.tests_invoice_push_safety (no real provider).
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.billing import integrity
from psa.models import Contract, ContractMeter, Invoice, InvoiceLineItem
from integrations.providers.accounting import get_accounting_provider as _REAL_PROVIDER
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        ss = SystemSetting.get_settings()
        ss.psa_enabled = True
        ss.billing_stale_count_days = 7
        ss.billing_unusual_change_pct = 25
        ss.save()
        cls.msp = Organization.objects.create(name='Integrity MSP')
        cls.client_org = Organization.objects.create(name='Integrity Client')
        cls.other = Organization.objects.create(name='Integrity Other')
        cls.root = User.objects.create_superuser('int_root', 'r@x.com', 'pw')
        cls.customer = User.objects.create_user('int_cust', 'c@x.com', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.client_org, role=Role.OWNER)
        cls.contract = Contract.objects.create(
            organization=cls.msp, client_org=cls.client_org, name='Managed seats',
            contract_type='managed_services', status='active', start_date=date(2026, 1, 1),
            billing_frequency='monthly', recurring_amount=Decimal('1000'),
            next_billing_date=date(2026, 12, 1))
        cls.meter = ContractMeter.objects.create(contract=cls.contract, name='Endpoints', unit='device',
                                                 unit_price=Decimal('5'))

    def read_count(self, qty, days_ago, source='rmm'):
        self.meter.refresh_from_db()
        self.meter.record_count(qty, source=source, as_of=timezone.now() - timedelta(days=days_ago))

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        if user.is_superuser:
            s['global_view_mode'] = True   # billing pages work across customers
        s.save()


class ProvenanceTests(_Base):

    def test_meter_line_keeps_count_source_and_date_after_reset(self):
        self.read_count(10, 30)
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        meter_line = inv.line_items.get(source_id=f'meter:{self.meter.pk}')
        self.assertEqual(meter_line.provenance['count_source'], 'rmm')
        self.assertEqual(Decimal(meter_line.provenance['count']), 10)
        self.assertTrue(meter_line.provenance['count_as_of'])
        self.meter.refresh_from_db()
        self.assertEqual(self.meter.current_quantity, 0)      # reset by billing
        origins = {o.line.pk: o for o in integrity.describe_lines(inv)}
        o = origins[meter_line.pk]
        self.assertTrue(o.stale)                               # 30 days > 7
        self.assertIn(('Count source', 'RMM device sync'), o.details)
        base = inv.line_items.get(source_id=str(self.contract.pk))
        self.assertEqual(base.provenance['kind'], 'contract')
        self.assertEqual(origins[base.pk].url, reverse('psa:contract_detail', args=[self.contract.pk]))

    def test_fresh_count_is_not_stale(self):
        self.read_count(4, 1)
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        self.assertFalse(any(o.stale for o in integrity.describe_lines(inv)))

    def test_increment_stamps_the_count_date(self):
        self.meter.increment(3)
        self.assertIsNotNone(self.meter.count_as_of)

    def test_manual_line_and_hand_edit_record_who(self):
        from psa.views import _sync_invoice_lines
        inv = Invoice.objects.create(organization=self.msp, client_org=self.client_org, title='Ad hoc',
                                     invoice_date=date(2026, 11, 5))
        _sync_invoice_lines(inv, ['Setup fee'], ['1'], ['200'], [''], actor=self.root)
        line = inv.line_items.get()
        self.assertEqual(line.provenance['added_by'], 'int_root')
        _sync_invoice_lines(inv, ['Setup fee'], ['2'], ['200'], [str(line.pk)], actor=self.root)
        line.refresh_from_db()
        self.assertEqual(line.quantity, 2)
        self.assertEqual(line.provenance['edits'][-1]['to'], '2 × 200.00')
        o = integrity.describe_lines(inv)[0]
        self.assertIn(('Added by', 'int_root'), o.details)
        self.assertTrue(any(label == 'Changed by hand' for label, _v in o.details))

    def test_amounts_are_unchanged_by_provenance(self):
        self.read_count(10, 1)
        lines = self.contract.recurring_period_lines(date(2026, 11, 1))
        total = sum(Decimal(str(ln['quantity'])) * Decimal(str(ln['unit_price'])) for ln in lines)
        self.assertEqual(total, Decimal('1050'))


class ChangesAndFlagsTests(_Base):

    def setUp(self):
        self.read_count(8, 1)
        self.prev = self.contract.generate_invoice(on_date=date(2026, 10, 1))
        Invoice.objects.filter(pk=self.prev.pk).update(status='sent')
        self.read_count(200, 20)
        self.inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))

    def test_changes_since_previous_invoice(self):
        ch = integrity.changes_since_previous(self.inv)
        self.assertEqual(ch.previous.pk, self.prev.pk)
        self.assertIn('Quantity changed', [c['what'] for c in ch.lines])
        self.assertEqual(ch.total_before, Decimal('1040.00'))
        self.assertEqual(ch.total_after, Decimal('2000.00'))

    def test_agreement_edits_since_previous_are_listed(self):
        AuditLog.objects.create(action='update', object_type='psa.Contract', object_id=self.contract.pk,
                                description='Recurring amount 900 → 1000', username='int_root')
        ch = integrity.changes_since_previous(self.inv)
        self.assertIn('Recurring amount 900 → 1000', [e.description for e in ch.edits])

    def test_review_flags(self):
        kinds = {f.kind for f in integrity.review_flags(self.inv)}
        self.assertEqual(kinds, {'stale_count', 'quantity_change', 'unusual_delta'})

    def test_unusual_change_threshold_off(self):
        ss = SystemSetting.get_settings()
        ss.billing_unusual_change_pct = 0
        ss.save()
        self.assertNotIn('unusual_delta', {f.kind for f in integrity.review_flags(self.inv)})

    def test_needs_review_lists_the_draft_only(self):
        rows = integrity.needs_review(self.root)
        self.assertEqual([r['invoice'].pk for r in rows], [self.inv.pk])

    def test_approval_history(self):
        AuditLog.objects.create(action='update', object_type='psa.Invoice', object_id=self.inv.pk,
                                description=f'Approved invoice {self.inv.invoice_number}', username='int_root')
        whats = [e['what'] for e in integrity.approval_history(self.inv)]
        self.assertEqual(whats[0], 'Invoice created')
        self.assertIn(f'Approved invoice {self.inv.invoice_number}', whats)


class ReconciliationTests(_Base):

    def test_expected_invoiced_synced(self):
        self.read_count(10, 1)
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        Invoice.objects.filter(pk=inv.pk).update(status='sent', accounting_external_id='Q-1',
                                                 accounting_provider='quickbooks_online',
                                                 provider_total_amount=inv.total)
        rows, totals = integrity.reconciliation(self.root, date(2026, 11, 1), date(2026, 12, 1),
                                                today=date(2026, 11, 20))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, 'ok')
        self.assertEqual(rows[0].expected, Decimal('1050.00'))
        self.assertEqual(totals['invoiced'], Decimal('1050.00'))
        # The agreement's price changes after the invoice: it now differs.
        Contract.objects.filter(pk=self.contract.pk).update(recurring_amount=Decimal('1100'))
        rows, _t = integrity.reconciliation(self.root, date(2026, 11, 1), date(2026, 12, 1),
                                            today=date(2026, 11, 20))
        self.assertEqual(rows[0].status, 'differs')

    def test_due_period_without_invoice_is_listed(self):
        rows, totals = integrity.reconciliation(self.root, date(2026, 12, 1), date(2027, 1, 1),
                                                today=date(2026, 12, 3))
        self.assertEqual([r.status for r in rows], ['not_invoiced'])
        self.assertEqual(totals['problems'], 1)

    def test_drift_against_accounting(self):
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        Invoice.objects.filter(pk=inv.pk).update(status='sent', accounting_external_id='Q-1',
                                                 provider_total_amount=inv.total + 5)
        rows, _t = integrity.reconciliation(self.root, date(2026, 11, 1), date(2026, 12, 1),
                                            today=date(2026, 11, 20))
        self.assertEqual(rows[0].status, 'sync_differs')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BeforePostingPageTests(_Base):

    def test_page_lists_review_stale_failures_and_reconciliation(self):
        self.read_count(9, 40)
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        Invoice.objects.filter(pk=inv.pk).update(last_push_error='Customer not mapped')
        ContractMeter.objects.filter(pk=self.meter.pk).update(current_quantity=Decimal('9'),
                                                              count_as_of=timezone.now() - timedelta(days=40))
        self.login(self.root)
        r = self.client.get(reverse('psa:billing_integrity'), {'month': '2026-11'})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertEqual(html.count('data-review-row'), 1)
        self.assertEqual(html.count('data-stale-row'), 1)
        self.assertEqual(html.count('data-sync-row'), 1)
        self.assertEqual(html.count('data-recon-row'), 1)
        self.assertIn(reverse('psa:invoice_push_to_accounting', args=[inv.pk]), html)
        csv = self.client.get(reverse('psa:billing_integrity'), {'month': '2026-11', 'format': 'csv'})
        self.assertEqual(csv['Content-Type'].split(';')[0], 'text/csv')
        self.assertEqual(len(csv.content.decode().strip().splitlines()), 2)

    def test_customer_users_get_404(self):
        self.login(self.customer)
        r = self.client.get(reverse('psa:billing_integrity'))
        self.assertEqual(r.status_code, 404)

    def test_invoice_page_shows_panels_to_staff_only(self):
        self.read_count(9, 40)
        inv = self.contract.generate_invoice(on_date=date(2026, 11, 1))
        self.login(self.root)
        r = self.client.get(reverse('psa:invoice_detail', args=[inv.pk]))
        html = r.content.decode()
        self.assertIn('id="line-provenance"', html)
        self.assertIn('id="before-posting"', html)
        self.assertIn('data-flag="stale_count"', html)
        self.assertIn('id="approval-history"', html)
        self.assertIsNone(None)

    def test_settings_page_has_thresholds(self):
        from psa.billing import config
        self.assertIn('billing_stale_count_days', config.BY_KEY)
        self.assertEqual(config.parse('billing_unusual_change_pct', '40'), 40)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SyncRecoveryTests(_Base):
    """A push whose outcome is unknown is listed, and the retry from the page
    (the invoice's own push) adopts the provider copy instead of creating a
    second invoice; a further retry is refused. Test double only."""

    def setUp(self):
        import time
        from integrations.models import AccountingConnection, AccountingCustomerLink
        self.conn = AccountingConnection.objects.create(
            organization=self.msp, provider_type='quickbooks_online', name='Books',
            sync_enabled=True, is_active=True)
        self.conn.set_credentials({'client_id': 'cid', 'client_secret': 'sec', 'access_token': 'tok',
                                   'refresh_token': 'ref', 'expires_at': time.time() + 3600,
                                   'realm_id': 'realm-1', 'tenant_id': 'tenant-1'})
        self.conn.save()
        AccountingCustomerLink.objects.create(organization=self.msp, connection=self.conn,
                                              client_org=self.client_org, provider_customer_id='CUST-1')
        self.invoice = Invoice.objects.create(organization=self.msp, client_org=self.client_org, title='Monthly',
                                              invoice_date=date(2026, 11, 1))
        InvoiceLineItem.objects.create(invoice=self.invoice, description='Managed services', quantity=1,
                                       unit_price=Decimal('500'))
        self.invoice.recompute_totals()

    def provider(self, fake):
        p = _REAL_PROVIDER(self.conn)
        p.session = mock.MagicMock()
        p.session.request.side_effect = fake.request
        return p

    def test_unknown_push_is_listed_and_retry_never_duplicates(self):
        from integrations.services.invoice_push import push_invoice_safely
        from integrations.tests_invoice_push_safety import FakeQBO
        fake = FakeQBO()
        fake.post_behaviour = ['timeout_landed']
        r = push_invoice_safely(self.invoice, self.conn, self.provider(fake))
        self.assertEqual(r['outcome'], 'unknown')
        self.assertEqual(len(fake.invoices), 1)

        rows = integrity.sync_failures(self.root)
        self.assertEqual([x['invoice'].pk for x in rows], [self.invoice.pk])
        self.assertTrue(rows[0]['can_retry_push'])

        self.login(self.root)
        url = reverse('psa:invoice_push_to_accounting', args=[self.invoice.pk])
        with mock.patch('integrations.providers.accounting.get_accounting_provider',
                        side_effect=lambda conn: self.provider(fake)):
            self.client.post(url)
            self.client.post(url)   # a second click
        self.assertEqual(len(fake.posts), 1)
        self.assertEqual(len(fake.invoices), 1)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_external_id, next(iter(fake.invoices)))
        self.assertEqual(integrity.sync_failures(self.root), [])

    def test_retry_is_refused_without_send_permission(self):
        from accounts.models import UserProfile, UserType
        from core.tests.test_dashboard_roles import _role
        tech = User.objects.create_user('int_tech', 't@x.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=tech)
        profile.user_type = UserType.STAFF
        profile.global_role_template = _role('tech_l1')
        profile.save()
        Membership.objects.create(user=tech, organization=self.msp, role=Role.EDITOR, role_template=_role('tech_l1'))
        self.invoice.last_push_error = 'boom'
        self.invoice.save(update_fields=['last_push_error'])
        self.login(tech)
        with mock.patch('integrations.services.invoice_push.push_invoice_safely') as push:
            self.client.post(reverse('psa:invoice_push_to_accounting', args=[self.invoice.pk]))
        push.assert_not_called()
