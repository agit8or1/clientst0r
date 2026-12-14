# Merge: custom menu links (113.37, v3.17.901) and vault wave 3 task types.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0152_custom_menu_links'),
        ('core', '0156_vault_wave3_task_types'),
    ]

    operations = []
