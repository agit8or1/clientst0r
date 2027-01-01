"""Migration operations that apply several steps as one (roadmap 51.158).

Django runs the statements a schema editor defers (indexes of a new table,
foreign-key constraints on MariaDB/MySQL, ...) when a migration ends. A
squashed migration puts the work of many migrations into one, so a later step
of it can need an index or constraint an earlier step only queued: renaming or
dropping that index, altering that column, or a data step that relies on it.
`FlushDeferredSQL` runs the queued statements at that point, which is exactly
what the end of the original migration did. It changes no model state.

Keep this module: migration files import it by path.
"""
from django.db.migrations.operations.base import Operation


class FlushDeferredSQL(Operation):
    """Run the schema editor's deferred statements now (as the end of a migration does)."""

    reduces_to_sql = True
    reversible = True

    def deconstruct(self):
        return (self.__class__.__qualname__, [], {})

    def state_forwards(self, app_label, state):
        pass

    @staticmethod
    def _flush(schema_editor):
        pending, schema_editor.deferred_sql = list(schema_editor.deferred_sql), []
        for sql in pending:
            schema_editor.execute(sql)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        self._flush(schema_editor)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        self._flush(schema_editor)

    def describe(self):
        return 'Run the deferred schema statements queued so far'

    @property
    def migration_name_fragment(self):
        return 'flush_deferred_sql'

    def references_model(self, name, app_label):
        # A barrier for the optimizer: nothing is folded across it.
        return True


class CreateModels(Operation):
    """Several `CreateModel` operations of one app applied as one step.

    The model state and the tables are exactly those of the same CreateModel
    operations one after another; only the migration state is rendered once
    for all of them instead of once per model. With this project's ~880
    interrelated models, re-rendering after every CreateModel that points at
    a widely used model (customer, user) is most of the time a new database
    spends migrating. The tables may refer to each other in any order: SQLite
    does not check a reference when a table is created and MariaDB/MySQL add
    foreign keys as deferred statements, after the tables exist.
    """

    reduces_to_sql = True
    reversible = True

    def __init__(self, operations):
        self.operations = list(operations)
        for op in self.operations:
            if type(op).__name__ != 'CreateModel':
                raise TypeError(f'CreateModels takes CreateModel operations, not {type(op).__name__}')

    def deconstruct(self):
        return (self.__class__.__qualname__, [self.operations], {})

    def state_forwards(self, app_label, state):
        from django.db.migrations.state import ModelState
        keys = []
        for op in self.operations:
            key = (app_label, op.name_lower)
            # ProjectState.add_model() without its per-model reload.
            state.models[key] = ModelState(app_label, op.name, list(op.fields), dict(op.options),
                                           tuple(op.bases), list(op.managers))
            if state._relations is not None:
                state.resolve_model_relations(key)
            keys.append(key)
        if 'apps' in state.__dict__:
            related = set()
            for key in keys:
                related |= state._find_reload_model(*key, delay=False)
            state._reload(related)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        for op in self.operations:
            op.database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        self._drop_forward_foreign_keys(app_label, schema_editor, from_state)
        for op in reversed(self.operations):
            op.database_backwards(app_label, schema_editor, from_state, to_state)

    def _drop_forward_foreign_keys(self, app_label, schema_editor, from_state):
        """Drop the foreign-key constraints that point at a model created later in this step.

        The tables are dropped last-created first. A table referenced by one
        created before it (a forward reference or a cycle, which this
        operation allows) would still have that reference when it is dropped,
        and MariaDB/MySQL refuse to drop a referenced table (error 1451; their
        DROP TABLE ignores CASCADE). Separate CreateModel operations never had
        such references: the autodetector adds them with a later AddField,
        whose reverse removes them first. This drops exactly those
        constraints (of the model's own foreign keys and of its many-to-many
        tables) before any table goes. SQLite's schema editor does not
        enforce foreign keys while it runs, and needs nothing.
        """
        connection = schema_editor.connection
        if connection.vendor == 'sqlite' or not connection.features.supports_foreign_keys:
            return
        position = {op.name_lower: i for i, op in enumerate(self.operations)}

        def later(field, i):
            target = field.remote_field.model._meta
            return target.app_label == app_label and position.get(target.model_name, -1) > i

        def drop(model, field):
            for name in schema_editor._constraint_names(model, [field.column], foreign_key=True):
                schema_editor.execute(schema_editor._delete_fk_sql(model, name))

        for i, op in enumerate(self.operations):
            model = from_state.apps.get_model(app_label, op.name)
            for field in model._meta.local_fields:
                if field.remote_field and field.db_constraint and later(field, i):
                    drop(model, field)
            for field in model._meta.local_many_to_many:
                through = field.remote_field.through
                if not through._meta.auto_created or not later(field, i):
                    continue
                for through_field in through._meta.local_fields:
                    if (through_field.remote_field and through_field.db_constraint
                            and through_field.remote_field.model._meta.model_name
                            == field.remote_field.model._meta.model_name
                            and through_field.remote_field.model._meta.app_label == app_label):
                        drop(through, through_field)

    def describe(self):
        return f'Create {len(self.operations)} models: ' + ', '.join(op.name for op in self.operations)

    @property
    def migration_name_fragment(self):
        return 'create_models'

    def references_model(self, name, app_label):
        return any(op.references_model(name, app_label) for op in self.operations)

    def reduce(self, operation, app_label):
        return False


