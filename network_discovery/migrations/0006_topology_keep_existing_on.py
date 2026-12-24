"""Installs that already hold topology data (links or switch-port entries
written before 108.5) keep their topology and port-map pages: the module
switch added in 0005 defaults to off, which would hide them on upgrade.
New installs and installs without such data stay off."""
from django.db import migrations


def keep_existing_on(apps, schema_editor):
    NetworkLink = apps.get_model('network_discovery', 'NetworkLink')
    SwitchPortEntry = apps.get_model('network_discovery', 'SwitchPortEntry')
    SystemSetting = apps.get_model('core', 'SystemSetting')
    if not (NetworkLink.objects.exists() or SwitchPortEntry.objects.exists()):
        return
    row, _ = SystemSetting.objects.get_or_create(pk=1)
    row.topology_ingest_enabled = True
    row.save(update_fields=['topology_ingest_enabled'])


class Migration(migrations.Migration):

    dependencies = [
        ('network_discovery', '0005_topology_ingest'),
    ]

    operations = [
        migrations.RunPython(keep_existing_on, migrations.RunPython.noop),
    ]
