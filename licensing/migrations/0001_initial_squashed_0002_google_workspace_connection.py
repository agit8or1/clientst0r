# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import vault.secret_fields
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('licensing', '0001_initial'), ('licensing', '0002_google_workspace_connection')]

    initial = True

    dependencies = [
        ('assets', '0029_serial_events'),
        ('core', '0131_missing_doc_tickets'),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='SoftwareProduct',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('vendor', models.CharField(max_length=120)),
                    ('name', models.CharField(max_length=255)),
                    ('vendor_sku', models.CharField(blank=True, max_length=120)),
                    ('license_type', models.CharField(choices=[('subscription', 'Subscription'), ('perpetual', 'Perpetual'), ('per_user', 'Per user'), ('per_device', 'Per device'), ('concurrent', 'Concurrent'), ('site', 'Site')], default='subscription', max_length=20)),
                ],
                options={
                    'db_table': 'licensing_product',
                    'ordering': ['vendor', 'name'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('vendor_sku', ''), _negated=True), fields=('vendor', 'vendor_sku'), name='licensing_product_vendor_sku_uniq')],
                },
            ),
            migrations.CreateModel(
                name='LicenseSubscription',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source', models.CharField(choices=[('manual', 'Manual'), ('m365', 'Microsoft 365'), ('pax8', 'Pax8'), ('google_workspace', 'Google Workspace')], default='manual', max_length=20)),
                    ('vendor_subscription_id', models.CharField(blank=True, help_text="The vendor's id for this subscription (unique per source and customer).", max_length=255)),
                    ('quantity_purchased', models.PositiveIntegerField(default=0)),
                    ('vendor_consumed', models.PositiveIntegerField(blank=True, help_text='Units the vendor reports as in use (e.g. Microsoft consumedUnits).', null=True)),
                    ('unit_cost', models.DecimalField(blank=True, decimal_places=4, help_text='What the MSP pays per unit. Internal: requires pricing_view_internal_cost_rates.', max_digits=12, null=True)),
                    ('unit_price', models.DecimalField(blank=True, decimal_places=4, help_text='What the customer pays per unit.', max_digits=12, null=True)),
                    ('currency', models.CharField(default='USD', max_length=3)),
                    ('billing_frequency', models.CharField(choices=[('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('annual', 'Annual'), ('biennial', '2-year'), ('triennial', '3-year'), ('one_time', 'One-time')], default='monthly', max_length=12)),
                    ('term_start', models.DateField(blank=True, null=True)),
                    ('renewal_date', models.DateField(blank=True, db_index=True, null=True)),
                    ('auto_renew', models.BooleanField(default=True)),
                    ('status', models.CharField(choices=[('active', 'Active'), ('trial', 'Trial'), ('pending', 'Pending'), ('suspended', 'Suspended'), ('expired', 'Expired'), ('cancelled', 'Cancelled')], default='active', max_length=12)),
                    ('last_synced_at', models.DateTimeField(blank=True, null=True)),
                    ('sync_error', models.TextField(blank=True)),
                    ('price_book_item_ref', models.CharField(blank=True, max_length=120, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(help_text='The customer the licenses belong to.', on_delete=django.db.models.deletion.CASCADE, related_name='license_subscriptions', to='core.organization')),
                    ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='subscriptions', to='licensing.softwareproduct')),
                ],
                options={
                    'db_table': 'licensing_subscription',
                    'ordering': ['organization__name', 'product__vendor', 'product__name'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='licensing_s_organiz_acd4ee_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('vendor_subscription_id', ''), _negated=True), fields=('organization', 'source', 'vendor_subscription_id'), name='licensing_sub_vendor_id_uniq')],
                },
            ),
            migrations.CreateModel(
                name='ExternalCustomerMap',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('source', models.CharField(choices=[('manual', 'Manual'), ('m365', 'Microsoft 365'), ('pax8', 'Pax8'), ('google_workspace', 'Google Workspace')], max_length=20)),
                    ('external_id', models.CharField(max_length=255)),
                    ('external_name', models.CharField(blank=True, max_length=255)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='license_customer_maps', to='core.organization')),
                ],
                options={
                    'db_table': 'licensing_customer_map',
                    'ordering': ['source', 'external_name'],
                    'constraints': [models.UniqueConstraint(fields=('source', 'external_id'), name='licensing_map_uniq')],
                },
            ),
            migrations.CreateModel(
                name='LicenseAssignment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('assigned_to', models.CharField(help_text='Person, mailbox or device name / sign-in.', max_length=255)),
                    ('assigned_at', models.DateField(default=django.utils.timezone.localdate)),
                    ('external_id', models.CharField(blank=True, help_text="The vendor's id for the assignee (e.g. Entra object id).", max_length=255)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='license_assignments', to='assets.asset')),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='license_assignments', to='assets.contact')),
                    ('subscription', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assignments', to='licensing.licensesubscription')),
                ],
                options={
                    'db_table': 'licensing_assignment',
                    'ordering': ['assigned_to'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('external_id', ''), _negated=True), fields=('subscription', 'external_id'), name='licensing_assignment_external_uniq')],
                },
            ),
            migrations.CreateModel(
                name='LicenseAlertLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('kind', models.CharField(choices=[('renewal', 'Renewal'), ('unused', 'Unused licenses'), ('over_allocated', 'Over-allocated')], max_length=16)),
                    ('key', models.CharField(max_length=64)),
                    ('sent_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('subscription', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alert_log', to='licensing.licensesubscription')),
                ],
                options={
                    'db_table': 'licensing_alert_log',
                    'constraints': [models.UniqueConstraint(fields=('subscription', 'kind', 'key'), name='licensing_alert_uniq')],
                },
            ),
            migrations.CreateModel(
                name='GoogleWorkspaceConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=120)),
                    ('customer_domain', models.CharField(help_text="The customer's primary Workspace domain (or Google customer id).", max_length=255)),
                    ('delegated_admin', models.EmailField(help_text='A Workspace administrator the service account acts as (domain-wide delegation).', max_length=254)),
                    ('product_ids', models.CharField(default='Google-Apps', help_text='Comma-separated Google product ids to read, e.g. Google-Apps, Google-Vault, 101031.', max_length=500)),
                    ('service_account', vault.secret_fields.SealedTextField(blank=True, help_text='The service account JSON key (sealed).')),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_synced_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(help_text='The customer whose Workspace this is.', on_delete=django.db.models.deletion.CASCADE, related_name='google_workspace_connections', to='core.organization')),
                ],
                options={
                    'db_table': 'licensing_google_workspace_connection',
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('organization', 'name'), name='licensing_gws_conn_name_uniq')],
                },
            ),
        ]),
    ]
