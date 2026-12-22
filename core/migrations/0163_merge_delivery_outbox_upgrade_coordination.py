# Merges the two additive 0162 migrations of 59.19 (delivery outbox) and
# 59.17/59.18 (scheduler claim holder, upgrade coordination); no operations.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0162_delivery_outbox'),
        ('core', '0162_scheduler_claim_holder_upgrade_coordination'),
    ]

    operations = []
