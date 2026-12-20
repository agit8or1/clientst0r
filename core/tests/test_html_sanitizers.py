"""HTML sanitizers on nh3 (roadmap 117.113).

The corpus (core/tests/html_sanitizer_corpus.json) pins the output of the three sanitizers for 65 inputs:
formatting, the HTML the Quill editor writes, links with every URL trick in the earlier tests, and the usual
script / event-handler / style / foreign-content vectors. Each case also records the bleach 6.4.0 output where it
was different; docs/security/DEPENDENCY_AUDIT.md explains each kind of difference.
"""
import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from contracts.sanitize import clean_html
from docs.models import Document
from psa.email_parsing import sanitize_html

CORPUS = json.loads((Path(__file__).parent / 'html_sanitizer_corpus.json').read_text(encoding='utf-8'))['cases']
REPO = Path(__file__).resolve().parents[2]


def _outputs(value):
    return {
        'contracts': clean_html(value),
        'psa': sanitize_html(value),
        'docs_html': Document(title='t', body=value, content_type='html').render_content(),
        'docs_md': Document(title='t', body=value, content_type='markdown').render_content(),
    }


class SanitizerCorpusTests(SimpleTestCase):
    def test_corpus_outputs_are_unchanged(self):
        for case in CORPUS:
            got = _outputs(case['input'])
            for key in ('contracts', 'psa', 'docs_html', 'docs_md'):
                with self.subTest(input=case['input'][:60], sanitizer=key):
                    self.assertEqual(got[key], case[key])

    def test_no_output_carries_active_content(self):
        event_handler = re.compile(r'<[^>]*\son[a-z]+\s*=', re.I)
        for case in CORPUS:
            for key, out in _outputs(case['input']).items():
                with self.subTest(input=case['input'][:60], sanitizer=key):
                    low = out.lower()
                    for bad in ('<script', '<iframe', '<object', '<embed', '<svg', '<math', '<form', '<input',
                                '<button', '<style', 'javascript:', 'vbscript:', 'data:text', 'formaction'):
                        self.assertNotIn(bad, low)
                    self.assertIsNone(event_handler.search(out))

    def test_contract_and_email_html_has_no_style_or_images(self):
        for case in CORPUS:
            for out in (clean_html(case['input']), sanitize_html(case['input'])):
                self.assertNotIn('style=', out)
                self.assertNotIn('<img', out)

    def test_document_style_keeps_only_the_size_properties(self):
        for case in CORPUS:
            out = Document(title='t', body=case['input'], content_type='html').render_content()
            for style in re.findall(r'style="([^"]*)"', out):
                props = {p.split(':', 1)[0].strip() for p in style.split(';') if p.strip()}
                self.assertLessEqual(props, {'width', 'height', 'max-width', 'aspect-ratio'})


class ContractSanitizerTests(SimpleTestCase):
    def test_links_are_absolute_and_open_safely(self):
        out = clean_html('<a href="https://ok.test/">ok</a><a href="/local">l</a><a href="tel:1">t</a>')
        self.assertIn('<a href="https://ok.test/" target="_blank" rel="noopener noreferrer">ok</a>', out)
        self.assertNotIn('/local', out)
        self.assertNotIn('tel:', out)

    def test_class_attribute_needs_every_class_on_the_list(self):
        self.assertEqual(clean_html('<p class="ql-align-center ql-indent-3">a</p>'),
                         '<p class="ql-align-center ql-indent-3">a</p>')
        self.assertEqual(clean_html('<p class="ql-align-center btn">a</p>'), '<p>a</p>')

    def test_span_numbers_are_bounded(self):
        out = clean_html('<table><tr><td colspan="21">a</td><td rowspan="x">b</td><td colspan="20">c</td></tr></table>')
        self.assertIn('<td>a</td><td>b</td><td colspan="20">c</td>', out)

    def test_dangerous_containers_go_with_their_content(self):
        self.assertEqual(clean_html('<p>a</p><template><p>t</p></template><noscript>n</noscript>'
                                    '<svg><text>s</text></svg><style>x</style>'), '<p>a</p>')


