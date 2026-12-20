# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.core.validators
import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('tax', '0001_initial'), ('tax', '0002_brand_name')]

    initial = True

    dependencies = [
        ('core', '0104_dashboard_role_config'),
        ('integrations', '0042_m365_edit_sessions'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='CustomerTaxExemption',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('reason', models.CharField(choices=[('resale', 'Resale'), ('government', 'Government'), ('nonprofit', 'Nonprofit / charitable'), ('education', 'Education'), ('religious', 'Religious'), ('other', 'Other')], max_length=20)),
                    ('certificate_number', models.CharField(max_length=100)),
                    ('jurisdictions', models.JSONField(blank=True, default=list, help_text='Regions covered, e.g. ["US-CA"]. Empty: everywhere.')),
                    ('valid_from', models.DateField(blank=True, null=True)),
                    ('valid_to', models.DateField(blank=True, null=True)),
                    ('verified_at', models.DateTimeField(blank=True, null=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.TextField(blank=True)),
                    ('certificate', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='files.attachment')),
                    ('client', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tax_exemptions', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('verified_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tax_customer_exemptions',
                    'ordering': ['-valid_to', '-created_at'],
                },
            ),
            migrations.CreateModel(
                name='TaxCategory',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('code', models.SlugField()),
                    ('name', models.CharField(max_length=120)),
                    ('kind', models.CharField(choices=[('goods', 'Goods / hardware'), ('service', 'Services'), ('labor', 'Labor'), ('software', 'Software / subscriptions'), ('shipping', 'Shipping'), ('other', 'Other')], default='goods', max_length=20)),
                    ('taxable', models.BooleanField(default=True, help_text='Default taxability (labor and shipping follow the settings instead).')),
                    ('is_default', models.BooleanField(default=False, help_text='Used for lines with no category.')),
                    ('avalara_tax_code', models.CharField(blank=True, max_length=50)),
                    ('taxjar_product_tax_code', models.CharField(blank=True, max_length=50)),
                    ('qbo_tax_code_id', models.CharField(blank=True, help_text='QuickBooks Online TaxCode Id', max_length=50)),
                    ('xero_tax_type', models.CharField(blank=True, help_text='Xero TaxType, e.g. OUTPUT', max_length=50)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tax_categories', to='core.organization')),
                ],
                options={
                    'db_table': 'tax_categories',
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('organization', 'code'), name='tax_category_code_per_org')],
                },
            ),
            migrations.CreateModel(
                name='ManualTaxRate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text='Shown in the jurisdiction breakdown', max_length=120)),
                    ('country', models.CharField(default='US', max_length=2)),
                    ('state', models.CharField(blank=True, help_text='State / region code, e.g. CA', max_length=50)),
                    ('county', models.CharField(blank=True, max_length=100)),
                    ('city', models.CharField(blank=True, max_length=100)),
                    ('zip_pattern', models.CharField(blank=True, help_text='Exact zip ("94105"), prefix with * ("941*") or blank for any.', max_length=20)),
                    ('rate', models.DecimalField(decimal_places=5, help_text='Combined rate as a fraction: 0.0875 = 8.75%', max_digits=7, validators=[django.core.validators.MinValueValidator(Decimal('0')), django.core.validators.MaxValueValidator(Decimal('1'))])),
                    ('effective_from', models.DateField(blank=True, null=True)),
                    ('effective_to', models.DateField(blank=True, null=True)),
                    ('labor_taxable', models.BooleanField(blank=True, help_text='Override the settings default for labor here (blank: use default).', null=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='manual_tax_rates', to='core.organization')),
                    ('applies_to', models.ManyToManyField(blank=True, help_text='Categories this rate taxes. Empty: every taxable category.', related_name='manual_rates', to='tax.taxcategory')),
                ],
                options={
                    'db_table': 'tax_manual_rates',
                    'ordering': ['country', 'state', 'county', 'city', 'zip_pattern'],
                },
            ),
            migrations.CreateModel(
                name='LineTaxCategory',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('line_type', models.CharField(max_length=20)),
                    ('line_id', models.PositiveIntegerField()),
                    ('category', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='line_assignments', to='tax.taxcategory')),
                ],
                options={
                    'db_table': 'tax_line_categories',
                    'constraints': [models.UniqueConstraint(fields=('line_type', 'line_id'), name='tax_line_category_once')],
                },
            ),
            migrations.CreateModel(
                name='TaxSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('mode', models.CharField(choices=[('none', 'No sales tax (documents show "tax not configured", tax is zero)'), ('flat', 'Flat rate typed on each quote / invoice (legacy)'), ('manual', 'Manual jurisdiction rates (Clientst0r rate table)'), ('avalara', 'Avalara AvaTax'), ('taxjar', 'TaxJar')], default='flat', max_length=20)),
                    ('authoritative_system', models.CharField(choices=[('clientst0r', 'Clientst0r calculates; the accounting system records the amount it is sent'), ('provider', 'The tax provider calculates and reports; Clientst0r and accounting record it'), ('accounting', 'The accounting system calculates its own tax (Clientst0r amounts are estimates)')], default='clientst0r', max_length=20)),
                    ('authority_note', models.TextField(blank=True, help_text='Which system is authoritative for tax, and why (shown on the settings page).')),
                    ('sandbox', models.BooleanField(default=False, help_text='Use the provider sandbox endpoint.')),
                    ('labor_taxable', models.BooleanField(default=False, help_text='Default treatment of labor lines (a jurisdiction rate can override).')),
                    ('shipping_taxable', models.BooleanField(default=False)),
                    ('nexus_regions', models.JSONField(blank=True, default=list, help_text='Regions where tax is collected, e.g. ["US-CA", "US-NY"]. Empty: everywhere a rate matches.')),
                    ('origin_line1', models.CharField(blank=True, max_length=255)),
                    ('origin_city', models.CharField(blank=True, max_length=100)),
                    ('origin_region', models.CharField(blank=True, help_text='State / province code, e.g. CA', max_length=50)),
                    ('origin_postal_code', models.CharField(blank=True, max_length=20)),
                    ('origin_country', models.CharField(default='US', max_length=2)),
                    ('connection', models.ForeignKey(blank=True, help_text='Avalara / TaxJar credentials (sealed). Required for a provider mode.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tax_settings', to='integrations.taxconnection')),
                    ('organization', models.ForeignKey(blank=True, help_text='Blank: install-wide (MSP-wide). The only scope used.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tax_settings', to='core.organization')),
                ],
                options={
                    'db_table': 'tax_settings',
                    'constraints': [models.UniqueConstraint(fields=('organization',), name='tax_settings_one_per_org')],
                },
            ),
            migrations.CreateModel(
                name='TaxCalculation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('document_type', models.CharField(db_index=True, max_length=20)),
                    ('document_id', models.PositiveIntegerField(db_index=True)),
                    ('document_number', models.CharField(blank=True, max_length=40)),
                    ('provider', models.CharField(choices=[('none', 'None'), ('flat', 'Flat rate'), ('manual', 'Manual rates'), ('avalara', 'Avalara AvaTax'), ('taxjar', 'TaxJar'), ('override', 'Manual override')], max_length=20)),
                    ('purpose', models.CharField(choices=[('preview', 'Preview'), ('finalize', 'Finalize'), ('override', 'Override')], default='preview', max_length=20)),
                    ('status', models.CharField(choices=[('ok', 'Calculated'), ('error', 'Error'), ('exempt', 'Exempt'), ('not_configured', 'Tax not configured')], max_length=20)),
                    ('request_hash', models.CharField(blank=True, max_length=64)),
                    ('lines_fingerprint', models.CharField(blank=True, db_index=True, max_length=64)),
                    ('ship_to', models.JSONField(blank=True, default=dict)),
                    ('line_breakdown', models.JSONField(blank=True, default=list)),
                    ('jurisdiction_breakdown', models.JSONField(blank=True, default=list)),
                    ('taxable_amount', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                    ('total_tax', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                    ('committed', models.BooleanField(default=False)),
                    ('committed_at', models.DateTimeField(blank=True, null=True)),
                    ('provider_transaction_code', models.CharField(blank=True, max_length=100)),
                    ('voided_at', models.DateTimeField(blank=True, null=True)),
                    ('void_error', models.TextField(blank=True)),
                    ('error', models.TextField(blank=True)),
                    ('reason', models.TextField(blank=True, help_text='Why this result: not configured, exemption, override')),
                    ('is_current', models.BooleanField(db_index=True, default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('exemption', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='calculations', to='tax.customertaxexemption')),
                    ('organization', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tax_calculations', to='core.organization')),
                ],
                options={
                    'db_table': 'tax_calculations',
                    'ordering': ['-created_at', '-pk'],
                    'indexes': [models.Index(fields=['document_type', 'document_id', 'is_current'], name='tax_calcula_documen_12808e_idx')],
                },
            ),
        ]),
    ]
