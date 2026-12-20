"""InnoDB FULLTEXT indexes for search on MariaDB / MySQL (roadmap 113.30).

SQLite gets its FTS5 indexes from core.search_fulltext.ensure_indexes after
every migrate; on MariaDB / MySQL search matched every word with icontains
(a scan of every document, ticket and asset body). These indexes let the
same words be answered by MATCH ... AGAINST: per source one index over the
columns FTS5 indexes and one over the first column alone (the title,
subject or name, weighted on its own for relevance).

Runs only on MySQL vendors; elsewhere nothing happens. InnoDB builds one
FULLTEXT index per ALTER statement, and the first one on a table adds its
hidden FTS_DOC_ID column, which rebuilds the table: on a large install the
first index of psa_native_tickets takes the longest (docs/optimization/
RESULTS.md, 113.30). Reversible: the backwards step drops the indexes.
The index names are not in Django's model state (like the FTS5 tables).
"""
from django.db import migrations

# (table, index name, columns) — the same identifiers as
# core.search_fulltext.INDEXES / MYSQL_INDEXES; written out here so the
# migration does not change if those constants change later.
FULLTEXT = (
    ('documents', 'search_ft_documents', ('title', 'body')),
    ('documents', 'search_ft_documents_title', ('title',)),
    ('psa_native_tickets', 'search_ft_tickets', ('subject', 'description')),
    ('psa_native_tickets', 'search_ft_tickets_subject', ('subject',)),
    ('assets', 'search_ft_assets',
     ('name', 'hostname', 'serial_number', 'asset_tag', 'manufacturer', 'model', 'notes')),
    ('assets', 'search_ft_assets_name', ('name',)),
)


def _existing(cur, table):
    cur.execute("SELECT DISTINCT index_name FROM information_schema.statistics "
                "WHERE table_schema = DATABASE() AND table_name = %s AND index_type = 'FULLTEXT'", [table])
    return {r[0] for r in cur.fetchall()}


def add_fulltext(apps, schema_editor):
    conn = schema_editor.connection
    if conn.vendor != 'mysql':
        return
    qn = conn.ops.quote_name
    with conn.cursor() as cur:
        for table, name, cols in FULLTEXT:
            if name in _existing(cur, table):
                continue
            cur.execute(f'ALTER TABLE {qn(table)} ADD FULLTEXT INDEX {qn(name)} '
                        f'({", ".join(qn(c) for c in cols)})')
    from core import search_fulltext
    search_fulltext.reset_cache()


def drop_fulltext(apps, schema_editor):
    conn = schema_editor.connection
    if conn.vendor != 'mysql':
        return
    qn = conn.ops.quote_name
    with conn.cursor() as cur:
        for table, name, _cols in reversed(FULLTEXT):
            if name in _existing(cur, table):
                cur.execute(f'ALTER TABLE {qn(table)} DROP INDEX {qn(name)}')
    from core import search_fulltext
    search_fulltext.reset_cache()


class Migration(migrations.Migration):
    # ALTER TABLE commits implicitly on MySQL; nothing to roll back atomically.
    atomic = False

    dependencies = [
        ('core', '0159_offhost_external_backup_statement'),
        ('docs', '0024_document_review_reminder_sent_at'),
        ('psa', '0121_ticket_updated_and_org_status_indexes'),
        ('assets', '0031_vendor_category'),
    ]

    operations = [
        migrations.RunPython(add_fulltext, drop_fulltext),
    ]
