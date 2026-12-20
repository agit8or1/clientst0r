"""Migration tests that move the test database to an older schema and back
(roadmap 51.156 / 51.159). Test code only.

* `migrate_to(targets)` runs MigrationExecutor with the conditional-unique
  emulation handled like the `migrate` command does (core.mysql_partial_unique),
  which a bare `executor.migrate()` skips: on MariaDB/MySQL a reverse migration
  that removes a covered field would otherwise fail with error 1072.
  A target that a squashed migration replaced (roadmap 51.158: a test database
  is a new install, so it applied the squashed migration) is reached through
  the original migrations, which the test database also has recorded.
* `restore_latest_schema()` is for tearDown: it migrates forward to the latest
  state, checks that every model's table and columns exist (`schema_differences`),
  and, when either fails (MariaDB runs DDL outside transactions, so a failed
  migration can leave a table half-changed with the migration still recorded),
  rebuilds the test database's schema from scratch, so one failed migration test
  never breaks the classes that run after it. It then raises, so the failure is
  reported.
"""
import logging

from django.core.management import call_command
from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from core.mysql_partial_unique import executor_migrate

logger = logging.getLogger(__name__)


def migrate_to(targets, using='default'):
    """Migrate `using` to `targets`; returns the resulting project state."""
    executor = MigrationExecutor(connections[using])
    executor.loader.build_graph()
    if any(tuple(t) not in executor.loader.graph.nodes for t in targets):
        # Squashed away in this graph: plan with the original migrations. Django
        # records the originals of an applied squashed migration as applied too.
        executor.loader = OriginalsLoader(connections[using])
    return executor_migrate(executor, targets)


class OriginalsLoader(MigrationLoader):
    """The migration graph of the original migrations only: every squashed
    migration (roadmap 51.158) is taken out, anything that depends on it
    depends on the last migration it replaces, and its own applied record is
    ignored. For tests that move to, or inspect, a migration a squashed one
    replaces."""

    def __init__(self, connection, **kwargs):
        kwargs['replace_migrations'] = False
        super().__init__(connection, **kwargs)

    def build_graph(self):
        super().build_graph()
        for key, migration in self.replacements.items():
            if key in self.graph.nodes:
                self.graph.remove_replacement_node(key, migration.replaces)
            self.applied_migrations.pop(key, None)


def restore_latest_schema(using='default'):
    executor = MigrationExecutor(connections[using])
    executor.loader.build_graph()
    try:
        executor_migrate(executor, executor.loader.graph.leaf_nodes())
    except Exception as exc:
        logger.exception('migrating the test database back to the latest state failed; rebuilding its schema')
        failure = f'{type(exc).__name__}: {exc}'
        cause = exc
    else:
        # Every migration recorded as applied does not prove the tables match: a
        # migration that failed half-way on MariaDB stays recorded with columns gone.
        missing = schema_differences(using)
        if not missing:
            return
        failure, cause = 'schema differs from the models: ' + '; '.join(missing[:10]), None
        logger.error('test database %s; rebuilding its schema', failure)
    _rebuild_schema(using)
    raise AssertionError(f'the test database could not be migrated back to the latest state '
                         f'({failure}); its schema was rebuilt') from cause


def schema_differences(using='default'):
    """Tables and columns the current models need that the database lacks."""
    from django.apps import apps
    from django.db import router
    connection = connections[using]
    with connection.cursor() as cursor:
        tables = set(connection.introspection.table_names(cursor))
        missing = []
        for model in apps.get_models(include_auto_created=True):
            meta = model._meta
            if meta.proxy or not meta.managed or meta.swapped or not router.allow_migrate_model(using, model):
                continue
            if meta.db_table not in tables:
                missing.append(f'table {meta.db_table}')
                continue
            have = {col.name for col in connection.introspection.get_table_description(cursor, meta.db_table)}
            for field in meta.local_concrete_fields:
                if field.column and field.column not in have:
                    missing.append(f'column {meta.db_table}.{field.column}')
    return missing


def _rebuild_schema(using):
    """Drop every table of the test database and migrate it from empty, as test
    database creation does (post_migrate seeds the default rows again)."""
    connection = connections[using]
    if not _is_test_database(connection):
        raise RuntimeError('refusing to rebuild a database that is not a test database')
    with connection.cursor() as cursor:
        tables = connection.introspection.table_names(cursor)
    with connection.constraint_checks_disabled():
        with connection.cursor() as cursor:
            if connection.vendor == 'mysql':
                cursor.execute('SET FOREIGN_KEY_CHECKS = 0')
            # Virtual tables (SQLite full-text search) take their shadow tables with them:
            # retry until nothing is left that can be dropped.
            pending = list(tables)
            while pending:
                left = []
                for table in pending:
                    try:
                        cursor.execute(f'DROP TABLE IF EXISTS {connection.ops.quote_name(table)}')  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query -- quoted table names from introspection of the test database
                    except Exception:
                        left.append(table)
                if len(left) == len(pending):
                    raise RuntimeError(f'could not drop tables: {", ".join(left)}')
                pending = left
            if connection.vendor == 'mysql':
                cursor.execute('SET FOREIGN_KEY_CHECKS = 1')
    call_command('migrate', database=using, run_syncdb=True, interactive=False, verbosity=0)


def _is_test_database(connection):
    """Django's test runner names test databases test_<name> (SQLite: a test_*
    file or an in-memory database)."""
    name = str(connection.settings_dict['NAME'])
    base = name.replace('\\', '/').rsplit('/', 1)[-1]
    return base.startswith('test') or name == ':memory:' or 'mode=memory' in name
