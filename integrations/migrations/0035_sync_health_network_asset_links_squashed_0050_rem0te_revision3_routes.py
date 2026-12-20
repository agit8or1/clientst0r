# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 16 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import uuid
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('integrations', '0035_sync_health_network_asset_links'), ('integrations', '0036_rem0teidentity_rem0tereplayguard'), ('integrations', '0037_rem0te_hmac_needs_repair'), ('integrations', '0038_rem0te_rev2_health_and_key_overlap'), ('integrations', '0039_device_snapshots_manual_refresh'), ('integrations', '0040_platform_owned_connections'), ('integrations', '0041_m365_documents'), ('integrations', '0042_m365_edit_sessions'), ('integrations', '0043_invoice_push_safety'), ('integrations', '0044_source_health_contract'), ('integrations', '0045_brand_name'), ('integrations', '0046_accounting_sync_queue'), ('integrations', '0047_warranty_single_store'), ('integrations', '0048_sync_health_last_failure'), ('integrations', '0049_accounting_history_kept'), ('integrations', '0050_rem0te_revision3_routes')]

    dependencies = [
        ('core', '0131_missing_doc_tickets'),
        ('integrations', '0034_ticket_rmm_pairing_keys'),
        ('office', '0003_managed_local'),
        ('psa', '0109_missing_doc_tickets'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='unificonnection',
            name='site_org_map',
            field=models.JSONField(blank=True, default=dict, help_text='Maps controller site id (or, for older mappings, site name) to a customer organization ID'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='IntegrationSyncHealth',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('object_id', models.PositiveIntegerField()),
                    ('kind', models.CharField(blank=True, help_text='unifi, omada, psa, rmm, m365, ...', max_length=40)),
                    ('status', models.CharField(choices=[('never', 'Never synced'), ('success', 'Success'), ('partial', 'Partial'), ('error', 'Error')], default='never', max_length=20)),
                    ('last_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                    ('created_count', models.PositiveIntegerField(default=0)),
                    ('updated_count', models.PositiveIntegerField(default=0)),
                    ('skipped_count', models.PositiveIntegerField(default=0)),
                    ('failed_count', models.PositiveIntegerField(default=0)),
                    ('error', models.TextField(blank=True, help_text='Redacted error from the last attempt')),
                    ('issues', models.JSONField(blank=True, default=list, help_text='Affected customers/sites: [{message, customer, site, action, kind}]')),
                    ('corrective_action', models.TextField(blank=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='integration_sync_health', to='core.organization')),
                    ('alert_status', models.CharField(choices=[('no_alerts', 'no_alerts'), ('active_alerts', 'active_alerts'), ('unknown', 'unknown')], default='unknown', max_length=15)),
                    ('alerted_state', models.CharField(blank=True, default='', help_text='Failure state technicians were told about (deduplication)', max_length=24)),
                    ('collection_outcome', models.CharField(choices=[('success', 'success'), ('partial', 'partial'), ('failed', 'failed'), ('not_attempted', 'not_attempted')], default='not_attempted', max_length=15)),
                    ('committed_count', models.PositiveIntegerField(default=0)),
                    ('completeness', models.CharField(default='unverified', max_length=12)),
                    ('consecutive_failures', models.PositiveIntegerField(default=0)),
                    ('critical', models.BooleanField(default=True, help_text='Notify technicians when this source fails')),
                    ('display_state', models.CharField(blank=True, default='', help_text='Last derived display state, for transition tracking', max_length=24)),
                    ('duration_ms', models.PositiveIntegerField(default=0)),
                    ('failure_reason', models.CharField(blank=True, default='', max_length=30)),
                    ('health', models.CharField(choices=[('healthy', 'healthy'), ('degraded', 'degraded'), ('failed', 'failed'), ('unknown', 'unknown')], default='unknown', max_length=10)),
                    ('last_collection_id', models.CharField(blank=True, default='', help_text='Idempotency key of the last recorded attempt', max_length=80)),
                    ('newest_event_at', models.DateTimeField(blank=True, null=True)),
                    ('newest_event_basis', models.CharField(blank=True, default='unknown', max_length=24)),
                    ('next_attempt_at', models.DateTimeField(blank=True, help_text='Retry backoff: not before this time', null=True)),
                    ('processed_count', models.PositiveIntegerField(default=0)),
                    ('rejected_count', models.PositiveIntegerField(default=0)),
                    ('retrieved_count', models.PositiveIntegerField(default=0)),
                    ('stale_after_minutes', models.PositiveIntegerField(blank=True, help_text='Freshness threshold; empty = the source default', null=True)),
                    ('state_changed_at', models.DateTimeField(blank=True, null=True)),
                    ('verification', models.CharField(blank=True, default='', help_text='How an empty window was verified (probe_passed, connection_test, ...)', max_length=20)),
                    ('window_end', models.DateTimeField(blank=True, null=True)),
                    ('window_end_complete', models.DateTimeField(blank=True, help_text='End of the last completely collected window (the cursor)', null=True)),
                    ('window_start', models.DateTimeField(blank=True, null=True)),
                    ('last_failure_at', models.DateTimeField(blank=True, null=True)),
                    ('last_failure_error', models.TextField(blank=True, default='', help_text='Redacted error of the last failure')),
                ],
                options={
                    'db_table': 'integration_sync_health',
                    'unique_together': {('content_type', 'object_id')},
                },
            ),
            migrations.CreateModel(
                name='NetworkAssetLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(max_length=20)),
                    ('connection_id', models.PositiveIntegerField()),
                    ('device_key', models.CharField(max_length=300)),
                    ('site_id', models.CharField(blank=True, max_length=255)),
                    ('site_name', models.CharField(blank=True, max_length=255)),
                    ('first_seen_at', models.DateTimeField(auto_now_add=True)),
                    ('last_seen_at', models.DateTimeField(auto_now=True)),
                    ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_links', to='assets.asset')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='network_asset_links', to='core.organization')),
                ],
                options={
                    'db_table': 'network_asset_links',
                    'indexes': [models.Index(fields=['source', 'connection_id'], name='network_ass_source_e8d4f0_idx')],
                    'unique_together': {('source', 'connection_id', 'device_key')},
                },
            ),
            migrations.CreateModel(
                name='Rem0teIdentity',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('peer_id', models.CharField(default='clientst0r', help_text="Clientst0r's peer id in Rem0te's peers file (peers[].id).", max_length=64)),
                    ('audience', models.CharField(blank=True, default='', help_text="Clientst0r's audience (peers[].peerAudience): what Rem0te signs its requests to Clientst0r for.", max_length=256)),
                    ('public_base_url', models.URLField(blank=True, default='', help_text='Where Rem0te reaches Clientst0r (https; http only for loopback).', max_length=500)),
                    ('request_kid', models.CharField(blank=True, default='', max_length=64)),
                    ('request_private_key', vault.secret_fields.EncryptedTextField(blank=True, default='')),
                    ('delegation_kid', models.CharField(blank=True, default='', max_length=64)),
                    ('delegation_private_key', vault.secret_fields.EncryptedTextField(blank=True, default='')),
                    ('rotated_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('next_delegation_kid', models.CharField(blank=True, default='', max_length=64)),
                    ('next_delegation_private_key', vault.secret_fields.EncryptedTextField(blank=True, default='')),
                    ('next_request_kid', models.CharField(blank=True, default='', max_length=64)),
                    ('next_request_private_key', vault.secret_fields.EncryptedTextField(blank=True, default='')),
                    ('next_staged_at', models.DateTimeField(blank=True, null=True)),
                    ('revision3_routes', models.BooleanField(default=False, help_text='Use Rem0te revision-3 routes from the ticket panel (after the cross-peer test).')),
                ],
                options={
                    'db_table': 'integrations_rem0te_identity',
                },
            ),
            migrations.CreateModel(
                name='Rem0teReplayGuard',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.CharField(max_length=200, unique=True)),
                    ('expires_at', models.DateTimeField(db_index=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                ],
                options={
                    'db_table': 'integrations_rem0te_replay_guard',
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0037_rem0te_hmac_needs_repair').Migration.operations[0],  # RunPython
        migrations.AlterUniqueTogether(
            name='integrationsynchealth',
            unique_together={('content_type', 'object_id', 'kind')},
        ),
        migrations.AddField(
            model_name='rmmconnection',
            name='sync_services',
            field=models.BooleanField(default=False, help_text="Keep each device's Windows service list where the RMM's device record carries it (Tactical RMM). Kept for 14 days, latest only."),
        ),
        migrations.AddField(
            model_name='rmmdevice',
            name='manual_refresh_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='RMMDeviceSnapshot',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('kind', models.CharField(choices=[('services', 'Services')], max_length=20)),
                    ('items', models.JSONField(blank=True, default=list)),
                    ('item_count', models.PositiveIntegerField(default=0)),
                    ('truncated', models.BooleanField(default=False)),
                    ('collected_at', models.DateTimeField()),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='snapshots', to='integrations.rmmconnection')),
                    ('device', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='snapshots', to='integrations.rmmdevice')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_snapshots', to='core.organization')),
                ],
                options={
                    'db_table': 'rmm_device_snapshots',
                    'indexes': [models.Index(fields=['collected_at'], name='rmm_device__collect_5b3e98_idx')],
                    'unique_together': {('device', 'kind')},
                },
            ),
            migrations.CreateModel(
                name='M365AllowedLocation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('my_onedrive', "Each user's own OneDrive"), ('site', 'SharePoint site (all its libraries)'), ('drive', 'Document library / drive'), ('folder', 'Folder')], max_length=12)),
                    ('site_id', models.CharField(blank=True, max_length=300)),
                    ('drive_id', models.CharField(blank=True, max_length=300)),
                    ('item_id', models.CharField(blank=True, max_length=300)),
                    ('display_name', models.CharField(max_length=500)),
                    ('web_url', models.URLField(blank=True, max_length=2000)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='docs_locations', to='integrations.m365connection')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='m365_docs_locations', to='core.organization')),
                ],
                options={
                    'db_table': 'm365_docs_locations',
                    'ordering': ['display_name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'kind', 'site_id', 'drive_id', 'item_id'), name='m365_docs_location_unique')],
                },
            ),
            migrations.CreateModel(
                name='LinkedCloudDocument',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('drive_id', models.CharField(max_length=300)),
                    ('item_id', models.CharField(max_length=300)),
                    ('name', models.CharField(max_length=500)),
                    ('web_url', models.URLField(blank=True, max_length=2000)),
                    ('etag', models.CharField(blank=True, max_length=300)),
                    ('size', models.BigIntegerField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('last_seen_at', models.DateTimeField(blank=True, null=True)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='linked_cloud_documents', to='assets.asset')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='linked_documents', to='integrations.m365connection')),
                    ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='linked_cloud_documents', to='docs.document')),
                    ('linked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='linked_cloud_documents', to='core.organization')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='linked_cloud_documents', to='psa.ticket')),
                    ('location', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='linked_documents', to='integrations.m365allowedlocation')),
                ],
                options={
                    'db_table': 'linked_cloud_documents',
                    'ordering': ['name'],
                    'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('document__isnull', True), ('ticket__isnull', True)), models.Q(('asset__isnull', True), ('document__isnull', True)), models.Q(('asset__isnull', True), ('ticket__isnull', True)), _connector='OR'), name='linked_cloud_document_one_parent')],
                },
            ),
            migrations.CreateModel(
                name='M365DocsGrant',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('refresh_token', vault.secret_fields.EncryptedTextField(blank=True)),
                    ('access_token', vault.secret_fields.EncryptedTextField(blank=True)),
                    ('access_expires_at', models.DateTimeField(blank=True, null=True)),
                    ('scopes', models.TextField(blank=True, help_text='Space-separated scopes Microsoft granted')),
                    ('ms_user_id', models.CharField(blank=True, max_length=64)),
                    ('ms_display_name', models.CharField(blank=True, max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('refreshed_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='docs_grants', to='integrations.m365connection')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='m365_docs_grants', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'm365_docs_grants',
                    'constraints': [models.UniqueConstraint(fields=('connection', 'user'), name='m365_docs_grant_unique')],
                },
            ),
            migrations.CreateModel(
                name='M365EditSession',
                fields=[
                    ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                    ('target_key', models.CharField(db_index=True, help_text='"<kind>:<pk>" of the clientst0r file.', max_length=60)),
                    ('target_label', models.CharField(blank=True, max_length=255)),
                    ('base_revision_number', models.PositiveIntegerField(default=0)),
                    ('base_sha256', models.CharField(blank=True, max_length=64)),
                    ('drive_id', models.CharField(blank=True, max_length=300)),
                    ('folder_id', models.CharField(blank=True, max_length=300)),
                    ('item_id', models.CharField(blank=True, max_length=300)),
                    ('item_name', models.CharField(blank=True, max_length=500)),
                    ('web_url', models.URLField(blank=True, max_length=2000)),
                    ('uploaded_etag', models.CharField(blank=True, max_length=300)),
                    ('synced_ctag', models.CharField(blank=True, max_length=300)),
                    ('synced_sha256', models.CharField(blank=True, max_length=64)),
                    ('remote_ctag', models.CharField(blank=True, max_length=300)),
                    ('remote_changed', models.BooleanField(blank=True, null=True)),
                    ('remote_checked_at', models.DateTimeField(blank=True, null=True)),
                    ('last_saved_sha256', models.CharField(blank=True, max_length=64)),
                    ('last_saved_at', models.DateTimeField(blank=True, null=True)),
                    ('save_count', models.PositiveIntegerField(default=0)),
                    ('saving_since', models.DateTimeField(blank=True, null=True)),
                    ('state', models.CharField(choices=[('starting', 'Starting'), ('open', 'Open'), ('closed', 'Finished'), ('discarded', 'Discarded'), ('revoked', 'Revoked'), ('ended', 'Ended by cleanup'), ('failed', 'Failed to start')], db_index=True, default='starting', max_length=12)),
                    ('working_copy', models.CharField(choices=[('none', 'Not uploaded'), ('present', 'In Microsoft 365'), ('kept', 'Kept in Microsoft 365 by policy'), ('deleted', 'Deleted'), ('delete_pending', 'Deletion pending'), ('delete_failed', 'Could not be deleted')], default='none', max_length=16)),
                    ('opened_at', models.DateTimeField(auto_now_add=True)),
                    ('last_activity_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('reminded_at', models.DateTimeField(blank=True, null=True)),
                    ('closed_at', models.DateTimeField(blank=True, null=True)),
                    ('end_reason', models.CharField(blank=True, max_length=255)),
                    ('attachment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='m365_edit_sessions', to='files.attachment')),
                    ('base_revision', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='office.filerevision')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='edit_sessions', to='integrations.m365connection')),
                    ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='m365_edit_sessions', to='docs.document')),
                    ('last_conflict', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='office.quarantinedsave')),
                    ('last_saved_revision', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='office.filerevision')),
                    ('location', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='edit_sessions', to='integrations.m365allowedlocation')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='m365_edit_sessions', to='core.organization')),
                    ('ticket_attachment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='m365_edit_sessions', to='psa.ticketattachment')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='m365_edit_sessions', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'm365_edit_sessions',
                    'ordering': ['-opened_at'],
                    'indexes': [models.Index(fields=['target_key', 'state'], name='m365_edit_target_state')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('state__in', ('starting', 'open'))), fields=('user', 'target_key'), name='m365_edit_one_live_session_per_user_file')],
                },
            ),
            migrations.CreateModel(
                name='AccountingItemMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('gl_account_code', models.CharField(help_text='Local GL account code on invoice lines.', max_length=40)),
                    ('provider_item_id', models.CharField(help_text='Item id in the accounting system.', max_length=120)),
                    ('display_name', models.CharField(blank=True, max_length=255)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='item_mappings', to='integrations.accountingconnection')),
                ],
                options={
                    'db_table': 'accounting_item_mappings',
                    'ordering': ['gl_account_code'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'gl_account_code'), name='uniq_accounting_item_mapping')],
                },
            ),
            migrations.CreateModel(
                name='InvoicePushAttempt',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('idempotency_key', models.CharField(db_index=True, help_text='Stable per invoice + connection; written into the provider invoice (QBO PrivateNote / Xero Reference) so it can be found again.', max_length=64)),
                    ('request_id', models.CharField(help_text='Per logical push; sent as QBO requestid / Xero Idempotency-Key. Reused when retrying an unknown attempt.', max_length=64, unique=True)),
                    ('state', models.CharField(choices=[('pending', 'Pending'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('unknown', 'Unknown — reconcile before retrying')], db_index=True, default='pending', max_length=20)),
                    ('open_slot', models.CharField(blank=True, editable=False, max_length=32, null=True, unique=True)),
                    ('forced', models.BooleanField(default=False)),
                    ('tries', models.PositiveIntegerField(default=1)),
                    ('resolution', models.CharField(blank=True, help_text='created | adopted | confirmed_absent | ...', max_length=40)),
                    ('external_id', models.CharField(blank=True, max_length=120)),
                    ('error', models.TextField(blank=True)),
                    ('requested_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='push_attempts', to='integrations.accountingconnection')),
                    ('invoice', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='push_attempts', to='psa.invoice')),
                    ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('connection_name', models.CharField(blank=True, default='', help_text="The accounting connection's name, kept after it is deleted.", max_length=200)),
                    ('provider_type', models.CharField(blank=True, default='', max_length=50)),
                ],
                options={
                    'db_table': 'accounting_invoice_push_attempts',
                    'ordering': ['-requested_at'],
                    'indexes': [models.Index(fields=['invoice', 'connection', 'state'], name='accounting__invoice_2543af_idx')],
                },
            ),
            migrations.CreateModel(
                name='AccountingWebhookEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_type', models.CharField(max_length=50)),
                    ('received_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('entity_count', models.PositiveIntegerField(default=0)),
                    ('jobs_created', models.PositiveIntegerField(default=0)),
                    ('ignored', models.PositiveIntegerField(default=0, help_text='Entities for another company / tenant or of a type not synced.')),
                    ('summary', models.CharField(blank=True, max_length=500)),
                    ('body_sha256', models.CharField(blank=True, max_length=64)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='webhook_events', to='integrations.accountingconnection')),
                ],
                options={
                    'db_table': 'accounting_webhook_events',
                    'ordering': ['-received_at'],
                },
            ),
            migrations.CreateModel(
                name='AccountingSyncJob',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('push_invoice', 'Push invoice'), ('update_invoice', 'Update invoice'), ('void_invoice', 'Void invoice'), ('push_credit_memo', 'Push credit memo'), ('post_payment', 'Post payment'), ('post_refund', 'Post refund'), ('webhook_refresh', 'Refresh from webhook')], db_index=True, max_length=30)),
                    ('event_key', models.CharField(help_text='Stable billing-event id; enqueuing the same event twice is a no-op.', max_length=160, unique=True)),
                    ('request_id', models.CharField(help_text='Sent as QBO requestid / Xero Idempotency-Key; kept across retries.', max_length=64, unique=True)),
                    ('source_type', models.CharField(blank=True, max_length=40)),
                    ('source_id', models.CharField(blank=True, max_length=40)),
                    ('payload', models.JSONField(blank=True, default=dict)),
                    ('state', models.CharField(choices=[('queued', 'Queued'), ('running', 'Running'), ('retry', 'Waiting to retry'), ('succeeded', 'Succeeded'), ('dead', 'Needs review'), ('cancelled', 'Cancelled'), ('resolved', 'Resolved by hand')], db_index=True, default='queued', max_length=20)),
                    ('attempts', models.PositiveIntegerField(default=0)),
                    ('max_attempts', models.PositiveIntegerField(default=6)),
                    ('next_attempt_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('locked_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('last_http_status', models.PositiveIntegerField(blank=True, null=True)),
                    ('external_id', models.CharField(blank=True, max_length=120)),
                    ('duplicate_hits', models.PositiveIntegerField(default=0, help_text='Times the same billing event was enqueued again and refused.')),
                    ('resolution_note', models.CharField(blank=True, max_length=500)),
                    ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sync_jobs', to='integrations.accountingconnection')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('invoice', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='accounting_sync_jobs', to='psa.invoice')),
                    ('organization', models.ForeignKey(blank=True, help_text='Owner of the connection; empty for a platform-owned one.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='accounting_sync_jobs', to='core.organization')),
                    ('payment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='accounting_sync_jobs', to='psa.payment')),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'accounting_sync_jobs',
                    'ordering': ['-created_at', '-pk'],
                    'indexes': [models.Index(fields=['state', 'next_attempt_at'], name='accounting__state_6ab49c_idx'), models.Index(fields=['connection', 'state'], name='accounting__connect_7e58ce_idx')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='grandstreamconnection',
            name='site_org_map',
            field=models.JSONField(blank=True, default=dict, help_text='Maps controller site id (or name) to a customer organization ID (platform-owned connections)'),
        ),
        migrations.AddField(
            model_name='omadaconnection',
            name='site_org_map',
            field=models.JSONField(blank=True, default=dict, help_text='Maps controller site id (or name) to a customer organization ID (platform-owned connections)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='accountingauditlog',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='accounting_audit_logs', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='accountingconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='accounting_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='accountingcustomerlink',
            name='organization',
            field=models.ForeignKey(blank=True, help_text='The customer that owns the connection; empty for a platform-owned one.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='accounting_customer_links', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='distributorconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='distributor_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='externalobjectmap',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='external_object_maps', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='grandstreamconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='grandstream_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='m365connection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='m365_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='omadaconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='omada_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='paymentconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='payment_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='psacompany',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_companies', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='psaconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='psacontact',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_contacts', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='psaticket',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_tickets', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='rmmconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='taxconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tax_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='unificonnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='unifi_connections', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='warrantyconnection',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Empty: platform-owned (the MSP's own connection; its data is assigned to customers through mappings). Set: this customer's own connection.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='warranty_connections', to='core.organization'),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_access',
            field=models.CharField(choices=[('read', 'Read only (browse, link, open, import a copy)'), ('readwrite', 'Read and write (also create files and export copies)')], default='read', max_length=10),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_enabled',
            field=models.BooleanField(default=False, help_text='Documents (SharePoint/OneDrive): off by default. Uses separate, per-user delegated consent.'),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_sharepoint',
            field=models.CharField(choices=[('none', "Users' own OneDrive only"), ('all', 'SharePoint libraries the user can already reach (Files.*.All delegated)'), ('selected', 'Only SharePoint sites granted to this app (Sites.Selected)')], default='none', max_length=10),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_sharepoint_host',
            field=models.CharField(blank=True, help_text="The tenant's SharePoint host, e.g. contoso.sharepoint.com. Links and downloads are only followed to this host and its -my OneDrive host.", max_length=253),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_cleanup',
            field=models.CharField(choices=[('delete', 'Delete the working copy when the edit session ends'), ('keep', 'Keep the working copy in Microsoft 365 when the edit session ends')], default='delete', max_length=10),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_enabled',
            field=models.BooleanField(default=False, help_text='Offer "Edit in Microsoft 365" for clientst0r Word, Excel and PowerPoint files: a working copy is uploaded as the user and saved back on request.'),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_folder_name',
            field=models.CharField(blank=True, default='clientst0r working copies', help_text="Folder created (once per user / location) for working copies. Empty: the location's top level.", max_length=120),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_location',
            field=models.ForeignKey(blank=True, help_text="Where working copies go: each user's own OneDrive, or one allowed library or folder.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='integrations.m365allowedlocation'),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_staff_tenant',
            field=models.CharField(choices=[('platform', "The MSP's platform Microsoft 365 connection"), ('customer', "This customer's own Microsoft 365 connection")], default='platform', help_text="On a customer's own connection: which tenant receives the working copy when MSP staff edit this customer's files and both qualify. Customer users always use the customer's own connection.", max_length=10),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='docs_edit_stale_hours',
            field=models.PositiveIntegerField(default=72, help_text='Edit sessions idle this long are reminded (or ended when nothing changed in Microsoft 365). Nothing is ever imported automatically.'),
        ),
        migrations.AddField(
            model_name='accountingconnection',
            name='default_item_id',
            field=models.CharField(blank=True, help_text='QuickBooks Online: Item id used for invoice lines without a GL-code mapping.', max_length=120),
        ),
        migrations.AddField(
            model_name='accountingconnection',
            name='payment_account_code',
            field=models.CharField(blank=True, help_text='Xero: code of the bank account payments are recorded against. Payments are not pushed until this is set.', max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='accountingauditlog',
            name='action',
            field=models.CharField(choices=[('push_invoice', 'Push Invoice'), ('record_payment', 'Record Payment'), ('test_connection', 'Test Connection'), ('refresh_token', 'Refresh Token'), ('poll_balance', 'Poll Invoice Balance'), ('push_customer', 'Push Customer'), ('pull_customers', 'Pull Customers'), ('pull_payments', 'Pull Payments'), ('pull_invoices', 'Pull Invoice State'), ('reconcile_invoice', 'Reconcile Invoice Push'), ('push_refused', 'Push Refused')], max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='accountingauditlog',
            name='action',
            field=models.CharField(choices=[('push_invoice', 'Push Invoice'), ('record_payment', 'Record Payment'), ('test_connection', 'Test Connection'), ('refresh_token', 'Refresh Token'), ('poll_balance', 'Poll Invoice Balance'), ('push_customer', 'Push Customer'), ('pull_customers', 'Pull Customers'), ('pull_payments', 'Pull Payments'), ('pull_invoices', 'Pull Invoice State'), ('reconcile_invoice', 'Reconcile Invoice Push'), ('push_refused', 'Push Refused'), ('update_invoice', 'Update Invoice'), ('void_invoice', 'Void Invoice'), ('push_credit_memo', 'Push Credit Memo'), ('record_refund', 'Record Refund'), ('webhook', 'Webhook Received')], max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='warrantyconnection',
            name='provider_type',
            field=models.CharField(choices=[('dell', 'Dell TechDirect Warranty'), ('hp', 'HP Inc. Warranty'), ('hpe', 'HPE (no lookup API; manual dates)'), ('lenovo', 'Lenovo Support Warranty'), ('manual', 'Manual / external (no automation)')], default='manual', max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0047_warranty_single_store').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='accountingauditlog',
            name='connection_name',
            field=models.CharField(blank=True, default='', help_text="The accounting connection's name, kept after it is deleted.", max_length=200),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='accountingauditlog',
            name='connection',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to='integrations.accountingconnection'),
        ),
        migrations.AlterField(
            model_name='invoicepushattempt',
            name='connection',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='push_attempts', to='integrations.accountingconnection'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('integrations', '0049_accounting_history_kept').Migration.operations[5],  # RunPython
    ]
