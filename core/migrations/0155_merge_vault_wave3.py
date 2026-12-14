# Merge of the vault wave 3 scheduler tasks (151.10, 151.13, 151.12).
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0152_vault_rotation_tick_task'),
        ('core', '0153_vault_detection_task'),
        ('core', '0154_vault_grant_sweep_task'),
    ]

    operations = []
