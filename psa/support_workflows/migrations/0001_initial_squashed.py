# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 1 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('support_workflows', '0001_initial')]

    initial = True

    dependencies = [
        ('psa_ai', '0006_ticket_ai_history'),
        ('ticket_routing', '0002_alert_policy'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='SupportWorkflowDefinition',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('slug', models.SlugField(max_length=64, unique=True)),
                    ('name', models.CharField(max_length=120)),
                    ('description', models.CharField(blank=True, max_length=300)),
                    ('is_active', models.BooleanField(default=True)),
                    ('definition', models.JSONField(default=dict)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'support_workflow_definitions',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='WorkflowRun',
                fields=[
                    ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                    ('workflow_slug', models.SlugField(max_length=64)),
                    ('workflow_name', models.CharField(max_length=120)),
                    ('definition', models.JSONField(default=dict, help_text='The definition as it was when the run started.')),
                    ('status', models.CharField(choices=[('ready', 'Evidence gathered'), ('awaiting_approval', 'Waiting for approval in Rem0te'), ('approved', 'Approved in Rem0te'), ('running', 'Running'), ('manual', 'Manual steps in progress'), ('verifying', 'Waiting for monitoring to confirm'), ('verified', 'Confirmed by monitoring'), ('not_verified', 'Not confirmed by monitoring'), ('failed', 'Failed'), ('rejected', 'Rejected'), ('approval_expired', 'Approval expired'), ('unavailable', 'RMM unavailable'), ('cancelled', 'Cancelled')], default='ready', max_length=20)),
                    ('evidence', models.JSONField(blank=True, default=list)),
                    ('facts', models.JSONField(blank=True, default=dict)),
                    ('causes', models.JSONField(blank=True, default=list)),
                    ('remediations', models.JSONField(blank=True, default=list)),
                    ('diagnostics', models.JSONField(blank=True, default=list, help_text='Read-only diagnostics the RMM offers for this device.')),
                    ('chosen_action', models.CharField(blank=True, max_length=64)),
                    ('verify_by', models.DateTimeField(blank=True, null=True)),
                    ('outcome_note', models.TextField(blank=True)),
                    ('history', models.JSONField(blank=True, default=list)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('actor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('alert_link', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='workflow_runs', to='ticket_routing.alertticketlink')),
                    ('device', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='integrations.rmmdevice')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('rmm_request', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa_ai.rmmrequest')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='support_workflow_runs', to='psa.ticket')),
                ],
                options={
                    'db_table': 'support_workflow_runs',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['ticket', '-created_at'], name='support_wor_ticket__ea720f_idx'), models.Index(fields=['status', 'updated_at'], name='support_wor_status_fdd749_idx')],
                },
            ),
        ]),
    ]
