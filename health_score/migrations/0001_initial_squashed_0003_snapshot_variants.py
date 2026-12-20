# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('health_score', '0001_initial'), ('health_score', '0002_threat_exposure_component'), ('health_score', '0003_snapshot_variants')]

    initial = True

    dependencies = [
        ('core', '0108_scheduledtask_backup_health'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='HealthScoreConfig',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('dimension_weights', models.JSONField(blank=True, default=dict, help_text='Dimension key -> weight (0 turns a dimension off).')),
                    ('signal_weights', models.JSONField(blank=True, default=dict, help_text='Signal key -> weight inside its dimension (0 turns it off).')),
                    ('ok_threshold', models.PositiveSmallIntegerField(default=75, help_text='A value at or above this is healthy.')),
                    ('warn_threshold', models.PositiveSmallIntegerField(default=50, help_text='At or above this (and below healthy): needs attention. Below: critical.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(blank=True, help_text='Empty = the default for every client without its own configuration.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='health_score_config', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('include_threat_exposure', models.BooleanField(default=False, help_text='Add the Threat & Exposure risk score (inverted) to the Security dimension.')),
                ],
                options={
                    'verbose_name': 'health score configuration',
                },
            ),
            migrations.CreateModel(
                name='CustomerHealthSnapshot',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('date', models.DateField(default=django.utils.timezone.localdate)),
                    ('computed_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('overall', models.FloatField(blank=True, help_text='Weighted over the dimensions with known data only; null when none is known.', null=True)),
                    ('status', models.CharField(default='unknown', max_length=10)),
                    ('known_dimensions', models.PositiveSmallIntegerField(default=0)),
                    ('total_dimensions', models.PositiveSmallIntegerField(default=0)),
                    ('dimensions', models.JSONField(blank=True, default=dict, help_text='Per dimension: value, status, weight and every signal with its contributing records.')),
                    ('client', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='health_snapshots', to='core.organization')),
                    ('variants', models.JSONField(blank=True, default=dict, help_text='Headline figures per combination of permissions a viewer may lack.')),
                ],
                options={
                    'ordering': ['-date', '-computed_at'],
                    'indexes': [models.Index(fields=['client', '-date'], name='health_scor_client__77a2cb_idx')],
                    'constraints': [models.UniqueConstraint(fields=('client', 'date'), name='health_snapshot_client_date')],
                },
            ),
        ]),
    ]
