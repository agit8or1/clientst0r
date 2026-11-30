"""Per-recipient quote sign links (roadmap 65.15): psa.QuoteRecipientLink,
psa.pdf.email_quote and the portal sign page."""
import re
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings

from core.models import Organization
from psa.models import DocumentView, Quote, QuoteRecipientLink, QuoteSignature

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech

BROWSER = {
    'HTTP_USER_AGENT': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                       'Chrome/131.0 Safari/537.36',
    'HTTP_ACCEPT_LANGUAGE': 'en-US,en;q=0.9',
    'HTTP_SEC_FETCH_MODE': 'cors',
    'HTTP_SEC_FETCH_SITE': 'same-origin',
}
PNG = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9'
       'awAAAABJRU5ErkJggg==')
LINK = re.compile(r'/portal/quote/([A-Za-z0-9_\-]+)/sign/')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QuoteRecipientLinkTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        cache.clear()
        mail.outbox = []
        self.msp = Organization.objects.create(name='MSP', slug='ql-msp')
        self.cust = Organization.objects.create(name='Acme', slug='ql-acme')
        self.owner = _make_msp_tech(User.objects.create_user('ql-owner', 'owner@msp.test', 'pw'))
        self.quote = Quote.objects.create(organization=self.msp, client_org=self.cust, title='Laptops',
                                          status='sent', created_by=self.owner)

    def send(self, to):
        from psa.pdf import email_quote
        req = RequestFactory().post('/psa/quotes/1/email/')
        req.user = self.owner
        self.assertTrue(email_quote(self.quote, recipient=to, request=req))
        body = mail.outbox[-1].body
        return LINK.search(body).group(1)

    def test_each_recipient_gets_its_own_link_and_only_a_hash_is_stored(self):
        a = self.send('pat@acme.test')
        b = self.send('sam@acme.test')
        self.assertNotEqual(a, b)
        self.assertNotIn(self.quote.customer_token, mail.outbox[0].body)
        links = list(QuoteRecipientLink.objects.order_by('pk'))
        self.assertEqual([l.email for l in links], ['pat@acme.test', 'sam@acme.test'])
        self.assertEqual(links[0].token_hash, QuoteRecipientLink.hash_token(a))
        self.assertNotIn(a, links[0].token_hash)
        self.assertEqual(links[0].created_by, self.owner)
        for tok in (a, b):
            r = Client(**BROWSER).get(f'/portal/quote/{tok}/sign/')
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, self.quote.customer_token)   # the shared link is not revealed
        self.assertEqual(Client(**BROWSER).get(f'/portal/quote/{self.quote.customer_token}/sign/').status_code, 200)

    def test_views_are_recorded_per_recipient(self):
        a = self.send('pat@acme.test')
        cl = Client(**BROWSER)
        page = cl.get(f'/portal/quote/{a}/sign/')
        self.assertContains(page, f'/portal/quote/{a}/seen/')
        cl.post(f'/portal/quote/{a}/seen/', {'nonce': page.context['view_nonce'], 'interacted': '1'})
        row = DocumentView.objects.get(doc_type='quote', object_id=self.quote.pk)
        link = QuoteRecipientLink.objects.get()
        self.assertEqual(row.viewer_key, f'recipient:{link.pk}')
        self.assertIn('pat@acme.test', row.viewer_label)

    def test_signature_records_the_link(self):
        a = self.send('pat@acme.test')
        cl = Client(**BROWSER)
        page = cl.get(f'/portal/quote/{a}/sign/')
        with mock.patch('psa.pdf.render_quote_pdf', return_value=b'%PDF'):
            cl.post(f'/portal/quote/{a}/sign/', {
                'signed_by_name': 'Pat', 'signed_by_email': 'pat@acme.test', 'signature_data': PNG,
                'content_hash': page.context['content_hash']})
        sig = QuoteSignature.objects.get(quote=self.quote)
        self.assertEqual(sig.recipient_link.email, 'pat@acme.test')

    def test_revoked_and_unknown_links_404(self):
        a = self.send('pat@acme.test')
        QuoteRecipientLink.objects.update(revoked_at=self.quote.created_at)
        self.assertEqual(Client(**BROWSER).get(f'/portal/quote/{a}/sign/').status_code, 404)
        self.assertEqual(Client(**BROWSER).get('/portal/quote/not-a-real-token/sign/').status_code, 404)
        r = Client(**BROWSER).post(f'/portal/quote/{a}/seen/', {'nonce': 'x', 'interacted': '1'})
        self.assertEqual(r.status_code, 204)
        self.assertFalse(DocumentView.objects.exists())

    def test_failed_send_revokes_the_link(self):
        from psa.pdf import email_quote
        req = RequestFactory().post('/x/')
        req.user = self.owner
        with mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('smtp down')):
            with self.assertRaises(OSError):
                email_quote(self.quote, recipient='pat@acme.test', request=req)
        self.assertIsNotNone(QuoteRecipientLink.objects.get().revoked_at)

    def test_no_link_for_a_decided_quote(self):
        Quote.objects.filter(pk=self.quote.pk).update(status='accepted')
        self.quote.refresh_from_db()
        from psa.pdf import email_quote
        req = RequestFactory().post('/x/')
        req.user = self.owner
        email_quote(self.quote, recipient='pat@acme.test', request=req)
        self.assertFalse(QuoteRecipientLink.objects.exists())
        self.assertIsNone(LINK.search(mail.outbox[-1].body))
