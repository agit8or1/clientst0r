"""
Phase 19 v8 (v3.17.326): generic PDF export helper for the analytics
reports.

The four most-used Phase 19 reports (procurement summary, AR aging,
MRR forecast, KPI dashboard) need a one-page printable PDF for
attaching to scheduled-report emails or pasting into a client review
deck. Rather than rewriting the per-report HTML in ReportLab, this
module exposes a small structured-data API: each calling view passes
a `title`, `subtitle`, optional list of `kpis` (label/value cards),
and any number of `tables` (header row + body rows). The renderer
emits a clean letter-size PDF with the same brand colors used by
`psa.pdf` so all PDFs feel like one product.
"""
from __future__ import annotations

import io
from typing import Any, Mapping, Optional, Sequence

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
)


BRAND_PRIMARY = colors.HexColor('#2c3e50')
BRAND_ACCENT = colors.HexColor('#3498db')
BRAND_MUTED = colors.HexColor('#7f8c8d')
BRAND_WARN = colors.HexColor('#e67e22')


def _styles():
    base = getSampleStyleSheet()
    return {
        'title': ParagraphStyle(
            'rep_title', parent=base['Heading1'], fontSize=18,
            textColor=BRAND_PRIMARY, leading=22, spaceAfter=6),
        'subtitle': ParagraphStyle(
            'rep_subtitle', parent=base['Normal'], fontSize=10,
            textColor=BRAND_MUTED, leading=12, spaceAfter=10),
        'h2': ParagraphStyle(
            'rep_h2', parent=base['Heading2'], fontSize=12,
            textColor=BRAND_PRIMARY, leading=15, spaceAfter=4),
        'normal': ParagraphStyle(
            'rep_normal', parent=base['Normal'], fontSize=9, leading=12),
        'small': ParagraphStyle(
            'rep_small', parent=base['Normal'], fontSize=8,
            textColor=BRAND_MUTED, leading=10),
        'kpi_label': ParagraphStyle(
            'rep_kpi_label', parent=base['Normal'], fontSize=8,
            textColor=BRAND_MUTED, leading=10),
        'kpi_value': ParagraphStyle(
            'rep_kpi_value', parent=base['Normal'], fontSize=14,
            textColor=BRAND_PRIMARY, leading=16),
    }


def render_pdf(
    *,
    title: str,
    subtitle: str = '',
    kpis: Optional[Sequence[Mapping[str, Any]]] = None,
    tables: Optional[Sequence[Mapping[str, Any]]] = None,
    filename: str = 'report.pdf',
    logos: Optional[Sequence[str]] = None,
    footer: str = '',
):
    """
    Render a structured report as a PDF and return a Django HttpResponse.

    `kpis` is a list of dicts: `[{label, value}, ...]`.
    `tables` is a list of dicts: `[{heading, header_row, body_rows,
        align_right_cols (optional)}, ...]`. `header_row` and each item
    of `body_rows` is a flat list of strings.

    Optional (118.23, backward compatible): per table `paragraphs` (plain
    text shown under the heading), `wrap` (wrap long cell text),
    `cell_colors` ([col, row, background hex, text hex] for coloured
    labels; row 0 is the header when there is one) and `col_widths`
    (inches); `logos` (local image paths shown above the title) and
    `footer` (plain text under the last table). 119.28: per table `chart`
    ({'labels', 'values', 'unit'}) draws a bar chart (see bar_chart) above it.
    """
    from django.http import HttpResponse

    pdf = build_pdf(title=title, subtitle=subtitle, kpis=kpis, tables=tables, logos=logos, footer=footer)
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


def bar_chart(chart, *, width=7.0 * inch, bar_height=14):
    """A horizontal bar chart (ReportLab graphics, vector, no outside asset) of
    `chart` = {'labels': [...], 'values': [...], 'unit': ''}; each bar carries
    its value as text, so the chart never relies on colour alone. None when
    there is nothing to draw. 119.28; usable by any report (`chart` key on a
    table entry of render_pdf / build_pdf)."""
    from reportlab.graphics.charts.barcharts import HorizontalBarChart
    from reportlab.graphics.shapes import Drawing, String
    labels = [str(x) for x in (chart.get('labels') or ())]
    values = []
    for v in (chart.get('values') or ())[:len(labels)]:
        try:
            values.append(max(float(v), 0.0))
        except (TypeError, ValueError):
            values.append(0.0)
    labels = labels[:len(values)]
    if not values:
        return None
    n = len(values)
    left = 2.4 * inch
    height = n * (bar_height + 6) + 24
    d = Drawing(width, height)
    bc = HorizontalBarChart()
    bc.x, bc.y = left, 12
    bc.width, bc.height = width - left - 0.9 * inch, n * (bar_height + 6)
    # Top to bottom in the given order.
    bc.data = [list(reversed(values))]
    bc.categoryAxis.categoryNames = list(reversed([lbl[:38] for lbl in labels]))
    bc.categoryAxis.labels.fontSize = 7.5
    bc.categoryAxis.labels.dx = -4
    bc.categoryAxis.labels.boxAnchor = 'e'
    top = max(values) or 1.0
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueMax = top * 1.15
    bc.valueAxis.visible = False
    bc.bars[0].fillColor = BRAND_ACCENT
    bc.bars[0].strokeColor = None
    bc.barSpacing = 2
    d.add(bc)
    unit = str(chart.get('unit') or '')
    step = bc.height / n
    for i, v in enumerate(reversed(values)):
        x = bc.x + bc.width * (v / (top * 1.15)) + 3
        y = bc.y + step * i + step / 2 - 3
        text = (f'{v:g}' if v != int(v) else f'{int(v)}') + (f' {unit}' if unit else '')
        d.add(String(x, y, text, fontSize=7.5, fillColor=BRAND_PRIMARY))
    return d


