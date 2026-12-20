# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 9 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('psa', '0113_procure_receiving_distributor_orders'), ('psa', '0114_security_workflow_limits'), ('psa', '0115_sla_calendars'), ('psa', '0116_b3_report'), ('psa', '0117_cascade_checked'), ('psa', '0118_ticket_date_indexes'), ('psa', '0119_ticket_closed_at_partial_index'), ('psa', '0120_ticket_assignee_open_index'), ('psa', '0121_ticket_updated_and_org_status_indexes')]

    dependencies = [
        ('assets', '0031_vendor_category'),
        ('core', '0139_offline_access_settings_devices'),
        ('integrations', '0047_warranty_single_store'),
        ('psa', '0112_field_mode'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='poreceiptline',
            name='assets',
            field=models.ManyToManyField(blank=True, help_text="Assets created or completed from this line's serials.", related_name='po_receipt_lines', to='assets.asset'),
        ),
        migrations.AddField(
            model_name='poreceiptline',
            name='destination',
            field=models.CharField(blank=True, choices=[('stock', 'Added to inventory stock'), ('asset', 'Recorded as assets'), ('none', 'Receipt only')], max_length=10),
        ),
        migrations.AddField(
            model_name='poreceiptline',
            name='stock_transaction',
            field=models.ForeignKey(blank=True, help_text='The stock movement this receipt line created.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='po_receipt_lines', to='inventory.inventorytransaction'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DistributorOrder',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('connection_name', models.CharField(blank=True, max_length=255)),
                    ('provider_type', models.CharField(blank=True, max_length=50)),
                    ('state', models.CharField(choices=[('submitted', 'Submitted'), ('failed', 'Failed'), ('cancelled', 'Cancelled'), ('closed', 'Closed')], default='submitted', max_length=12)),
                    ('external_order_id', models.CharField(blank=True, max_length=120)),
                    ('distributor_status', models.CharField(blank=True, max_length=120)),
                    ('tracking_numbers', models.JSONField(blank=True, default=list)),
                    ('lines', models.JSONField(blank=True, default=list, help_text='What was sent: [{sku, qty, line_id}].')),
                    ('response', models.JSONField(blank=True, default=dict)),
                    ('error', models.TextField(blank=True)),
                    ('submitted_at', models.DateTimeField(auto_now_add=True)),
                    ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='orders', to='integrations.distributorconnection')),
                    ('po', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='distributor_orders', to='psa.purchaseorder')),
                    ('submitted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_distributor_orders',
                    'ordering': ['-submitted_at'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('state', 'submitted')), fields=('po', 'connection'), name='psa_one_live_distributor_order')],
                },
            ),
            migrations.CreateModel(
                name='SLACalendar',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120, unique=True)),
                    ('description', models.CharField(blank=True, max_length=255)),
                    ('time_zone', models.CharField(blank=True, help_text='IANA time zone, e.g. America/New_York. Blank = the install time zone.', max_length=64)),
                    ('always_open', models.BooleanField(default=False, help_text='Around the clock (24×7): every minute counts and holidays are ignored.')),
                    ('weekly_hours', models.JSONField(blank=True, default=dict, help_text='{"0": [["08:00", "17:00"]], ...} — Monday is 0; "24:00" ends a day.')),
                    ('observe_shared_holidays', models.BooleanField(default=True, help_text="Skip the install-wide holidays and the customer's own holidays.")),
                    ('is_default', models.BooleanField(default=False, help_text='Install default: used when neither the contract nor the customer picks one.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_sla_calendars',
                    'ordering': ['-is_default', 'name'],
                },
            ),
            migrations.CreateModel(
                name='CustomerSLACalendar',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='sla_calendar_setting', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('calendar', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='customers', to='psa.slacalendar')),
                ],
                options={
                    'db_table': 'psa_customer_sla_calendars',
                },
            ),
            migrations.CreateModel(
                name='ContractSLACoverage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sla_coverages', to='psa.contract')),
                    ('priority', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticketpriority')),
                    ('calendar', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='coverages', to='psa.slacalendar')),
                ],
                options={
                    'db_table': 'psa_contract_sla_coverage',
                    'constraints': [models.UniqueConstraint(fields=('contract', 'priority'), name='psa_contract_sla_coverage_unique')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='workflowcharge',
            name='amount',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='currency',
            field=models.CharField(blank=True, default='', max_length=8),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='decided_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='decided_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='decision_note',
            field=models.CharField(blank=True, default='', max_length=500),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='description',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='is_credit',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='workflowcharge',
            name='status',
            field=models.CharField(choices=[('created', 'Created automatically'), ('pending', 'Awaiting billing approval'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='created', max_length=10),
        ),
        migrations.AddField(
            model_name='workflowrule',
            name='charge_auto_limit',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Charges up to this amount are created automatically; larger ones (and every charge when blank) wait for billing approval.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='workflowrule',
            name='max_fires_per_hour',
            field=models.PositiveIntegerField(blank=True, help_text='Most times this rule may run in any hour, on all tickets together. Blank = the default.', null=True),
        ),
        migrations.AddField(
            model_name='workflowrule',
            name='max_fires_per_ticket_per_hour',
            field=models.PositiveIntegerField(blank=True, help_text='Most times this rule may run on one ticket in any hour. Blank = the default.', null=True),
        ),
        migrations.AddField(
            model_name='workflowrulerun',
            name='suppressed_count',
            field=models.PositiveIntegerField(default=0),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='workflowrulerun',
            name='outcome',
            field=models.CharField(choices=[('ok', 'Completed'), ('partial', 'Completed with refused steps'), ('error', 'Failed'), ('loop_guard', 'Stopped by the loop guard'), ('budget', 'Stopped by the action budget'), ('rate_limited', 'Cut off by the firing limit')], default='ok', max_length=12),
        ),
        migrations.AddField(
            model_name='ticket',
            name='sla_calendar_source',
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name='ticket',
            name='sla_pause_log',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='contract',
            name='sla_calendar',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='contracts', to='psa.slacalendar'),
        ),
        migrations.AddField(
            model_name='ticket',
            name='sla_calendar',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tickets', to='psa.slacalendar'),
        ),
        migrations.AddField(
            model_name='contractmeter',
            name='count_as_of',
            field=models.DateTimeField(blank=True, help_text='When the count was last read from its source (or entered).', null=True),
        ),
        migrations.AddField(
            model_name='contractmeter',
            name='count_source',
            field=models.CharField(choices=[('manual', 'Entered by hand'), ('rmm', 'RMM device sync'), ('mdm', 'MDM device sync'), ('psa', 'PSA sync'), ('directory', 'Directory / user sync'), ('import', 'Import'), ('api', 'API')], default='manual', help_text='Where the count comes from.', max_length=20),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='provenance',
            field=models.JSONField(blank=True, default=dict),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='requesterdefaultsite',
            name='contact',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='psa_default_sites', to='assets.contact'),
        ),
        migrations.AlterField(
            model_name='requesterdefaultsite',
            name='user',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='psa_default_sites', to=settings.AUTH_USER_MODEL),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['created_at'], name='psa_ticket_created_at_idx'),
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['closed_at'], name='psa_ticket_closed_at_idx'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RemoveIndex(
            model_name='ticket',
            name='psa_ticket_closed_at_idx',
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(condition=models.Q(('closed_at__isnull', False)), fields=['closed_at'], name='psa_ticket_closed_at_idx'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['assigned_to', 'status', 'closed_at'], name='psa_ticket_assignee_open_idx'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0120_ticket_assignee_open_index').Migration.operations[1],  # RunPython
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['updated_at'], name='psa_ticket_updated_at_idx'),
        ),
        migrations.AddIndex(
            model_name='ticket',
            index=models.Index(fields=['organization', 'status'], name='psa_ticket_org_status_idx'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0121_ticket_updated_and_org_status_indexes').Migration.operations[2],  # RunPython
    ]
