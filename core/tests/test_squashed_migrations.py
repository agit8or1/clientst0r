"""Squashed migrations for new installs (roadmap 51.158).

A new database applies the squashed migrations; a database that applied the
original migrations keeps them and Django records the squashed ones as
applied; a database part way through a squashed range continues with the
originals. These tests check, without migrating a database, that the squashed
files describe exactly the models the originals do, and that the migration
graph is valid and complete for a new, an up-to-date and a part-way database;
and that the two operations the squashed files use (core/migration_ops.py)
behave like the operations they stand for. The schema and data of real
migrated databases are compared by the rehearsals recorded in docs/ROADMAP.md
(51.158).
"""
import sys
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db import connection, migrations, models
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ProjectState
from django.db.migrations.writer import MigrationWriter
from django.test import SimpleTestCase, TransactionTestCase

from core.migration_ops import AddFields, CreateModels, FlushDeferredSQL

BASE = Path(settings.BASE_DIR).resolve()


def _loader(replace=True, applied=None):
    if applied is None:
        return MigrationLoader(None, ignore_no_migrations=True, replace_migrations=replace)

    class Recorder:
        def __init__(self, connection):
            pass

        def applied_migrations(self):
            return {key: None for key in applied}

    with mock.patch('django.db.migrations.loader.MigrationRecorder', Recorder):
        return MigrationLoader(object(), ignore_no_migrations=True, replace_migrations=replace)


def _project(migration):
    path = Path(sys.modules[migration.__module__].__file__).resolve()
    return BASE in path.parents and 'venv' not in path.parts and 'site-packages' not in path.parts


def _ser(value):
    return MigrationWriter.serialize(value)[0]


def _models(state):
    out = {}
    for key, ms in state.models.items():
        out[key] = (
            sorted((name, _ser(f)) for name, f in ms.fields.items()),
            sorted((k, sorted(map(_ser, v)) if isinstance(v, (list, tuple, set)) else _ser(v))
                   for k, v in ms.options.items()),
            _ser(ms.bases),
            _ser(list(ms.managers)),
        )
    return out


class _Data:
    loaded = None

    @classmethod
    def get(cls):
        if cls.loaded is None:
            raw = _loader(replace=False)
            squashes = {k: m for k, m in raw.disk_migrations.items() if m.replaces and _project(m)}
            originals = {k: m for k, m in raw.disk_migrations.items() if not m.replaces}
            cls.loaded = raw, squashes, originals
        return cls.loaded


def _originals_order(raw):
    """Topological order of the original migrations only (squashed nodes skipped)."""
    seen, order = set(), []
    for leaf in sorted(raw.graph.leaf_nodes()):
        for node in raw.graph.forwards_plan(leaf):
            if node not in seen:
                seen.add(node)
                if not raw.graph.nodes[node].replaces:
                    order.append(node)
    return order


class SquashedSetTests(SimpleTestCase):
    def test_squashed_migrations_exist_and_replace_existing_originals_once(self):
        _raw, squashes, originals = _Data.get()
        self.assertGreater(len(squashes), 20)
        owner = {}
        for key, m in squashes.items():
            self.assertTrue(m.replaces, key)
            for r in m.replaces:
                r = tuple(r)
                self.assertEqual(r[0], key[0], f'{key} replaces a migration of another app: {r}')
                self.assertIn(r, originals, f'{key} replaces {r}, which is not on disk')
                self.assertNotIn(r, owner, f'{r} is replaced by both {owner.get(r)} and {key}')
                owner[r] = key

    def test_replaced_originals_are_plain_migrations(self):
        """Never a squash of a squash; nothing that runs before them; every one atomic."""
        _raw, squashes, originals = _Data.get()
        for key, m in squashes.items():
            for r in m.replaces:
                self.assertFalse(originals[tuple(r)].run_before, r)
                self.assertTrue(originals[tuple(r)].atomic, r)
            self.assertTrue(m.atomic, key)


