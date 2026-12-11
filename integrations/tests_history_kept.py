"""Roadmap 117.78: removing an accounting (or RMM) connection keeps its
billing and audit history.

Deleting an accounting connection by any path (its delete page, a model or
queryset delete) keeps its AccountingAuditLog rows and InvoicePushAttempt
rows, with the connection's name and provider written onto them; an
attempt still open releases its slot, so the invoice can be pushed through
another connection. The history stays visible on a read-only page and in
the admin, and the sync queue names a deleted connection's unknown push.
Deleting an RMM connection keeps the Rem0te alert-event journal.
"""
import importlib
import time
from datetime import date
from decimal import Decimal
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE
from integrations.models import AccountingAuditLog, AccountingConnection, InvoicePushAttempt, RMMConnection
from integrations.providers.accounting import get_accounting_provider
from integrations.services.invoice_push import push_invoice_safely
from integrations.tests_invoice_push_safety import FakeQBO


class _Base(TestCase):

    def setUp(self):
        from psa.models import Invoice, InvoiceLineItem
        self.org = Organization.objects.create(name='History MSP', slug='history-msp')
        self.client_org = Organization.objects.create(name='History Client', slug='history-client')
        self.conn = self.connection('Old Books')
        self.invoice = Invoice.objects.create(organization=self.org, client_org=self.client_org,
                                              title='Monthly', invoice_date=date(2026, 11, 1))
        InvoiceLineItem.objects.create(invoice=self.invoice, description='Managed services', quantity=1,
                                       unit_price=Decimal('500'))
        self.log = AccountingAuditLog.objects.create(
            organization=self.org, connection=self.conn, provider_type='quickbooks_online',
            action='push_invoice', resource_type='invoice', resource_id=str(self.invoice.pk), success=True,
            external_id='QBO-1')
        self.done = InvoicePushAttempt.objects.create(
            invoice=self.invoice, connection=self.conn, idempotency_key='CS-h', request_id='r-done',
            state=InvoicePushAttempt.STATE_SUCCEEDED, external_id='QBO-1')

    def connection(self, name):
        from integrations.models import AccountingCustomerLink
        conn = AccountingConnection.objects.create(organization=self.org, provider_type='quickbooks_online',
                                                   name=name, sync_enabled=True, is_active=True)
        conn.set_credentials({'client_id': 'cid', 'client_secret': 'sec', 'access_token': 'tok',
                              'refresh_token': 'ref', 'expires_at': time.time() + 3600, 'realm_id': 'realm-1'})
        conn.save()
        AccountingCustomerLink.objects.create(organization=self.org, connection=conn, client_org=self.client_org,
                                              provider_customer_id='CUST-1')
        return conn

    def open_unknown_attempt(self):
        return InvoicePushAttempt.objects.create(
            invoice=self.invoice, connection=self.conn, idempotency_key='CS-h', request_id='r-open',
            state=InvoicePushAttempt.STATE_UNKNOWN, open_slot=str(self.invoice.pk))


