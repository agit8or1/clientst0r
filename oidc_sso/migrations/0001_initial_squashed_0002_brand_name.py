# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('oidc_sso', '0001_initial'), ('oidc_sso', '0002_brand_name')]

    initial = True

    dependencies = [
        ('accounts', '0050_dashboard_global_layout'),
        ('core', '0104_dashboard_role_config'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='OIDCIdentity',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('issuer', models.CharField(max_length=500)),
                    ('sub', models.CharField(max_length=255)),
                    ('manages_staff_role', models.BooleanField(default=False)),
                    ('email_at_link', models.CharField(blank=True, max_length=254)),
                    ('linked_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_login_at', models.DateTimeField(blank=True, null=True)),
                    ('linked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='oidc_identities', to=settings.AUTH_USER_MODEL)),
                    ('provider', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='identities', to='oidc_sso.oidcprovider')),
                ],
                options={
                    'db_table': 'oidc_identities',
                    'ordering': ['-linked_at'],
                    'constraints': [models.UniqueConstraint(fields=('issuer', 'sub'), name='oidc_identity_issuer_sub_unique'), models.UniqueConstraint(fields=('provider', 'user'), name='oidc_identity_provider_user_unique')],
                },
            ),
            migrations.CreateModel(
                name='OIDCManagedScope',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('organization_ids', models.JSONField(blank=True, default=list)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('identity', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='managed_scope', to='oidc_sso.oidcidentity')),
                ],
                options={
                    'db_table': 'oidc_managed_scopes',
                },
            ),
            migrations.CreateModel(
                name='OIDCProvider',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='Shown on the sign-in button: "Sign in with <name>".', max_length=100)),
                    ('slug', models.SlugField(help_text='Part of the redirect and back-channel logout URLs.', unique=True)),
                    ('enabled', models.BooleanField(default=False, help_text='Off: no sign-in button, and every endpoint of this provider returns 404.')),
                    ('issuer', models.URLField(help_text='Exact issuer, e.g. https://id.example.com/realms/agit8or. Discovery is read from <issuer>/.well-known/openid-configuration.', max_length=500)),
                    ('client_id', models.CharField(max_length=255)),
                    ('client_auth_method', models.CharField(choices=[('private_key_jwt', 'Signed JWT with a key pair generated here (private_key_jwt, recommended)'), ('client_secret_basic', 'Client secret (client_secret_basic)')], default='private_key_jwt', max_length=30)),
                    ('client_secret', vault.secret_fields.EncryptedTextField(blank=True, help_text='Only for client_secret_basic. Never shown again.')),
                    ('private_key_pem', vault.secret_fields.EncryptedTextField(blank=True, editable=False)),
                    ('key_id', models.CharField(blank=True, editable=False, max_length=100)),
                    ('key_created_at', models.DateTimeField(blank=True, editable=False, null=True)),
                    ('scopes', models.CharField(default='openid email profile organization', help_text='Space separated. "openid" is always sent.', max_length=500)),
                    ('allowed_algorithms', models.CharField(default='RS256 PS256 ES256 EdDSA', help_text='ID / logout token signature algorithms accepted (subset of RS256 PS256 ES256 EdDSA).', max_length=100)),
                    ('use_userinfo', models.BooleanField(default=False, help_text='Also read the userinfo endpoint (server side) and merge its claims when its sub matches the ID token.')),
                    ('org_claim', models.CharField(blank=True, default='organization', help_text='Claim listing the user\'s organizations (Keycloak Organizations: "organization"). Blank only for an OP / realm dedicated to this MSP.', max_length=200)),
                    ('msp_org_alias', models.CharField(blank=True, help_text='The MSP\'s organization alias at the OP. Tokens without it are refused; roles are read with the "<alias>:" prefix.', max_length=100)),
                    ('msp_org_id', models.CharField(blank=True, help_text='Optional organization id (UUID). When set, the org claim must carry this id for the alias.', max_length=100)),
                    ('roles_claim', models.CharField(default='resource_access.{client_id}.roles', help_text='Dotted path to the role list; {client_id} is replaced. Roles are "<alias>:<role>" and "<alias>:customer:<key>:<role>".', max_length=200)),
                    ('jit_provisioning', models.BooleanField(default=False, help_text='Create an account at first sign-in for an unknown user with a verified e-mail and a mapped MSP staff role.')),
                    ('require_email_verified', models.BooleanField(default=True, help_text='Only create accounts when email_verified is true.')),
                    ('accept_idp_mfa', models.BooleanField(default=False, help_text="Let the OP's MFA stand in for Clientst0r's 2FA when the token's acr / amr say so. Off: local 2FA as today.")),
                    ('mfa_acr_values', models.CharField(blank=True, default='urn:agit8or:acr:mfa urn:agit8or:acr:phr', help_text='Space separated acr values that mean MFA was performed.', max_length=500)),
                    ('mfa_amr_values', models.CharField(blank=True, default='mfa otp hwk swk', help_text='Space separated amr values that mean a second factor.', max_length=200)),
                    ('login_acr_values', models.CharField(blank=True, help_text='Optional acr_values sent with every sign-in.', max_length=500)),
                    ('stepup_acr_values', models.CharField(blank=True, help_text='Optional acr_values sent with "Confirm it\'s you".', max_length=500)),
                    ('allow_private_network', models.BooleanField(default=False, help_text='The OP is on a private network (RFC 1918 / ULA). Off: only public addresses. Cloud metadata addresses are refused regardless; loopback also needs ALLOW_PRIVATE_IP_INTEGRATIONS. Also allows http:// (testing only).')),
                    ('ca_bundle_pem', models.TextField(blank=True, help_text='Optional PEM CA certificate(s) for an OP with a private CA.')),
                    ('rp_logout', models.BooleanField(default=True, help_text='Signing out here also ends the session at the OP (end_session_endpoint).')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'oidc_providers',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='OIDCCustomerMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('customer_key', models.CharField(max_length=100)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('provider', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='customer_mappings', to='oidc_sso.oidcprovider')),
                ],
                options={
                    'db_table': 'oidc_customer_mappings',
                    'ordering': ['customer_key'],
                    'unique_together': {('provider', 'customer_key'), ('provider', 'organization')},
                },
            ),
            migrations.CreateModel(
                name='OIDCRoleMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('role_key', models.CharField(help_text='Role name after the "<alias>:" prefix, e.g. technician.', max_length=100)),
                    ('target', models.CharField(choices=[('staff', 'MSP staff global role'), ('customer', 'Customer membership role')], default='staff', max_length=10)),
                    ('client_scope', models.CharField(choices=[('all', 'All clients'), ('assigned', 'Clients with a technician access assignment')], default='all', help_text='Staff only. Customer claims in the token can narrow it further, never widen it.', max_length=20)),
                    ('priority', models.PositiveIntegerField(default=100, help_text='Staff: when several staff roles match, the lowest wins.')),
                    ('is_active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('provider', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='role_mappings', to='oidc_sso.oidcprovider')),
                    ('role_template', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='accounts.roletemplate')),
                ],
                options={
                    'db_table': 'oidc_role_mappings',
                    'ordering': ['target', 'priority', 'role_key', 'pk'],
                    'unique_together': {('provider', 'target', 'role_key')},
                },
            ),
            migrations.CreateModel(
                name='OIDCManagedMembership',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('membership', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='oidc_managed', to='accounts.membership')),
                    ('provider', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='managed_memberships', to='oidc_sso.oidcprovider')),
                    ('role_mapping', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='oidc_sso.oidcrolemapping')),
                ],
                options={
                    'db_table': 'oidc_managed_memberships',
                },
            ),
            migrations.CreateModel(
                name='OIDCSession',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('issuer', models.CharField(max_length=500)),
                    ('sid', models.CharField(blank=True, db_index=True, max_length=255)),
                    ('sub', models.CharField(max_length=255)),
                    ('session_key', models.CharField(db_index=True, max_length=40)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('provider', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sessions', to='oidc_sso.oidcprovider')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'oidc_sessions',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='ReplayRecord',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('issuer', models.CharField(max_length=500)),
                    ('jti', models.CharField(max_length=255)),
                    ('expires_at', models.DateTimeField(db_index=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                ],
                options={
                    'db_table': 'oidc_replay_records',
                    'constraints': [models.UniqueConstraint(fields=('issuer', 'jti'), name='oidc_replay_issuer_jti_unique')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='oidccustomermapping',
            unique_together={('provider', 'customer_key'), ('provider', 'organization')},
        ),
        migrations.AlterUniqueTogether(
            name='oidcrolemapping',
            unique_together={('provider', 'target', 'role_key')},
        ),
    ]
