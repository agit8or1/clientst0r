"""The roadmap page renders docs/ROADMAP.md as Markdown. Raw HTML in the prose
other than the phase anchors and folded history is text: "<style> blocks" in
117.74 became a real <style> element and hid the rest of the page (found by
the v3.17.914 Content Security Policy browser sweep)."""
import re

from django.test import SimpleTestCase
from markdown import markdown

from core.views.pages import escape_raw_html

EXT = ['extra', 'tables', 'sane_lists', 'toc']


class RoadmapRawHtmlTests(SimpleTestCase):

    def test_prose_tags_are_text(self):
        out = escape_raw_html('72 <style> blocks; /x/<customer>/y/')
        self.assertNotIn('<style>', out)
        self.assertNotIn('<customer>', out)
        self.assertIn('&lt;style>', out)

    def test_intended_html_and_code_are_kept(self):
        src = '<a id="phase-1"></a>\n<details><summary>H</summary>x</details>\n<!-- phase: a -->\n`<b>` and a < b'
        self.assertEqual(escape_raw_html(src), src)

    def test_the_real_roadmap_has_no_style_element(self):
        from django.conf import settings
        from pathlib import Path
        raw = (Path(settings.BASE_DIR) / 'docs' / 'ROADMAP.md').read_text(encoding='utf-8')
        html = markdown(escape_raw_html(raw), extensions=EXT)
        self.assertEqual(re.findall(r'<(style|script)\b', html), [])
        self.assertGreater(html.count('<a id="phase-'), 50)
