"""Every Django model class in the project's code is a registered model (117.148).

A model module that no app imports (assets/domain_models.py until v3.17.912) has no migration and no table; the first
time anything imports it, Django registers models with no schema, and makemigrations --check and the schema comparison
fail. This scans the source for classes that subclass a model base and checks each one is in the app registry.
"""
import ast
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
SKIP_PARTS = {'migrations', 'tests', 'venv', 'node_modules', 'static', 'staticfiles', 'static_collected', 'media'}
# Base names whose subclasses are concrete models unless declared abstract or proxy.
MODEL_BASES = {'Model', 'BaseModel'}


def _project_apps():
    return {Path(c.path).resolve() for c in apps.get_app_configs() if Path(c.path).resolve().is_relative_to(ROOT.resolve())}


def _is_abstract(node):
    for item in node.body:
        if isinstance(item, ast.ClassDef) and item.name == 'Meta':
            for stmt in item.body:
                if (isinstance(stmt, ast.Assign) and any(getattr(t, 'id', '') in ('abstract', 'proxy') for t in stmt.targets)
                        and getattr(stmt.value, 'value', False) is True):
                    return True
    return False


def _base_name(base):
    return base.attr if isinstance(base, ast.Attribute) else getattr(base, 'id', '')


def model_classes(app_dir):
    """(path, class name) of every class in an app subclassing models.Model or BaseModel, abstract ones excluded."""
    found = []
    for path in sorted(app_dir.rglob('*.py')):
        rel = path.relative_to(app_dir).parts
        if SKIP_PARTS.intersection(rel) or path.name.startswith('test'):
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and any(_base_name(b) in MODEL_BASES for b in node.bases) \
                    and not _is_abstract(node):
                found.append((path, node.name))
    return found


class UnregisteredModelTests(SimpleTestCase):

    def test_every_model_class_is_registered(self):
        registered = {m.__name__ for m in apps.get_models(include_auto_created=True)}
        missing = []
        for app_dir in _project_apps():
            for path, name in model_classes(app_dir):
                if name not in registered:
                    missing.append(f'{path.relative_to(ROOT)}: {name}')
        self.assertEqual(missing, [], 'model classes that are not registered (no migration, no table)')

    def test_scanner_finds_model_classes(self):
        found = {name for _, name in model_classes(ROOT / 'assets')}
        self.assertIn('Asset', found)
