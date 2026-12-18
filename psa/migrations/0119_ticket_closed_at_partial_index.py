"""153.14 follow-up: Ticket.closed_at index made partial (closed_at IS NOT NULL).

The full index from 0118 serves the "closed today" range, but SQLite also chose it
for every "closed_at IS NULL" filter (a customer's open tickets: dashboard,
client pages, counts) over the customer index. sqlite_stat1 records the average
rows per key, and unique close timestamps make that 2 however many tickets are
open, so even a fresh ANALYZE kept the plan. Measured (10,000-ticket benchmark
copy): one customer's open-ticket count 0.31 ms with the customer index, 6.2 ms
through the full closed_at index (3.4 ms with 90 % of tickets closed after
ANALYZE). A partial index can serve only queries that imply closed_at IS NOT
NULL, which every range comparison does.

MariaDB has no partial indexes: Django drops the 0118 index there and creates
none (system check models.W037 at migrate), which is the state before 0118.
Index changes only: reversible, no data change.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0118_ticket_date_indexes'),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name='ticket',
            name='psa_ticket_closed_at_idx',
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(condition=models.Q(('closed_at__isnull', False)), fields=['closed_at'],
                               name='psa_ticket_closed_at_idx'),
        ),
    ]
