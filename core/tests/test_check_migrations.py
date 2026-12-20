"""scripts/check_migrations.py (51.152): new migrations stay quick to apply.

Fixture migrations are written to a temporary git repository; nothing here
reads or changes the project's own migrations except the last test, which
runs the check on the real tree the way CI does.
"""
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SCRIPT = Path(settings.BASE_DIR) / 'scripts' / 'check_migrations.py'


def _load():
    spec = importlib.util.spec_from_file_location('check_migrations_under_test', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod   # dataclasses look the module up while it loads
    spec.loader.exec_module(mod)
    return mod


cm = _load()

HEADER = 'from django.db import migrations, models\n\n\nclass Migration(migrations.Migration):\n' \
         '    dependencies = []\n    operations = [\n'


def create(name, *fields):
    fs = ''.join(f"            ('{f}', models.CharField(max_length=5)),\n" for f in fields)
    return (f"        migrations.CreateModel(\n            name='{name}',\n            fields=[\n"
            f"            ('id', models.AutoField(primary_key=True)),\n{fs}            ],\n        ),\n")


def add(model, fname, field='models.CharField(max_length=5)', mark=''):
    return (f"        migrations.AddField(  {mark}\n            model_name='{model}',\n"
            f"            name='{fname}',\n            field={field},\n        ),\n")


def alter(model, fname):
    return (f"        migrations.AlterField(\n            model_name='{model}',\n            name='{fname}',\n"
            f"            field=models.CharField(max_length=9),\n        ),\n")


def migration(*ops):
    return HEADER + ''.join(ops) + '    ]\n'


class _Repo(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='cs0r-checkmig-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 't@example.invalid')
        self.git('config', 'user.name', 'test')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'tag.gpgsign', 'false')
        self.baseline = self.root / 'baseline.json'
        self.baseline.write_text(json.dumps({'exempt': {}}))

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), *args], check=True,
                              capture_output=True, text=True).stdout

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        (p.parent / '__init__.py').touch()
        p.write_text(text)
        return rel

    def commit(self, msg='c', tag=None):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', msg)
        if tag:
            self.git('tag', tag)

    def run_check(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cm.main(['--root', str(self.root), '--baseline', str(self.baseline), *args])
        return rc, buf.getvalue()


class OperationLimitTests(_Repo):
    def test_new_migration_over_the_limit_fails_with_file_and_line(self):
        self.write('shop/migrations/0001_initial.py', migration(create('A')))
        self.commit(tag='v1.0.0')
        ops = [create(f'M{i}') for i in range(41)]
        self.write('shop/migrations/0002_big.py', migration(*ops))
        rc, out = self.run_check('--base', 'v1.0.0')
        self.assertEqual(rc, 1, out)
        self.assertIn('shop/migrations/0002_big.py:6: [too-many-operations] 41 operations (limit 40)', out)
        self.assertIn('squash', out)

    def test_at_the_limit_passes_and_the_limit_is_configurable(self):
        self.write('shop/migrations/0001_initial.py', migration(create('A')))
        self.commit(tag='v1.0.0')
        self.write('shop/migrations/0002_ok.py', migration(*[create(f'M{i}') for i in range(40)]))
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 0)
        self.assertEqual(self.run_check('--base', 'v1.0.0', '--max-ops', '10')[0], 1)

    def test_released_migrations_are_not_checked_against_a_later_base(self):
        self.write('shop/migrations/0001_initial.py', migration(*[create(f'M{i}') for i in range(50)]))
        self.commit(tag='v1.0.0')
        rc, out = self.run_check('--base', 'v1.0.0')
        self.assertEqual(rc, 0, out)
        self.assertIn('0 file(s) checked', out)

    def test_all_mode_uses_the_explicit_baseline_by_file_and_rule(self):
        rel = self.write('shop/migrations/0001_initial.py', migration(*[create(f'M{i}') for i in range(50)]))
        self.commit()
        self.assertEqual(self.run_check('--all')[0], 1)
        self.baseline.write_text(json.dumps({'exempt': {rel: ['too-many-operations']}}))
        self.assertEqual(self.run_check('--all')[0], 0)
        # The exemption names one rule for one file, nothing else.
        self.write('shop/migrations/0002_more.py', migration(*[create(f'N{i}') for i in range(50)]))
        rc, out = self.run_check('--all')
        self.assertEqual(rc, 1)
        self.assertIn('0002_more.py', out)
        self.assertNotIn('0001_initial.py:', out)