class SquashedStateTests(SimpleTestCase):
    def test_new_install_models_match_the_original_history(self):
        raw, _squashes, _originals = _Data.get()
        state = ProjectState(real_apps=raw.unmigrated_apps)
        for node in _originals_order(raw):
            state = raw.graph.nodes[node].mutate_state(state, preserve=False)
        a, b = _models(state), _models(_loader(replace=True).project_state())
        self.assertEqual(sorted(a), sorted(b))
        different = [k for k in a if a[k] != b[k]]
        self.assertEqual(different, [], 'models whose squashed definition differs from the originals')


class SquashedGraphTests(SimpleTestCase):
    def _plan(self, loader):
        seen, plan = set(), []
        for leaf in sorted(loader.graph.leaf_nodes()):
            for node in loader.graph.forwards_plan(leaf):
                if node not in seen and node not in loader.applied_migrations:
                    seen.add(node)
                    plan.append(node)
        return plan

    def test_new_database_applies_squashed_migrations_only(self):
        _raw, squashes, _originals = _Data.get()
        plan = set(self._plan(_loader(applied=set())))
        for key, m in squashes.items():
            self.assertIn(key, plan)
            self.assertFalse(plan & {tuple(r) for r in m.replaces}, key)

    def test_up_to_date_database_records_squashed_ones_and_has_nothing_to_do(self):
        _raw, squashes, originals = _Data.get()
        loader = _loader(applied=set(originals))
        self.assertEqual(self._plan(loader), [])
        for key in squashes:
            self.assertIn(key, loader.applied_migrations)

    def test_part_way_database_continues_with_the_originals(self):
        """For every squashed range of more than one migration: a database that stopped in the middle of it."""
        raw, squashes, _originals = _Data.get()
        for key, m in sorted(squashes.items()):
            if len(m.replaces) < 2:
                continue
            middle = tuple(m.replaces[len(m.replaces) // 2 - 1])
            applied = {n for n in raw.graph.forwards_plan(middle) if not raw.graph.nodes[n].replaces}
            with self.subTest(squashed=key):
                plan = self._plan(_loader(applied=applied))
                self.assertNotIn(key, plan)
                rest = [tuple(r) for r in m.replaces if tuple(r) not in applied]
                self.assertTrue(rest)
                for r in rest:
                    self.assertIn(r, plan)
                self.assertFalse(set(plan) & applied)


def _toy_ops():
    return [
        migrations.CreateModel(
            name='SqBook',
            fields=[('id', models.AutoField(primary_key=True)),
                    ('shelf', models.ForeignKey('core.SqShelf', on_delete=models.CASCADE, related_name='books')),
                    ('owner', models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)),
                    ('tags', models.ManyToManyField('core.SqTag', blank=True))],
            options={'indexes': [models.Index(fields=['shelf'], name='sq_book_shelf_idx')]}),
        migrations.CreateModel(
            name='SqShelf',
            fields=[('id', models.AutoField(primary_key=True)),
                    ('favourite', models.ForeignKey('core.SqBook', null=True, on_delete=models.SET_NULL,
                                                    related_name='+'))]),
        migrations.CreateModel(
            name='SqTag',
            fields=[('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=20))]),
    ]


def _auth_state():
    return _loader(replace=True).project_state(('auth', '0012_alter_user_first_name_max_length'))


class CreateModelsOperationTests(SimpleTestCase):
    def test_same_state_as_one_create_model_after_another(self):
        one = _auth_state()
        one.apps  # rendered, as during migrate
        for op in _toy_ops():
            op.state_forwards('core', one)
        bulk = _auth_state()
        bulk.apps
        CreateModels(_toy_ops()).state_forwards('core', bulk)
        self.assertEqual(_models(one), _models(bulk))
        book = bulk.apps.get_model('core', 'SqBook')
        self.assertIs(book._meta.get_field('shelf').related_model, bulk.apps.get_model('core', 'SqShelf'))
        self.assertIs(book._meta.get_field('tags').related_model, bulk.apps.get_model('core', 'SqTag'))
        shelf = bulk.apps.get_model('core', 'SqShelf')
        self.assertIs(shelf._meta.get_field('favourite').related_model, book)

    def test_only_create_model_operations(self):
        with self.assertRaises(TypeError):
            CreateModels([migrations.DeleteModel('x')])

    def test_flush_changes_no_state(self):
        state = _auth_state()
        before = _models(state)
        FlushDeferredSQL().state_forwards('core', state)
        self.assertEqual(_models(state), before)


class CreateModelsDatabaseTests(TransactionTestCase):
    """The tables, indexes and foreign keys are created (and dropped) as by single CreateModel steps."""

    # Restore migration-seeded rows (content types, permissions) after the
    # flush, so suites that run later still find them.
    serialized_rollback = True

    def test_creates_and_drops_the_tables(self):
        before = _auth_state()
        before.apps
        after = before.clone()
        op = CreateModels(_toy_ops())
        op.state_forwards('core', after)
        tables = ['core_sqbook', 'core_sqshelf', 'core_sqtag', 'core_sqbook_tags']
        with connection.schema_editor() as editor:
            op.database_forwards('core', editor, before, after)
            self.assertTrue(editor.deferred_sql)   # the named index waits for the end of the step
            FlushDeferredSQL().database_forwards('core', editor, after, after)
            self.assertEqual(editor.deferred_sql, [])
        try:
            self.assertTrue(set(tables) <= set(connection.introspection.table_names()))
            with connection.cursor() as cur:
                constraints = connection.introspection.get_constraints(cur, 'core_sqbook')
            shelf_fk = [c for c in constraints.values() if c['foreign_key'] and c['columns'] == ['shelf_id']]
            self.assertIn('sq_book_shelf_idx', constraints)
            self.assertEqual(shelf_fk[0]['foreign_key'][0], 'core_sqshelf')
        finally:
            with connection.schema_editor() as editor:
                op.database_backwards('core', editor, after, before)
        self.assertFalse(set(tables) & set(connection.introspection.table_names()))


class OriginalsLoaderTests(SimpleTestCase):
    """core.testing_migrations: migration tests reach migrations a squashed one replaced."""

    databases = {'default'}   # migrate_to reads django_migrations (nothing is migrated here)

    def test_graph_has_the_originals_only(self):
        from core.testing_migrations import OriginalsLoader
        _raw, squashes, originals = _Data.get()
        loader = OriginalsLoader(None, ignore_no_migrations=True)
        self.assertEqual(set(loader.graph.nodes), set(originals))
        for m in squashes.values():
            replaced = tuple(m.replaces[-1])
            self.assertTrue(loader.project_state(replaced).models, replaced)   # a node of this graph
            break

    def test_migrate_to_a_replaced_migration_uses_the_original_history(self):
        from core import testing_migrations as tm
        _raw, squashes, _originals = _Data.get()
        target = tuple(next(iter(squashes.values())).replaces[0])
        with mock.patch.object(tm, 'executor_migrate', side_effect=lambda ex, targets: ex) as run:
            executor = tm.migrate_to([target])
        run.assert_called_once()
        self.assertIsInstance(executor.loader, tm.OriginalsLoader)
        self.assertIn(target, executor.loader.graph.nodes)


class PreflightSquashedMessageTests(SimpleTestCase):
    """The update check does not count squashed migrations as work for an existing install."""

    def _check(self, added):
        from core.upgrade import preflight
        target = mock.Mock(sha='b' * 40)
        with mock.patch.object(preflight, 'new_migrations', return_value=added), \
                mock.patch('django.db.migrations.executor.MigrationExecutor') as executor:
            executor.return_value.migration_plan.return_value = []
            return preflight.check_pending_migrations(target, 'a' * 40)

    def test_squashed_files_are_named_apart(self):
        check = self._check(['core/migrations/0160_new_thing.py',
                             'core/migrations/0001_initial_squashed_0103_x.py',
                             'hardware/migrations/0001_initial_squashed.py'])
        self.assertEqual(check.status, 'ok')
        self.assertIn('adds 1 migration(s): core.0160_new_thing', check.detail)
        self.assertIn('2 squashed migration(s) for new installs', check.detail)
        self.assertNotIn('0103_x', check.detail)

    def test_only_squashed_files(self):
        check = self._check(['core/migrations/0001_initial_squashed_0103_x.py'])
        self.assertIn('adds no migrations', check.detail)
        self.assertIn('1 squashed migration(s)', check.detail)


class CreateModelsBackwardsForeignKeyTests(SimpleTestCase):
    """MariaDB/MySQL refuse to drop a table another table still references
    (error 1451; their DROP TABLE ignores CASCADE). Reversing a CreateModels
    step drops the tables last-created first, so the constraints that point at
    a model created later in the step (forward references and cycles, which
    the squashed migrations have) are dropped before any table."""

    def _run(self, vendor):
        before = _auth_state()
        before.apps
        after = before.clone()
        op = CreateModels(_toy_ops())
        op.state_forwards('core', after)
        executed = []
        editor = mock.Mock()
        editor.connection.vendor = vendor
        editor.connection.features.supports_foreign_keys = True
        editor._constraint_names.side_effect = (
            lambda model, columns, foreign_key: [f'fk:{model._meta.db_table}.{columns[0]}'])
        editor._delete_fk_sql.side_effect = lambda model, name: f'DROP {name}'
        editor.execute.side_effect = executed.append
        with mock.patch.object(migrations.CreateModel, 'database_backwards',
                               side_effect=lambda app, ed, f, t: executed.append('drop tables')):
            op.database_backwards('core', editor, after, before)
        return executed

    def test_forward_references_are_dropped_before_the_tables(self):
        executed = self._run('mysql')
        self.assertEqual(sorted(executed[:2]), ['DROP fk:core_sqbook.shelf_id', 'DROP fk:core_sqbook_tags.sqtag_id'])
        self.assertEqual(executed[2:], ['drop tables'] * 3)
        # References to models created earlier (or outside the step) are left to the table drops.
        self.assertNotIn('DROP fk:core_sqshelf.favourite_id', executed)
        self.assertNotIn('DROP fk:core_sqbook.owner_id', executed)
        self.assertNotIn('DROP fk:core_sqbook_tags.sqbook_id', executed)

    def test_sqlite_needs_nothing(self):
        self.assertEqual(self._run('sqlite'), ['drop tables'] * 3)


class FirstPendingMigrationTests(SimpleTestCase):
    """The upgrade rehearsal's half-applied migration and the migration doctor
    examine the first unapplied migration of each app as the loader sees it:
    a squashed migration whose replaced migrations are all recorded is applied,
    and part way through its range the replaced migrations are used."""

    KEY = ('accounts', '0001_initial_squashed_0073_retire_classic_dashboard')

    def _first(self, applied):
        from core.upgrade.doctor import first_pending_per_app
        return dict(first_pending_per_app(_loader(applied=applied)))

    def test_up_to_date_database_has_none(self):
        _raw, _squashes, originals = _Data.get()
        self.assertEqual(self._first(set(originals)), {})

    def test_fully_recorded_squash_is_not_pending(self):
        _raw, squashes, originals = _Data.get()
        replaced = {tuple(r) for r in squashes[self.KEY].replaces}
        later = [n for n in originals if n[0] == 'accounts' and n not in replaced]
        self.assertTrue(later)
        first = self._first(set(originals) - set(later))
        self.assertEqual(first['accounts'], '0074_security_identity_squashed_0084_dashboard_layout_v2')

    def test_part_way_through_a_squashed_range_the_next_original_is_pending(self):
        _raw, squashes, originals = _Data.get()
        replaces = [tuple(r) for r in squashes[self.KEY].replaces]
        middle = replaces[len(replaces) // 2 - 1]
        applied = set(originals) - {r for r in replaces[len(replaces) // 2:]}
        applied -= {n for n in originals if n[0] == 'accounts' and n not in replaces}
        self.assertIn(middle, applied)
        self.assertEqual(self._first(applied)['accounts'], replaces[len(replaces) // 2][1])

    def test_new_database_starts_with_the_squash(self):
        self.assertEqual(self._first(set())['accounts'], self.KEY[1])


def _new_columns():
    return [('ready', models.BooleanField(default=False)),
            ('note', models.CharField(blank=True, max_length=20)),
            ('limit', models.IntegerField(null=True))]


class AddFieldsOperationTests(SimpleTestCase):
    def test_same_state_as_one_add_field_after_another(self):
        base = _auth_state()
        CreateModels(_toy_ops()).state_forwards('core', base)
        model = _toy_ops()[0].name
        bulk, single = base.clone(), base.clone()
        bulk.apps, single.apps  # noqa: B018 - rendered, as while migrating
        AddFields(model, _new_columns()).state_forwards('core', bulk)
        for name, field in _new_columns():
            migrations.AddField(model, name, field).state_forwards('core', single)
        self.assertEqual(_models(bulk), _models(single))
        names = {f.name for f in bulk.apps.get_model('core', model)._meta.get_fields()}
        self.assertLessEqual({'ready', 'note', 'limit'}, names)

    def test_refuses_columns_that_need_more_than_a_fixed_default(self):
        for field in (models.ForeignKey('auth.User', models.CASCADE), models.CharField(max_length=5, unique=True),
                      models.JSONField(default=dict), models.IntegerField(null=True, default=5),
                      models.IntegerField(db_default=7), models.CharField(max_length=5, db_index=True)):
            with self.subTest(field=type(field).__name__), self.assertRaises(TypeError):
                AddFields('x', [('value', field)])


class AddFieldsDatabaseTests(TransactionTestCase):
    """The table ends up exactly as after the same AddField operations, rows kept."""

    serialized_rollback = True

    def _table(self, table):
        with connection.cursor() as cursor:
            columns = {c.name: (c.type_code, c.null_ok, c.default)
                       for c in connection.introspection.get_table_description(cursor, table)}
            return columns, connection.introspection.get_constraints(cursor, table)

    def _run(self, operations):
        start = ProjectState()
        create = migrations.CreateModel('AddFieldsToy', [
            ('id', models.BigAutoField(primary_key=True)), ('name', models.CharField(max_length=9, unique=True))])
        create.state_forwards('core', start)
        states = [start]
        for op in operations:
            states.append(states[-1].clone())
            op.state_forwards('core', states[-1])
        with connection.schema_editor() as editor:
            create.database_forwards('core', editor, ProjectState(), start)
        try:
            start.apps.get_model('core', 'AddFieldsToy').objects.create(name='kept')
            before = self._table('core_addfieldstoy')
            with connection.schema_editor() as editor:
                for i, op in enumerate(operations):
                    op.database_forwards('core', editor, states[i], states[i + 1])
            row = states[-1].apps.get_model('core', 'AddFieldsToy').objects.values('name', 'ready', 'note', 'limit').get()
            after = self._table('core_addfieldstoy')
            with connection.schema_editor() as editor:
                for i, op in reversed(list(enumerate(operations))):
                    op.database_backwards('core', editor, states[i + 1], states[i])
            self.assertEqual(self._table('core_addfieldstoy'), before)
            self.assertEqual(start.apps.get_model('core', 'AddFieldsToy').objects.get().name, 'kept')
        finally:
            with connection.schema_editor() as editor:
                create.database_backwards('core', editor, start, ProjectState())
        return row, after

    def test_same_table_as_single_steps_and_back(self):
        row, bulk = self._run([AddFields('AddFieldsToy', _new_columns())])
        self.assertEqual(row, {'name': 'kept', 'ready': False, 'note': '', 'limit': None})
        single_row, single = self._run([migrations.AddField('AddFieldsToy', n, f) for n, f in _new_columns()])
        self.assertEqual((row, bulk[0], sorted(c['columns'] for c in bulk[1].values())),
                         (single_row, single[0], sorted(c['columns'] for c in single[1].values())))
