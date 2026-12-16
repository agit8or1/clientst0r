"""152.62: the top bar degrades gracefully from 1024 to 1920 px.

The browser check (scripts/ux/topbar_acceptance.py, run against a demo
instance) measures overlaps, sideways scrolling, the search placeholder and
the customer button at every width in both themes. These tests pin the rules
it depends on, so a later stylesheet edit cannot quietly undo them: the page
header shrinks and the customer name ends in an ellipsis with the full name
kept in the button's text and tooltip; secondary labels give way in bands;
the search box keeps a width that shows its placeholder and is folded into
Go to (Ctrl K) where the bar is narrow.
"""
import re
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

CSS = Path(settings.BASE_DIR) / 'static' / 'css'
NAV = (CSS / 'navigation.css').read_text()
DASH = (CSS / 'dashboard.css').read_text()


def _block(css, media):
    """The rules inside the first @media block whose query is `media`."""
    start = css.index('@media ' + media + ' {')
    depth, i = 0, css.index('{', start)
    for j in range(i, len(css)):
        depth += {'{': 1, '}': -1}.get(css[j], 0)
        if depth == 0:
            return css[i + 1:j]
    raise AssertionError('unterminated block')


class TopbarShrinkRulesTests(SimpleTestCase):

    def test_header_shrinks_and_tools_keep_their_width(self):
        rules = _block(NAV[NAV.index('/* 152.62'):], '(min-width: 992px)')
        self.assertIn('.topbar-page-head > * { min-width: 0; max-width: 100%; }', rules)
        self.assertIn('.navbar-collapse { flex: 0 0 auto; }', rules)
        self.assertRegex(rules, r'\.nav-search \{[^}]*min-width: 160px')

    def test_customer_name_truncates_with_room_for_a_few_characters(self):
        self.assertIn('.dash-topbar-title .dash-head-title { flex-wrap: nowrap;', DASH)
        self.assertRegex(DASH, r'\.dash-topbar-title \.dash-context \{[^}]*flex: 0 1 auto;[^}]*min-width: 5\.5rem')
        self.assertRegex(DASH, r'\.dash-topbar-title \.dash-title \{[^}]*flex: 0 0 auto')
        self.assertRegex(DASH, r'\.dash-context > span \{[^}]*text-overflow: ellipsis')

    def test_secondary_labels_give_way_in_bands(self):
        part = NAV[NAV.index('/* 152.62'):]
        narrow = _block(part, '(min-width: 992px) and (max-width: 1799.98px)')
        for sel in ('.topbar-cmdk__kbd', '.topbar-account__name', '.topbar-new-ticket__text'):
            self.assertIn(sel, narrow)
        self.assertIn('.topbar-search-item { display: none !important; }',
                      _block(part, '(min-width: 992px) and (max-width: 1365.98px)'))
        self.assertIn('flex-basis: 160px', _block(part, '(min-width: 1366px) and (max-width: 1599.98px)'))
        # The dashboard's Refresh / Customise / Actions labels: icons only below 2048 px.
        self.assertIn('.dash-act-text', _block(DASH, '(max-width: 2047.98px)'))


class CustomerButtonTests(SimpleTestCase):
    NAME = 'Harbor Point Credit Union of the Greater Metropolitan Area'

    def test_full_name_in_text_and_tooltip(self):
        html = render_to_string('core/dashboard/_title.html',
                                {'current_organization': SimpleNamespace(name=self.NAME)})
        button = re.search(r'<button[^>]*class="dash-context".*?</button>', html, re.S).group(0)
        self.assertIn(f'title="{self.NAME} · ', button)
        # No aria-label: the accessible name is the button's text, which holds the whole name.
        self.assertNotIn('aria-label', button)
        self.assertIn(f'<span>{self.NAME}</span>', button)

    def test_global_view(self):
        html = render_to_string('core/dashboard/_title.html', {'current_organization': None})
        self.assertIn('All clients', html)
