import csv
import io
from datetime import timedelta
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, RoleTemplate
from assets.models import Contact
from core.models import Organization
from integrations.models import DistributorConnection, M365Connection

from .alerts import collect_alerts, renewal_window, send_alerts
from .models import (ExternalCustomerMap, LicenseAlertLog, LicenseAssignment, LicenseSubscription,
                     SoftwareProduct)
from .sync import sync_m365_connection, sync_pax8_connection

User = get_user_model()

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def make_sub(org, qty=10, consumed=None, **kw):
    product = SoftwareProduct.objects.get_or_create(vendor='Acme', name='Suite', vendor_sku=kw.pop('sku', ''))[0]
    return LicenseSubscription.objects.create(organization=org, product=product, quantity_purchased=qty,
                                              vendor_consumed=consumed, **kw)


def make_staff(username, org, **flags):
    """MSP staff member with a global role holding assets_view plus `flags`."""
    user = User.objects.create_user(username, f'{username}@example.com', 'pw')
    role = RoleTemplate.objects.create(name=f'role-{username}', assets_view=True, **flags)
    from accounts.models import UserType
    # The profile cached on `user` (post_save signal): force_login() re-saves
    # it, so editing a fresh copy would be undone.
    profile = user.profile
    profile.user_type = UserType.STAFF
    profile.global_role_template = role
    profile.save()
    return user


class CountsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Co', slug='acme-co')

    def test_assignment_rows_drive_counts(self):
        sub = make_sub(self.org, qty=5)
        for i in range(3):
            LicenseAssignment.objects.create(subscription=sub, assigned_to=f'u{i}')
        sub = LicenseSubscription.objects.get(pk=sub.pk)
        self.assertEqual((sub.assigned, sub.available, sub.over_allocated), (3, 2, 0))
        self.assertEqual(sub.utilization_pct, 60.0)

    def test_vendor_consumed_used_without_assignments(self):
        sub = make_sub(self.org, qty=5, consumed=4)
        self.assertEqual((sub.assigned, sub.available, sub.unused), (4, 1, 1))
        self.assertTrue(sub.has_usage_data)

    def test_over_allocated(self):
        sub = make_sub(self.org, qty=2, consumed=5)
        self.assertEqual((sub.available, sub.over_allocated), (0, 3))
        self.assertEqual(sub.utilization_pct, 250.0)

    def test_zero_purchased_and_no_usage_data(self):
        sub = make_sub(self.org, qty=0)
        self.assertIsNone(sub.utilization_pct)
        self.assertFalse(sub.has_usage_data)

    def test_cost_hidden_unless_allowed(self):
        sub = make_sub(self.org, unit_cost='4.50')
        self.assertIsNone(sub.cost_for(False))
        self.assertEqual(str(sub.cost_for(True)), '4.50')


class FakeGraph:
    """Stands in for M365Provider: two pages of users, two SKUs."""
    def __init__(self, skus, users, fail=False):
        self.skus, self.users, self.fail = skus, users, fail
        self.calls = []

    def _get_all(self, path, params=None):
        self.calls.append(path)
        if self.fail:
            raise RuntimeError('graph down')
        return self.skus

    def get_licensed_users(self):
        return [u for u in self.users if u.get('assignedLicenses')]


SKUS = [
    {'skuId': 'AAAA-1', 'skuPartNumber': 'SPE_E3', 'consumedUnits': 2,
     'prepaidUnits': {'enabled': 10}, 'capabilityStatus': 'Enabled'},
    {'skuId': 'BBBB-2', 'skuPartNumber': 'POWER_BI_PRO', 'consumedUnits': 1,
     'prepaidUnits': {'enabled': 1}, 'capabilityStatus': 'Warning'},
]
USERS = [
    {'id': 'u1', 'userPrincipalName': 'ann@acme.example', 'mail': 'ann@acme.example',
     'assignedLicenses': [{'skuId': 'aaaa-1'}]},
    {'id': 'u2', 'userPrincipalName': 'bob@acme.example', 'mail': 'bob@acme.example',
     'assignedLicenses': [{'skuId': 'AAAA-1'}, {'skuId': 'BBBB-2'}]},
    {'id': 'u3', 'userPrincipalName': 'none@acme.example', 'assignedLicenses': []},
]


