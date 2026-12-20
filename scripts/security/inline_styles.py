#!/usr/bin/env python3
"""Inline styles still in the templates (roadmap 117.74).

The Content Security Policy keeps 'unsafe-inline' in style-src until no web page needs inline styles. This lists
what is left, so the remaining work is visible and can only shrink (core/tests/test_inline_styles.py holds the
ceilings):

    python3 scripts/security/inline_styles.py            # summary + every <style> block left
    python3 scripts/security/inline_styles.py --attrs    # also style="" attributes per template

Scripts are counted too: style="" in HTML that static/js/*.js builds, and setAttribute('style', ...), are
blocked like markup. Setting element.style (the CSSOM) is not, which is what static/js/csp-events.js does for
the .js-hidden class and the data-ui-* attributes that replaced the style attributes with data in them.

Page-specific CSS that used to sit in a <style> block lives in static/css/pages/<template path>.css and is
linked from the template. The blocks left contain template code, belong to pages rendered outside the normal
app shell (the offline, maintenance, lockout and blocked-address pages, printable and exported documents,
public displays, sign-in and signing pages) or are style partials included into other pages; see
docs/security/CSP_INLINE_STYLES.md.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STYLE = re.compile(r'<style\b([^>]*)>(.*?)</style>', re.S | re.I)
NONCE = re.compile(r'\bnonce\s*=\s*["\']\{\{\s*csp_nonce\s*\}\}["\']')
ATTR = re.compile(r'(?<![\w.-])style\s*=\s*["\']')
JS_ATTR = re.compile(r'(?<![\w.-])style\s*=\s*\\?["\']|setAttribute\(\s*["\']style["\']|\.attr\(\s*["\']style["\']\s*,')


def template_dirs(root: Path = ROOT):
    yield root / 'templates'
    for d in sorted(root.iterdir()):
        if d.is_dir() and (d / 'templates').is_dir() and d.name not in ('venv', 'node_modules', 'static_collected'):
            yield d / 'templates'


def scan_js(root: Path = ROOT):
    """{path: count} of style attributes written by the app's own scripts (static/js, not vendored libraries)."""
    out = {}
    for p in sorted((root / 'static' / 'js').rglob('*.js')):
        n = sum(len(JS_ATTR.findall(line)) for line in p.read_text(encoding='utf-8', errors='ignore').splitlines()
                if not line.lstrip().startswith(('*', '//', '/*')))
        if n:
            out[str(p.relative_to(root))] = n
    return out


def scan(root: Path = ROOT):
    """{'blocks': [(path, lines, dynamic)], 'unnonced': [path, ...], 'attrs': {path: count},
    'js': {path: count}}. `unnonced`: <style> blocks without nonce="{{ csp_nonce }}", which the policy's
    style-src-elem blocks (117.74)."""
    blocks, attrs, unnonced = [], {}, []
    for base in template_dirs(root):
        for p in sorted(base.rglob('*.html')):
            text = p.read_text(encoding='utf-8', errors='ignore')
            rel = str(p.relative_to(root))
            for m in STYLE.finditer(text):
                body = m.group(2)
                blocks.append((rel, len(body.strip().splitlines()), '{{' in body or '{%' in body))
                if not NONCE.search(m.group(1)):
                    unnonced.append(rel)
            n = len(ATTR.findall(text))
            if n:
                attrs[rel] = n
    return {'blocks': blocks, 'unnonced': unnonced, 'attrs': attrs, 'js': scan_js(root)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--attrs', action='store_true', help='list style="" attributes per template')
    args = ap.parse_args(argv)
    res = scan()
    print(f"<style> blocks: {len(res['blocks'])} in {len({b[0] for b in res['blocks']})} templates; "
          f"style attributes: {sum(res['attrs'].values())} in {len(res['attrs'])} templates; "
          f"in scripts: {sum(res['js'].values())}; <style> blocks without the CSP nonce: {len(res['unnonced'])}")
    for path, lines, dynamic in res['blocks']:
        print(f"  {path} ({lines} lines{', template code' if dynamic else ''})")
    if args.attrs:
        for path, n in sorted({**res['attrs'], **res['js']}.items(), key=lambda kv: -kv[1]):
            print(f'  {n:4d}  {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
