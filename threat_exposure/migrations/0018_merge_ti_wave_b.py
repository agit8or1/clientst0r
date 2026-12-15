# Merge: the threat intelligence engine (119.10-119.12), UI and watchlists
# (119.13-119.15, 119.19) and workflows (119.16-119.18, 119.28), built in parallel.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0017_ti_engine'),
        ('threat_exposure', '0017_ti_ui_watchlists'),
        ('threat_exposure', '0017_ti_workflows'),
    ]

    operations = []