class M365SyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Co', slug='acme-co')
        cls.conn = M365Connection.objects.create(organization=cls.org, name='acme', tenant_id='t1')

    def test_creates_subscriptions_and_assignments(self):
        Contact.objects.create(organization=self.org, first_name='Ann', last_name='A', email='ann@acme.example')
        r = sync_m365_connection(self.conn, provider=FakeGraph(SKUS, USERS))
        self.assertTrue(r.ok)
        self.assertEqual(r.created, 2)
        e3 = LicenseSubscription.objects.get(organization=self.org, vendor_subscription_id='AAAA-1')
        self.assertEqual((e3.source, e3.quantity_purchased, e3.vendor_consumed, e3.status),
                         ('m365', 10, 2, 'active'))
        self.assertEqual(e3.product.vendor_sku, 'SPE_E3')
        self.assertEqual(e3.assignments.count(), 2)
        self.assertEqual(e3.assignments.get(external_id='u1').contact.email, 'ann@acme.example')
        bi = LicenseSubscription.objects.get(vendor_subscription_id='BBBB-2')
        self.assertEqual(bi.status, 'suspended')

    def test_resync_is_idempotent_and_keeps_manual_fields(self):
        fake = FakeGraph(SKUS, USERS)
        sync_m365_connection(self.conn, provider=fake)
        sub = LicenseSubscription.objects.get(vendor_subscription_id='AAAA-1')
        sub.unit_cost, sub.renewal_date, sub.notes = '12.00', timezone.localdate(), 'mine'
        sub.save()
        r = sync_m365_connection(self.conn, provider=fake)
        self.assertEqual((r.created, r.updated, r.assignments_created), (0, 2, 0))
        self.assertEqual(LicenseSubscription.objects.count(), 2)
        self.assertEqual(LicenseAssignment.objects.count(), 3)
        self.assertEqual(SoftwareProduct.objects.count(), 2)
        sub.refresh_from_db()
        self.assertEqual((str(sub.unit_cost), sub.notes), ('12.0000', 'mine'))

    def test_changes_are_reconciled(self):
        sync_m365_connection(self.conn, provider=FakeGraph(SKUS, USERS))
        manual = LicenseAssignment.objects.create(
            subscription=LicenseSubscription.objects.get(vendor_subscription_id='AAAA-1'),
            assigned_to='shared kiosk')
        users = [USERS[0]]  # bob lost both licenses
        r = sync_m365_connection(self.conn, provider=FakeGraph(SKUS[:1], users))
        self.assertEqual(r.assignments_removed, 1)
        self.assertTrue(LicenseAssignment.objects.filter(pk=manual.pk).exists())  # manual rows stay
        gone = LicenseSubscription.objects.get(vendor_subscription_id='BBBB-2')
        self.assertEqual(gone.status, 'expired')

    def test_failure_is_recorded_not_raised(self):
        sync_m365_connection(self.conn, provider=FakeGraph(SKUS, USERS))
        r = sync_m365_connection(self.conn, provider=FakeGraph(SKUS, USERS, fail=True))
        self.assertFalse(r.ok)
        self.assertIn('graph down', LicenseSubscription.objects.first().sync_error)
        self.assertEqual(LicenseSubscription.objects.count(), 2)

    def test_platform_connection_skipped(self):
        platform = M365Connection.objects.create(organization=None, name='msp', tenant_id='t0')
        r = sync_m365_connection(platform, provider=FakeGraph(SKUS, USERS))
        self.assertTrue(r.skipped)
        self.assertEqual(LicenseSubscription.objects.count(), 0)

    def test_provider_pages_users(self):
        """M365Provider.get_licensed_users follows @odata.nextLink."""
        from integrations.providers.m365 import M365Provider
        p = M365Provider('t', 'c', 's')
        pages = [{'value': [USERS[0], USERS[2]], '@odata.nextLink': 'https://graph/next'},
                 {'value': [USERS[1]]}]
        with mock.patch.object(M365Provider, '_get', side_effect=pages) as g:
            got = p.get_licensed_users()
        self.assertEqual([u['id'] for u in got], ['u1', 'u2'])
        self.assertEqual(g.call_count, 2)


class FakePax8:
    def __init__(self, rows, companies=(), fail=False):
        self.rows, self.companies, self.fail = rows, list(companies), fail

    def list_subscriptions(self):
        if self.fail:
            raise RuntimeError('pax8 down')
        return self.rows

    def list_companies(self):
        return self.companies

    def get_product(self, pid):
        return {'name': 'Microsoft 365 Business Premium', 'vendorName': 'Microsoft'}


PAX_ROWS = [
    {'id': 's1', 'companyId': 'c-acme', 'productId': 'p1', 'quantity': 12, 'status': 'Active',
     'billingTerm': 'Annual', 'startDate': '2026-01-01', 'endDate': '2027-01-01', 'partnerCost': 20.5},
    {'id': 's2', 'companyId': 'c-other', 'productId': 'p1', 'quantity': 3, 'status': 'Active'},
]


