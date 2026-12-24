"""92.2-92.4: usage counted independently of the invoice (psa.billing.usage).

Acceptance cases from the 2026-12-24 program: 103 eligible devices with 100
invoiced shows three unbilled; 97 with 100 invoiced shows over-billing; one
endpoint seen by RMM, MDM and backup counts once; stale data never changes a
bill; replaying a period never adds a charge; approvals keep an audit trail;
the reconciliation report uses the independent count, never the invoice's
own usage. All inventory is synthetic; no provider is called.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleTemplate
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.billing import integrity, usage
from psa.models import (
    Charge,
    Contract,
    ContractMeter,
    UsageAdjustmentRequest,
    UsageSnapshot,
)
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed

PERIOD = date(2026, 12, 1)


class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        ss = SystemSetting.get_settings()
        ss.psa_enabled = True
        ss.billing_stale_count_days = 7
        ss.save()
        cls.msp = Organization.objects.create(name='Usage MSP')
        cls.cust = Organization.objects.create(name='Usage Customer')
        cls.other = Organization.objects.create(name='Usage Other')
        cls.contract = Contract.objects.create(
            organization=cls.msp, client_org=cls.cust, name='Managed endpoints', contract_type='managed_services',
            status='active', start_date=date(2026, 1, 1), billing_frequency='monthly',
            recurring_amount=Decimal(500), next_billing_date=PERIOD)
        cls.meter = ContractMeter.objects.create(contract=cls.contract, name='Endpoints', unit='device',
                                                 unit_price=Decimal(10), count_basis='endpoints')

    def setUp(self):
        from integrations.models import RMMConnection
        self.rmm = RMMConnection.objects.create(organization=self.cust, name='RMM', provider_type='ninjaone',
                                                base_url='https://rmm.example.invalid', is_active=True,
                                                last_sync_at=timezone.now(), last_sync_status='success')

    def rmm_devices(self, n, *, start=0, conn=None, org=None, **extra):
        from integrations.models import RMMDevice
        for i in range(start, start + n):
            RMMDevice.objects.create(organization=org or self.cust, connection=conn or self.rmm,
                                     external_id=f'd{i}', device_name=f'PC-{i}', hostname=f'pc-{i}',
                                     serial_number=f'SN{i:05d}', device_type='workstation',
                                     last_seen=timezone.now(), **extra)

    def bill(self, qty):
        """Invoice the period with `qty` devices on the meter."""
        self.meter.refresh_from_db()
        self.meter.record_count(qty, source='manual')
        return self.contract.generate_invoice(on_date=PERIOD)

    def tech(self, **flags):
        role = RoleTemplate.objects.create(name=f'u{RoleTemplate.objects.count()}', docs_create=True, **flags)
        u = User.objects.create_user(f'usage_t{User.objects.count()}', 'u@x.test', 'pw')
        _make_msp_tech(u)
        u.profile.global_role_template = role
        u.profile.save()
        return u


class AcceptanceTests(_Base):

    def test_103_eligible_with_100_invoiced_shows_three_unbilled(self):
        self.rmm_devices(103)
        inv = self.bill(100)
        snap, req = usage.count_meter(self.meter)
        self.assertEqual(snap.observed_quantity, 103)
        self.assertTrue(snap.reliable)
        self.assertEqual(req.direction, UsageAdjustmentRequest.UNDER)
        self.assertEqual(req.mode, UsageAdjustmentRequest.MODE_INVOICED)
        self.assertEqual(req.invoice, inv)
        self.assertEqual(req.delta_quantity, 3)
        self.assertEqual(req.amount, Decimal('30.00'))

    def test_97_eligible_with_100_invoiced_shows_overbilling(self):
        self.rmm_devices(97)
        self.bill(100)
        _snap, req = usage.count_meter(self.meter)
        self.assertEqual(req.direction, UsageAdjustmentRequest.OVER)
        self.assertEqual(req.delta_quantity, -3)
        self.assertEqual(req.amount, Decimal('-30.00'))

    def test_one_endpoint_in_three_systems_counts_once(self):
        from backup_monitoring.models import BackupConnection, ProtectedSystem
        from integrations.models import RMMDevice
        from mdm.models import MdmConnection, MdmDevice
        laptop = Asset.objects.create(organization=self.cust, name='LT-1', asset_type='laptop')
        RMMDevice.objects.create(organization=self.cust, connection=self.rmm, external_id='r1', device_name='LT-1',
                                 hostname='lt-1.corp.example', serial_number='ABC123', linked_asset=laptop,
                                 last_seen=timezone.now())
        mdm = MdmConnection.objects.create(organization=self.cust, provider='intune', name='Intune',
                                           last_sync_at=timezone.now(), last_sync_status='ok')
        MdmDevice.objects.create(connection=mdm, organization=self.cust, provider_id='m1', name='LT-1',
                                 serial_number='abc 123')
        bk = BackupConnection.objects.create(organization=self.cust, provider='restic', name='Backup',
                                             last_poll_at=timezone.now())
        ProtectedSystem.objects.create(connection=bk, customer=self.cust, name='LT-1', external_id='b1',
                                       hostname='LT-1')
        obs = usage.observe(self.meter)
        self.assertEqual(obs.quantity, 1)
        self.assertEqual(obs.duplicates_merged, 2)
        self.assertEqual(obs.identities, [f'asset:{laptop.pk}'])
        self.assertEqual(obs.status, 'ok')

    def test_same_host_name_with_different_serials_is_two_devices(self):
        from backup_monitoring.models import BackupConnection, ProtectedSystem
        self.rmm_devices(1)                       # PC-0, SN00000
        bk = BackupConnection.objects.create(organization=self.cust, provider='restic', name='Backup',
                                             last_poll_at=timezone.now())
        ProtectedSystem.objects.create(connection=bk, customer=self.cust, name='pc-0', external_id='b1',
                                       hostname='pc-0', serial_number='OTHER999')
        self.assertEqual(usage.observe(self.meter).quantity, 2)

    def test_stale_data_never_proposes_a_change(self):
        self.rmm_devices(103)
        self.bill(100)
        self.rmm.last_sync_at = timezone.now() - timedelta(days=30)
        self.rmm.save()
        snap, req = usage.count_meter(self.meter)
        self.assertEqual(snap.status, UsageSnapshot.STATUS_STALE)
        self.assertIsNone(req)
        self.assertFalse(UsageAdjustmentRequest.objects.exists())
        self.assertFalse(Charge.objects.exists())

    def test_no_source_is_unavailable_not_zero(self):
        self.rmm.delete()
        snap, req = usage.count_meter(self.meter)
        self.assertEqual(snap.status, UsageSnapshot.STATUS_UNAVAILABLE)
        self.assertIsNone(snap.observed_quantity)
        self.assertIsNone(req)

    def test_replaying_the_period_never_duplicates_charges(self):
        self.rmm_devices(103)
        self.bill(100)
        approver = self.tech(billing_view_invoices=True, billing_manage_charges=True)
        _s, req = usage.count_meter(self.meter)
        usage.approve(req.pk, approver)
        self.assertEqual(Charge.objects.count(), 1)
        for _ in range(3):                         # the scheduled count runs again
            _snap, again = usage.count_meter(self.meter)
            self.assertIsNone(again)
        self.assertEqual(Charge.objects.count(), 1)
        self.assertEqual(UsageSnapshot.objects.filter(meter=self.meter).count(), 1)  # same result, no new row
        with self.assertRaises(usage.UsageError):  # a second click on the same request
            usage.approve(req.pk, approver)
        self.assertEqual(Charge.objects.count(), 1)

    def test_invoice_generation_is_not_repeated_for_the_period(self):
        inv = self.bill(100)
        self.assertEqual(self.contract.generate_invoice(on_date=PERIOD), inv)

    def test_approved_adjustment_keeps_a_complete_audit_trail(self):
        self.rmm_devices(103)
        self.bill(100)
        approver = self.tech(billing_view_invoices=True, billing_manage_charges=True)
        _s, req = usage.count_meter(self.meter)
        req = usage.approve(req.pk, approver, note='Three new laptops')
        charge = req.charge
        self.assertFalse(charge.is_credit)
        self.assertEqual(charge.amount, Decimal('30.00'))
        self.assertIn(f'adjustment request {req.pk}', charge.adjustment_reason)
        self.assertFalse(charge.invoiced)                 # still goes through Ready for Billing
        self.assertEqual((req.decided_by, req.decision_note), (approver, 'Three new laptops'))
        log = list(AuditLog.objects.filter(object_type='psa.UsageAdjustmentRequest', object_id=req.pk)
                   .order_by('timestamp', 'pk').values_list('description', flat=True))
        self.assertEqual(len(log), 2)
        self.assertIn('differs from billing', log[0])
        self.assertIn('approved', log[1])

    def test_overbilling_approval_raises_a_credit(self):
        self.rmm_devices(97)
        self.bill(100)
        _s, req = usage.count_meter(self.meter)
        req = usage.approve(req.pk, self.tech(billing_view_invoices=True, billing_manage_charges=True))
        self.assertTrue(req.charge.is_credit)
        self.assertEqual(req.charge.amount, Decimal('30.00'))


class BeforeInvoicingTests(_Base):

    def test_approval_before_invoicing_corrects_the_count(self):
        self.rmm_devices(12)
        self.meter.record_count(10, source='manual')
        _s, req = usage.count_meter(self.meter)
        self.assertEqual(req.mode, UsageAdjustmentRequest.MODE_UPCOMING)
        usage.approve(req.pk, self.tech(billing_view_invoices=True, billing_manage_charges=True))
        self.meter.refresh_from_db()
        self.assertEqual(self.meter.current_quantity, 12)
        self.assertEqual(self.meter.count_source, 'inventory')
        inv = self.contract.generate_invoice(on_date=PERIOD)
        self.assertEqual(inv.line_items.get(source_id=f'meter:{self.meter.pk}').quantity, 12)
        self.assertFalse(Charge.objects.exists())

    def test_approval_after_the_period_was_invoiced_is_refused(self):
        self.rmm_devices(12)
        self.meter.record_count(10, source='manual')
        _s, req = usage.count_meter(self.meter)
        self.contract.generate_invoice(on_date=PERIOD)    # invoiced before anyone approved
        with self.assertRaises(usage.UsageError):
            usage.approve(req.pk, self.tech(billing_view_invoices=True, billing_manage_charges=True))
        self.assertFalse(Charge.objects.exists())

    def test_nothing_changes_without_an_approval(self):
        self.rmm_devices(12)
        self.meter.record_count(10, source='manual')
        usage.run_all()
        self.meter.refresh_from_db()
        self.assertEqual(self.meter.current_quantity, 10)
        self.assertEqual(UsageAdjustmentRequest.objects.filter(state='open').count(), 1)

    def test_recount_with_a_new_result_replaces_the_open_request(self):
        self.rmm_devices(12)
        self.meter.record_count(10, source='manual')
        _s, first = usage.count_meter(self.meter)
        self.rmm_devices(2, start=50)
        _s, second = usage.count_meter(self.meter)
        first.refresh_from_db()
        self.assertEqual(first.state, UsageAdjustmentRequest.STATE_SUPERSEDED)
        self.assertEqual(second.delta_quantity, 4)
        self.assertEqual(UsageAdjustmentRequest.objects.filter(state='open').count(), 1)


class TermsTests(_Base):

    def test_included_units_and_minimum_commitment(self):
        self.meter.included_quantity = Decimal(5)
        self.meter.minimum_quantity = Decimal(20)
        self.meter.save()
        self.assertEqual(self.meter.billable_quantity(3), 15)      # minimum 20, 5 included
        self.assertEqual(self.meter.billable_quantity(30), 25)
        self.meter.record_count(30, source='manual')
        line = next(ln for ln in self.contract.recurring_period_lines(PERIOD) if ln['source_id'].startswith('meter:'))
        self.assertEqual(line['quantity'], 25)

    def test_defaults_bill_the_count_unchanged(self):
        self.assertEqual(self.meter.billable_quantity(Decimal(7)), 7)

    def test_exclusions_and_device_types(self):
        from integrations.models import RMMDevice
        self.rmm_devices(4)
        RMMDevice.objects.filter(external_id='d3').update(device_type='server')
        self.meter.count_filter = {'exclude': ['serial:sn00000'], 'device_types': ['workstation']}
        obs = usage.observe(self.meter)
        self.assertEqual(obs.quantity, 2)
        self.assertEqual(obs.excluded, 1)

    def test_devices_not_seen_are_not_counted(self):
        from integrations.models import RMMDevice
        self.rmm_devices(3)
        RMMDevice.objects.filter(external_id='d0').update(last_seen=timezone.now() - timedelta(days=90))
        obs = usage.observe(self.meter)
        self.assertEqual(obs.quantity, 2)
        self.assertIn('not seen for 30 days', obs.sources[0].note)

    def test_other_customers_devices_are_never_counted(self):
        from integrations.models import RMMConnection
        conn = RMMConnection.objects.create(organization=self.other, name='Other', provider_type='ninjaone',
                                            base_url='https://o.example.invalid', is_active=True,
                                            last_sync_at=timezone.now())
        self.rmm_devices(5, conn=conn, org=self.other)
        self.rmm_devices(2, start=10)
        self.assertEqual(usage.observe(self.meter).quantity, 2)

    def test_hand_entered_meter_is_not_checked(self):
        self.meter.count_basis = 'manual'
        with self.assertRaises(usage.UsageError):
            usage.observe(self.meter)


class LicenceTests(_Base):

    def setUp(self):
        super().setUp()
        from licensing.models import SoftwareProduct
        self.product = SoftwareProduct.objects.create(vendor='Microsoft', name='Business Premium')
        self.meter.count_basis = 'license_purchased'
        self.meter.save()

    def sub(self, source, qty, consumed=None, sid=''):
        from licensing.models import LicenseSubscription
        return LicenseSubscription.objects.create(
            organization=self.cust, product=self.product, source=source, vendor_subscription_id=sid or source,
            quantity_purchased=qty, vendor_consumed=consumed, last_synced_at=timezone.now())

    def test_same_subscription_from_two_sources_counts_once(self):
        self.sub('m365', 25)
        self.sub('pax8', 25)
        obs = usage.observe(self.meter)
        self.assertEqual((obs.quantity, obs.duplicates_merged, obs.status), (25, 1, 'ok'))

    def test_sources_that_disagree_are_a_conflict(self):
        self.sub('m365', 25)
        self.sub('pax8', 30)
        snap, req = usage.count_meter(self.meter)
        self.assertEqual(snap.status, UsageSnapshot.STATUS_CONFLICT)
        self.assertIsNone(req)

    def test_seats_in_use(self):
        self.meter.count_basis = 'license_consumed'
        self.sub('m365', 25, consumed=21)
        self.assertEqual(usage.observe(self.meter).quantity, 21)

    def test_hand_entered_subscriptions_are_not_independent(self):
        self.sub('manual', 40)
        obs = usage.observe(self.meter)
        self.assertEqual(obs.status, 'unavailable')


class ReconciliationTests(_Base):

    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser('usage_root', 'r@x.test', 'pw')

    def row(self):
        rows, totals = integrity.reconciliation(self.root, date(2026, 12, 1), date(2027, 1, 1), today=PERIOD)
        return rows[0], totals

    def test_expected_usage_comes_from_the_independent_count(self):
        self.rmm_devices(103)
        self.bill(100)
        usage.count_meter(self.meter)
        r, totals = self.row()
        self.assertTrue(r.usage_verified)
        self.assertEqual(r.usage_expected, Decimal('1030.00'))
        self.assertEqual(r.usage_invoiced, Decimal('1000.00'))
        self.assertEqual(r.status, 'underbilled')
        self.assertEqual(totals['underbilled'], Decimal('30.00'))

    def test_overbilled_period(self):
        self.rmm_devices(97)
        self.bill(100)
        usage.count_meter(self.meter)
        r, totals = self.row()
        self.assertEqual(r.status, 'overbilled')
        self.assertEqual(totals['overbilled'], Decimal('30.00'))

    def test_usage_without_an_independent_count_is_marked_not_checked(self):
        self.bill(100)
        r, totals = self.row()
        self.assertFalse(r.usage_verified)
        self.assertEqual(r.status, 'ok')               # draft, fixed lines agree
        self.assertEqual(totals['unverified'], 1)
        self.assertIn('No current independent count', r.usage_note)

    def test_a_stale_count_is_not_used(self):
        self.rmm_devices(103)
        self.bill(100)
        self.rmm.last_sync_at = timezone.now() - timedelta(days=30)
        self.rmm.save()
        usage.count_meter(self.meter)
        r, _t = self.row()
        self.assertFalse(r.usage_verified)
        self.assertNotIn(r.status, ('underbilled', 'overbilled'))

    def test_agreeing_count_is_ok(self):
        self.rmm_devices(100)
        self.bill(100)
        usage.count_meter(self.meter)
        r, _t = self.row()
        self.assertEqual((r.status, r.usage_verified), ('ok', True))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(_Base):

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_viewer_sees_requests_but_cannot_decide(self):
        self.rmm_devices(103)
        self.bill(100)
        _s, req = usage.count_meter(self.meter)
        viewer = self.tech(billing_view_invoices=True)
        self.login(viewer)
        resp = self.client.get(reverse('psa:billing_usage'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-request-row', count=1)
        self.assertContains(resp, 'Needs billing_manage_charges')
        resp = self.client.post(reverse('psa:billing_usage_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 404)
        req.refresh_from_db()
        self.assertEqual(req.state, 'open')

    def test_manager_approves_from_the_page(self):
        self.rmm_devices(103)
        self.bill(100)
        _s, req = usage.count_meter(self.meter)
        self.login(self.tech(billing_view_invoices=True, billing_manage_charges=True))
        resp = self.client.post(reverse('psa:billing_usage_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.state, 'approved')

    def test_other_customers_requests_are_hidden(self):
        self.rmm_devices(103)
        self.bill(100)
        _s, req = usage.count_meter(self.meter)
        scoped = self.tech(billing_view_invoices=True, billing_manage_charges=True)
        scoped.profile.client_scope = 'selected'
        scoped.profile.save()
        scoped.profile.scope_organizations.set([self.other])
        self.login(scoped)
        resp = self.client.get(reverse('psa:billing_usage'))
        self.assertNotContains(resp, 'data-request-row')
        self.assertEqual(self.client.get(reverse('psa:billing_usage_snapshot', args=[req.snapshot_id])).status_code,
                         404)
        self.assertEqual(self.client.post(reverse('psa:billing_usage_decide', args=[req.pk]),
                                          {'decision': 'approve'}).status_code, 404)
        self.assertEqual(self.client.post(reverse('psa:billing_usage_count', args=[self.meter.pk])).status_code, 404)

    def test_customer_users_get_nothing(self):
        from accounts.models import Membership, Role
        cust_user = User.objects.create_user('usage_cust', 'c@x.test', 'pw')
        Membership.objects.create(user=cust_user, organization=self.cust, role=Role.OWNER)
        self.login(cust_user)
        self.assertEqual(self.client.get(reverse('psa:billing_usage')).status_code, 404)

    def test_count_now_and_snapshot_page(self):
        self.rmm_devices(3)
        self.login(self.tech(billing_view_invoices=True, billing_manage_charges=True))
        resp = self.client.post(reverse('psa:billing_usage_count', args=[self.meter.pk]))
        self.assertEqual(resp.status_code, 302)
        snap = UsageSnapshot.objects.get(meter=self.meter)
        resp = self.client.get(reverse('psa:billing_usage_snapshot', args=[snap.pk]))
        self.assertContains(resp, 'serial:sn00002')
        self.assertContains(resp, 'data-source="rmm"')

    def test_meter_form_adds_and_audits(self):
        root = User.objects.create_superuser('usage_root2', 'r2@x.test', 'pw')
        self.login(root)
        s = self.client.session
        s['global_view_mode'] = True
        s.save()
        url = reverse('psa:contract_meter_create', args=[self.contract.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        resp = self.client.post(url, {'name': 'Seats', 'unit': 'seat', 'unit_price': '12.50',
                                      'count_basis': 'license_consumed', 'included_quantity': '5',
                                      'minimum_quantity': '0', 'exclude': 'serial:ABC\n', 'is_active': 'on'})
        self.assertEqual(resp.status_code, 302)
        m = ContractMeter.objects.get(name='Seats')
        self.assertEqual((m.unit_price, m.included_quantity, m.count_filter), (Decimal('12.50'), 5,
                                                                              {'exclude': ['serial:abc']}))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.ContractMeter', object_id=m.pk).exists())
        resp = self.client.post(url, {'name': 'Bad', 'unit': 'seat', 'unit_price': 'lots', 'count_basis': 'manual'})
        self.assertContains(resp, 'is not a number')

    def test_meter_form_needs_the_contract_permission(self):
        self.login(self.tech(billing_view_invoices=True))
        resp = self.client.get(reverse('psa:contract_meter_create', args=[self.contract.pk]))
        self.assertIn(resp.status_code, (403, 404))


class LeakageTests(_Base):

    def test_counted_usage_not_billed_is_revenue_leakage(self):
        from reports.queries import revenue_leakage
        self.rmm_devices(103)
        self.bill(100)
        usage.count_meter(self.meter)
        data = revenue_leakage(PERIOD, PERIOD)
        self.assertEqual(len(data['unbilled_usage']), 1)
        self.assertEqual(data['totals']['usage'], 30.0)
        self.assertGreaterEqual(data['totals']['grand_total'], 30.0)
        self.assertEqual(revenue_leakage(PERIOD, PERIOD, organization=self.other)['totals']['usage'], 0)

    def test_overbilling_is_not_leakage(self):
        from reports.queries import revenue_leakage
        self.rmm_devices(97)
        self.bill(100)
        usage.count_meter(self.meter)
        self.assertEqual(revenue_leakage(PERIOD, PERIOD)['unbilled_usage'], [])
