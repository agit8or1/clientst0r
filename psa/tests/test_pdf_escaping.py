"""117.179: stored text is text in a PDF. ReportLab's Paragraph reads markup,
so an unescaped <img src> made the server open the address or file it names."""
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from reportlab import platypus
from reportlab.lib import utils as rl_utils

from core.models import Organization
from psa.models import PurchaseOrder, PurchaseOrderLineItem, Quote, QuoteLineItem, QuoteSignature
from psa.pdf import render_quote_pdf
from psa.po_pdf import render_po_pdf

IMG = '<img src="http://127.0.0.1:9/x" width="1" height="1"/>'


class PdfEscapingTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Pdf Co', slug='pdf-co')

    def render(self, build):
        """The PDF, and the plain text of every paragraph in it."""
        texts = []
        real = platypus.Paragraph.__init__

        def init(par, text, *args, **kwargs):
            real(par, text, *args, **kwargs)
            texts.append(par.getPlainText())
        refuse = AssertionError('a file or address was opened')
        with mock.patch.object(rl_utils, 'open_for_read', side_effect=refuse), \
                mock.patch('socket.socket.connect', side_effect=refuse), \
                mock.patch.object(platypus.Paragraph, '__init__', init):
            self.assertTrue(build().startswith(b'%PDF'))
        return '\n'.join(texts)

    def test_accepted_quote(self):
        quote = Quote.objects.create(organization=self.org, client_org=self.org, title=f'Title {IMG}',
                                     description=f'Text {IMG}\nA & B', status='accepted')
        QuoteLineItem.objects.create(quote=quote, description=f'Line {IMG}', quantity=Decimal('1'),
                                     unit_price=Decimal('5'))
        QuoteSignature.objects.create(quote=quote, signed_by_name=f'Name {IMG}', signed_by_email=f'mail {IMG}',
                                      signature_data='data:image/png;base64,AAAA')
        quote.refresh_from_db()
        text = self.render(lambda: render_quote_pdf(quote, sign_url='https://x.test/a?b=1&c="2'))
        for start in ('Title', 'Text', 'Line', 'Name', 'mail'):
            self.assertIn(f'{start} {IMG}', text)
        self.assertIn('A & B', text)

    def test_purchase_order(self):
        order = PurchaseOrder.objects.create(
            organization=self.org, client_org=self.org, title=f'Title {IMG}', vendor_name=f'Vendor {IMG}',
            vendor_address=f'Street {IMG}\nTown', ship_to_name=f'Ship {IMG}', ship_to_address=f'Dock {IMG}',
            notes=f'Notes {IMG}')
        PurchaseOrderLineItem.objects.create(po=order, description=f'Line {IMG}', sku='<b>SKU', quantity=Decimal('1'),
                                             unit_price=Decimal('5'))
        text = self.render(lambda: render_po_pdf(order))
        for start in ('Title', 'Vendor', 'Street', 'Ship', 'Dock', 'Notes', 'Line'):
            self.assertIn(f'{start} {IMG}', text)
        self.assertIn('SKU: <b>SKU', text)

    def test_report_figures(self):
        from reports.pdf_export import build_pdf
        text = self.render(lambda: build_pdf(title='R', kpis=[{'label': f'Label {IMG}', 'value': f'Value {IMG}'}]))
        self.assertIn(f'Label {IMG}', text)
        self.assertIn(f'Value {IMG}', text)
