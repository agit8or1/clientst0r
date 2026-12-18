"""153.14: indexes on Ticket.created_at and Ticket.closed_at, from measured plans.

EXPLAIN QUERY PLAN on SQLite, medium benchmark profile (100,000 tickets):

* newest tickets without a customer filter (wallboard ticker, ORDER BY
  created_at DESC LIMIT 5; the ticket list page, LIMIT 200) used a temporary
  b-tree over every ticket: 320 ms and 17.5 ms; with the index an ordered
  index scan, 0.1 ms and 0.4 ms;
* "closed today" (wallboard, polled every 30 seconds per open board) is a
  range on closed_at and scanned the table (45 ms); indexed, under 1 ms.

The same ORDER BY ... LIMIT and range shapes are served by these single-column
indexes on MariaDB. AddIndex only: reversible, no data change.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0117_cascade_checked'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['created_at'], name='psa_ticket_created_at_idx'),
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['closed_at'], name='psa_ticket_closed_at_idx'),
        ),
    ]