class Pax8SyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Co', slug='acme-co')
        cls.conn = DistributorConnection.objects.create(organization=None, provider_type='pax8', name='p8')

    def test_mapped_company_imported_unmapped_reported(self):
        ExternalCustomerMap.objects.create(source='pax8', external_id='c-acme', organization=self.org)
        r = sync_pax8_connection(self.conn, provider=FakePax8(PAX_ROWS))
        self.assertEqual(r.created, 1)
        self.assertEqual(len(r.unmapped), 1)
        sub = LicenseSubscription.objects.get()
        self.assertEqual((sub.organization, sub.source, sub.quantity_purchased, sub.billing_frequency,
                          str(sub.renewal_date), str(sub.unit_cost)),
                         (self.org, 'pax8', 12, 'annual', '2027-01-01', '20.5000'))
        self.assertEqual(sub.product.vendor, 'Microsoft')

    def test_auto_map_by_exact_name(self):
        fake = FakePax8(PAX_ROWS, companies=[{'id': 'c-acme', 'name': 'acme co'}, {'id': 'c-other', 'name': 'X'}])
        sync_pax8_connection(self.conn, provider=fake)
        self.assertTrue(ExternalCustomerMap.objects.filter(external_id='c-acme', organization=self.org).exists())
        self.assertEqual(LicenseSubscription.objects.count(), 1)

    def test_idempotent(self):
        ExternalCustomerMap.objects.create(source='pax8', external_id='c-acme', organization=self.org)
        fake = FakePax8(PAX_ROWS)
        sync_pax8_connection(self.conn, provider=fake)
        sub = LicenseSubscription.objects.get()
        sub.unit_price = '30'
        sub.save()
        r = sync_pax8_connection(self.conn, provider=fake)
        self.assertEqual((r.created, r.updated), (0, 1))
        self.assertEqual((LicenseSubscription.objects.count(), SoftwareProduct.objects.count()), (1, 1))
        sub.refresh_from_db()
        self.assertEqual(str(sub.unit_price), '30.0000')

    def test_failure_recorded(self):
        r = sync_pax8_connection(self.conn, provider=FakePax8([], fail=True))
        self.assertFalse(r.ok)

    def test_adapter_pages_subscriptions(self):
        from integrations.providers.distributors.pax8 import Pax8Provider
        conn = DistributorConnection(provider_type='pax8', name='x')
        p = Pax8Provider(conn)
        p._token, p._token_expires_at = 'tok', 10 ** 12

        def resp(payload):
            m = mock.Mock(status_code=200)
            m.json.return_value = payload
            return m
        pages = [resp({'page': {'totalPages': 2}, 'content': [{'id': 'a'}]}),
                 resp({'page': {'totalPages': 2}, 'content': [{'id': 'b'}]})]
        with mock.patch.object(p.session, 'get', side_effect=pages) as g:
            rows = p.list_subscriptions()
        self.assertEqual([r['id'] for r in rows], ['a', 'b'])
        self.assertEqual([c.kwargs['params']['page'] for c in g.call_args_list], [0, 1])


class AlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Co', slug='acme-co')
        cls.today = timezone.localdate()
        cls.admin = make_staff('lic-admin', cls.org, manage_licensing=True)

    def test_windows(self):
        self.assertEqual([renewal_window(d) for d in (-1, 0, 30, 31, 60, 90, 91)],
                         [None, 30, 30, 60, 60, 90, None])

    def test_collect(self):
        make_sub(self.org, qty=10, consumed=4, renewal_date=self.today + timedelta(days=20))
        make_sub(self.org, qty=2, consumed=5, sku='x')
        make_sub(self.org, qty=5, sku='y')                       # no usage data: not "unused"
        make_sub(self.org, qty=5, consumed=1, status='cancelled', sku='z')
        kinds = sorted(a.kind for a in collect_alerts())
        self.assertEqual(kinds, ['over_allocated', 'renewal', 'unused'])

    def test_renewal_alert_sent_once_then_again_in_closer_window(self):
        sub = make_sub(self.org, qty=3, renewal_date=self.today + timedelta(days=80))
        r = send_alerts()
        self.assertEqual((r['alerts'], r['sent']), (1, 1))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('lic-admin@example.com', mail.outbox[0].to)
        self.assertNotIn('cost', mail.outbox[0].body.lower())
        self.assertEqual(send_alerts()['alerts'], 0)               # dedup
        self.assertEqual(len(mail.outbox), 1)
        sub.renewal_date = self.today + timedelta(days=25)         # now inside the 30-day window
        sub.save()
        self.assertEqual(send_alerts()['alerts'], 1)
        self.assertEqual(LicenseAlertLog.objects.filter(kind='renewal').count(), 2)

    def test_dry_run_records_nothing(self):
        make_sub(self.org, qty=3, renewal_date=self.today + timedelta(days=10))
        send_alerts(dry_run=True)
        self.assertEqual((len(mail.outbox), LicenseAlertLog.objects.count()), (0, 0))

    def test_no_recipient_no_log(self):
        other = Organization.objects.create(name='Other', slug='other')
        User.objects.create_user('nobody', 'nobody@example.com', 'pw')
        make_sub(other, qty=3, renewal_date=self.today + timedelta(days=10))
        # the admin's global role covers every customer, so remove it
        self.admin.profile.global_role_template = None
        self.admin.profile.save()
        send_alerts()
        self.assertEqual(LicenseAlertLog.objects.count(), 0)

    def test_command(self):
        make_sub(self.org, qty=3, renewal_date=self.today + timedelta(days=10))
        out = io.StringIO()
        call_command('licensing_alerts', stdout=out)
        self.assertIn('1 new condition', out.getvalue())


