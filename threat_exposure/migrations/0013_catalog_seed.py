# 119.3: curated seed of common MSP products, manufacturers, aliases, identifiers,
# editions and published lifecycle dates (threat_exposure.catalog.seed). Idempotent;
# the reverse keeps the data (PROGRAM section 8).
from django.db import migrations


def seed(apps, schema_editor):
    from threat_exposure.catalog import seed as catalog_seed
    catalog_seed.apply(apps)


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0013_catalog'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
