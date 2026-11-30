"""No-sign-in invoice links (roadmap 65.15): psa.InvoiceViewLink,
psa.pdf.email_invoice(public_link=True) and the portal invoice_public page."""
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from core.models import Organization
from psa.models import DocumentView, Invoice, InvoiceLineItem, InvoiceViewLink

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech

BROWSER = {
    'HTTP_USER_AGENT': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                       'Chrome/131.0 Safari/537.36',
    'HTTP_ACCEPT_LANGUAGE': 'en-US,en;q=0.9',
    'HTTP_SEC_FETCH_MODE': 'cors',
    'HTTP_SEC_FETCH_SITE': 'same-origin',
}
LINK = re.compile(r'/portal/invoice/([A-Za-z0-9_\-]+)/')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class InvoiceViewLinkTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        cache.clear()
        mail.outbox = []
        self.org = Organization.objects.create(name='Acme', slug='il-acme')
        self.owner = _make_msp_tech(User.objects.create_superuser('il-owner', 'owner@msp.test', 'pw'))
        self.inv = Invoice.objects.create(organization=self.org, client_org=self.org, title='Managed services',
                                          invoice_date=date.today(), status='sent', currency='USD')
        InvoiceLineItem.objects.create(invoice=self.inv, description='Monthly support', quantity=1,
                                       unit_price=Decimal('100'))
        self.inv.recompute_totals()

    def send(self, public=True, to='lead@prospect.test'):
        from psa.pdf import email_invoice
        req = RequestFactory().post('/x/')
        req.user = self.owner
        self.assertTrue(email_invoice(self.inv, recipient=to, request=req, public_link=public))
        m = LINK.search(mail.outbox[-1].body)
        return m.group(1) if m else None

    def test_off_by_default(self):
        self.assertIsNone(self.send(public=False))
        self.assertFalse(InvoiceViewLink.objects.exists())
        self.assertIn('customer portal sign-in', mail.outbox[-1].body)

    def test_link_opens_read_only_page_and_pdf(self):
        tok = self.send()
        link = InvoiceViewLink.objects.get()
        self.assertEqual(link.token_hash, InvoiceViewLink.hash_token(tok))
        self.assertEqual((link.email, link.created_by), ('lead@prospect.test', self.owner))
        self.assertAlmostEqual((link.expires_at - link.created_at).days, InvoiceViewLink.LIFETIME_DAYS)
        r = Client(**BROWSER).get(f'/portal/invoice/{tok}/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Monthly support')
        self.assertNotContains(r, 'Pay now')
        self.assertNotContains(r, '/portal/billing/')
        self.assertEqual(r['Referrer-Policy'], 'no-referrer')
        self.assertIn('no-store', r['Cache-Control'])
        pdf = Client(**BROWSER).get(f'/portal/invoice/{tok}/pdf/')
        self.assertEqual((pdf.status_code, pdf['Content-Type']), (200, 'application/pdf'))

    def test_view_is_recorded_for_the_recipient(self):
        tok = self.send()
        cl = Client(**BROWSER)
        page = cl.get(f'/portal/invoice/{tok}/')
        cl.post(f'/portal/invoice/{tok}/seen/', {'nonce': page.context['view_nonce'], 'interacted': '1'})
        row = DocumentView.objects.get(doc_type='invoice', object_id=self.inv.pk)
        self.assertIn('lead@prospect.test', row.viewer_label)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.view_count, 1)

    def test_expired_revoked_void_and_unknown_links_404(self):
        tok = self.send()
        cases = [
            ('expired', lambda: InvoiceViewLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))),
            ('revoked', lambda: InvoiceViewLink.objects.update(revoked_at=timezone.now(),
                                                               expires_at=timezone.now() + timedelta(days=1))),
            ('void', lambda: (InvoiceViewLink.objects.update(revoked_at=None),
                              Invoice.objects.filter(pk=self.inv.pk).update(status='void'))),
        ]
        for name, apply in cases:
            with self.subTest(name):
                apply()
                self.assertEqual(Client(**BROWSER).get(f'/portal/invoice/{tok}/').status_code, 404)
                self.assertEqual(Client(**BROWSER).get(f'/portal/invoice/{tok}/pdf/').status_code, 404)
        self.assertEqual(Client(**BROWSER).get('/portal/invoice/nope/').status_code, 404)

    def test_failed_send_revokes_the_link(self):
        from psa.pdf import email_invoice
        req = RequestFactory().post('/x/')
        req.user = self.owner
        with mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('smtp down')):
            with self.assertRaises(OSError):
                email_invoice(self.inv, recipient='lead@prospect.test', request=req, public_link=True)
        self.assertIsNotNone(InvoiceViewLink.objects.get().revoked_at)

    def test_staff_form_checkbox(self):
        c = Client()
        c.force_login(self.owner)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        page = c.get(f'/psa/invoices/{self.inv.pk}/')
        self.assertContains(page, 'name="public_link"')
        c.post(f'/psa/invoices/{self.inv.pk}/email/', {'recipient': 'lead@prospect.test', 'public_link': 'on'})
        self.assertEqual(InvoiceViewLink.objects.filter(email='lead@prospect.test').count(), 1)
