"""Roadmap 95.8 (owner decision 2026-12-24): imported invoices are read-only
history. Never sent, reminded, pushed to accounting, paid, credited, voided or
edited, never counted as revenue or receivables, and shown only in their own
"Imported history" sections.

The importer side (plan / apply / replay / rollback per source) is tested in
imports/tests_psa_vendors.py and imports/tests_psa_migration.py.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.models import Organization
from psa.billing.imported import (
    ImportedInvoiceError,
    history_writes,
    import_key,
    number_for,
)
from psa.models import (
    Invoice,
    InvoiceLineItem,
    InvoiceViewLink,
    Payment,
    get_psa_balance,
)

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech


def make_imported(org, sid='1301', number='INV-77', total='312.50', paid='0.00', days_overdue=90):
    """An imported invoice the way the importer writes it (bulk insert)."""
    key = import_key(org.pk, 'itflow', sid)
    inv = Invoice(organization=org, client_org=org, origin='imported', status='imported',
                  import_source='itflow', import_source_id=sid, import_source_number=number,
                  import_source_status='Sent', import_key=key, invoice_number=number_for(key),
                  title=f'Imported from ITFlow: invoice {number}', currency='USD',
                  invoice_date=date.today() - timedelta(days=days_overdue + 30),
                  due_date=date.today() - timedelta(days=days_overdue),
                  subtotal=Decimal(total), total=Decimal(total), amount_paid=Decimal(paid),
                  imported_at=timezone.now(),
                  import_detail={'lines': [{'description': 'Managed services', 'quantity': '1.00',
                                            'unit_price': total, 'total': total}],
                                 'payments': []})
    Invoice.all_objects.bulk_create([inv])
    return Invoice.all_objects.get(import_key=key)


class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Bluebird Dental', slug='bluebird-hist')
        cls.other = Organization.objects.create(name='Harbor Freight', slug='harbor-hist')
        cls.imported = make_imported(cls.org)


class ImportedInvoiceGuardTests(_Base):

    def test_default_manager_and_relations_hide_it_history_lists_it(self):
        self.assertFalse(Invoice.objects.filter(pk=self.imported.pk).exists())
        self.assertFalse(self.org.psa_client_invoices.filter(pk=self.imported.pk).exists())
        self.assertEqual(list(Invoice.history.filter(client_org=self.org)), [self.imported])
        self.assertTrue(Invoice.all_objects.filter(pk=self.imported.pk).exists())
        self.assertEqual(self.imported.get_status_display(), 'Imported history')
        self.assertNotIn('imported', dict(Invoice.STATUS_CHOICES))  # never offered on the invoice form

    def test_edits_voids_and_payments_through_save_are_refused(self):
        inv = self.imported
        for change in ({'status': 'void'}, {'status': 'paid'}, {'title': 'edited'}, {'amount_paid': inv.total}):
            fresh = Invoice.all_objects.get(pk=inv.pk)
            for k, v in change.items():
                setattr(fresh, k, v)
            with self.subTest(change=change), self.assertRaises(ImportedInvoiceError):
                fresh.save()
            with self.subTest(change=change, writes=True), history_writes(), \
                    self.assertRaises(ImportedInvoiceError):
                fresh.save()  # not even the importer edits through save()
        self.assertEqual(Invoice.all_objects.get(pk=inv.pk).status, 'imported')

    def test_every_invoice_action_is_refused(self):
        inv = Invoice.all_objects.get(pk=self.imported.pk)
        with self.assertRaises(ImportedInvoiceError):
            inv.recompute_totals()
        with self.assertRaises(ImportedInvoiceError):
            inv.approve(user=None)
        with self.assertRaises(ImportedInvoiceError):
            inv.create_credit_memo(reason='x')
        with self.assertRaises(ImportedInvoiceError):
            Payment(invoice=inv, amount=Decimal('10.00'), paid_on=date.today()).save()
        with self.assertRaises(ImportedInvoiceError):
            InvoiceLineItem(invoice=inv, description='x', quantity=1, unit_price=1).save()
        with self.assertRaises(ImportedInvoiceError):
            InvoiceViewLink.issue(inv, 'a@b.test')
        with self.assertRaises(ImportedInvoiceError):
            inv.delete()
        self.assertFalse(Payment.objects.filter(invoice_id=inv.pk).exists())
        self.assertFalse(InvoiceLineItem.objects.filter(invoice_id=inv.pk).exists())
        self.assertFalse(Invoice.objects.filter(credits_invoice_id=inv.pk).exists())

    def test_only_the_import_rollback_context_deletes_it(self):
        inv = make_imported(self.org, sid='1302', number='INV-78')
        with history_writes():
            inv.delete()
        self.assertFalse(Invoice.all_objects.filter(pk=inv.pk).exists())

    def test_database_constraint_keeps_history_out_of_billing(self):
        for update in ({'status': 'paid'}, {'status': 'void'}, {'accounting_external_id': 'QBO-1'},
                       {'pushed_to_accounting_at': timezone.now()}, {'sent_at': timezone.now()},
                       {'is_credit_memo': True}, {'import_key': None}):
            with self.subTest(update=update), self.assertRaises(IntegrityError), transaction.atomic():
                Invoice.all_objects.filter(pk=self.imported.pk).update(**update)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Invoice.objects.create(organization=self.org, client_org=self.org, title='x', status='imported',
                                   invoice_date=date.today())

    def test_replay_cannot_duplicate_and_numbers_never_collide(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_imported(self.org)  # same customer, source and source id
        self.assertTrue(self.imported.invoice_number.startswith('IMP-'))
        self.assertEqual(self.imported.import_source_number, 'INV-77')
        native = Invoice.objects.create(organization=self.org, client_org=self.org, title='Native',
                                        invoice_date=date.today())
        self.assertEqual(native.invoice_number, f'INV-{timezone.localdate().year}-00001')
        # The same source id for another customer is a different invoice.
        self.assertNotEqual(make_imported(self.other).pk, self.imported.pk)


class ImportedInvoiceSideEffectTests(_Base):
    """Never sent, reminded, dunned, pushed or counted in AR / revenue."""

    def test_never_emailed_or_reminded(self):
        from psa.pdf import email_invoice
        with self.assertRaises(ImportedInvoiceError):
            email_invoice(self.imported, recipient='ap@bluebird.test')
        self.assertEqual(mail.outbox, [])
        from core.customer_ops import overdue_invoices
        self.assertFalse(overdue_invoices(self.org).filter(pk=self.imported.pk).exists())

    def test_never_pushed_to_accounting(self):
        from integrations.services import accounting_queue
        from integrations.services.invoice_push import push_invoice_safely
        conn = mock.Mock(organization=self.org, pk=1)
        with self.assertRaises(ImportedInvoiceError):
            accounting_queue.enqueue('push_invoice', conn, event_key='push:x', invoice=self.imported)
        provider = mock.Mock()
        with self.assertRaises(ImportedInvoiceError):
            push_invoice_safely(self.imported, conn, provider)
        provider.push_invoice.assert_not_called()

    def test_late_fees_never_touch_it(self):
        from django.core.management import call_command

        from psa.models import Charge
        call_command('psa_apply_late_fees', verbosity=0)
        self.assertFalse(Charge.objects.filter(client_org=self.org).exists())
        self.assertEqual(Invoice.all_objects.get(pk=self.imported.pk).status, 'imported')

    def test_not_counted_in_balance_aging_or_revenue(self):
        bal = get_psa_balance(self.org)
        self.assertEqual(Decimal(bal['outstanding']), Decimal(0))
        self.assertTrue(all(Decimal(v) == 0 for v in bal['aging'].values()), bal['aging'])
        from reports.financials import billed_revenue
        from reports.queries import revenue_by_client
        start, end = date.today() - timedelta(days=3650), date.today()
        self.assertEqual(billed_revenue(start, end).amount, Decimal(0))
        self.assertEqual(revenue_by_client(start, end), [])

    def test_imported_history_reaches_no_dashboard_widget(self):
        from reports.widget_sources import revenue_this_period
        self.assertEqual(revenue_this_period({'days': 3650})['value'], '$0')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ImportedInvoiceViewTests(_Base):

    def setUp(self):
        self.user = _make_msp_tech(User.objects.create_superuser('hist-admin', 'h@msp.test', 'pw'))
        self.c = Client()
        self.c.force_login(self.user)
        self.use_org(self.org)

    def use_org(self, org):
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = org.pk
        s.save()

    def test_list_shows_it_only_in_the_labelled_history_section(self):
        r = self.c.get('/psa/invoices/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.imported, list(r.context['invoices']))
        self.assertEqual(r.context['imported']['rows'], [self.imported])
        self.assertContains(r, 'Imported history')
        self.assertContains(r, 'not sent, reminded, pushed to accounting or counted in revenue')
        r = self.c.get('/psa/invoices/', {'status': 'sent'})
        self.assertIsNone(r.context['imported'])

    def test_detail_is_read_only(self):
        r = self.c.get(f'/psa/invoices/{self.imported.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, 'psa/imported_invoice_detail.html')
        self.assertContains(r, 'Imported history')
        self.assertContains(r, 'INV-77')
        for action in ('/edit/', '/push/', '/email/', '/payment/', '/credit-memo/', '/approve/'):
            self.assertNotContains(r, f'/psa/invoices/{self.imported.pk}{action}')

    def test_every_action_url_refuses_it(self):
        pk = self.imported.pk
        for url in ('edit/', 'pdf/'):
            self.assertEqual(self.c.get(f'/psa/invoices/{pk}/{url}').status_code, 404, url)
        for url, data in (('edit/', {'title': 'x', 'status': 'void'}), ('payment/', {'amount': '10', 'paid_on': '2026-12-01'}),
                          ('push/', {}), ('email/', {'recipient': 'a@b.test'}), ('credit-memo/', {}),
                          ('approve/', {}), ('request-approval/', {})):
            self.assertIn(self.c.post(f'/psa/invoices/{pk}/{url}', data).status_code, (403, 404), url)
        inv = Invoice.all_objects.get(pk=pk)
        self.assertEqual((inv.status, inv.title, inv.amount_paid), ('imported', self.imported.title, Decimal('0.00')))
        self.assertEqual(mail.outbox, [])

    def test_client_account_shows_a_separate_section_and_no_balance(self):
        r = self.c.get(f'/psa/clients/{self.org.pk}/account/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.imported, list(r.context['invoices']))
        self.assertEqual(r.context['imported']['rows'], [self.imported])
        self.assertEqual(Decimal(r.context['summary']['outstanding']), Decimal(0))
        self.assertContains(r, 'Imported history')

    def test_another_customer_never_sees_it(self):
        self.use_org(self.other)
        self.assertEqual(self.c.get(f'/psa/invoices/{self.imported.pk}/').status_code, 404)
        r = self.c.get('/psa/invoices/')
        self.assertEqual(r.context['imported']['count'], 0)
        self.assertNotContains(r, 'INV-77')
