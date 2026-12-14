"""Merge the Phase 119 stage B migrations: 119.5 inventory, 119.20 import builder, 119.21 REST/webhook connectors."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0015_connectors_rest'),
        ('threat_exposure', '0015_import_builder'),
        ('threat_exposure', '0015_inventory'),
    ]

    operations = []
