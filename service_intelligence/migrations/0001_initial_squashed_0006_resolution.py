# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 6 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('service_intelligence', '0001_initial'), ('service_intelligence', '0002_settings'), ('service_intelligence', '0003_quality'), ('service_intelligence', '0004_workflows'), ('service_intelligence', '0005_communication'), ('service_intelligence', '0006_resolution')]

    initial = True

    dependencies = [
        ('accounts', '0071_profile_dispatch_preferences'),
        ('assets', '0030_acquisition_and_replacement'),
        ('docs', '0022_kb_audience_customer_groups'),
        ('psa', '0106_customer_technician_preferences'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ServiceIntelligenceSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('response_analysis', models.BooleanField(default=False, help_text='Analyze a reply in the editor before it is sent (115.2).')),
                    ('quality_scoring', models.BooleanField(default=False, help_text='Give each analyzed reply a communication quality score (115.2, 115.4).')),
                    ('response_rewriting', models.BooleanField(default=False, help_text='Offer rewrites of a reply; the technician accepts, edits or rejects each (115.2).')),
                    ('troubleshooting_suggestions', models.BooleanField(default=False, help_text='Suggest likely causes and a diagnostic sequence for a ticket (115.5).')),
                    ('automatic_internal_notes', models.BooleanField(default=False, help_text='Write structured internal notes, labelled unverified until reviewed (115.6).')),
                    ('checklist_generation', models.BooleanField(default=False, help_text='Propose a checklist for a ticket, inactive until a technician approves it (115.10).')),
                    ('process_flow_generation', models.BooleanField(default=False, help_text='Propose a branching process flow, inactive until approved (115.10).')),
                    ('onsite_preparation_ai', models.BooleanField(default=False, help_text='Suggest onsite visit preparation from the ticket and its site (115.9).')),
                    ('closure_review_ai', models.BooleanField(default=False, help_text='Review a ticket for missing documentation before it is closed (115.11).')),
                    ('kb_recommendations_ai', models.BooleanField(default=False, help_text='Recommend knowledge base articles and template improvements (115.12).')),
                    ('management_reporting_ai', models.BooleanField(default=False, help_text='Summarize communication and quality trends for coaching (115.4).')),
                    ('max_ai_requests_per_user_per_hour', models.PositiveIntegerField(default=30, help_text='Service Intelligence AI requests one user may make per hour. 0 means no limit.')),
                    ('max_ai_requests_per_day', models.PositiveIntegerField(default=500, help_text='Service Intelligence AI requests for the whole installation per day. 0 means no limit.')),
                    ('monthly_token_limit', models.PositiveIntegerField(default=0, help_text='Tokens Service Intelligence may use per calendar month. 0 means no limit beyond the AI budgets set in Ticket AI models.')),
                    ('retention_days', models.PositiveIntegerField(default=90, help_text='Days AI outputs (analyses, suggestions, generated notes) are kept.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('excluded_customers', models.ManyToManyField(blank=True, help_text='Customers whose tickets are never sent to an AI provider by Service Intelligence.', related_name='+', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Service Intelligence settings',
                    'verbose_name_plural': 'Service Intelligence settings',
                },
            ),
            migrations.CreateModel(
                name='ClosureOverride',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('requirements', models.JSONField(default=list, help_text='Requirement keys overridden')),
                    ('reason', models.TextField()),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='si_closure_overrides', to='psa.ticket')),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'closure override',
                    'ordering': ['-created_at', '-pk'],
                },
            ),
            migrations.CreateModel(
                name='TicketClosureRecord',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('cycle_started_at', models.DateTimeField(blank=True, null=True)),
                    ('root_cause', models.TextField(blank=True)),
                    ('root_cause_at', models.DateTimeField(blank=True, null=True)),
                    ('customer_confirmed_at', models.DateTimeField(blank=True, null=True)),
                    ('customer_confirmation_note', models.CharField(blank=True, help_text='How and by whom the customer confirmed', max_length=1000)),
                    ('supervisor_approved_at', models.DateTimeField(blank=True, null=True)),
                    ('supervisor_approval_note', models.CharField(blank=True, max_length=1000)),
                    ('documentation_updated_at', models.DateTimeField(blank=True, null=True)),
                    ('documentation_note', models.CharField(blank=True, help_text='What was updated (article, document, diagram)', max_length=1000)),
                    ('post_test_at', models.DateTimeField(blank=True, null=True)),
                    ('post_test_passed', models.BooleanField(default=False)),
                    ('post_test_note', models.CharField(blank=True, max_length=1000)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('customer_confirmed_by', models.ForeignKey(blank=True, help_text='Who recorded the confirmation', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('documentation_updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('post_test_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('root_cause_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('supervisor_approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='si_closure_record', to='psa.ticket')),
                ],
                options={
                    'verbose_name': 'ticket closure record',
                },
            ),
            migrations.CreateModel(
                name='ClosureRequirementPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope', models.CharField(choices=[('installation', 'Installation-wide'), ('customer', 'Customer'), ('queue', 'Queue'), ('ticket_type', 'Ticket category (type)'), ('priority', 'Priority')], default='installation', max_length=20)),
                    ('requirement', models.CharField(choices=[('checklist_complete', 'Required checklist steps done'), ('root_cause_documented', 'Root cause documented'), ('resolution_documented', 'Resolution documented'), ('evidence_attached', 'Evidence attached'), ('customer_notified', 'Customer notified'), ('customer_confirmed', 'Customer confirmed the fix'), ('supervisor_approval', 'Supervisor approval'), ('documentation_updated', 'Documentation updated'), ('post_resolution_test', 'Post-resolution test recorded'), ('time_entries_present', 'Time entries logged')], max_length=40)),
                    ('enabled', models.BooleanField(default=True, help_text='Off at a specific scope relaxes an inherited requirement there.')),
                    ('mandatory', models.BooleanField(default=False, help_text='Installation-wide only: more specific scopes cannot switch this requirement off.')),
                    ('guidance', models.CharField(blank=True, help_text='Shown to technicians next to the requirement.', max_length=500)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Customer (scope "customer")', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('priority', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticketpriority')),
                    ('queue', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.queue')),
                    ('ticket_type', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.tickettype')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'closure requirement policy',
                    'verbose_name_plural': 'closure requirement policies',
                    'ordering': ['scope', 'requirement', 'pk'],
                    'constraints': [models.UniqueConstraint(fields=('scope', 'organization', 'queue', 'ticket_type', 'priority', 'requirement'), name='si_closure_policy_unique_scope_requirement')],
                },
            ),
            migrations.CreateModel(
                name='ChecklistTemplate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('family', models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, help_text='Shared by every version of one template.')),
                    ('version', models.PositiveIntegerField(default=1)),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('category', models.CharField(choices=[('remote', 'Remote troubleshooting'), ('onsite', 'Onsite visit'), ('network', 'Network'), ('workstation', 'Workstation deployment'), ('server', 'Server deployment'), ('onboarding', 'Onboarding'), ('offboarding', 'Offboarding'), ('m365', 'Microsoft 365'), ('security', 'Security incident'), ('backup', 'Backup and recovery'), ('hardware', 'Hardware replacement'), ('maintenance', 'Preventative maintenance'), ('software', 'Software installation'), ('change', 'Change management'), ('other', 'Other')], default='other', max_length=20)),
                    ('status', models.CharField(choices=[('draft', 'Draft'), ('approved', 'Approved'), ('retired', 'Retired')], default='draft', max_length=10)),
                    ('is_active', models.BooleanField(default=False, help_text='Offered when applying a template to a ticket (approved versions only).')),
                    ('is_example', models.BooleanField(default=False, help_text='A built-in example; review before use.')),
                    ('approved_at', models.DateTimeField(blank=True, null=True)),
                    ('retired_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('based_on', models.ForeignKey(blank=True, help_text='The version this one was started from.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='service_intelligence.checklisttemplate')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_checklist_templates',
                    'ordering': ['name', '-version'],
                    'indexes': [models.Index(fields=['status', 'is_active'], name='si_checklis_status_e923fa_idx')],
                    'constraints': [models.UniqueConstraint(fields=('family', 'version'), name='si_checklist_template_family_version')],
                },
            ),
            migrations.CreateModel(
                name='ChecklistTemplateStep',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('title', models.CharField(max_length=300)),
                    ('description', models.TextField(blank=True)),
                    ('instructions', models.TextField(blank=True)),
                    ('rollback_instructions', models.TextField(blank=True)),
                    ('procedure_reference', models.CharField(blank=True, help_text='Script or procedure to follow, as a reference only. Nothing is ever run from a checklist.', max_length=300)),
                    ('required', models.BooleanField(default=True)),
                    ('estimated_minutes', models.PositiveIntegerField(blank=True, null=True)),
                    ('requires_evidence', models.BooleanField(default=False)),
                    ('requires_customer_ack', models.BooleanField(default=False)),
                    ('requires_approval', models.BooleanField(default=False)),
                    ('branch_on', models.CharField(blank=True, choices=[('', 'Always (after the step it depends on)'), ('pass', 'Only when that step passed'), ('fail', 'Only when that step failed')], default='', max_length=4)),
                    ('depends_on', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dependents', to='service_intelligence.checklisttemplatestep')),
                    ('kb_article', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                    ('template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='steps', to='service_intelligence.checklisttemplate')),
                ],
                options={
                    'db_table': 'si_checklist_template_steps',
                    'ordering': ['order', 'pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('service_intelligence', '0004_workflows').Migration.operations[4],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ReplyCheckRecord',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('channel', models.CharField(default='web', max_length=16)),
                    ('findings', models.JSONField(default=list)),
                    ('decision', models.CharField(choices=[('sent', 'Sent with findings shown'), ('acknowledged', 'Sent after acknowledgment'), ('needs_ack', 'Not sent: acknowledgment needed'), ('blocked', 'Not sent: correction needed'), ('corrected', 'Sent after correction'), ('held', 'Held for supervisor approval'), ('approved', 'Approved and sent'), ('rejected', 'Rejected by approver'), ('withdrawn', 'Withdrawn by author'), ('exception', 'Sent by authorized exception')], db_index=True, max_length=16)),
                    ('word_count', models.PositiveIntegerField(default=0)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('exception_reason', models.TextField(blank=True)),
                    ('resolved_at', models.DateTimeField(blank=True, help_text='Set on a refused attempt once a later attempt was sent.', null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('comment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketcomment')),
                    ('exception_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticket')),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_reply_check_records',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['ticket', 'user', 'decision'], name='si_reply_ch_ticket__afb6b7_idx')],
                },
            ),
            migrations.CreateModel(
                name='HeldReply',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField()),
                    ('send_email', models.BooleanField(default=False)),
                    ('cc_emails', models.JSONField(blank=True, default=list)),
                    ('status', models.CharField(choices=[('pending', 'Waiting for approval'), ('sent', 'Approved and sent'), ('rejected', 'Rejected'), ('withdrawn', 'Withdrawn')], db_index=True, default='pending', max_length=12)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_note', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('author', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('comment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketcomment')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('parent_comment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketcomment')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticket')),
                    ('check_record', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='held', to='service_intelligence.replycheckrecord')),
                ],
                options={
                    'db_table': 'si_held_replies',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['ticket', 'status'], name='si_held_rep_ticket__ed1151_idx')],
                },
            ),
            migrations.CreateModel(
                name='CommunicationPreference',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('technical_level', models.CharField(blank=True, choices=[('', 'No preference'), ('simple', 'Simple, non-technical'), ('standard', 'Standard'), ('technical', 'Technical')], max_length=16)),
                    ('preferred_length', models.CharField(blank=True, choices=[('', 'No preference'), ('short', 'Short'), ('medium', 'Medium'), ('detailed', 'Detailed')], max_length=16)),
                    ('format', models.CharField(blank=True, choices=[('', 'No preference'), ('step_by_step', 'Step by step'), ('summary_with_eta', 'Summary with estimated time'), ('detailed_findings', 'Detailed findings')], max_length=24)),
                    ('notes', models.TextField(blank=True, help_text='Language notes, e.g. "prefers plain English, no acronyms".', max_length=2000)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='assets.contact')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_communication_preferences',
                    'constraints': [models.UniqueConstraint(fields=('organization', 'contact'), name='si_comm_pref_org_contact_uniq'), models.UniqueConstraint(condition=models.Q(('contact__isnull', True)), fields=('organization',), name='si_comm_pref_org_default_uniq')],
                },
            ),
            migrations.CreateModel(
                name='CommunicationRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('rule_key', models.CharField(db_index=True, help_text='Which check runs (see service_intelligence.communication.CHECKERS).', max_length=40)),
                    ('parameters', models.JSONField(blank=True, default=dict)),
                    ('level', models.CharField(choices=[('disabled', 'Disabled'), ('info', 'Informational'), ('warn', 'Warn before sending'), ('acknowledge', 'Require acknowledgment'), ('correct', 'Require correction'), ('supervisor_approval', 'Require supervisor approval')], default='warn', max_length=24)),
                    ('scope', models.CharField(choices=[('installation', 'Installation (everyone)'), ('queue', 'Service team / queue'), ('ticket_type', 'Ticket category'), ('priority', 'Priority'), ('role', 'Technician role'), ('technician', 'Technician'), ('customer', 'Customer'), ('contact', 'Contact')], default='installation', max_length=20)),
                    ('mandatory', models.BooleanField(default=False, help_text='Installation rules only: always applies at this level; a more specific rule cannot relax or switch it off.')),
                    ('is_active', models.BooleanField(default=True)),
                    ('guidance', models.TextField(blank=True, help_text='Shown to technicians with a finding.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='assets.contact')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('priority', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticketpriority')),
                    ('queue', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.queue')),
                    ('role', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='accounts.roletemplate')),
                    ('technician', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket_type', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.tickettype')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_communication_rules',
                    'ordering': ['rule_key', 'scope', 'name'],
                    'indexes': [models.Index(fields=['is_active', 'scope'], name='si_communic_is_acti_a45ba1_idx')],
                },
            ),
            migrations.CreateModel(
                name='ResolutionOutput',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('suggestions', 'Suggested solutions'), ('internal_note', 'AI internal note')], max_length=20)),
                    ('status', models.CharField(choices=[('pending', 'Awaiting review'), ('accepted', 'Accepted as internal note'), ('dismissed', 'Dismissed'), ('superseded', 'Replaced by a newer output')], default='pending', max_length=20)),
                    ('trigger', models.CharField(choices=[('on_demand', 'On demand'), ('ticket_created', 'Ticket created'), ('customer_reply', 'New customer information'), ('escalation', 'Escalation'), ('unresolved', 'Unresolved for a while')], default='on_demand', max_length=20)),
                    ('result', models.JSONField(blank=True, default=dict, help_text='The validated, structured output.')),
                    ('input_hash', models.CharField(db_index=True, help_text='SHA-256 of the redacted prompt input, for de-duplication.', max_length=64)),
                    ('model_label', models.CharField(blank=True, max_length=150)),
                    ('prompt_version', models.CharField(blank=True, max_length=40)),
                    ('input_tokens', models.PositiveIntegerField(default=0)),
                    ('output_tokens', models.PositiveIntegerField(default=0)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('comment', models.ForeignKey(blank=True, help_text='The internal comment an accepted output became.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticketcomment')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('requested_by', models.ForeignKey(blank=True, help_text='The technician whose access bounded the context.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='si_resolution_outputs', to='psa.ticket')),
                ],
                options={
                    'ordering': ['-created_at', '-pk'],
                    'indexes': [models.Index(fields=['ticket', 'kind', 'status'], name='service_int_ticket__a869d7_idx'), models.Index(fields=['status', 'created_at'], name='service_int_status_f03ea4_idx')],
                },
            ),
            migrations.CreateModel(
                name='ResolutionSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('notes_on_ticket_created', models.BooleanField(default=False, help_text='Write an internal AI note when a ticket is created.')),
                    ('notes_on_customer_reply', models.BooleanField(default=False, help_text='Write a new note when the customer adds significant new information (a reply).')),
                    ('notes_on_escalation', models.BooleanField(default=False, help_text='Write a note when a ticket is escalated.')),
                    ('notes_after_unresolved_hours', models.PositiveIntegerField(default=0, help_text='Write a note when a ticket is still open this many hours after it was created. 0 means never.')),
                    ('min_minutes_between_auto_notes', models.PositiveIntegerField(default=60, help_text='Automatic notes on one ticket are at least this many minutes apart.')),
                    ('max_auto_notes_per_run', models.PositiveIntegerField(default=20, help_text='Automatic notes the scheduled task writes per run at most.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Resolution Intelligence settings',
                    'verbose_name_plural': 'Resolution Intelligence settings',
                },
            ),
            migrations.CreateModel(
                name='ResolutionTrigger',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('trigger', models.CharField(choices=[('on_demand', 'On demand'), ('ticket_created', 'Ticket created'), ('customer_reply', 'New customer information'), ('escalation', 'Escalation'), ('unresolved', 'Unresolved for a while')], max_length=20)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('processed_at', models.DateTimeField(blank=True, null=True)),
                    ('outcome', models.CharField(blank=True, max_length=300)),
                    ('output', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='service_intelligence.resolutionoutput')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticket')),
                ],
                options={
                    'ordering': ['created_at', 'pk'],
                    'indexes': [models.Index(fields=['processed_at', 'created_at'], name='service_int_process_ee74e6_idx'), models.Index(fields=['ticket', 'trigger', 'created_at'], name='service_int_ticket__665d03_idx')],
                },
            ),
            migrations.CreateModel(
                name='AIUsage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('feature', models.CharField(blank=True, max_length=40)),
                    ('tokens', models.PositiveIntegerField(default=0)),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'indexes': [models.Index(fields=['user', 'created_at'], name='service_int_user_id_94ac1d_idx')],
                },
            ),
        ]),
    ]
