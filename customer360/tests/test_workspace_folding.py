"""116.27: cards on the customer page fold away (static/js/client_workspace.js).

The folding itself runs in the browser (checked with headless Chromium, see
the inventory's verification); these tests pin the markup the script relies
on: the pane wrapper, cards whose first child is the header with an h2, and
the script and its CSS being loaded."""
import re

from django.contrib.staticfiles import finders
from django.test import override_settings

from psa.tests._base import TEST_MIDDLEWARE

from .test_foundation import Base


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WorkspaceFoldingTests(Base):

    def test_overview_cards_have_the_structure_the_script_folds(self):
        html = self.workspace(self.su, self.a).content.decode()
        self.assertIn('class="cw-pane" id="cw-pane-overview"', html)
        self.assertIn('js/client_workspace.js', html)
        cards = re.findall(r'<section class="card[^"]*"[^>]*>\s*<div class="card-header[^"]*">\s*<h2', html)
        self.assertGreaterEqual(len(cards), 3)

    def test_script_and_css(self):
        js = open(finders.find('js/client_workspace.js')).read()
        for needle in ('setupFolding', "'cw-collapsed:'", 'aria-expanded', 'aria-controls', 'localStorage'):
            self.assertIn(needle, js)
        # Storage failures (private windows) must not break the page.
        self.assertEqual(js.count('try {'), js.count('catch (e)'))
        css = open(finders.find('css/client_workspace.css')).read()
        self.assertIn('.is-folded > .card-header ~ *', css)
        self.assertIn('.cw-fold:focus-visible', css)
