"""Dashboard widget contract modules load from a fixed allowlist, and dashboard.js
logs with a constant format string (audit 2026-12-16, Semgrep non-literal-import and
unsafe-formatstring; roadmap 117.120)."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core import dashboard_widgets as dw


class ContractImportAllowlistTests(SimpleTestCase):

    def test_only_contract_modules_are_imported(self):
        for name in ('os', 'subprocess', 'core.dashboard_ops.x', '', 'core.dashboard_ops '):
            with self.subTest(name=name), self.assertRaises(ValueError):
                dw._load(name)

    def test_contract_modules_still_load(self):
        for name in dw.CONTRACT_MODULES:
            mod = dw._load(name)
            self.assertIsNotNone(mod, name)
            self.assertEqual(mod.__name__, name)


class DashboardJsLogFormatTests(SimpleTestCase):

    def test_console_calls_use_a_constant_format_string(self):
        js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
        calls = re.findall(r'console\.\w+\(([^;]*)\);', js)
        self.assertTrue(calls)
        for args in calls:
            first = args.split(',', 1)[0].strip()
            with self.subTest(call=args):
                self.assertRegex(first, r"^'[^'+]*'$", 'first console argument must be a string literal')
