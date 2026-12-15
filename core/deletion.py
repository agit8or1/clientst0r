"""`on_delete` for nullable foreign keys that a CheckConstraint relies on (roadmap 51.156).

Django's CASCADE first sets a nullable foreign key to NULL on the rows it is
about to delete when the database cannot defer constraint checks (MariaDB /
MySQL), and deletes them afterwards. A row whose CheckConstraint needs that
key — "exactly one target", "user or team" — fails the check at that UPDATE,
so deleting the parent (a document with Office revisions, a user with access
assignments, a ticket with event links, ...) was refused on MariaDB.

CASCADE_CHECKED deletes the same rows, without that intermediate UPDATE: the
rows are ordered for deletion before their parent instead. Use it for a
nullable CASCADE foreign key named in a CheckConstraint (enforced by
core.tests.test_deletion). Same behaviour as CASCADE on SQLite and PostgreSQL.
"""


def CASCADE_CHECKED(collector, field, sub_objs, using):
    collector.collect(
        sub_objs,
        source=field.remote_field.model,
        source_attr=field.name,
        nullable=False,  # delete these rows before the parent; never null the key first
        fail_on_restricted=False,
    )
