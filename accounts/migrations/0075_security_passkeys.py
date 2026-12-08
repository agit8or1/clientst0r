# Passkeys (WebAuthn credentials), Phase 111.1.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0074_security_identity'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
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
            ],
            options={
                'verbose_name': 'Passkey',
                'ordering': ['created_at'],
                'abstract': False,
            },
        ),
    ]
