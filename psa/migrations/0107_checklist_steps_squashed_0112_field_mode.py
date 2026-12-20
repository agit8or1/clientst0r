# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 6 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('psa', '0107_checklist_steps'), ('psa', '0108_checklist_phase'), ('psa', '0109_missing_doc_tickets'), ('psa', '0110_billing_finish'), ('psa', '0111_commerce_contract_terms'), ('psa', '0112_field_mode')]

    dependencies = [
        ('assets', '0030_acquisition_and_replacement'),
        ('core', '0133_billing_agreement_usage_alerts'),
        ('service_intelligence', '0004_workflows'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='actual_minutes',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='approved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='approved_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='asset',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='assigned_to',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='awaiting_branch',
            field=models.BooleanField(default=False, help_text='On a branch (or below one) whose deciding step has no outcome yet.'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='branch_on',
            field=models.CharField(blank=True, choices=[('', 'Always (after the step it depends on)'), ('pass', 'Only when that step passed'), ('fail', 'Only when that step failed')], default='', max_length=4),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='customer_acknowledged',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='customer_acknowledged_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='depends_on',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dependents', to='psa.ticketchecklistitem'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='description',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='estimated_minutes',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='evidence_attachment',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketattachment'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='evidence_note',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='failure_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='instructions',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='kb_article',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='na_by_branch',
            field=models.BooleanField(default=False, help_text='Set not applicable because its branch was not taken (undone on reopen).'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='outcome',
            field=models.CharField(blank=True, choices=[('', 'No outcome'), ('pass', 'Pass'), ('fail', 'Fail')], default='', max_length=4),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='procedure_reference',
            field=models.CharField(blank=True, help_text='Reference only; nothing is run from a checklist.', max_length=300),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='requires_approval',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='requires_customer_ack',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='requires_evidence',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='rollback_instructions',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='skip_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='source_template',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_steps', to='service_intelligence.checklisttemplate'),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='source_template_version',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='status',
            field=models.CharField(choices=[('pending', 'Pending'), ('done', 'Done'), ('skipped', 'Skipped'), ('failed', 'Failed'), ('not_applicable', 'Not applicable')], default='pending', max_length=16),
        ),
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0107_checklist_steps').Migration.operations[29],  # RunPython
        migrations.AddField(
            model_name='ticketchecklistitem',
            name='phase',
            field=models.CharField(blank=True, choices=[('', 'Any time'), ('pre', 'Before the visit'), ('onsite', 'On site'), ('post', 'After the visit')], default='', max_length=8),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='ticket',
            name='source',
            field=models.CharField(choices=[('manual', 'Manual'), ('portal', 'Client Portal'), ('email', 'Email'), ('sms', 'SMS'), ('rmm', 'RMM'), ('api', 'API'), ('monitoring', 'Monitoring'), ('anonymous', 'Anonymous Form'), ('calendar', 'Calendar'), ('recurring', 'Recurring Schedule'), ('readiness', 'Documentation Readiness')], default='manual', max_length=20),
        ),
        migrations.AddField(
            model_name='contract',
            name='bill_in_arrears',
            field=models.BooleanField(default=False, help_text='Bill each period after it ends instead of in advance.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='prepaidposting',
            name='kind',
            field=models.CharField(choices=[('purchase', 'Purchase'), ('consumption', 'Consumption'), ('overage', 'Overage'), ('expiry', 'Expiry'), ('reversal', 'Reversal'), ('adjustment', 'Manual adjustment'), ('rollover', 'Rollover')], max_length=20),
        ),
        migrations.AlterField(
            model_name='tickettimeentry',
            name='classification',
            field=models.CharField(blank=True, choices=[('', 'Not classified (billable flag decides)'), ('billable', 'Billable'), ('covered', 'Covered by agreement'), ('non_billable', 'Non-billable'), ('warranty', 'Warranty'), ('goodwill', 'Goodwill'), ('awaiting', 'Awaiting classification'), ('out_of_scope', 'Out of scope (billable beyond the agreement)')], default='', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ExtraWorkRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=200)),
                    ('details', models.TextField(blank=True)),
                    ('estimate_amount', models.DecimalField(blank=True, decimal_places=2, help_text='Estimated price to the customer.', max_digits=12, null=True)),
                    ('estimate_hours', models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
                    ('status', models.CharField(choices=[('pending', 'Waiting for the customer'), ('approved', 'Approved by the customer'), ('declined', 'Declined by the customer'), ('withdrawn', 'Withdrawn')], default='pending', max_length=10)),
                    ('requested_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_note', models.CharField(blank=True, default='', max_length=500)),
                    ('approval', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.psaapproval')),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='extra_work_requests', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_extra_work_requests',
                    'ordering': ['-requested_at', '-pk'],
                    'indexes': [models.Index(fields=['client_org', 'status'], name='psa_extra_w_client__7a399a_idx'), models.Index(fields=['ticket', 'status'], name='psa_extra_w_ticket__85d72f_idx')],
                },
            ),
            migrations.CreateModel(
                name='RecurringBillingIssue',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.CharField(max_length=160, unique=True)),
                    ('kind', models.CharField(choices=[('behind', 'More than one period behind'), ('unsigned', "Waiting for the customer's signature"), ('failed', 'Invoice not generated'), ('push_failed', 'Push to accounting failed'), ('held', 'Held for approval')], max_length=20)),
                    ('period', models.DateField(blank=True, null=True)),
                    ('message', models.TextField(blank=True)),
                    ('first_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('resolution', models.CharField(blank=True, default='', max_length=300)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='billing_issues', to='psa.contract')),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_recurring_billing_issues',
                    'ordering': ['resolved_at', '-last_seen'],
                    'indexes': [models.Index(fields=['resolved_at', 'kind'], name='psa_recurri_resolve_fb359e_idx')],
                },
            ),
            migrations.CreateModel(
                name='RecurringBillingRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('dry_run', 'Dry run'), ('live', 'Billing run')], max_length=10)),
                    ('as_of', models.DateField()),
                    ('started_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('plan', models.JSONField(blank=True, default=list)),
                    ('billed_count', models.PositiveIntegerField(default=0)),
                    ('skipped_count', models.PositiveIntegerField(default=0)),
                    ('failed_count', models.PositiveIntegerField(default=0)),
                    ('total', models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                    ('fingerprint', models.CharField(blank=True, default='', max_length=64)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_recurring_billing_runs',
                    'ordering': ['-started_at', '-pk'],
                    'indexes': [models.Index(fields=['kind', '-started_at'], name='psa_recurri_kind_710f5e_idx')],
                },
            ),
            migrations.CreateModel(
                name='WebPushVapidKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('public_key', models.CharField(help_text='Uncompressed P-256 point, base64url.', max_length=120)),
                    ('private_key', vault.secret_fields.EncryptedTextField(help_text='PKCS#8 PEM. Encrypted at rest.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                ],
                options={
                    'db_table': 'psa_web_push_vapid_keys',
                },
            ),
            migrations.CreateModel(
                name='FieldModePreference',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('location_consent', models.BooleanField(default=False, help_text='Attach the device location to timer start/stop and site check-in/out.')),
                    ('location_consent_changed_at', models.DateTimeField(blank=True, null=True)),
                    ('push_assignments', models.BooleanField(default=True, help_text='Send a browser notification when a ticket is assigned or scheduled for me.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='field_mode_preference', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_field_mode_preferences',
                },
            ),
            migrations.CreateModel(
                name='FieldSyncReceipt',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('client_id', models.CharField(max_length=64)),
                    ('action', models.CharField(max_length=40)),
                    ('object_id', models.PositiveIntegerField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_field_sync_receipts',
                    'unique_together': {('user', 'client_id')},
                },
            ),
        ]),
        migrations.AddField(
            model_name='ticketexpense',
            name='extra_work',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='items', to='psa.extraworkrequest'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='extra_work',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='time_entries', to='psa.extraworkrequest'),
        ),
        migrations.AddField(
            model_name='contract',
            name='bill_bundle_items',
            field=models.BooleanField(default=False, help_text='Bill each bundled service as its own line on the recurring invoice, in addition to the recurring amount. When off, bundled services are informational only.'),
        ),
        migrations.AddField(
            model_name='contract',
            name='exclusions',
            field=models.TextField(blank=True, help_text='What the contract excludes (customer-facing).'),
        ),
        migrations.AddField(
            model_name='contract',
            name='inclusions',
            field=models.TextField(blank=True, help_text='What the contract includes (customer-facing).'),
        ),
        migrations.AddField(
            model_name='contract',
            name='payment_terms_days',
            field=models.PositiveSmallIntegerField(blank=True, help_text='Recurring invoices are due this many days after the invoice date. Blank = no due date.', null=True),
        ),
        migrations.AddField(
            model_name='contract',
            name='service_plan',
            field=models.ForeignKey(blank=True, help_text='Service plan this contract sells, if any (pricing app).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='contracts', to='pricing.serviceplan'),
        ),
        migrations.AddField(
            model_name='quote',
            name='contract_terms',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='quote',
            name='service_plan',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='quotes', to='pricing.serviceplan'),
        ),
        migrations.AddField(
            model_name='mileagelog',
            name='computed_miles',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Straight-line distance computed for an automatic trip, kept when corrected.', max_digits=8, null=True),
        ),
        migrations.AddField(
            model_name='mileagelog',
            name='from_visit',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.sitevisit'),
        ),
        migrations.AddField(
            model_name='mileagelog',
            name='to_visit',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='arrival_trips', to='psa.sitevisit'),
        ),
        migrations.AddField(
            model_name='mileagelog',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, null=True),
        ),
        migrations.AddField(
            model_name='sitevisit',
            name='arrival_accuracy_m',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='sitevisit',
            name='departure_accuracy_m',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='end_accuracy_m',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='start_accuracy_m',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
