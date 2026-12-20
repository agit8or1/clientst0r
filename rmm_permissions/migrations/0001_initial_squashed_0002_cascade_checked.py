# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('rmm_permissions', '0001_initial'), ('rmm_permissions', '0002_cascade_checked')]

    initial = True

    dependencies = [
        ('accounts', '0083_hardware_keys'),
        ('psa', '0076_service_request_approvers'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='RMMApproval',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('action', models.CharField(max_length=40)),
                    ('device_key', models.CharField(blank=True, help_text='e.g. integrations.rmmdevice:12', max_length=80)),
                    ('device_label', models.CharField(blank=True, max_length=255)),
                    ('digest', models.CharField(blank=True, help_text="The caller's digest of the exact operation; approval binds to it.", max_length=64)),
                    ('summary', models.CharField(blank=True, max_length=500)),
                    ('approval_level', models.CharField(choices=[('peer', 'peer'), ('l3', 'l3'), ('platform_admin', 'platform_admin')], max_length=20)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('consumed', 'Consumed'), ('expired', 'Expired'), ('cancelled', 'Cancelled')], default='pending', max_length=10)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_note', models.CharField(blank=True, max_length=300)),
                    ('consumed_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('expires_at', models.DateTimeField()),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rmm_approvals', to='core.organization')),
                    ('requester', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                ],
                options={
                    'db_table': 'rmm_approvals',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['requester', 'organization', 'action', 'status'], name='rmm_approva_request_002cb6_idx')],
                },
            ),
            migrations.CreateModel(
                name='RMMPermissionOverride',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('action', models.CharField(help_text="An RMM action key, or '*' (deny / require approval).", max_length=40)),
                    ('effect', models.CharField(choices=[('allow', 'Allow'), ('deny', 'Deny'), ('require_approval', 'Require approval')], max_length=20)),
                    ('approval_level', models.CharField(blank=True, choices=[('peer', 'peer'), ('l3', 'l3'), ('platform_admin', 'platform_admin')], default='', max_length=20)),
                    ('reason', models.CharField(blank=True, max_length=300)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('active', 'Active'), ('revoked', 'Revoked'), ('rejected', 'Rejected')], default='active', max_length=10)),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('lift_requested_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('lift_requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Empty = every customer (deny / require approval only).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='rmm_permission_overrides', to='core.organization')),
                    ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('role_template', models.ForeignKey(blank=True, help_text='Matches technicians whose global role is this template.', null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='rmm_permission_overrides', to='accounts.roletemplate')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='rmm_permission_overrides', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'rmm_permission_overrides',
                    'ordering': ['-created_at'],
                    'constraints': [models.CheckConstraint(condition=models.Q(('user__isnull', False), ('role_template__isnull', False), _negated=True), name='rmm_override_one_subject')],
                },
            ),
        ]),
    ]
