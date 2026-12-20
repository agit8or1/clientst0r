# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('portal', '0001_initial'), ('portal', '0002_portalstatusphrase'), ('portal', '0003_portal_access_explicit_grants')]

    initial = True

    dependencies = [
        ('accounts', '0076_portal_access_grants'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('psa', '0076_service_request_approvers'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='PortalAnnouncement',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=200)),
                    ('body', models.TextField(blank=True, help_text='Plain-text body. Rendered with newlines preserved.')),
                    ('severity', models.CharField(choices=[('info', 'Info'), ('success', 'Success'), ('warning', 'Warning'), ('danger', 'Critical')], default='info', help_text='Visual treatment — info (blue), success (green), warning (yellow), danger (red).', max_length=20)),
                    ('is_active', models.BooleanField(default=True, help_text='Inactive announcements are hidden from the portal regardless of expiry.')),
                    ('expires_at', models.DateTimeField(blank=True, help_text='If set, announcement is hidden after this time. Leave blank for no expiry.', null=True)),
                    ('is_dismissable', models.BooleanField(default=True, help_text='When true, portal users can hide the banner for themselves (stored per-session). Critical announcements should set this to False.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='portal_announcements_created', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='Client org whose portal users should see this banner.', on_delete=django.db.models.deletion.CASCADE, related_name='portal_announcements', to='core.organization')),
                ],
                options={
                    'db_table': 'portal_announcements',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active', '-created_at'], name='portal_anno_organiz_a1b106_idx'), models.Index(fields=['expires_at'], name='portal_anno_expires_c6c70b_idx')],
                },
            ),
            migrations.CreateModel(
                name='PortalStatusPhrase',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('phrase', models.CharField(choices=[('received', 'Received'), ('in_progress', 'In progress'), ('waiting_on_customer', 'Waiting for you'), ('waiting_approval', 'Waiting for approval'), ('resolved', 'Resolved')], max_length=30)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('status', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='portal_phrase', to='psa.ticketstatus')),
                ],
                options={
                    'verbose_name': 'Portal status phrase',
                    'verbose_name_plural': 'Portal status phrases',
                    'db_table': 'portal_status_phrases',
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('portal', '0003_portal_access_explicit_grants').Migration.operations[0],  # RunPython
    ]
