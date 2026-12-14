# 119.3: the vendor version scheme of a product (catalog.versions.VENDOR_SCHEMES).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0012_ti_foundation'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='vendor_scheme',
            field=models.CharField(blank=True, choices=[('fortios', 'Fortinet FortiOS (7.2.5 build 1517)'), ('cisco_ios', 'Cisco IOS (15.2(4)M7) and IOS XE (17.9.4a)'), ('junos', 'Juniper Junos OS (21.4R3-S5)'), ('panos', 'Palo Alto Networks PAN-OS (10.2.4-h4)')], max_length=16),
        ),
    ]
