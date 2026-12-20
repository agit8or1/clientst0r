"""Roadmap 117.147: what a failed multi-step migration leaves behind.

RestoreLatestSchemaTests (core/tests/test_testing_migrations.py) covers the
test-suite recovery and test_conditional_unique the MariaDB conditional-unique
emulation. These tests cover the migrations themselves:

* a multi-step migration (create a table, add a column and an index, write
  data) that fails at its last step, run forward and backward with Django's
  MigrationExecutor on a scratch database: on a database with transactional
  DDL (SQLite, PostgreSQL) nothing is left and nothing is recorded; on
  MariaDB/MySQL (DDL outside transactions) the partial schema stays and the
  migration is not recorded (forward) or still recorded (backward), which is
  the state core.testing_migrations.restore_latest_schema and the pre-upgrade
  snapshot (docs/UPGRADE_AND_RECOVERY.md) recover from;
* an irreversible step refuses before anything changes;
* every project migration that mixes schema changes with data steps runs in
  one transaction and can be reversed, so the guarantee above applies to it.
"""
import ast
import shutil
import tempfile
from pathlib import Path

from django.db import connections, migrations, models
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.state import ProjectState
from django.test import SimpleTestCase

from core import testing_scratch_db as scratch_db

TABLE = 'core_fmc_probe'
NAME = '0999_fmc_probe'


class Boom(RuntimeError):
    pass


def _seed(apps, schema_editor):
    probe = apps.get_model('core', 'FmcProbe')
    probe.objects.using(schema_editor.connection.alias).create(name='seeded')


def _fail(apps, schema_editor):
    raise Boom('step failed')


def _noop(apps, schema_editor):
    pass


def _create():
    return migrations.CreateModel('FmcProbe', [('id', models.AutoField(primary_key=True)),
                                               ('name', models.CharField(max_length=20))],
                                  options={'db_table': TABLE})


class FailedMultiStepMigrationTests(SimpleTestCase):
    ALIAS = 'fmc_scratch'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.databases = frozenset({cls.ALIAS})

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='fmc-')
        scratch_db.add(self.ALIAS, self.tmp, 'fmc')
        self.conn = connections[self.ALIAS]
        MigrationRecorder(self.conn).ensure_schema()
        self.executor = MigrationExecutor(self.conn)

    def tearDown(self):
        scratch_db.remove(self.ALIAS)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers -------------------------------------------------------------

    def migration(self, *operations):
        return type('Migration', (migrations.Migration,), {'operations': list(operations)})(NAME, 'core')

    def tables(self):
        with self.conn.cursor() as cursor:
            return set(self.conn.introspection.table_names(cursor))

    def columns(self):
        with self.conn.cursor() as cursor:
            return {c.name for c in self.conn.introspection.get_table_description(cursor, TABLE)}

    def indexes(self):
        with self.conn.cursor() as cursor:
            return set(self.conn.introspection.get_constraints(cursor, TABLE))

    def recorded(self):
        return ('core', NAME) in MigrationRecorder(self.conn).applied_migrations()

    def rows(self):
        with self.conn.cursor() as cursor:
            cursor.execute(f'SELECT name FROM {self.conn.ops.quote_name(TABLE)}')  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query -- constant scratch table name
            return [r[0] for r in cursor.fetchall()]

    @property
    def transactional_ddl(self):
        return self.conn.features.can_rollback_ddl

    # tests ---------------------------------------------------------------

    def test_forward_failure_at_the_last_step(self):
        m = self.migration(
            _create(),
            migrations.AddField('fmcprobe', 'code', models.CharField(max_length=10, default='')),
            migrations.AddIndex('fmcprobe', models.Index(fields=['code'], name='core_fmc_probe_code')),
            migrations.RunPython(_seed, _noop),
            migrations.RunPython(_fail, _noop),
        )
        with self.assertRaises(Boom):
            self.executor.apply_migration(ProjectState(), m)
        self.assertFalse(self.recorded())
        if self.transactional_ddl:
            # The table, column, index and the seeded row went with the transaction.
            self.assertNotIn(TABLE, self.tables())
            # Nothing is left in the way: the fixed migration applies cleanly.
            fixed = self.migration(*m.operations[:-1])
            self.executor.apply_migration(ProjectState(), fixed)
            self.assertTrue(self.recorded())
            self.assertEqual(self.rows(), ['seeded'])
            self.assertIn('core_fmc_probe_code', self.indexes())
        else:
            # MariaDB/MySQL: the DDL stays, the migration is not recorded, so a
            # retry stops on the existing table: recovery is the schema rebuild
            # (tests) or the pre-upgrade snapshot (installs).
            self.assertIn(TABLE, self.tables())
            self.assertIn('code', self.columns())
            with self.assertRaises(Exception):
                self.executor.apply_migration(ProjectState(), self.migration(*m.operations[:-1]))

    def test_backward_failure_after_a_schema_step(self):
        """Reverse order: the column is removed first, then the data step's
        reverse fails."""
        m = self.migration(
            _create(),
            migrations.RunPython(_seed, _fail),
            migrations.AddField('fmcprobe', 'code', models.CharField(max_length=10, default='')),
        )
        state = self.executor.apply_migration(ProjectState(), m)
        self.assertTrue(self.recorded())
        with self.assertRaises(Boom):
            self.executor.unapply_migration(state, m)
        # Still recorded as applied on every database (recording comes after).
        self.assertTrue(self.recorded())
        self.assertIn(TABLE, self.tables())
        if self.transactional_ddl:
            self.assertIn('code', self.columns())
            self.assertEqual(self.rows(), ['seeded'])
        else:
            # Recorded but the column is gone: the case schema_differences detects.
            self.assertNotIn('code', self.columns())

    def test_irreversible_step_refuses_before_any_change(self):
        m = self.migration(
            _create(),
            migrations.AddField('fmcprobe', 'code', models.CharField(max_length=10, default='')),
            migrations.RunPython(_seed),
        )
        state = self.executor.apply_migration(ProjectState(), m)
        with self.assertRaises(IrreversibleError):
            self.executor.unapply_migration(state, m)
        self.assertTrue(self.recorded())
        self.assertIn('code', self.columns())
        self.assertEqual(self.rows(), ['seeded'])


