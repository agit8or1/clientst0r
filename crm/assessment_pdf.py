"""Printable PDF of an assessment report (customer-safe unless staff and cost-permitted)."""
import io
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table


def _p(text, style):
    return Paragraph(escape(str(text or '')), style)


def render_summary_pdf(summary):
    """`summary` comes from assessment_services.customer_summary: no cost or margin fields exist in it."""
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, title=summary['title'])
    out = [_p(summary['title'], st['Title']), _p(f"Prepared for {summary['client']}", st['Normal']), Spacer(1, 12)]
    out.append(_p('Findings and recommendations', st['Heading2']))
    for f in summary['findings']:
        out.append(_p(f"[{f['severity'].upper()}] {f['title']}", st['Heading4']))
        for text in (f['detail'], f['recommendation']):
            if text:
                out.append(_p(text, st['Normal']))
    if summary['lines']:
        out += [Spacer(1, 12), _p('Proposed services', st['Heading2'])]
        rows = [['Service', 'Qty', 'Unit price', 'Total']] + [
            [ln['description'], str(ln['quantity']),
             '' if ln['unit_price'] is None else f"{ln['unit_price']:.2f}",
             'To be quoted' if ln['line_total'] is None else f"{ln['line_total']:.2f}"]
            for ln in summary['lines']]
        out.append(Table(rows))
        out.append(_p(f"Estimated total: {summary['total']:.2f}", st['Normal']))
    doc.build(out)
    return buf.getvalue()
