"""Staff price book and plan screens (68.1, 68.2), the editors' item picker and
line links (68.3), the quote-time distributor price (68.4), commercial
permissions (75.5) and the customer portal services page (75.2)."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from pricing.models import (ClientServicePlan, PriceBook, PriceBookItem, PriceChangeHistory, ServicePlan,
                            ServicePlanEntitlement, ServicePlanItem)
from psa.models import ClientPSASettings, Contract, Invoice, InvoiceLineItem, Quote
from psa.tests._base import TEST_MIDDLEWARE

from .tests import _staff


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CommerceBase(TestCase):

    def setUp(self):
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.acme = Organization.objects.create(name='Acme', slug='cm-acme')
        self.globex = Organization.objects.create(name='Globex', slug='cm-globex')
        self.book = PriceBook.objects.create(name='Standard')
        self.own_b = PriceBook.objects.create(name='Globex own', organization=self.globex)
        self.item = PriceBookItem.objects.create(
            price_book=self.book, sku='AV-1', name='Managed AV', cost=D('3.00'), default_price=D('8.00'),
            minimum_price=D('6.00'), is_recurring=True, billing_frequency='monthly', distributor='pax8',
            vendor_sku='PX-AV')
        self.item_b = PriceBookItem.objects.create(price_book=self.own_b, sku='GX-1', name='Globex only',
                                                   default_price=D('99'))
        full = RoleTemplate.objects.create(name='Full commerce', organization=None,
                                           pricing_manage_price_books=True, pricing_manage_service_plans=True,
                                           pricing_view_internal_cost_rates=True, crm_manage_pipeline=True,
                                           billing_send_invoices=True,
                                           quotes_view=True, quotes_edit=True,  # quote writes need quotes_edit (64.8)
                                           # The PSA forms' coarse write gate needs a create permission in
                                           # the global role; the Django staff flag no longer passes it (117.3).
                                           docs_create=True)
        no_cost = RoleTemplate.objects.create(name='Pricing no cost', organization=None,
                                              pricing_manage_price_books=True, crm_manage_pipeline=True,
                                              billing_send_invoices=True)
        quoting = RoleTemplate.objects.create(name='Quoting only', organization=None, crm_manage_pipeline=True)
        self.boss = _staff(User.objects.create_user('cm-boss', password='pw'), full)
        self.editor = _staff(User.objects.create_user('cm-editor', password='pw'), no_cost)
        self.seller = _staff(User.objects.create_user('cm-seller', password='pw'), quoting)
        self.plain = _staff(User.objects.create_user('cm-plain', password='pw'),
                            RoleTemplate.objects.create(name='Nothing', organization=None))
        self.customer = User.objects.create_user('cm-cust', password='pw')
        Membership.objects.create(user=self.customer, organization=self.acme, role=Role.OWNER, is_active=True)


class CatalogScreenTests(CommerceBase):

    def test_customer_users_get_403_everywhere(self):
        c = _login(self.customer)
        for url in (reverse('pricing:home'), reverse('pricing:book_detail', args=[self.book.pk]),
                    reverse('pricing:item_lookup') + f'?client={self.acme.pk}',
                    reverse('pricing:book_create'), reverse('pricing:plan_create')):
            self.assertEqual(c.get(url).status_code, 403, url)
        self.assertEqual(c.post(reverse('pricing:item_distributor_price', args=[self.item.pk])).status_code, 403)

    def test_staff_without_a_commercial_permission_refused(self):
        c = _login(self.plain)
        self.assertEqual(c.get(reverse('pricing:home')).status_code, 403)
        self.assertEqual(c.get(reverse('pricing:item_lookup') + f'?client={self.acme.pk}').status_code, 403)

    def test_reader_sees_books_but_cannot_edit(self):
        c = _login(self.seller)
        r = c.get(reverse('pricing:book_detail', args=[self.book.pk]))
        self.assertContains(r, 'AV-1')
        self.assertNotContains(r, '3.00')            # cost hidden
        self.assertEqual(c.get(reverse('pricing:item_create', args=[self.book.pk])).status_code, 403)
        self.assertEqual(c.get(reverse('pricing:plan_create')).status_code, 403)

    def test_create_and_edit_item_with_history_and_audit(self):
        c = _login(self.boss)
        r = c.post(reverse('pricing:item_create', args=[self.book.pk]), {
            'sku': 'BK-1', 'name': 'Backup', 'item_type': 'backup', 'pricing_model': 'fixed',
            'default_price': '20.00', 'cost': '7.50', 'is_active': 'on', 'customer_visible': 'on'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        it = PriceBookItem.objects.get(sku='BK-1')
        self.assertEqual((it.default_price, it.cost), (D('20.00'), D('7.50')))
        self.assertTrue(AuditLog.objects.filter(object_type='pricing.PriceBookItem', object_id=it.pk).exists())
        c.post(reverse('pricing:item_edit', args=[self.book.pk, it.pk]), {
            'sku': 'BK-1', 'name': 'Backup', 'item_type': 'backup', 'pricing_model': 'fixed',
            'default_price': '22.00', 'cost': '7.50', 'is_active': 'on'})
        it.refresh_from_db()
        self.assertEqual(it.default_price, D('22.00'))
        h = PriceChangeHistory.objects.filter(price_book_item=it, field='default_price').order_by('-pk').first()
        self.assertEqual((h.old_value, h.new_value, h.changed_by), (D('20.00'), D('22.00'), self.boss))

    def test_editor_without_cost_permission_cannot_read_or_change_cost(self):
        c = _login(self.editor)
        page = c.get(reverse('pricing:item_edit', args=[self.book.pk, self.item.pk]))
        self.assertNotContains(page, 'name="cost"')
        c.post(reverse('pricing:item_edit', args=[self.book.pk, self.item.pk]), {
            'sku': 'AV-1', 'name': 'Managed AV', 'item_type': 'custom', 'pricing_model': 'fixed',
            'default_price': '9.00', 'cost': '0.01', 'is_recurring': 'on', 'billing_frequency': 'monthly',
            'is_active': 'on'})
        self.item.refresh_from_db()
        self.assertEqual((self.item.default_price, self.item.cost), (D('9.00'), D('3.00')))

    def test_book_and_plan_crud(self):
        c = _login(self.boss)
        r = c.post(reverse('pricing:book_create'), {'name': 'Premium', 'currency': 'USD', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        r = c.post(reverse('pricing:plan_create'), {'name': 'Gold', 'currency': 'USD', 'is_active': 'on',
                                                    'monthly_price': '499.00', 'included_support_hours': '4'})
        plan = ServicePlan.objects.get(name='Gold')
        self.assertRedirects(r, reverse('pricing:plan_detail', args=[plan.pk]), fetch_redirect_response=False)
        c.post(reverse('pricing:plan_item_add', args=[plan.pk]), {'item': self.item.pk, 'quantity': '5',
                                                                 'is_included': 'on'})
        self.assertTrue(ServicePlanItem.objects.filter(plan=plan, item=self.item, quantity=D('5')).exists())
        # Another customer's own item is refused for an install-wide plan.
        c.post(reverse('pricing:plan_item_add', args=[plan.pk]), {'item': self.item_b.pk, 'quantity': '1'})
        self.assertFalse(ServicePlanItem.objects.filter(plan=plan, item=self.item_b).exists())
        self.assertContains(c.get(reverse('pricing:home')), 'Gold')


class LookupTests(CommerceBase):

    def test_customer_prices_and_isolation(self):
        r = _login(self.seller).get(reverse('pricing:item_lookup') + f'?client={self.acme.pk}&q=')
        self.assertEqual(r.status_code, 200)
        skus = [i['sku'] for i in r.json()['items']]
        self.assertIn('AV-1', skus)
        self.assertNotIn('GX-1', skus)                  # Globex's own book never shows for Acme
        row = next(i for i in r.json()['items'] if i['sku'] == 'AV-1')
        self.assertEqual(row['unit_price'], '8.00')
        self.assertNotIn('unit_cost', row)
        self.assertNotIn('margin_pct', row)
        r = _login(self.boss).get(reverse('pricing:item_lookup') + f'?client={self.globex.pk}&q=GX')
        self.assertEqual([i['sku'] for i in r.json()['items']], ['GX-1'])

    def test_cost_only_with_permission(self):
        row = _login(self.boss).get(reverse('pricing:item_lookup') + f'?client={self.acme.pk}&q=AV').json()['items'][0]
        self.assertEqual((row['unit_cost'], row['margin_pct']), ('3.00', '62.5'))

    def test_distributor_price_at_quote_time(self):
        with mock.patch('pricing.distributor_prices.refresh_cost',
                        return_value={'status': 'updated', 'message': 'cost 3.00 → 3.40', 'old': D('3'),
                                      'new': D('3.40')}) as rc:
            r = _login(self.editor).post(reverse('pricing:item_distributor_price', args=[self.item.pk]),
                                         {'client': self.acme.pk}, HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 200)
        rc.assert_called_once()
        self.assertEqual(r.json()['status'], 'updated')
        self.assertNotIn('3.40', r.json()['message'])   # no cost for a user without the cost permission
        self.assertNotIn('unit_cost', r.json()['item'])
        self.assertEqual(_login(self.seller).post(
            reverse('pricing:item_distributor_price', args=[self.item.pk])).status_code, 403)


class EditorLinkTests(CommerceBase):

    def test_quote_line_links_item_and_snapshots_once(self):
        c = _login(self.boss)
        r = c.post(reverse('psa:quote_create'), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'title': 'AV for Acme', 'status': 'draft',
            'tax_rate': '0', 'li_description': ['Managed AV', 'Hand typed'], 'li_quantity': ['10', '1'],
            'li_unit_price': ['7.50', '5'], 'li_item': [str(self.item.pk), ''], 'li_id': ['', ''],
            'ct_present': '1', 'ct_hourly_rate': '120', 'ct_payment_terms_days': '30'})
        self.assertEqual(r.status_code, 302)
        q = Quote.objects.get(title='AV for Acme')
        av = q.line_items.get(description='Managed AV')
        self.assertEqual((av.price_book_item, av.unit_price, av.unit_cost, av.list_price_snapshot),
                         (self.item, D('7.50'), D('3.00'), D('8.00')))
        self.assertIsNone(q.line_items.get(description='Hand typed').price_book_item)
        self.assertEqual(q.normalized_contract_terms(), {'hourly_rate': '120.00', 'payment_terms_days': 30})
        # A later cost change does not re-price the saved line on the next save.
        PriceBookItem.objects.filter(pk=self.item.pk).update(cost=D('5.00'))
        c.post(reverse('psa:quote_edit', args=[q.pk]), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'title': 'AV for Acme', 'status': 'draft',
            'tax_rate': '0', 'li_description': ['Managed AV'], 'li_quantity': ['10'], 'li_unit_price': ['7.50'],
            'li_item': [str(self.item.pk)], 'li_id': [str(av.pk)]})
        self.assertEqual(q.line_items.get().unit_cost, D('3.00'))

    def test_quote_refuses_another_customers_item(self):
        c = _login(self.boss)
        c.post(reverse('psa:quote_create'), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'title': 'Sneaky', 'status': 'draft',
            'tax_rate': '0', 'li_description': ['Globex item'], 'li_quantity': ['1'], 'li_unit_price': ['1'],
            'li_item': [str(self.item_b.pk)], 'li_id': ['']})
        line = Quote.objects.get(title='Sneaky').line_items.get()
        self.assertIsNone(line.price_book_item)

    def test_invoice_line_links_item(self):
        c = _login(self.boss)
        r = c.post(reverse('psa:invoice_create'), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'title': 'AV invoice', 'status': 'draft',
            'tax_rate': '0', 'li_description': ['Managed AV'], 'li_quantity': ['2'], 'li_unit_price': ['8'],
            'li_item': [str(self.item.pk)], 'li_id': ['']})
        self.assertEqual(r.status_code, 302)
        line = InvoiceLineItem.objects.get(invoice__title='AV invoice')
        self.assertEqual((line.price_book_item, line.unit_cost, line.price_source),
                         (self.item, D('3.00'), 'pricing:price_book'))

    def test_contract_bundle_row_links_item_and_customer_user_cannot_change_rates(self):
        contract = Contract.objects.create(organization=self.acme, client_org=self.acme, name='MS', status='draft',
                                           start_date=date(2027, 1, 1), hourly_rate=D('100'))
        import json
        r = _login(self.boss).post(reverse('psa:contract_edit', args=[contract.pk]), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'name': 'MS', 'status': 'draft',
            'hourly_rate': '100', 'contract_flags': '1', 'bill_bundle_items': 'on', 'payment_terms_days': '20',
            'bundle_items_json': json.dumps([{'name': 'Managed AV', 'quantity': '5', 'unit_price': '8',
                                              'recurring_period': 'monthly', 'price_book_item': self.item.pk}])})
        self.assertEqual(r.status_code, 302)
        contract.refresh_from_db()
        b = contract.bundle_items.get()
        self.assertEqual((b.price_book_item, b.unit_cost), (self.item, D('3.00')))
        self.assertEqual((contract.bill_bundle_items, contract.payment_terms_days), (True, 20))
        # 75.5: a customer user's edit keeps the rates and bundle.
        ClientPSASettings.objects.get_or_create(organization=self.acme, defaults={'enabled': True})
        cust = _login(self.customer)
        s = cust.session
        s['current_organization_id'] = self.acme.pk
        s.save()
        cust.post(reverse('psa:contract_edit', args=[contract.pk]), {
            'client_org_id': self.acme.pk, 'client_org': self.acme.pk, 'name': 'MS', 'status': 'draft',
            'hourly_rate': '1', 'contract_flags': '1', 'bundle_items_json': '[]'})
        contract.refresh_from_db()
        self.assertEqual((contract.hourly_rate, contract.bill_bundle_items, contract.bundle_items.count()),
                         (D('100.00'), True, 1))


class ApplyPlanTests(CommerceBase):

    def test_apply_plan_to_contract(self):
        plan = ServicePlan.objects.create(name='Complete', monthly_price=D('300'), per_user_price=D('20'),
                                          minimum_users=5, included_support_hours=D('2'),
                                          sla_matrix={'p1': {'response_minutes': 30}})
        ServicePlanItem.objects.create(plan=plan, item=self.item, quantity=D('1'))
        contract = Contract.objects.create(organization=self.acme, client_org=self.acme, name='MS', status='draft',
                                           start_date=date(2027, 1, 1), billing_frequency='quarterly')
        c = _login(self.boss)
        r = c.post(reverse('pricing:contract_apply_plan', args=[contract.pk]), {'plan': plan.pk, 'add_fees': 'on'})
        self.assertEqual(r.status_code, 302)
        contract.refresh_from_db()
        self.assertEqual((contract.service_plan, contract.total_hours, contract.sla_matrix),
                         (plan, D('6.00'), {'p1': {'response_minutes': 30}}))
        self.assertIn('Managed AV', contract.inclusions)
        rows = sorted((b.name, b.quantity, b.unit_price) for b in contract.bundle_items.all())
        self.assertEqual(rows, [('Complete plan', D('1.00'), D('300.00')),
                                ('Complete — per user', D('5.00'), D('20.00'))])
        # Applying again does not add the fees twice.
        c.post(reverse('pricing:contract_apply_plan', args=[contract.pk]), {'plan': plan.pk, 'add_fees': 'on'})
        self.assertEqual(contract.bundle_items.count(), 2)
        # Another customer's own plan is refused; customer users get 403.
        own = ServicePlan.objects.create(name='Globex special', organization=self.globex)
        c.post(reverse('pricing:contract_apply_plan', args=[contract.pk]), {'plan': own.pk})
        contract.refresh_from_db()
        self.assertEqual(contract.service_plan, plan)
        self.assertEqual(_login(self.customer).post(reverse('pricing:contract_apply_plan', args=[contract.pk]),
                                                    {'plan': plan.pk}).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalServicesTests(TestCase):

    def setUp(self):
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.acme = Organization.objects.create(name='Acme', slug='ps-acme')
        self.globex = Organization.objects.create(name='Globex', slug='ps-globex')
        for o in (self.acme, self.globex):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        role = RoleTemplate.objects.filter(seed_key='customer_billing_contact').first() or \
            RoleTemplate.objects.create(name='Billing Contact (test)', portal_billing_contact=True)
        self.alice = User.objects.create_user('ps-alice', 'a@acme.test', 'pw')
        Membership.objects.create(user=self.alice, organization=self.acme, role=Role.READONLY, role_template=role,
                                  is_active=True)
        self.carl = User.objects.create_user('ps-carl', 'c@acme.test', 'pw')
        Membership.objects.create(user=self.carl, organization=self.acme, role=Role.OWNER, is_active=True)
        book = PriceBook.objects.create(name='Std')
        hidden = PriceBookItem.objects.create(price_book=book, sku='INT', name='Internal tooling',
                                              customer_visible=False, cost=D('9.99'))
        shown = PriceBookItem.objects.create(price_book=book, sku='AV', name='Antivirus', cost=D('1.23'))
        plan = ServicePlan.objects.create(name='Essentials', monthly_price=D('400'), included_support_hours=D('3'))
        ServicePlanItem.objects.create(plan=plan, item=hidden)
        ServicePlanItem.objects.create(plan=plan, item=shown)
        ServicePlanEntitlement.objects.create(plan=plan, key='qbr', name='Quarterly review')
        ClientServicePlan.objects.create(client_org=self.acme, plan=plan, start_date=date(2026, 1, 1),
                                         status='active', monthly_price=D('380'))
        other = ServicePlan.objects.create(name='Globex Gold')
        ClientServicePlan.objects.create(client_org=self.globex, plan=other, start_date=date(2026, 1, 1),
                                         status='active')
        Contract.objects.create(organization=self.acme, client_org=self.acme, name='Acme managed services',
                                status='active', start_date=date(2026, 1, 1), billing_frequency='monthly',
                                next_billing_date=date(2027, 1, 1), recurring_amount=D('380'),
                                payment_terms_days=30, inclusions='Help desk')
        from backup_monitoring.models import BackupConnection, BackupJob
        conn = BackupConnection.objects.create(organization=self.acme, provider='restic', name='Restic',
                                               last_ingest_at=timezone.now())
        BackupJob.objects.create(connection=conn, organization=self.acme, external_id='j1', name='File server',
                                 last_status='success', last_run_at=timezone.now(),
                                 last_success_at=timezone.now() - timedelta(hours=2))
        BackupJob.objects.create(connection=conn, organization=self.acme, external_id='j2', name='SQL server',
                                 last_status='failed', last_run_at=timezone.now(),
                                 last_success_at=timezone.now() - timedelta(days=3))
        BackupJob.objects.create(connection=conn, organization=self.globex, external_id='j3', name='Globex NAS')

    def test_billing_contact_sees_own_plans_agreements_and_backups(self):
        c = _login(self.alice)
        r = c.get(reverse('portal:billing_services'))
        self.assertEqual(r.status_code, 200)
        for text in ('Essentials', '380', 'Antivirus', 'Quarterly review', 'Acme managed services',
                     'Due 30 days', 'File server', 'SQL server', 'Failed', 'Help desk'):
            self.assertContains(r, text)
        for text in ('Internal tooling', '9.99', '1.23', 'Globex Gold', 'Globex NAS'):
            self.assertNotContains(r, text)
        self.assertContains(c.get(reverse('portal:billing_home')), reverse('portal:billing_services'))

    def test_non_billing_member_refused(self):
        self.assertEqual(_login(self.carl).get(reverse('portal:billing_services')).status_code, 403)
