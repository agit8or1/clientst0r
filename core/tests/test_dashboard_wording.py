"""152.63: the dashboard's user-facing descriptions use plain words.

The Customise drawer shows every widget's label and description, and each
figure (KPI) card shows its definition (what it counts, which dates, which
scope). None of these may carry a permission code name ("billing_view_invoices"),
a role field name or a code path ("psa.my_work.open_q").
"""
import re

from django.test import SimpleTestCase

from accounts.models import RoleTemplate
from core import dashboard_widgets as dw
from core import kpi_registry as kr

SNAKE = re.compile(r'\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b')
DOTTED = re.compile(r'\b[a-z_]+\.[a-z_]+\.[a-z_]+\b')
PERMISSION_FIELDS = {f.name for f in RoleTemplate._meta.get_fields()
                     if getattr(f, 'get_internal_type', lambda: '')() == 'BooleanField'}


def _code_names(text):
    text = str(text or '')
    found = set(SNAKE.findall(text)) | set(DOTTED.findall(text))
    found |= {w for w in re.findall(r'\b[a-z_]+\b', text) if w in PERMISSION_FIELDS and '_' in w}
    return found


class DescriptionWordingTests(SimpleTestCase):

    def test_widget_labels_and_descriptions(self):
        bad = {w.key: _code_names(f'{w.label} {w.description}') for w in dw.WIDGETS}
        self.assertEqual({k: v for k, v in bad.items() if v}, {})

    def test_billing_summary_description_is_plain(self):
        desc = dw.BY_KEY['billing_summary'].description
        self.assertNotIn('billing_view_invoices', desc)
        self.assertIn('invoices', desc)

    def test_figure_definitions(self):
        bad = {}
        for d in kr.DEFINITIONS:
            texts = [d.title, d.counts, d.timestamps, d.scope, d.work_label, *map(str, d.notes)]
            found = set().union(*(_code_names(t) for t in texts))
            if found:
                bad[d.key] = found
        self.assertEqual(bad, {})

    def test_the_check_catches_code_names(self):
        self.assertEqual(_code_names('Invoices (billing_view_invoices).'), {'billing_view_invoices'})
        self.assertEqual(_code_names('Open tickets (psa.my_work.open_q).'), {'psa.my_work.open_q', 'my_work', 'open_q'})
        self.assertEqual(_code_names('The selected customer, where your role may view monitors.'), set())
