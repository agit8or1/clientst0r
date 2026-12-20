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

    replaces = [('statuspage', '0001_initial'), ('statuspage', '0002_maintenancewindow'), ('statuspage', '0003_statuspageincident_incidentupdate'), ('statuspage', '0004_statuspage_visibility_alter_statuspage_is_enabled'), ('statuspage', '0005_encrypt_hash_link_token')]

    initial = True

    dependencies = [
        ('core', '0066_alter_scheduledtask_task_type'),
        ('monitoring', '0012_monitorcheck'),
        ('psa', '0062_ticket_is_status_page'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='StatusPage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('is_enabled', models.BooleanField(default=False, help_text='Off by default. While off, the URL returns 404.')),
                    ('token', vault.secret_fields.EncryptedTextField(blank=True, help_text='Random component of the public URL (encrypted at rest). Rotating it breaks every existing link immediately.')),
                    ('title', models.CharField(blank=True, help_text='Heading on the page. Defaults to "Service status".', max_length=120)),
                    ('intro', models.TextField(blank=True, help_text='Optional paragraph under the heading. Plain text.')),
                    ('show_uptime', models.BooleanField(default=True, help_text='Show 30 / 90 / 365-day uptime percentages per service.')),
                    ('show_response_time', models.BooleanField(default=False, help_text='Show the last response time. Off by default — it invites questions that a status page cannot answer.')),
                    ('refresh_seconds', models.PositiveIntegerField(default=120, help_text='How often the page reloads itself. Minimum 30.')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='status_pages_created', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Leave empty for a page not tied to one client.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='status_pages', to='core.organization')),
                    ('visibility', models.CharField(choices=[('public', 'Public — anyone with the link'), ('portal', 'Portal — signed-in client users only')], default='public', help_text='Public pages are read by anyone holding the link. Portal pages are read only by signed-in users of the client they belong to, and their link does not work anonymously.', max_length=10)),
                    ('token_hash', models.CharField(editable=False, max_length=64, null=True)),
                ],
                options={
                    'db_table': 'statuspage_pages',
                    'ordering': ['organization__name', 'title'],
                },
            ),
            migrations.CreateModel(
                name='StatusPageService',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('display_name', models.CharField(help_text='What the public sees. Never the monitor name or its URL.', max_length=120)),
                    ('description', models.CharField(blank=True, help_text='Optional one-liner, e.g. "Webmail and calendar".', max_length=255)),
                    ('sort_order', models.PositiveIntegerField(default=0)),
                    ('is_visible', models.BooleanField(default=True, help_text='Hide without deleting — keeps the history if you re-show it.')),
                    ('monitor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='status_page_entries', to='monitoring.websitemonitor')),
                    ('page', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='services', to='statuspage.statuspage')),
                ],
                options={
                    'db_table': 'statuspage_services',
                    'ordering': ['sort_order', 'display_name'],
                    'unique_together': {('page', 'monitor')},
                },
            ),
            migrations.CreateModel(
                name='MaintenanceWindow',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=160)),
                    ('body', models.TextField(blank=True, help_text='What is happening and what the client should expect. Plain text — this is read by people outside the business.')),
                    ('starts_at', models.DateTimeField()),
                    ('ends_at', models.DateTimeField()),
                    ('is_cancelled', models.BooleanField(default=False, help_text='Called off. Stays on the page as cancelled rather than vanishing, so anyone who read the original notice can see it is no longer happening.')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='maintenance_windows_created', to=settings.AUTH_USER_MODEL)),
                    ('page', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='maintenance_windows', to='statuspage.statuspage')),
                    ('services', models.ManyToManyField(blank=True, help_text='Leave empty if the work affects everything on the page.', related_name='maintenance_windows', to='statuspage.statuspageservice')),
                ],
                options={
                    'db_table': 'statuspage_maintenance_windows',
                    'ordering': ['-starts_at'],
                },
            ),
            migrations.CreateModel(
                name='StatusPageIncident',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(help_text='What the public sees. Not the ticket subject.', max_length=200)),
                    ('started_at', models.DateTimeField()),
                    ('resolved_at', models.DateTimeField(blank=True, help_text='Set when the incident is over. Until then it reads as ongoing.', null=True)),
                    ('root_cause', models.TextField(blank=True, help_text='Optional, published once known. Plain text.')),
                    ('is_published', models.BooleanField(default=True, help_text='Unpublish to pull it from the page without deleting the record and its updates.')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='status_page_incidents_created', to=settings.AUTH_USER_MODEL)),
                    ('page', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='incidents', to='statuspage.statuspage')),
                    ('services', models.ManyToManyField(blank=True, help_text='Leave empty if the incident affected everything on the page.', related_name='incidents', to='statuspage.statuspageservice')),
                    ('ticket', models.ForeignKey(blank=True, help_text='Optional. Links the published incident back to the work.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='status_page_incidents', to='psa.ticket')),
                ],
                options={
                    'db_table': 'statuspage_incidents',
                    'ordering': ['-started_at'],
                },
            ),
            migrations.CreateModel(
                name='IncidentUpdate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('stage', models.CharField(choices=[('investigating', 'Investigating'), ('identified', 'Identified'), ('monitoring', 'Monitoring'), ('resolved', 'Resolved')], default='investigating', max_length=20)),
                    ('body', models.TextField()),
                    ('posted_at', models.DateTimeField(auto_now_add=True)),
                    ('posted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='incident_updates_posted', to=settings.AUTH_USER_MODEL)),
                    ('incident', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='updates', to='statuspage.statuspageincident')),
                ],
                options={
                    'db_table': 'statuspage_incident_updates',
                    'ordering': ['posted_at'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('statuspage', '0005_encrypt_hash_link_token').Migration.operations[2],  # RunPython
        migrations.AlterField(
            model_name='statuspage',
            name='token_hash',
            field=models.CharField(db_index=True, editable=False, help_text='HMAC-SHA256 of the token; the public URL is looked up by it.', max_length=64, unique=True),
        ),
    ]
