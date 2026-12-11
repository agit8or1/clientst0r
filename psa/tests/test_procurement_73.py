"""73.2 distributor ordering and 73.4 receiving to inventory and assets."""
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed


def _role(name, **flags):
    return RoleTemplate.objects.create(name=name, is_system_template=False, **flags)


FULL = dict(procurement_view=True, procurement_create_pr=True, procurement_approve_pr=True,
            procurement_create_po=True, procurement_send_po=True)


class _Base(TestCase):
    def setUp(self):
        from psa.models import PurchaseOrder, PurchaseOrderLineItem
        _setup_seed()
        s = SystemSetting.get_settings(); s.psa_enabled = True; s.save()
        self.org = Organization.objects.create(name='MspCo', slug='msp-co')
        self.client_org = Organization.objects.create(name='ClientCo', slug='client-co')
        self.other = Organization.objects.create(name='OtherCo', slug='other-co')
        self.user = self._user('buyer', FULL)
        self.po = PurchaseOrder.objects.create(organization=self.org, client_org=self.client_org,
                                               vendor_name='Distri', title='Laptops', status='sent')
        self.l1 = PurchaseOrderLineItem.objects.create(po=self.po, description='Laptop', sku='LAP-1',
                                                       quantity=Decimal('2'), unit_price=Decimal('900'))
        self.l2 = PurchaseOrderLineItem.objects.create(po=self.po, description='Cable', sku='CAB-1',
                                                       quantity=Decimal('10'), unit_price=Decimal('3'))

    def _user(self, name, flags, org=None):
        u = _make_msp_tech(User.objects.create_user(username=name, password='pw', email=f'{name}@x.com'), explicit_role=False)
        Membership.objects.create(user=u, organization=org or self.org, role=Role.ADMIN,
                                  role_template=_role(f'r-{name}', **flags), is_active=True)
        return u

    def _client(self, user=None, current=None):
        # Staff land in the first active client unless one is chosen: work
        # in the order's own organization unless a test says otherwise.
        c = Client()
        c.force_login(user or self.user)
        current = current or self.org
        if current is not None:
            session = c.session
            session['current_organization_id'] = current.id
            session.save()
        return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReceivingToInventoryTests(_Base):
    url = '/psa/purchase-orders/{}/receive/'

    def _post(self, data, user=None):
        return self._client(user).post(self.url.format(self.po.pk), data)

    def test_stock_line_writes_a_stock_movement(self):
        from inventory.models import InventoryItem, InventoryTransaction
        from psa.models import POReceiptLine
        item = InventoryItem.objects.create(organization=self.org, name='Cable', sku='cab-1', quantity=4)
        r = self._post({f'qty_line_{self.l2.pk}': '6'})
        self.assertEqual(r.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 10)
        tx = InventoryTransaction.objects.get(item=item)
        self.assertEqual((tx.transaction_type, tx.quantity_change, tx.quantity_after), ('stock_in', 6, 10))
        self.assertIn(self.po.po_number, tx.reference)
        rl = POReceiptLine.objects.get(po_line=self.l2)
        self.assertEqual((rl.destination, rl.stock_transaction_id), ('stock', tx.pk))

    def test_unknown_sku_creates_the_inventory_item(self):
        from inventory.models import InventoryItem
        self._post({f'qty_line_{self.l2.pk}': '3'})
        item = InventoryItem.objects.get(organization=self.org, sku='CAB-1')
        self.assertEqual((item.quantity, item.unit_cost, item.name), (3, Decimal('3.00'), 'Cable'))

    def test_serials_create_complete_asset_records_for_the_customer(self):
        from assets.models import Asset
        from psa.models import POReceiptLine
        existing = Asset.objects.create(organization=self.client_org, name='Old', serial_number='SN2')
        r = self._post({f'qty_line_{self.l1.pk}': '2', f'serials_line_{self.l1.pk}': 'SN1\nSN2'})
        self.assertEqual(r.status_code, 302)
        new = Asset.objects.get(serial_number='SN1')
        self.assertEqual(new.organization, self.client_org)
        self.assertEqual((new.purchase_cost, new.purchased_from, new.purchase_reference),
                         (Decimal('900.00'), 'Distri', self.po.po_number))
        self.assertIsNotNone(new.purchase_date)
        existing.refresh_from_db()   # not duplicated; blank purchase fields completed
        self.assertEqual(Asset.objects.filter(serial_number='SN2').count(), 1)
        self.assertEqual(existing.purchase_reference, self.po.po_number)
        rl = POReceiptLine.objects.get(po_line=self.l1)
        self.assertEqual((rl.destination, set(rl.assets.values_list('serial_number', flat=True))),
                         ('asset', {'SN1', 'SN2'}))

    def test_bad_input_is_reported_and_nothing_is_written(self):
        from psa.models import POReceipt
        for data in ({f'qty_line_{self.l1.pk}': 'abc'},
                     {f'qty_line_{self.l1.pk}': '1', f'serials_line_{self.l1.pk}': 'A,B'},
                     {f'qty_line_{self.l2.pk}': '1.5'},
                     {f'qty_line_{self.l1.pk}': '1', f'dest_line_{self.l1.pk}': 'asset'},
                     {f'qty_line_{self.l1.pk}': '1', f'dest_line_{self.l1.pk}': 'bogus'}):
            r = self._post(data)
            self.assertRedirects(r, self.url.format(self.po.pk), fetch_redirect_response=False)
        self.assertFalse(POReceipt.objects.exists())
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.received_quantity, 0)

    def test_failure_while_writing_rolls_back_and_is_shown(self):
        from psa.models import POReceipt
        with mock.patch('assets.models.Asset.objects.create', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self._post({f'qty_line_{self.l1.pk}': '1', f'serials_line_{self.l1.pk}': 'SNX'})
        self.assertFalse(POReceipt.objects.exists())   # never half-recorded

    def test_receipt_only_and_drop_ship_default(self):
        from inventory.models import InventoryTransaction
        self.po.is_drop_ship = True
        self.po.save()
        self._post({f'qty_line_{self.l2.pk}': '10'})
        self.assertFalse(InventoryTransaction.objects.exists())
        self.l2.refresh_from_db()
        self.assertEqual(self.l2.received_quantity, 10)

    def test_audited(self):
        self._post({f'qty_line_{self.l2.pk}': '2'})
        self.assertTrue(AuditLog.objects.filter(description__contains='into stock').exists())


class FakeDistributor:
    def __init__(self, order=None, status=None):
        self.order = order or {'order_id': 'D-100', 'status': 'Accepted', 'total': 0, 'items': []}
        self.status = status or {'order_id': 'D-100', 'status': 'Shipped', 'items': [], 'tracking': ['1Z9']}
        self.placed = []

    def place_order(self, **kw):
        self.placed.append(kw)
        return self.order

    def get_order_status(self, order_id, customer_id=None):
        return self.status


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DistributorOrderingTests(_Base):
    def setUp(self):
        super().setUp()
        from integrations.models import DistributorConnection
        self.conn = DistributorConnection.objects.create(name='TDS', provider_type='synnex', is_active=True,
                                                         sync_enabled=True)
        self.url = f'/psa/purchase-orders/{self.po.pk}/distributor/submit/'

    def _submit(self, fake, user=None, current=None, **extra):
        with mock.patch('integrations.providers.distributors.get_distributor_provider', return_value=fake):
            return self._client(user, current).post(self.url, {'connection': self.conn.pk, 'confirm': 'yes', **extra})

    def test_submit_places_order_records_it_and_audits(self):
        from psa.models import DistributorOrder
        fake = FakeDistributor()
        r = self._submit(fake)
        self.assertEqual(r.status_code, 302)
        o = DistributorOrder.objects.get()
        self.assertEqual((o.state, o.external_order_id, o.distributor_status), ('submitted', 'D-100', 'Accepted'))
        self.assertEqual(fake.placed[0]['items'], [{'sku': 'LAP-1', 'qty': 2}, {'sku': 'CAB-1', 'qty': 10}])
        self.assertEqual(fake.placed[0]['purchase_order'], self.po.po_number)
        self.assertTrue(AuditLog.objects.filter(description__contains='Submitted').exists())
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.distributor_provider, 'synnex')

    def test_second_live_submission_refused(self):
        from psa.models import DistributorOrder
        fake = FakeDistributor()
        self._submit(fake)
        self._submit(fake)
        self.assertEqual(len(fake.placed), 1)
        self.assertEqual(DistributorOrder.objects.count(), 1)

    def test_distributor_error_is_recorded_as_failed(self):
        from psa.models import DistributorOrder
        self._submit(FakeDistributor(order={'error': 'HTTP 400: bad sku'}))
        o = DistributorOrder.objects.get()
        self.assertEqual((o.state, o.error), ('failed', 'HTTP 400: bad sku'))
        # A failed attempt does not block a retry.
        self._submit(FakeDistributor())
        self.assertEqual(DistributorOrder.objects.filter(state='submitted').count(), 1)

    def test_line_without_sku_refuses_before_any_call(self):
        self.l2.sku = ''
        self.l2.save()
        fake = FakeDistributor()
        self._submit(fake)
        self.assertEqual(fake.placed, [])

    def test_disabled_connection_and_missing_confirmation_refused(self):
        fake = FakeDistributor()
        self._submit(fake, confirm='')
        self.conn.sync_enabled = False
        self.conn.save()
        self._submit(fake)
        self.assertEqual(fake.placed, [])

    def test_refresh_updates_status_and_tracking(self):
        from psa.models import DistributorOrder
        fake = FakeDistributor()
        self._submit(fake)
        o = DistributorOrder.objects.get()
        with mock.patch('integrations.providers.distributors.get_distributor_provider', return_value=fake):
            r = self._client().post(f'/psa/purchase-orders/{self.po.pk}/distributor/{o.pk}/refresh/')
        self.assertEqual(r.status_code, 302)
        o.refresh_from_db()
        self.assertEqual((o.distributor_status, o.tracking_numbers, o.state), ('Shipped', ['1Z9'], 'closed'))

    def test_scheduled_refresh(self):
        from psa.distributor_orders import refresh_live_orders
        from psa.models import DistributorOrder
        fake = FakeDistributor(status={'status': 'In process', 'tracking': []})
        self._submit(fake)
        with mock.patch('integrations.providers.distributors.get_distributor_provider', return_value=fake):
            self.assertEqual(refresh_live_orders(), 1)
        o = DistributorOrder.objects.get()
        self.assertEqual((o.state, o.distributor_status), ('submitted', 'In process'))
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, 'acknowledged')

    def test_view_only_user_cannot_submit(self):
        viewer = self._user('viewer', dict(procurement_view=True))
        fake = FakeDistributor()
        r = self._submit(fake, user=viewer)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(fake.placed, [])

    def test_order_of_another_customer_context_is_404(self):
        fake = FakeDistributor()
        # The buyer works for the other customer too (117.1: a membership
        # covers its own customer only), so that context can be selected.
        Membership.objects.create(user=self.user, organization=self.other, role=Role.ADMIN,
                                  role_template=_role('r-buyer-other', **FULL), is_active=True)
        r = self._submit(fake, current=self.other)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(fake.placed, [])

    def test_customer_user_refused(self):
        cust = User.objects.create_user(username='cust', password='pw', email='c@x.com')
        Membership.objects.create(user=cust, organization=self.org, role=Role.ADMIN,
                                  role_template=_role('r-cust', **FULL), is_active=True)
        fake = FakeDistributor()
        r = self._submit(fake, user=cust)
        self.assertIn(r.status_code, (403, 404))
        self.assertEqual(fake.placed, [])

    def test_another_customers_distributor_account_cannot_be_used(self):
        self.conn.organization = self.other
        self.conn.save()
        fake = FakeDistributor()
        self._submit(fake)
        self.assertEqual(fake.placed, [])
        self.assertNotIn('TDS', self._client().get(f'/psa/purchase-orders/{self.po.pk}/').content.decode())

    def test_detail_page_shows_submit_form(self):
        body = self._client().get(f'/psa/purchase-orders/{self.po.pk}/').content.decode()
        self.assertIn('Submit to distributor', body)
        self.assertIn('TDS', body)

    def test_pax8_needs_mapped_customer(self):
        from licensing.models import ExternalCustomerMap
        self.conn.provider_type = 'pax8'
        self.conn.save()
        fake = FakeDistributor()
        self._submit(fake)
        self.assertEqual(fake.placed, [])
        ExternalCustomerMap.objects.create(source='pax8', external_id='comp-1', organization=self.client_org)
        self._submit(fake)
        self.assertEqual(fake.placed[0]['customer_id'], 'comp-1')


