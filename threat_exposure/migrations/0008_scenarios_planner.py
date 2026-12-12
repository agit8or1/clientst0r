# 118.20 threat scenarios / 118.21 what-if remediation planner: the engine inputs kept with the
# latest score (ScoreEngineData) and saved, projected remediation plans (RemediationPlan).

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0146_threat_exposure_ai_adjust_task'),
        ('threat_exposure', '0007_dashboard'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ScoreEngineData',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('format', models.PositiveSmallIntegerField(default=1)),
                ('inputs', models.TextField(help_text='snapshot_codec.pack(AssessmentInputs)')),
                ('model', models.TextField(help_text='snapshot_codec.pack(ScoringModel)')),
                ('inputs_hash', models.CharField(max_length=64)),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(help_text='The customer this record belongs to.', on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ('result', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='engine_data', to='threat_exposure.scoreresult')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'score engine data',
                'verbose_name_plural': 'score engine data',
            },
        ),
        migrations.CreateModel(
            name='RemediationPlan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=200)),
                ('notes', models.TextField(blank=True)),
                ('status', models.CharField(choices=[('active', 'Active'), ('archived', 'Archived')], db_index=True, default='active', max_length=10)),
                ('inputs_hash', models.CharField(blank=True, max_length=64)),
                ('model_version', models.CharField(blank=True, max_length=20)),
                ('scenario_model_version', models.CharField(blank=True, max_length=24)),
                ('config_revision', models.PositiveIntegerField(default=1)),
                ('items', models.JSONField(blank=True, default=list, help_text='Chosen remediations: [{id, kind, ref, scope_id, label, finding_id, ...}].')),
                ('current_score', models.PositiveSmallIntegerField(blank=True, help_text='Engine score of the stored inputs (no AI adjustment).', null=True)),
                ('projected_score', models.PositiveSmallIntegerField(blank=True, help_text='Projected engine score after the plan.', null=True)),
                ('current_band', models.CharField(blank=True, max_length=20)),
                ('projected_band', models.CharField(blank=True, max_length=20)),
                ('projected_insufficient', models.BooleanField(default=False)),
                ('reduction', models.FloatField(default=0.0, help_text='Projected points of residual risk removed (positive = less risk).')),
                ('labor_hours', models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ('one_time_cost', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ('monthly_cost', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ('projection', models.JSONField(blank=True, default=dict, help_text='Categories, scenarios, remaining overrides and findings, the order.')),
                ('conversions', models.JSONField(blank=True, default=list, help_text='Tickets, projects and quotes linked through the findings.')),
                ('based_on', models.ForeignKey(blank=True, help_text='The stored result whose inputs were projected.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='threat_exposure.scoreresult')),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(help_text='The customer this record belongs to.', on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['organization', '-created_at'],
                'indexes': [models.Index(fields=['organization', 'status', '-created_at'], name='te_plan_org_status')],
            },
        ),
    ]
