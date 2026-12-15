# Merge: threat intelligence remainders (119.11, 119.15, 119.17, 119.18,
# 119.28, 119.29 cache and concurrency) built next to wave D.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0020_merge_ti_wave_d'),
        ('threat_exposure', '0019_ti_rem_workflows'),
    ]

    operations = []