class EmailSanitizerTests(SimpleTestCase):
    def test_bare_web_addresses_become_safe_links(self):
        out = sanitize_html('<p>See https://a.test/x?y=1&z=2, or www.b.test.</p>')
        self.assertEqual(out, '<p>See <a href="https://a.test/x?y=1&amp;z=2" target="_blank" '
                              'rel="noopener noreferrer">https://a.test/x?y=1&amp;z=2</a>, or '
                              '<a href="http://www.b.test" target="_blank" rel="noopener noreferrer">www.b.test</a>.</p>')

    def test_text_inside_a_link_is_not_linked_again(self):
        out = sanitize_html('<a href="https://a.test/">https://a.test/</a>')
        self.assertEqual(out.count('<a '), 1)

    def test_a_quote_ends_a_bare_address(self):
        out = sanitize_html('x https://a.test/"onmouseover="alert(1) y')
        # The rest stays text after the link, never an attribute of it.
        self.assertIsNone(re.search(r'<a[^>]*onmouseover', out))
        self.assertIn('<a href="https://a.test/" target="_blank" rel="noopener noreferrer">https://a.test/</a>'
                      '"onmouseover="alert(1) y', out)

    def test_no_global_attributes_from_nh3_defaults(self):
        self.assertEqual(sanitize_html('<p title="t" lang="en">x</p>'), '<p>x</p>')
        self.assertEqual(sanitize_html('<span lang="en">x</span>'), '<span lang="en">x</span>')

    def test_script_text_is_not_kept(self):
        self.assertEqual(sanitize_html('<p>ok</p><script>alert(1)</script>'), '<p>ok</p>')


class DocumentSanitizerTests(SimpleTestCase):
    def _render(self, body):
        return Document(title='t', body=body, content_type='html').render_content()

    def test_author_link_attributes_are_kept_and_checked(self):
        self.assertEqual(self._render('<a href="https://a.test" target="_blank" rel="noopener">a</a>'),
                         '<a href="https://a.test" target="_blank" rel="noopener">a</a>')
        self.assertEqual(self._render('<a href="/relative">a</a><div href="javascript:x()">d</div>'),
                         '<a>a</a><div>d</div>')

    def test_aria_and_roles(self):
        self.assertEqual(self._render('<div role="progressbar" aria-valuenow="5">x</div><div role="button">y</div>'),
                         '<div role="progressbar" aria-valuenow="5">x</div><div>y</div>')

    def test_images_keep_only_web_and_relative_sources(self):
        self.assertEqual(self._render('<img src="/media/a.png" alt="a"><img src="data:image/png;base64,AA">'),
                         '<img src="/media/a.png" alt="a"><img>')


class BleachIsGoneTests(SimpleTestCase):
    def test_no_module_imports_bleach(self):
        pattern = re.compile(r'^\s*(?:import bleach|from bleach\b)', re.M)
        skip = {'venv', 'node_modules', '.git', 'static', 'staticfiles', 'media'}
        offenders = []
        for path in REPO.rglob('*.py'):
            if skip & set(path.relative_to(REPO).parts):
                continue
            if pattern.search(path.read_text(encoding='utf-8', errors='replace')):
                offenders.append(str(path.relative_to(REPO)))
        self.assertEqual(offenders, [])

    def test_requirements_name_nh3_not_bleach(self):
        reqs = (REPO / 'requirements.txt').read_text()
        lock = (REPO / 'requirements-lock.txt').read_text()
        self.assertRegex(reqs, r'(?m)^nh3[>=<]')
        self.assertRegex(lock, r'(?m)^nh3==')
        self.assertNotRegex(reqs, r'(?m)^bleach')
        self.assertNotRegex(lock, r'(?m)^bleach==')
