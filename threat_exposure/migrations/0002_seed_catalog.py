"""Seed the built-in control catalog (13 scored categories plus governance),
the 13 industry templates, the critical override defaults, the default
category weights and the settings row (118.2). Idempotent; never changes a
row that already exists. Reversing removes nothing (the rows may be in use)."""
from django.db import migrations


def seed(apps, schema_editor):
    from threat_exposure import seed_data
    seed_data.seed(apps)


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
