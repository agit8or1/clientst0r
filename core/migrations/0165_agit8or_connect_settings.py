"""Agit8or Connect is switched in Settings, not in .env.

Adds SystemSetting.agit8or_connect_enabled / agit8or_connect_public_url and
carries over, once, the AGIT8OR_CONNECT_ENABLED / AGIT8OR_CONNECT_PUBLIC_URL
values an installation had in its environment (.env is loaded into the
environment when settings are imported), so an installation that had Connect
on keeps it on across the upgrade. Reversing drops the two columns; the
environment is never written.
"""
import os
import sys

from django.db import migrations, models


def carry_over_environment(apps, schema_editor):
    enabled = os.environ.get('AGIT8OR_CONNECT_ENABLED', '').strip().lower() == 'true'
    url = os.environ.get('AGIT8OR_CONNECT_PUBLIC_URL', '').strip().rstrip('/')[:255]
    if not enabled and not url:
        return
    SystemSetting = apps.get_model('core', 'SystemSetting')
    row, _ = SystemSetting.objects.get_or_create(pk=1)
    fields = []
    if enabled and not row.agit8or_connect_enabled:
        row.agit8or_connect_enabled = True
        fields.append('agit8or_connect_enabled')
    if url and not row.agit8or_connect_public_url:
        row.agit8or_connect_public_url = url
        fields.append('agit8or_connect_public_url')
    if fields:
        row.save(update_fields=fields)


def carry_over_unless_testing(apps, schema_editor):
    # A test database starts from the defaults, whatever .env the developer's
    # checkout happens to find (tests call carry_over_environment directly).
    if len(sys.argv) > 1 and sys.argv[1] == 'test':
        return
    carry_over_environment(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0164_customer_directory'),
    ]

    operations = [
        migrations.AddField(
            model_name='systemsetting',
            name='agit8or_connect_enabled',
            field=models.BooleanField(default=False, help_text='Agit8or Connect: connections to other applications (off by default)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='agit8or_connect_public_url',
            field=models.CharField(blank=True, default='', help_text='The https address other applications reach this installation at, for example https://psa.example.com', max_length=255),
        ),
        migrations.RunPython(carry_over_unless_testing, migrations.RunPython.noop),
    ]
