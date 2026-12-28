"""``select_for_update(of=...)`` raises NotSupportedError on MariaDB, while
SQLite ignores it, so a local SQLite run never notices (found in 117.171)."""
import ast

from django.conf import settings
from django.test import SimpleTestCase

from core.tests.test_outbound_timeouts import _excluded


def calls_with_of(source):
    return [n.lineno for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'select_for_update'
            and any(k.arg == 'of' for k in n.keywords)]


class RowLockPortabilityTests(SimpleTestCase):

    def test_no_lock_names_its_tables(self):
        root = settings.BASE_DIR
        hits = []
        for path in root.rglob('*.py'):
            if _excluded(path, root):
                continue
            source = path.read_text(encoding='utf-8', errors='replace')
            if 'select_for_update' in source:
                hits += [f'{path.relative_to(root)}:{n}' for n in calls_with_of(source)]
        self.assertEqual(hits, [], 'select_for_update(of=...) fails on MariaDB; lock a queryset without joins instead')

    def test_scanner_finds_it(self):
        self.assertEqual(calls_with_of("Q.objects.select_for_update(of=('self',)).first()"), [1])
        self.assertEqual(calls_with_of('Q.objects.select_for_update().first()'), [])
