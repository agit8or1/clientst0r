"""Inline styles only shrink (roadmap 117.74; scripts/security/inline_styles.py).

style-src keeps 'unsafe-inline' until no page needs inline styles. Page CSS moved out of <style> blocks lives in
static/css/pages/ and is linked with {% static %}; style attributes became classes (static/css/utilities.css) or
data-ui-* attributes that static/js/csp-events.js applies through the CSSOM. These ceilings stop new inline styles
from being added while the rest is moved.
"""
import re
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
sys.path.insert(0, str(ROOT / 'scripts' / 'security'))
import inline_styles  # noqa: E402

MAX_STYLE_BLOCKS = 13
MAX_STYLE_ATTRIBUTES = 0
MAX_SCRIPT_STYLE_ATTRIBUTES = 0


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

    def test_scripts_do_not_write_style_attributes(self):
        self.assertLessEqual(sum(self.res['js'].values()), MAX_SCRIPT_STYLE_ATTRIBUTES,
                             'use a class or a data-ui-* attribute (static/js/csp-events.js), or set element.style: '
                             + ', '.join(self.res['js']))

    def test_scanner_counts_script_style_attributes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / 'static' / 'js'
            js.mkdir(parents=True)
            (js / 'a.js').write_text(
                'el.innerHTML = \'<b style="color:red">x</b>\';\n'
                '// a comment: style="x"\n'
                "el.setAttribute('style', 'color:red');\n"
                "el.style.color = 'red';\n")
            self.assertEqual(inline_styles.scan_js(Path(tmp)), {'static/js/a.js': 2})

    def test_utility_classes_used_are_defined(self):
        css = (ROOT / 'static' / 'css' / 'utilities.css').read_text()
        defined = set(re.findall(r'^\.(u-[\w-]+) ', css, re.M))
        files = [p for base in inline_styles.template_dirs(ROOT) for p in base.rglob('*.html')]
        files += list((ROOT / 'static' / 'js').rglob('*.js'))
        missing = set()
        for p in files:
            for cls in re.findall(r'class\s*=\s*["\'][^"\']*', p.read_text(errors='ignore')):
                missing.update(c for c in re.findall(r'(?<![\w-])(u-[a-z][\w-]*)', cls) if c not in defined)
        self.assertEqual(sorted(missing), [])

    def test_data_ui_attributes_used_are_handled_by_csp_events(self):
        js = (ROOT / 'static' / 'js' / 'csp-events.js').read_text()
        handled = set(re.findall(r"'(data-ui-[a-z-]+)'", js)) | {'data-ui-vars', 'data-ui-url', 'data-ui-url-var',
                                                                'data-ui-hidden', 'data-ui-bg-image'}
        used = set()
        for base in inline_styles.template_dirs(ROOT):
            for p in base.rglob('*.html'):
                used.update(re.findall(r'\s(data-ui-[a-z-]+)=?', p.read_text(errors='ignore')))
        self.assertEqual(sorted(used - handled), [])

    def test_shell_templates_load_utilities_and_the_style_hook(self):
        for name in ('base.html', 'portal/base.html', 'portal/public_base.html', 'portal/auth/_base.html',
                     'office/editor.html', 'two_factor/_base_focus.html'):
            text = (ROOT / 'templates' / name).read_text()
            self.assertIn("css/utilities.css", text, name)
            self.assertIn("js/csp-events.js", text, name)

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

    def test_policy_style_rules(self):
        """<style> elements need the nonce (style-src-elem, 117.74); style=""
        attributes stay allowed (style-src-attr); style-src is the CSP2
        fallback and must not carry a nonce (it would switch 'unsafe-inline'
        off there)."""
        from django.utils.csp import CSP
        policy = settings.CSP_POLICY
        self.assertEqual(policy['style-src-elem'], [CSP.SELF, CSP.NONCE])
        self.assertEqual(policy['style-src-attr'], [CSP.UNSAFE_INLINE])
        self.assertIn(CSP.UNSAFE_INLINE, policy['style-src'])
        self.assertNotIn(CSP.NONCE, policy['style-src'])
        self.assertNotIn(CSP.UNSAFE_INLINE, policy['script-src'])

    def test_every_template_style_block_carries_the_nonce(self):
        self.assertEqual(self.res['unnonced'], [],
                         'add nonce="{{ csp_nonce }}" to the <style> element (style-src-elem, 117.74)')

    def test_scanner_finds_a_style_block_without_nonce(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp) / 'templates'
            t.mkdir()
            (t / 'a.html').write_text('<style>a{}</style><style nonce="{{ csp_nonce }}">b{}</style>'
                                      '<style nonce="x">c{}</style>')
            self.assertEqual(inline_styles.scan(Path(tmp))['unnonced'], ['templates/a.html', 'templates/a.html'])

    def test_build_status_pages_have_no_inline_style_and_nonce_their_blocks(self):
        src = (ROOT / 'core' / 'views' / 'mobile.py').read_text()
        self.assertNotRegex(src, r'(?<![\w.-])style\s*=\s*"')
        blocks = re.findall(r'<style\b[^>]*>', src)
        self.assertTrue(blocks)
        self.assertEqual([b for b in blocks if b not in ('<style nonce="{csp_nonce}">',
                                                         '<style nonce="__CSP_NONCE__">')], [])


class StyleElementPolicyTests(SimpleTestCase):
    """The header the middleware sends for <style> elements (117.74)."""

    def _header(self, path, used_nonce=True, response=None):
        from django.http import HttpResponse
        from django.test import RequestFactory
        from django.utils.csp import LazyNonce
        from core.csp_middleware import build_csp_header
        req = RequestFactory().get(path)
        req._csp_nonce = LazyNonce()
        if used_nonce:
            str(req._csp_nonce)
        _, value, _ = build_csp_header(req, response or HttpResponse())
        directives = {d.split()[0]: d.split()[1:] for d in value.split('; ') if d}
        return req, directives

    def test_app_pages_need_the_nonce_for_style_elements(self):
        req, d = self._header('/core/dashboard/')
        self.assertEqual(d['style-src-elem'], ["'self'", f"'nonce-{req._csp_nonce}'"])
        self.assertEqual(d['style-src-attr'], ["'unsafe-inline'"])

    def test_page_without_nonce_allows_no_inline_style_element(self):
        _, d = self._header('/core/dashboard/', used_nonce=False)
        self.assertEqual(d['style-src-elem'], ["'self'"])

    def test_django_admin_and_browsable_api_keep_inline_style_elements(self):
        from django.http import HttpResponse
        _, d = self._header('/admin/accounts/')
        self.assertEqual(d['style-src-elem'], ["'self'", "'unsafe-inline'"])
        resp = HttpResponse()
        resp.accepted_renderer = type('R', (), {'format': 'api'})()
        _, d = self._header('/api/assets/', response=resp)
        self.assertEqual(d['style-src-elem'], ["'self'", "'unsafe-inline'"])

    def test_maintenance_page_style_carries_the_request_nonce(self):
        from django.test import RequestFactory
        from django.utils.csp import LazyNonce
        from core import maintenance
        req = RequestFactory().get('/core/dashboard/')
        req._csp_nonce = LazyNonce()
        body = maintenance.maintenance_response(req, {'target_version': '1'}).content.decode()
        self.assertIn(f'<style nonce="{req._csp_nonce}">', body)
