# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 5 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('scheduling', '0001_initial'), ('scheduling', '0002_add_psa_ticket_and_alerts'), ('scheduling', '0003_schedulerwallboard'), ('scheduling', '0004_scheduledtask_alert_before_unit'), ('scheduling', '0005_encrypt_hash_wallboard_token')]

    initial = True

    dependencies = [
        ('core', '0036_add_inventory_scheduling_flags'),
        ('integrations', '0019_add_psa_ticket_and_alerts'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ScheduledTask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('description', models.TextField(blank=True)),
                    ('priority', models.CharField(choices=[('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('urgent', 'Urgent')], default='normal', max_length=10)),
                    ('due_date', models.DateTimeField(blank=True, null=True)),
                    ('recurrence', models.CharField(choices=[('none', 'None (one-time)'), ('daily', 'Daily'), ('weekly', 'Weekly'), ('biweekly', 'Bi-weekly'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('custom', 'Custom')], default='none', max_length=20)),
                    ('recurrence_interval_days', models.IntegerField(blank=True, help_text='Number of days between occurrences (used when recurrence=custom)', null=True)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('in_progress', 'In Progress'), ('completed', 'Completed'), ('overdue', 'Overdue'), ('cancelled', 'Cancelled'), ('skipped', 'Skipped')], default='pending', max_length=20)),
                    ('require_all_signoffs', models.BooleanField(default=False, help_text='Require all assigned users to sign off before marking complete')),
                    ('is_template', models.BooleanField(default=False)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='scheduled_tasks', to='core.organization')),
                    ('parent_task', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='child_instances', to='scheduling.scheduledtask')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_tasks', to=settings.AUTH_USER_MODEL)),
                    ('completed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='completed_tasks', to=settings.AUTH_USER_MODEL)),
                    ('tags', models.ManyToManyField(blank=True, related_name='scheduled_tasks', to='core.tag')),
                    ('assigned_to', models.ManyToManyField(blank=True, related_name='assigned_tasks', through='scheduling.TaskAssignment', to=settings.AUTH_USER_MODEL)),
                    ('alert_before_hours', models.PositiveIntegerField(default=24, help_text='Send an alert this many hours before the due date')),
                    ('alert_email', models.BooleanField(default=True, help_text='Send email alerts for this task')),
                    ('alert_sms', models.BooleanField(default=False, help_text='Send SMS alerts for this task')),
                    ('last_alert_sent_at', models.DateTimeField(blank=True, null=True)),
                    ('psa_ticket', models.ForeignKey(blank=True, help_text='Linked PSA/helpdesk ticket (optional)', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='scheduled_tasks', to='integrations.psaticket')),
                    ('alert_before_unit', models.CharField(choices=[('hours', 'hours'), ('days', 'days')], default='hours', help_text='How the lead time was entered. Display only — `alert_before_hours` is what alerting uses.', max_length=10)),
                ],
                options={
                    'verbose_name': 'Scheduled Task',
                    'verbose_name_plural': 'Scheduled Tasks',
                    'db_table': 'scheduling_tasks',
                    'ordering': ['due_date', 'priority', 'title'],
                },
            ),
            migrations.CreateModel(
                name='TaskAssignment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('acknowledged', models.BooleanField(default=False)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('task', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='task_assignments', to='scheduling.scheduledtask')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='task_assignments', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Task Assignment',
                    'verbose_name_plural': 'Task Assignments',
                    'db_table': 'scheduling_assignments',
                    'unique_together': {('task', 'user')},
                },
            ),
            migrations.CreateModel(
                name='TaskComment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField()),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('task', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='comments', to='scheduling.scheduledtask')),
                    ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='task_comments', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Task Comment',
                    'verbose_name_plural': 'Task Comments',
                    'db_table': 'scheduling_comments',
                    'ordering': ['created_at'],
                },
            ),
            migrations.CreateModel(
                name='SchedulerWallboard',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('is_enabled', models.BooleanField(default=False, help_text='Off by default. While off, the public URL returns 404.')),
                    ('token', vault.secret_fields.EncryptedTextField(blank=True, help_text='Random component of the public URL (encrypted at rest). Rotating it breaks every existing link immediately.')),
                    ('title', models.CharField(blank=True, help_text='Heading on the board. Defaults to "Schedule".', max_length=120)),
                    ('days_ahead', models.PositiveSmallIntegerField(default=1, help_text='How many days to show, starting today. 1 = today only.')),
                    ('refresh_seconds', models.PositiveIntegerField(default=60, help_text='How often the board reloads itself. Minimum 15.')),
                    ('show_client_names', models.BooleanField(default=True, help_text='Show which client each job is for. Turn off if the screen is visible to visitors.')),
                    ('show_technician_names', models.BooleanField(default=True)),
                    ('show_ticket_numbers', models.BooleanField(default=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='scheduler_wallboards_created', to=settings.AUTH_USER_MODEL)),
                    ('token_hash', models.CharField(editable=False, max_length=64, null=True)),
                ],
                options={
                    'db_table': 'scheduling_wallboards',
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='taskassignment',
            unique_together={('task', 'user')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('scheduling', '0005_encrypt_hash_wallboard_token').Migration.operations[2],  # RunPython
        migrations.AlterField(
            model_name='schedulerwallboard',
            name='token_hash',
            field=models.CharField(db_index=True, editable=False, help_text='HMAC-SHA256 of the token; the public URL is looked up by it.', max_length=64, unique=True),
        ),
    ]
