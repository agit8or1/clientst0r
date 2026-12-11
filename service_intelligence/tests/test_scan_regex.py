"""KB step extraction stays linear on adversarial article bodies (117.14)."""
import time
from types import SimpleNamespace

from django.test import SimpleTestCase

from service_intelligence.workflows import kb_steps


class KbStepsRegexTests(SimpleTestCase):
    def test_markdown_steps_still_extracted(self):
        art = SimpleNamespace(body='1. First step  \n- second *item*\n[ ] third\n-    \nplain', content_type='markdown')
        self.assertEqual(kb_steps(art), ['First step', 'second item', 'third'])

    def test_long_whitespace_and_tag_runs_are_fast(self):
        for body, ctype in (('- ' + ' ' * 200000 + '\t', 'markdown'), ('<' * 200000, 'html')):
            art = SimpleNamespace(body=body, content_type=ctype)
            start = time.monotonic()
            kb_steps(art)
            self.assertLess(time.monotonic() - start, 2.0)
