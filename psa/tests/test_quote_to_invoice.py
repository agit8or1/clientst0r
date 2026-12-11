"""Quote to invoice (roadmap 70.2): psa.quote_invoicing and psa:quote_invoice."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from audit.models import AuditLog
from core.models import Organization
from pricing.models import PriceBook, PriceBookItem
from psa import quote_invoicing as qi
from psa.models import Invoice, Quote, QuoteLineItem, QuoteSignature

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech


def _sign(q):
    QuoteSignature.objects.create(quote=q, signed_by_name='Pat', signed_by_email='pat@acme.test',
                                  signature_data='data:image/png;base64,AA', content_hash=q.content_hash(),
                                  content_json=q.content_json().decode())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QuoteToInvoiceTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme', slug='q2i-acme')
        self.owner = _make_msp_tech(User.objects.create_superuser('q2i-owner', 'o@msp.test', 'pw'))
        book = PriceBook.objects.create(name='Standard')
        self.monthly = PriceBookItem.objects.create(price_book=book, sku='MS-1', name='Managed seat',
                                                    default_price=D('50'), is_recurring=True,
                                                    billing_frequency='monthly')
        self.q = Quote.objects.create(organization=self.org, client_org=self.org, title='Office refresh',
                                      tax_rate=D('0.0500'))
        self.laptop = QuoteLineItem.objects.create(quote=self.q, sort_order=0, description='Laptop',
                                                   quantity=D('2'), unit_price=D('900'), unit_cost=D('700'))
        self.setup_fee = QuoteLineItem.objects.create(quote=self.q, sort_order=1, description='Setup',
                                                      quantity=D('1'), unit_price=D('150'), is_taxable=False)
        self.seat = QuoteLineItem.objects.create(quote=self.q, sort_order=2, description='Managed seats',
                                                 quantity=D('10'), unit_price=D('50'),
                                                 price_book_item=self.monthly)
        self.q.recompute_totals()
        self.q.save()
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_one_off_lines_copied_at_accepted_prices(self):
        inv, created = qi.create_invoice(self.q, self.owner, [self.laptop.pk, self.setup_fee.pk])
        self.assertTrue(created)
        self.assertEqual((inv.status, inv.source_quote, inv.client_org), ('draft', self.q, self.org))
        lines = list(inv.line_items.order_by('sort_order'))
        self.assertEqual([(l.description, l.quantity, l.unit_price, l.source, l.source_id) for l in lines],
                         [('Laptop', D('2'), D('900'), 'quote_line', str(self.laptop.pk)),
                          ('Setup', D('1'), D('150'), 'quote_line', str(self.setup_fee.pk))])
        self.assertEqual(lines[0].unit_cost, D('700'))
        self.assertEqual((inv.subtotal, inv.tax_amount, inv.total), (D('1950.00'), D('90.00'), D('2040.00')))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.Invoice', object_id=inv.pk).exists())

    def test_idempotent(self):
        first, _ = qi.create_invoice(self.q, self.owner, [self.laptop.pk])
        again, created = qi.create_invoice(self.q, self.owner, [self.setup_fee.pk])
        self.assertEqual((again, created), (first, False))
        self.assertEqual(Invoice.objects.filter(source_quote=self.q).count(), 1)
        Invoice.objects.filter(pk=first.pk).update(status='void')
        third, created = qi.create_invoice(self.q, self.owner, [self.setup_fee.pk])
        self.assertTrue(created)
        self.assertNotEqual(third, first)

    def test_recurring_lines_refused(self):
        with self.assertRaises(qi.QuoteInvoiceError):
            qi.create_invoice(self.q, self.owner, [self.laptop.pk, self.seat.pk])
        self.assertFalse(Invoice.objects.exists())

    def test_foreign_or_empty_line_ids_refused(self):
        other = Quote.objects.create(organization=self.org, client_org=self.org, title='Other')
        stray = QuoteLineItem.objects.create(quote=other, description='X', quantity=1, unit_price=D('1'))
        for ids in ([], [stray.pk], ['abc'], [self.laptop.pk, stray.pk]):
            with self.subTest(ids=ids), self.assertRaises(qi.QuoteInvoiceError):
                qi.create_invoice(self.q, self.owner, ids)
        self.assertFalse(Invoice.objects.exists())

    def test_unaccepted_or_changed_quote_refused(self):
        q2 = Quote.objects.create(organization=self.org, client_org=self.org, title='Draft one')
        QuoteLineItem.objects.create(quote=q2, description='Thing', quantity=1, unit_price=D('10'))
        with self.assertRaises(qi.QuoteInvoiceError):
            qi.create_invoice(q2, self.owner, list(q2.line_items.values_list('pk', flat=True)))
        # Signature no longer matches the content (changed after signing).
        Quote.objects.filter(pk=self.q.pk).update(title='Changed after signing')
        self.q.refresh_from_db()
        self.assertIn('changed', qi.refusal(self.q))
        with self.assertRaises(qi.QuoteInvoiceError):
            qi.create_invoice(self.q, self.owner, [self.laptop.pk])

    def test_view_get_and_post(self):
        c = self.client_for(self.owner)
        page = c.get(f'/psa/quotes/{self.q.pk}/invoice/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'value="{self.laptop.pk}"')
        self.assertNotContains(page, f'value="{self.seat.pk}"')
        self.assertContains(page, 'Recurring — billed through a contract')
        r = c.post(f'/psa/quotes/{self.q.pk}/invoice/', {'line': [self.laptop.pk]})
        inv = Invoice.objects.get(source_quote=self.q)
        self.assertRedirects(r, f'/psa/invoices/{inv.pk}/', fetch_redirect_response=False)
        detail = c.get(f'/psa/quotes/{self.q.pk}/')
        self.assertContains(detail, inv.invoice_number)
        # Reopening the page goes to the invoice already made.
        self.assertRedirects(c.get(f'/psa/quotes/{self.q.pk}/invoice/'), f'/psa/invoices/{inv.pk}/',
                             fetch_redirect_response=False)

    def test_view_needs_billing_permission(self):
        plain = User.objects.create_user('q2i-plain', 'p@msp.test', 'pw')
        _make_msp_tech(plain, explicit_role=False)   # no billing grant
        r = self.client_for(plain).post(f'/psa/quotes/{self.q.pk}/invoice/', {'line': [self.laptop.pk]})
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(Invoice.objects.exists())