class ProviderOrderStatusTests(TestCase):
    """get_order_status on the three adapters (HTTP mocked)."""

    def _conn(self, provider):
        from integrations.models import DistributorConnection
        c = DistributorConnection.objects.create(name=provider, provider_type=provider)
        c.set_credentials({'client_id': 'a', 'client_secret': 'b'})
        c.save()
        return c

    def _resp(self, status, data):
        m = mock.Mock(status_code=status)
        m.json.return_value = data
        return m

    def test_synnex(self):
        from integrations.providers.distributors.synnex import TDSynnexProvider
        p = TDSynnexProvider(self._conn('synnex'))
        p._token, p._token_expires_at = 't', 1e12
        with mock.patch.object(p.session, 'get', return_value=self._resp(200, {
                'orderNumber': 'X1', 'orderStatus': 'Shipped', 'items': [{'trackingNumbers': ['T1']}]})) as g:
            out = p.get_order_status('X1')
        self.assertEqual((out['status'], out['tracking']), ('Shipped', ['T1']))
        self.assertTrue(g.call_args.kwargs['timeout'])
        with mock.patch.object(p.session, 'get', return_value=self._resp(500, {})):
            self.assertIn('error', p.get_order_status('X1'))

    def test_ingram_and_pax8(self):
        from integrations.providers.distributors.ingram_xvantage import IngramXvantageProvider
        from integrations.providers.distributors.pax8 import Pax8Provider
        ing = IngramXvantageProvider(self._conn('ingram_xvantage'))
        ing._token, ing._token_expires_at = 't', 1e12
        with mock.patch.object(ing.session, 'get', return_value=self._resp(200, {
                'ingramOrderNumber': 'I1', 'orderStatus': 'Processing', 'lines': []})):
            self.assertEqual(ing.get_order_status('I1')['status'], 'Processing')
        pax = Pax8Provider(self._conn('pax8'))
        pax._token, pax._token_expires_at = 't', 1e12
        with mock.patch.object(pax.session, 'get', return_value=self._resp(200, {
                'id': 'P1', 'lineItems': [{'provisioningStatus': 'Provisioned'}]})):
            self.assertEqual(pax.get_order_status('P1')['status'], 'Provisioned')
        self.assertIn('error', pax.get_order_status(''))
