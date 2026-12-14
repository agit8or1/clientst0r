# Joins the three Phase 119 stage A2 branches (119.3 catalog, 119.4 sources, 119.9 advisory processing),
# which each added a 0013 migration in parallel. No schema change.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0013_advisory_processing'),
        ('threat_exposure', '0013_catalog_seed'),
        ('threat_exposure', '0013_sources'),
    ]

    operations = []
