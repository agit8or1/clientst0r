"""Data migrations work on historical models (audit 2026-12-16, Phase 8; roadmap 117.145).

A RunPython function that imports an app's live model class sees today's fields and methods, not the schema at
that point of the migration graph: on a fresh install or an old upgrade path it can query columns that do not
exist yet, or write through custom save() logic that later changes. Data migrations get their models from
``apps.get_model(...)``. This AST scan fails on any import of ``<app>.models`` inside a function in a migration
file, with ``file:line``.

Module-level imports are allowed: Django's autodetector writes them for field defaults, upload_to callables and
validators, which are plain functions referenced by path.
"""
import ast
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

# Reviewed exceptions: file -> reason. Each must still contain the import (a stale entry fails).
ALLOWED = {
    'integrations/migrations/0029_migrate_customer_map.py':
        'Builds an unsaved live AccountingConnection only to call its decryption method on the historical '
        "row's encrypted blob (historical models have no custom methods); it never queries or saves through "
        'the live model.',
}


def _app_labels():
    return {Path(c.path).name for c in apps.get_app_configs()}


def _live_model_imports(path: Path, app_dirs):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f'{node.module}.{a.name}' for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                parts = name.split('.')
                if parts[0] in app_dirs and len(parts) > 1 and parts[1] == 'models':
                    found.append(node.lineno)
                    break
    return sorted(set(found))


class HistoricalModelTests(SimpleTestCase):
    def _scan(self):
        root = Path(settings.BASE_DIR)
        app_dirs = _app_labels()
        hits = {}
        for path in sorted(root.glob('*/migrations/[0-9]*.py')):
            if path.parent.parent.name not in app_dirs:
                continue
            lines = _live_model_imports(path, app_dirs)
            if lines:
                hits[path.relative_to(root).as_posix()] = lines
        return hits

    def test_data_migrations_use_historical_models(self):
        hits = self._scan()
        bad = [f'{p}:{ln}' for p, lines in hits.items() if p not in ALLOWED for ln in lines]
        self.assertEqual(bad, [], 'Data migrations must use apps.get_model(), not the live model class '
                                  '(or add a reviewed entry with a reason to ALLOWED).')

    def test_allowed_entries_are_current(self):
        hits = self._scan()
        self.assertEqual(sorted(p for p in ALLOWED if p not in hits), [], 'Stale ALLOWED entry: remove it.')

    def test_scanner_finds_a_live_model_import(self):
        import tempfile
        src = ('from django.db import migrations\n\n'
               'def forwards(apps, schema_editor):\n'
               '    from core.models import Organization\n'
               '    Organization.objects.update(name="x")\n')
        with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as fh:
            fh.write(src)
        try:
            self.assertEqual(_live_model_imports(Path(fh.name), {'core'}), [4])
        finally:
            Path(fh.name).unlink()
