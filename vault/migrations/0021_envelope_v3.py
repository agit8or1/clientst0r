# Envelope encryption v3 (roadmap 151.6, docs/vault_security/ARCHITECTURE.md §2.3–2.5).
#
# One migration (the programme pre-assigned vault 0021 to this package; the
# design's 0021–0024 split is folded in): add record_uuid nullable, give every
# existing row its own uuid in batches of 500, then make it unique and
# non-null; add crypto_version (2 = legacy for every existing row); create the
# wrapped-key tables. No secret is read, decrypted or rewritten here: existing
# ciphertext is untouched and keeps reading through the legacy readers.

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

BATCH = 500


def populate_record_uuids(apps, schema_editor):
    for model_name in ('Password', 'PersonalVault'):
        model = apps.get_model('vault', model_name)
        manager = model._base_manager
        while True:
            pks = list(manager.filter(record_uuid__isnull=True).order_by('pk').values_list('pk', flat=True)[:BATCH])
            if not pks:
                break
            for pk in pks:
                manager.filter(pk=pk, record_uuid__isnull=True).update(record_uuid=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0001_initial'),
        ('vault', '0020_keystore'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='password',
            name='crypto_version',
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AddField(
            model_name='personalvault',
            name='crypto_version',
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AddField(
            model_name='password',
            name='record_uuid',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name='personalvault',
            name='record_uuid',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.RunPython(populate_record_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='password',
            name='record_uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AlterField(
            model_name='personalvault',
            name='record_uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.CreateModel(
            name='VaultCustomerKey',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version', models.PositiveIntegerField()),
                ('root_kid', models.CharField(help_text='Root key id this KEK is wrapped under.', max_length=16)),
                ('wrapped_key', models.TextField(help_text='base64(nonce || AES-256-GCM(root key, KEK)); AAD binds '
                                                           'scope, version and root kid.')),
                ('status', models.CharField(choices=[('active', 'Active'), ('decrypt_only', 'Decrypt only'),
                                                     ('retired', 'Retired')], default='active', max_length=16)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('organization', models.ForeignKey(blank=True, null=True,
                                                   on_delete=django.db.models.deletion.CASCADE,
                                                   related_name='vault_customer_keys', to='core.organization')),
                ('owner_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                                                 related_name='vault_personal_keys', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'vault_customer_keys',
                'ordering': ['organization_id', 'owner_user_id', 'version'],
                'constraints': [
                    models.CheckConstraint(
                        condition=(models.Q(organization__isnull=False, owner_user__isnull=True)
                                   | models.Q(organization__isnull=True, owner_user__isnull=False)),
                        name='vault_custkey_one_scope'),
                    models.UniqueConstraint(condition=models.Q(organization__isnull=False),
                                            fields=('organization', 'version'), name='vault_custkey_org_version'),
                    models.UniqueConstraint(condition=models.Q(owner_user__isnull=False),
                                            fields=('owner_user', 'version'), name='vault_custkey_user_version'),
                ],
            },
        ),
        migrations.CreateModel(
            name='VaultDataKey',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('record_uuid', models.UUIDField(db_index=True)),
                ('version', models.PositiveIntegerField()),
                ('wrapped_key', models.TextField(help_text='base64(nonce || AES-256-GCM(KEK, DEK)); AAD binds scope, '
                                                           'record uuid, DEK version and KEK version.')),
                ('status', models.CharField(choices=[('active', 'Active'), ('decrypt_only', 'Decrypt only'),
                                                     ('retired', 'Retired')], default='active', max_length=16)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('customer_key', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                                   related_name='data_keys', to='vault.vaultcustomerkey')),
            ],
            options={
                'db_table': 'vault_data_keys',
                'ordering': ['record_uuid', 'version'],
                'constraints': [
                    models.UniqueConstraint(fields=('record_uuid', 'version'), name='vault_datakey_record_version'),
                ],
            },
        ),
    ]
