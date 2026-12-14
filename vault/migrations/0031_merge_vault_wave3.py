# Merge of the vault wave 3 packages: 151.10 rotation jobs (0027), 151.12 approvals (0028),
# 151.13 detection (0029) and 151.14 lockdown recovery (0030).
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0027_rotation_jobs'),
        ('vault', '0028_approvals'),
        ('vault', '0029_detection'),
        ('vault', '0030_lockdown_recovery'),
    ]

    operations = []
