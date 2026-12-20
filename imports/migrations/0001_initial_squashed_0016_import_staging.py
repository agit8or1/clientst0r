# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 16 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import imports.models
import imports.staging_storage
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('imports', '0001_initial'), ('imports', '0002_organizationmapping_importjob_fuzzy_match_threshold_and_more'), ('imports', '0003_importjob_floor_plans_imported_and_more'), ('imports', '0004_importjob_target_location'), ('imports', '0005_add_rollback_functionality'), ('imports', '0006_csv_import_mapper'), ('imports', '0007_importjob_skip_duplicates'), ('imports', '0008_sync_importjob_field_metadata'), ('imports', '0009_inventory_import_targets'), ('imports', '0010_import_outcome_and_rollback_snapshot'), ('imports', '0011_encrypt_source_api_key'), ('imports', '0012_migration_rehearsal'), ('imports', '0013_migrationplan_background_task'), ('imports', '0014_brand_name'), ('imports', '0015_psa_export_bundle'), ('imports', '0016_import_staging')]

    initial = True

    dependencies = [
        ('core', '0080_systemsetting_latest_release'),
        ('locations', '0005_alter_location_email_alter_location_floorplan_error_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ImportJob',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_type', models.CharField(choices=[('itglue', 'IT Glue'), ('hudu', 'Hudu'), ('magicplan', 'MagicPlan Floor Plans')], max_length=20)),
                    ('source_url', models.URLField(blank=True, help_text='API endpoint URL (e.g., https://api.itglue.com or https://demo.hudu.com) - not needed for MagicPlan')),
                    ('source_api_key', models.CharField(blank=True, help_text='API key for authentication - not needed for MagicPlan', max_length=500)),
                    ('import_assets', models.BooleanField(default=True, help_text='Import assets/configuration items')),
                    ('import_passwords', models.BooleanField(default=True, help_text='Import passwords')),
                    ('import_documents', models.BooleanField(default=True, help_text='Import documents/articles')),
                    ('import_contacts', models.BooleanField(default=False, help_text='Import contacts')),
                    ('import_locations', models.BooleanField(default=False, help_text='Import locations')),
                    ('import_networks', models.BooleanField(default=False, help_text='Import networks')),
                    ('started_at', models.DateTimeField(blank=True, null=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('running', 'Running'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled'), ('rolled_back', 'Rolled Back')], default='pending', max_length=20)),
                    ('total_items', models.PositiveIntegerField(default=0, help_text='Total items to import')),
                    ('items_imported', models.PositiveIntegerField(default=0, help_text='Successfully imported items')),
                    ('items_skipped', models.PositiveIntegerField(default=0, help_text='Skipped items (already exist)')),
                    ('items_failed', models.PositiveIntegerField(default=0, help_text='Failed items')),
                    ('error_message', models.TextField(blank=True, help_text='Error message if failed')),
                    ('import_log', models.TextField(blank=True, help_text='Detailed import log')),
                    ('dry_run', models.BooleanField(default=True, help_text='Preview import without saving data')),
                    ('started_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='import_jobs_started', to=settings.AUTH_USER_MODEL)),
                    ('target_organization', models.ForeignKey(blank=True, help_text='Optional: Import into specific organization. Leave blank to import all organizations from source.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='import_jobs', to='core.organization')),
                    ('fuzzy_match_threshold', models.IntegerField(default=85, help_text='Similarity threshold for fuzzy matching (0-100, default 85)')),
                    ('organizations_created', models.PositiveIntegerField(default=0, help_text='Number of organizations created during import')),
                    ('organizations_matched', models.PositiveIntegerField(default=0, help_text='Number of organizations matched to existing')),
                    ('use_fuzzy_matching', models.BooleanField(default=True, help_text='Use fuzzy matching to find existing organizations with similar names')),
                    ('floor_plans_imported', models.PositiveIntegerField(default=0, help_text='Number of floor plans imported (MagicPlan)')),
                    ('import_floor_plans', models.BooleanField(default=True, help_text='Import floor plans (MagicPlan only)')),
                    ('source_file', models.FileField(blank=True, help_text='MagicPlan JSON export file', null=True, upload_to='imports/magicplan/%Y/%m/')),
                    ('target_location', models.ForeignKey(blank=True, help_text='Optional: Link floor plans to existing location. Leave blank to create new location from MagicPlan data.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='import_jobs', to='locations.location')),
                    ('rolled_back_at', models.DateTimeField(blank=True, help_text='When this import was rolled back', null=True)),
                    ('rolled_back_by', models.ForeignKey(blank=True, help_text='User who rolled back this import', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='import_jobs_rolled_back', to=settings.AUTH_USER_MODEL)),
                    ('csv_target_model', models.CharField(blank=True, choices=[('asset', 'Assets'), ('password', 'Passwords (Vault)'), ('contact', 'Contacts'), ('document', 'Documents')], help_text='What to import CSV rows as (CSV imports only)', max_length=20)),
                    ('field_mappings', models.JSONField(blank=True, default=dict, help_text='Maps source column headers to target model field names')),
                    ('skip_duplicates', models.BooleanField(default=True, help_text='Skip items already imported in any previous completed job for this organization')),
                ],
                options={
                    'db_table': 'import_jobs',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['status'], name='import_jobs_status_46b7f9_idx'), models.Index(fields=['source_type'], name='import_jobs_source__9818a7_idx'), models.Index(fields=['target_organization'], name='import_jobs_target__84a6ec_idx')],
                },
            ),
            migrations.CreateModel(
                name='ImportMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_type', models.CharField(help_text='Source object type (asset, password, document, etc.)', max_length=50)),
                    ('source_id', models.CharField(help_text='ID in source system', max_length=100)),
                    ('target_model', models.CharField(help_text='Django model name (Asset, Password, etc.)', max_length=100)),
                    ('target_id', models.PositiveIntegerField(help_text='ID in Client St0r')),
                    ('import_job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mappings', to='imports.importjob')),
                    ('source_organization_id', models.CharField(blank=True, help_text='Source organization ID for this object', max_length=100)),
                    ('target_organization', models.ForeignKey(blank=True, help_text='Organization this object belongs to', null=True, on_delete=django.db.models.deletion.CASCADE, to='core.organization')),
                ],
                options={
                    'db_table': 'import_mappings',
                    'indexes': [models.Index(fields=['source_type', 'source_id'], name='import_mapp_source__0d09d2_idx'), models.Index(fields=['target_model', 'target_id'], name='import_mapp_target__d5d7de_idx'), models.Index(fields=['source_organization_id'], name='import_mapp_source__88b18d_idx')],
                    'unique_together': {('import_job', 'source_type', 'source_id')},
                },
            ),
            migrations.CreateModel(
                name='OrganizationMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_id', models.CharField(help_text='Organization ID in source system', max_length=100)),
                    ('source_name', models.CharField(help_text='Organization name in source system', max_length=255)),
                    ('was_created', models.BooleanField(default=False, help_text='True if organization was created, False if matched')),
                    ('match_score', models.IntegerField(blank=True, help_text='Fuzzy match score (0-100) if matched', null=True)),
                    ('import_job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='organization_mappings', to='imports.importjob')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='import_mappings', to='core.organization')),
                ],
                options={
                    'db_table': 'organization_mappings',
                    'indexes': [models.Index(fields=['source_id'], name='organizatio_source__fbb20f_idx'), models.Index(fields=['organization'], name='organizatio_organiz_ac8c56_idx')],
                    'unique_together': {('import_job', 'source_id')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='importmapping',
            unique_together={('import_job', 'source_type', 'source_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='organizationmapping',
            unique_together={('import_job', 'source_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('imports', '0008_sync_importjob_field_metadata').Migration.operations[0],  # SeparateDatabaseAndState
        migrations.AlterField(
            model_name='importjob',
            name='csv_target_model',
            field=models.CharField(blank=True, choices=[('asset', 'Assets'), ('password', 'Passwords (Vault)'), ('contact', 'Contacts'), ('document', 'Documents'), ('shop_inventory', 'Shop Inventory'), ('vehicle_inventory', 'Vehicle / VAN Inventory')], help_text='What to import CSV rows as (CSV imports only)', max_length=20),
        ),
        migrations.AlterField(
            model_name='importjob',
            name='source_file',
            field=models.FileField(blank=True, help_text='Upload file: MagicPlan JSON export, CSV, or .xlsx spreadsheet', null=True, upload_to='imports/files/%Y/%m/'),
        ),
        migrations.AlterField(
            model_name='importjob',
            name='source_type',
            field=models.CharField(choices=[('itglue', 'IT Glue'), ('hudu', 'Hudu'), ('magicplan', 'MagicPlan Floor Plans'), ('csv', 'CSV / Spreadsheet (.csv, .xlsx)')], max_length=20),
        ),
        migrations.AddField(
            model_name='importmapping',
            name='target_updated_at',
            field=models.DateTimeField(blank=True, help_text="Target's updated_at right after the import wrote it. Rollback keeps records modified after this instead of deleting them.", null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='importjob',
            name='status',
            field=models.CharField(choices=[('pending', 'Pending'), ('running', 'Running'), ('completed', 'Completed'), ('completed_with_errors', 'Completed with errors'), ('failed', 'Failed'), ('cancelled', 'Cancelled'), ('rolled_back', 'Rolled Back'), ('partially_rolled_back', 'Partially rolled back')], default='pending', max_length=30),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='importjob',
            name='source_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='API key for authentication - not needed for MagicPlan (encrypted at rest)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('imports', '0011_encrypt_source_api_key').Migration.operations[1],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='MigrationPlan',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_account', models.CharField(help_text='Identifies the source account (defaults to the API host). Source IDs are only unique within one account.', max_length=255)),
                    ('source_organization_id', models.CharField(max_length=100)),
                    ('source_organization_name', models.CharField(blank=True, max_length=255)),
                    ('status', models.CharField(choices=[('draft', 'Draft'), ('staged', 'Source staged'), ('planned', 'Plan built'), ('reviewed', 'Reviewed (frozen)'), ('applying', 'Applying'), ('applied', 'Applied'), ('partially_applied', 'Partially applied'), ('rolled_back', 'Rolled back'), ('partially_rolled_back', 'Partially rolled back')], default='draft', max_length=30)),
                    ('staged_at', models.DateTimeField(blank=True, null=True)),
                    ('staging_hash', models.CharField(blank=True, max_length=64)),
                    ('planned_at', models.DateTimeField(blank=True, null=True)),
                    ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('reviewed_plan_hash', models.CharField(blank=True, max_length=64)),
                    ('reviewed_staging_hash', models.CharField(blank=True, max_length=64)),
                    ('applied_at', models.DateTimeField(blank=True, null=True)),
                    ('apply_attempts', models.PositiveIntegerField(default=0)),
                    ('unavailable', models.JSONField(blank=True, default=list)),
                    ('type_overrides', models.JSONField(blank=True, default=dict)),
                    ('applied_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('import_job', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='migration_plan', to='imports.importjob')),
                    ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('task_action', models.CharField(blank=True, choices=[('stage', 'Fetch source data and build plan'), ('build', 'Rebuild plan'), ('apply', 'Apply reviewed plan'), ('rollback', 'Roll back')], max_length=10)),
                    ('task_attempts', models.PositiveIntegerField(default=0)),
                    ('task_error', models.TextField(blank=True)),
                    ('task_finished_at', models.DateTimeField(blank=True, null=True)),
                    ('task_heartbeat_at', models.DateTimeField(blank=True, null=True)),
                    ('task_lease', models.CharField(blank=True, max_length=64)),
                    ('task_progress', models.JSONField(blank=True, default=dict)),
                    ('task_queued_at', models.DateTimeField(blank=True, null=True)),
                    ('task_requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('task_result', models.JSONField(blank=True, default=dict)),
                    ('task_started_at', models.DateTimeField(blank=True, null=True)),
                    ('task_state', models.CharField(choices=[('idle', 'Idle'), ('queued', 'Queued'), ('running', 'Running'), ('done', 'Finished'), ('failed', 'Failed')], default='idle', max_length=10)),
                    ('source_bundle', models.FileField(blank=True, max_length=500, upload_to=imports.models.bundle_path)),
                    ('source_bundle_name', models.CharField(blank=True, max_length=255)),
                    ('source_bundle_sha256', models.CharField(blank=True, max_length=64)),
                ],
                options={
                    'db_table': 'import_migration_plans',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='PlanItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('source_type', models.CharField(max_length=50)),
                    ('source_id', models.CharField(max_length=100)),
                    ('display_name', models.CharField(blank=True, max_length=255)),
                    ('target_kind', models.CharField(help_text='contact, location, asset, network, ...', max_length=30)),
                    ('category', models.CharField(choices=[('create', 'Create'), ('update', 'Update'), ('unchanged', 'Unchanged'), ('duplicate', 'Duplicate'), ('conflict', 'Conflict'), ('unavailable', 'Unavailable')], max_length=20)),
                    ('default_action', models.CharField(choices=[('create', 'Create new record'), ('update', 'Update the mapped/selected record'), ('link', 'Map to existing record (no changes)'), ('skip', 'Skip')], max_length=10)),
                    ('action', models.CharField(choices=[('create', 'Create new record'), ('update', 'Update the mapped/selected record'), ('link', 'Map to existing record (no changes)'), ('skip', 'Skip')], max_length=10)),
                    ('target_id', models.PositiveIntegerField(blank=True, null=True)),
                    ('candidates', models.JSONField(blank=True, default=list)),
                    ('proposed', models.JSONField(blank=True, default=dict)),
                    ('before', models.JSONField(blank=True, default=dict)),
                    ('changed_fields', models.JSONField(blank=True, default=list)),
                    ('links', models.JSONField(blank=True, default=list)),
                    ('broken_links', models.PositiveIntegerField(default=0)),
                    ('reason', models.TextField(blank=True)),
                    ('skipped_fields', models.JSONField(blank=True, default=list)),
                    ('corrected', models.BooleanField(default=False)),
                    ('field_overrides', models.JSONField(blank=True, default=dict)),
                    ('correction_note', models.TextField(blank=True)),
                    ('corrected_at', models.DateTimeField(blank=True, null=True)),
                    ('outcome', models.CharField(choices=[('pending', 'Pending'), ('applied', 'Applied'), ('skipped', 'Skipped'), ('failed', 'Failed')], default='pending', max_length=10)),
                    ('outcome_message', models.TextField(blank=True)),
                    ('result_target_id', models.PositiveIntegerField(blank=True, null=True)),
                    ('applied_at', models.DateTimeField(blank=True, null=True)),
                    ('corrected_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('plan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='imports.migrationplan')),
                    ('staged', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='imports.stagedrecord')),
                ],
                options={
                    'db_table': 'import_plan_items',
                    'ordering': ['order', 'id'],
                    'unique_together': {('plan', 'source_type', 'source_id')},
                },
            ),
            migrations.CreateModel(
                name='PlanChange',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('op', models.CharField(choices=[('create', 'Created'), ('update', 'Updated'), ('link', 'Mapped existing')], max_length=10)),
                    ('target_model', models.CharField(max_length=100)),
                    ('target_id', models.PositiveIntegerField()),
                    ('before', models.JSONField(blank=True, default=dict)),
                    ('after', models.JSONField(blank=True, default=dict)),
                    ('mapping_before', models.JSONField(blank=True, default=dict)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('rolled_back', models.BooleanField(default=False)),
                    ('rollback_note', models.TextField(blank=True)),
                    ('plan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='changes', to='imports.migrationplan')),
                    ('item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='changes', to='imports.planitem')),
                ],
                options={
                    'db_table': 'import_plan_changes',
                    'ordering': ['id'],
                },
            ),
            migrations.CreateModel(
                name='StagedRecord',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source_type', models.CharField(max_length=50)),
                    ('source_id', models.CharField(max_length=100)),
                    ('display_name', models.CharField(blank=True, max_length=255)),
                    ('raw', models.JSONField(blank=True, default=dict)),
                    ('secret_data', vault.secret_fields.EncryptedJSONField(blank=True, default=dict)),
                    ('content_hash', models.CharField(max_length=64)),
                    ('blob', models.FileField(blank=True, max_length=500, storage=imports.staging_storage.staging_storage, upload_to=imports.models.staged_blob_path)),
                    ('fetched_at', models.DateTimeField(auto_now_add=True)),
                    ('plan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='staged', to='imports.migrationplan')),
                ],
                options={
                    'db_table': 'import_staged_records',
                    'ordering': ['source_type', 'id'],
                    'unique_together': {('plan', 'source_type', 'source_id')},
                },
            ),
            migrations.CreateModel(
                name='SourceMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source_system', models.CharField(max_length=20)),
                    ('source_account', models.CharField(max_length=255)),
                    ('source_type', models.CharField(max_length=50)),
                    ('source_id', models.CharField(max_length=100)),
                    ('target_model', models.CharField(max_length=100)),
                    ('target_id', models.PositiveIntegerField()),
                    ('written', models.JSONField(blank=True, default=dict)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='import_source_mappings', to='core.organization')),
                    ('plan', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='imports.migrationplan')),
                ],
                options={
                    'db_table': 'import_source_mappings',
                    'indexes': [models.Index(fields=['target_model', 'target_id'], name='import_sour_target__617a72_idx')],
                    'constraints': [models.UniqueConstraint(fields=('organization', 'source_system', 'source_account', 'source_type', 'source_id'), name='import_source_mapping_unique')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='planitem',
            unique_together={('plan', 'source_type', 'source_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='importmapping',
            name='target_id',
            field=models.PositiveIntegerField(help_text='ID in Clientst0r'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='importjob',
            name='source_type',
            field=models.CharField(choices=[('itglue', 'IT Glue'), ('hudu', 'Hudu'), ('magicplan', 'MagicPlan Floor Plans'), ('csv', 'CSV / Spreadsheet (.csv, .xlsx)'), ('itflow', 'ITFlow (export bundle)')], max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='importjob',
            name='source_file',
            field=models.FileField(blank=True, help_text='Upload file: MagicPlan JSON export, CSV, or .xlsx spreadsheet', null=True, storage=imports.staging_storage.staging_storage, upload_to='imports/files/%Y/%m/'),
        ),
    ]