class ProjectMultiStepMigrationTests(SimpleTestCase):
    """Every project migration that mixes schema operations with RunPython /
    RunSQL keeps the default atomic = True and gives every data step a
    reverse, so a failure rolls the whole migration back (transactional DDL)
    and a reversal never stops half-way on a missing reverse."""

    ROOT = Path(__file__).resolve().parents[2]

    def _migrations(self):
        for path in sorted(self.ROOT.glob('*/migrations/0*.py')):
            if path.parts[len(self.ROOT.parts)] in ('venv', 'node_modules'):
                continue
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name == 'Migration':
                    yield path.relative_to(self.ROOT), node

    @staticmethod
    def _call_name(node):
        return ast.unparse(node.func).rsplit('.', 1)[-1] if isinstance(node, ast.Call) else ''

    @staticmethod
    def _assigned_names(stmt):
        return {getattr(t, 'id', None) for t in stmt.targets} if isinstance(stmt, ast.Assign) else set()

    def _ops_and_atomic(self, cls):
        """(operations list elements, atomic flag) of a Migration class body."""
        ops, atomic = [], True
        for stmt in cls.body:
            names = self._assigned_names(stmt)
            if 'operations' in names and isinstance(stmt.value, ast.List):
                ops = stmt.value.elts
            if 'atomic' in names:
                atomic = not (isinstance(stmt.value, ast.Constant) and stmt.value.value is False)
        return ops, atomic

    def _irreversible(self, rel, data):
        problems = []
        for o in data:
            kw = {k.arg for k in o.keywords}
            if self._call_name(o) == 'RunPython' and len(o.args) < 2 and 'reverse_code' not in kw:
                problems.append(f'{rel}: RunPython without reverse_code')
            if self._call_name(o) == 'RunSQL' and len(o.args) < 2 and 'reverse_sql' not in kw:
                problems.append(f'{rel}: RunSQL without reverse_sql')
        return problems

    def test_mixed_migrations_are_atomic_and_reversible(self):
        mixed, problems = 0, []
        for rel, cls in self._migrations():
            ops, atomic = self._ops_and_atomic(cls)
            data = [o for o in ops if self._call_name(o) in ('RunPython', 'RunSQL')]
            if not data or len(data) == len(ops):
                continue
            mixed += 1
            if not atomic:
                problems.append(f'{rel}: atomic = False')
            problems.extend(self._irreversible(rel, data))
        self.assertGreaterEqual(mixed, 50)   # 60 at v3.17.912: the scan finds them
        self.assertEqual(problems, [])
