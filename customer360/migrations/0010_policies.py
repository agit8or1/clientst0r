"""Phase 116.10–116.12: customer support policies (versioned), policy checklist rules and
acknowledgments of critical instructions. Additive only (new tables).

Built in parallel with 0009_finance_roadmap and renumbered after it at merge.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0130_scheduledtask_customer360_domain_discovery'),
        ('customer360', '0009_finance_roadmap'),
        ('docs', '0022_kb_audience_customer_groups'),
        ('processes', '0008_brand_name'),
        ('psa', '0108_checklist_phase'),
        ('service_intelligence', '0007_field'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='SupportPolicy',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version', models.PositiveIntegerField(default=1)),
                ('is_current', models.BooleanField(default=True)),
                ('support_hours', models.TextField(blank=True, help_text='When this customer is supported and what happens after hours. The business hours and holidays on the customer profile are shown next to it.', max_length=2000)),
                ('sla_notes', models.TextField(blank=True, help_text='Anything about response and resolution targets the contract does not say. The targets themselves come from the contract and the customer SLA overrides.', max_length=2000, verbose_name='SLA notes')),
                ('emergency_procedure', models.TextField(blank=True, max_length=4000)),
                ('requestor_rule', models.CharField(choices=[('anyone', 'Anyone at the customer may request work'), ('authorized', 'Only authorized requestors (others get a notice on the ticket)')], default='anyone', max_length=20, verbose_name='Who may request work')),
                ('change_approval', models.TextField(blank=True, help_text='Who approves changes and how (e.g. "IT decision maker by e-mail").', max_length=2000)),
                ('maintenance_windows', models.TextField(blank=True, help_text='When changes and reboots may be made, e.g. "Sat 22:00–02:00".', max_length=2000)),
                ('onsite_access', models.TextField(blank=True, max_length=2000, verbose_name='Onsite access requirements')),
                ('remote_access', models.TextField(blank=True, max_length=2000, verbose_name='Remote access requirements')),
                ('procedure_notes', models.TextField(blank=True, max_length=2000)),
                ('software_install_approval', models.TextField(blank=True, max_length=2000, verbose_name='Software install approval')),
                ('purchasing_approval', models.TextField(blank=True, max_length=2000)),
                ('escalation', models.TextField(blank=True, max_length=2000)),
                ('notification_requirements', models.TextField(blank=True, max_length=2000)),
                ('technician_instructions', models.TextField(blank=True, max_length=4000)),
                ('instructions_critical', models.BooleanField(default=False, help_text='Show the technician instructions prominently on every ticket of this customer.', verbose_name='Critical instructions')),
                ('change_note', models.CharField(blank=True, max_length=255, verbose_name='What changed')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('disposal_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document', verbose_name='Disposal document')),
                ('disposal_process', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='processes.process', verbose_name='Disposal runbook')),
                ('offboarding_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document', verbose_name='Offboarding document')),
                ('offboarding_process', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='processes.process', verbose_name='Offboarding runbook')),
                ('onboarding_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document', verbose_name='Onboarding document')),
                ('onboarding_process', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='processes.process', verbose_name='Onboarding runbook')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_support_policies', to='core.organization')),
                ('provisioning_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document', verbose_name='Provisioning document')),
                ('provisioning_process', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='processes.process', verbose_name='Provisioning runbook')),
            ],
            options={
                'db_table': 'c360_support_policies',
                'ordering': ['organization', '-version'],
            },
        ),
        migrations.CreateModel(
            name='PolicyInstructionAck',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('acknowledged_at', models.DateTimeField(auto_now_add=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_policy_acks', to='psa.ticket')),
                ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('policy', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='acknowledgments', to='customer360.supportpolicy')),
            ],
            options={
                'db_table': 'c360_policy_instruction_acks',
                'ordering': ['-acknowledged_at'],
            },
        ),
        migrations.CreateModel(
            name='PolicyChecklistRule',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('template_family', models.UUIDField(db_index=True)),
                ('template_name', models.CharField(max_length=200)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_policy_checklist_rules', to='core.organization')),
                ('queue', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.queue')),
                ('template', models.ForeignKey(blank=True, help_text='The version chosen; the family is what is applied.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='service_intelligence.checklisttemplate')),
                ('ticket_type', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.tickettype', verbose_name='Ticket type (category)')),
            ],
            options={
                'db_table': 'c360_policy_checklist_rules',
                'ordering': ['template_name', 'pk'],
                'constraints': [models.UniqueConstraint(fields=('organization', 'ticket_type', 'queue', 'template_family'), name='c360_policy_rule_unique')],
            },
        ),
        migrations.AddConstraint(
            model_name='supportpolicy',
            constraint=models.UniqueConstraint(fields=('organization', 'version'), name='c360_policy_org_version'),
        ),
        migrations.AddConstraint(
            model_name='supportpolicy',
            constraint=models.UniqueConstraint(condition=models.Q(('is_current', True)), fields=('organization',), name='c360_policy_one_current'),
        ),
        migrations.AddConstraint(
            model_name='policyinstructionack',
            constraint=models.UniqueConstraint(fields=('ticket', 'policy', 'user'), name='c360_policy_ack_unique'),
        ),
    ]
