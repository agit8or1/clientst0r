# Phase 152.1: dashboard layout schema v2 (a new column; the v1 columns are kept unchanged).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0083_hardware_keys'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_layout_v2',
            field=models.JSONField(
                blank=True, default=dict,
                help_text='Per-user dashboard grid layouts (schema v2): positions, sizes, visibility, '
                          'widget settings and figure order for the customer and Global View dashboards.'),
        ),
    ]
