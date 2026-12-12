# Merges the four stage B migrations (118.4-118.14). Category-level not
# applicable is created once, as CategoryApplicabilityDecision, in
# 0003_profile; the other 0003 migrations no longer create their own copy.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0003_identity'),
        ('threat_exposure', '0003_network'),
        ('threat_exposure', '0003_profile'),
        ('threat_exposure', '0003_resilience'),
    ]

    operations = []
