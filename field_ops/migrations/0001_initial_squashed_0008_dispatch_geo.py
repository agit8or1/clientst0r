# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 8 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('field_ops', '0001_initial'), ('field_ops', '0002_timeclockentry_mobiledevice'), ('field_ops', '0003_locationretentionpolicy'), ('field_ops', '0004_autotimepreference'), ('field_ops', '0005_orgfopssettings_geofencevisit'), ('field_ops', '0006_mobiledevice_expo_push'), ('field_ops', '0007_mobiledevice_token_hashed'), ('field_ops', '0008_dispatch_geo')]

    initial = True

    dependencies = [
        ('api_mobile', '0001_initial'),
        ('core', '0060_organization_exposure_score_and_more'),
        ('locations', '0008_add_wan_model'),
        ('psa', '0056_ticketcomment_voice_meta_tickettimeentry_end_lat_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ClientSiteGeofence',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('kind', models.CharField(choices=[('radius', 'Radius (lat/lon + meters)'), ('polygon', 'Polygon (list of lat/lon vertices)')], default='radius', max_length=12)),
                    ('center_lat', models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
                    ('center_lon', models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
                    ('radius_meters', models.PositiveIntegerField(default=100)),
                    ('polygon_json', models.JSONField(blank=True, default=list)),
                    ('active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('location', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='geofences', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='geofences', to='core.organization')),
                ],
                options={
                    'verbose_name': 'Client site geofence',
                    'verbose_name_plural': 'Client site geofences',
                    'ordering': ['organization_id', 'name'],
                },
            ),
            migrations.CreateModel(
                name='TechnicianLocation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('lat', models.DecimalField(decimal_places=6, max_digits=9)),
                    ('lon', models.DecimalField(decimal_places=6, max_digits=9)),
                    ('accuracy', models.PositiveIntegerField(default=0, help_text='Reported accuracy radius in meters')),
                    ('timestamp', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('source', models.CharField(choices=[('mobile', 'Mobile app'), ('web', 'Web browser')], default='mobile', max_length=12)),
                    ('retention_until', models.DateField(db_index=True)),
                    ('tech', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='gps_pings', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Technician GPS ping',
                    'verbose_name_plural': 'Technician GPS pings',
                    'ordering': ['-timestamp'],
                    'indexes': [models.Index(fields=['tech', 'timestamp'], name='field_ops_t_tech_id_61fecc_idx')],
                },
            ),
            migrations.CreateModel(
                name='MobileDevice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('device_id', models.UUIDField(unique=True)),
                    ('platform', models.CharField(choices=[('ios', 'iOS'), ('android', 'Android')], max_length=10)),
                    ('name', models.CharField(blank=True, max_length=200)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('revoked', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('token', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='authtoken.token')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mobile_devices', to=settings.AUTH_USER_MODEL)),
                    ('expo_push_token', models.CharField(blank=True, default='', max_length=200)),
                    ('notifications_enabled', models.BooleanField(default=True)),
                    ('auth_token', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='api_mobile.mobileauthtoken')),
                ],
                options={
                    'verbose_name': 'Mobile device',
                    'verbose_name_plural': 'Mobile devices',
                    'ordering': ['-last_seen_at'],
                    'indexes': [models.Index(fields=['user', '-last_seen_at'], name='field_ops_m_user_id_30540c_idx')],
                },
            ),
            migrations.CreateModel(
                name='TimeclockEntry',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('clocked_in_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('clocked_out_at', models.DateTimeField(blank=True, db_index=True, null=True)),
                    ('source', models.CharField(choices=[('mobile', 'Mobile app'), ('web', 'Web browser'), ('manual', 'Manual entry')], default='mobile', max_length=12)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('derived_time_entry', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.tickettimeentry')),
                    ('location', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='timeclock_entries', to='locations.location')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='timeclock_entries', to='core.organization')),
                    ('project', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='timeclock_entries', to='psa.project')),
                    ('tech', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='timeclock_entries', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='timeclock_entries', to='psa.ticket')),
                ],
                options={
                    'verbose_name': 'Timeclock entry',
                    'verbose_name_plural': 'Timeclock entries',
                    'ordering': ['-clocked_in_at'],
                    'indexes': [models.Index(fields=['tech', '-clocked_in_at'], name='field_ops_t_tech_id_31ace9_idx'), models.Index(fields=['organization', '-clocked_in_at'], name='field_ops_t_organiz_76298b_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('clocked_out_at__isnull', True)), fields=('tech',), name='field_ops_one_open_timeclock_per_tech')],
                },
            ),
            migrations.CreateModel(
                name='LocationRetentionPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('retention_days', models.PositiveIntegerField(default=90)),
                    ('apply_to_geofence_only', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='location_retention_policy', to='core.organization')),
                ],
                options={
                    'verbose_name': 'Location retention policy',
                    'verbose_name_plural': 'Location retention policies',
                },
            ),
            migrations.CreateModel(
                name='AutoTimePreference',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('mode', models.CharField(choices=[('always_on', 'Always on (auto-start time entries silently)'), ('ask_first', 'Ask first (push notification, requires confirm)'), ('off', 'Off (no auto-time)')], default='ask_first', max_length=12)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='auto_time_preference', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Auto-time preference',
                    'verbose_name_plural': 'Auto-time preferences',
                },
            ),
            migrations.CreateModel(
                name='PendingAutoTime',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('entered_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('confirmed_at', models.DateTimeField(blank=True, null=True)),
                    ('cancelled_at', models.DateTimeField(blank=True, null=True)),
                    ('geofence', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='field_ops.clientsitegeofence')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('suggested_ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pending_auto_time', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-entered_at'],
                    'indexes': [models.Index(fields=['user', '-entered_at'], name='field_ops_p_user_id_6f31b7_idx')],
                },
            ),
            migrations.CreateModel(
                name='OrganizationFieldOpsSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('geofence_only_mode', models.BooleanField(default=False)),
                    ('retention_days', models.PositiveIntegerField(default=90)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='field_ops_settings', to='core.organization')),
                ],
                options={
                    'verbose_name': 'Org Field Ops settings',
                    'verbose_name_plural': 'Org Field Ops settings',
                },
            ),
            migrations.CreateModel(
                name='GeofenceVisit',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('entered_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('exited_at', models.DateTimeField(blank=True, null=True)),
                    ('geofence', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='visits', to='field_ops.clientsitegeofence')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='geofence_visits', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-entered_at'],
                    'indexes': [models.Index(fields=['user', '-entered_at'], name='field_ops_g_user_id_b1e9f7_idx'), models.Index(fields=['geofence', '-entered_at'], name='field_ops_g_geofenc_ca557a_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('field_ops', '0007_mobiledevice_token_hashed').Migration.operations[1],  # RunPython
        migrations.RemoveField(
            model_name='mobiledevice',
            name='token',
        ),
        migrations.RenameField(
            model_name='mobiledevice',
            old_name='auth_token',
            new_name='token',
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DispatchGeoSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('enabled', models.BooleanField(default=False)),
                    ('freshness_minutes', models.PositiveSmallIntegerField(default=30, help_text='A position older than this is not used.')),
                    ('retention_hours', models.PositiveSmallIntegerField(default=8, help_text='Last-known positions are deleted after this many hours.')),
                    ('distance_unit', models.CharField(choices=[('mi', 'Miles'), ('km', 'Kilometres')], default='mi', max_length=2)),
                    ('average_speed', models.PositiveSmallIntegerField(default=30, help_text='Average travel speed, in the distance unit per hour.')),
                    ('road_factor', models.DecimalField(decimal_places=2, default=Decimal('1.30'), help_text='Straight-line distance × this ≈ road distance.', max_digits=4)),
                    ('routing_provider', models.CharField(choices=[('none', 'None — straight-line estimate only'), ('osrm', 'OSRM-compatible routing server (administrator-configured URL)')], default='none', max_length=10)),
                    ('routing_base_url', models.URLField(blank=True, help_text='e.g. https://router.example.com — used only for on-demand road estimates.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Dispatch geo settings',
                    'verbose_name_plural': 'Dispatch geo settings',
                },
            ),
            migrations.CreateModel(
                name='DispatchLocationConsent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('share_with_dispatch', models.BooleanField(default=False)),
                    ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='dispatch_location_consent', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Dispatch location consent',
                },
            ),
            migrations.CreateModel(
                name='DispatchPosition',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('lat', models.DecimalField(decimal_places=6, max_digits=9)),
                    ('lon', models.DecimalField(decimal_places=6, max_digits=9)),
                    ('accuracy', models.PositiveIntegerField(default=0, help_text='Metres')),
                    ('recorded_at', models.DateTimeField(db_index=True)),
                    ('source', models.CharField(choices=[('gps', 'Mobile app GPS'), ('geofence', 'Inside a customer geofence (centre point; raw position not kept)')], default='gps', max_length=10)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='dispatch_position', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Dispatch last-known position',
                },
            ),
        ]),
    ]
