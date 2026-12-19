"""Recently updated tickets and open counts per customer (roadmap 153.13, OPT-012).

The mobile dashboard lists the 5 most recently updated open tickets: without an
updated_at index SQLite read and sorted every open ticket of the user's
customers (5.8 s at 1,000,000 tickets, enterprise benchmark copy; 0.2 ms with
the index). Its open / P1 / mine / new counts read every open ticket's row
through the status index (about 455 ms each); (organization, status) answers
them from the index alone (13-30 ms).

As in 0120, the new indexes are analyzed on SQLite, so an install whose
sqlite_stat1 has statistics for the other indexes does not plan with default
estimates for these (153.13: an index without statistics was over-chosen).
MariaDB keeps its own statistics; nothing is run there.
"""
from django.db import migrations, models

NEW = ('psa_ticket_updated_at_idx', 'psa_ticket_org_status_idx')


def analyze_new_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != 'sqlite':
        return
    with schema_editor.connection.cursor() as cur:
        # Literal statements (no SQL built from strings), as in 0120.
        cur.execute('ANALYZE "psa_ticket_updated_at_idx"')
        cur.execute('ANALYZE "psa_ticket_org_status_idx"')


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0120_ticket_assignee_open_index'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['updated_at'], name='psa_ticket_updated_at_idx'),
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['organization', 'status'], name='psa_ticket_org_status_idx'),
        ),
        # Reversing drops the indexes; their sqlite_stat1 rows go with them.
        migrations.RunPython(analyze_new_indexes, migrations.RunPython.noop),
    ]
