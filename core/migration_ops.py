"""Migration operations used by the squashed migrations (roadmap 51.158).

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
        for op in reversed(self.operations):
            op.database_backwards(app_label, schema_editor, from_state, to_state)

    def describe(self):
        return f'Create {len(self.operations)} models: ' + ', '.join(op.name for op in self.operations)

    @property
    def migration_name_fragment(self):
        return 'create_models'

    def references_model(self, name, app_label):
        return any(op.references_model(name, app_label) for op in self.operations)

    def reduce(self, operation, app_label):
        return False
