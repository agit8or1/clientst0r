"""The remaining API keys are stored in the database, not in .env (59.26).

Adds the Mapbox, Bing Maps and Have I Been Pwned keys (EncryptedTextField,
sealed with the master key when written) and the browser push contact to
SystemSetting and carries over, once, the values an installation had in its
environment (.env is loaded into the environment when settings are imported).
A value already saved in the database is never overwritten. Reversing drops
the columns; the environment and .env are never written. The browser push key
pair is carried over by psa 0132.
"""
import os
import sys

import vault.secret_fields
from django.db import migrations, models

# Variable -> field, as core.ai_config.FIELDS (copied: a migration never imports live code).
CARRIED = {
    'MAPBOX_ACCESS_TOKEN': 'mapbox_access_token',
    'BING_MAPS_API_KEY': 'bing_maps_api_key',
    'HIBP_API_KEY': 'hibp_api_key',
    'WEBPUSH_VAPID_SUBJECT': 'webpush_vapid_subject',
}
MAX_LENGTH = {'webpush_vapid_subject': 255}


def _clean(value):
    return str(value or '').replace('\r', '').replace('\n', '').replace('\x00', '').strip()


def carry_over_environment(apps, schema_editor, environ=None):
    environ = os.environ if environ is None else environ
    values = {field: _clean(environ.get(name)) for name, field in CARRIED.items()}
    # A contact that does not fit is left out (the default applies): half an address is worse than none.
    values = {f: v for f, v in values.items() if v and len(v) <= MAX_LENGTH.get(f, len(v))}
    if not values:
        return
    SystemSetting = apps.get_model('core', 'SystemSetting')
    row, _ = SystemSetting.objects.get_or_create(pk=1)
    fields = []
    for field, value in values.items():
        if not getattr(row, field):
            setattr(row, field, value)
            fields.append(field)
    if fields:
        row.save(update_fields=fields)


def carry_over_unless_testing(apps, schema_editor):
    # A test database starts from the defaults, whatever environment the
    # developer's shell has (tests call carry_over_environment directly).
    if len(sys.argv) > 1 and sys.argv[1] == 'test':
        return
    carry_over_environment(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0176_firewall_online_lookup'),
    ]

    operations = [
        migrations.AddField(
            model_name='systemsetting',
            name='bing_maps_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Bing Maps API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='hibp_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Have I Been Pwned API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='mapbox_access_token',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Mapbox access token (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='webpush_vapid_subject',
            field=models.CharField(blank=True, default='', help_text='Contact sent to browser push services, mailto: or https: (blank: the site address)', max_length=255),
        ),
        migrations.RunPython(carry_over_unless_testing, migrations.RunPython.noop),
    ]
