# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 1 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('payments', '0001_initial')]

    initial = True

    dependencies = [
        ('core', '0104_dashboard_role_config'),
        ('integrations', '0042_m365_edit_sessions'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='GatewayCustomer',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_customer_id', models.CharField(max_length=120)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='gateway_customers', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='gateway_customers', to='integrations.paymentconnection')),
                ],
                options={
                    'db_table': 'payments_gateway_customers',
                    'constraints': [models.UniqueConstraint(fields=('connection', 'client_org'), name='uniq_gateway_customer_per_client'), models.UniqueConstraint(fields=('connection', 'provider_customer_id'), name='uniq_gateway_customer_provider_id')],
                },
            ),
            migrations.CreateModel(
                name='GatewayEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider', models.CharField(choices=[('stripe', 'Stripe'), ('gocardless', 'GoCardless')], max_length=20)),
                    ('event_id', models.CharField(max_length=120)),
                    ('event_type', models.CharField(blank=True, max_length=120)),
                    ('payload_hash', models.CharField(blank=True, max_length=64)),
                    ('received_at', models.DateTimeField(auto_now_add=True)),
                    ('processed_at', models.DateTimeField(blank=True, null=True)),
                    ('error', models.TextField(blank=True)),
                    ('connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='gateway_events', to='integrations.paymentconnection')),
                ],
                options={
                    'db_table': 'payments_gateway_events',
                    'ordering': ['-received_at'],
                    'constraints': [models.UniqueConstraint(fields=('provider', 'event_id'), name='uniq_gateway_event')],
                },
            ),
            migrations.CreateModel(
                name='GatewaySettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('portal_payments_enabled', models.BooleanField(default=True, help_text='Let billing contacts pay invoices from the customer portal.')),
                    ('autopay_enabled', models.BooleanField(default=False, help_text='Charge the stored, customer-authorized default method when an invoice is due.')),
                    ('autopay_lead_days', models.PositiveSmallIntegerField(default=0, help_text='Charge this many days before the due date (0 = on the due date).')),
                    ('autopay_max_attempts', models.PositiveSmallIntegerField(default=3, help_text='Attempts per invoice due date, including the first.')),
                    ('autopay_retry_days', models.CharField(default='3,5,7', help_text='Days to wait before each retry, comma separated (the last value repeats).', max_length=60)),
                    ('failure_notify_email', models.CharField(blank=True, help_text="Who to e-mail when autopay gives up on an invoice (comma separated). Blank: superusers and the customer's administrators.", max_length=500)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('connection', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='gateway_settings', to='integrations.paymentconnection')),
                ],
                options={
                    'db_table': 'payments_gateway_settings',
                },
            ),
            migrations.CreateModel(
                name='PaymentAttempt',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider', models.CharField(choices=[('stripe', 'Stripe'), ('gocardless', 'GoCardless')], max_length=20)),
                    ('kind', models.CharField(choices=[('checkout', 'Customer checkout'), ('autopay', 'Autopay'), ('staff', 'Staff-initiated charge')], default='checkout', max_length=20)),
                    ('amount', models.DecimalField(decimal_places=2, max_digits=12)),
                    ('currency', models.CharField(default='USD', max_length=8)),
                    ('idempotency_key', models.CharField(max_length=120, unique=True)),
                    ('provider_object_id', models.CharField(blank=True, db_index=True, help_text='Stripe PaymentIntent id (pi_...) or GoCardless payment id (PM...).', max_length=120)),
                    ('provider_session_id', models.CharField(blank=True, db_index=True, help_text='Stripe Checkout Session id or GoCardless billing request id.', max_length=120)),
                    ('provider_status', models.CharField(blank=True, max_length=40)),
                    ('status', models.CharField(choices=[('created', 'Created'), ('requires_action', 'Waiting for the customer'), ('processing', 'Processing'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('canceled', 'Canceled')], default='created', max_length=20)),
                    ('failure_code', models.CharField(blank=True, max_length=80)),
                    ('failure_message', models.TextField(blank=True)),
                    ('amount_received', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                    ('fee_amount', models.DecimalField(blank=True, decimal_places=2, help_text='Processing fee charged by the provider (separate from the payment).', max_digits=12, null=True)),
                    ('net_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                    ('save_for_autopay', models.BooleanField(default=False)),
                    ('autopay_cycle', models.CharField(blank=True, help_text='Autopay: the invoice due date this attempt belongs to.', max_length=20)),
                    ('attempt_number', models.PositiveSmallIntegerField(default=1)),
                    ('next_retry_at', models.DateTimeField(blank=True, null=True)),
                    ('final_failure_notified_at', models.DateTimeField(blank=True, null=True)),
                    ('accounting_post_status', models.CharField(choices=[('not_required', 'Not required'), ('pending', 'Waiting for accounting'), ('posted', 'Posted to accounting'), ('failed', 'Posting failed')], db_index=True, default='not_required', max_length=20)),
                    ('accounting_posted_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('settled_at', models.DateTimeField(blank=True, null=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_attempts', to='integrations.paymentconnection')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('invoice', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_attempts', to='psa.invoice')),
                    ('local_payment', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='gateway_attempt', to='psa.payment')),
                    ('payment_method', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='attempts', to='payments.storedpaymentmethod')),
                ],
                options={
                    'db_table': 'payments_attempts',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['invoice', 'status'], name='payments_at_invoice_7b52f9_idx'), models.Index(fields=['client_org', '-created_at'], name='payments_at_client__91ec35_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('kind', 'autopay')), fields=('invoice', 'autopay_cycle', 'attempt_number'), name='uniq_autopay_attempt_per_cycle')],
                },
            ),
            migrations.CreateModel(
                name='Dispute',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_dispute_id', models.CharField(max_length=120)),
                    ('amount', models.DecimalField(decimal_places=2, max_digits=12)),
                    ('currency', models.CharField(default='USD', max_length=8)),
                    ('reason', models.CharField(blank=True, max_length=120)),
                    ('provider_status', models.CharField(blank=True, max_length=40)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('won', 'Won'), ('lost', 'Lost')], default='open', max_length=20)),
                    ('evidence_due_by', models.DateTimeField(blank=True, null=True)),
                    ('accounting_post_status', models.CharField(choices=[('not_required', 'Not required'), ('pending', 'Waiting for accounting'), ('posted', 'Posted to accounting'), ('failed', 'Posting failed')], db_index=True, default='not_required', max_length=20)),
                    ('accounting_posted_at', models.DateTimeField(blank=True, null=True)),
                    ('opened_at', models.DateTimeField(auto_now_add=True)),
                    ('closed_at', models.DateTimeField(blank=True, null=True)),
                    ('local_payment', models.OneToOneField(blank=True, help_text='The negative psa.Payment row written when the dispute is lost.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='gateway_dispute', to='psa.payment')),
                    ('attempt', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='disputes', to='payments.paymentattempt')),
                ],
                options={
                    'db_table': 'payments_disputes',
                    'ordering': ['-opened_at'],
                    'constraints': [models.UniqueConstraint(fields=('provider_dispute_id',), name='uniq_provider_dispute_id')],
                },
            ),
            migrations.CreateModel(
                name='Refund',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('amount', models.DecimalField(decimal_places=2, max_digits=12)),
                    ('currency', models.CharField(default='USD', max_length=8)),
                    ('reason', models.CharField(blank=True, max_length=300)),
                    ('idempotency_key', models.CharField(max_length=120, unique=True)),
                    ('provider_refund_id', models.CharField(blank=True, max_length=120)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('canceled', 'Canceled')], default='pending', max_length=20)),
                    ('failure_message', models.TextField(blank=True)),
                    ('accounting_post_status', models.CharField(choices=[('not_required', 'Not required'), ('pending', 'Waiting for accounting'), ('posted', 'Posted to accounting'), ('failed', 'Posting failed')], db_index=True, default='not_required', max_length=20)),
                    ('accounting_posted_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('settled_at', models.DateTimeField(blank=True, null=True)),
                    ('attempt', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='refunds', to='payments.paymentattempt')),
                    ('local_payment', models.OneToOneField(blank=True, help_text='The negative psa.Payment row that takes the refund off the invoice.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='gateway_refund', to='psa.payment')),
                    ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'payments_refunds',
                    'ordering': ['-created_at'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('provider_refund_id__gt', '')), fields=('provider_refund_id',), name='uniq_provider_refund_id')],
                },
            ),
            migrations.CreateModel(
                name='StoredPaymentMethod',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_method_id', models.CharField(help_text='Stripe PaymentMethod id (pm_...) or GoCardless mandate id (MD...).', max_length=120)),
                    ('mandate_id', models.CharField(blank=True, max_length=120)),
                    ('method_type', models.CharField(choices=[('card', 'Card'), ('us_bank_account', 'US bank account (ACH)'), ('sepa_debit', 'SEPA Direct Debit'), ('bacs_debit', 'Bacs Direct Debit'), ('direct_debit', 'Direct Debit mandate'), ('other', 'Other')], default='card', max_length=30)),
                    ('brand', models.CharField(blank=True, max_length=40)),
                    ('last4', models.CharField(blank=True, max_length=4)),
                    ('exp_month', models.PositiveSmallIntegerField(blank=True, null=True)),
                    ('exp_year', models.PositiveSmallIntegerField(blank=True, null=True)),
                    ('bank_name', models.CharField(blank=True, max_length=120)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('active', 'Active'), ('inactive', 'Inactive'), ('detached', 'Removed')], default='active', max_length=20)),
                    ('is_default', models.BooleanField(default=False)),
                    ('authorized_for_autopay', models.BooleanField(default=False)),
                    ('autopay_authorized_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('autopay_authorized_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='stored_payment_methods', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='stored_methods', to='integrations.paymentconnection')),
                    ('gateway_customer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='methods', to='payments.gatewaycustomer')),
                ],
                options={
                    'db_table': 'payments_stored_methods',
                    'ordering': ['-is_default', '-created_at'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'provider_method_id'), name='uniq_stored_method_per_connection')],
                },
            ),
            migrations.CreateModel(
                name='SetupRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider_reference', models.CharField(blank=True, help_text='Checkout Session id or billing request id.', max_length=120)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('completed', 'Completed'), ('expired', 'Expired'), ('failed', 'Failed')], default='open', max_length=20)),
                    ('autopay_requested', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='setup_requests', to='integrations.paymentconnection')),
                    ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('payment_method', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='payments.storedpaymentmethod')),
                ],
                options={
                    'db_table': 'payments_setup_requests',
                    'constraints': [models.UniqueConstraint(condition=models.Q(('provider_reference__gt', '')), fields=('connection', 'provider_reference'), name='uniq_setup_request_reference')],
                },
            ),
        ]),
    ]
