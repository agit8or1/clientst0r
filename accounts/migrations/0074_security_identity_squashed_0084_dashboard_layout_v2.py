# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 11 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('accounts', '0074_security_identity'), ('accounts', '0075_security_passkeys'), ('accounts', '0076_portal_access_grants'), ('accounts', '0077_authorization_review'), ('accounts', '0078_authorization_review_items'), ('accounts', '0079_roletemplate_compliance_evidence'), ('accounts', '0080_roletemplate_threat_exposure'), ('accounts', '0081_roletemplate_threat_intel'), ('accounts', '0082_vault_security_permissions'), ('accounts', '0083_hardware_keys'), ('accounts', '0084_dashboard_layout_v2')]

    dependencies = [
        ('accounts', '0073_retire_classic_dashboard'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('core', '0151_upgrade_auto_rehearse'),
        ('vault', '0016_password_encrypted_notes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='break_glass_set_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='break_glass_set_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='is_break_glass',
            field=models.BooleanField(default=False, help_text='Emergency (break-glass) account: every use alerts the administrators.'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='AccessReview',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('status', models.CharField(choices=[('open', 'Open'), ('completed', 'Completed'), ('cancelled', 'Cancelled')], db_index=True, default='open', max_length=20)),
                    ('opened_at', models.DateTimeField(auto_now_add=True)),
                    ('due_at', models.DateTimeField()),
                    ('reminder_sent_at', models.DateTimeField(blank=True, null=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('attestation', models.TextField(blank=True)),
                    ('kept_count', models.PositiveIntegerField(default=0)),
                    ('revoked_count', models.PositiveIntegerField(default=0)),
                    ('completed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('opened_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='access_reviews', to='core.organization')),
                ],
                options={
                    'ordering': ['-opened_at', '-id'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('status', 'open')), fields=('organization',), name='accounts_access_review_one_open_per_org')],
                },
            ),
            migrations.CreateModel(
                name='AccessReviewItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('membership', 'Membership'), ('group', 'Access group'), ('scope', 'Selected-customer scope'), ('assignment', 'Technician access assignment'), ('global', 'Global role (every customer)'), ('superuser', 'Superuser')], max_length=20)),
                    ('username', models.CharField(max_length=150)),
                    ('is_customer_user', models.BooleanField(default=False)),
                    ('access_label', models.CharField(max_length=255)),
                    ('revoke_blocker', models.CharField(blank=True, help_text='Why this entry can not be revoked from the review.', max_length=255)),
                    ('decision', models.CharField(choices=[('pending', 'Pending'), ('keep', 'Keep'), ('revoke', 'Revoke')], default='pending', max_length=10)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('note', models.CharField(blank=True, max_length=500)),
                    ('revoke_applied', models.BooleanField(default=False)),
                    ('revoke_detail', models.CharField(blank=True, max_length=255)),
                    ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='tech_access.accessassignment')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('group', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='tech_access.techniciangroup')),
                    ('membership', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.membership')),
                    ('review', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='accounts.accessreview')),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['is_customer_user', 'username', 'kind', 'id'],
                },
            ),
            migrations.CreateModel(
                name='AccessReviewSchedule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('enabled', models.BooleanField(default=True)),
                    ('interval_days', models.PositiveIntegerField(default=90)),
                    ('due_days', models.PositiveIntegerField(default=14)),
                    ('next_review_at', models.DateTimeField(blank=True, null=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='access_review_schedule', to='core.organization')),
                    ('reviewer', models.ForeignKey(blank=True, help_text='Receives the review reminders (else every superuser).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
            ),
            migrations.CreateModel(
                name='BreakGlassUse',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('username', models.CharField(max_length=150)),
                    ('channel', models.CharField(choices=[('web', 'Web sign-in'), ('mobile', 'Mobile app sign-in'), ('extension', 'Browser extension token'), ('api', 'API key')], default='web', max_length=20)),
                    ('occurred_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.CharField(blank=True, max_length=255)),
                    ('emailed_at', models.DateTimeField(blank=True, null=True)),
                    ('email_attempts', models.PositiveSmallIntegerField(default=0)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('acknowledgement_note', models.CharField(blank=True, max_length=500)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='break_glass_uses', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-occurred_at', '-id'],
                },
            ),
            migrations.CreateModel(
                name='OffboardingRecord',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('username', models.CharField(max_length=150)),
                    ('performed_at', models.DateTimeField(auto_now_add=True)),
                    ('reason', models.CharField(blank=True, max_length=500)),
                    ('summary', models.JSONField(blank=True, default=dict)),
                    ('performed_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('reassigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='offboarding_records', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-performed_at', '-id'],
                },
            ),
            migrations.CreateModel(
                name='CredentialRotationTask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.CharField(max_length=255)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('rotated', 'Rotated'), ('dismissed', 'Dismissed')], db_index=True, default='open', max_length=20)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('note', models.CharField(blank=True, max_length=500)),
                    ('former_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rotation_tasks', to='vault.password')),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('offboarding', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rotation_tasks', to='accounts.offboardingrecord')),
                ],
                options={
                    'ordering': ['status', '-created_at'],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('status', 'open')), fields=('password',), name='accounts_rotation_one_open_per_password')],
                },
            ),
            migrations.CreateModel(
                name='PasskeyCredential',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='The human-readable name of this device.', max_length=64)),
                    ('confirmed', models.BooleanField(default=True, help_text='Is this device ready for use?')),
                    ('credential_id', models.TextField(help_text='base64url credential id from the authenticator')),
                    ('credential_hash', models.CharField(max_length=64, unique=True)),
                    ('public_key', models.BinaryField(help_text='COSE public key as registered')),
                    ('alg', models.IntegerField(help_text='COSE algorithm (-7 ES256, -257 RS256)')),
                    ('sign_count', models.BigIntegerField(default=0)),
                    ('aaguid', models.CharField(blank=True, max_length=36)),
                    ('attestation_format', models.CharField(blank=True, max_length=20)),
                    ('backup_eligible', models.BooleanField(default=False)),
                    ('backup_state', models.BooleanField(default=False)),
                    ('clone_warning', models.BooleanField(default=False, help_text='Set when a sign-in presented a signature counter that did not grow.')),
                    ('last_challenge_hash', models.CharField(blank=True, default='', max_length=64)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('last_used_at', models.DateTimeField(blank=True, null=True)),
                    ('user', models.ForeignKey(help_text='The user that this device belongs to.', on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
                    ('approved_at', models.DateTimeField(blank=True, null=True)),
                    ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('attestation_chain_fingerprint', models.CharField(blank=True, default='', help_text='SHA-256 of the trust root the attestation chained to.', max_length=64)),
                    ('attestation_verified', models.BooleanField(default=False, help_text="The attestation chained to an approved authenticator's trust root.")),
                    ('hardware_class', models.CharField(choices=[('unverified', 'Not an approved hardware key'), ('approved_attested', 'Approved hardware key (attestation verified)'), ('approved_manual', 'Approved hardware key (approved by an administrator, attestation not verified)')], default='unverified', max_length=20)),
                    ('revocation_reason', models.CharField(blank=True, default='', max_length=255)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('security_key', models.BooleanField(default=False, help_text='Registered with the security-key enrolment (attestation requested).')),
                    ('transports', models.CharField(blank=True, default='', help_text='Transports the browser reported (usb, nfc, ble, internal), informational.', max_length=100)),
                ],
                options={
                    'verbose_name': 'Passkey',
                    'ordering': ['created_at'],
                    'abstract': False,
                },
            ),
            migrations.CreateModel(
                name='PortalAccessGrant',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.CharField(choices=[('portal_user', 'Existing portal user: keeps filing and replying to tickets'), ('org_admin', 'Customer administrator (portal admin): keeps organization-wide access'), ('named_approver', 'Named approver of a request type at this customer'), ('restore', 'Restored by an administrator (portal_access_impact --restore)')], max_length=20)),
                    ('source', models.CharField(default='migration', max_length=40)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('membership', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='portal_access_grants', to='accounts.membership')),
                    ('role_template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='accounts.roletemplate')),
                ],
                options={
                    'db_table': 'portal_access_grants',
                    'ordering': ['membership_id', 'pk'],
                    'unique_together': {('membership', 'role_template')},
                },
            ),
            migrations.CreateModel(
                name='AuthorizationRestore',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('action', models.CharField(choices=[('restore_previous', 'Restored the previous reach as an explicit access group'), ('assign_global_role', 'Assigned a global role'), ('make_staff', 'Made the account MSP staff with a global role')], max_length=30)),
                    ('created_role', models.BooleanField(default=False, help_text='The role template was created by the restore.')),
                    ('access_group_id', models.IntegerField(blank=True, help_text='tech_access.TechnicianGroup created by the restore.', null=True)),
                    ('previous_user_type', models.CharField(blank=True, default='', max_length=20)),
                    ('previous_client_scope', models.CharField(blank=True, default='', max_length=20)),
                    ('previous_scope_org_ids', models.JSONField(blank=True, null=True)),
                    ('permissions', models.JSONField(blank=True, default=list, help_text='Permission keys the restore granted.')),
                    ('organization_ids', models.JSONField(blank=True, help_text='Customers the grant covers; null = every customer.', null=True)),
                    ('source', models.CharField(default='review_screen', max_length=40)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('reverted_at', models.DateTimeField(blank=True, null=True)),
                    ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('previous_global_role', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.roletemplate')),
                    ('reverted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('role_template', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.roletemplate')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'accounts_authorization_restores',
                    'ordering': ['-created_at', '-pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='rolereviewitem',
            name='reason',
            field=models.CharField(choices=[('staff_no_global_role', 'MSP staff without a global role (reach decided by memberships)'), ('legacy_owner_role', 'Owner role without a template'), ('legacy_admin_role', 'Admin role without a template'), ('customer_internal_role', 'Customer user holds a role with internal-only permissions'), ('customer_legacy_write_role', 'Customer user on a simple Editor / Admin / Owner role'), ('template_overrides_role', 'Role template set together with a different simple role'), ('no_active_owner', 'Organization without an active owner'), ('builtin_customized', 'Built-in role customized; newer definition not applied'), ('superuser_membership', 'Superuser with organization memberships'), ('inactive_user_owner', 'Inactive user is an organization owner'), ('authz_staff_memberships', 'MSP staff without a global role: memberships no longer apply at every client'), ('authz_staff_no_sources', 'MSP staff with no role, membership or access group: no longer reaches every client'), ('authz_django_staff', 'Django staff account without a staff profile: no longer reaches every customer'), ('authz_restricted_scope', 'Assigned / own record scope: no longer widened to the whole customer'), ('other', 'Other')], max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0078_authorization_review_items').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='compliance_evidence',
            field=models.BooleanField(default=False, help_text="Compliance: generate and download evidence packs and manage the customer's compliance frameworks, attestations and reports (customer users: owners and administrators only)."),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0079_roletemplate_compliance_evidence').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_scores',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_details',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_sensitive',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_create_assessments',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_edit_assessments',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_verify_controls',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_evidence',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_findings',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_resolve_findings',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_approve_exceptions',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_accept_risk',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_scoring',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_templates',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_integrations',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_recommendations',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_costs',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_generate_reports',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_publish_reports',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_history',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_notifications',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_export',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_global_dashboard',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_ai_generate',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_confirm_ai',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_approve_ai_adjustments',
            field=models.BooleanField(default=False),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0080_roletemplate_threat_exposure').Migration.operations[25],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='threat_view_intel',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_intel_sources',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_catalog',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_watchlists',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_confirm_applicability',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_mark_not_affected',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_manage_campaigns',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='threat_run_sync',
            field=models.BooleanField(default=False),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0081_roletemplate_threat_intel').Migration.operations[8],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='vault_security_view',
            field=models.BooleanField(default=False, help_text='See vault security incidents, lockdowns and the Vault Security dashboard.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='vault_security_admin',
            field=models.BooleanField(default=False, help_text='Act on vault security: incidents, suspensions, lockdowns and vault security settings.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0082_vault_security_permissions').Migration.operations[2],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ApprovedAuthenticator',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('aaguid', models.CharField(max_length=36, unique=True)),
                    ('name', models.CharField(max_length=100)),
                    ('attestation_required', models.BooleanField(default=True, help_text='Only keys whose attestation chains to the roots below qualify. When off, an administrator may approve individual keys of this model after checking them in person.')),
                    ('trust_roots_pem', models.TextField(blank=True, default='', help_text='PEM attestation root certificate(s) published by the vendor.')),
                    ('notes', models.TextField(blank=True, default='')),
                    ('enabled', models.BooleanField(default=True)),
                    ('added_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('added_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'accounts_approved_authenticator',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='HardwareKeyExemption',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.CharField(max_length=500)),
                    ('hours', models.PositiveSmallIntegerField(default=4)),
                    ('requested_at', models.DateTimeField(auto_now_add=True)),
                    ('approved_at', models.DateTimeField(blank=True, null=True)),
                    ('until', models.DateTimeField(blank=True, null=True)),
                    ('ended_at', models.DateTimeField(blank=True, null=True)),
                    ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ended_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('requested_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'accounts_hardware_key_exemption',
                    'ordering': ['-requested_at'],
                },
            ),
            migrations.CreateModel(
                name='HardwareKeyRequirement',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope', models.CharField(choices=[('user', 'User'), ('role', 'Role'), ('customer', 'Customer'), ('classification', 'Credential classification'), ('credential', 'Credential')], max_length=20)),
                    ('classification', models.CharField(blank=True, default='', max_length=16)),
                    ('password_pk', models.PositiveIntegerField(blank=True, db_index=True, null=True)),
                    ('note', models.CharField(blank=True, default='', max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('role_template', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='accounts.roletemplate')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'accounts_hardware_key_requirement',
                    'ordering': ['scope', 'created_at'],
                },
            ),
            migrations.CreateModel(
                name='HardwareKeySettings',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('mode', models.CharField(choices=[('disabled', 'Disabled'), ('optional', 'Optional: users may register security keys; nothing is required'), ('enforced_by_rules', 'Enforced by rules: the rules below require an approved key for vault secrets')], default='disabled', max_length=20)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Hardware key settings',
                    'verbose_name_plural': 'Hardware key settings',
                    'db_table': 'accounts_hardware_key_settings',
                },
            ),
        ]),
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_layout_v2',
            field=models.JSONField(blank=True, default=dict, help_text='Per-user dashboard grid layouts (schema v2): positions, sizes, visibility, widget settings and figure order for the customer and Global View dashboards.'),
        ),
    ]
