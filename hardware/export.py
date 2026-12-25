"""SVG → PNG / PDF without new dependencies (PyMuPDF is already installed).

MuPDF's SVG reader handles paths, text, opacity and ``<use>`` with a
transform, but not gradients, patterns, filters or sized ``<symbol>``
references. Our artwork uses those for shading, so exports go through
``flatten_svg`` first: each gradient becomes its middle stop colour, patterns
become a translucent fill, filters are dropped and symbol instances become
transformed groups. Geometry is untouched, so the exported drawing lines up
with the interactive one.
"""
from __future__ import annotations

import re

_GRADIENTS = tuple((re.compile(rf'<{tag}\s+id="([^"<>]+)"[^<>]*>'), f'</{tag}>')
                   for tag in ('linearGradient', 'radialGradient'))
_STOP_RE = re.compile(r'stop-color="([^"]+)"')
_SYMBOL_RE = re.compile(r'<symbol id="([^"<>]+)" viewBox="0 0 ([\d.]+) ([\d.]+)"[^<>]*>')
_PATTERN_RE = re.compile(r'<pattern\b')
_FILTER_RE = re.compile(r'<filter\b')
_USE_RE = re.compile(r'<use href="#([^"]+)" x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="([\d.]+)"'
                     r'(?: transform="([^"]+)")?/>')


def _replace_elements(svg: str, open_re, close: str, replace) -> str:
    """Replace each element (opening tag to the next ``close``) with ``replace(match, body)``.

    One pass over the text. A single ``<tag...>(.*?)</tag>`` regex rescans the rest of the
    document from every opening tag that is never closed, which is quadratic.
    """
    out, pos = [], 0
    while m := open_re.search(svg, pos):
        end = svg.find(close, m.end())
        if end < 0:
            break
        out += [svg[pos:m.start()], replace(m, svg[m.end():end])]
        pos = end + len(close)
    out.append(svg[pos:])
    return ''.join(out)


def _drop(_match, _body) -> str:
    return ''


def flatten_svg(svg: str) -> str:
    colors = {}

    def grad(m, body):
        stops = _STOP_RE.findall(body)
        if stops:
            colors[m.group(1)] = stops[len(stops) // 2]
        return ''
    for open_re, close in _GRADIENTS:
        svg = _replace_elements(svg, open_re, close, grad)
    for gid, color in colors.items():
        svg = svg.replace(f'url(#{gid})', color)
    svg = re.sub(r'fill="url\(#pBrush\w*\)"', 'fill="none"', svg)
    svg = svg.replace('fill="url(#pVent)"', 'fill="#000000" fill-opacity="0.28"')
    svg = _replace_elements(svg, _PATTERN_RE, '</pattern>', _drop)
    svg = re.sub(r'\sfilter="url\(#[^"]+\)"', '', svg)
    svg = _replace_elements(svg, _FILTER_RE, '</filter>', _drop)

    sizes = {}

    def sym(m, body):
        sid, w, h = m.groups()
        sizes[sid] = (float(w), float(h))
        return f'<g id="{sid}">{body}</g>'
    svg = _replace_elements(svg, _SYMBOL_RE, '</symbol>', sym)

    def use(m):
        sid, x, y, w, h, extra = m.groups()
        if sid not in sizes:
            return m.group(0)
        sw, sh = sizes[sid]
        t = f'translate({x} {y}) scale({float(w) / sw:.6f} {float(h) / sh:.6f})'
        if extra:
            t = f'{extra} {t}'
        return f'<use href="#{sid}" transform="{t}"/>'
    svg = _USE_RE.sub(use, svg)
    # Hit targets are invisible already; drop them from print output.
    svg = re.sub(r'<rect class="hw-hit"[^<>]*/>', '', svg)
    return svg


def _doc(svg: str):
    try:
        import pymupdf as fitz  # PyMuPDF 1.24.3+; the `fitz` name is deprecated
    except ImportError:
        import fitz
    return fitz.open(stream=flatten_svg(svg).encode('utf-8'), filetype='svg')


def svg_to_png(svg: str, dpi: int = 150) -> bytes:
    doc = _doc(svg)
    return doc[0].get_pixmap(dpi=dpi, alpha=False).tobytes('png')


def svg_to_pdf(svg: str) -> bytes:
    doc = _doc(svg)
    return doc.convert_to_pdf()


def file_response(content: bytes | str, fmt: str, filename: str):
    from django.http import HttpResponse
    types = {'svg': 'image/svg+xml', 'png': 'image/png', 'pdf': 'application/pdf'}
    resp = HttpResponse(content, content_type=types[fmt])
    resp['Content-Disposition'] = f'attachment; filename="{filename}.{fmt}"'
    return resp


def export(svg: str, fmt: str, filename: str):
    if fmt == 'svg':
        return file_response(svg, 'svg', filename)
    if fmt == 'png':
        return file_response(svg_to_png(svg), 'png', filename)
    if fmt == 'pdf':
        return file_response(svg_to_pdf(svg), 'pdf', filename)
    from django.http import Http404
    raise Http404('Unknown export format')
