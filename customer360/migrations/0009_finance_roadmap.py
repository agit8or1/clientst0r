"""Phase 116.19 / 116.20: technology budget lines and technology roadmap items.

Additive only (two new tables). Parallel Customer 360 branches also add a 0009; the lead
renumbers at merge.
"""

import django.core.validators
import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('assets', '0031_vendor_category'),
        ('core', '0130_scheduledtask_customer360_domain_discovery'),
        ('customer360', '0008_security_backup'),
        ('psa', '0108_checklist_phase'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='TechnologyRoadmapItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('archived', models.BooleanField(default=False, editable=False)),
                ('archived_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('title', models.CharField(max_length=200)),
                ('description', models.TextField(blank=True)),
                ('category', models.CharField(choices=[('hardware', 'Hardware'), ('software', 'Software'), ('licensing', 'Licensing and subscriptions'), ('cloud', 'Cloud services'), ('network', 'Network and infrastructure'), ('security', 'Security'), ('services', 'Professional services'), ('project', 'Project'), ('other', 'Other')], default='hardware', max_length=20)),
                ('priority', models.CharField(choices=[('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low')], default='medium', max_length=10)),
                ('status', models.CharField(choices=[('proposed', 'Proposed'), ('approved', 'Approved'), ('scheduled', 'Scheduled'), ('done', 'Done'), ('declined', 'Declined')], default='proposed', max_length=12)),
                ('target_year', models.PositiveSmallIntegerField(blank=True, help_text='Calendar year the change is planned for', null=True, validators=[django.core.validators.MinValueValidator(2000), django.core.validators.MaxValueValidator(2100)])),
                ('target_quarter', models.PositiveSmallIntegerField(blank=True, choices=[(1, 'Q1'), (2, 'Q2'), (3, 'Q3'), (4, 'Q4')], null=True)),
                ('target_date', models.DateField(blank=True, help_text='A specific date, when one is known', null=True)),
                ('estimated_cost', models.DecimalField(blank=True, decimal_places=2, help_text='Rough estimate for planning; not a quote', max_digits=12, null=True, validators=[django.core.validators.MinValueValidator(Decimal('0'))])),
                ('currency', models.CharField(default='USD', editable=False, max_length=3)),
                ('source_finding', models.CharField(blank=True, choices=[('', 'None'), ('end_of_life', 'End of life'), ('end_of_life_soon', 'End of life approaching'), ('end_of_support', 'Out of vendor support'), ('warranty_expired', 'Warranty expired'), ('warranty_expiring', 'Warranty expiring'), ('unsupported_os', 'Unsupported operating system'), ('age', 'Age')], default='', max_length=20)),
                ('converted_to_quote_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('archived_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('assets', models.ManyToManyField(blank=True, related_name='technology_roadmap_items', to='assets.asset')),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='technology_roadmap_items', to='core.organization')),
                ('quote', models.ForeignKey(blank=True, editable=False, help_text='Draft quote created from this item', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='c360_roadmap_items', to='psa.quote')),
                ('source_asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'customer360_roadmap_items',
                'ordering': ['target_year', 'target_quarter', 'title'],
            },
        ),
        migrations.CreateModel(
            name='TechnologyBudgetLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('archived', models.BooleanField(default=False, editable=False)),
                ('archived_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('title', models.CharField(max_length=200)),
                ('kind', models.CharField(choices=[('planned_purchase', 'Planned purchase'), ('approved_expenditure', 'Approved expenditure'), ('capital_item', 'Capital item')], default='planned_purchase', max_length=24)),
                ('category', models.CharField(choices=[('hardware', 'Hardware'), ('software', 'Software'), ('licensing', 'Licensing and subscriptions'), ('cloud', 'Cloud services'), ('network', 'Network and infrastructure'), ('security', 'Security'), ('services', 'Professional services'), ('project', 'Project'), ('other', 'Other')], default='hardware', max_length=20)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=12, validators=[django.core.validators.MinValueValidator(Decimal('0'))])),
                ('currency', models.CharField(default='USD', editable=False, max_length=3)),
                ('fiscal_year', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(2000), django.core.validators.MaxValueValidator(2100)])),
                ('fiscal_quarter', models.PositiveSmallIntegerField(blank=True, choices=[(1, 'Q1'), (2, 'Q2'), (3, 'Q3'), (4, 'Q4')], null=True)),
                ('status', models.CharField(choices=[('planned', 'Planned'), ('approved', 'Approved'), ('purchased', 'Purchased'), ('cancelled', 'Cancelled')], default='planned', max_length=10)),
                ('notes', models.TextField(blank=True)),
                ('archived_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='technology_budget_lines', to='core.organization')),
                ('quote', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='c360_budget_lines', to='psa.quote')),
                ('requisition', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='c360_budget_lines', to='psa.purchaserequisition')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('roadmap_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='budget_lines', to='customer360.technologyroadmapitem')),
            ],
            options={
                'db_table': 'customer360_budget_lines',
                'ordering': ['fiscal_year', 'fiscal_quarter', 'title'],
            },
        ),
        migrations.AddIndex(
            model_name='technologyroadmapitem',
            index=models.Index(fields=['organization', 'archived', 'status'], name='c360_rmap_org_status'),
        ),
        migrations.AddIndex(
            model_name='technologybudgetline',
            index=models.Index(fields=['organization', 'archived', 'fiscal_year'], name='c360_budget_org_year'),
        ),
    ]
