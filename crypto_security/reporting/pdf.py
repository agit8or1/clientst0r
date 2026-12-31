"""The PDF of a report (158): columns as wide as their words need."""
from __future__ import annotations

from reports.pdf_export import build_pdf
from threat_exposure.report_pdf import _tables

PORTRAIT, LANDSCAPE = 7.5, 10.0
WIDE = 6                         # more columns than this: landscape
CHAR, PADDING = 0.072, 0.16      # inches at 8.5 points
LONGEST_WORD, NATURAL = 24, 45


def _without_empty_columns(header, rows):
    keep = [n for n in range(len(header)) if any(str(row[n]).strip() for row in rows)]
    return [header[n] for n in keep], [[row[n] for n in keep] for row in rows]


def _wish(name, texts):
    """(least, wished) width of one column."""
    words = [word for text in texts for word in text.split()]
    least = max(len(name) * 1.1, min(max(map(len, words), default=1), LONGEST_WORD)) * CHAR + PADDING
    return least, max(least, min(max(map(len, texts), default=0), NATURAL) * CHAR + PADDING)


def _widths(header, rows, room):
    sizes = [_wish(name, [str(row[n]) for row in rows]) for n, name in enumerate(header)]
    least, extra = sum(a for a, _w in sizes), sum(w - a for a, w in sizes)
    if least >= room or not extra:
        return [a * min(1, room / least) for a, _w in sizes]
    return [a + (w - a) * (room - least) / extra for a, w in sizes]


def _fit(tables):
    """Drops empty columns and sets widths. True: turn the page."""
    full = [table for table in tables if table['header_row'] and table['body_rows']]
    for table in full:
        table['header_row'], table['body_rows'] = _without_empty_columns(table['header_row'], table['body_rows'])
    wide = any(len(table['header_row']) > WIDE for table in full)
    for table in full:
        table['col_widths'] = _widths(table['header_row'], table['body_rows'], LANDSCAPE if wide else PORTRAIT)
    return wide


def render(content, *, msp_name='', logos=None):
    meta, tables = content['meta'], _tables(content)
    wide = _fit(tables)
    parts = [meta['customer'], meta['period'], f'prepared by {msp_name}' if msp_name else '']
    return build_pdf(title=meta['title'], subtitle=' · '.join(part for part in parts if part), tables=tables, logos=logos,
                     footer=f'{meta["notice"]} Made on {meta["generated_at"]}.', wide=wide)
