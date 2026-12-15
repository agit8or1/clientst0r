# Merge: single-use step-up claims (S2, audit 2026-12-15 items 4/5/7) and the
# backup restore test and finalize state (S3, items 6/9), built in parallel.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0033_s2_stepup_claims'),
        ('vault', '0033_s3_restore_test_finalize'),
    ]

    operations = []
