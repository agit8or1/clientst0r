"""In-app notices when a customer first opens a quote or invoice (roadmap
65.15): psa.DocumentViewNotice, psa.doc_views.notify_owner, the
psa:doc_view_notices page and the top-bar bell source."""
from datetime import date

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core import notifications
from core.models import Organization
from psa import doc_views
from psa.models import DocumentViewNotice, Invoice, Quote

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DocViewNoticeTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        cache.clear()
        mail.outbox = []
        self.msp = Organization.objects.create(name='MSP', slug='dn-msp')
        self.cust = Organization.objects.create(name='Acme', slug='dn-acme')
        self.owner = _make_msp_tech(User.objects.create_user('dn-owner', 'owner@msp.test', 'pw'))
        self.other = _make_msp_tech(User.objects.create_user('dn-other', 'other@msp.test', 'pw'))
        self.quote = Quote.objects.create(organization=self.msp, client_org=self.cust, title='Laptops',
                                          status='sent', created_by=self.owner)
        self.invoice = Invoice.objects.create(organization=self.msp, client_org=self.cust, title='Services',
                                              invoice_date=date.today(), status='sent', created_by=self.owner)

    def test_first_view_creates_notice_for_owner(self):
        doc_views.notify_owner(self.quote, 'quote', 'Link holder')
        n = DocumentViewNotice.objects.get()
        self.assertEqual((n.user, n.doc_type, n.object_id, n.client_name, n.read_at),
                         (self.owner, 'quote', self.quote.pk, 'Acme', None))
        self.assertEqual(n.number, self.quote.quote_number)

    def test_notice_even_when_email_is_off(self):
        self.owner.profile.email_notifications = False
        self.owner.profile.save()
        doc_views.notify_owner(self.invoice, 'invoice', 'alice@acme.test')
        self.assertEqual(DocumentViewNotice.objects.filter(user=self.owner).count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_no_notice_for_inactive_or_customer_owner(self):
        self.owner.is_active = False
        self.owner.save()
        doc_views.notify_owner(self.quote, 'quote', 'x')
        customer = User.objects.create_user('dn-cust', 'c@acme.test', 'pw')
        self.quote.created_by = customer
        doc_views.notify_owner(self.quote, 'quote', 'x')
        self.assertFalse(DocumentViewNotice.objects.exists())

    def test_page_lists_own_notices_and_marks_read(self):
        doc_views.notify_owner(self.quote, 'quote', 'Link holder')
        DocumentViewNotice.objects.create(user=self.other, doc_type='invoice', object_id=self.invoice.pk,
                                          number='SECRET-1')
        c = _login(self.owner)
        r = c.get('/psa/opened-documents/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'/psa/quotes/{self.quote.pk}/')
        self.assertContains(r, 'Mark all as read')
        self.assertNotContains(r, 'SECRET-1')
        self.assertIsNone(DocumentViewNotice.objects.get(user=self.owner).read_at)   # GET changes nothing
        self.assertEqual(c.post('/psa/opened-documents/').status_code, 302)
        self.assertIsNotNone(DocumentViewNotice.objects.get(user=self.owner).read_at)
        self.assertIsNone(DocumentViewNotice.objects.get(user=self.other).read_at)

    def test_page_refused_for_customer_users(self):
        customer = User.objects.create_user('dn-cust2', 'c2@acme.test', 'pw')
        self.assertIn(_login(customer).get('/psa/opened-documents/').status_code, (302, 403, 404))

    def test_bell_counts_unread(self):
        doc_views.notify_owner(self.quote, 'quote', 'Link holder')
        doc_views.notify_owner(self.invoice, 'invoice', 'alice@acme.test')
        self.assertEqual(notifications._doc_views(self.owner, {'psa_enabled': True}), 2)
        self.assertEqual(notifications._doc_views(self.other, {'psa_enabled': True}), 0)
        self.assertIsNone(notifications._doc_views(self.owner, {'psa_enabled': False}))
        DocumentViewNotice.objects.update(read_at=timezone.now())
        self.assertEqual(notifications._doc_views(self.owner, {'psa_enabled': True}), 0)
