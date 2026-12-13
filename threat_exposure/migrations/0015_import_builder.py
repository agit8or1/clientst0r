"""119.20: the built-in mapping template of the import builder (spec section 5's example mapping:
customer_name, device_hostname, manufacturer, product_model, firmware, operating_system, build_number,
installed_apps, patch_status, security_status). Idempotent; the reverse keeps the row."""
from django.db import migrations

KEY = 'generic-device-inventory'
MAPPING = {
    'version': 1,
    'fields': {
        'customer': {'source': 'customer_name', 'transforms': [{'op': 'trim'}]},
        'asset_hostname': {'source': 'device_hostname', 'transforms': [{'op': 'trim'}]},
        'manufacturer': {'source': 'manufacturer', 'transforms': [{'op': 'trim'}]},
        'hardware_model': {'source': 'product_model', 'transforms': [{'op': 'trim'}]},
        'firmware_version': {'source': 'firmware', 'transforms': [{'op': 'trim'}]},
        'operating_system': {'source': 'operating_system', 'transforms': [{'op': 'trim'}]},
        'os_build': {'source': 'build_number', 'transforms': [{'op': 'trim'}]},
        'software': {'source': 'installed_apps', 'transforms': [{'op': 'split', 'args': [';']}]},
        'patch_status': {'source': 'patch_status', 'transforms': [{'op': 'trim'}]},
        'protection_state': {'source': 'security_status', 'transforms': [{'op': 'trim'}]},
    },
    'options': {'records_path': '', 'record_element': '', 'fresh_days': 30},
}


def seed(apps, schema_editor):
    MappingTemplate = apps.get_model('threat_exposure', 'MappingTemplate')
    MappingTemplate.objects.update_or_create(key=KEY, defaults={
        'name': 'Generic device inventory', 'kind': 'file', 'target': 'inventory', 'file_format': '',
        'is_builtin': True, 'mapping': MAPPING,
        'description': 'Columns customer_name, device_hostname, manufacturer, product_model, firmware, '
                       'operating_system, build_number, installed_apps (separated by ;), patch_status and '
                       'security_status. Customers are still assigned explicitly at import time.'})


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0014_merge_ti_stage_a'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
