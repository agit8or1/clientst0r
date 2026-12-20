# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 5 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('readiness', '0001_initial'), ('readiness', '0002_c360_requirement_kinds'), ('readiness', '0003_c360_support_policy_kind'), ('readiness', '0004_standard_scope_industry_agreement'), ('readiness', '0005_missing_doc_tickets')]

    initial = True

    dependencies = [
        ('core', '0131_missing_doc_tickets'),
        ('psa', '0109_missing_doc_tickets'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DocumentationStandard',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200, unique=True)),
                    ('description', models.TextField(blank=True)),
                    ('scope', models.CharField(choices=[('all', 'Every customer'), ('org_type', 'Customers of a given type'), ('asset_type', 'Customers with assets of a given type'), ('industry', 'Customers in an industry'), ('agreement', 'Customers with an active agreement of a given type')], default='all', max_length=20)),
                    ('scope_value', models.CharField(blank=True, max_length=120)),
                    ('is_active', models.BooleanField(default=True)),
                    ('version', models.PositiveIntegerField(default=1, help_text='Bumped every time the standard or its requirements are edited.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='readiness_standards_created', to=settings.AUTH_USER_MODEL)),
                    ('open_tickets', models.BooleanField(default=False, help_text='Open a ticket for a customer when a critical requirement of this standard is unmet.')),
                ],
                options={
                    'db_table': 'readiness_standards',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='StandardRequirement',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=200)),
                    ('kind', models.CharField(choices=[('document_exists', 'Document exists'), ('document_fresh', 'Document reviewed recently'), ('document_owner', 'Document has an owner'), ('asset_fields', 'Asset fields filled in'), ('contact_role', 'Contact with a role'), ('credential_reference', 'Credential reference exists'), ('relationship_present', 'Assets linked to docs/contacts'), ('c360_domains_documented', 'Customer 360: domains documented'), ('c360_isp_accounts', 'Customer 360: ISP account for every WAN circuit'), ('c360_records_verified', 'Customer 360: records verified and current'), ('c360_recovery_plan', 'Customer 360: recovery plan for critical systems'), ('c360_security_reviewed', 'Customer 360: security profile reviewed'), ('c360_support_policy', 'Customer 360: support policy present')], max_length=40)),
                    ('params', models.JSONField(blank=True, default=dict)),
                    ('weight', models.PositiveSmallIntegerField(default=1)),
                    ('description', models.TextField(blank=True, help_text='Why this matters. Shown to whoever has to fix it.')),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('standard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='requirements', to='readiness.documentationstandard')),
                    ('is_critical', models.BooleanField(default=False, help_text='Critical: when unmet, the standard can open a ticket for the customer.')),
                ],
                options={
                    'db_table': 'readiness_requirements',
                    'ordering': ['order', 'id'],
                },
            ),
            migrations.CreateModel(
                name='StandardException',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.TextField()),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='readiness_exceptions_created', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='readiness_exceptions', to='core.organization')),
                    ('standard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='exceptions', to='readiness.documentationstandard')),
                    ('requirement', models.ForeignKey(blank=True, help_text='Blank = the whole standard is excepted for this customer.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='exceptions', to='readiness.standardrequirement')),
                ],
                options={
                    'db_table': 'readiness_exceptions',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'standard'], name='readiness_e_organiz_bcb4ec_idx')],
                },
            ),
            migrations.CreateModel(
                name='MissingDocumentationTicket',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('requirement_ids', models.JSONField(blank=True, default=list)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='readiness_missing_doc_tickets', to='core.organization')),
                    ('standard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='missing_doc_tickets', to='readiness.documentationstandard')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                ],
                options={
                    'db_table': 'readiness_missing_doc_tickets',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'standard', '-created_at'], name='readiness_m_organiz_c271d6_idx')],
                },
            ),
        ]),
    ]
