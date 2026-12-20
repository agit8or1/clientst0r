# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 8 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('events', '0001_initial'), ('events', '0002_retention_overrides'), ('events', '0003_connect_source'), ('events', '0004_monitoring_coverage'), ('events', '0005_endpoint_mdm_source'), ('events', '0006_security_ingest_limits_switches'), ('events', '0007_ti_workflows'), ('events', '0008_cascade_checked')]

    initial = True

    dependencies = [
        ('psa', '0116_b3_report'),
        ('security_alerts', '0012_webhook_signature_cutover'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='EventSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('ingestion_enabled', models.BooleanField(default=True, help_text='Copy source alerts into the shared event layer')),
                    ('retention_days', models.PositiveIntegerField(default=180, help_text='Delete closed events after this many days')),
                    ('raw_retention_days', models.PositiveIntegerField(default=30, help_text='Clear the raw payload copy after this many days')),
                    ('max_events', models.PositiveIntegerField(default=200000, help_text='Storage quota: oldest closed events go first when exceeded')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_retention_days', models.JSONField(blank=True, default=dict, help_text='Per-source override of retention_days {source: days}')),
                    ('backfill_enabled', models.BooleanField(default=True, help_text='Retrieve missed events after a monitoring source recovers, where the source supports it')),
                    ('backfill_max_lookback_hours', models.PositiveIntegerField(default=168, help_text='Never ask a source for events older than this (hours), whatever it allows')),
                    ('coverage_gap_notify_minutes', models.PositiveIntegerField(default=60, help_text='E-mail technicians once when a critical source has been interrupted this long (0 = never)')),
                    ('coverage_recovery_notify', models.BooleanField(default=True, help_text='E-mail technicians once when a gap could not be fully recovered')),
                    ('ai_analysis_enabled', models.BooleanField(default=True, help_text='OPTIONAL AI: allow AI analysis of incidents (also needs AI features switched on)')),
                    ('automation_enabled', models.BooleanField(default=True, help_text='Run alert ticket rules and auto-run remediation playbooks automatically')),
                    ('correlation_enabled', models.BooleanField(default=True, help_text='Group new security alerts into incidents and related events automatically')),
                    ('push_rate_limit_per_minute', models.PositiveIntegerField(default=600, help_text='Webhook deliveries per minute per connection (0 = no limit)')),
                ],
                options={
                    'db_table': 'events_settings',
                },
            ),
            migrations.CreateModel(
                name='SourceHealth',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('security_alert', 'Security alerts (vendors and SIEM)'), ('rmm', 'RMM alerts'), ('rem0te', 'Rem0te alerts'), ('backup', 'Backup alerts'), ('monitor', 'Website monitors'), ('connect', 'Connected applications'), ('mdm', 'Device management (MDM)'), ('threat_intel', 'Threat intelligence alerts')], max_length=20, unique=True)),
                    ('last_run_at', models.DateTimeField(blank=True, null=True)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.CharField(blank=True, default='', max_length=500)),
                    ('last_error_at', models.DateTimeField(blank=True, null=True)),
                    ('consecutive_failures', models.PositiveIntegerField(default=0)),
                    ('last_batch', models.PositiveIntegerField(default=0)),
                    ('total_projected', models.PositiveBigIntegerField(default=0)),
                    ('scan_watermark', models.PositiveBigIntegerField(default=0, help_text='Highest source pk scanned for new rows')),
                    ('last_duration_ms', models.PositiveIntegerField(default=0)),
                ],
                options={
                    'db_table': 'events_source_health',
                    'ordering': ['source'],
                },
            ),
            migrations.CreateModel(
                name='OperationalEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('security_alert', 'Security alerts (vendors and SIEM)'), ('rmm', 'RMM alerts'), ('rem0te', 'Rem0te alerts'), ('backup', 'Backup alerts'), ('monitor', 'Website monitors'), ('connect', 'Connected applications'), ('mdm', 'Device management (MDM)'), ('threat_intel', 'Threat intelligence alerts')], max_length=20)),
                    ('source_id', models.PositiveBigIntegerField(help_text='Primary key of the source row')),
                    ('connection_label', models.CharField(blank=True, default='', max_length=160)),
                    ('vendor_event_id', models.CharField(blank=True, default='', max_length=200)),
                    ('event_type', models.CharField(blank=True, default='', max_length=120)),
                    ('title', models.CharField(max_length=300)),
                    ('severity', models.CharField(choices=[('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'), ('info', 'Info')], default='medium', max_length=10)),
                    ('source_severity', models.CharField(blank=True, default='', max_length=20)),
                    ('confidence', models.PositiveSmallIntegerField(blank=True, help_text='0–100 when the source says', null=True)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved'), ('suppressed', 'Suppressed')], default='open', max_length=15)),
                    ('source_status', models.CharField(blank=True, default='', max_length=20)),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('rule_name', models.CharField(blank=True, default='', max_length=200)),
                    ('asset_hint', models.CharField(blank=True, default='', max_length=200)),
                    ('source_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('destination_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('account', models.CharField(blank=True, default='', max_length=200)),
                    ('mitre_techniques', models.JSONField(blank=True, default=list)),
                    ('iocs', models.JSONField(blank=True, default=list)),
                    ('dedup_key', models.CharField(max_length=300)),
                    ('correlation_group', models.CharField(blank=True, db_index=True, default='', max_length=120)),
                    ('raw', models.JSONField(blank=True, default=dict, help_text='Size-capped copy of the source payload (8 KB)')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('projected_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset')),
                    ('organization', models.ForeignKey(blank=True, help_text='The customer; empty = MSP-wide or not yet mapped', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='operational_events', to='core.organization')),
                    ('delivered_late', models.BooleanField(default=False, help_text='Arrived only after a monitoring coverage gap (backfill or the first read after recovery)')),
                    ('delivery_delay_seconds', models.PositiveBigIntegerField(blank=True, help_text='Ingestion time minus the event time', null=True)),
                    ('occurred_at', models.DateTimeField(blank=True, help_text="The source's own event time, when it gave a valid one", null=True)),
                ],
                options={
                    'db_table': 'events_operational_events',
                    'ordering': ['-last_seen_at'],
                    'indexes': [models.Index(fields=['organization', 'status', '-last_seen_at'], name='events_oper_organiz_cc0acc_idx'), models.Index(fields=['source', 'source_id'], name='events_oper_source_287657_idx'), models.Index(fields=['status', 'severity'], name='events_oper_status_d76cea_idx'), models.Index(fields=['-last_seen_at'], name='events_oper_last_se_6d6e43_idx')],
                    'constraints': [models.UniqueConstraint(fields=('source', 'dedup_key'), name='uniq_event_source_dedup')],
                },
            ),
            migrations.CreateModel(
                name='EventLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('origin', models.CharField(choices=[('source', 'From the source'), ('manual', 'Linked by a person')], default='source', max_length=10)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('incident', models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='event_links', to='security_alerts.securityincident')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='event_links', to='psa.ticket')),
                    ('event', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='links', to='events.operationalevent')),
                ],
                options={
                    'db_table': 'events_links',
                    'constraints': [models.UniqueConstraint(condition=models.Q(('ticket__isnull', False)), fields=('event', 'ticket'), name='uniq_event_ticket_link'), models.UniqueConstraint(condition=models.Q(('incident__isnull', False)), fields=('event', 'incident'), name='uniq_event_incident_link'), models.CheckConstraint(condition=models.Q(('ticket__isnull', False), ('incident__isnull', False), _connector='OR'), name='event_link_has_target')],
                },
            ),
            migrations.CreateModel(
                name='ProjectionQueueItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('security_alert', 'Security alerts (vendors and SIEM)'), ('rmm', 'RMM alerts'), ('rem0te', 'Rem0te alerts'), ('backup', 'Backup alerts'), ('monitor', 'Website monitors'), ('connect', 'Connected applications'), ('mdm', 'Device management (MDM)'), ('threat_intel', 'Threat intelligence alerts')], max_length=20)),
                    ('source_id', models.PositiveBigIntegerField()),
                    ('queued_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('attempts', models.PositiveSmallIntegerField(default=0)),
                    ('last_error', models.CharField(blank=True, default='', max_length=300)),
                    ('dead', models.BooleanField(default=False, help_text='Gave up after repeated failures (dead letter)')),
                ],
                options={
                    'db_table': 'events_projection_queue',
                    'indexes': [models.Index(fields=['dead', 'queued_at'], name='events_proj_dead_d66633_idx')],
                    'constraints': [models.UniqueConstraint(fields=('source', 'source_id'), name='uniq_projection_item')],
                },
            ),
            migrations.CreateModel(
                name='CustomerRetention',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('retention_days', models.PositiveIntegerField(help_text='Delete closed events after this many days (0 = keep)')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='event_retention', to='core.organization')),
                ],
                options={
                    'db_table': 'events_customer_retention',
                },
            ),
            migrations.CreateModel(
                name='CoverageWindow',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source_key', models.CharField(db_index=True, help_text='kind:content_type:object_id, as in the reliability feed', max_length=80)),
                    ('kind', models.CharField(max_length=20)),
                    ('source_name', models.CharField(blank=True, default='', max_length=200)),
                    ('state', models.CharField(choices=[('coverage_gap', 'Coverage Gap'), ('recovered_late', 'Recovered – Delivered Late'), ('partial_recovery', 'Partial Recovery'), ('unrecoverable_gap', 'Unrecoverable Gap')], default='coverage_gap', max_length=24)),
                    ('cause', models.CharField(blank=True, default='', help_text='Failure reason that opened it', max_length=30)),
                    ('coverage_lost_at', models.DateTimeField(help_text='Last verified coverage: events after this were not seen')),
                    ('first_failure_at', models.DateTimeField(help_text='Outage start: the first failed read')),
                    ('last_failure_at', models.DateTimeField(blank=True, null=True)),
                    ('failed_reads', models.PositiveIntegerField(default=0)),
                    ('recovered_at', models.DateTimeField(blank=True, help_text='First successful read after the outage', null=True)),
                    ('backfill_state', models.CharField(blank=True, choices=[('', 'Not started'), ('pending', 'Pending'), ('running', 'Running'), ('complete', 'Complete'), ('incomplete', 'Incomplete'), ('failed', 'Failed'), ('unsupported', 'Not supported'), ('disabled', 'Switched off')], default='', max_length=12)),
                    ('backfill_from', models.DateTimeField(blank=True, help_text='Start actually requested (lookback cap)', null=True)),
                    ('backfill_to', models.DateTimeField(blank=True, null=True)),
                    ('checkpoint_cursor', models.CharField(blank=True, default='', help_text='Durable resume point: the next page to request', max_length=500)),
                    ('checkpoint_at', models.DateTimeField(blank=True, help_text='Coverage established up to here (time-ordered sources only)', null=True)),
                    ('pages_fetched', models.PositiveIntegerField(default=0)),
                    ('records_fetched', models.PositiveIntegerField(default=0)),
                    ('backfill_attempts', models.PositiveSmallIntegerField(default=0)),
                    ('backfill_next_at', models.DateTimeField(blank=True, null=True)),
                    ('backfill_error', models.CharField(blank=True, default='', max_length=300)),
                    ('recovered_count', models.PositiveIntegerField(default=0, help_text='Events delivered late')),
                    ('duplicate_count', models.PositiveIntegerField(default=0, help_text='Already stored; not stored again')),
                    ('rejected_count', models.PositiveIntegerField(default=0)),
                    ('max_delay_seconds', models.PositiveBigIntegerField(blank=True, null=True)),
                    ('lookback_truncated', models.BooleanField(default=False)),
                    ('capability', models.JSONField(blank=True, default=dict, help_text='Declared history capability when resolved')),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('notified_prolonged_at', models.DateTimeField(blank=True, null=True)),
                    ('notified_unrecovered_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('health', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='coverage_windows', to='integrations.integrationsynchealth')),
                    ('organization', models.ForeignKey(blank=True, help_text='The customer; empty = MSP-wide source', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='coverage_windows', to='core.organization')),
                ],
                options={
                    'db_table': 'events_coverage_windows',
                    'ordering': ['-first_failure_at'],
                    'indexes': [models.Index(fields=['organization', '-first_failure_at'], name='events_cove_organiz_934cf5_idx'), models.Index(fields=['state', 'backfill_state'], name='events_cove_state_408d4b_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('state', 'coverage_gap')), fields=('source_key',), name='uniq_open_coverage_window')],
                },
            ),
            migrations.CreateModel(
                name='IngestRate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.CharField(max_length=80, unique=True)),
                    ('label', models.CharField(blank=True, default='', max_length=200)),
                    ('window_start', models.DateTimeField()),
                    ('window_count', models.PositiveIntegerField(default=0)),
                    ('accepted_total', models.PositiveBigIntegerField(default=0)),
                    ('throttled_total', models.PositiveBigIntegerField(default=0)),
                    ('last_throttled_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ],
                options={
                    'db_table': 'events_ingest_rate',
                    'ordering': ['-last_throttled_at', 'key'],
                },
            ),
        ]),
    ]
