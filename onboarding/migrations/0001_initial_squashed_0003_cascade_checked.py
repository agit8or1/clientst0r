# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('onboarding', '0001_initial'), ('onboarding', '0002_install_session_kind'), ('onboarding', '0003_cascade_checked')]

    initial = True

    dependencies = [
        ('contracts', '0002_seed_starter_templates'),
        ('core', '0158_webhook_outbox'),
        ('psa', '0085_request_form_versions_backfill'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='OnboardingSession',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('new_customer', 'New customer onboarding'), ('plan_change', 'Plan change'), ('add_users', 'Add users'), ('remove_users', 'Remove users'), ('add_devices', 'Add devices'), ('remove_devices', 'Remove devices'), ('add_location', 'Add location'), ('renewal', 'Renewal'), ('price_increase', 'Price increase'), ('offboarding', 'Offboarding'), ('install', 'Setup Assistant')], default='new_customer', max_length=20)),
                    ('status', models.CharField(choices=[('draft', 'Draft'), ('in_progress', 'In progress'), ('awaiting_approval', 'Awaiting approval'), ('awaiting_signature', 'Awaiting signature'), ('completed', 'Completed'), ('cancelled', 'Cancelled')], db_index=True, default='draft', max_length=20)),
                    ('title', models.CharField(blank=True, max_length=255)),
                    ('data', models.JSONField(blank=True, default=dict, help_text='Saved answers, keyed by step.')),
                    ('current_step', models.CharField(blank=True, max_length=60)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('agreement', models.ForeignKey(blank=True, help_text='The draft agreement (or amendment / renewal) this session produced.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='contracts.contractdocument')),
                    ('client', models.ForeignKey(blank=True, help_text='The customer. Empty until the first step creates it.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='onboarding_sessions_as_client', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='The tenant the session belongs to (empty for the Setup Assistant).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='onboarding_sessions', to='core.organization')),
                    ('quote', models.ForeignKey(blank=True, help_text='The draft quote this session produced.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.quote')),
                ],
                options={
                    'db_table': 'onboarding_sessions',
                    'ordering': ['-updated_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='onboarding__organiz_0176a1_idx')],
                },
            ),
            migrations.CreateModel(
                name='OnboardingStepState',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('step_key', models.CharField(max_length=60)),
                    ('status', models.CharField(choices=[('not_started', 'Not started'), ('in_progress', 'In progress'), ('done', 'Done'), ('skipped', 'Skipped'), ('blocked', 'Blocked')], default='not_started', max_length=15)),
                    ('notes', models.TextField(blank=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('completed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('session', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='step_states', to='onboarding.onboardingsession')),
                ],
                options={
                    'db_table': 'onboarding_step_states',
                    'constraints': [models.UniqueConstraint(fields=('session', 'step_key'), name='onboarding_one_state_per_step')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('onboarding', '0002_install_session_kind').Migration.operations[2],  # RunPython
        migrations.AddConstraint(
            model_name='onboardingsession',
            constraint=models.CheckConstraint(condition=models.Q(('organization__isnull', False), ('kind', 'install'), _connector='OR'), name='onboarding_tenant_unless_install'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='onboardingsession',
            name='organization',
            field=models.ForeignKey(blank=True, help_text='The tenant the session belongs to (empty for the Setup Assistant).', null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='onboarding_sessions', to='core.organization'),
        ),
    ]
