"""Roadmap 51.159: conditional unique constraints hold on every database.

SQLite and PostgreSQL enforce them as partial unique indexes; on MariaDB/MySQL
core.mysql_partial_unique emulates them after migrate. The same assertions run
on both (the MariaDB CI job runs this module too).
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.apps import apps
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core import mysql_partial_unique as mpu


class ConditionalUniqueEnforcedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        cls.org = Organization.objects.create(name='Cond Unique Co', slug='cond-unique-co')

    def test_status_condition(self):
        from accounts.identity_models import AccessReview
        due = timezone.now() + timedelta(days=7)
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due)])
        # Closed reviews are not covered by the rule.
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='completed', due_at=due),
                                          AccessReview(organization=self.org, status='completed', due_at=due)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due)])

    def test_null_condition_and_null_fields(self):
        from pricing.models import PriceBook
        PriceBook.objects.bulk_create([PriceBook(organization=None, name='Install book')])
        # Same name for a customer: the install-level rule does not cover it.
        PriceBook.objects.bulk_create([PriceBook(organization=self.org, name='Install book')])
        with self.assertRaises(IntegrityError), transaction.atomic():
            PriceBook.objects.bulk_create([PriceBook(organization=None, name='Install book')])

    def test_update_into_a_conflict_is_refused(self):
        from accounts.identity_models import AccessReview
        due = timezone.now() + timedelta(days=7)
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due),
                                          AccessReview(organization=self.org, status='completed', due_at=due)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccessReview.objects.filter(status='completed').update(status='open')

    def test_every_constraint_enforced_on_mysql(self):
        if connection.vendor != 'mysql':
            self.skipTest('emulation only exists on MariaDB/MySQL; other databases enforce them natively')
        out = StringIO()
        call_command('check_conditional_unique', stdout=out)
        self.assertIn('All conditional unique constraints are enforced.', out.getvalue())


class PlanTouchesTests(SimpleTestCase):
    def test_only_altered_tables_are_dropped_before_a_migrate(self):
        from django.db import migrations, models

        class M(migrations.Migration):
            operations = [
                migrations.AddField('accessreview', 'note', models.TextField(default='')),
                migrations.AddIndex('accessreviewitem', models.Index(fields=['id'], name='x_idx')),
            ]
        plan = [(M('0999_x', 'accounts'), False)]
        tables = mpu.tables_touched(plan, apps)
        from accounts.identity_models import AccessReview, CredentialRotationTask
        self.assertIn(AccessReview._meta.db_table, tables)
        self.assertNotIn(CredentialRotationTask._meta.db_table, tables)

    def test_runpython_counts_for_its_whole_app(self):
        from django.db import migrations

        class M(migrations.Migration):
            operations = [migrations.RunPython(migrations.RunPython.noop)]
        tables = mpu.tables_touched([(M('0999_x', 'accounts'), False)], apps)
        from accounts.identity_models import AccessReview, CredentialRotationTask
        self.assertTrue({AccessReview._meta.db_table, CredentialRotationTask._meta.db_table} <= tables)

    def test_every_conditional_constraint_is_seen(self):
        names = {c.name for _m, c in mpu.conditional_constraints(apps)}
        self.assertIn('accounts_access_review_one_open_per_org', names)
        self.assertIn('psa_one_running_timer_per_user_per_ticket', names)
        self.assertGreaterEqual(len(names), 60)

    def test_column_names_fit_mysql_identifiers(self):
        for _m, c in mpu.conditional_constraints(apps):
            self.assertLessEqual(len(mpu.column_name(c.name)), 64)
            self.assertLessEqual(len(c.name), 64, c.name)

    def test_ddl_identifiers_are_checked(self):
        # Django's MySQL quote_name does not escape backticks: only plain identifiers reach DDL.
        editor = mock.MagicMock()
        editor.quote_name.side_effect = lambda n: f'`{n}`'
        quote = mpu._checked_quote(editor)
        self.assertEqual(quote('te_invobs_current_unique'), '`te_invobs_current_unique`')
        for bad in ('a`b', 'x y', '', 'a;DROP', 'a' * 65, None, 'é'):
            with self.assertRaises(ValueError, msg=repr(bad)):
                quote(bad)
        for model, constraint in mpu.conditional_constraints(apps):
            for name in [model._meta.db_table, constraint.name, mpu.column_name(constraint.name)] + \
                    [model._meta.get_field(f).column for f in constraint.fields]:
                self.assertRegex(name, mpu._IDENTIFIER, constraint.name)

    def test_rename_model_counts_under_both_names(self):
        # A forward plan names the table by the old model name, a reverse plan
        # (migrating back) by the new one: both must find the emulated table.
        from django.db import migrations
        from accounts.identity_models import AccessReview

        class M(migrations.Migration):
            operations = [migrations.RenameModel('OldReview', 'AccessReview')]
        self.assertIn(AccessReview._meta.db_table, mpu.tables_touched([(M('0999_x', 'accounts'), True)], apps))

    def test_nothing_drives_a_migration_executor_without_the_emulation(self):
        # MigrationExecutor sends no pre/post_migrate: a bare executor.migrate()
        # skips the emulation drop and fails on MariaDB (1072) when it removes a
        # covered field. Use core.testing_migrations.migrate_to / mpu.executor_migrate.
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        allowed = {Path('core/mysql_partial_unique.py'), Path('core/testing_migrations.py'),
                   Path('core/tests/test_conditional_unique.py')}
        offenders = []
        for path in root.rglob('*.py'):
            rel = path.relative_to(root)
            if rel.parts[0] in ('venv', 'node_modules') or rel.parts[0].startswith('.') or rel in allowed:
                continue
            text = path.read_text(errors='ignore')
            if 'MigrationExecutor' in text and re.search(r'executor\.migrate\(', text):
                offenders.append(str(rel))
        self.assertEqual(offenders, [])


class EmulationAroundSchemaChangesTests(SimpleTestCase):
    """On MariaDB a unique index that still names a column blocks dropping it
    (error 1072); the emulation must be dropped for the tables a plan alters,
    in either direction, before the plan runs."""
    ALIAS = 'mpu_scratch'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.databases = frozenset({cls.ALIAS})   # the scratch database is created by the test

    def _no_op_elsewhere(self):
        # SQLite/PostgreSQL enforce partial indexes natively: the emulation must do nothing there.
        self.assertEqual(mpu.drop_for_plan([(object(), False)], apps), [])
        self.assertEqual(mpu.reconcile(apps), {'created': [], 'kept': [], 'dropped': [], 'skipped': []})

    def test_removing_a_covered_field(self):
        if connection.vendor != 'mysql':
            return self._no_op_elsewhere()
        import tempfile
        from django.db import OperationalError, connections, migrations, models
        from django.test.utils import isolate_apps
        from core import testing_scratch_db as scratch_db

        with isolate_apps('core'):
            class MpuProbe(models.Model):
                org = models.IntegerField()
                ref = models.CharField(max_length=20)
                status = models.CharField(max_length=10)

                class Meta:
                    app_label = 'core'
                    db_table = 'core_mpu_probe'
                    constraints = [models.UniqueConstraint(fields=['org', 'ref'], condition=models.Q(status='open'),
                                                           name='core_mpu_probe_open')]

        class OnlyProbe:
            @staticmethod
            def get_models():
                return [MpuProbe]

        class M(migrations.Migration):
            operations = [migrations.AddField('mpuprobe', 'org', models.IntegerField())]

        tmp = tempfile.mkdtemp(prefix='mpu-')
        try:
            scratch_db.add(self.ALIAS, tmp, 'mpu', [MpuProbe])
            self.assertEqual(mpu.reconcile(OnlyProbe, using=self.ALIAS)['created'], ['core_mpu_probe_open'])
            field = MpuProbe._meta.get_field('org')
            with self.assertRaises(OperationalError):   # what a bare reverse migration ran into
                with connections[self.ALIAS].schema_editor(atomic=False) as editor:
                    editor.remove_field(MpuProbe, field)
            # Reverse plan of a migration that added the field: the table is cleared first.
            dropped = mpu.drop_for_plan([(M('0999_x', 'core'), True)], OnlyProbe, using=self.ALIAS)
            self.assertEqual(dropped, [('core_mpu_probe', mpu.column_name('core_mpu_probe_open'))])
            with connections[self.ALIAS].schema_editor(atomic=False) as editor:
                editor.remove_field(MpuProbe, field)
            self.assertEqual(mpu.existing(connections[self.ALIAS]), {})
        finally:
            scratch_db.remove(self.ALIAS)
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)

    def test_failed_migration_puts_the_rules_back(self):
        # Interrupted migration: executor_migrate released the table, the plan
        # failed half-way; the rules are reconciled again before the error propagates.
        if connection.vendor != 'mysql':
            return self._no_op_elsewhere()
        import tempfile
        from django.db import connections, migrations, models
        from django.test.utils import isolate_apps
        from core import testing_scratch_db as scratch_db

        with isolate_apps('core'):
            class MpuProbe2(models.Model):
                org = models.IntegerField()
                status = models.CharField(max_length=10)

                class Meta:
                    app_label = 'core'
                    db_table = 'core_mpu_probe2'
                    constraints = [models.UniqueConstraint(fields=['org'], condition=models.Q(status='open'),
                                                           name='core_mpu_probe2_open')]

        class OnlyProbe:
            @staticmethod
            def get_models():
                return [MpuProbe2]

        class M(migrations.Migration):
            operations = [migrations.AlterField('mpuprobe2', 'org', models.IntegerField())]

        class FailingExecutor:
            def __init__(self, conn):
                self.connection = conn
                self.loader = mock.MagicMock()

            def migration_plan(self, targets):
                return [(M('0999_x', 'core'), False)]

            def _create_project_state(self, with_applied_migrations=False):
                return mock.MagicMock(apps=OnlyProbe)

            def migrate(self, targets, plan=None, **kwargs):
                self.during_plan = mpu.existing(self.connection)   # released before the plan ran?
                raise RuntimeError('interrupted')

        tmp = tempfile.mkdtemp(prefix='mpu-')
        try:
            scratch_db.add(self.ALIAS, tmp, 'mpu2', [MpuProbe2])
            conn = connections[self.ALIAS]
            mpu.reconcile(OnlyProbe, using=self.ALIAS)
            self.assertEqual(len(mpu.existing(conn)), 1)
            failing = FailingExecutor(conn)
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                mpu.executor_migrate(failing, [('core', '0999_x')])
            self.assertEqual(failing.during_plan, {})
            self.assertEqual(len(mpu.existing(conn)), 1)
        finally:
            scratch_db.remove(self.ALIAS)
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
