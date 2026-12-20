# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 35 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import vault.secret_fields
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('integrations', '0001_initial'), ('integrations', '0002_add_rmm_models'), ('integrations', '0003_alter_psaconnection_provider_type_and_more'), ('integrations', '0004_add_org_import_fields'), ('integrations', '0005_add_rangermsp_provider'), ('integrations', '0006_add_device_location_fields'), ('integrations', '0007_add_site_fields_to_rmmdevice'), ('integrations', '0008_remove_rmmdevice_lat_lon_idx_safe'), ('integrations', '0009_convert_to_generic_connection'), ('integrations', '0010_add_system_package_scan'), ('integrations', '0011_sync_index_state'), ('integrations', '0012_remove_rmmdevice_rmm_devices_lat_lon_idx_and_more'), ('integrations', '0013_remove_rmmdevice_rmm_devices_lat_lon_idx_and_more'), ('integrations', '0014_unificonnection'), ('integrations', '0015_m365connection'), ('integrations', '0016_unificonnection_mode'), ('integrations', '0016_unifi_cloud_mode'), ('integrations', '0017_merge_0016_unifi_cloud_mode_0016_unificonnection_mode'), ('integrations', '0018_add_omada_grandstream_autosync'), ('integrations', '0019_add_psa_ticket_and_alerts'), ('integrations', '0020_unificonnection_site_org_map'), ('integrations', '0021_fix_unifi_mode_column'), ('integrations', '0022_distributor_connections'), ('integrations', '0023_accountingconnection'), ('integrations', '0024_accountingauditlog'), ('integrations', '0025_paymentconnection'), ('integrations', '0026_taxconnection'), ('integrations', '0027_warrantyconnection'), ('integrations', '0028_accountingcustomerlink'), ('integrations', '0029_migrate_customer_map'), ('integrations', '0030_alter_accountingauditlog_action'), ('integrations', '0031_seal_credentials_hash_webhook_token'), ('integrations', '0032_rmm_customer_association'), ('integrations', '0033_rem0te_provider'), ('integrations', '0034_ticket_rmm_pairing_keys')]

    initial = True

    dependencies = [
        ('assets', '0004_add_rackmount_fields'),
        ('core', '0077_scheduledtask_check_wans'),
        ('docs', '0001_initial'),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='PSAConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('alga_psa', 'Alga PSA'), ('autotask', 'Autotask PSA'), ('connectwise_manage', 'ConnectWise Manage'), ('freshservice', 'Freshservice'), ('halo_psa', 'HaloPSA'), ('itflow', 'ITFlow'), ('kaseya_bms', 'Kaseya BMS'), ('rangermsp', 'RangerMSP (CommitCRM)'), ('syncro', 'Syncro'), ('zendesk', 'Zendesk')], max_length=50)),
                    ('name', models.CharField(help_text='Friendly name for this connection', max_length=255)),
                    ('base_url', models.URLField(max_length=500)),
                    ('encrypted_credentials', models.TextField(help_text='Encrypted JSON with API keys, secrets, tokens')),
                    ('sync_enabled', models.BooleanField(default=True)),
                    ('sync_companies', models.BooleanField(default=True)),
                    ('sync_contacts', models.BooleanField(default=True)),
                    ('sync_tickets', models.BooleanField(default=True)),
                    ('sync_agreements', models.BooleanField(default=False)),
                    ('sync_projects', models.BooleanField(default=False)),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=60)),
                    ('field_mappings', models.JSONField(blank=True, default=dict, help_text='Custom field mappings')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_connections', to='core.organization')),
                    ('import_organizations', models.BooleanField(default=False, help_text='Automatically import/create organizations from PSA companies')),
                    ('org_import_as_active', models.BooleanField(default=True, help_text='Set imported organizations as active')),
                    ('org_name_prefix', models.CharField(blank=True, default='', help_text='Prefix to add to imported organization names (e.g., "PSA-")', max_length=50)),
                ],
                options={
                    'db_table': 'psa_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='PSACompany',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(max_length=255)),
                    ('name', models.CharField(max_length=255)),
                    ('phone', models.CharField(blank=True, max_length=100)),
                    ('website', models.URLField(blank=True, max_length=500)),
                    ('address', models.TextField(blank=True)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_companies', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='companies', to='integrations.psaconnection')),
                ],
                options={
                    'db_table': 'psa_companies',
                    'ordering': ['name'],
                    'indexes': [models.Index(fields=['organization', 'name'], name='psa_compani_organiz_3aacaa_idx')],
                    'unique_together': {('connection', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='ExternalObjectMap',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(db_index=True, max_length=255)),
                    ('external_type', models.CharField(max_length=50)),
                    ('external_hash', models.CharField(blank=True, max_length=64)),
                    ('local_type', models.CharField(max_length=50)),
                    ('local_id', models.PositiveIntegerField()),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='external_object_maps', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='object_maps', to='integrations.psaconnection')),
                ],
                options={
                    'db_table': 'external_object_maps',
                    'indexes': [models.Index(fields=['organization', 'external_type', 'external_id'], name='external_ob_organiz_c2443f_idx'), models.Index(fields=['local_type', 'local_id'], name='external_ob_local_t_ab6520_idx')],
                    'unique_together': {('connection', 'external_type', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='PSAContact',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(max_length=255)),
                    ('first_name', models.CharField(max_length=100)),
                    ('last_name', models.CharField(max_length=100)),
                    ('email', models.EmailField(blank=True, max_length=254)),
                    ('phone', models.CharField(blank=True, max_length=100)),
                    ('title', models.CharField(blank=True, max_length=100)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('company', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='contacts', to='integrations.psacompany')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='contacts', to='integrations.psaconnection')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_contacts', to='core.organization')),
                ],
                options={
                    'db_table': 'psa_contacts',
                    'ordering': ['last_name', 'first_name'],
                    'indexes': [models.Index(fields=['organization', 'last_name'], name='psa_contact_organiz_941c66_idx')],
                    'unique_together': {('connection', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='PSATicket',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(max_length=255)),
                    ('ticket_number', models.CharField(blank=True, max_length=100)),
                    ('subject', models.CharField(max_length=500)),
                    ('description', models.TextField(blank=True)),
                    ('status', models.CharField(choices=[('closed', 'Closed'), ('in_progress', 'In Progress'), ('new', 'New'), ('resolved', 'Resolved'), ('waiting', 'Waiting')], default='new', max_length=50)),
                    ('priority', models.CharField(choices=[('high', 'High'), ('low', 'Low'), ('medium', 'Medium'), ('urgent', 'Urgent')], default='medium', max_length=50)),
                    ('external_created_at', models.DateTimeField(blank=True, null=True)),
                    ('external_updated_at', models.DateTimeField(blank=True, null=True)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('company', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tickets', to='integrations.psacompany')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tickets', to='integrations.psaconnection')),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tickets', to='integrations.psacontact')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_tickets', to='core.organization')),
                ],
                options={
                    'db_table': 'psa_tickets',
                    'ordering': ['-external_updated_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='psa_tickets_organiz_ee48ac_idx'), models.Index(fields=['external_updated_at'], name='psa_tickets_externa_c310e4_idx')],
                    'unique_together': {('connection', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='RMMConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('atera', 'Atera'), ('connectwise_automate', 'ConnectWise Automate'), ('datto_rmm', 'Datto RMM'), ('ninjaone', 'NinjaOne'), ('tactical_rmm', 'Tactical RMM')], max_length=50)),
                    ('name', models.CharField(help_text='Friendly name for this connection', max_length=255)),
                    ('base_url', models.URLField(max_length=500)),
                    ('encrypted_credentials', models.TextField(help_text='Encrypted JSON with API keys, secrets, tokens')),
                    ('sync_enabled', models.BooleanField(default=True)),
                    ('sync_devices', models.BooleanField(default=True)),
                    ('sync_alerts', models.BooleanField(default=True)),
                    ('sync_software', models.BooleanField(default=False)),
                    ('sync_network_config', models.BooleanField(default=False)),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=60)),
                    ('map_to_assets', models.BooleanField(default=True, help_text='Automatically map RMM devices to Assets')),
                    ('field_mappings', models.JSONField(blank=True, default=dict, help_text='Custom field mappings')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rmm_connections', to='core.organization')),
                    ('import_organizations', models.BooleanField(default=False, help_text='Automatically import/create organizations from RMM sites/clients')),
                    ('org_import_as_active', models.BooleanField(default=True, help_text='Set imported organizations as active')),
                    ('org_name_prefix', models.CharField(blank=True, default='', help_text='Prefix to add to imported organization names (e.g., "RMM-")', max_length=50)),
                ],
                options={
                    'db_table': 'rmm_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='RMMDevice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(max_length=255)),
                    ('device_name', models.CharField(max_length=255)),
                    ('device_type', models.CharField(choices=[('laptop', 'Laptop'), ('mobile', 'Mobile Device'), ('network', 'Network Device'), ('server', 'Server'), ('unknown', 'Unknown'), ('virtual', 'Virtual Machine'), ('workstation', 'Workstation')], default='unknown', max_length=50)),
                    ('manufacturer', models.CharField(blank=True, max_length=255)),
                    ('model', models.CharField(blank=True, max_length=255)),
                    ('serial_number', models.CharField(blank=True, max_length=255)),
                    ('os_type', models.CharField(blank=True, choices=[('android', 'Android'), ('ios', 'iOS'), ('linux', 'Linux'), ('macos', 'macOS'), ('other', 'Other'), ('windows', 'Windows')], max_length=50)),
                    ('os_version', models.CharField(blank=True, max_length=255)),
                    ('hostname', models.CharField(blank=True, max_length=255)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('mac_address', models.CharField(blank=True, max_length=17)),
                    ('is_online', models.BooleanField(default=False)),
                    ('last_seen', models.DateTimeField(blank=True, null=True)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='devices', to='integrations.rmmconnection')),
                    ('linked_asset', models.ForeignKey(blank=True, help_text='Associated Asset if mapped', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rmm_devices', to='assets.asset')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rmm_devices', to='core.organization')),
                    ('latitude', models.DecimalField(blank=True, decimal_places=7, help_text='Device latitude for map display', max_digits=10, null=True)),
                    ('longitude', models.DecimalField(blank=True, decimal_places=7, help_text='Device longitude for map display', max_digits=10, null=True)),
                    ('site_id', models.CharField(blank=True, help_text='RMM site/client ID', max_length=255)),
                    ('site_name', models.CharField(blank=True, help_text='RMM site/client name', max_length=255)),
                ],
                options={
                    'db_table': 'rmm_devices',
                    'ordering': ['device_name'],
                    'indexes': [models.Index(fields=['organization', 'device_name'], name='rmm_devices_organiz_a2e34c_idx'), models.Index(fields=['is_online'], name='rmm_devices_is_onli_6e0f71_idx'), models.Index(fields=['last_seen'], name='rmm_devices_last_se_8aec62_idx'), models.Index(fields=['latitude', 'longitude'], name='rmm_devices_lat_lon_idx')],
                    'unique_together': {('connection', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='RMMAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(max_length=255)),
                    ('alert_type', models.CharField(max_length=255)),
                    ('message', models.TextField()),
                    ('severity', models.CharField(choices=[('info', 'Information'), ('warning', 'Warning'), ('error', 'Error'), ('critical', 'Critical')], default='info', max_length=50)),
                    ('status', models.CharField(choices=[('active', 'Active'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved'), ('closed', 'Closed')], default='active', max_length=50)),
                    ('triggered_at', models.DateTimeField()),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rmm_alerts', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='integrations.rmmconnection')),
                    ('device', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='integrations.rmmdevice')),
                ],
                options={
                    'db_table': 'rmm_alerts',
                    'ordering': ['-triggered_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='rmm_alerts_organiz_57e440_idx'), models.Index(fields=['severity', 'status'], name='rmm_alerts_severit_168637_idx'), models.Index(fields=['triggered_at'], name='rmm_alerts_trigger_4ae610_idx')],
                    'unique_together': {('connection', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='RMMSoftware',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('external_id', models.CharField(blank=True, max_length=255)),
                    ('name', models.CharField(max_length=255)),
                    ('version', models.CharField(blank=True, max_length=255)),
                    ('vendor', models.CharField(blank=True, max_length=255)),
                    ('install_date', models.DateTimeField(blank=True, null=True)),
                    ('raw_data', models.JSONField(blank=True, default=dict)),
                    ('last_synced_at', models.DateTimeField(auto_now=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='software_inventory', to='integrations.rmmconnection')),
                    ('device', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='software', to='integrations.rmmdevice')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rmm_software', to='core.organization')),
                ],
                options={
                    'db_table': 'rmm_software',
                    'ordering': ['name', 'version'],
                    'indexes': [models.Index(fields=['organization', 'name'], name='rmm_softwar_organiz_10d242_idx'), models.Index(fields=['device', 'name'], name='rmm_softwar_device__329781_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='psacompany',
            unique_together={('connection', 'external_id')},
        ),
        migrations.AlterUniqueTogether(
            name='externalobjectmap',
            unique_together={('connection', 'external_type', 'external_id')},
        ),
        migrations.AlterUniqueTogether(
            name='psacontact',
            unique_together={('connection', 'external_id')},
        ),
        migrations.AlterUniqueTogether(
            name='psaticket',
            unique_together={('connection', 'external_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='rmmdevice',
            unique_together={('connection', 'external_id')},
        ),
        migrations.AlterUniqueTogether(
            name='rmmalert',
            unique_together={('connection', 'external_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0007_add_site_fields_to_rmmdevice').Migration.operations[0],  # RunPython
        _historical('integrations', '0008_remove_rmmdevice_lat_lon_idx_safe').Migration.operations[0],  # RunPython
        migrations.RenameField(
            model_name='externalobjectmap',
            old_name='connection',
            new_name='connection_old',
        ),
        migrations.AddField(
            model_name='externalobjectmap',
            name='connection_type',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype'),
        ),
        migrations.AddField(
            model_name='externalobjectmap',
            name='connection_id',
            field=models.PositiveIntegerField(null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0009_convert_to_generic_connection').Migration.operations[3],  # RunPython
        migrations.AlterField(
            model_name='externalobjectmap',
            name='connection_type',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype'),
        ),
        migrations.AlterField(
            model_name='externalobjectmap',
            name='connection_id',
            field=models.PositiveIntegerField(),
        ),
        migrations.AlterUniqueTogether(
            name='externalobjectmap',
            unique_together={('connection_type', 'connection_id', 'external_type', 'external_id')},
        ),
        migrations.RemoveField(
            model_name='externalobjectmap',
            name='connection_old',
        ),
        migrations.AddIndex(
            model_name='externalobjectmap',
            index=models.Index(fields=['connection_type', 'connection_id'], name='ext_obj_map_conn_idx'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0010_add_system_package_scan').Migration.operations[0],  # RunPython
        _historical('integrations', '0010_add_system_package_scan').Migration.operations[1],  # RunPython
        _historical('integrations', '0011_sync_index_state').Migration.operations[0],  # RunPython
        _historical('integrations', '0011_sync_index_state').Migration.operations[1],  # RunPython
        _historical('integrations', '0012_remove_rmmdevice_rmm_devices_lat_lon_idx_and_more').Migration.operations[0],  # RunPython
        _historical('integrations', '0012_remove_rmmdevice_rmm_devices_lat_lon_idx_and_more').Migration.operations[1],  # RunPython
        _historical('integrations', '0013_remove_rmmdevice_rmm_devices_lat_lon_idx_and_more').Migration.operations[0],  # SeparateDatabaseAndState
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='UnifiConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text='Friendly name for this connection', max_length=255)),
                    ('host', models.URLField(help_text='UniFi controller URL, e.g. https://192.168.1.1', max_length=500)),
                    ('verify_ssl', models.BooleanField(default=False, help_text='Verify SSL certificate (disable for self-signed)')),
                    ('encrypted_credentials', models.TextField(blank=True, help_text='Encrypted JSON with api_key')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('cached_data', models.JSONField(blank=True, default=dict)),
                    ('doc', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='unifi_connections', to='docs.document')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='unifi_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'unifi_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='M365Connection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text='Friendly name for this connection', max_length=255)),
                    ('tenant_id', models.CharField(help_text='Azure AD tenant ID (Directory ID)', max_length=255)),
                    ('encrypted_credentials', models.TextField(blank=True, help_text='Encrypted JSON with client_id and client_secret')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('cached_data', models.JSONField(blank=True, default=dict)),
                    ('doc', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='m365_connections', to='docs.document')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='m365_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'm365_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0016_unifi_cloud_mode').Migration.operations[0],  # SeparateDatabaseAndState
        migrations.AlterField(
            model_name='unificonnection',
            name='host',
            field=models.URLField(blank=True, help_text='UniFi controller URL (self-hosted only), e.g. https://192.168.1.1', max_length=500),
        ),
        migrations.AddField(
            model_name='unificonnection',
            name='auto_sync_assets',
            field=models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync'),
        ),
        migrations.AddField(
            model_name='unificonnection',
            name='sync_interval_minutes',
            field=models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)'),
        ),
        migrations.AddField(
            model_name='unificonnection',
            name='last_asset_sync_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='OmadaConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=200)),
                    ('host', models.URLField(help_text='Omada controller URL, e.g. https://192.168.1.1:8043')),
                    ('verify_ssl', models.BooleanField(default=False)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=20)),
                    ('last_error', models.TextField(blank=True)),
                    ('cached_data', models.JSONField(blank=True, default=dict)),
                    ('auto_sync_assets', models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync')),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)')),
                    ('last_asset_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='omada_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'omada_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='GrandstreamConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=200)),
                    ('host', models.URLField(default='https://gwn.cloud', help_text='GWN Manager URL, e.g. https://gwn.cloud or self-hosted URL')),
                    ('verify_ssl', models.BooleanField(default=False)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=20)),
                    ('last_error', models.TextField(blank=True)),
                    ('cached_data', models.JSONField(blank=True, default=dict)),
                    ('auto_sync_assets', models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync')),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)')),
                    ('last_asset_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='grandstream_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'grandstream_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='omadaconnection',
            unique_together={('organization', 'name')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='grandstreamconnection',
            unique_together={('organization', 'name')},
        ),
        migrations.AddField(
            model_name='unificonnection',
            name='site_org_map',
            field=models.JSONField(blank=True, default=dict, help_text='Cloud mode: maps site name to organization ID'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0021_fix_unifi_mode_column').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DistributorConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('ingram_xvantage', 'Ingram Micro Xvantage'), ('synnex', 'TD Synnex'), ('d_and_h', 'D&H Distributing'), ('scansource', 'ScanSource'), ('pax8', 'Pax8'), ('qbs', 'QBS Software'), ('westcoast', 'Westcoast')], max_length=50)),
                    ('name', models.CharField(max_length=255)),
                    ('base_url', models.URLField(blank=True, help_text="Optional — defaults to the provider's production endpoint", max_length=500)),
                    ('encrypted_credentials', models.TextField(blank=True, help_text='Encrypted JSON with API keys, customer IDs, etc.')),
                    ('encrypted_webhook_secret', models.TextField(blank=True)),
                    ('webhook_token', models.CharField(blank=True, db_index=True, help_text='Random token in the webhook URL — first defence-in-depth check before signature validation', max_length=64)),
                    ('sync_enabled', models.BooleanField(default=True)),
                    ('sync_catalog', models.BooleanField(default=False, help_text='Sync the full product catalog (large; opt-in)')),
                    ('sync_pricing', models.BooleanField(default=True, help_text='Pull pricing on-demand for SKUs in tickets')),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=1440, help_text='How often the catalog sync runs (default daily)')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='distributor_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'distributor_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='DistributorWebhookEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('event_type', models.CharField(blank=True, max_length=80)),
                    ('received_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('signature_valid', models.BooleanField(default=False)),
                    ('body_truncated', models.TextField(blank=True)),
                    ('headers_summary', models.JSONField(blank=True, default=dict)),
                    ('processed', models.BooleanField(default=False)),
                    ('process_error', models.TextField(blank=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='webhook_events', to='integrations.distributorconnection')),
                ],
                options={
                    'db_table': 'distributor_webhook_events',
                    'ordering': ['-received_at'],
                    'indexes': [models.Index(fields=['connection', '-received_at'], name='distributor_connect_87b515_idx')],
                },
            ),
            migrations.CreateModel(
                name='AccountingConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('quickbooks_online', 'QuickBooks Online'), ('xero', 'Xero'), ('freshbooks', 'FreshBooks'), ('wave', 'Wave Accounting'), ('zoho_books', 'Zoho Books'), ('sage_business_cloud', 'Sage Business Cloud')], max_length=50)),
                    ('name', models.CharField(max_length=255)),
                    ('base_url', models.URLField(blank=True, help_text='Defaults to provider production endpoint when blank', max_length=500)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('default_tax_rate', models.DecimalField(decimal_places=4, default=0, max_digits=5)),
                    ('sync_enabled', models.BooleanField(default=False, help_text='Allow live invoice push (off by default — sandbox first)')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, max_length=50)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='accounting_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'accounting_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='AccountingAuditLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(max_length=50)),
                    ('action', models.CharField(choices=[('push_invoice', 'Push Invoice'), ('record_payment', 'Record Payment'), ('test_connection', 'Test Connection'), ('refresh_token', 'Refresh Token'), ('poll_balance', 'Poll Invoice Balance'), ('push_customer', 'Push Customer'), ('pull_customers', 'Pull Customers'), ('pull_payments', 'Pull Payments'), ('pull_invoices', 'Pull Invoice State')], max_length=40)),
                    ('resource_type', models.CharField(blank=True, help_text='e.g. invoice, payment', max_length=40)),
                    ('resource_id', models.CharField(blank=True, help_text='Local PK of the source row (Invoice.pk / Payment.pk)', max_length=120)),
                    ('external_id', models.CharField(blank=True, help_text='Provider-side ID returned on success', max_length=120)),
                    ('success', models.BooleanField(default=False)),
                    ('http_status', models.PositiveIntegerField(blank=True, null=True)),
                    ('error_message', models.CharField(blank=True, max_length=500)),
                    ('request_summary', models.CharField(blank=True, max_length=500)),
                    ('response_summary', models.CharField(blank=True, max_length=500)),
                    ('connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='audit_logs', to='integrations.accountingconnection')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='accounting_audit_logs', to='core.organization')),
                ],
                options={
                    'db_table': 'accounting_audit_logs',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', '-created_at'], name='accounting__organiz_2bdae8_idx'), models.Index(fields=['connection', '-created_at'], name='accounting__connect_336c28_idx'), models.Index(fields=['action', 'success'], name='accounting__action_8ef67c_idx')],
                },
            ),
            migrations.CreateModel(
                name='PaymentConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('stripe', 'Stripe (cards + ACH)'), ('gocardless', 'GoCardless (Direct Debit / ACH)'), ('manual', 'Manual / external (no automation)')], default='manual', max_length=40)),
                    ('name', models.CharField(max_length=200)),
                    ('base_url', models.URLField(blank=True, max_length=500)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('sync_enabled', models.BooleanField(default=False, help_text='Allow live charges (off by default — sandbox first).')),
                    ('last_charge_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payment_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'payment_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='TaxConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('avalara', 'Avalara AvaTax'), ('taxjar', 'TaxJar'), ('manual', 'Manual / external (use invoice tax_rate)')], default='manual', max_length=40)),
                    ('name', models.CharField(max_length=200)),
                    ('base_url', models.URLField(blank=True, max_length=500)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_lookup_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tax_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'tax_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='WarrantyConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_type', models.CharField(choices=[('dell', 'Dell TechDirect Warranty'), ('hpe', 'HPE iLO Warranty'), ('lenovo', 'Lenovo Support Warranty'), ('manual', 'Manual / external (no automation)')], default='manual', max_length=40)),
                    ('name', models.CharField(max_length=200)),
                    ('base_url', models.URLField(blank=True, max_length=500)),
                    ('encrypted_credentials', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_lookup_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='warranty_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'warranty_connections',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='AccountingCustomerLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('provider_customer_id', models.CharField(help_text='Customer Id in the accounting system.', max_length=120)),
                    ('display_name', models.CharField(blank=True, help_text='Provider-side DisplayName, kept for reporting and matching.', max_length=255)),
                    ('source', models.CharField(choices=[('push', 'Created here, pushed to the provider'), ('matched', 'Matched an existing provider customer by name'), ('pull', 'Imported from the provider')], default='push', max_length=20)),
                    ('last_pushed_at', models.DateTimeField(blank=True, null=True)),
                    ('last_pulled_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('client_org', models.ForeignKey(help_text='The client this provider customer represents.', on_delete=django.db.models.deletion.CASCADE, related_name='accounting_customer_mappings', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='customer_links', to='integrations.accountingconnection')),
                    ('organization', models.ForeignKey(help_text='The tenant that owns the connection.', on_delete=django.db.models.deletion.CASCADE, related_name='accounting_customer_links', to='core.organization')),
                ],
                options={
                    'db_table': 'accounting_customer_links',
                    'ordering': ['display_name'],
                    'indexes': [models.Index(fields=['organization', 'connection'], name='accounting__organiz_91fdd4_idx')],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'client_org'), name='uniq_accounting_link_per_client'), models.UniqueConstraint(fields=('connection', 'provider_customer_id'), name='uniq_accounting_link_per_customer')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0029_migrate_customer_map').Migration.operations[0],  # RunPython
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RenameField(
            model_name='distributorconnection',
            old_name='webhook_token',
            new_name='webhook_token_hash',
        ),
        migrations.AlterField(
            model_name='distributorconnection',
            name='webhook_token_hash',
            field=models.CharField(blank=True, db_index=True, help_text='HMAC-SHA256 of the per-connection webhook URL token.', max_length=64),
        ),
        migrations.AlterField(
            model_name='accountingconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='distributorconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, help_text='Encrypted JSON with API keys, customer IDs, etc.', legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='distributorconnection',
            name='encrypted_webhook_secret',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json_key:s'),
        ),
        migrations.AlterField(
            model_name='grandstreamconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='m365connection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, help_text='Encrypted JSON with client_id and client_secret', legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='omadaconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='paymentconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='psaconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(help_text='Encrypted (enc2$ envelope) JSON with API keys, secrets, tokens', legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='rmmconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(help_text='Encrypted (enc2$ envelope) JSON with API keys, secrets, tokens', legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='taxconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='unificonnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, help_text='Encrypted JSON with api_key', legacy='v1_json'),
        ),
        migrations.AlterField(
            model_name='warrantyconnection',
            name='encrypted_credentials',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[14],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[15],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[16],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[17],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[18],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[19],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[20],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[21],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[22],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[23],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[24],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[25],  # RunPython
        _historical('integrations', '0031_seal_credentials_hash_webhook_token').Migration.operations[26],  # RunPython
        migrations.AddField(
            model_name='rmmconnection',
            name='customer_scope',
            field=models.CharField(choices=[('single', 'Single customer — every device belongs to this organization'), ('multi', 'Multiple customers — match each device to its RMM customer')], default='multi', help_text="Multi-customer connections hold devices whose customer can't be resolved for review instead of assigning them to this organization.", max_length=10),
        ),
        migrations.AddField(
            model_name='rmmconnection',
            name='sync_lock_until',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='client_id',
            field=models.CharField(blank=True, help_text='RMM customer ID', max_length=255),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='client_name',
            field=models.CharField(blank=True, help_text='RMM customer name', max_length=255),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='confirmed_customer_key',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='customer_key',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='data_refreshed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='link_candidates',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='link_note',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='link_status',
            field=models.CharField(blank=True, choices=[('', 'Not linked'), ('auto', 'Linked automatically'), ('confirmed', 'Linked by a technician'), ('review', 'Needs review'), ('unlinked', 'Left unlinked by a technician')], default='', max_length=10),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='ownership_note',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='ownership_status',
            field=models.CharField(choices=[('resolved', 'Customer resolved'), ('unresolved', 'Customer unresolved — needs review'), ('moved', 'Moved to another customer upstream — needs review')], default='resolved', max_length=12),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='pending_organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='rmmalert',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_alerts', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='rmmdevice',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_devices', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='rmmdevice',
            name='site_id',
            field=models.CharField(blank=True, help_text='RMM site/location ID', max_length=255),
        ),
        migrations.AlterField(
            model_name='rmmdevice',
            name='site_name',
            field=models.CharField(blank=True, help_text='RMM site/location name', max_length=255),
        ),
        migrations.AlterField(
            model_name='rmmsoftware',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_software', to='core.organization'),
        ),
        migrations.AddField(
            model_name='rmmconnection',
            name='console_base_url',
            field=models.URLField(blank=True, default='', help_text='Web console address, if different from the API URL (e.g. https://rmm.example.com for Tactical RMM)', max_length=500),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0032_rmm_customer_association').Migration.operations[19],  # RunPython
        migrations.AlterField(
            model_name='rmmconnection',
            name='provider_type',
            field=models.CharField(choices=[('atera', 'Atera'), ('connectwise_automate', 'ConnectWise Automate'), ('datto_rmm', 'Datto RMM'), ('ninjaone', 'NinjaOne'), ('rem0te', 'Rem0te'), ('tactical_rmm', 'Tactical RMM')], max_length=50),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0034_ticket_rmm_pairing_keys').Migration.operations[0],  # RunPython
    ]
