"""152.62: the top bar degrades gracefully from 1024 to 1920 px.

The browser check (scripts/ux/topbar_acceptance.py, run against a demo
instance) measures overlaps, sideways scrolling, the search placeholder and
the customer button at every width in both themes. These tests pin the rules
it depends on, so a later stylesheet edit cannot quietly undo them: the page
header shrinks and the customer name ends in an ellipsis with the full name
kept in the button's text and tooltip; secondary labels give way in bands;
the search box keeps a width that shows its placeholder and is folded into
Go to (Ctrl K) where the bar is narrow. + New Ticket keeps its text at every
desktop width (owner decision 2026-12-16).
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
        for sel in ('.topbar-cmdk__kbd', '.topbar-account__name'):
            self.assertIn(sel, narrow)
        fold = _block(part, '(min-width: 992px) and (max-width: 1439.98px)')
        self.assertIn('.topbar-search-item { display: none !important; }', fold)
        self.assertIn('#orgDropdown { max-width: 130px; }', fold)
        self.assertIn('flex-basis: 160px', _block(part, '(min-width: 1440px) and (max-width: 1599.98px)'))
        # Room for the customer name at 1440-1799 px (at least 14 characters from 1440 px).
        self.assertIn('.topbar-cmdk__label', narrow)
        self.assertIn('.topbar-new-ticket__btn { padding: 0 10px; }', narrow)
        self.assertIn('#orgDropdown { max-width: 150px; }',
                      _block(part, '(min-width: 1440px) and (max-width: 1799.98px)'))
        tight = _block(part, '(min-width: 1440px) and (max-width: 1499.98px)')
        self.assertIn('flex-basis: 146px', tight)   # 138 px is the least that shows the placeholder
        self.assertIn('#orgDropdown { max-width: 130px; }', tight)
        # The narrower bands come after the wider ones, so they win without !important.
        self.assertLess(part.index('(min-width: 1440px) and (max-width: 1799.98px)'),
                        part.index('(min-width: 1440px) and (max-width: 1499.98px)'))
        self.assertIn('.dash-actions { gap: 2px; }', _block(DASH, '(min-width: 992px) and (max-width: 1799.98px)'))
        # The dashboard's Refresh / Customise / Actions labels: icons only below 2048 px.
        self.assertIn('.dash-act-text', _block(DASH, '(max-width: 2047.98px)'))


def _rules_for(css, needle):
    """(media query or '', declarations) for every rule whose selector names `needle`."""
    out, stack, start = [], [], 0
    for i, ch in enumerate(css):
        if ch == '{':
            prelude = css[start:i].split('}')[-1].split(';')[-1]
            prelude = re.sub(r'/\*.*?\*/', '', prelude, flags=re.S).strip()
            stack.append((prelude, i))
            start = i + 1
        elif ch == '}':
            if stack:
                prelude, open_at = stack.pop()
                if not prelude.startswith('@') and needle in prelude:
                    media = ' '.join(p for p, _ in stack if p.startswith('@media'))
                    out.append((media, css[open_at + 1:i]))
            start = i + 1
    return out


class NewTicketTextTests(SimpleTestCase):
    """Owner decision 2026-12-16: + New Ticket keeps its text on every page at
    every desktop width (>= 992 px); other top-bar items give way instead."""

    HIDING = re.compile(r'display:\s*none|visibility:\s*hidden|clip:|position:\s*absolute|'
                        r'width:\s*[01]px|font-size:\s*0|opacity:\s*0(?![.\d])')

    def test_text_is_never_hidden_on_desktop(self):
        files = [f for f in CSS.rglob('*.css') if 'vendor' not in f.parts and '.min.' not in f.name]
        for f in files:
            for media, decls in _rules_for(f.read_text(), 'topbar-new-ticket__text'):
                if self.HIDING.search(decls):
                    # Only the drawer (below 992 px) may restyle it, and even there it is shown.
                    self.assertRegex(media, r'max-width:\s*991\.98px',
                                     f'{f.name}: New Ticket text hidden in {media or "all widths"}')
        self.assertTrue(files)

    def test_template_renders_the_text(self):
        base = (Path(settings.BASE_DIR) / 'templates' / 'base.html').read_text()
        self.assertIn('<span class="topbar-new-ticket__text">{% trans "New Ticket" %}</span>', base)
        self.assertNotRegex(base, r'topbar-new-ticket__text[^"]*\b(d-none|d-lg-none|visually-hidden|d-xxl-inline)')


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
