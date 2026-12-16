"""Roadmap 51.160: migration tests can never leave a broken schema behind, and a
freshly migrated database matches the models (core/testing_migrations.py)."""
from unittest import mock

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase

from core import testing_migrations as tm


class RestoreLatestSchemaTests(SimpleTestCase):
    """Interrupted migration recovery: the decision logic, without the (very
    slow) real rebuild; the rebuild itself was exercised on MariaDB by hand."""

    def _run(self, migrate_error=None, differences=()):
        with mock.patch.object(tm, 'MigrationExecutor') as executor_cls, \
                mock.patch.object(tm, 'executor_migrate', side_effect=migrate_error) as migrate, \
                mock.patch.object(tm, 'schema_differences', return_value=list(differences)), \
                mock.patch.object(tm, '_rebuild_schema') as rebuild:
            executor_cls.return_value.loader.graph.leaf_nodes.return_value = [('x', '0001')]
            try:
                tm.restore_latest_schema()
            except AssertionError as exc:
                return migrate, rebuild, str(exc)
            return migrate, rebuild, None

    def test_latest_state_and_matching_schema_needs_nothing(self):
        migrate, rebuild, error = self._run()
        migrate.assert_called_once()
        rebuild.assert_not_called()
        self.assertIsNone(error)

    def test_failed_migration_rebuilds_and_fails(self):
        _m, rebuild, error = self._run(migrate_error=RuntimeError('(1060, "Duplicate column name")'))
        rebuild.assert_called_once_with('default')
        self.assertIn('Duplicate column name', error)

    def test_recorded_but_missing_columns_rebuild_and_fail(self):
        # The CI case: 0012 still recorded as applied after a half-done reversal.
        _m, rebuild, error = self._run(differences=['column threat_exposure_manufactureralias.manufacturer_id'])
        rebuild.assert_called_once_with('default')
        self.assertIn('manufacturer_id', error)

    def test_rebuild_refuses_a_database_that_is_not_a_test_database(self):
        fake = mock.MagicMock()
        fake.settings_dict = {'NAME': 'clientst0r'}
        with mock.patch.object(tm, 'connections', {'default': fake}):
            with self.assertRaises(RuntimeError):
                tm._rebuild_schema('default')
        fake.cursor.assert_not_called()

    def test_test_database_names(self):
        for name, ok in (('test_clientst0r', True), ('/x/test-dbs/test_ab12.sqlite3', True), (':memory:', True),
                         ('file:memorydb_default?mode=memory&cache=shared', True), ('clientst0r', False),
                         ('/home/a/db.sqlite3', False)):
            fake = mock.MagicMock()
            fake.settings_dict = {'NAME': name}
            self.assertEqual(tm._is_test_database(fake), ok, name)


class FreshInstallSchemaTests(TestCase):
    """The test database is a fresh install (every migration from empty): it has
    no pending migration and its tables match the models on every engine."""

    def test_no_pending_migration(self):
        executor = MigrationExecutor(connection)
        self.assertEqual(executor.migration_plan(executor.loader.graph.leaf_nodes()), [])

    def test_tables_match_the_models(self):
        self.assertEqual(tm.schema_differences(), [])
