"""Translated text in the dashboard edit controls is escaped (audit 2026-12-16, Semgrep
template-blocktranslate-no-escape; roadmap 117.120).

The aria-labels of the Customise drawer and the widget panel are built with blocktrans,
whose own text Django does not escape: a translation could add markup or end the
attribute. The templates wrap them in a force_escape filter block and pass the label in
marked safe, so both the translation and the label are escaped exactly once.
"""
import re
from types import SimpleNamespace
from unittest import mock

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.safestring import SafeData, mark_safe
from django.utils.translation import trans_real

LABEL = 'R&D <b>"Ops"</b>'
LABEL_ESCAPED = 'R&amp;D &lt;b&gt;&quot;Ops&quot;&lt;/b&gt;'
HOSTILE = '"><img src=x onerror=alert(1)>'


def _widget():
    return SimpleNamespace(label=LABEL, icon='fa-gauge', description='', min_w=2, min_h=2,
                           refresh_seconds=0, pass_params=(), expandable=False)


def _row():
    return SimpleNamespace(key='tickets', widget=_widget(), x=0, y=0, w=4, h=4, settings_json='{}',
                           options=(), link='')


def _hostile_gettext(real):
    """A translation catalogue that puts markup into every message (a malicious translator).

    Keeps Django's own behaviour: the translation of a template literal (a safe msgid, as
    `{% trans "..." %}` passes it) is marked safe, so it is not autoescaped on output."""
    def gettext(message):
        result = real(message)
        hostile = HOSTILE + result
        return mark_safe(hostile) if isinstance(result, SafeData) else hostile
    return gettext


class DashboardTranslationEscapeTests(SimpleTestCase):

    def render_all(self):
        p = _row()
        return {
            'row': render_to_string('core/dashboard/_customize_row.html', {'p': p, 'on': True}),
            'panel': render_to_string('core/dashboard/_panel.html', {'p': p}),
            'customize_role': render_to_string('core/dashboard/_customize.html', {
                'layout_source': 'role', 'layout_preset_label': LABEL, 'grid_hidden': [p], 'grid': [p],
                'quick_action_options': [SimpleNamespace(key='new', label=LABEL, icon='fa-plus', on=True)]}),
            'customize_recommended': render_to_string('core/dashboard/_customize.html', {
                'layout_source': 'preset', 'layout_preset_label': LABEL}),
        }

    def test_labels_are_escaped_exactly_once(self):
        out = self.render_all()
        self.assertIn(f'aria-label="Move {LABEL_ESCAPED} up"', out['row'])
        self.assertIn(f'aria-label="Move {LABEL_ESCAPED} down"', out['row'])
        self.assertIn(f'aria-label="Options for {LABEL_ESCAPED}"', out['panel'])
        self.assertIn(f'aria-label="Move {LABEL_ESCAPED}: arrow keys move it', out['panel'])
        self.assertIn(f'aria-label="Add {LABEL_ESCAPED}"', out['customize_role'])
        self.assertIn(f'aria-label="Move {LABEL_ESCAPED} up"', out['customize_role'])
        self.assertIn(f'<strong>{LABEL_ESCAPED}</strong>', out['customize_role'])
        self.assertIn(f'<strong>{LABEL_ESCAPED}</strong>', out['customize_recommended'])
        for name, html in out.items():
            self.assertNotIn('&amp;amp;', html, name)       # never escaped twice
            self.assertNotIn('<b>"Ops"', html, name)        # never left raw

    def test_a_hostile_translation_cannot_add_markup(self):
        real = trans_real.gettext   # the catalogue lookup itself (translation.gettext would recurse)
        with translation.override('en'), \
                mock.patch.object(translation._trans, 'gettext', _hostile_gettext(real)):
            out = self.render_all()
        escaped = '&quot;&gt;&lt;img src=x onerror=alert(1)&gt;'
        self.assertIn(f'aria-label="{escaped}Move {LABEL_ESCAPED} up"', out['row'])
        self.assertIn(f'aria-label="{escaped}Options for {LABEL_ESCAPED}"', out['panel'])
        self.assertIn(f'aria-label="{escaped}Add {LABEL_ESCAPED}"', out['customize_role'])
        self.assertIn(f'{escaped}You are using the default layout set by an administrator for:',
                      out['customize_role'])
        self.assertIn(f'{escaped}You are using the recommended layout for:', out['customize_recommended'])
        # No flagged control's label or note carries the translator's markup unescaped.
        flagged = re.compile(r'aria-label="([^"]*(?:Move|Options for|Add) [^"]*)"')
        for name, html in out.items():
            for label in flagged.findall(html):
                self.assertNotIn('<', label, name)
            self.assertNotIn('"><img src=x onerror=alert(1)>You are using', html, name)
        self.assertEqual(len(flagged.findall(out['row'])), 2)
        self.assertEqual(len(flagged.findall(out['panel'])), 2)
        self.assertEqual(len(flagged.findall(out['customize_role'])), 4)
