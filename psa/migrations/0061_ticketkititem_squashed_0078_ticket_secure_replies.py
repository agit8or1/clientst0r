# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 18 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('psa', '0061_ticketkititem'), ('psa', '0062_ticket_is_status_page'), ('psa', '0063_projecttemplate_projecttemplatetask'), ('psa', '0064_project_budget_amount_project_budget_hours_and_more'), ('psa', '0065_projecttask_depends_on_projecttask_start_date'), ('psa', '0066_invoice_project_project_billing_type_and_more'), ('psa', '0067_sla_pause_accounting'), ('psa', '0068_invoice_period_uniqueness'), ('psa', '0069_time_entry_role_code'), ('psa', '0070_recompute_contract_hours_used'), ('psa', '0071_ticket_draft_presence'), ('psa', '0072_service_catalog_guided_requests'), ('psa', '0073_seal_email_password_push_secret'), ('psa', '0074_quote_csat_link_tokens'), ('psa', '0075_ticket_cc_secure_messages'), ('psa', '0076_service_request_approvers'), ('psa', '0077_time_entry_audit_events'), ('psa', '0078_ticket_secure_replies')]

    dependencies = [
        ('core', '0083_existing_installs_follow_main'),
        ('integrations', '0030_alter_accountingauditlog_action'),
        ('inventory', '0003_tool'),
        ('processes', '0006_processstagecompletion_spawned_ticket_and_more'),
        ('psa', '0060_invoice_provider_synced_at_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='TicketKitItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('tool', 'Tool'), ('inventory', 'Inventory item'), ('other', 'Other / not stocked')], max_length=20)),
                    ('description', models.CharField(blank=True, max_length=255)),
                    ('quantity', models.PositiveIntegerField(default=1)),
                    ('notes', models.CharField(blank=True, max_length=255)),
                    ('sort_order', models.PositiveIntegerField(default=0)),
                    ('packed', models.BooleanField(default=False)),
                    ('packed_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('inventory_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_kit_items', to='inventory.inventoryitem')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_ticket_kit_items', to='core.organization')),
                    ('packed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='psa_kit_items_packed', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='kit_items', to='psa.ticket')),
                    ('tool', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_kit_items', to='inventory.tool')),
                ],
                options={
                    'db_table': 'psa_ticket_kit_items',
                    'ordering': ['sort_order', 'kind', 'pk'],
                    'indexes': [models.Index(fields=['ticket', 'kind'], name='psa_ticket__ticket__70e3f3_idx'), models.Index(fields=['organization', 'packed'], name='psa_ticket__organiz_4f9a8a_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('tool__isnull', False)), fields=('ticket', 'tool'), name='uniq_kit_tool_per_ticket'), models.UniqueConstraint(condition=models.Q(('inventory_item__isnull', False)), fields=('ticket', 'inventory_item'), name='uniq_kit_item_per_ticket')],
                },
            ),
            migrations.CreateModel(
                name='ProjectTemplate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True, help_text='Retire a template without deleting it — projects built from it keep their tasks either way.')),
                    ('default_is_billable', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='project_templates_created', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='The MSP that owns this template.', on_delete=django.db.models.deletion.CASCADE, related_name='project_templates', to='core.organization')),
                ],
                options={
                    'db_table': 'psa_project_templates',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='ProjectTemplateTask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=300)),
                    ('description', models.TextField(blank=True)),
                    ('is_milestone', models.BooleanField(default=False)),
                    ('estimated_hours', models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True)),
                    ('due_offset_days', models.IntegerField(blank=True, help_text='Days from the project start. 0 is the start date itself; leave empty for a task with no date.', null=True)),
                    ('sort_order', models.PositiveIntegerField(default=0)),
                    ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='children', to='psa.projecttemplatetask')),
                    ('template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='template_tasks', to='psa.projecttemplate')),
                ],
                options={
                    'db_table': 'psa_project_template_tasks',
                    'ordering': ['sort_order', 'id'],
                },
            ),
        ]),
        migrations.AddField(
            model_name='ticket',
            name='is_status_page',
            field=models.BooleanField(db_index=True, default=False, help_text='Flag this ticket as a publishable incident. Publishing it is a separate, deliberate step on a status page.'),
        ),
        migrations.AddField(
            model_name='project',
            name='budget_amount',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Money this project is allowed to consume. Leave empty for no monetary budget.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='project',
            name='budget_hours',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Hours this project is allowed to consume. Leave empty for no hours budget.', max_digits=8, null=True),
        ),
        migrations.AddField(
            model_name='project',
            name='budget_warn_at_percent',
            field=models.PositiveIntegerField(default=80, help_text='Percentage of budget at which the project reads as at risk.'),
        ),
        migrations.AddField(
            model_name='projecttask',
            name='depends_on',
            field=models.ManyToManyField(blank=True, help_text='Tasks that must finish before this one can start.', related_name='dependents', to='psa.projecttask'),
        ),
        migrations.AddField(
            model_name='projecttask',
            name='start_date',
            field=models.DateField(blank=True, help_text='When the work is planned to begin. A task with only a due date is drawn as a single-day marker.', null=True),
        ),
        migrations.AddField(
            model_name='invoice',
            name='project',
            field=models.ForeignKey(blank=True, help_text='The project this invoice was generated from, if any.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='invoices', to='psa.project'),
        ),
        migrations.AddField(
            model_name='project',
            name='billing_type',
            field=models.CharField(choices=[('time_materials', 'Time and materials — bill logged hours'), ('fixed_fee', 'Fixed fee — one agreed amount'), ('milestone', 'Milestone — bill each milestone as it lands')], default='time_materials', help_text='What an invoice generated from this project contains.', max_length=20),
        ),
        migrations.AddField(
            model_name='project',
            name='fixed_fee_amount',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='The agreed amount, when the billing type is fixed fee.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='projecttask',
            name='billed_on_invoice',
            field=models.ForeignKey(blank=True, help_text='The invoice this milestone was billed on, if any.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='billed_milestones', to='psa.invoice'),
        ),
        migrations.AddField(
            model_name='projecttask',
            name='billing_amount',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='What this milestone bills for, on a milestone-billed project. Ignored elsewhere.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='ticket',
            name='sla_paused_at',
            field=models.DateTimeField(blank=True, help_text='When the current SLA pause began. Null when running.', null=True),
        ),
        migrations.AddField(
            model_name='ticket',
            name='sla_paused_minutes',
            field=models.PositiveIntegerField(default=0, help_text='Total minutes this ticket has spent in a paused status.'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='billing_period_start',
            field=models.DateField(blank=True, db_index=True, help_text='Start of the billing period this invoice covers, when it was generated from a contract.', null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddConstraint(
            model_name='invoice',
            constraint=models.UniqueConstraint(condition=models.Q(('billing_period_start__isnull', False), ('is_credit_memo', False)), fields=('source_contract', 'billing_period_start'), name='uniq_invoice_per_contract_period'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='role_code',
            field=models.CharField(blank=True, default='', help_text="Role / tier tag matched against the contract's billable and excluded role codes. Blank = untagged.", max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='contract',
            name='cancel_at_period_end',
            field=models.BooleanField(default=False, help_text='When True, the contract is not billed again and the lifecycle cron transitions it to `cancelled` on the next billing date (the end of the paid-up period).'),
        ),
        migrations.AlterField(
            model_name='contract',
            name='hours_used_minutes',
            field=models.PositiveIntegerField(default=0, help_text="Minutes of qualifying time logged in this contract's window. Recomputed from time entries; do not edit by hand."),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0070_recompute_contract_hours_used').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='TicketDraft',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField(blank=True)),
                    ('is_internal', models.BooleanField(default=False)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='drafts', to='psa.ticket')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_ticket_drafts', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_ticket_drafts',
                    'constraints': [models.UniqueConstraint(fields=('user', 'ticket'), name='psa_ticket_draft_user_ticket_uniq')],
                },
            ),
            migrations.CreateModel(
                name='TicketPresence',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('mode', models.CharField(choices=[('viewing', 'Viewing'), ('replying', 'Replying')], default='viewing', max_length=10)),
                    ('last_seen', models.DateTimeField(db_index=True)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='presence', to='psa.ticket')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_ticket_presence', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_ticket_presence',
                    'constraints': [models.UniqueConstraint(fields=('user', 'ticket'), name='psa_ticket_presence_user_ticket_uniq')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='approval_policy',
            field=models.CharField(choices=[('none', 'No approval'), ('customer', 'Customer approver must approve')], default='none', help_text='Customer approver: a customer org admin (other than the requester) approves the request in the portal before work starts.', max_length=20),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='category',
            field=models.CharField(blank=True, help_text='Group heading in the portal catalog (e.g. "People", "Hardware"). Blank items group under "Other".', max_length=80),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='exclude_organizations',
            field=models.ManyToManyField(blank=True, help_text='These customers never see the item (wins over the include list).', related_name='catalog_items_excluded', to='core.organization'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='expected_turnaround_hours',
            field=models.PositiveIntegerField(blank=True, help_text='Expected hours from submission to completion.', null=True),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='expected_turnaround_text',
            field=models.CharField(blank=True, help_text='Shown to the customer, e.g. "2 business days". Overrides the hours value for display.', max_length=120),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='form_schema',
            field=models.JSONField(blank=True, default=list, help_text='List of field definitions: {key, label, type, required, help, placeholder, options, show_if: {field, equals|in}}. Types: text, textarea, select, multiselect, date, checkbox, email, user.'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='include_organizations',
            field=models.ManyToManyField(blank=True, help_text='When set, only these customers see the item. Empty = all customers.', related_name='catalog_items_included', to='core.organization'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='portal_visible',
            field=models.BooleanField(default=False, help_text='Offer this item to customers under "Request a service" in the portal.'),
        ),
        migrations.AddField(
            model_name='servicecatalogitem',
            name='process_template',
            field=models.ForeignKey(blank=True, help_text='Workflow started automatically when the request is submitted.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='service_catalog_items', to='processes.process'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0072_service_catalog_guided_requests').Migration.operations[9],  # RunPython
        migrations.AlterField(
            model_name='emailingestionconfig',
            name='encrypted_password',
            field=vault.secret_fields.SealedTextField(blank=True, legacy='v1_json_key:p'),
        ),
        migrations.AlterField(
            model_name='webpushsubscription',
            name='auth_secret',
            field=vault.secret_fields.EncryptedTextField(help_text='Auth secret from the browser (base64). Encrypted at rest.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0073_seal_email_password_push_secret').Migration.operations[2],  # RunPython
        _historical('psa', '0073_seal_email_password_push_secret').Migration.operations[3],  # RunPython
        migrations.AddField(
            model_name='quote',
            name='customer_token_hash',
            field=models.CharField(blank=True, db_index=True, editable=False, help_text='HMAC-SHA256 of customer_token, for lookups', max_length=64),
        ),
        migrations.AlterField(
            model_name='quote',
            name='customer_token',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Opaque token for the customer-facing sign-and-accept URL (encrypted at rest)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0074_quote_csat_link_tokens').Migration.operations[2],  # RunPython
        migrations.RenameField(
            model_name='ticketcsatsurvey',
            old_name='token',
            new_name='token_hash',
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0074_quote_csat_link_tokens').Migration.operations[4],  # RunPython
        migrations.AddField(
            model_name='ticket',
            name='cc_emails',
            field=models.JSONField(blank=True, default=list, help_text='Addresses copied on emailed replies'),
        ),
        migrations.AddField(
            model_name='ticketcomment',
            name='cc_emails',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='ticketcomment',
            name='secure_note',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_comments', to='core.securenote'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='servicecatalogitem',
            name='approval_policy',
            field=models.CharField(choices=[('none', 'No approval'), ('customer', 'Customer approver must approve')], default='none', help_text='Customer approver: someone at the customer (other than the requester) approves the request in the portal before work starts: one of the named approvers for that customer when any are set, otherwise a customer org admin.', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ServiceRequestApprover',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('added_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('catalog_item', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='named_approvers', to='psa.servicecatalogitem')),
                    ('organization', models.ForeignKey(help_text='The customer this approver signs off for.', on_delete=django.db.models.deletion.CASCADE, related_name='service_request_approvers', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='service_request_approver_for', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_service_request_approvers',
                    'ordering': ['catalog_item_id', 'organization_id', 'user_id'],
                    'indexes': [models.Index(fields=['catalog_item', 'organization'], name='psa_service_catalog_281de0_idx')],
                    'constraints': [models.UniqueConstraint(fields=('catalog_item', 'organization', 'user'), name='uniq_service_request_approver')],
                },
            ),
            migrations.CreateModel(
                name='TimeEntryAuditEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('entry_ref', models.PositiveIntegerField(db_index=True, help_text='Time entry id, kept after the entry is deleted.')),
                    ('action', models.CharField(choices=[('submitted', 'Submitted for approval'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('changed_after_approval', 'Changed after approval'), ('edit_refused', 'Edit refused (entry locked by approval)'), ('deleted_after_approval', 'Deleted after approval')], max_length=30)),
                    ('note', models.TextField(blank=True)),
                    ('changes', models.JSONField(blank=True, default=dict, help_text='{field: [before, after]} for changes after approval.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('entry', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_events', to='psa.tickettimeentry')),
                    ('submission', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='entry_events', to='psa.timesheetsubmission')),
                ],
                options={
                    'db_table': 'psa_time_entry_audit_events',
                    'ordering': ['created_at', 'pk'],
                    'indexes': [models.Index(fields=['entry_ref', 'created_at'], name='psa_time_en_entry_r_a02c25_idx')],
                },
            ),
            migrations.CreateModel(
                name='TicketSecureReply',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', vault.secret_fields.SealedTextField(blank=True)),
                    ('author_email', models.EmailField(blank=True, max_length=254)),
                    ('via', models.CharField(choices=[('link', 'Secure message link'), ('portal', 'Customer portal')], max_length=10)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('expires_at', models.DateTimeField(help_text='The text is erased after this.')),
                    ('first_viewed_at', models.DateTimeField(blank=True, null=True)),
                    ('view_count', models.PositiveIntegerField(default=0)),
                    ('purged_at', models.DateTimeField(blank=True, null=True)),
                    ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('first_viewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('in_reply_to', models.ForeignKey(blank=True, help_text='The secure message this answers, when sent from its link.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_replies', to='core.securenote')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_secure_replies', to='core.organization')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='secure_replies', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_ticket_secure_replies',
                    'ordering': ['created_at', 'pk'],
                    'indexes': [models.Index(fields=['ticket', 'created_at'], name='psa_ticket__ticket__49d083_idx'), models.Index(fields=['expires_at'], name='psa_ticket__expires_f419ed_idx')],
                },
            ),
        ]),
    ]
