"""Conditional unique constraints on MariaDB/MySQL (roadmap 51.159).

`UniqueConstraint(fields=..., condition=Q(...))` becomes a partial unique index
on SQLite and PostgreSQL. MariaDB has no partial indexes, so Django creates
nothing there (check models.W036) and the rule the code relies on — one open
review per customer, one running timer per user and ticket, an invoice once per
contract period, a provider refund recorded once, ... — was not enforced on
production installs.

This module gives every such constraint the same meaning on MariaDB/MySQL:

    ALTER TABLE t
      ADD COLUMN pu_<hash> TINYINT AS (IF(<condition>, 1, NULL)) VIRTUAL
        COMMENT 'clientst0r conditional unique <name> <fingerprint>',
      ADD UNIQUE INDEX <name> (pu_<hash>, <fields...>)

A row the condition does not cover has NULL in the extra column, and a unique
index never compares rows holding a NULL, so only covered rows are checked
against each other — exactly what a partial unique index does (including its
NULL handling for the constrained fields). The column is virtual (computed on
read, nothing stored) and invisible to Django: the ORM names its columns in
every INSERT and SELECT. It leads the index: MariaDB silently drops the index it
created for a foreign key when another index starts with that key's column, and
then refuses to drop that other index — an index starting with the virtual
column never takes over a foreign key's index.

Reconciled after every `migrate` (post_migrate, from the migrated state, so
it follows the constraints the migrations define, including added, changed and
removed ones). Before a migrate, the emulation is dropped from the tables that
migration plan alters, so a field change never collides with the extra column,
and it is rebuilt afterwards. That matters in both directions: MariaDB refuses to
drop or rename a column that a multi-column unique index or a virtual column's
expression still names (error 1072 / 1054), and Django's RemoveConstraint is a
no-op there for conditional constraints, so a migration that removes a covered
field (or a reverse migration that un-adds one) would fail half-way through.
Only the `migrate` command sends pre_migrate/post_migrate: code that drives a
MigrationExecutor itself (migration tests) must call `executor_migrate()`. Existing rows that already break a rule are not
touched or deleted: that constraint is skipped with a warning naming it, and
`manage.py check_conditional_unique` reports it until the duplicates are resolved.
No-op on every other database.
"""
import hashlib
import logging
import re

from django.db import connections, router
from django.db.models import UniqueConstraint

logger = logging.getLogger('core')

COMMENT_PREFIX = 'clientst0r conditional unique '
LAYOUT = 2  # 2: the virtual column leads the index
COLUMN_PREFIX = 'pu_'


_IDENTIFIER = re.compile(r'^[A-Za-z0-9_$]{1,64}$')


def _checked_quote(schema_editor):
    """quote_name that refuses anything but a plain MySQL identifier: the backend
    does not escape backticks, and DDL identifiers cannot be bound as parameters."""
    def quote(name):
        if not isinstance(name, str) or not _IDENTIFIER.match(name):
            raise ValueError(f'refusing an unexpected SQL identifier: {name!r}')
        return schema_editor.quote_name(name)
    return quote


def _applies(connection):
    return connection.vendor == 'mysql'


def column_name(constraint_name):
    return COLUMN_PREFIX + hashlib.sha256(constraint_name.encode()).hexdigest()[:16]


def conditional_constraints(apps):
    """(model, constraint) for every conditional, field-based UniqueConstraint."""
    for model in apps.get_models():
        meta = model._meta
        if meta.proxy or not meta.managed or meta.swapped:
            continue
        for constraint in meta.constraints:
            if (isinstance(constraint, UniqueConstraint) and constraint.condition is not None
                    and constraint.fields and not constraint.expressions):
                yield model, constraint


def _wanted(model, constraint, schema_editor):
    """The DDL pieces for one constraint (raises on anything it cannot express)."""
    quote = _checked_quote(schema_editor)
    condition = constraint._get_condition_sql(model, schema_editor)
    columns = [model._meta.get_field(name).column for name in constraint.fields]
    col = column_name(constraint.name)
    fingerprint = hashlib.sha256(repr((LAYOUT, model._meta.db_table, columns, condition)).encode()).hexdigest()[:12]
    comment = f'{COMMENT_PREFIX}{constraint.name} {fingerprint}'
    return {
        'table': model._meta.db_table,
        'name': constraint.name,
        'column': col,
        'comment': comment,
        'add': (f'ALTER TABLE {quote(model._meta.db_table)} '
                f'ADD COLUMN {quote(col)} TINYINT AS (IF({condition}, 1, NULL)) VIRTUAL '
                f'COMMENT {schema_editor.quote_value(comment)}, '
                f'ADD UNIQUE INDEX {quote(constraint.name)} ({", ".join(quote(c) for c in [col] + columns)})'),
    }


