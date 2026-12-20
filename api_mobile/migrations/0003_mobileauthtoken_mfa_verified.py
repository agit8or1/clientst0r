# 151.7: mobile tokens record whether the second factor was verified at
# sign-in. Additive; existing tokens get False (they keep working, and an
# MFA-classified vault entry asks for a new sign-in with the second factor).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_mobile', '0002_delete_raw_authtokens'),
    ]

    operations = [
        migrations.AddField(
            model_name='mobileauthtoken',
            name='mfa_verified',
            field=models.BooleanField(default=False),
        ),
    ]
