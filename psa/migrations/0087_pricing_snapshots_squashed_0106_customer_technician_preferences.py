# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 20 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('psa', '0087_pricing_snapshots'), ('psa', '0088_workflow_charge_once'), ('psa', '0089_ticket_reminders'), ('psa', '0090_workflow_rule_runs'), ('psa', '0091_prepaid_ledger'), ('psa', '0092_prepaid_ledger_opening'), ('psa', '0093_billing_cutover'), ('psa', '0094_coverage_forecast_label'), ('psa', '0095_ticket_time_charges'), ('psa', '0096_billing_queue_102'), ('psa', '0097_consolidated_invoices_billing_settings'), ('psa', '0098_customer_followup'), ('psa', '0099_contract_terms_esign_doc_views'), ('psa', '0100_invoice_presentation'), ('psa', '0101_document_view_notices'), ('psa', '0102_quote_recipient_links'), ('psa', '0103_invoice_view_links'), ('psa', '0104_contract_source_quote'), ('psa', '0105_ticket_appointments'), ('psa', '0106_customer_technician_preferences')]

    dependencies = [
        ('core', '0128_systemsetting_portal_health'),
        ('inventory', '0004_ticket_time_charges'),
        ('pricing', '0001_initial'),
        ('psa', '0086_invoice_contract_period_key'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='contractbundleitem',
            name='list_price_snapshot',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Price book list price when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='contractbundleitem',
            name='price_book_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_lines', to='pricing.pricebookitem'),
        ),
        migrations.AddField(
            model_name='contractbundleitem',
            name='price_resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='contractbundleitem',
            name='price_source',
            field=models.CharField(blank=True, default='', help_text='How the price was resolved, e.g. pricing:price_book.', max_length=40),
        ),
        migrations.AddField(
            model_name='contractbundleitem',
            name='unit_cost',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Internal unit cost when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='list_price_snapshot',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Price book list price when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='price_book_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_lines', to='pricing.pricebookitem'),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='price_resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='price_source',
            field=models.CharField(blank=True, default='', help_text='How the price was resolved, e.g. pricing:price_book.', max_length=40),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='unit_cost',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Internal unit cost when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='quotelineitem',
            name='list_price_snapshot',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Price book list price when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='quotelineitem',
            name='price_book_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_lines', to='pricing.pricebookitem'),
        ),
        migrations.AddField(
            model_name='quotelineitem',
            name='price_resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quotelineitem',
            name='price_source',
            field=models.CharField(blank=True, default='', help_text='How the price was resolved, e.g. pricing:price_book.', max_length=40),
        ),
        migrations.AddField(
            model_name='quotelineitem',
            name='unit_cost',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Internal unit cost when the line was priced (snapshot).', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='bill_rate_snapshot',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Hourly bill rate resolved when the entry was created.', max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='contract',
            field=models.ForeignKey(blank=True, help_text='Contract in force when the entry was created (snapshot).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rated_time_entries', to='psa.contract'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='cost_rate_snapshot',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Loaded cost per hour when the entry was created. NULL = unknown.', max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='included_vs_overage',
            field=models.CharField(blank=True, choices=[('', 'Not evaluated'), ('included', 'Included in allowance'), ('overage', 'Overage'), ('partial', 'Partly included'), ('flat_fee', 'Covered by flat fee'), ('no_contract', 'No contract'), ('non_billable', 'Non-billable')], default='', max_length=20),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='labor_role',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='time_entries', to='pricing.laborrole'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rate_card_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='time_entries', to='pricing.ratecardline'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rate_missing',
            field=models.BooleanField(blank=True, help_text='True = billable time with no resolvable bill rate. NULL = not rated.', null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rate_missing_reason',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='rate_type',
            field=models.CharField(blank=True, choices=[('standard', 'Standard'), ('after_hours', 'After hours'), ('weekend', 'Weekend'), ('holiday', 'Holiday'), ('emergency', 'Emergency'), ('onsite', 'Onsite'), ('remote', 'Remote'), ('travel', 'Travel'), ('project', 'Project'), ('consulting', 'Consulting'), ('fixed', 'Fixed'), ('minimum_charge', 'Minimum charge')], default='', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='WorkflowCharge',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('charge', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.charge')),
                    ('rule', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='charges_made', to='psa.workflowrule')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='workflow_charges', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_workflow_charges',
                    'constraints': [models.UniqueConstraint(fields=('rule', 'ticket'), name='psa_workflow_charge_once')],
                },
            ),
            migrations.CreateModel(
                name='TicketReminder',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('remind_at', models.DateTimeField(db_index=True)),
                    ('note', models.CharField(blank=True, max_length=200)),
                    ('fired_at', models.DateTimeField(blank=True, null=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='reminders', to='psa.ticket')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_ticket_reminders', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_ticket_reminders',
                    'ordering': ['remind_at', 'pk'],
                    'indexes': [models.Index(fields=['user', 'completed_at', 'remind_at'], name='psa_ticket__user_id_fd8ac5_idx')],
                },
            ),
            migrations.CreateModel(
                name='WorkflowRuleRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('rule_name', models.CharField(blank=True, max_length=200)),
                    ('rule_fingerprint', models.CharField(blank=True, help_text="Hash of the rule's definition when it ran.", max_length=16)),
                    ('branch', models.CharField(default='then', max_length=8)),
                    ('ticket_number', models.CharField(blank=True, max_length=32)),
                    ('trigger', models.CharField(blank=True, max_length=30)),
                    ('actor_label', models.CharField(choices=[('user', 'User'), ('system', 'System'), ('scheduler', 'Scheduler')], default='system', max_length=12)),
                    ('via_rule_name', models.CharField(blank=True, max_length=200)),
                    ('started_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('duration_ms', models.PositiveIntegerField(default=0)),
                    ('outcome', models.CharField(choices=[('ok', 'Completed'), ('partial', 'Completed with refused steps'), ('error', 'Failed'), ('loop_guard', 'Stopped by the loop guard'), ('budget', 'Stopped by the action budget')], default='ok', max_length=12)),
                    ('message', models.TextField(blank=True)),
                    ('actions', models.JSONField(blank=True, default=list)),
                    ('reentry_blocked', models.PositiveIntegerField(default=0)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('rule', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='runs', to='psa.workflowrule')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='workflow_runs', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_workflow_rule_runs',
                    'ordering': ['-started_at', '-id'],
                    'indexes': [models.Index(fields=['rule', '-started_at'], name='psa_wfrun_rule_started'), models.Index(fields=['started_at'], name='psa_wfrun_started')],
                },
            ),
            migrations.CreateModel(
                name='PrepaidBlock',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('allowance', 'Contract allowance'), ('cycle', 'Billing-cycle allowance'), ('rollover', 'Rolled-over hours'), ('purchase', 'Additional block')], max_length=20)),
                    ('label', models.CharField(blank=True, max_length=200)),
                    ('starts_on', models.DateField()),
                    ('expires_on', models.DateField(blank=True, help_text='Blank = does not expire.', null=True)),
                    ('key', models.CharField(help_text='Idempotency key.', max_length=160, unique=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='prepaid_blocks', to='psa.contract')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('source_invoice', models.ForeignKey(blank=True, help_text='Invoice that billed this block (the purchase is the revenue, once).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.invoice')),
                ],
                options={
                    'db_table': 'psa_prepaid_blocks',
                    'ordering': ['contract_id', 'starts_on', 'pk'],
                    'indexes': [models.Index(fields=['contract', 'starts_on'], name='psa_prepaid_contrac_aa6631_idx')],
                },
            ),
            migrations.CreateModel(
                name='PrepaidLedgerAccount',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('mode', models.CharField(choices=[('window', 'Contract window'), ('cycle', 'Each billing cycle')], default='window', max_length=10)),
                    ('revision', models.PositiveIntegerField(default=0)),
                    ('cached_remaining_hours', models.DecimalField(blank=True, decimal_places=6, max_digits=14, null=True)),
                    ('low_since', models.DateField(blank=True, help_text='When the balance fell to the low-balance threshold.', null=True)),
                    ('migrated_at', models.DateTimeField(blank=True, help_text='Opened from the pre-ledger hour counter (upgrade).', null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('contract', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='prepaid_account', to='psa.contract')),
                ],
                options={
                    'db_table': 'psa_prepaid_ledger_accounts',
                },
            ),
            migrations.CreateModel(
                name='PrepaidPosting',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('purchase', 'Purchase'), ('consumption', 'Consumption'), ('overage', 'Overage'), ('expiry', 'Expiry'), ('reversal', 'Reversal'), ('adjustment', 'Manual adjustment')], max_length=20)),
                    ('status', models.CharField(choices=[('posted', 'Posted'), ('migrated', 'Opening balance from the upgrade')], default='posted', max_length=10)),
                    ('hours', models.DecimalField(decimal_places=6, max_digits=14)),
                    ('effective_date', models.DateField(help_text='Work date for time; posting date otherwise.')),
                    ('time_entry_ref', models.PositiveIntegerField(blank=True, db_index=True, help_text='Time entry id, kept after the entry is deleted.', null=True)),
                    ('allocation', models.PositiveIntegerField(default=0, help_text='Which allocation of the time entry (1, 2, ... after each re-allocation).')),
                    ('reason', models.TextField(blank=True)),
                    ('idempotency_key', models.CharField(max_length=160, unique=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('block', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='postings', to='psa.prepaidblock')),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='prepaid_postings', to='psa.contract')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('reverses', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='reversed_by', to='psa.prepaidposting')),
                    ('time_entry', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='prepaid_postings', to='psa.tickettimeentry')),
                ],
                options={
                    'db_table': 'psa_prepaid_postings',
                    'ordering': ['created_at', 'pk'],
                    'indexes': [models.Index(fields=['contract', 'block'], name='psa_prepaid_contrac_5cfaa1_idx'), models.Index(fields=['time_entry_ref', 'allocation'], name='psa_prepaid_time_en_402b0b_idx')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='contract',
            name='allow_negative_balance',
            field=models.BooleanField(default=False, help_text='Let approved time take the prepaid balance below zero instead of becoming overage.'),
        ),
        migrations.AddField(
            model_name='contract',
            name='billing_priority',
            field=models.SmallIntegerField(default=0, help_text='When several agreements of a customer cover the same time, the highest priority wins. Equal priorities need a person to choose (the time is not counted until then).'),
        ),
        migrations.AddField(
            model_name='contract',
            name='low_balance_threshold_hours',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Warn when the prepaid balance falls to this many hours. Blank = 20% of the hours purchased.', max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='billing_contract',
            field=models.ForeignKey(blank=True, help_text='Agreement this entry is billed against (set on approval).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='billed_time_entries', to='psa.contract'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='billing_contract_chosen',
            field=models.BooleanField(default=False, help_text='True when a person chose billing_contract; the resolver then uses it.'),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='billing_resolution',
            field=models.CharField(blank=True, choices=[('', 'Not evaluated'), ('prepaid', 'Prepaid hours'), ('partial', 'Partly prepaid, rest overage'), ('overage', 'Overage (no prepaid hours left)'), ('covered', 'Covered by the agreement fee'), ('chargeable', 'Chargeable'), ('non_billable', 'Non-billable'), ('needs_choice', 'Needs an agreement choice'), ('no_agreement', 'No agreement'), ('released', 'Released (not approved)')], default='', max_length=20),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='billing_resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0092_prepaid_ledger_opening').Migration.operations[0],  # RunPython
        migrations.CreateModel(
            name='BillingEngineSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('ticket_pricing_from', models.DateTimeField(blank=True, help_text='Ticket time worked before this is invoiced the old way (no back-billing).', null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'psa_billing_engine_settings',
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='invoicelineitem',
            name='source',
            field=models.CharField(choices=[('manual', 'Manual'), ('time', 'Time Entry'), ('expense', 'Expense'), ('quote_line', 'Quote Line'), ('contract', 'Contract Period'), ('fee', 'Billing-rule fee')], default='manual', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0093_billing_cutover').Migration.operations[2],  # RunPython
        migrations.AlterField(
            model_name='tickettimeentry',
            name='included_vs_overage',
            field=models.CharField(blank=True, choices=[('', 'Not evaluated'), ('included', 'Forecast: within allowance'), ('overage', 'Forecast: overage'), ('partial', 'Forecast: partly within allowance'), ('flat_fee', 'Covered by flat fee'), ('no_contract', 'No contract'), ('non_billable', 'Non-billable')], default='', help_text='Forecast when the entry was created, not a deduction: prepaid hours are used on approval (see the prepaid-hour ledger).', max_length=20),
        ),
        migrations.AddField(
            model_name='ticket',
            name='billing_status',
            field=models.CharField(blank=True, choices=[('', 'Not sent to billing'), ('ready', 'Sent to billing'), ('review', 'Needs billing review'), ('invoiced', 'Invoiced')], db_index=True, default='', max_length=20),
        ),
        migrations.AddField(
            model_name='ticket',
            name='billing_status_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticket',
            name='billing_status_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='ticket',
            name='billing_status_note',
            field=models.CharField(blank=True, default='', max_length=500),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='inventory_consumed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='inventory_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_items', to='inventory.inventoryitem'),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='inventory_reserved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='inventory_state',
            field=models.CharField(blank=True, choices=[('', 'No stock'), ('reserved', 'Reserved'), ('consumed', 'Used (deducted from stock)'), ('released', 'Reservation released'), ('returned', 'Returned to stock')], default='', max_length=20),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='is_credit',
            field=models.BooleanField(default=False, help_text='A credit to the customer: billed as a negative line.'),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='is_taxable',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='price_book_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='ticket_items', to='pricing.pricebookitem'),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='price_source',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='quantity',
            field=models.DecimalField(decimal_places=2, default=1, max_digits=10),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='serial_number',
            field=models.CharField(blank=True, default='', max_length=120),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='sku',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='unit_cost',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Internal cost per unit when added. Blank = unknown.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='ticketexpense',
            name='unit_price',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Sell price per unit. Blank = an expense billed at its amount.', max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='tickettimeentry',
            name='classification',
            field=models.CharField(blank=True, choices=[('', 'Not classified (billable flag decides)'), ('billable', 'Billable'), ('covered', 'Covered by agreement'), ('non_billable', 'Non-billable'), ('warranty', 'Warranty'), ('goodwill', 'Goodwill'), ('awaiting', 'Awaiting classification')], default='', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='ticketexpense',
            name='category',
            field=models.CharField(choices=[('mileage', 'Mileage / Travel'), ('parts', 'Parts'), ('hardware', 'Hardware'), ('software', 'Software / License'), ('license', 'License'), ('materials', 'Materials'), ('subcontractor', 'Third-party service / subcontractor'), ('shipping', 'Shipping'), ('credit', 'Credit'), ('other', 'Other')], default='other', max_length=20),
        ),
        migrations.AlterField(
            model_name='tickettimeentry',
            name='billing_resolution',
            field=models.CharField(blank=True, choices=[('', 'Not evaluated'), ('prepaid', 'Prepaid hours'), ('partial', 'Partly prepaid, rest overage'), ('overage', 'Overage (no prepaid hours left)'), ('covered', 'Covered by the agreement fee'), ('chargeable', 'Chargeable'), ('non_billable', 'Non-billable'), ('needs_choice', 'Needs an agreement choice'), ('needs_classification', 'Needs classification'), ('no_agreement', 'No agreement'), ('released', 'Released (not approved)')], default='', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='BillingQueueDecision',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('time', 'Time entry'), ('expense', 'Item / expense'), ('fee', 'Billing-rule fee'), ('charge', 'Account charge'), ('milestone', 'Project milestone')], max_length=20)),
                    ('source_id', models.CharField(max_length=80)),
                    ('state', models.CharField(choices=[('approved', 'Approved'), ('held', 'On hold'), ('excluded', 'Excluded')], max_length=10)),
                    ('reason', models.CharField(blank=True, default='', max_length=500)),
                    ('hold_until', models.DateField(blank=True, null=True)),
                    ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_billing_decisions', to='core.organization')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='billing_decisions', to='psa.ticket')),
                ],
                options={
                    'db_table': 'psa_billing_queue_decisions',
                    'indexes': [models.Index(fields=['client_org', 'state'], name='psa_billing_client__1bf8cb_idx')],
                    'constraints': [models.UniqueConstraint(fields=('source', 'source_id'), name='psa_billing_decision_once')],
                },
            ),
            migrations.CreateModel(
                name='CustomerBillingLock',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('revision', models.PositiveIntegerField(default=0)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='psa_billing_lock', to='core.organization')),
                ],
                options={
                    'db_table': 'psa_customer_billing_locks',
                },
            ),
            migrations.CreateModel(
                name='BillingSettingOverride',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope_key', models.CharField(editable=False, max_length=40, unique=True)),
                    ('invoice_approval_threshold_total', models.DecimalField(blank=True, decimal_places=2, help_text='Blank inherits. 0 = no total threshold for this customer / contract.', max_digits=12, null=True)),
                    ('invoice_approval_overage_pct', models.PositiveIntegerField(blank=True, help_text='Blank inherits. 0 = disabled.', null=True)),
                    ('late_fee_pct', models.DecimalField(blank=True, decimal_places=2, help_text='Blank inherits. 0 = no late fee.', max_digits=5, null=True)),
                    ('late_fee_min_days_overdue', models.PositiveIntegerField(blank=True, help_text='Blank inherits.', null=True)),
                    ('note', models.CharField(blank=True, default='', max_length=300)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_billing_overrides', to='core.organization')),
                    ('contract', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='billing_overrides', to='psa.contract')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('invoice_presentation', models.CharField(blank=True, help_text='Blank inherits the invoice layout.', max_length=20, null=True)),
                ],
                options={
                    'db_table': 'psa_billing_setting_overrides',
                    'ordering': ['client_org__name', 'contract__name', 'pk'],
                },
            ),
            migrations.CreateModel(
                name='FollowUpPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('enabled', models.BooleanField(default=False)),
                    ('business_days', models.BooleanField(default=False, help_text='Count weekdays only (Saturday and Sunday are skipped).')),
                    ('first_after_days', models.PositiveSmallIntegerField(default=3, help_text='Send the first follow-up after this many days waiting on the customer.')),
                    ('second_after_days', models.PositiveSmallIntegerField(default=2, help_text='Send a second reminder this many days after the first. 0 = no second reminder.')),
                    ('close_after_days', models.PositiveSmallIntegerField(default=7, help_text='Close after this many days in total without a reply. 0 = never close.')),
                    ('followup_message', models.TextField(blank=True, default='Hello,\n\nWe are still waiting to hear back from you about ticket {ticket_number} ({subject}). Please reply to this message when you have a moment so we can keep working on it.\n\nIf we do not hear from you, the ticket will be closed automatically after {close_days} days without a reply. You can reply at any time to reopen it.')),
                    ('closure_message', models.TextField(blank=True, default='Hello,\n\nWe have not heard back about ticket {ticket_number} ({subject}) for {days} days, so we have closed it. If you still need help, just reply to this message and it will be reopened.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('closing_status', models.ForeignKey(blank=True, help_text='Status used to close. Blank = the Closed status.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketstatus')),
                ],
                options={
                    'db_table': 'psa_followup_policy',
                },
            ),
            migrations.CreateModel(
                name='DocumentView',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('doc_type', models.CharField(choices=[('quote', 'Quote'), ('invoice', 'Invoice')], max_length=10)),
                    ('object_id', models.PositiveIntegerField()),
                    ('viewer_key', models.CharField(help_text='"link" or "user:<id>"', max_length=80)),
                    ('viewer_label', models.CharField(blank=True, max_length=255)),
                    ('first_viewed_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_viewed_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('view_count', models.PositiveIntegerField(default=1)),
                    ('last_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('last_user_agent', models.CharField(blank=True, max_length=400)),
                    ('last_nonce', models.CharField(blank=True, editable=False, help_text='The last counted page load, so a repeated beacon counts once.', max_length=32)),
                    ('client_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('viewer_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_document_views',
                    'ordering': ['-last_viewed_at'],
                    'indexes': [models.Index(fields=['doc_type', 'object_id'], name='psa_documen_doc_typ_887d7d_idx')],
                    'constraints': [models.UniqueConstraint(fields=('doc_type', 'object_id', 'viewer_key'), name='psa_docview_unique_viewer')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='charge',
            name='adjustment_reason',
            field=models.CharField(blank=True, default='', max_length=500),
        ),
        migrations.AddField(
            model_name='charge',
            name='ticket',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='billing_adjustments', to='psa.ticket'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='invoicelineitem',
            name='source',
            field=models.CharField(choices=[('manual', 'Manual'), ('time', 'Time Entry'), ('expense', 'Expense'), ('quote_line', 'Quote Line'), ('contract', 'Contract Period'), ('fee', 'Billing-rule fee'), ('charge', 'Account charge')], default='manual', max_length=20),
        ),
        migrations.AddConstraint(
            model_name='invoicelineitem',
            constraint=models.UniqueConstraint(condition=models.Q(('source', 'charge')), fields=('invoice', 'source', 'source_id'), name='psa_invoice_line_charge_once'),
        ),
        migrations.AddField(
            model_name='invoicelineitem',
            name='ticket',
            field=models.ForeignKey(blank=True, help_text='Ticket this line bills, on a consolidated invoice.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='consolidated_invoice_lines', to='psa.ticket'),
        ),
        migrations.AddField(
            model_name='clientpsasettings',
            name='followup_override',
            field=models.CharField(choices=[('inherit', 'Follow the install-wide setting'), ('on', 'Always follow up and close'), ('off', 'Never follow up or close')], default='inherit', max_length=8),
        ),
        migrations.AddField(
            model_name='ticket',
            name='followup_first_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticket',
            name='followup_paused',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='ticket',
            name='followup_second_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ticket',
            name='followup_wait_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='contract',
            name='legacy_terms_hash',
            field=models.CharField(blank=True, editable=False, help_text='Set once by the upgrade for contracts that existed before e-signatures were required: a fingerprint of their commercial terms then. They keep billing as before while those terms are unchanged.', max_length=64),
        ),
        migrations.AddField(
            model_name='contract',
            name='notice_period_days',
            field=models.PositiveSmallIntegerField(blank=True, help_text='Days of written notice either party gives to end the contract.', null=True),
        ),
        migrations.AddField(
            model_name='contract',
            name='term_months',
            field=models.PositiveSmallIntegerField(blank=True, help_text='Length of the term in months (blank for month-to-month).', null=True),
        ),
        migrations.AddField(
            model_name='contract',
            name='term_type',
            field=models.CharField(choices=[('month_to_month', 'Month-to-month'), ('annual', 'Annual (12 months)'), ('multi_year', 'Multi-year'), ('fixed', 'Custom fixed term')], default='month_to_month', help_text="Month-to-month, annual, multi-year or a custom fixed term. Anything but month-to-month needs the customer's e-signature before the contract is activated or billed.", max_length=20),
        ),
        migrations.AddField(
            model_name='invoice',
            name='first_viewed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='invoice',
            name='last_viewed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='invoice',
            name='view_count',
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name='quote',
            name='first_viewed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='quote',
            name='last_viewed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='quote',
            name='view_count',
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('psa', '0099_contract_terms_esign_doc_views').Migration.operations[11],  # RunPython
        migrations.AddField(
            model_name='invoice',
            name='presentation',
            field=models.CharField(blank=True, choices=[('', 'Default'), ('itemized', 'Itemized'), ('by_ticket', 'Grouped by ticket'), ('monthly', 'Monthly summary'), ('service_report', 'Summary + service report')], default='', max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DocumentViewNotice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('doc_type', models.CharField(choices=[('quote', 'Quote'), ('invoice', 'Invoice')], max_length=10)),
                    ('object_id', models.PositiveIntegerField()),
                    ('number', models.CharField(blank=True, max_length=50)),
                    ('title', models.CharField(blank=True, max_length=255)),
                    ('client_name', models.CharField(blank=True, max_length=255)),
                    ('viewer_label', models.CharField(blank=True, max_length=255)),
                    ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('read_at', models.DateTimeField(blank=True, null=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='doc_view_notices', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_document_view_notices',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['user', 'read_at'], name='psa_documen_user_id_73ba1f_idx')],
                },
            ),
            migrations.CreateModel(
                name='QuoteRecipientLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('token_hash', models.CharField(editable=False, max_length=64, unique=True)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('quote', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recipient_links', to='psa.quote')),
                ],
                options={
                    'db_table': 'psa_quote_recipient_links',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='InvoiceViewLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('token_hash', models.CharField(editable=False, max_length=64, unique=True)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('expires_at', models.DateTimeField()),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('invoice', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='view_links', to='psa.invoice')),
                ],
                options={
                    'db_table': 'psa_invoice_view_links',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='TicketAppointment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('start', models.DateTimeField()),
                    ('end', models.DateTimeField()),
                    ('mode', models.CharField(choices=[('remote', 'Remote'), ('onsite', 'Onsite')], default='remote', max_length=10)),
                    ('notes', models.TextField(blank=True, help_text='Dispatch notes for the technician', max_length=2000)),
                    ('status', models.CharField(choices=[('scheduled', 'Scheduled'), ('completed', 'Completed'), ('cancelled', 'Returned to the queue')], default='scheduled', max_length=12)),
                    ('version', models.PositiveIntegerField(default=1)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='psa_ticket_appointments', to='core.organization')),
                    ('site', models.ForeignKey(blank=True, help_text='Where an onsite visit takes place', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='psa_ticket_appointments', to='locations.location')),
                    ('technician', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='psa_ticket_appointments', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='appointments', to='psa.ticket')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_ticket_appointments',
                    'ordering': ['start'],
                    'indexes': [models.Index(fields=['technician', 'start'], name='psa_ticket__technic_ca58c0_idx'), models.Index(fields=['start', 'end'], name='psa_ticket__start_c49e56_idx'), models.Index(fields=['ticket', 'status'], name='psa_ticket__ticket__5521c8_idx'), models.Index(fields=['updated_at'], name='psa_ticket__updated_a4dbf8_idx')],
                    'constraints': [models.CheckConstraint(condition=models.Q(('end__gt', models.F('start'))), name='psa_appt_end_after_start')],
                },
            ),
            migrations.CreateModel(
                name='CustomerTechnicianPreference',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('preferred', 'Preferred'), ('avoid', 'Avoid')], max_length=10)),
                    ('note', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='technician_preferences', to='core.organization')),
                    ('technician', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='customer_preferences', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'psa_customer_technician_preferences',
                    'constraints': [models.UniqueConstraint(fields=('organization', 'technician'), name='psa_cust_tech_pref_unique')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='quotesignature',
            name='recipient_link',
            field=models.ForeignKey(blank=True, help_text='The per-recipient link the signature came through; blank for the shared sign link.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.quoterecipientlink'),
        ),
        migrations.AddField(
            model_name='contract',
            name='source_quote',
            field=models.ForeignKey(blank=True, help_text='Accepted quote this contract was created from, if any.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='billing_contracts', to='psa.quote'),
        ),
    ]