class AccountingHistoryKeptTests(_Base):

    def test_names_recorded_on_write(self):
        self.assertEqual(self.log.connection_name, 'Old Books')
        self.assertEqual(self.done.connection_name, 'Old Books')
        self.assertEqual(self.done.provider_type, 'quickbooks_online')

    def test_model_delete_keeps_history(self):
        self.conn.delete()
        log = AccountingAuditLog.objects.get(pk=self.log.pk)
        self.assertIsNone(log.connection_id)
        self.assertEqual((log.connection_name, log.provider_type, log.external_id),
                         ('Old Books', 'quickbooks_online', 'QBO-1'))
        done = InvoicePushAttempt.objects.get(pk=self.done.pk)
        self.assertIsNone(done.connection_id)
        self.assertEqual((done.connection_name, done.state), ('Old Books', InvoicePushAttempt.STATE_SUCCEEDED))

    def test_queryset_delete_keeps_history(self):
        AccountingConnection.objects.filter(pk=self.conn.pk).delete()
        self.assertTrue(AccountingAuditLog.objects.filter(pk=self.log.pk, connection_name='Old Books').exists())
        self.assertTrue(InvoicePushAttempt.objects.filter(pk=self.done.pk, connection_name='Old Books').exists())

    def test_open_attempt_is_kept_and_releases_its_slot(self):
        att = self.open_unknown_attempt()
        self.conn.delete()
        att.refresh_from_db()
        self.assertIsNone(att.connection_id)
        self.assertIsNone(att.open_slot)
        self.assertEqual(att.state, InvoicePushAttempt.STATE_UNKNOWN)
        self.assertEqual(att.resolution, 'connection_deleted')
        # The invoice can be pushed through another connection.
        from psa.models import Invoice
        Invoice.objects.filter(pk=self.invoice.pk).update(accounting_external_id='')
        new = self.connection('New Books')
        provider = get_accounting_provider(new)
        provider.session = mock.MagicMock()
        fake = FakeQBO()
        provider.session.request.side_effect = fake.request
        r = push_invoice_safely(self.invoice, new, provider)
        self.assertNotEqual(r['outcome'], 'refused', r)
        self.assertTrue(InvoicePushAttempt.objects.filter(pk=att.pk).exists())

    def test_migration_fills_names_of_existing_rows(self):
        AccountingAuditLog.objects.filter(pk=self.log.pk).update(connection_name='')
        InvoicePushAttempt.objects.filter(pk=self.done.pk).update(connection_name='', provider_type='')
        mod = importlib.import_module('integrations.migrations.0048_accounting_history_kept')
        mod.fill_connection_names(django_apps, None)
        self.assertEqual(AccountingAuditLog.objects.get(pk=self.log.pk).connection_name, 'Old Books')
        done = InvoicePushAttempt.objects.get(pk=self.done.pk)
        self.assertEqual((done.connection_name, done.provider_type), ('Old Books', 'quickbooks_online'))
        self.assertEqual(done.external_id, 'QBO-1')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccountingHistoryPagesTests(_Base):

    def setUp(self):
        super().setUp()
        self.su = User.objects.create_superuser('hist_root', 'h@x.test', 'pw')
        self.client.force_login(self.su)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def test_delete_page_says_history_is_kept_and_post_keeps_it(self):
        url = reverse('integrations:accounting_delete', args=[self.conn.pk])
        self.assertContains(self.client.get(url), 'data-history-kept')
        self.client.post(url)
        self.assertFalse(AccountingConnection.objects.filter(pk=self.conn.pk).exists())
        self.assertTrue(AccountingAuditLog.objects.filter(pk=self.log.pk).exists())
        self.assertTrue(InvoicePushAttempt.objects.filter(pk=self.done.pk).exists())

    def test_history_pages_render_rows_of_deleted_connection(self):
        att = self.open_unknown_attempt()
        self.conn.delete()
        r = self.client.get(reverse('integrations:accounting_list'))
        self.assertContains(r, 'data-removed-history')
        r = self.client.get(reverse('integrations:accounting_removed_history'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'data-audit-row="{self.log.pk}"')
        self.assertContains(r, f'data-attempt="{att.pk}"')
        self.assertContains(r, 'Old Books')
        r = self.client.get(reverse('integrations:accounting_queue'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Old Books (connection deleted)')

    def test_admin_renders_rows_of_deleted_connection(self):
        self.conn.delete()
        for name, pk in (('accountingauditlog', self.log.pk), ('invoicepushattempt', self.done.pk)):
            r = self.client.get(reverse(f'admin:integrations_{name}_changelist'))
            self.assertEqual(r.status_code, 200, name)
            self.assertContains(r, 'Old Books')
            r = self.client.get(reverse(f'admin:integrations_{name}_change', args=[pk]))
            self.assertEqual(r.status_code, 200, name)

    def test_admin_cannot_change_or_delete_history(self):
        url = reverse('admin:integrations_accountingauditlog_delete', args=[self.log.pk])
        self.client.post(url, {'post': 'yes'})
        self.assertTrue(AccountingAuditLog.objects.filter(pk=self.log.pk).exists())


class Rem0teAlertEventKeptTests(TestCase):

    def test_rmm_connection_delete_keeps_alert_event_journal(self):
        from psa_ai.models import Rem0teAlertEvent
        org = Organization.objects.create(name='Journal MSP', slug='journal-msp')
        conn = RMMConnection.objects.create(organization=org, name='Rem0te Prod', provider_type='tactical_rmm',
                                            base_url='https://rmm.journal.test')
        ev = Rem0teAlertEvent.objects.create(connection=conn, event_id='e1', sequence=1, event_type='alert.raised',
                                             alert_id='al-1', body={'type': 'alert.raised'})
        conn.delete()
        ev.refresh_from_db()
        self.assertIsNone(ev.connection_id)
        self.assertEqual(ev.connection_name, 'Rem0te Prod')
        self.assertEqual(ev.body, {'type': 'alert.raised'})

    def test_migration_fills_names_of_existing_events(self):
        from psa_ai.models import Rem0teAlertEvent
        org = Organization.objects.create(name='Journal MSP 2', slug='journal-msp-2')
        conn = RMMConnection.objects.create(organization=org, name='Rem0te Two', provider_type='tactical_rmm',
                                            base_url='https://rmm.journal2.test')
        ev = Rem0teAlertEvent.objects.create(connection=conn, event_id='e2', sequence=1, event_type='alert.raised',
                                             alert_id='al-2', body={})
        mod = importlib.import_module('psa_ai.migrations.0013_rem0te_alert_event_kept')
        mod.fill_connection_names(django_apps, None)
        ev.refresh_from_db()
        self.assertEqual(ev.connection_name, 'Rem0te Two')
