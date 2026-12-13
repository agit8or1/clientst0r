# 151.5 (WP-02b): extension tokens record whether they were issued from an
# MFA-verified session (vault.policy.decide() step 8 on the extension channel)
# and why they were revoked. Additive; existing tokens get mfa_verified=False
# (fail closed only for credentials whose policy requires MFA, none by default).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0020_keystore'),
    ]

    operations = [
        migrations.AddField(
            model_name='webextensionauthtoken',
            name='mfa_verified',
            field=models.BooleanField(default=False, help_text='Issued from a session verified with a second factor (or a passkey). Credentials whose policy requires MFA are refused to tokens without it.'),
        ),
        migrations.AddField(
            model_name='webextensionauthtoken',
            name='revoked_reason',
            field=models.CharField(blank=True, default='', help_text='Why the token was revoked (user, password_changed, two_factor_reset, ...).', max_length=40),
        ),
    ]