class FieldAfterCreateTests(_Repo):
    def setUp(self):
        super().setUp()
        self.write('shop/migrations/0001_initial.py', migration(create('Old')))
        self.commit(tag='v1.0.0')

    def test_addfield_to_a_model_created_in_the_same_release_fails(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget', 'a')))
        self.write('shop/migrations/0003_more.py', migration(add('widget', 'b'), alter('widget', 'a')))
        rc, out = self.run_check('--base', 'v1.0.0')
        self.assertEqual(rc, 1, out)
        self.assertIn('shop/migrations/0003_more.py:7: [field-after-create] AddField shop.widget.b', out)
        self.assertIn('[field-after-create] AlterField shop.widget.a', out)
        self.assertIn('shop/migrations/0002_new.py', out)
        self.assertIn('put the field in that CreateModel', out)

    def test_same_file_addfield_is_caught_too(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget'), add('widget', 'b')))
        rc, out = self.run_check('--base', 'v1.0.0')
        self.assertEqual(rc, 1)
        self.assertIn('created in this migration', out)

    def test_addfield_to_a_released_model_is_fine(self):
        self.write('shop/migrations/0002_new.py', migration(add('old', 'b'), alter('old', 'id')))
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 0)

    def test_circular_relation_in_the_same_file_is_djangos_own_pattern(self):
        self.write('shop/migrations/0002_new.py', migration(
            create('Widget'), add('widget', 'parent', "models.ForeignKey(on_delete=models.CASCADE, to='shop.old')")))
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 0)

    def test_same_model_name_in_another_app_is_not_confused(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget')))
        self.write('store/migrations/0001_initial.py', migration(add('widget', 'b')))
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 0)

    def test_explicit_allow_marker(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget')))
        self.write('shop/migrations/0003_more.py', migration(
            add('widget', 'b', mark='# check-migrations: allow data must exist first')))
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 0)

    def test_uncommitted_new_migrations_are_checked(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget')))
        self.commit()
        self.write('shop/migrations/0003_more.py', migration(add('widget', 'b')))   # untracked
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 1)

    def test_since_last_release_uses_the_previous_tag(self):
        self.write('shop/migrations/0002_new.py', migration(create('Widget')))
        self.write('shop/migrations/0003_more.py', migration(add('widget', 'b')))
        self.commit()
        rc, out = self.run_check('--since-last-release')
        self.assertEqual(rc, 1)
        self.assertIn('since v1.0.0', out)

    def test_all_mode_only_checks_within_each_file(self):
        """Once released, a later migration may add a field to the model."""
        self.write('shop/migrations/0002_more.py', migration(add('old', 'b')))
        self.commit()
        self.assertEqual(self.run_check('--all')[0], 0)


class SquashedMigrationTests(_Repo):
    """51.158: a squashed migration (replaces = [...]) is never applied where the replaced ones ran."""

    def test_squashed_migration_is_exempt_from_both_rules(self):
        self.write('shop/migrations/0001_initial.py', migration(create('A')))
        self.commit(tag='v1.0.0')
        ops = [create(f'M{i}') for i in range(41)] + [add('m0', 'late')]
        text = migration(*ops).replace(
            '    dependencies = []\n', "    replaces = [('shop', '0001_initial')]\n    dependencies = []\n")
        self.write('shop/migrations/0001_squashed_0001_initial.py', text)
        rc, out = self.run_check('--base', 'v1.0.0')
        self.assertEqual(rc, 0, out)

    def test_empty_replaces_is_not_a_squash(self):
        self.write('shop/migrations/0001_initial.py', migration(create('A')))
        self.commit(tag='v1.0.0')
        text = migration(*[create(f'M{i}') for i in range(41)]).replace(
            '    dependencies = []\n', '    replaces = []\n    dependencies = []\n')
        self.write('shop/migrations/0002_big.py', text)
        self.assertEqual(self.run_check('--base', 'v1.0.0')[0], 1)


class RealTreeTests(SimpleTestCase):
    def test_baseline_only_names_released_migrations(self):
        data = json.loads((SCRIPT.parent / 'check_migrations_baseline.json').read_text())
        self.assertEqual(data['released_up_to'], 'v3.17.898')
        for rel, rules in data['exempt'].items():
            self.assertTrue((Path(settings.BASE_DIR) / rel).is_file(), rel)
            self.assertTrue(set(rules) <= {'too-many-operations', 'field-after-create'}, rules)
        tagged = subprocess.run(['git', '-C', str(settings.BASE_DIR), 'cat-file', '-e', 'v3.17.898^{commit}'],
                                capture_output=True)
        if tagged.returncode == 0:
            for rel in data['exempt']:
                r = subprocess.run(['git', '-C', str(settings.BASE_DIR), 'cat-file', '-e', f'v3.17.898:{rel}'],
                                   capture_output=True)
                self.assertEqual(r.returncode, 0, f'{rel} is not in v3.17.898: never baseline a new migration')

    def test_every_migration_passes_with_the_baseline(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cm.main(['--all'])
        self.assertEqual(rc, 0, buf.getvalue())

    def test_the_v3_17_898_migration_is_what_the_check_would_have_stopped(self):
        rel = 'threat_exposure/migrations/0012_ti_foundation.py'
        mf = cm.parse_migration(Path(settings.BASE_DIR) / rel, rel)
        problems = cm.check([mf], baseline={})
        self.assertTrue(any(p.rule == 'too-many-operations' for p in problems))