class TenantIsolationTests(TestCase):
    def test_manager_scoping(self):
        a = Organization.objects.create(name='A', slug='a')
        b = Organization.objects.create(name='B', slug='b')
        sa, sb = make_sub(a), make_sub(b, sku='b')
        self.assertEqual(list(LicenseSubscription.objects.for_organization(a, include_descendants=False)), [sa])
        self.assertNotIn(sb, LicenseSubscription.objects.for_organization(a))

    def test_same_vendor_id_in_two_customers_allowed_but_not_twice_in_one(self):
        from django.db import IntegrityError, transaction
        a = Organization.objects.create(name='A', slug='a')
        b = Organization.objects.create(name='B', slug='b')
        make_sub(a, source='m365', vendor_subscription_id='X')
        make_sub(b, source='m365', vendor_subscription_id='X')
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_sub(a, source='m365', vendor_subscription_id='X')
        make_sub(a, vendor_subscription_id='')                    # blank ids never clash
        make_sub(a, vendor_subscription_id='')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Co', slug='acme-co')
        cls.other = Organization.objects.create(name='Rival Inc', slug='rival')
        cls.sub = make_sub(cls.org, qty=10, consumed=3, unit_cost='7.25', unit_price='9.00',
                           renewal_date=timezone.localdate() + timedelta(days=15))
        cls.rival_sub = make_sub(cls.other, qty=4, unit_cost='1.11', sku='r')
        cls.viewer = make_staff('viewer', cls.org)
        cls.manager = make_staff('manager', cls.org, manage_licensing=True)
        cls.coster = make_staff('coster', cls.org, manage_licensing=True, pricing_view_internal_cost_rates=True)

    def login(self, user):
        self.client.force_login(user)

    def test_cost_hidden_without_permission(self):
        self.login(self.viewer)
        for url in (reverse('licensing:customer', args=[self.org.pk]),
                    reverse('licensing:subscription_detail', args=[self.sub.pk])):
            body = self.client.get(url).content.decode()
            self.assertIn('Suite', body)
            self.assertNotIn('7.25', body)
            self.assertNotIn('Unit cost', body)
        csv_body = self.client.get(reverse('licensing:export_csv')).content.decode()
        self.assertNotIn('7.25', csv_body)
        self.assertNotIn('Unit cost', csv_body)

    def test_cost_shown_with_permission(self):
        self.login(self.coster)
        body = self.client.get(reverse('licensing:customer', args=[self.org.pk])).content.decode()
        self.assertIn('7.25', body)
        rows = list(csv.reader(io.StringIO(self.client.get(reverse('licensing:export_csv')).content.decode())))
        self.assertIn('Unit cost', rows[0])
        self.assertIn('7.2500', rows[1] + rows[2])

    def test_cost_field_absent_from_form_and_not_overwritten(self):
        self.login(self.manager)
        url = reverse('licensing:subscription_edit', args=[self.sub.pk])
        self.assertNotContains(self.client.get(url), 'unit_cost')
        data = {'product_vendor': 'Acme', 'product_name': 'Suite', 'license_type': 'subscription',
                'quantity_purchased': 10, 'unit_price': '9.00', 'currency': 'USD',
                'billing_frequency': 'monthly', 'status': 'active', 'auto_renew': 'on',
                'unit_cost': '0.01'}
        resp = self.client.post(url, data)
        self.assertEqual(resp.status_code, 302)
        self.sub.refresh_from_db()
        self.assertEqual(str(self.sub.unit_cost), '7.2500')

    def test_viewer_cannot_manage(self):
        self.login(self.viewer)
        self.assertEqual(self.client.get(reverse('licensing:subscription_create', args=[self.org.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('licensing:subscription_delete', args=[self.sub.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('licensing:sync_now', args=[self.org.pk])).status_code, 403)
        self.assertTrue(LicenseSubscription.objects.filter(pk=self.sub.pk).exists())

    def test_create_assign_delete(self):
        self.login(self.manager)
        data = {'product_vendor': 'Adobe', 'product_name': 'Acrobat', 'license_type': 'per_user',
                'quantity_purchased': 2, 'unit_price': '15', 'currency': 'usd', 'billing_frequency': 'annual',
                'status': 'active', 'auto_renew': 'on'}
        r = self.client.post(reverse('licensing:subscription_create', args=[self.org.pk]), data)
        sub = LicenseSubscription.objects.get(product__name='Acrobat')
        self.assertRedirects(r, reverse('licensing:subscription_detail', args=[sub.pk]))
        self.assertEqual((sub.source, sub.currency, sub.organization), ('manual', 'USD', self.org))
        contact = Contact.objects.create(organization=self.org, first_name='Ann', last_name='A')
        self.client.post(reverse('licensing:assignment_add', args=[sub.pk]), {'contact': contact.pk, 'assigned_at': '2026-01-01'})
        a = sub.assignments.get()
        self.assertEqual(a.assigned_to, 'Ann A')
        self.client.post(reverse('licensing:assignment_delete', args=[a.pk]))
        self.assertEqual(sub.assignments.count(), 0)
        self.client.post(reverse('licensing:subscription_delete', args=[sub.pk]))
        self.assertFalse(LicenseSubscription.objects.filter(pk=sub.pk).exists())

    def test_other_customers_contact_rejected(self):
        self.login(self.manager)
        foreign = Contact.objects.create(organization=self.other, first_name='Eve', last_name='E')
        self.client.post(reverse('licensing:assignment_add', args=[self.sub.pk]), {'contact': foreign.pk})
        self.assertEqual(self.sub.assignments.count(), 0)

    def test_pages_render(self):
        self.login(self.coster)
        for name, args in (('overview', []), ('customer', [self.org.pk]), ('renewals', []),
                           ('mappings', []), ('subscription_detail', [self.sub.pk]),
                           ('subscription_create', [self.org.pk]), ('subscription_edit', [self.sub.pk])):
            self.assertEqual(self.client.get(reverse(f'licensing:{name}', args=args)).status_code, 200, name)
        body = self.client.get(reverse('licensing:renewals')).content.decode()
        self.assertIn('Acme Co', body)

    def test_csv_escapes_formulas(self):
        make_sub(self.org, sku='f').product.__class__.objects.filter(vendor_sku='f').update(name='=HYPERLINK("x")')
        self.login(self.viewer)
        body = self.client.get(reverse('licensing:export_csv')).content.decode()
        self.assertIn("'=HYPERLINK", body)

    def test_scoped_staff_cannot_reach_other_customer(self):
        scoped = make_staff('scoped', self.org, manage_licensing=True)
        scoped.profile.client_scope = 'selected'      # a global role reaching one customer only
        scoped.profile.save()
        scoped.profile.scope_organizations.add(self.org)
        self.login(scoped)
        self.assertEqual(self.client.get(reverse('licensing:customer', args=[self.org.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('licensing:customer', args=[self.other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('licensing:subscription_detail', args=[self.rival_sub.pk])).status_code, 404)
        body = self.client.get(reverse('licensing:overview')).content.decode()
        # (the page chrome's customer switcher may list names; the licensing rows must not)
        self.assertNotIn(reverse('licensing:customer', args=[self.other.pk]), body)
        self.assertIn(reverse('licensing:customer', args=[self.org.pk]), body)
        csv_body = self.client.get(reverse('licensing:export_csv')).content.decode()
        self.assertNotIn('Rival', csv_body)
        self.assertEqual(self.client.get(reverse('licensing:export_csv') + f'?customer={self.other.pk}').status_code, 404)

    def test_anonymous_redirected(self):
        self.assertEqual(self.client.get(reverse('licensing:overview')).status_code, 302)


class PermissionDefinitionTests(TestCase):
    def test_registered_staff_only_and_default_off(self):
        from accounts import permission_registry as reg
        for key in ('manage_licensing', 'pricing_view_internal_cost_rates'):
            self.assertIn(key, reg.ALL_KEYS)
            self.assertIn(key, reg.STAFF_ONLY_KEYS)
            self.assertNotIn(key, reg.CUSTOMER_ASSIGNABLE_KEYS)
            self.assertFalse(RoleTemplate._meta.get_field(key).default)

    def test_builtin_roles(self):
        owner = RoleTemplate.objects.get(seed_key='org_owner')
        admin = RoleTemplate.objects.get(seed_key='org_admin')
        tech = RoleTemplate.objects.get(seed_key='tech_l2')
        self.assertTrue(owner.manage_licensing and owner.pricing_view_internal_cost_rates)
        self.assertTrue(admin.manage_licensing)
        self.assertFalse(tech.manage_licensing or tech.pricing_view_internal_cost_rates)

    def test_customer_user_never_holds_them(self):
        from accounts.permission_utils import user_has_org_perm
        org = Organization.objects.create(name='C', slug='c')
        u = User.objects.create_user('cust', 'c@example.com', 'pw')
        role = RoleTemplate.objects.create(name='cust-all', manage_licensing=True, pricing_view_internal_cost_rates=True)
        Membership.objects.create(user=u, organization=org, role_template=role, is_active=True)
        self.assertFalse(user_has_org_perm(u, org, 'pricing_view_internal_cost_rates'))
        self.assertFalse(user_has_org_perm(u, org, 'manage_licensing'))

    def test_scheduler_registered(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        self.assertIn('sync_licenses', COMMAND_TASKS)
        self.assertIn('licensing_alerts', COMMAND_TASKS)


class MonthlyCostTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Co', slug='acme-co')

    def test_unknown_is_never_zero(self):
        from .costing import monthly_license_cost
        r = monthly_license_cost(self.org)
        self.assertEqual((r['monthly_cost'], r['complete'], r['subscriptions']), (None, True, 0))
        make_sub(self.org, qty=10, unit_cost='6.00', billing_frequency='monthly', sku='a')
        make_sub(self.org, qty=2, unit_cost='120.00', billing_frequency='annual', sku='b')
        make_sub(self.org, qty=5, billing_frequency='monthly', sku='c')              # no cost known
        make_sub(self.org, qty=1, unit_cost='50', billing_frequency='one_time', sku='d')
        make_sub(self.org, qty=9, unit_cost='9', status='cancelled', sku='e')
        r = monthly_license_cost(self.org)
        self.assertEqual(str(r['monthly_cost']), '80.00')          # 60 + 240/12
        self.assertEqual((r['unknown_cost_count'], r['one_time_count'], r['complete']), (1, 1, False))

    def test_mixed_currency_is_not_summed(self):
        from .costing import monthly_license_cost
        make_sub(self.org, qty=1, unit_cost='10', currency='USD', sku='a')
        make_sub(self.org, qty=1, unit_cost='10', currency='EUR', sku='b')
        r = monthly_license_cost(self.org)
        self.assertEqual((r['monthly_cost'], r['mixed_currency'], r['complete']), (None, True, False))
        self.assertEqual(set(r['by_currency']), {'USD', 'EUR'})


# ---------------------------------------------------------------------------
# 73.1 Google Workspace
# ---------------------------------------------------------------------------

def _rsa_service_account():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return key, {'type': 'service_account', 'project_id': 'p', 'private_key_id': 'kid1', 'private_key': pem,
                 'client_email': 'svc@p.iam.gserviceaccount.com', 'client_id': '123',
                 'token_uri': 'https://evil.example.com/token'}


class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


class FakeGoogleSession:
    """Token endpoint + listForProduct with two pages."""
    def __init__(self, pages=None, token_status=200, list_status=200):
        self.calls = []
        self.trust_env = True
        self.pages = pages or {}
        self.token_status, self.list_status = token_status, list_status

    def post(self, url, data=None, timeout=None, **kw):
        self.calls.append(('POST', url, data, timeout))
        if self.token_status != 200:
            return FakeResp(self.token_status, {'error': 'unauthorized_client'})
        return FakeResp(200, {'access_token': 'tok', 'expires_in': 3600})

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append(('GET', url, dict(params or {}), timeout))
        if self.list_status != 200:
            return FakeResp(self.list_status, {})
        product = url.rstrip('/').split('/')[-2]
        pages = self.pages.get(product, [])
        idx = int((params or {}).get('pageToken') or 0)
        page = pages[idx] if idx < len(pages) else []
        body = {'items': page}
        if idx + 1 < len(pages):
            body['nextPageToken'] = str(idx + 1)
        return FakeResp(200, body)


def _item(user, sku='1010020028', name='Google Workspace Business Standard', product='Google-Apps'):
    return {'productId': product, 'skuId': sku, 'skuName': name, 'userId': user}


class GoogleWorkspaceSyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from .models import GoogleWorkspaceConnection
        cls.org = Organization.objects.create(name='GCo', slug='gco')
        cls.key, sa = _rsa_service_account()
        cls.conn = GoogleWorkspaceConnection(organization=cls.org, name='GCo Workspace',
                                             customer_domain='gco.example', delegated_admin='admin@gco.example',
                                             product_ids='Google-Apps, Google-Vault')
        cls.conn.set_service_account(sa)
        cls.conn.save()
        Contact.objects.create(organization=cls.org, first_name='A', last_name='B', email='a@gco.example')

    def _client(self, session):
        from .google_workspace import GoogleWorkspaceClient
        return GoogleWorkspaceClient(self.conn, session=session)

    def test_jwt_is_rs256_signed_for_the_delegated_admin_and_google_token_url(self):
        import base64, json as _json
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from .google_workspace import SCOPE, TOKEN_URL, build_assertion
        jwt = build_assertion(self.conn.get_service_account(), 'admin@gco.example', now=1000)
        h, c, s = jwt.split('.')
        pad = lambda x: x + '=' * (-len(x) % 4)  # noqa: E731
        claims = _json.loads(base64.urlsafe_b64decode(pad(c)))
        header = _json.loads(base64.urlsafe_b64decode(pad(h)))
        self.assertEqual(header, {'alg': 'RS256', 'typ': 'JWT', 'kid': 'kid1'})
        self.assertEqual(claims['sub'], 'admin@gco.example')
        self.assertEqual(claims['scope'], SCOPE)
        self.assertEqual(claims['aud'], TOKEN_URL)   # never the token_uri in the key file
        self.assertEqual(claims['exp'] - claims['iat'], 3600)
        self.key.public_key().verify(base64.urlsafe_b64decode(pad(s)), f'{h}.{c}'.encode(),
                                     padding.PKCS1v15(), hashes.SHA256())

    def test_sync_creates_subscriptions_and_assignments_idempotently(self):
        from .sync import sync_google_workspace_connection
        pages = {'Google-Apps': [[_item('a@gco.example'), _item('b@gco.example')],
                                 [_item('c@gco.example', sku='1010020025', name='Business Plus')]],
                 'Google-Vault': []}
        session = FakeGoogleSession(pages)
        r = sync_google_workspace_connection(self.conn, client=self._client(session))
        self.assertTrue(r.ok, r.errors)
        self.assertEqual((r.created, r.assignments_created), (2, 3))
        token_calls = [c for c in session.calls if c[0] == 'POST']
        self.assertEqual(token_calls[0][1], 'https://oauth2.googleapis.com/token')
        self.assertTrue(all(c[3] and c[3] <= 30 for c in session.calls))
        self.assertTrue(all(c[2].get('customerId') == 'gco.example' for c in session.calls if c[0] == 'GET'))
        std = LicenseSubscription.objects.get(organization=self.org, source='google_workspace',
                                              vendor_subscription_id='Google-Apps:1010020028')
        self.assertEqual((std.quantity_purchased, std.vendor_consumed, std.assignments.count()), (2, 2, 2))
        self.assertEqual(std.product.vendor, 'Google')
        self.assertEqual(std.assignments.get(external_id='a@gco.example').contact.email, 'a@gco.example')
        # Administrator sets purchased seats; a re-sync keeps them and drops a removed user.
        std.quantity_purchased = 10
        std.save()
        pages['Google-Apps'] = [[_item('a@gco.example')], [_item('c@gco.example', sku='1010020025')]]
        r2 = sync_google_workspace_connection(self.conn, client=self._client(FakeGoogleSession(pages)))
        self.assertEqual((r2.created, r2.updated, r2.assignments_removed), (0, 2, 1))
        std.refresh_from_db()
        self.assertEqual((std.quantity_purchased, std.vendor_consumed), (10, 1))
        self.assertEqual(LicenseSubscription.objects.filter(source='google_workspace').count(), 2)
        self.conn.refresh_from_db()
        self.assertIsNotNone(self.conn.last_synced_at)

    def test_sku_no_longer_assigned_is_expired(self):
        from .sync import sync_google_workspace_connection
        sync_google_workspace_connection(self.conn, client=self._client(FakeGoogleSession(
            {'Google-Apps': [[_item('a@gco.example')]]})))
        sync_google_workspace_connection(self.conn, client=self._client(FakeGoogleSession({'Google-Apps': [[]]})))
        sub = LicenseSubscription.objects.get(source='google_workspace')
        self.assertEqual((sub.status, sub.vendor_consumed), ('expired', 0))

    def test_refused_delegation_is_reported_and_marks_rows(self):
        from .sync import sync_google_workspace_connection
        make_sub(self.org, source='google_workspace', vendor_subscription_id='Google-Apps:x')
        r = sync_google_workspace_connection(self.conn, client=self._client(FakeGoogleSession(token_status=401)))
        self.assertFalse(r.ok)
        self.assertIn('domain-wide delegation', r.errors[0])
        self.conn.refresh_from_db()
        self.assertIn('HTTP 401', self.conn.last_error)
        self.assertIn('HTTP 401', LicenseSubscription.objects.get(source='google_workspace').sync_error)

    def test_sync_all_includes_google_workspace(self):
        from . import sync as sync_mod
        with mock.patch.object(sync_mod, 'sync_google_workspace_connection',
                               return_value=sync_mod.SyncResult('google_workspace', 'x')) as m:
            results = sync_mod.sync_all(self.org)
        m.assert_called_once()
        self.assertEqual([r.source for r in results], ['google_workspace'])

    def test_key_is_sealed(self):
        from .models import GoogleWorkspaceConnection
        raw = GoogleWorkspaceConnection.objects.filter(pk=self.conn.pk).values_list('service_account', flat=True)[0]
        self.assertNotIn('PRIVATE KEY', raw)
        self.assertNotIn('svc@p', raw)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GoogleWorkspaceViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='GCo', slug='gco')
        cls.other = Organization.objects.create(name='Other', slug='other')
        cls.manager = make_staff('gmanager', cls.org, manage_licensing=True)
        cls.viewer = make_staff('gviewer', cls.org)
        _key, cls.sa = _rsa_service_account()

    def _scoped_manager(self):
        user = make_staff('gscoped', self.org, manage_licensing=True)
        profile = user.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([self.org])
        return user

    def _post(self, org, extra=None):
        import json as _json
        data = {'name': 'WS', 'customer_domain': 'gco.example', 'delegated_admin': 'admin@gco.example',
                'product_ids': 'Google-Apps', 'is_active': 'on', 'service_account_json': _json.dumps(self.sa)}
        data.update(extra or {})
        return self.client.post(reverse('licensing:gws_create', args=[org.pk]), data)

    def test_manager_creates_connection_key_sealed_and_audited(self):
        from audit.models import AuditLog
        from .models import GoogleWorkspaceConnection
        self.client.force_login(self.manager)
        r = self._post(self.org)
        self.assertRedirects(r, reverse('licensing:customer', args=[self.org.pk]))
        conn = GoogleWorkspaceConnection.objects.get()
        self.assertEqual(conn.get_service_account()['client_email'], 'svc@p.iam.gserviceaccount.com')
        self.assertNotIn('token_uri', conn.get_service_account())
        self.assertTrue(AuditLog.objects.filter(description__contains='Google Workspace license connection').exists())
        page = self.client.get(reverse('licensing:gws_edit', args=[self.org.pk, conn.pk])).content.decode()
        self.assertNotIn('PRIVATE KEY', page)
        # Blank key on edit keeps the stored one.
        r = self.client.post(reverse('licensing:gws_edit', args=[self.org.pk, conn.pk]),
                             {'name': 'WS2', 'customer_domain': 'gco.example', 'delegated_admin': 'admin@gco.example',
                              'product_ids': 'Google-Apps', 'is_active': 'on', 'service_account_json': ''})
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.get_service_account()['private_key_id']), ('WS2', 'kid1'))

    def test_invalid_key_rejected(self):
        from .models import GoogleWorkspaceConnection
        self.client.force_login(self.manager)
        r = self._post(self.org, {'service_account_json': '{"type": "authorized_user"}'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(GoogleWorkspaceConnection.objects.exists())

    def test_viewer_cannot_manage(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self._post(self.org).status_code, 403)

    def test_out_of_scope_customer_is_404(self):
        from .models import GoogleWorkspaceConnection
        self.client.force_login(self._scoped_manager())
        self.assertEqual(self._post(self.other).status_code, 404)
        foreign = GoogleWorkspaceConnection(organization=self.other, name='F', customer_domain='o.example',
                                            delegated_admin='a@o.example')
        foreign.save()
        # Another customer's connection under this customer's URL is 404 too.
        self.assertEqual(self.client.get(reverse('licensing:gws_edit', args=[self.org.pk, foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('licensing:gws_delete', args=[self.other.pk, foreign.pk])).status_code, 404)
        self.assertTrue(GoogleWorkspaceConnection.objects.filter(pk=foreign.pk).exists())

    def test_customer_user_cannot_reach(self):
        user = User.objects.create_user('cust', 'c@x.com', 'pw')
        Membership.objects.create(user=user, organization=self.org, is_active=True)
        self.client.force_login(user)
        self.assertIn(self._post(self.org).status_code, (302, 403, 404))
        from .models import GoogleWorkspaceConnection
        self.assertFalse(GoogleWorkspaceConnection.objects.exists())
