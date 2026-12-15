"""Inline styles only shrink (roadmap 117.74; scripts/security/inline_styles.py).

style-src keeps 'unsafe-inline' until no page needs inline styles. Page CSS moved out of <style> blocks lives in
static/css/pages/ and is linked with {% static %}; these ceilings stop new inline styles from being added while
the rest is moved.
"""
import re
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
sys.path.insert(0, str(ROOT / 'scripts' / 'security'))
import inline_styles  # noqa: E402

MAX_STYLE_BLOCKS = 33
MAX_STYLE_ATTRIBUTES = 223


class InlineStyleRatchetTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.res = inline_styles.scan(ROOT)

    def test_style_blocks_do_not_grow(self):
        blocks = self.res['blocks']
        self.assertLessEqual(len(blocks), MAX_STYLE_BLOCKS,
                             'move page CSS to static/css/pages/<template>.css instead of a <style> block:\n' +
                             '\n'.join(b[0] for b in blocks))

    def test_style_attributes_do_not_grow(self):
        total = sum(self.res['attrs'].values())
        self.assertLessEqual(total, MAX_STYLE_ATTRIBUTES, 'use a class (static/css/ui.css) instead of style=""')

    def test_every_page_stylesheet_is_linked_from_its_template(self):
        pages = sorted((ROOT / 'static' / 'css' / 'pages').glob('*.css'))
        self.assertGreaterEqual(len(pages), 72)
        linked = set()
        for base in inline_styles.template_dirs(ROOT):
            for p in base.rglob('*.html'):
                linked.update(re.findall(r"\{% static 'css/pages/([^']+\.css)' %\}", p.read_text(errors='ignore')))
        self.assertEqual([p.name for p in pages if p.name not in linked], [])
        missing = sorted(n for n in linked if not (ROOT / 'static' / 'css' / 'pages' / n).is_file())
        self.assertEqual(missing, [])

    def test_templates_that_link_page_css_load_static(self):
        for base in inline_styles.template_dirs(ROOT):
            for p in base.rglob('*.html'):
                text = p.read_text(errors='ignore')
                if "{% static 'css/pages/" in text:
                    self.assertRegex(text, r'\{%\s*load\b[^%]*\bstatic\b', str(p))

    def test_policy_still_documents_why_unsafe_inline_stays(self):
        from django.utils.csp import CSP
        self.assertIn(CSP.UNSAFE_INLINE, settings.CSP_POLICY['style-src'])
        self.assertNotIn(CSP.UNSAFE_INLINE, settings.CSP_POLICY['script-src'])
