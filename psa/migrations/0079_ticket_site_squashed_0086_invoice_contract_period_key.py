# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 8 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('psa', '0079_ticket_site'), ('psa', '0080_quote_signature_revision_binding'), ('psa', '0081_ticket_affected_assets'), ('psa', '0082_time_entry_rejection'), ('psa', '0083_remove_unused_client_surface_switches'), ('psa', '0084_request_types_dynamic_forms'), ('psa', '0085_request_form_versions_backfill'), ('psa', '0086_invoice_contract_period_key')]

    dependencies = [
        ('assets', '0028_asset_image'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('core', '0094_scheduledtask_choices_office_and_667'),
        ('psa', '0078_ticket_secure_replies'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='ticket',
            name='site',
            field=models.ForeignKey(blank=True, help_text="The customer's site this ticket is about", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='psa_tickets', to='locations.location'),
        ),
        migrations.AddField(
            model_name='ticket',
            name='site_source',
            field=models.CharField(blank=True, default='', help_text='How the site was set: manual, asset, contact, requester or only_site', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='RequesterDefaultSite',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_default_sites', to='assets.contact')),
                    ('location', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_requester_defaults', to='locations.location')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_requester_sites', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='psa_default_sites', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_requester_default_sites',
                    'constraints': [models.UniqueConstraint(condition=models.Q(('contact__isnull', False)), fields=('organization', 'contact'), name='uniq_psa_default_site_contact'), models.UniqueConstraint(condition=models.Q(('user__isnull', False)), fields=('organization', 'user'), name='uniq_psa_default_site_user'), models.CheckConstraint(condition=models.Q(models.Q(('contact__isnull', False), ('user__isnull', True)), models.Q(('contact__isnull', True), ('user__isnull', False)), _connector='OR'), name='psa_default_site_contact_xor_user')],
                },
            ),
            migrations.CreateModel(
                name='TicketAffectedAsset',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('added_at', models.DateTimeField(auto_now_add=True)),
                    ('added_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='affected_ticket_links', to='assets.asset')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='affected_asset_links', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_ticket_affected_assets',
                    'ordering': ['added_at', 'pk'],
                    'indexes': [models.Index(fields=['asset', 'organization'], name='psa_ticket__asset_i_8801d2_idx')],
                    'constraints': [models.UniqueConstraint(fields=('ticket', 'asset'), name='psa_ticket_affected_asset_once')],
                },
            ),
            migrations.CreateModel(
                name='ServiceRequestFormVersion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('number', models.PositiveIntegerField()),
                    ('schema', models.JSONField(blank=True, default=list)),
                    ('subject_pattern', models.CharField(blank=True, max_length=300)),
                    ('note', models.CharField(blank=True, max_length=300)),
                    ('published_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('catalog_item', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='form_versions', to='psa.servicecatalogitem')),
                    ('published_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_service_request_form_versions',
                    'ordering': ['catalog_item_id', '-number'],
                    'constraints': [models.UniqueConstraint(fields=('catalog_item', 'number'), name='uniq_service_request_form_version')],
                },
            ),
            migrations.CreateModel(
                name='ServiceRequestSubmission',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('idempotency_key', models.CharField(max_length=64, unique=True)),
                    ('catalog_item_name', models.CharField(blank=True, max_length=120)),
                    ('form_version_number', models.PositiveIntegerField(blank=True, null=True)),
                    ('schema_snapshot', models.JSONField(blank=True, default=list)),
                    ('original_answers', models.JSONField(blank=True, default=list)),
                    ('answers', models.JSONField(blank=True, default=list)),
                    ('edited_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('catalog_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='submissions', to='psa.servicecatalogitem')),
                    ('edited_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('form_version', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='submissions', to='psa.servicerequestformversion')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='service_request_submissions', to='core.organization')),
                    ('submitted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='service_request_submissions', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='service_request_submission', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_service_request_submissions',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['catalog_item', '-created_at'], name='psa_service_catalog_cdf596_idx'), models.Index(fields=['organization', '-created_at'], name='psa_service_organiz_674cd7_idx')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='quotesignature',
            name='content_hash',
            field=models.CharField(blank=True, help_text='SHA-256 of content_json: the quote exactly as signed', max_length=64),
        ),
        migrations.AddField(
            model_name='quotesignature',
            name='content_json',
            field=models.TextField(blank=True, help_text='Canonical JSON of the quote as signed (number, client, lines, tax, totals)'),
        ),
        migrations.AddField(
            model_name='quotesignature',
            name='evidence_hash',
            field=models.CharField(blank=True, help_text='SHA-256 of evidence.json', max_length=64),
        ),
        migrations.AddField(
            model_name='quotesignature',
            name='pdf',
            field=models.BinaryField(blank=True, help_text='The quote PDF as the customer saw it', null=True),
        ),
        migrations.AddField(
            model_name='quotesignature',
            name='pdf_hash',
            field=models.CharField(blank=True, max_length=64),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='timesheetsubmission',
            unique_together=set(),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rejected_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rejected_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rejection_reason',
            field=models.TextField(blank=True, default='', help_text='Why an approver returned this entry. Cleared on resubmit.'),
        ),
        migrations.AddField(
            model_name='timesheetsubmission',
            name='revision',
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.AlterUniqueTogether(
            name='timesheetsubmission',
            unique_together={('user', 'period_start', 'period_end', 'revision')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RemoveField(
            model_name='clientpsasettings',
            name='anonymous_ticket_form_enabled',
        ),
        migrations.RemoveField(
            model_name='clientpsasettings',
            name='desktop_alerts_enabled',
        ),
        migrations.RemoveField(
            model_name='clientpsasettings',
            name='email_to_ticket_enabled',
        ),
        migrations.RemoveField(
            model_name='clientpsasettings',
            name='external_alert_ingest_enabled',
        ),
        migrations.RemoveField(
            model_name='clientpsasettings',
            name='sms_notifications_enabled',
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='approval_allow_self',
            field=models.BooleanField(default=False, help_text='Let a requester who is also an eligible approver approve their own request. Off by default.'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='archived_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='based_on',
            field=models.ForeignKey(blank=True, help_text='The MSP-wide request type this copy was made from. While the copy is offered, the customer sees it instead of the original.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='customer_copies', to='psa.servicecatalogitem'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='confirmation_message',
            field=models.TextField(blank=True, help_text='Shown to the customer after they submit. Plain text.', max_length=2000),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='default_assignee',
            field=models.ForeignKey(blank=True, help_text='Technician assigned on submit, when they may work for that customer.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='default_team',
            field=models.ForeignKey(blank=True, help_text="Team written to the ticket's team on submit.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='auth.group'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='draft_schema',
            field=models.JSONField(blank=True, help_text='Unpublished form-builder draft. Customers never see it.', null=True),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='draft_updated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='draft_updated_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='lifecycle',
            field=models.CharField(choices=[('draft', 'Draft'), ('published', 'Published'), ('archived', 'Archived')], db_index=True, default='published', help_text='Draft: never offered to customers. Archived: hidden everywhere except on tickets already raised from it.', max_length=12),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='organization',
            field=models.ForeignKey(blank=True, help_text="Blank = an MSP-wide request type. Set = this customer's own copy.", null=True, on_delete=django.db.models.deletion.CASCADE, related_name='own_catalog_items', to='core.organization'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='portal_audience',
            field=models.CharField(choices=[('everyone', 'Everyone at the customer'), ('org_admins', "Only the customer's portal admins")], default='everyone', help_text='Which portal users see this request type.', max_length=20),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='starter_key',
            field=models.CharField(blank=True, help_text='Starter template this request type was created from.', max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='servicecatalogitem',
            name='name',
            field=models.CharField(max_length=120),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='published_version',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.servicerequestformversion'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0085_request_form_versions_backfill').Migration.operations[0],  # RunPython
        migrations.AlterModelOptions(
            name='invoice',
            options={'ordering': ['-invoice_date', '-created_at'], 'permissions': [('force_repush_invoice', 'Can force re-push of an invoice to accounting')]},
        ),
        migrations.AddField(
            model_name='invoice',
            name='contract_period_key',
            field=models.CharField(blank=True, editable=False, help_text='Internal: enforces one invoice per contract billing period.', max_length=64, null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0086_invoice_contract_period_key').Migration.operations[2],  # RunPython
        migrations.AlterField(
            model_name='invoice',
            name='contract_period_key',
            field=models.CharField(blank=True, editable=False, help_text='Internal: enforces one invoice per contract billing period.', max_length=64, null=True, unique=True),
        ),
    ]
