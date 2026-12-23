"""Settings -> AI & LLM is stored in the database, not in .env (59.25).

Adds the provider, model, address and API key fields to SystemSetting (the
keys as EncryptedTextField, sealed with the master key when written) and
carries over, once, the values an installation had in its environment (.env
is loaded into the environment when settings are imported). A value already
saved in the database is never overwritten. Reversing drops the columns; the
environment and .env are never written.
"""
import os
import sys

import vault.secret_fields
from django.db import migrations, models

# Variable -> field, as core.ai_config.FIELDS (copied: a migration never imports live code).
CARRIED = {
    'LLM_PROVIDER': 'llm_provider',
    'ANTHROPIC_API_KEY': 'anthropic_api_key',
    'CLAUDE_MODEL': 'claude_model',
    'MOONSHOT_API_KEY': 'moonshot_api_key',
    'MOONSHOT_MODEL': 'moonshot_model',
    'MINIMAX_API_KEY': 'minimax_api_key',
    'MINIMAX_GROUP_ID': 'minimax_group_id',
    'MINIMAX_MODEL': 'minimax_model',
    'MINIMAX_CODING_API_KEY': 'minimax_coding_api_key',
    'MINIMAX_CODING_MODEL': 'minimax_coding_model',
    'OPENAI_API_KEY': 'openai_api_key',
    'OPENAI_MODEL': 'openai_model',
    'OLLAMA_BASE_URL': 'ollama_base_url',
    'OLLAMA_MODEL': 'ollama_model',
    'GOOGLE_MAPS_API_KEY': 'google_maps_api_key',
    'REGRID_API_KEY': 'regrid_api_key',
    'ATTOM_API_KEY': 'attom_api_key',
}
MAX_LENGTH = {'llm_provider': 32, 'ollama_base_url': 255}


def _clean(value):
    return str(value or '').replace('\r', '').replace('\n', '').replace('\x00', '').strip()


def _fit(field, value):
    if field.endswith('_api_key'):
        return value  # a text column
    return value[:MAX_LENGTH.get(field, 100)]


def carry_over_environment(apps, schema_editor, environ=None):
    environ = os.environ if environ is None else environ
    values = {field: _clean(environ.get(name)) for name, field in CARRIED.items()}
    values = {f: v for f, v in values.items() if v}
    if not values:
        return
    SystemSetting = apps.get_model('core', 'SystemSetting')
    row, _ = SystemSetting.objects.get_or_create(pk=1)
    fields = []
    for field, value in values.items():
        if not getattr(row, field):
            setattr(row, field, _fit(field, value))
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
        ('core', '0165_agit8or_connect_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='systemsetting',
            name='anthropic_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Anthropic API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='attom_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='ATTOM property data API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='claude_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='google_maps_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Google Maps API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='llm_provider',
            field=models.CharField(blank=True, default='', help_text='Active LLM provider (blank: anthropic)', max_length=32),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='minimax_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='MiniMax API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='minimax_coding_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='MiniMax coding plan API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='minimax_coding_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='minimax_group_id',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='minimax_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='moonshot_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Moonshot API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='moonshot_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ollama_base_url',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ollama_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='openai_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='OpenAI API key (encrypted)'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='openai_model',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='regrid_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Regrid parcel data API key (encrypted)'),
        ),
        migrations.RunPython(carry_over_unless_testing, migrations.RunPython.noop),
    ]
