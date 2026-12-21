"""Assets created from an RMM device before v3.17.914 were stored with the
types 'network' and 'computer', which are not asset types (51.90). Owner
decision 2026-12-21: 'network' becomes 'other' (no single matching type);
'computer' was only ever written for workstations and laptops and becomes
'workstation'. Only those two invalid values change. The reverse leaves the
rows as they are: the original invalid values are not restored."""
from django.db import migrations

FIXES = (('network', 'other'), ('computer', 'workstation'))


def forwards(apps, schema_editor):
    Asset = apps.get_model('assets', 'Asset')
    for old, new in FIXES:
        Asset.objects.filter(asset_type=old).update(asset_type=new)


class Migration(migrations.Migration):

    dependencies = [
        ('assets', '0031_vendor_category'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
