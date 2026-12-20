# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 12 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('tech_access', '0001_initial'), ('tech_access', '0002_seed_presets'), ('tech_access', '0003_protected_account_email'), ('tech_access', '0004_superuser_grant_policy'), ('tech_access', '0005_assignment_approval_and_revoker'), ('tech_access', '0006_rmm_tier_protected_changes'), ('tech_access', '0007_protectedchange_app_connection'), ('tech_access', '0008_access_groups'), ('tech_access', '0009_seed_default_access_groups'), ('tech_access', '0010_techniciangroup_feature_permissions'), ('tech_access', '0011_default_group_feature_permissions'), ('tech_access', '0012_protected_change_audit_prune')]

    initial = True

    dependencies = [
        ('accounts', '0067_userprofile_last_global_view_at'),
        ('core', '0117_scheduledtask_audit_chain'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='DetectionSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('enabled', models.BooleanField(default=True)),
                    ('thresholds', models.JSONField(blank=True, default=dict)),
                    ('recipients', models.TextField(blank=True, help_text='Extra alert e-mail addresses, one per line.')),
                    ('notify_customers', models.BooleanField(default=False, help_text='Also send each affected customer a short report.')),
                    ('containment', models.JSONField(blank=True, default=dict, help_text='Per level (1/2/3): "alert" or "contain".')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                ],
                options={
                    'db_table': 'tech_access_detection_settings',
                },
            ),
            migrations.CreateModel(
                name='AccessPreset',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.SlugField(blank=True, help_text='Set on built-in presets only (l1, l2, l3).', max_length=40, null=True, unique=True)),
                    ('name', models.CharField(max_length=100, unique=True)),
                    ('level', models.PositiveSmallIntegerField(default=1, help_text='1, 2 or 3; for ordering and reports.')),
                    ('description', models.TextField(blank=True)),
                    ('capabilities', models.JSONField(default=dict)),
                    ('builtin', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('based_on', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='clones', to='tech_access.accesspreset')),
                ],
                options={
                    'db_table': 'tech_access_presets',
                    'ordering': ['level', 'name'],
                },
            ),
            migrations.CreateModel(
                name='CustomerAccessPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('restricted', models.JSONField(blank=True, default=list, help_text='Capabilities switched off at this customer for every technician.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('default_preset', models.ForeignKey(blank=True, help_text='Offered first when assigning a technician to this customer.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='tech_access.accesspreset')),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='tech_access_policy', to='core.organization')),
                ],
                options={
                    'db_table': 'tech_access_customer_policies',
                },
            ),
            migrations.CreateModel(
                name='ExplicitDeny',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('capability', models.CharField(help_text="A catalog key, or '*' for everything.", max_length=40)),
                    ('reason', models.CharField(blank=True, max_length=200)),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Empty = at every customer.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tech_access_denies', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tech_access_denies',
                },
            ),
            migrations.CreateModel(
                name='ProtectedChange',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('assignment', 'Technician access assignment'), ('preset', 'Preset capabilities'), ('group_members', 'Group membership'), ('business_mapping', 'RMM business mapping'), ('approvers', 'Approvers'), ('recovery_contact', 'Recovery contact'), ('provider_destination', 'AI provider destination'), ('security_limits', 'Security limits'), ('account_email', 'Account e-mail address'), ('superuser_grant', 'Superuser grant'), ('superuser_policy', 'Superuser-grant approval policy'), ('global_role', 'Global role with an RMM tier'), ('rmm_tier', 'Role template RMM tier'), ('app_connection', 'Connected application: elevated permission'), ('audit_prune', 'Audit log clean-up')], max_length=30)),
                    ('summary', models.CharField(max_length=300)),
                    ('payload', models.JSONField(default=dict)),
                    ('widening', models.JSONField(blank=True, default=list, help_text='What it grants beyond the current state.')),
                    ('affected_users', models.JSONField(blank=True, default=list)),
                    ('requested_at', models.DateTimeField(auto_now_add=True)),
                    ('requester_reauth_at', models.DateTimeField(blank=True, null=True)),
                    ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('reviewer_reauth_at', models.DateTimeField(blank=True, null=True)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('applied', 'Applied'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled'), ('expired', 'Expired')], default='pending', max_length=12)),
                    ('notified', models.JSONField(blank=True, default=list, help_text='Verified contacts told about this change.')),
                    ('expires_at', models.DateTimeField()),
                    ('requested_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('target_user', models.ForeignKey(blank=True, help_text='The technician whose access widens, if one.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tech_access_protected_changes',
                    'ordering': ['-requested_at'],
                },
            ),
            migrations.CreateModel(
                name='ProtectionSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('recovery_email', models.EmailField(blank=True, help_text='Verified security contact told about every protected change.', max_length=254)),
                    ('recovery_verified_at', models.DateTimeField(blank=True, null=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('approvers', models.ManyToManyField(blank=True, help_text='Empty = every active superuser.', related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('superuser_grant_requires_approval', models.BooleanField(default=False, help_text="Granting superuser takes a second administrator's approval. Turning this off is itself a protected change.")),
                ],
                options={
                    'db_table': 'tech_access_protection_settings',
                },
            ),
            migrations.CreateModel(
                name='TechnicianGroup',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=100, unique=True)),
                    ('description', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('members', models.ManyToManyField(blank=True, related_name='technician_groups', to=settings.AUTH_USER_MODEL)),
                    ('all_customers', models.BooleanField(default=True, help_text='The role applies at every customer; otherwise only at the customers chosen.')),
                    ('customers', models.ManyToManyField(blank=True, help_text='With "all customers" off: the customers (and their subsidiaries) the role applies at.', related_name='access_groups', to='core.organization')),
                    ('role_template', models.ForeignKey(blank=True, help_text='Internal role every member holds at the customers below. Empty = no role (presets only).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='access_groups', to='accounts.roletemplate')),
                    ('seed_key', models.SlugField(blank=True, default='', help_text='Set on the default groups only.', max_length=40)),
                    ('updated_at', models.DateTimeField(auto_now=True, null=True)),
                    ('feature_permissions', models.JSONField(blank=True, default=list, help_text='Permission keys every member holds at the customers below, in addition to the role (accounts.group_features).')),
                ],
                options={
                    'db_table': 'tech_access_groups',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='TheftAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('rule', models.CharField(max_length=40)),
                    ('window', models.CharField(max_length=10)),
                    ('observed', models.BigIntegerField()),
                    ('threshold', models.BigIntegerField()),
                    ('organizations', models.JSONField(blank=True, default=list)),
                    ('contained', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tech_access_theft_alerts',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='Containment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.CharField(max_length=300)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('lifted_at', models.DateTimeField(blank=True, null=True)),
                    ('lifted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('alert', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='tech_access.theftalert')),
                ],
                options={
                    'db_table': 'tech_access_containments',
                },
            ),
            migrations.CreateModel(
                name='ReadEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('ticket', 'Ticket'), ('customer', 'Customer'), ('export', 'Export'), ('diagnostic_bytes', 'Diagnostic bytes')], max_length=20)),
                    ('key', models.CharField(max_length=64)),
                    ('organization_id', models.IntegerField(null=True)),
                    ('channel', models.CharField(default='ui', max_length=10)),
                    ('hour', models.DateTimeField()),
                    ('amount', models.BigIntegerField(default=0)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tech_access_read_events',
                    'indexes': [models.Index(fields=['user', 'kind', 'hour'], name='tech_access_user_id_871815_idx')],
                    'constraints': [models.UniqueConstraint(fields=('user', 'kind', 'key', 'hour'), name='tech_access_read_event_unique')],
                },
            ),
            migrations.CreateModel(
                name='AccessAssignment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('note', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('granted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tech_access_assignments', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tech_access_assignments', to=settings.AUTH_USER_MODEL)),
                    ('preset', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='assignments', to='tech_access.accesspreset')),
                    ('group', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='assignments', to='tech_access.techniciangroup')),
                    ('approved_change', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='tech_access.protectedchange')),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'tech_access_assignments',
                    'ordering': ['organization__name', 'pk'],
                    'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('group__isnull', True), ('user__isnull', False)), models.Q(('group__isnull', False), ('user__isnull', True)), _connector='OR'), name='tech_access_assignment_one_subject')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('tech_access', '0002_seed_presets').Migration.operations[0],  # RunPython
        _historical('tech_access', '0009_seed_default_access_groups').Migration.operations[0],  # RunPython
        _historical('tech_access', '0011_default_group_feature_permissions').Migration.operations[0],  # RunPython
    ]
