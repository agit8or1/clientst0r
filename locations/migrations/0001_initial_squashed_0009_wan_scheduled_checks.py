# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 9 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('locations', '0001_initial'), ('locations', '0002_alter_location_unique_together_and_more'), ('locations', '0003_alter_locationfloorplan_source'), ('locations', '0004_alter_location_email_alter_location_floorplan_error_and_more'), ('locations', '0005_alter_location_email_alter_location_floorplan_error_and_more'), ('locations', '0006_add_property_diagram'), ('locations', '0007_alter_location_state'), ('locations', '0008_add_wan_model'), ('locations', '0009_wan_scheduled_checks')]

    initial = True

    dependencies = [
        ('core', '0026_add_global_locations_map_enabled'),
        ('docs', '0009_make_diagram_organization_nullable'),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Location',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text="Location name (e.g., 'Main Office', 'Warehouse #2')", max_length=255)),
                    ('location_type', models.CharField(choices=[('office', 'Office'), ('warehouse', 'Warehouse'), ('datacenter', 'Data Center'), ('retail', 'Retail Store'), ('branch', 'Branch Office'), ('manufacturing', 'Manufacturing'), ('coworking', 'Co-working Space'), ('remote', 'Remote Site'), ('other', 'Other')], default='office', max_length=20)),
                    ('street_address', models.CharField(max_length=255)),
                    ('street_address_2', models.CharField(blank=True, default='', max_length=255, null=True)),
                    ('city', models.CharField(max_length=100)),
                    ('state', models.CharField(blank=True, default='', max_length=50)),
                    ('postal_code', models.CharField(max_length=20)),
                    ('country', models.CharField(default='United States', max_length=100)),
                    ('latitude', models.DecimalField(blank=True, decimal_places=7, help_text='GPS latitude coordinate', max_digits=10, null=True)),
                    ('longitude', models.DecimalField(blank=True, decimal_places=7, help_text='GPS longitude coordinate', max_digits=10, null=True)),
                    ('building_sqft', models.IntegerField(blank=True, help_text='Total building square footage', null=True)),
                    ('floors_count', models.IntegerField(blank=True, help_text='Number of floors in building', null=True)),
                    ('year_built', models.IntegerField(blank=True, help_text='Year building was constructed', null=True)),
                    ('property_type', models.CharField(blank=True, default='', help_text="Property classification (e.g., 'Commercial Office')", max_length=100, null=True)),
                    ('property_id', models.CharField(blank=True, default='', help_text='Tax assessor parcel ID', max_length=100, null=True)),
                    ('google_place_id', models.CharField(blank=True, default='', help_text='Google Places API identifier', max_length=255, null=True)),
                    ('external_data', models.JSONField(blank=True, default=dict, help_text='Raw data from external APIs (property records, etc.)')),
                    ('is_primary', models.BooleanField(default=False, help_text='Primary/headquarters location for organization')),
                    ('status', models.CharField(choices=[('active', 'Active'), ('inactive', 'Inactive'), ('planned', 'Planned'), ('closed', 'Closed')], default='active', max_length=20)),
                    ('notes', models.TextField(blank=True)),
                    ('phone', models.CharField(blank=True, default='', max_length=50, null=True)),
                    ('email', models.EmailField(blank=True, default='', max_length=254, null=True)),
                    ('website', models.URLField(blank=True, default='', null=True)),
                    ('satellite_image', models.ImageField(blank=True, help_text='Satellite imagery of building', upload_to='locations/satellite/%Y/%m/')),
                    ('street_view_image', models.ImageField(blank=True, help_text='Street view photo of building', upload_to='locations/street/%Y/%m/')),
                    ('area_map_image', models.ImageField(blank=True, help_text='Area map showing surrounding context', upload_to='locations/maps/%Y/%m/')),
                    ('floorplan_generated', models.BooleanField(default=False, help_text='Has floor plan been auto-generated?')),
                    ('floorplan_generated_at', models.DateTimeField(blank=True, help_text='When floor plan was last generated', null=True)),
                    ('floorplan_generation_status', models.CharField(blank=True, default='', help_text='Status of floor plan generation (pending, processing, completed, failed)', max_length=50, null=True)),
                    ('floorplan_error', models.TextField(blank=True, default='', help_text='Error message if floor plan generation failed', null=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='Owner organization (leave blank for shared/global locations)', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='locations', to='core.organization')),
                    ('associated_organizations', models.ManyToManyField(blank=True, help_text='Organizations that have access to this shared location', related_name='associated_locations', to='core.organization')),
                    ('is_shared', models.BooleanField(default=False, help_text='Shared location (e.g., data center, co-location facility) that multiple organizations can use')),
                    ('property_diagram', models.ImageField(blank=True, help_text='Property diagram/floor plan from tax collector or property appraiser records', upload_to='locations/diagrams/%Y/%m/')),
                ],
                options={
                    'db_table': 'locations',
                    'ordering': ['-is_primary', 'name'],
                    'indexes': [models.Index(fields=['organization', 'is_primary'], name='locations_organiz_c1b119_idx'), models.Index(fields=['organization', 'status'], name='locations_organiz_909dce_idx'), models.Index(fields=['latitude', 'longitude'], name='locations_latitud_4052bd_idx'), models.Index(fields=['is_shared'], name='locations_is_shar_ec2e5c_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('organization__isnull', False)), fields=('organization', 'name'), name='unique_org_location_name')],
                    'unique_together': set(),
                },
            ),
            migrations.CreateModel(
                name='LocationFloorPlan',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('floor_number', models.IntegerField(default=1, help_text='Floor level (1 = ground floor, 0 = basement, 2 = second floor)')),
                    ('floor_name', models.CharField(help_text="Descriptive name (e.g., 'Ground Floor', '2nd Floor', 'Basement')", max_length=100)),
                    ('width_feet', models.DecimalField(decimal_places=2, help_text='Floor width in feet', max_digits=8)),
                    ('length_feet', models.DecimalField(decimal_places=2, help_text='Floor length in feet', max_digits=8)),
                    ('ceiling_height_feet', models.DecimalField(blank=True, decimal_places=2, help_text='Ceiling height in feet', max_digits=5, null=True)),
                    ('total_sqft', models.IntegerField(help_text='Total floor area in square feet')),
                    ('source', models.CharField(choices=[('tax_record', 'Tax/Property Record'), ('satellite', 'Satellite Imagery Analysis'), ('building_footprint', 'Building Footprint Data'), ('user_input', 'User Provided'), ('ai_estimate', 'AI Estimation'), ('magicplan', 'MagicPlan Import'), ('hybrid', 'Multiple Sources')], default='ai_estimate', help_text='Primary data source for dimensions', max_length=20)),
                    ('confidence_score', models.DecimalField(blank=True, decimal_places=2, help_text='AI confidence score (0.00 to 1.00)', max_digits=4, null=True)),
                    ('ai_analysis', models.JSONField(blank=True, default=dict, help_text='Detailed AI analysis results and source data')),
                    ('diagram_xml', models.TextField(blank=True, default='', help_text='Draw.io XML for floor plan', null=True)),
                    ('template_used', models.CharField(blank=True, default='', help_text='Template used for generation (office, warehouse, etc.)', max_length=100, null=True)),
                    ('include_network', models.BooleanField(default=True, help_text='Include network equipment (APs, switches, cameras)')),
                    ('include_furniture', models.BooleanField(default=True, help_text='Include furniture and equipment')),
                    ('diagram', models.ForeignKey(blank=True, help_text='Link to generated diagram in docs module', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='floor_plan_locations', to='docs.diagram')),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='floor_plans', to='locations.location')),
                ],
                options={
                    'db_table': 'location_floor_plans',
                    'ordering': ['location', 'floor_number'],
                    'indexes': [models.Index(fields=['location', 'floor_number'], name='location_fl_locatio_4d9782_idx')],
                    'unique_together': {('location', 'floor_number')},
                },
            ),
            migrations.CreateModel(
                name='WAN',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text="Friendly name for this WAN connection (e.g., 'Primary Internet', 'Backup MPLS')", max_length=255)),
                    ('wan_type', models.CharField(choices=[('internet', 'Internet'), ('mpls', 'MPLS'), ('vpn', 'VPN'), ('dedicated', 'Dedicated Circuit'), ('fiber', 'Fiber'), ('cable', 'Cable'), ('dsl', 'DSL'), ('satellite', 'Satellite'), ('wireless', 'Wireless'), ('other', 'Other')], default='internet', max_length=20)),
                    ('circuit_id', models.CharField(blank=True, help_text='ISP circuit ID or account number', max_length=255)),
                    ('isp_name', models.CharField(help_text='Internet Service Provider or carrier name', max_length=255)),
                    ('isp_account_number', models.CharField(blank=True, help_text='Account number with ISP', max_length=255)),
                    ('isp_support_phone', models.CharField(blank=True, help_text='ISP support phone number', max_length=50)),
                    ('isp_support_email', models.EmailField(blank=True, help_text='ISP support email', max_length=254)),
                    ('bandwidth_download_mbps', models.DecimalField(blank=True, decimal_places=2, help_text='Download bandwidth in Mbps', max_digits=10, null=True)),
                    ('bandwidth_upload_mbps', models.DecimalField(blank=True, decimal_places=2, help_text='Upload bandwidth in Mbps', max_digits=10, null=True)),
                    ('static_ip', models.GenericIPAddressField(blank=True, help_text='Static IP address (if applicable)', null=True)),
                    ('subnet_mask', models.GenericIPAddressField(blank=True, help_text='Subnet mask', null=True)),
                    ('gateway', models.GenericIPAddressField(blank=True, help_text='Default gateway', null=True)),
                    ('dns_primary', models.GenericIPAddressField(blank=True, help_text='Primary DNS server', null=True)),
                    ('dns_secondary', models.GenericIPAddressField(blank=True, help_text='Secondary DNS server', null=True)),
                    ('monitoring_enabled', models.BooleanField(default=False, help_text='Enable uptime and performance monitoring for this WAN connection')),
                    ('monitor_target', models.CharField(blank=True, help_text='IP address or hostname to ping/monitor for this WAN (e.g., gateway IP or public IP)', max_length=255)),
                    ('monitor_interval_minutes', models.PositiveIntegerField(default=5, help_text='How often to check WAN status (in minutes)')),
                    ('status', models.CharField(choices=[('active', 'Active'), ('inactive', 'Inactive'), ('planned', 'Planned'), ('down', 'Down'), ('maintenance', 'Under Maintenance')], default='active', max_length=20)),
                    ('last_checked_at', models.DateTimeField(blank=True, help_text='Last time this WAN was checked', null=True)),
                    ('last_response_time_ms', models.PositiveIntegerField(blank=True, help_text='Last ping response time in milliseconds', null=True)),
                    ('uptime_percentage', models.DecimalField(blank=True, decimal_places=2, help_text='Uptime percentage (last 30 days)', max_digits=5, null=True)),
                    ('last_down_at', models.DateTimeField(blank=True, help_text='Last time this WAN went down', null=True)),
                    ('monthly_cost', models.DecimalField(blank=True, decimal_places=2, help_text='Monthly cost in dollars', max_digits=10, null=True)),
                    ('contract_start_date', models.DateField(blank=True, help_text='Contract start date', null=True)),
                    ('contract_end_date', models.DateField(blank=True, help_text='Contract end date', null=True)),
                    ('contract_term_months', models.PositiveIntegerField(blank=True, help_text='Contract term length in months', null=True)),
                    ('notes', models.TextField(blank=True, help_text='Additional notes about this WAN connection')),
                    ('is_primary', models.BooleanField(default=False, help_text='Primary WAN connection for this location')),
                    ('location', models.ForeignKey(help_text='Location where this WAN connection is terminated', on_delete=django.db.models.deletion.CASCADE, related_name='wan_connections', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='wan_connections', to='core.organization')),
                    ('alert_state', models.CharField(choices=[('up', 'Up'), ('down', 'Down')], default='up', max_length=10)),
                    ('consecutive_failures', models.PositiveIntegerField(default=0)),
                    ('last_check_result', models.CharField(blank=True, choices=[('up', 'Answered'), ('down', 'No answer'), ('error', 'Check error')], default='', max_length=10)),
                    ('last_error', models.TextField(blank=True, default='')),
                    ('notify_on_down', models.BooleanField(default=True, help_text='Email when the connection stops answering, and when it recovers')),
                ],
                options={
                    'verbose_name': 'WAN Connection',
                    'verbose_name_plural': 'WAN Connections',
                    'db_table': 'wan_connections',
                    'ordering': ['location', '-is_primary', 'name'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='wan_connect_organiz_0dc9be_idx'), models.Index(fields=['location', 'is_primary'], name='wan_connect_locatio_ea2634_idx'), models.Index(fields=['monitoring_enabled'], name='wan_connect_monitor_8e233b_idx')],
                },
            ),
            migrations.CreateModel(
                name='WANCheck',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('checked_at', models.DateTimeField(db_index=True)),
                    ('result', models.CharField(choices=[('up', 'Answered'), ('down', 'No answer'), ('error', 'Check error')], max_length=10)),
                    ('response_time_ms', models.PositiveIntegerField(blank=True, null=True)),
                    ('error', models.TextField(blank=True, default='')),
                    ('wan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='checks', to='locations.wan')),
                ],
                options={
                    'db_table': 'wan_checks',
                    'ordering': ['-checked_at'],
                    'indexes': [models.Index(fields=['wan', 'checked_at'], name='wan_checks_wan_id_9efa6b_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='location',
            unique_together={('organization', 'name')},
        ),
        migrations.AlterUniqueTogether(
            name='locationfloorplan',
            unique_together={('location', 'floor_number')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='location',
            unique_together=set(),
        ),
    ]
