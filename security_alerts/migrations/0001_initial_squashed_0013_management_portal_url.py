# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 13 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('security_alerts', '0001_initial'), ('security_alerts', '0002_alter_securityalert_connection_siemwebhookendpoint_and_more'), ('security_alerts', '0003_securityincident_securityincidentevent_and_more'), ('security_alerts', '0004_securityincidentslapolicy'), ('security_alerts', '0005_remediationplaybook_remediationplaybookstep'), ('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets'), ('security_alerts', '0007_securitydigestsubscription'), ('security_alerts', '0008_digest_all_clear_setting'), ('security_alerts', '0009_webhook_signature_required'), ('security_alerts', '0010_playbook_auto_run_off'), ('security_alerts', '0011_securityalert_delivery_timing'), ('security_alerts', '0012_webhook_signature_cutover'), ('security_alerts', '0013_management_portal_url')]

    initial = True

    dependencies = [
        ('assets', '0028_asset_image'),
        ('core', '0088_existing_installs_keep_reports_and_secure_notes'),
        ('psa', '0056_ticketcomment_voice_meta_tickettimeentry_end_lat_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='SecurityAlertRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('is_active', models.BooleanField(default=True)),
                    ('priority', models.PositiveIntegerField(default=100)),
                    ('match_provider', models.CharField(blank=True, max_length=40)),
                    ('match_category', models.CharField(blank=True, max_length=20)),
                    ('match_severity_min', models.CharField(blank=True, choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], max_length=20)),
                    ('action', models.CharField(choices=[('create_ticket', 'Create PSA Ticket')], default='create_ticket', max_length=40)),
                    ('ticket_queue_id', models.IntegerField(blank=True, null=True)),
                    ('ticket_priority_code', models.CharField(blank=True, help_text='P1 / P2 / P3 / P4 / P5 — overrides severity-derived default.', max_length=10)),
                    ('suppress_start_hour', models.IntegerField(blank=True, help_text="0-23 in MSP tenant's timezone. Blank = no suppression.", null=True)),
                    ('suppress_end_hour', models.IntegerField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('match_client_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='security_alert_rules', to='core.organization')),
                    ('ticket_assignee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'security_alert_rules',
                    'ordering': ['priority', 'pk'],
                },
            ),
            migrations.CreateModel(
                name='SecurityVendorConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('provider', models.CharField(choices=[('crowdstrike_falcon', 'CrowdStrike Falcon'), ('sentinelone', 'SentinelOne Singularity'), ('defender', 'Microsoft Defender for Endpoint'), ('sophos_central', 'Sophos Central'), ('huntress', 'Huntress'), ('threatlocker', 'ThreatLocker'), ('bitdefender', 'Bitdefender GravityZone'), ('webroot', 'Webroot'), ('malwarebytes', 'Malwarebytes'), ('eset', 'ESET'), ('fortinet', 'Fortinet FortiGate'), ('palo_alto', 'Palo Alto'), ('sonicwall', 'SonicWall'), ('meraki_mx', 'Cisco Meraki MX'), ('sophos_xg', 'Sophos XG'), ('pfsense', 'pfSense')], max_length=40)),
                    ('category', models.CharField(choices=[('edr', 'Endpoint Detection & Response'), ('av', 'Antivirus'), ('firewall', 'Firewall')], max_length=20)),
                    ('credentials_encrypted', vault.secret_fields.EncryptedTextField(blank=True, help_text='Encrypted blob of provider-specific creds (API key / token / username+password / etc).')),
                    ('base_url', models.URLField(blank=True, help_text='Provider tenant URL (e.g. https://api.crowdstrike.com).')),
                    ('webhook_secret', vault.secret_fields.EncryptedTextField(blank=True, help_text='HMAC shared secret for verifying inbound webhook payloads (encrypted).')),
                    ('poll_interval_minutes', models.PositiveIntegerField(default=5)),
                    ('is_active', models.BooleanField(default=True)),
                    ('sync_enabled', models.BooleanField(default=True)),
                    ('last_sync_at', models.DateTimeField(blank=True, null=True)),
                    ('last_sync_status', models.CharField(blank=True, help_text='ok / error / running.', max_length=40)),
                    ('last_error', models.TextField(blank=True)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(blank=True, help_text='Optionally pin the connection to a specific client. Leave blank for an MSP-wide connection.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_vendor_connections_for_client', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the connection.', on_delete=django.db.models.deletion.CASCADE, related_name='security_vendor_connections', to='core.organization')),
                    ('webhook_token_hash', models.CharField(blank=True, db_index=True, help_text='HMAC-SHA256 of the inbound webhook URL token.', max_length=64)),
                    ('require_signature', models.BooleanField(default=False, help_text='Refuse webhook posts without a valid X-Cst0r-Signature. When off, the URL token alone is accepted (a signature, if sent, is still checked).')),
                ],
                options={
                    'db_table': 'security_vendor_connections',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='security_ve_organiz_9dfb42_idx'), models.Index(fields=['provider'], name='security_ve_provide_524638_idx'), models.Index(fields=['client_org'], name='security_ve_client__58a5a0_idx')],
                },
            ),
            migrations.CreateModel(
                name='SecurityAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('external_id', models.CharField(help_text='Vendor-side unique ID — used for dedupe.', max_length=200)),
                    ('severity', models.CharField(choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=20)),
                    ('title', models.CharField(max_length=300)),
                    ('description', models.TextField(blank=True)),
                    ('asset_hint', models.CharField(blank=True, help_text='Free-form hostname / IP / device name from the alert.', max_length=200)),
                    ('raw_payload', models.JSONField(blank=True, default=dict)),
                    ('status', models.CharField(choices=[('new', 'New'), ('acknowledged', 'Acknowledged'), ('dismissed', 'Dismissed'), ('resolved', 'Resolved')], default='new', max_length=20)),
                    ('seen_at', models.DateTimeField(auto_now_add=True)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('auto_ticket', models.ForeignKey(blank=True, help_text='If a rule auto-created a ticket from this alert, link to it.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_alerts', to='psa.ticket')),
                    ('client_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_alerts_for_client', to='core.organization')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='security_alerts', to='core.organization')),
                    ('connection', models.ForeignKey(blank=True, help_text='Source vendor connection (poller / vendor webhook). Null when the alert was ingested via a SIEM endpoint.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='security_alerts.securityvendorconnection')),
                    ('siem_endpoint', models.ForeignKey(blank=True, help_text='Phase 23 v3.17.337: source SIEM webhook endpoint when the alert came in via /security/siem/webhook/.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='alerts', to='security_alerts.siemwebhookendpoint')),
                    ('coverage_window_id', models.PositiveBigIntegerField(blank=True, help_text='events.CoverageWindow it was recovered from', null=True)),
                    ('delivered_late', models.BooleanField(default=False, help_text='Stored only after a monitoring coverage gap')),
                    ('delivery_delay_seconds', models.PositiveBigIntegerField(blank=True, help_text='seen_at minus occurred_at', null=True)),
                    ('occurred_at', models.DateTimeField(blank=True, help_text="The vendor's own event time, when it gave a valid one", null=True)),
                ],
                options={
                    'db_table': 'security_alerts',
                    'ordering': ['-seen_at'],
                    'indexes': [models.Index(fields=['organization', 'status', '-seen_at'], name='security_al_organiz_9da071_idx'), models.Index(fields=['client_org', 'severity'], name='security_al_client__79e1b6_idx'), models.Index(fields=['severity', 'status'], name='security_al_severit_1c570c_idx'), models.Index(fields=['siem_endpoint', '-seen_at'], name='security_al_siem_en_0bd474_idx')],
                    'unique_together': {('connection', 'external_id'), ('siem_endpoint', 'external_id')},
                },
            ),
            migrations.CreateModel(
                name='SIEMWebhookEndpoint',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('expected_format', models.CharField(choices=[('cef', 'CEF (Common Event Format)'), ('json', 'Generic JSON'), ('syslog', 'Syslog (RFC 5424)')], default='cef', max_length=20)),
                    ('token', models.CharField(help_text='Per-endpoint token used in the URL path. Auto-generated.', max_length=64, unique=True)),
                    ('hmac_secret', models.CharField(blank=True, help_text='If set, inbound POSTs MUST send an X-Cst0r-Signature header containing hex-encoded HMAC-SHA256(secret, body).', max_length=64)),
                    ('require_hmac', models.BooleanField(default=False, help_text='When True, requests without a valid signature are rejected with HTTP 403. When False, signature is verified IF sent but optional.')),
                    ('default_severity', models.CharField(choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', help_text='Severity used when the inbound payload omits one.', max_length=20)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_seen_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('received_count', models.PositiveIntegerField(default=0)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(blank=True, help_text='Optionally pin the endpoint to a specific client.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='siem_webhook_endpoints_for_client', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the endpoint.', on_delete=django.db.models.deletion.CASCADE, related_name='siem_webhook_endpoints', to='core.organization')),
                ],
                options={
                    'db_table': 'siem_webhook_endpoints',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='siem_webhoo_organiz_1e0669_idx'), models.Index(fields=['token'], name='siem_webhoo_token_d32869_idx')],
                },
            ),
            migrations.CreateModel(
                name='SecurityIncident',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=300)),
                    ('description', models.TextField(blank=True)),
                    ('severity', models.CharField(choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=20)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('investigating', 'Investigating'), ('contained', 'Contained'), ('resolved', 'Resolved'), ('closed', 'Closed')], default='open', max_length=20)),
                    ('asset_hint', models.CharField(blank=True, help_text='Hostname / IP / device anchoring the incident — used for auto-correlation of subsequent alerts.', max_length=200)),
                    ('opened_at', models.DateTimeField(auto_now_add=True)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('contained_at', models.DateTimeField(blank=True, null=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('closed_at', models.DateTimeField(blank=True, null=True)),
                    ('alerts', models.ManyToManyField(blank=True, help_text='Alerts grouped into this incident.', related_name='incidents', to='security_alerts.securityalert')),
                    ('assigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('client_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_incidents_for_client', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the incident.', on_delete=django.db.models.deletion.CASCADE, related_name='security_incidents', to='core.organization')),
                ],
                options={
                    'db_table': 'security_incidents',
                    'ordering': ['-opened_at'],
                    'indexes': [models.Index(fields=['organization', 'status', '-opened_at'], name='security_in_organiz_add274_idx'), models.Index(fields=['client_org', 'severity'], name='security_in_client__eec1ac_idx'), models.Index(fields=['asset_hint'], name='security_in_asset_h_addfb6_idx')],
                },
            ),
            migrations.CreateModel(
                name='SecurityIncidentEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('opened', 'Opened'), ('alert_added', 'Alert added'), ('note', 'Analyst note'), ('status_change', 'Status change'), ('assigned', 'Assigned'), ('acknowledged', 'Acknowledged'), ('contained', 'Contained'), ('resolved', 'Resolved'), ('closed', 'Closed'), ('playbook_action', 'Playbook action'), ('playbook_suggested', 'Playbook suggested'), ('sla_breach', 'SLA breach'), ('delivered_late', 'Delivered late')], max_length=30)),
                    ('message', models.TextField(blank=True)),
                    ('occurred_at', models.DateTimeField(auto_now_add=True)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('alert', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='security_alerts.securityalert')),
                    ('incident', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='events', to='security_alerts.securityincident')),
                ],
                options={
                    'db_table': 'security_incident_events',
                    'ordering': ['occurred_at', 'pk'],
                    'indexes': [models.Index(fields=['incident', 'occurred_at'], name='security_in_inciden_b4944d_idx')],
                },
            ),
            migrations.CreateModel(
                name='SecurityIncidentSLAPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('severity', models.CharField(choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], help_text='Severity bucket the policy applies to.', max_length=20)),
                    ('acknowledge_minutes', models.PositiveIntegerField(default=15, help_text='Time-to-acknowledge SLA (minutes from open).')),
                    ('contain_minutes', models.PositiveIntegerField(default=60, help_text='Time-to-contain SLA (minutes from open).')),
                    ('resolve_minutes', models.PositiveIntegerField(default=240, help_text='Time-to-resolve SLA (minutes from open).')),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(blank=True, help_text='Optionally pin the policy to one client; blank = MSP-wide for the given severity.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the policy.', on_delete=django.db.models.deletion.CASCADE, related_name='security_incident_sla_policies', to='core.organization')),
                ],
                options={
                    'db_table': 'security_incident_sla_policies',
                    'ordering': ['organization', 'severity'],
                    'unique_together': {('organization', 'client_org', 'severity')},
                },
            ),
            migrations.CreateModel(
                name='RemediationPlaybook',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('description', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('priority', models.PositiveIntegerField(default=100, help_text='Lower fires first. Only the first matching playbook runs per incident.')),
                    ('match_severity_min', models.CharField(blank=True, choices=[('info', 'Informational'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], help_text='Match incident.severity >= this. Empty = match-all.', max_length=20)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('match_client_org', models.ForeignKey(blank=True, help_text='If set, only fires for incidents on this client.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='remediation_playbooks', to='core.organization')),
                    ('auto_run', models.BooleanField(default=False, help_text='Run this playbook automatically when a matching incident opens. Off = the playbook is suggested on the incident and a technician approves the run.')),
                ],
                options={
                    'db_table': 'remediation_playbooks',
                    'ordering': ['priority', 'pk'],
                },
            ),
            migrations.CreateModel(
                name='RemediationPlaybookStep',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('order', models.PositiveIntegerField(default=10)),
                    ('action', models.CharField(choices=[('create_ticket', 'Create PSA ticket'), ('send_email', 'Send email'), ('quarantine_asset_flag', 'Flag asset for quarantine'), ('run_workflow_rule', 'Run PSA workflow rule')], max_length=40)),
                    ('config', models.JSONField(blank=True, default=dict, help_text='Action-specific config: e.g. {"to": "ops@example.com"} for send_email; {"queue_slug": "soc"} for create_ticket.')),
                    ('playbook', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='steps', to='security_alerts.remediationplaybook')),
                ],
                options={
                    'db_table': 'remediation_playbook_steps',
                    'ordering': ['order', 'pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='securityalert',
            unique_together={('connection', 'external_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='securityalert',
            unique_together={('connection', 'external_id'), ('siem_endpoint', 'external_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets').Migration.operations[4],  # RunPython
        _historical('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets').Migration.operations[5],  # RunPython
        _historical('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets').Migration.operations[6],  # RunPython
        migrations.RemoveIndex(
            model_name='siemwebhookendpoint',
            name='siem_webhoo_token_d32869_idx',
        ),
        migrations.RenameField(
            model_name='siemwebhookendpoint',
            old_name='token',
            new_name='token_hash',
        ),
        migrations.AlterField(
            model_name='siemwebhookendpoint',
            name='token_hash',
            field=models.CharField(help_text='HMAC-SHA256 of the per-endpoint URL token. Auto-generated.', max_length=64, unique=True),
        ),
        migrations.AddIndex(
            model_name='siemwebhookendpoint',
            index=models.Index(fields=['token_hash'], name='siem_webhoo_token_h_5c67cb_idx'),
        ),
        migrations.AlterField(
            model_name='siemwebhookendpoint',
            name='hmac_secret',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='If set, inbound POSTs MUST send an X-Cst0r-Signature header containing hex-encoded HMAC-SHA256(secret, body). Encrypted at rest.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets').Migration.operations[12],  # RunPython
        _historical('security_alerts', '0006_hash_webhook_tokens_encrypt_secrets').Migration.operations[13],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='SecurityDigestSubscription',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('is_subscribed', models.BooleanField(default=False)),
                    ('subscribed_at', models.DateTimeField(blank=True, null=True)),
                    ('unsubscribed_at', models.DateTimeField(blank=True, null=True)),
                    ('changed_via', models.CharField(blank=True, choices=[('staff', 'Staff'), ('portal', 'Customer portal preferences'), ('unsubscribe_link', 'Unsubscribe link')], max_length=20)),
                    ('last_sent_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('changed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_digest_subscriptions', to='assets.contact')),
                    ('organization', models.ForeignKey(help_text='The customer whose alerts this contact receives.', on_delete=django.db.models.deletion.CASCADE, related_name='security_digest_subscriptions', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, help_text='Portal user this address belongs to, when there is one.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='security_digest_subscriptions', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'security_digest_subscriptions',
                    'ordering': ['organization', 'email'],
                    'constraints': [models.UniqueConstraint(fields=('organization', 'email'), name='uniq_security_digest_org_email')],
                },
            ),
            migrations.CreateModel(
                name='SecurityDigestCustomerSetting',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('send_all_clear', models.BooleanField(default=False, help_text='Send opted-in contacts a short weekly "no unresolved alerts" e-mail when there is nothing to report.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='security_digest_setting', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'security_digest_customer_settings',
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='securityvendorconnection',
            name='require_signature',
            field=models.BooleanField(default=True, help_text='Refuse webhook posts without a valid X-Cst0r-Signature. When off, the URL token alone is accepted (a signature, if sent, is still checked).'),
        ),
        migrations.AlterField(
            model_name='siemwebhookendpoint',
            name='require_hmac',
            field=models.BooleanField(default=True, help_text='When True, requests without a valid signature are rejected with HTTP 403. When False, signature is verified IF sent but optional.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='securityvendorconnection',
            name='signature_required_from',
            field=models.DateField(blank=True, help_text='Refuse unsigned webhook posts from this date on (install time zone). Empty: follows the switch above only.', null=True),
        ),
        migrations.AddField(
            model_name='securityvendorconnection',
            name='unsigned_refused_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='securityvendorconnection',
            name='unsigned_refused_count',
            field=models.PositiveIntegerField(default=0, help_text='Unsigned webhook posts refused because a signature is required.'),
        ),
        migrations.AddField(
            model_name='siemwebhookendpoint',
            name='signature_required_from',
            field=models.DateField(blank=True, help_text='Refuse unsigned webhook posts from this date on (install time zone). Empty: follows the switch above only.', null=True),
        ),
        migrations.AddField(
            model_name='siemwebhookendpoint',
            name='unsigned_refused_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='siemwebhookendpoint',
            name='unsigned_refused_count',
            field=models.PositiveIntegerField(default=0, help_text='Unsigned webhook posts refused because a signature is required.'),
        ),
        migrations.AddField(
            model_name='securityvendorconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
    ]
