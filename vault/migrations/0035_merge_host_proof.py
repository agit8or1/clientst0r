# Merge: the optional high-security (client-side encrypted) vault mode
# (151.16, 151.17, 151.19) with the wave-S step-up claims and restore test.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0034_merge_wave_s'),
        ('vault', '0034_s4_host_proof'),
    ]

    operations = []
