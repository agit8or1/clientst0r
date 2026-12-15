# Merge: threat intelligence ingestion API and imports (119.20-119.23),
# intelligence health, retention and demo data (119.27, 119.29, 119.30) and
# Threat & Exposure gaps, feed fields and enrichment (118.x, 119.6-119.8,
# 119.24, 119.25), built in parallel.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0019_tea_gaps_fields'),
        ('threat_exposure', '0019_ti_ingest_api'),
        ('threat_exposure', '0019_ti_ops'),
    ]

    operations = []
