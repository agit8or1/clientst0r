"""CI test shards include every app's tests (117.154 audit 2026-12-18).

scripts/ci/test_shards.py skipped any directory named docs, scripts or templates, which also skipped the Django app
`docs`: its 280 tests never ran on MariaDB or under coverage. Every test module of every app must be in a shard.
"""
import importlib.util
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


def _shards():
    spec = importlib.util.spec_from_file_location('ci_test_shards', ROOT / 'scripts' / 'ci' / 'test_shards.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestShardsCoverEveryAppTests(SimpleTestCase):

    def test_every_app_test_module_is_in_a_shard(self):
        shards = _shards()
        labels = {name for name, _ in shards.modules(ROOT)}
        missing = []
        for apps_py in ROOT.glob('*/apps.py'):
            app = apps_py.parent
            for f in sorted(app.glob('test*.py')):
                label = f'{app.name}.{f.stem}'
                if label not in labels:
                    missing.append(label)
        self.assertEqual(missing, [])

    def test_docs_app_is_sharded(self):
        labels = {name for name, _ in _shards().modules(ROOT)}
        self.assertIn('docs.tests', labels)

    def test_every_module_lands_in_exactly_one_shard(self):
        shards = _shards()
        items = shards.modules(ROOT)
        split = shards.shard(items, 8)
        flat = [label for part in split for label in part]
        self.assertEqual(sorted(flat), sorted(name for name, _ in items))
