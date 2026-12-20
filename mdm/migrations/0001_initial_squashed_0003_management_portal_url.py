# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('mdm', '0001_initial'), ('mdm', '0002_policy_assignment'), ('mdm', '0003_management_portal_url')]

    initial = True

    dependencies = [
        ('assets', '0031_vendor_category'),
        ('core', '0139_offline_access_settings_devices'),
        ('integrations', '0048_sync_health_last_failure'),
        ('rmm_permissions', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='MdmConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider', models.CharField(choices=[('intune', 'Microsoft Intune (with Entra ID devices)'), ('jamf', 'Jamf Pro'), ('kandji', 'Kandji'), ('abm', 'Apple Business Manager'), ('android', 'Android Enterprise (Android Management API)'), ('mosyle', 'Mosyle (unavailable: no official API documentation)')], max_length=20)),
                    ('name', models.CharField(max_length=120)),
                    ('account_ref', models.CharField(blank=True, help_text='Tenant ID (Intune), subdomain (Kandji), enterprise ID or project ID (Android). Not a secret.', max_length=200)),
                    ('region', models.CharField(blank=True, choices=[('us', 'US'), ('eu', 'EU')], default='us', help_text='Kandji only.', max_length=4)),
                    ('base_url', models.URLField(blank=True, help_text='Jamf Pro only, e.g. https://example.jamfcloud.com')),
                    ('allow_private_address', models.BooleanField(default=False, help_text='Jamf Pro on the MSP or customer LAN. Only MSP staff who manage every customer can change this; changes are audited.', verbose_name='Server is on a private network')),
                    ('credentials', vault.secret_fields.SealedTextField(blank=True)),
                    ('credentials_updated_at', models.DateTimeField(blank=True, null=True)),
                    ('credentials_expire_on', models.DateField(blank=True, help_text='When the provider secret or key expires (e.g. an Entra client secret). Clientst0r warns 30 days before.', null=True)),
                    ('last_test_at', models.DateTimeField(blank=True, null=True)),
                    ('last_test_ok', models.BooleanField(blank=True, null=True)),
                    ('last_test_message', models.CharField(blank=True, max_length=500)),
                    ('provider_version', models.CharField(blank=True, max_length=100)),
                    ('granted_permissions', models.JSONField(blank=True, default=list, help_text='Permissions / roles the provider reported for this credential.')),
                    ('capabilities', models.JSONField(blank=True, default=dict, help_text='What this connection can read, as tested.')),
                    ('excess_permissions', models.JSONField(blank=True, default=list, help_text='Granted permissions beyond read-only inventory.')),
                    ('sync_interval_minutes', models.PositiveIntegerField(default=240)),
                    ('last_sync_at', models.DateTimeField(blank=True, help_text='Last complete, successful sync.', null=True)),
                    ('last_sync_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, help_text='ok / error', max_length=10)),
                    ('last_sync_error', models.TextField(blank=True)),
                    ('last_sync_count', models.PositiveIntegerField(blank=True, null=True)),
                    ('active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='The customer this connection belongs to. Empty = MSP-wide (devices mapped to customers by their enterprise / scope).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mdm_connections', to='core.organization')),
                    ('management_portal_url', models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL')),
                ],
                options={
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='MdmDevice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_id', models.CharField(help_text="The provider's stable device ID.", max_length=255)),
                    ('scope_key', models.CharField(blank=True, max_length=255)),
                    ('name', models.CharField(blank=True, max_length=255)),
                    ('platform', models.CharField(choices=[('windows', 'Windows'), ('macos', 'macOS'), ('ios', 'iPhone (iOS)'), ('ipados', 'iPad (iPadOS)'), ('android', 'Android'), ('linux', 'Linux'), ('other', 'Other')], default='other', max_length=10)),
                    ('manufacturer', models.CharField(blank=True, max_length=255)),
                    ('model', models.CharField(blank=True, max_length=255)),
                    ('serial_number', models.CharField(blank=True, db_index=True, max_length=255)),
                    ('os_name', models.CharField(blank=True, max_length=100)),
                    ('os_version', models.CharField(blank=True, max_length=100)),
                    ('enrollment', models.CharField(blank=True, help_text='Enrollment type / state as reported.', max_length=120)),
                    ('enrolled_at', models.DateTimeField(blank=True, null=True)),
                    ('last_checkin_at', models.DateTimeField(blank=True, null=True)),
                    ('compliance', models.CharField(choices=[('compliant', 'Compliant'), ('noncompliant', 'Not compliant'), ('grace', 'In grace period'), ('error', 'Error / conflict'), ('unknown', 'Unknown'), ('not_reported', 'Not reported by this provider')], default='unknown', max_length=15)),
                    ('compliance_detail', models.CharField(blank=True, max_length=500)),
                    ('encrypted', models.BooleanField(blank=True, help_text='Empty = not reported.', null=True)),
                    ('policy_state', models.CharField(blank=True, max_length=255)),
                    ('ownership', models.CharField(choices=[('corporate', 'Corporate'), ('personal', 'Personal'), ('unknown', 'Unknown')], default='unknown', max_length=10)),
                    ('assigned_user_name', models.CharField(blank=True, max_length=255)),
                    ('assigned_user_email', models.CharField(blank=True, db_index=True, max_length=255)),
                    ('apps', models.JSONField(blank=True, default=list, help_text='[{name, version}] — corporate devices only, where the provider returns them.')),
                    ('apps_supported', models.BooleanField(default=False)),
                    ('extra', models.JSONField(blank=True, default=dict, help_text='Other reported facts (no secrets).')),
                    ('observed_at', models.DateTimeField(default=django.utils.timezone.now, help_text='When a sync last returned this device.')),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('removed_at', models.DateTimeField(blank=True, help_text='Set when a complete sync no longer returned the device.', null=True)),
                    ('link_status', models.CharField(blank=True, choices=[('', 'Unmatched'), ('auto', 'Matched automatically'), ('confirmed', 'Matched by a technician'), ('review', 'Needs review'), ('unlinked', 'Left unmatched by a technician')], default='', max_length=10)),
                    ('link_note', models.CharField(blank=True, max_length=500)),
                    ('link_candidates', models.JSONField(blank=True, default=list)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='mdm_devices', to='assets.asset')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='devices', to='mdm.mdmconnection')),
                    ('organization', models.ForeignKey(blank=True, help_text='Empty = not mapped to a customer.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mdm_devices', to='core.organization')),
                    ('rmm_device', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='mdm_devices', to='integrations.rmmdevice')),
                ],
                options={
                    'ordering': ['name'],
                    'indexes': [models.Index(fields=['organization', 'compliance'], name='mdm_mdmdevi_organiz_a9ce24_idx'), models.Index(fields=['organization', 'removed_at'], name='mdm_mdmdevi_organiz_a0ddbb_idx')],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'provider_id'), name='uniq_mdm_device')],
                },
            ),
            migrations.CreateModel(
                name='MdmAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('noncompliant', 'Not compliant'), ('unencrypted', 'Not encrypted'), ('stale', 'No recent check-in'), ('sync_stale', 'No recent data from connection'), ('credentials_expiring', 'Credentials expiring')], max_length=25)),
                    ('severity', models.CharField(choices=[('warning', 'Warning'), ('critical', 'Critical')], default='warning', max_length=10)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')], default='open', max_length=15)),
                    ('title', models.CharField(max_length=300)),
                    ('detail', models.TextField(blank=True)),
                    ('dedup_key', models.CharField(max_length=300)),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mdm_alerts', to='core.organization')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='mdm.mdmconnection')),
                    ('device', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='mdm.mdmdevice')),
                ],
                options={
                    'ordering': ['-last_seen_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='mdm_mdmaler_organiz_3f1332_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('status__in', ['open', 'acknowledged'])), fields=('connection', 'dedup_key'), name='uniq_mdm_live_alert')],
                },
            ),
            migrations.CreateModel(
                name='MdmLifecycleRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('leaver', 'Leaver (offboarding)'), ('joiner', 'Joiner (onboarding)')], max_length=10)),
                    ('person_email', models.CharField(max_length=255)),
                    ('person_name', models.CharField(blank=True, max_length=255)),
                    ('device_ids', models.JSONField(blank=True, default=list, help_text='MdmDevice ids covered by steps.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mdm_lifecycle_runs', to='psa.ticket')),
                ],
                options={
                    'ordering': ['-created_at'],
                    'constraints': [models.UniqueConstraint(fields=('ticket', 'kind'), name='uniq_mdm_lifecycle_run')],
                },
            ),
            migrations.CreateModel(
                name='MdmPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('include_personal_devices', models.BooleanField(default=False, help_text='Record personal (BYOD) devices. Their app lists are never recorded.')),
                    ('collect_apps', models.BooleanField(default=True, help_text='Record installed apps of corporate devices where the provider returns them.')),
                    ('stale_days', models.PositiveIntegerField(default=14, help_text='A device with no check-in for this long is stale.')),
                    ('alert_noncompliant', models.BooleanField(default=True)),
                    ('alert_unencrypted', models.BooleanField(default=True)),
                    ('alert_stale', models.BooleanField(default=True)),
                    ('auto_ticket', models.BooleanField(default=False, help_text='Open a ticket for each new alert (one per alert).')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mdm_policy', to='core.organization')),
                ],
                options={
                    'verbose_name_plural': 'MDM policies',
                },
            ),
            migrations.CreateModel(
                name='MdmCustomerMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope_key', models.CharField(help_text='e.g. enterprises/LC01234567', max_length=255)),
                    ('scope_label', models.CharField(blank=True, max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mappings', to='mdm.mdmconnection')),
                    ('organization', models.ForeignKey(blank=True, help_text='Empty = not mapped yet.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mdm_mappings', to='core.organization')),
                ],
                options={
                    'ordering': ['scope_label', 'scope_key'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'scope_key'), name='uniq_mdm_mapping')],
                },
            ),
            migrations.CreateModel(
                name='PolicyAssignmentRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('mdm', 'Device management (MDM)'), ('rmm', 'RMM')], max_length=5)),
                    ('provider', models.CharField(help_text='Provider key at request time', max_length=40)),
                    ('operation', models.CharField(choices=[('assign', 'Assign'), ('remove', 'Remove')], default='assign', max_length=8)),
                    ('policy_ref', models.CharField(help_text="The provider's ID for the policy or profile", max_length=200)),
                    ('policy_name', models.CharField(max_length=200)),
                    ('reason', models.CharField(max_length=500)),
                    ('digest', models.CharField(help_text='SHA-256 of the exact operation (customer, source, policy, operation, devices); binds the approval', max_length=64)),
                    ('status', models.CharField(choices=[('pending_approval', 'Waiting for approval'), ('approved', 'Approved — ready to send'), ('handed_off', 'Handed off — carry out in the provider console'), ('sent', 'Sent to the provider'), ('completed', 'Completed'), ('partial', 'Partly completed'), ('failed', 'Failed'), ('rejected', 'Approval rejected'), ('cancelled', 'Cancelled')], default='pending_approval', max_length=20)),
                    ('delivery', models.CharField(default='manual', help_text="'provider' once the provider's assignment call is verified; 'manual' (hand-off) until then", max_length=10)),
                    ('sent_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('approval', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='rmm_permissions.rmmapproval')),
                    ('mdm_connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='policy_requests', to='mdm.mdmconnection')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('rmm_connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='integrations.rmmconnection')),
                    ('sent_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='mdm_policya_organiz_130bd8_idx')],
                },
            ),
            migrations.CreateModel(
                name='PolicyAssignmentTarget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('device_name', models.CharField(max_length=255)),
                    ('device_ref', models.CharField(help_text="The provider's device ID as recorded", max_length=255)),
                    ('platform', models.CharField(blank=True, max_length=20)),
                    ('result', models.CharField(choices=[('pending', 'Waiting'), ('not_sent', 'Not sent — carry out in the provider console'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('refused', 'Refused by the provider')], default='pending', max_length=10)),
                    ('result_message', models.CharField(blank=True, max_length=500)),
                    ('result_source', models.CharField(blank=True, help_text="'provider' (reported by the provider) or 'technician' (recorded from the provider console)", max_length=12)),
                    ('result_at', models.DateTimeField(blank=True, null=True)),
                    ('mdm_device', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='mdm.mdmdevice')),
                    ('request', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='targets', to='mdm.policyassignmentrequest')),
                    ('result_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('rmm_device', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='integrations.rmmdevice')),
                ],
                options={
                    'ordering': ['device_name', 'pk'],
                },
            ),
        ]),
    ]
