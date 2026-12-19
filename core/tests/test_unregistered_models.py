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
    """App directories of this project: under BASE_DIR and not in a virtualenv inside it
    (CI creates ``venv/`` in the checkout, so installed apps such as graphene_django are under BASE_DIR)."""
    root = ROOT.resolve()
    out = set()
    for c in apps.get_app_configs():
        path = Path(c.path).resolve()
        if path.is_relative_to(root) and not SKIP_PARTS.intersection(path.relative_to(root).parts) \
                and 'site-packages' not in path.parts:
            out.add(path)
    return out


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

    def test_installed_packages_inside_the_checkout_are_not_project_apps(self):
        from unittest import mock
        fake = mock.Mock(path=str(ROOT / 'venv' / 'lib' / 'python3.12' / 'site-packages' / 'graphene_django'))
        real = apps.get_app_config('assets')
        with mock.patch.object(apps, 'get_app_configs', return_value=[fake, real]):
            self.assertEqual(_project_apps(), {Path(real.path).resolve()})

    def test_scanner_finds_model_classes(self):
        found = {name for _, name in model_classes(ROOT / 'assets')}
        self.assertIn('Asset', found)
