"""PDF of a Threat & Exposure report (118.23) through the existing ReportLab
helper reports.pdf_export.build_pdf. The content is the frozen JSON of a
ThreatReport (threat_exposure.report_builder), already stripped for the
viewer; risk bands are coloured cells that always carry their text label."""
from __future__ import annotations

from .report_builder import BAND_PRINT_COLORS, cell_text

DIR_LABEL = {'improved': 'improvement', 'deteriorated': 'deterioration', 'unchanged': ''}


def _row(cells, row_index, colors_out):
    out = []
    for col, cell in enumerate(cells):
        if isinstance(cell, dict) and cell.get('band') in BAND_PRINT_COLORS:
            bg, fg = BAND_PRINT_COLORS[cell['band']]
            colors_out.append([col, row_index, bg, fg])
        out.append(cell_text(cell))
    return out


def _tables(content):
    tables = []
    for s in content.get('sections') or ():
        paragraphs = [p for p in [s.get('intro')] + list(s.get('paragraphs') or ()) if p]
        if s.get('empty'):
            paragraphs.append(s['empty'])
        first = {'heading': s.get('title'), 'paragraphs': paragraphs, 'header_row': [], 'body_rows': [],
                 'wrap': False}
        kv_colors = []
        kv_rows = [_row([label, value], i, kv_colors) for i, (label, value) in enumerate(s.get('kv') or ())]
        if kv_rows:
            first.update(body_rows=kv_rows, cell_colors=kv_colors, col_widths=[2.6, 4.9], wrap=True)
        tables.append(first)
        bars = s.get('bars') or ()
        if bars:
            bar_colors = []
            rows = [_row([b['label'], {'t': (f'{b["value"]} · ' if b.get('value') is not None else '')
                                           + b.get('band_label', ''), 'band': b.get('band')}], i + 1, bar_colors)
                    for i, b in enumerate(bars)]
            tables.append({'heading': '', 'header_row': ['Area', 'Risk'], 'body_rows': rows,
                           'cell_colors': bar_colors, 'col_widths': [4.5, 3.0]})
        for ch in s.get('charts') or ():   # 119.28: a bar chart image (reports.pdf_export draws it)
            tables.append({'heading': ch.get('title') or '', 'chart': ch, 'header_row': [], 'body_rows': []})
        for t in s.get('tables') or ():
            header = list(t.get('header') or ())
            offset = 1 if header else 0
            cell_colors = []
            rows = [_row(r, i + offset, cell_colors) for i, r in enumerate(t.get('rows') or ())]
            entry = {'heading': t.get('heading') or '', 'header_row': header, 'body_rows': rows,
                     'cell_colors': cell_colors, 'wrap': True, 'paragraphs': []}
            if not rows:
                entry['paragraphs'] = [t.get('empty') or 'None.']
                entry['header_row'] = []
            tables.append(entry)
    ai = content.get('ai')
    if ai:
        tables.append({'heading': f'{ai.get("kind_label", "Narrative")} (AI-drafted, reviewed by staff)',
                       'paragraphs': [p for p in (ai.get('text') or '').split('\n') if p.strip()],
                       'header_row': [], 'body_rows': []})
    return tables


def render(content, *, msp_name='', logos=None):
    """PDF bytes."""
    from reports.pdf_export import build_pdf
    meta = content.get('meta') or {}
    subtitle = f'{meta.get("customer", "")} · reporting period {meta.get("period_start")} to {meta.get("period_end")}'
    if msp_name:
        subtitle = f'{subtitle} · prepared by {msp_name}'
    footer = (f'{meta.get("direction_note", "")} Generated {meta.get("generated_at", "")}.'
              + (' Internal technical report: not for distribution to the customer.'
                 if meta.get('audience') == 'internal' else ''))
    return build_pdf(title=meta.get('title') or 'Security & Risk Assessment', subtitle=subtitle, kpis=None,
                     tables=_tables(content), logos=logos, footer=footer)