def _has_duplicates(model, constraint, using):
    """Do existing rows already break the rule? Rows with a NULL in a
    constrained field never collide in a unique index."""
    from django.db.models import Count
    rows = model._base_manager.using(using).filter(constraint.condition)
    for name in constraint.fields:
        rows = rows.filter(**{f'{name}__isnull': False})
    return (rows.order_by().values(*constraint.fields).annotate(_n=Count('pk'))
            .filter(_n__gt=1).exists())


def existing(connection, tables=None):
    """{(table, column): comment} of the emulation columns in this database."""
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT TABLE_NAME, COLUMN_NAME, COLUMN_COMMENT FROM information_schema.COLUMNS '
            'WHERE TABLE_SCHEMA = DATABASE() AND COLUMN_NAME LIKE %s AND COLUMN_COMMENT LIKE %s',
            [COLUMN_PREFIX + '%', COMMENT_PREFIX + '%'])
        rows = cursor.fetchall()
    return {(t, c): comment for t, c, comment in rows if tables is None or t in tables}


def _drop(schema_editor, table, column, comment):
    quote = _checked_quote(schema_editor)
    name = comment[len(COMMENT_PREFIX):].rsplit(' ', 1)[0]
    keep = ''
    with schema_editor.connection.cursor() as cursor:
        # An index of the first layout (fields first) may be the one a foreign
        # key on its first column relies on; give that key an index of its own.
        cursor.execute(
            'SELECT s.COLUMN_NAME FROM information_schema.STATISTICS s '
            'JOIN information_schema.KEY_COLUMN_USAGE k ON k.TABLE_SCHEMA = s.TABLE_SCHEMA '
            'AND k.TABLE_NAME = s.TABLE_NAME AND k.COLUMN_NAME = s.COLUMN_NAME '
            'AND k.REFERENCED_TABLE_NAME IS NOT NULL '
            'WHERE s.TABLE_SCHEMA = DATABASE() AND s.TABLE_NAME = %s AND s.INDEX_NAME = %s AND s.SEQ_IN_INDEX = 1',
            [table, name])
        row = cursor.fetchone()
    if row:
        keep = f'ADD INDEX IF NOT EXISTS {quote((name + "_fk")[-64:])} ({quote(row[0])}), '
    # Identifiers only (no values): table, index and column names from information_schema and this
    # module's own comments, quoted by the backend; DDL identifiers cannot be bound as parameters.
    schema_editor.execute(f'ALTER TABLE {quote(table)} {keep}DROP INDEX {quote(name)}, DROP COLUMN {quote(column)}')  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query, python.lang.security.audit.formatted-sql-query.formatted-sql-query -- quoted identifiers only, no user input


def _table_names(connection):
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def reconcile(apps, using='default', verbosity=1, stdout=None):
    """Make the emulation match `apps` (a migration state or the app registry).

    Returns {'created': [...], 'kept': [...], 'dropped': [...], 'skipped': [(name, reason)]}.
    """
    connection = connections[using]
    result = {'created': [], 'kept': [], 'dropped': [], 'skipped': []}
    if not _applies(connection):
        return result
    tables = _table_names(connection)
    have = existing(connection)
    with connection.schema_editor(atomic=False) as editor:
        wanted = []
        for model, constraint in conditional_constraints(apps):
            if not router.allow_migrate_model(using, model) or model._meta.db_table not in tables:
                continue
            try:
                wanted.append((model, constraint, _wanted(model, constraint, editor)))
            except Exception as exc:  # a condition SQL cannot express without a join
                result['skipped'].append((constraint.name, f'cannot express: {exc}'))
        current = {(spec['table'], spec['column']): spec['comment'] for _m, _c, spec in wanted}
        # First drop everything that is not exactly wanted (changed or removed
        # constraints, older layouts), so a rebuilt index can take its name.
        for (table, column), comment in have.items():
            if current.get((table, column)) != comment and table in tables:
                _drop(editor, table, column, comment)
                result['dropped'].append(comment[len(COMMENT_PREFIX):].rsplit(' ', 1)[0])
        for model, constraint, spec in wanted:
            if have.get((spec['table'], spec['column'])) == spec['comment']:
                result['kept'].append(constraint.name)
                continue
            if _has_duplicates(model, constraint, using):
                result['skipped'].append((constraint.name, 'existing rows already break it'))
                continue
            try:
                editor.execute(spec['add'])
            except Exception as exc:  # e.g. key too long for the index
                result['skipped'].append((constraint.name, str(exc)))
                continue
            result['created'].append(constraint.name)
    for name, reason in result['skipped']:
        logger.warning('conditional unique constraint %s not enforced on this database: %s', name, reason)
        if stdout is not None and verbosity:
            stdout.write(f'  WARNING: conditional unique constraint {name} not enforced: {reason}\n')
    if stdout is not None and verbosity >= 2 and (result['created'] or result['dropped']):
        stdout.write(f"  Conditional unique constraints: {len(result['created'])} created, "
                     f"{len(result['dropped'])} dropped, {len(result['kept'])} unchanged\n")
    return result


