"""151.14: optional web recovery of narrow (user / selected-credentials)
lockdowns by a second administrator. Off by default."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0037_detection_monitors'),
    ]

    operations = [
        migrations.AddField(
            model_name='vaultsecuritysettings',
            name='ui_recovery_narrow',
            field=models.BooleanField(
                default=False,
                help_text='Let a vault security administrator other than the one who activated it lift a '
                          'one-user or selected-credentials lockdown on the web (identity confirmation and typed '
                          'confirmation). Whole-install, customer, classification and channel lockdowns stay '
                          'console-only.'),
        ),
    ]
