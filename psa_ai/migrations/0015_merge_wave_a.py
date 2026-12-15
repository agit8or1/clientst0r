# Merge: one open Rem0te proposal per device (51.96) and the AI second approver /
# documentation budget (117.66, 117.94), built in parallel for v3.17.903.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('psa_ai', '0014_rmm_request_open_proposal_lock'),
        ('psa_ai', '0014_second_approver_docs_budget'),
    ]

    operations = []