# Operations that change a table's columns or the table itself.
_TOUCHING = ('AddField', 'AlterField', 'RemoveField', 'RenameField', 'DeleteModel', 'RenameModel',
             'AlterModelTable', 'AlterUniqueTogether', 'RunSQL', 'RunPython', 'SeparateDatabaseAndState')


def tables_touched(plan, apps):
    """db_table names of the models the plan's schema operations touch.

    RunSQL / RunPython / SeparateDatabaseAndState can do anything: when the plan
    holds one of them in an app, every emulated table of that app counts.
    """
    touched, whole_apps = set(), set()
    for migration, _backwards in plan or ():
        for operation in migration.operations:
            kind = type(operation).__name__
            if kind not in _TOUCHING:
                continue
            name = getattr(operation, 'model_name', None) or getattr(operation, 'old_name', None) \
                or getattr(operation, 'name', None)
            if kind in ('RunSQL', 'RunPython', 'SeparateDatabaseAndState') or not name:
                whole_apps.add(migration.app_label)
                continue
            touched.add((migration.app_label, name.lower()))
            if kind == 'RenameModel':
                # A forward plan names the table by the old name, a reverse plan by the new one.
                touched.add((migration.app_label, operation.new_name.lower()))
    tables = set()
    for model, _constraint in conditional_constraints(apps):
        key = (model._meta.app_label, model._meta.model_name)
        if key in touched or key[0] in whole_apps:
            tables.add(model._meta.db_table)
    return tables


def drop_for_plan(plan, apps, using='default'):
    """Before migrating: drop the emulation from tables the plan alters."""
    connection = connections[using]
    if not _applies(connection) or not plan:
        return []
    tables = tables_touched(plan, apps)
    if not tables:
        return []
    have = existing(connection, tables)
    if not have:
        return []
    with connection.schema_editor(atomic=False) as editor:
        for (table, column), comment in have.items():
            _drop(editor, table, column, comment)
    return sorted(have)


def executor_migrate(executor, targets, **kwargs):
    """`executor.migrate(targets)` with the emulation handled as the `migrate`
    command handles it: dropped from the tables the plan alters before, and
    reconciled with the resulting state after (forward and reverse plans).

    MigrationExecutor sends no pre_migrate/post_migrate signal, so without this
    a reverse migration that removes a field covered by an emulated constraint
    fails on MariaDB/MySQL with error 1072 and leaves the schema half-migrated.
    Returns the executor's resulting project state. Same as executor.migrate on
    every other database.
    """
    connection = executor.connection
    plan = executor.migration_plan(targets)
    if _applies(connection) and plan:
        drop_for_plan(plan, executor._create_project_state(with_applied_migrations=True).apps,
                      using=connection.alias)
    try:
        state = executor.migrate(targets, plan=plan, **kwargs)
    except Exception:
        # MariaDB runs DDL outside transactions: the plan may have stopped half-way.
        # Put the rules back on every table that still matches the recorded
        # migrations (a constraint whose columns are gone is skipped and logged)
        # and let the migration error propagate.
        if _applies(connection):
            try:
                executor.loader.build_graph()
                reconcile(executor._create_project_state(with_applied_migrations=True).apps,
                          using=connection.alias)
            except Exception:
                logger.exception('conditional unique constraints could not be reconciled after a failed migration')
        raise
    if _applies(connection):
        state.clear_delayed_apps_cache()
        reconcile(state.apps, using=connection.alias)
    return state


def pre_migrate_handler(sender, app_config=None, using='default', plan=None, apps=None, **kwargs):
    if apps is None:
        return
    try:
        drop_for_plan(plan, apps, using=using)
    except Exception:
        logger.exception('dropping conditional unique emulation before migrate failed')
        raise


def post_migrate_handler(sender, app_config=None, using='default', verbosity=1, apps=None, stdout=None, **kwargs):
    # Never fail a migrate that already applied: every constraint that could not
    # be created is logged and reported by `manage.py check_conditional_unique`.
    if apps is None:  # flush and other callers that send no migration state
        from django.apps import apps as global_apps
        apps = global_apps
    try:
        reconcile(apps, using=using, verbosity=verbosity, stdout=stdout)
    except Exception:
        logger.exception('conditional unique constraints could not be reconciled')
        if stdout is not None:
            stdout.write('  WARNING: conditional unique constraints could not be reconciled; '
                         'run manage.py check_conditional_unique\n')
