# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('network_discovery', '0001_initial'), ('network_discovery', '0002_discoverysite_networklink_switchportentry'), ('network_discovery', '0003_discoverysite_scan_requested_at'), ('network_discovery', '0004_remove_discoverysite_snmp')]

    initial = True

    dependencies = [
        ('assets', '0026_asset_vendor_end_of_life_asset_vendor_end_of_support'),
        ('core', '0069_alter_systemsetting_background_policy'),
        ('locations', '0008_add_wan_model'),
        ('vault', '0014_webextensionauthtoken'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='NetworkDiscoveryImport',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('device_count', models.PositiveIntegerField(default=0)),
                    ('imported_count', models.PositiveIntegerField(default=0)),
                    ('updated_count', models.PositiveIntegerField(default=0)),
                    ('skipped_count', models.PositiveIntegerField(default=0)),
                    ('error_count', models.PositiveIntegerField(default=0)),
                    ('is_dry_run', models.BooleanField(default=False, help_text='A preview: results were parsed and matched but nothing was written to the asset register.')),
                    ('raw_payload', models.JSONField(blank=True, default=dict, help_text='Summarised submission. Not the full device list — that is in the result rows.')),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_imports', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_imports', to='core.organization')),
                    ('uploaded_by_user', models.ForeignKey(blank=True, help_text='Whoever generated the token. The upload itself is unauthenticated, so this is attribution, not identity.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='network_discovery_imports', to=settings.AUTH_USER_MODEL)),
                    ('token', models.ForeignKey(blank=True, help_text='The token used. SET_NULL so an import survives a token purge.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='imports', to='network_discovery.networkdiscoverytoken')),
                ],
                options={
                    'db_table': 'network_discovery_imports',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='NetworkDiscoveryAssetResult',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('mac_address', models.CharField(blank=True, max_length=32)),
                    ('hostname', models.CharField(blank=True, max_length=255)),
                    ('vendor', models.CharField(blank=True, max_length=255)),
                    ('device_type', models.CharField(blank=True, max_length=60)),
                    ('discovery_method', models.CharField(blank=True, max_length=60)),
                    ('status', models.CharField(choices=[('created', 'Created a new asset'), ('updated', 'Updated an existing asset'), ('matched', 'Matched an existing asset; nothing to change'), ('skipped', 'Skipped'), ('error', 'Error'), ('preview', 'Preview only — nothing written')], max_length=20)),
                    ('detail', models.CharField(blank=True, max_length=255)),
                    ('raw', models.JSONField(blank=True, default=dict)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='network_discovery_results', to='assets.asset')),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_results', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_results', to='core.organization')),
                    ('discovery_import', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='results', to='network_discovery.networkdiscoveryimport')),
                ],
                options={
                    'db_table': 'network_discovery_asset_results',
                    'ordering': ['ip_address', 'id'],
                },
            ),
            migrations.CreateModel(
                name='NetworkDiscoveryToken',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('token_hash', models.CharField(db_index=True, help_text='SHA-256 of the token. The plaintext is never stored.', max_length=64, unique=True)),
                    ('expires_at', models.DateTimeField(db_index=True)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('used_at', models.DateTimeField(blank=True, help_text='First successful use.', null=True)),
                    ('max_uses', models.PositiveIntegerField(default=1, help_text='Single-use by default. A sweep that has to be re-run gets a new token rather than a reusable one.')),
                    ('use_count', models.PositiveIntegerField(default=0)),
                    ('source_ip_last_used', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent_last_used', models.CharField(blank=True, max_length=255)),
                    ('notes', models.CharField(blank=True, max_length=255)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='network_discovery_tokens_created', to=settings.AUTH_USER_MODEL)),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_tokens', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_discovery_tokens', to='core.organization')),
                ],
                options={
                    'db_table': 'network_discovery_tokens',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'location', '-created_at'], name='nd_token_org_loc_idx')],
                },
            ),
            migrations.CreateModel(
                name='DiscoverySite',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text='What this collector is, e.g. "HQ closet Raspberry Pi".', max_length=120)),
                    ('key_hash', models.CharField(db_index=True, help_text='SHA-256 of the collector key. The plaintext is never stored.', max_length=64, unique=True)),
                    ('key_rotated_at', models.DateTimeField(blank=True, null=True)),
                    ('is_enabled', models.BooleanField(default=True, help_text='Disable to stop a collector without deleting its history.')),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('subnets', models.JSONField(blank=True, default=list, help_text='CIDR ranges to sweep. Empty means "work it out locally", the same behaviour as the Phase 32 script.')),
                    ('scan_interval_minutes', models.PositiveIntegerField(default=1440, help_text='How often the collector should scan. Daily by default; an hourly sweep of a large site is mostly noise.')),
                    ('classify_enabled', models.BooleanField(default=False, help_text='Probe a handful of well-known ports to guess device types.')),
                    ('last_seen_at', models.DateTimeField(blank=True, help_text='Last time the collector asked for its configuration.', null=True)),
                    ('last_scan_at', models.DateTimeField(blank=True, null=True)),
                    ('last_source_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('collector_version', models.CharField(blank=True, max_length=40)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='discovery_sites_created', to=settings.AUTH_USER_MODEL)),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='discovery_sites', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='discovery_sites', to='core.organization')),
                    ('scan_requested_at', models.DateTimeField(blank=True, help_text='Set by an operator asking for a scan. Cleared when the collector next fetches its configuration.', null=True)),
                ],
                options={
                    'db_table': 'network_discovery_sites',
                    'ordering': ['organization__name', 'name'],
                    'unique_together': {('organization', 'location', 'name')},
                },
            ),
            migrations.CreateModel(
                name='NetworkLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('local_port', models.CharField(blank=True, max_length=120)),
                    ('remote_name', models.CharField(blank=True, max_length=255)),
                    ('remote_port', models.CharField(blank=True, max_length=120)),
                    ('remote_mac', models.CharField(blank=True, max_length=32)),
                    ('remote_description', models.CharField(blank=True, max_length=255)),
                    ('source', models.CharField(choices=[('lldp', 'LLDP'), ('cdp', 'CDP'), ('manual', 'Entered by hand')], default='lldp', max_length=10)),
                    ('first_seen_at', models.DateTimeField(auto_now_add=True)),
                    ('last_seen_at', models.DateTimeField(db_index=True)),
                    ('local_asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_links_local', to='assets.asset')),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_links', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_links', to='core.organization')),
                    ('remote_asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='network_links_remote', to='assets.asset')),
                    ('site', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='links', to='network_discovery.discoverysite')),
                ],
                options={
                    'db_table': 'network_discovery_links',
                    'ordering': ['local_asset__name', 'local_port'],
                    'indexes': [models.Index(fields=['organization', 'location', '-last_seen_at'], name='nd_link_org_loc_idx')],
                    'unique_together': {('local_asset', 'local_port', 'remote_name', 'remote_port')},
                },
            ),
            migrations.CreateModel(
                name='SwitchPortEntry',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('port_name', models.CharField(max_length=120)),
                    ('vlan_id', models.PositiveIntegerField(blank=True, null=True)),
                    ('mac_address', models.CharField(db_index=True, max_length=32)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('first_seen_at', models.DateTimeField(auto_now_add=True)),
                    ('last_seen_at', models.DateTimeField(db_index=True)),
                    ('device_asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='switch_port_entries', to='assets.asset')),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='switch_ports', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='switch_ports', to='core.organization')),
                    ('site', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='switch_ports', to='network_discovery.discoverysite')),
                    ('switch_asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='switch_ports', to='assets.asset')),
                ],
                options={
                    'db_table': 'network_discovery_switch_ports',
                    'ordering': ['switch_asset__name', 'port_name', 'mac_address'],
                    'indexes': [models.Index(fields=['organization', 'mac_address'], name='nd_port_org_mac_idx')],
                    'unique_together': {('switch_asset', 'port_name', 'vlan_id', 'mac_address')},
                },
            ),
        ]),
    ]