def _esc(text):
    from xml.sax.saxutils import escape
    return escape(str(text if text is not None else ''))


def build_pdf(*, title, subtitle='', kpis=None, tables=None, logos=None, footer='', wide=False):
    """The PDF bytes of render_pdf (see there for the arguments); `wide` turns the page."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(letter) if wide else letter,
        leftMargin=0.5 * inch, rightMargin=0.5 * inch,
        topMargin=0.5 * inch, bottomMargin=0.5 * inch,
        title=title,
    )
    s = _styles()

    story = []
    logo_cells = []
    for path in (logos or ()):
        try:
            from reportlab.platypus import Image
            img = Image(path)
            ratio = (img.imageWidth or 1) / float(img.imageHeight or 1)
            img.drawHeight = 0.5 * inch
            img.drawWidth = min(2.2 * inch, 0.5 * inch * ratio)
            logo_cells.append(img)
        except Exception:  # noqa: BLE001 - a missing or unreadable logo never stops the report
            continue
    if logo_cells:
        logo_table = Table([logo_cells])
        logo_table.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'LEFT'), ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
        story.append(logo_table)
        story.append(Spacer(1, 6))
    story.append(Paragraph(_esc(title), s['title']))
    if subtitle:
        story.append(Paragraph(_esc(subtitle), s['subtitle']))

    # KPI cards as a 4-column table
    if kpis:
        kpi_cells = []
        for k in kpis:
            inner = [
                Paragraph(_esc(k.get('label', '')), s['kpi_label']),
                Paragraph(_esc(k.get('value', '')), s['kpi_value']),
            ]
            kpi_cells.append(inner)
        # Pad to a multiple of 4 for clean rows
        while len(kpi_cells) % 4 != 0:
            kpi_cells.append([Paragraph('', s['kpi_label'])])
        rows = [kpi_cells[i:i + 4] for i in range(0, len(kpi_cells), 4)]
        kpi_table = Table(rows, colWidths=[1.75 * inch] * 4)
        kpi_table.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.5, BRAND_MUTED),
            ('INNERGRID', (0, 0), (-1, -1), 0.25, BRAND_MUTED),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        story.append(kpi_table)
        story.append(Spacer(1, 12))

    if tables:
        for t in tables:
            heading = t.get('heading')
            if heading:
                story.append(Paragraph(_esc(heading), s['h2']))
            for para in (t.get('paragraphs') or ()):
                story.append(Paragraph(_esc(para), s['normal']))
                story.append(Spacer(1, 3))
            if t.get('chart'):
                drawing = bar_chart(t['chart'])
                if drawing is not None:
                    story.append(drawing)
                    story.append(Spacer(1, 8))
            header = list(t.get('header_row') or [])
            body = [list(r) for r in (t.get('body_rows') or [])]
            data = [header] + body if header else body
            if not data:
                continue
            if t.get('wrap'):
                start = 1 if header else 0
                # Coloured label cells stay plain text so their text colour applies.
                coloured = {(c[0], c[1]) for c in (t.get('cell_colors') or [])}
                data = data[:start] + [[c if (ci, ri) in coloured else Paragraph(_esc(c), s['normal'])
                                        for ci, c in enumerate(row)]
                                       for ri, row in enumerate(data[start:], start=start)]
            widths = [w * inch for w in t['col_widths']] if t.get('col_widths') else None
            tbl = Table(data, repeatRows=1 if header else 0, colWidths=widths)
            style = [
                ('GRID', (0, 0), (-1, -1), 0.25, BRAND_MUTED),
                ('FONTSIZE', (0, 0), (-1, -1), 8.5),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                ('TOPPADDING', (0, 0), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]
            if header:
                style += [
                    ('BACKGROUND', (0, 0), (-1, 0), BRAND_PRIMARY),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ]
            for col in (t.get('align_right_cols') or []):
                style.append(('ALIGN', (col, 0), (col, -1), 'RIGHT'))
            for col, row, bg, fg in (t.get('cell_colors') or []):
                style.append(('BACKGROUND', (col, row), (col, row), colors.HexColor(bg)))
                style.append(('TEXTCOLOR', (col, row), (col, row), colors.HexColor(fg)))
            tbl.setStyle(TableStyle(style))
            story.append(tbl)
            story.append(Spacer(1, 12))

    if footer:
        story.append(Paragraph(_esc(footer), s['small']))

    doc.build(story)
    buf.seek(0)
    return buf.read()
