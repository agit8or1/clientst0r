"""Merge the vault hardening wave 2 migrations: 151.6 envelope v3, 151.7 classifications, 151.5 extension token fields."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0021_envelope_v3'),
        ('vault', '0022_classification'),
        ('vault', '0025_webextensionauthtoken_policy_fields'),
    ]

    operations = []
