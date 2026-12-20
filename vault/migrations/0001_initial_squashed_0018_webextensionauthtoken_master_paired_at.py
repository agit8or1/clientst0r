# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 18 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('vault', '0001_initial'), ('vault', '0002_password_expires_at_and_more'), ('vault', '0003_personalvault'), ('vault', '0004_passwordfolder_password_folder_and_more'), ('vault', '0005_password_database_host_password_database_name_and_more'), ('vault', '0006_add_password_breach_checking'), ('vault', '0007_add_custom_fields_to_password'), ('vault', '0008_add_password_strength_score'), ('vault', '0009_increase_url_field_length'), ('vault', '0010_add_system_package_scan'), ('vault', '0011_password_client_access_mode_and_more'), ('vault', '0012_vaultaccessrule'), ('vault', '0013_password_requires_reveal_approval_vaultrevealrequest'), ('vault', '0014_webextensionauthtoken'), ('vault', '0015_hash_extension_tokens_encrypt_license'), ('vault', '0016_password_encrypted_notes'), ('vault', '0017_vaultaccessrule_require_reauth'), ('vault', '0018_webextensionauthtoken_master_paired_at')]

    initial = True

    dependencies = [
        ('core', '0059_systemsetting_psa_auto_push_recurring_invoices'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Password',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('username', models.CharField(blank=True, max_length=255)),
                    ('url', models.URLField(blank=True, max_length=2000)),
                    ('notes', models.TextField(blank=True)),
                    ('encrypted_password', models.TextField()),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='passwords_created', to=settings.AUTH_USER_MODEL)),
                    ('last_modified_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='passwords_modified', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='passwords', to='core.organization')),
                    ('tags', models.ManyToManyField(blank=True, related_name='passwords', to='core.tag')),
                    ('expires_at', models.DateTimeField(blank=True, help_text='Password expiration date', null=True)),
                    ('expiry_notification_sent', models.BooleanField(default=False)),
                    ('is_personal', models.BooleanField(default=False, help_text='Personal password (My Vault)')),
                    ('otp_issuer', models.CharField(blank=True, max_length=255)),
                    ('otp_secret', models.TextField(blank=True, help_text='Encrypted TOTP secret')),
                    ('password_type', models.CharField(choices=[('api_key', 'API Key'), ('credit_card', 'Credit Card'), ('database', 'Database'), ('email', 'Email Account'), ('ftp', 'FTP/SFTP'), ('network_device', 'Network Device'), ('otp', 'OTP/TOTP (2FA)'), ('other', 'Other'), ('server', 'Server/VPS'), ('software_license', 'Software License'), ('ssh_key', 'SSH Key'), ('vpn', 'VPN'), ('website', 'Website Login'), ('wifi', 'WiFi Network'), ('windows_ad', 'Windows/Active Directory')], default='website', max_length=20)),
                    ('personal_owner', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='personal_passwords', to=settings.AUTH_USER_MODEL)),
                    ('folder', models.ForeignKey(blank=True, help_text='Password folder for organization', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='passwords', to='vault.passwordfolder')),
                    ('database_host', models.CharField(blank=True, help_text='Database hostname', max_length=255)),
                    ('database_name', models.CharField(blank=True, help_text='Database name', max_length=255)),
                    ('database_port', models.CharField(blank=True, help_text='Database port', max_length=10)),
                    ('database_type', models.CharField(blank=True, help_text='Database type (MySQL, PostgreSQL, etc.)', max_length=50)),
                    ('domain', models.CharField(blank=True, help_text='Domain name for Windows/AD', max_length=255)),
                    ('email_port', models.CharField(blank=True, help_text='Email port', max_length=10)),
                    ('email_server', models.CharField(blank=True, help_text='Email server (IMAP/SMTP)', max_length=255)),
                    ('license_key', models.TextField(blank=True, help_text='Software license key')),
                    ('ssh_host', models.CharField(blank=True, help_text='SSH hostname/IP', max_length=255)),
                    ('ssh_port', models.CharField(blank=True, default='22', help_text='SSH port', max_length=10)),
                    ('custom_fields', models.JSONField(blank=True, default=dict, help_text='Additional custom data (e.g., breach scan frequency)')),
                    ('strength_score', models.IntegerField(default=0, help_text='Password strength score (0=weak, 100=strong)')),
                    ('client_access_mode', models.CharField(choices=[('none', 'Staff only — never shown in client portal'), ('all_org', 'All members of the client organization'), ('specific_users', 'Specific portal users (explicit list)'), ('org_admin_managed', 'Delegated — the client org admin manages access')], default='none', help_text='Who within the client org can see this password in the portal.', max_length=20)),
                    ('client_allowed_users', models.ManyToManyField(blank=True, help_text='Explicit user list — only honoured when access_mode="specific_users".', related_name='vault_passwords_granted', to=settings.AUTH_USER_MODEL)),
                    ('client_visible', models.BooleanField(default=False, help_text='If False, this password never appears in the customer portal — regardless of access mode.')),
                    ('requires_reveal_approval', models.BooleanField(default=False, help_text="When set, revealing this password requires an approved VaultRevealRequest (or an explicit break-glass override) rather than just the requester's permissions.")),
                ],
                options={
                    'db_table': 'passwords',
                    'ordering': ['title'],
                    'indexes': [models.Index(fields=['organization', 'title'], name='passwords_organiz_93236e_idx')],
                },
            ),
            migrations.CreateModel(
                name='PasswordRelation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('relation_type', models.CharField(choices=[('asset', 'Asset'), ('document', 'Document'), ('contact', 'Contact'), ('integration', 'Integration')], max_length=50)),
                    ('relation_id', models.PositiveIntegerField()),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='relations', to='vault.password')),
                ],
                options={
                    'db_table': 'password_relations',
                    'indexes': [models.Index(fields=['relation_type', 'relation_id'], name='password_re_relatio_659ff3_idx')],
                    'unique_together': {('password', 'relation_type', 'relation_id')},
                },
            ),
            migrations.CreateModel(
                name='PersonalVault',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('encrypted_content', models.TextField()),
                    ('category', models.CharField(blank=True, help_text='Optional: Organize, Notes, Snippets, etc.', max_length=100)),
                    ('is_favorite', models.BooleanField(default=False)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='personal_vault_items', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'personal_vault',
                    'ordering': ['-is_favorite', '-updated_at'],
                    'indexes': [models.Index(fields=['user', 'title'], name='personal_va_user_id_7f83c2_idx'), models.Index(fields=['user', 'is_favorite'], name='personal_va_user_id_dffeb4_idx')],
                },
            ),
            migrations.CreateModel(
                name='PasswordFolder',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=100)),
                    ('description', models.TextField(blank=True)),
                    ('color', models.CharField(default='#6c757d', help_text='Hex color for folder icon', max_length=7)),
                    ('icon', models.CharField(default='fa-folder', help_text='FontAwesome icon class', max_length=50)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='password_folders', to='core.organization')),
                    ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='subfolders', to='vault.passwordfolder')),
                ],
                options={
                    'db_table': 'password_folders',
                    'ordering': ['name'],
                    'indexes': [models.Index(fields=['organization', 'parent'], name='password_fo_organiz_6a502c_idx')],
                    'unique_together': {('organization', 'name', 'parent')},
                },
            ),
            migrations.CreateModel(
                name='PasswordBreachCheck',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('checked_at', models.DateTimeField(auto_now_add=True)),
                    ('is_breached', models.BooleanField(default=False)),
                    ('breach_count', models.PositiveIntegerField(default=0, help_text='Number of times password found in breaches')),
                    ('breach_source', models.CharField(default='haveibeenpwned', help_text='Source of breach data', max_length=50)),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='breach_checks', to='vault.password')),
                ],
                options={
                    'db_table': 'password_breach_checks',
                    'ordering': ['-checked_at'],
                    'indexes': [models.Index(fields=['password', '-checked_at'], name='password_br_passwor_721c30_idx'), models.Index(fields=['is_breached'], name='password_br_is_brea_383a70_idx')],
                },
            ),
            migrations.CreateModel(
                name='VaultAccessRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('description', models.TextField(blank=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('priority', models.PositiveIntegerField(default=100, help_text='Lower number = checked first.')),
                    ('effect', models.CharField(choices=[('allow', 'Allow access'), ('deny', 'Deny access')], default='allow', max_length=20)),
                    ('scope', models.CharField(choices=[('item', 'Specific Password'), ('user', 'Specific User'), ('organization', 'Organization')], max_length=20)),
                    ('allowed_countries', models.JSONField(blank=True, default=list, help_text='ISO codes that pass. Empty = no country restriction. Example: ["US", "CA", "GB"].')),
                    ('blocked_countries', models.JSONField(blank=True, default=list, help_text='ISO codes that fail (overrides allowed_countries).')),
                    ('allowed_cidrs', models.JSONField(blank=True, default=list, help_text='Source IP CIDRs that pass. Empty = no IP restriction. Example: ["10.0.0.0/8", "203.0.113.0/24"].')),
                    ('blocked_cidrs', models.JSONField(blank=True, default=list, help_text='Source IP CIDRs that fail (overrides allowed_cidrs).')),
                    ('allowed_weekdays', models.JSONField(blank=True, default=list, help_text='List of weekday integers 0=Monday .. 6=Sunday. Empty = all days allowed.')),
                    ('allowed_hour_start', models.TimeField(blank=True, help_text='Earliest hour (in `timezone`) that access is allowed. Blank = no time floor.', null=True)),
                    ('allowed_hour_end', models.TimeField(blank=True, help_text='Latest hour. Blank = no time ceiling.', null=True)),
                    ('timezone', models.CharField(default='UTC', help_text='IANA timezone name for the time window.', max_length=60)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='Tenant that owns the rule. For organization-scoped rules this is also the target.', on_delete=django.db.models.deletion.CASCADE, related_name='vault_access_rules', to='core.organization')),
                    ('target_password', models.ForeignKey(blank=True, help_text='Required when scope=item.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='access_rules', to='vault.password')),
                    ('target_user', models.ForeignKey(blank=True, help_text='Required when scope=user.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='vault_access_rules', to=settings.AUTH_USER_MODEL)),
                    ('require_reauth', models.BooleanField(default=False, help_text='Require a fresh password (and authenticator) confirmation before a secret is shown.')),
                ],
                options={
                    'db_table': 'vault_access_rules',
                    'ordering': ['priority', '-updated_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='vault_acces_organiz_8aedeb_idx'), models.Index(fields=['scope', 'is_active'], name='vault_acces_scope_94bcec_idx')],
                },
            ),
            migrations.CreateModel(
                name='VaultRevealRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('requested_at', models.DateTimeField(auto_now_add=True)),
                    ('justification', models.TextField(help_text='Why the requester needs to reveal this password.')),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('approved', 'Approved'), ('denied', 'Denied'), ('cancelled', 'Cancelled'), ('expired', 'Expired')], default='pending', max_length=20)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_notes', models.TextField(blank=True)),
                    ('is_break_glass', models.BooleanField(default=False, help_text='True when the requester self-approved via the emergency break-glass flow. Logs harder + auto-notifies admins.')),
                    ('expires_at', models.DateTimeField(blank=True, help_text='When the approved reveal window closes. Default: 1 hour after approval. Reveals after this point require a fresh request.', null=True)),
                    ('revealed_at', models.DateTimeField(blank=True, help_text='When the requester actually revealed the password using this approval. Single-use (cleared on use).', null=True)),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='vault_reveal_decisions', to=settings.AUTH_USER_MODEL)),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='reveal_requests', to='vault.password')),
                    ('requester', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_reveal_requests', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_reveal_requests',
                    'ordering': ['-requested_at'],
                    'indexes': [models.Index(fields=['password', 'status'], name='vault_revea_passwor_03f031_idx'), models.Index(fields=['requester', '-requested_at'], name='vault_revea_request_cd3a2c_idx'), models.Index(fields=['status', 'expires_at'], name='vault_revea_status_161ae1_idx')],
                },
            ),
            migrations.CreateModel(
                name='WebExtensionAuthToken',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('label', models.CharField(blank=True, help_text='User-friendly label (e.g. "Chrome on Mac").', max_length=120)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('last_used_at', models.DateTimeField(blank=True, null=True)),
                    ('expires_at', models.DateTimeField(help_text='Hard expiry. Tokens past this point cannot authenticate.')),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='Optional organization pin. NULL = token honours the X-Organization-Id header per request.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='extension_tokens', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='extension_tokens', to=settings.AUTH_USER_MODEL)),
                    ('token_hash', models.CharField(db_index=True, help_text='HMAC-SHA256 of the bearer token. The token itself is returned to the extension once and never stored.', max_length=64, unique=True)),
                    ('token_prefix', models.CharField(blank=True, help_text='First characters of the token, for identification only.', max_length=12)),
                    ('master_paired_at', models.DateTimeField(blank=True, help_text='When the extension collected its master-password verification key (once per token; re-pair = new token).', null=True)),
                ],
                options={
                    'db_table': 'vault_webextension_tokens',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['user', '-created_at'], name='vault_webex_user_id_e43a76_idx'), models.Index(fields=['expires_at'], name='vault_webex_expires_b907a7_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='passwordrelation',
            unique_together={('password', 'relation_type', 'relation_id')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='passwordfolder',
            unique_together={('organization', 'name', 'parent')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0015_hash_extension_tokens_encrypt_license').Migration.operations[3],  # RunPython
        migrations.AlterField(
            model_name='password',
            name='license_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Software license key (encrypted at rest)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0015_hash_extension_tokens_encrypt_license').Migration.operations[5],  # RunPython
        _historical('vault', '0015_hash_extension_tokens_encrypt_license').Migration.operations[6],  # RunPython
        migrations.AddField(
            model_name='password',
            name='encrypted_notes',
            field=models.TextField(blank=True, help_text='Encrypted secure notes (shown only on reveal, like the password)'),
        ),
    ]
