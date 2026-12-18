"""Modules split into packages by roadmap 153.71 keep their import surface.

Each package re-exports every name of its submodules (the names the old single module defined), so
`from <package> import <name>` and URL configurations written against the old module keep working, the
re-exported object is the one the submodule defines, no submodule grows back above 2,000 lines, and log
records keep the old module's logger name. docs/optimization/DECOMPOSITION_MODULES.md lists the layout.
"""
import ast
import importlib
import logging
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]

# package -> submodules (the layout recorded in docs/optimization/DECOMPOSITION_MODULES.md)
SPLIT_PACKAGES = {
    'reports.views': ['common', 'generation', 'dashboards', 'psa_reports', 'profitability', 'executive',
                      'wallboards', 'agreements', 'saved_queries', 'financial_reports', 'procurement_reports',
                      'operations_reports'],
    'integrations.views': ['common', 'overview', 'psa', 'rmm', 'rmm_review', 'network', 'unifi', 'm365',
                           'distributors', 'accounting', 'warranty'],
    'core.settings_views': ['common', 'security', 'general', 'directory', 'system', 'ai', 'snyk', 'data', 'sms',
                            'api_keys'],
    'docs.views': ['common', 'documents', 'global_kb', 'doc_templates', 'diagrams', 'categories', 'ai', 'review',
                   'export'],
    'core.views': ['common', 'pages', 'updates', 'operations', 'mobile'],
    'accounts.views': ['common', 'switching', 'profile', 'organizations', 'members', 'users', 'sign_in'],
    'assets.views': ['asset_pages', 'contacts', 'ai_profile', 'catalog', 'network_scan', 'rma'],
}


def _top_level_names(path):
    names = []
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names += [t.id for t in node.targets if isinstance(t, ast.Name)]
    return names


class SplitPackageSurfaceTests(SimpleTestCase):

    def test_layout_matches_the_register(self):
        for package, parts in SPLIT_PACKAGES.items():
            folder = ROOT / package.replace('.', '/')
            found = sorted(p.stem for p in folder.glob('*.py') if p.name != '__init__.py')
            self.assertEqual(found, sorted(parts), package)

    def test_package_re_exports_every_submodule_name(self):
        for package, parts in SPLIT_PACKAGES.items():
            pkg = importlib.import_module(package)
            for part in parts:
                sub = importlib.import_module(f'{package}.{part}')
                path = ROOT / package.replace('.', '/') / f'{part}.py'
                for name in _top_level_names(path):
                    with self.subTest(package=package, name=name):
                        self.assertTrue(hasattr(pkg, name), f'{package}.{name} is no longer importable')
                        self.assertIs(getattr(pkg, name), getattr(sub, name))

    def test_no_submodule_above_2000_lines(self):
        for package, parts in SPLIT_PACKAGES.items():
            for part in parts:
                path = ROOT / package.replace('.', '/') / f'{part}.py'
                with self.subTest(path=str(path.relative_to(ROOT))):
                    self.assertLessEqual(len(path.read_text().splitlines()), 2000)

    def test_loggers_keep_the_old_module_name(self):
        for package, parts in SPLIT_PACKAGES.items():
            for part in parts:
                sub = importlib.import_module(f'{package}.{part}')
                log = getattr(sub, 'logger', None)
                if isinstance(log, logging.Logger):
                    with self.subTest(module=sub.__name__):
                        self.assertNotEqual(log.name, sub.__name__)
                        self.assertFalse(log.name.startswith(f'{package}.'), log.name)