class AddFields(Operation):
    """Several plain `AddField` operations on one model applied as one step.

    The model state and the table are those of the same AddField operations
    one after another. The migration state is rendered once instead of once
    per field, which for a widely related model (a role, a customer) takes
    over a second each while SQLite holds the write lock, and SQLite rebuilds
    the table once. Takes only plain columns: no relation, index, unique or
    database default, and a nullable column without a default.
    """

    reduces_to_sql = True
    reversible = True

    def __init__(self, model_name, fields):
        self.model_name = model_name
        self.fields = list(fields)
        for name, field in self.fields:
            if not self._plain(field):
                raise TypeError(f'AddFields takes plain columns with a fixed default, not {name}')

    @staticmethod
    def _plain(field):
        """False for anything the single steps treat differently; use AddField for those."""
        if field.is_relation or field.unique or field.db_index or field.primary_key or field.generated:
            return False
        if field.has_db_default():
            return False
        return not field.has_default() or not (field.null or callable(field.default))

    def deconstruct(self):
        return (self.__class__.__qualname__, [self.model_name, self.fields], {})

    @property
    def model_name_lower(self):
        return self.model_name.lower()

    def state_forwards(self, app_label, state):
        # ProjectState.add_field() without its per-field reload.
        key = (app_label, self.model_name_lower)
        state.models[key].fields.update(self.fields)
        state.reload_model(*key, delay=True)

    def _columns(self, model):
        return [model._meta.get_field(name) for name, _ in self.fields]

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        if schema_editor.connection.vendor != 'sqlite':
            old = from_state.apps.get_model(app_label, self.model_name)
            for field in self._columns(model):
                schema_editor.add_field(old, field)
            return
        for field in self._columns(model):
            sql, params = schema_editor.column_sql(model, field)
            if not field.null:
                default = schema_editor.prepare_default(schema_editor.effective_default(field))
                sql = f'{sql} DEFAULT {default}'
            schema_editor.execute(
                f'ALTER TABLE {schema_editor.quote_name(model._meta.db_table)} '
                f'ADD COLUMN {schema_editor.quote_name(field.column)} {sql}', params or None)
        # Django keeps no default in the table: rebuild it once, as AddField does.
        schema_editor._remake_table(model)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        for field in self._columns(model):
            # SQLite drops a plain column directly; Django's own remove_field does the same.
            schema_editor.remove_field(model, field)

    def describe(self):
        return f'Add {len(self.fields)} fields to {self.model_name}'

    @property
    def migration_name_fragment(self):
        return f'{self.model_name_lower}_fields'

    def references_model(self, name, app_label):
        return name.lower() == self.model_name_lower

    def reduce(self, operation, app_label):
        return False
