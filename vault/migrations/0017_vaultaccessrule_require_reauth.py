from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0016_password_encrypted_notes'),
    ]

    operations = [
        migrations.AddField(
            model_name='vaultaccessrule',
            name='require_reauth',
            field=models.BooleanField(
                default=False,
                help_text='Require a fresh password (and authenticator) confirmation before a secret is shown.'),
        ),
    ]
