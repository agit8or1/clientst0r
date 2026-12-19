"""153.13 (OPT-010): the invoice list pages through every invoice; it used to
stop at the newest 200 with no way to reach the rest from the list."""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from core.models import Organization
from psa.models import Invoice
from psa.views.invoices import INVOICE_PAGE_SIZE

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class InvoiceListPageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Pages Inv', slug='pages-inv')
        cls.owner = _make_msp_tech(User.objects.create_superuser('inv-pages', 'ip@msp.test', 'pw'))
        today = date.today()
        Invoice.objects.bulk_create([
            Invoice(organization=cls.org, client_org=cls.org, title=f'Inv {i:03d}', invoice_number=f'P-{i:03d}',
                    invoice_date=today - timedelta(days=i), status='paid' if i % 3 else 'sent', currency='USD')
            for i in range(230)])

    def setUp(self):
        self.c = Client()
        self.c.force_login(self.owner)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()

    def get(self, **params):
        r = self.c.get('/psa/invoices/', params)
        self.assertEqual(r.status_code, 200)
        return r

    def test_every_invoice_is_reachable_newest_first(self):
        seen = []
        pages = (230 + INVOICE_PAGE_SIZE - 1) // INVOICE_PAGE_SIZE
        for page in range(1, pages + 1):
            r = self.get(page=page)
            seen += [inv.title for inv in r.context['invoices']]
        self.assertEqual(seen, [f'Inv {i:03d}' for i in range(230)])     # 200 before
        self.assertContains(r, f'of 230 invoices')

    def test_filters_carry_onto_the_page_links(self):
        r = self.get(status='paid')
        self.assertEqual(r.context['page_obj'].paginator.count, 153)
        self.assertContains(r, 'href="?status=paid&amp;page=2"')
        r = self.get(status='bogus')                     # ignored filter is not carried
        self.assertContains(r, 'href="?page=2"')

    def test_reads_do_not_grow_with_invoices(self):
        self.get()
        with CaptureQueriesContext(connection) as small:
            r = self.get()
        self.assertEqual(len(r.context['invoices']), INVOICE_PAGE_SIZE)
        Invoice.objects.bulk_create([
            Invoice(organization=self.org, client_org=self.org, title=f'More {i}', invoice_number=f'M-{i}',
                    invoice_date=date.today(), currency='USD') for i in range(300)])
        with CaptureQueriesContext(connection) as big:
            self.get()
        self.assertEqual(len(big), len(small))
