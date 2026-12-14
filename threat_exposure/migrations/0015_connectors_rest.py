"""119.21: REST pull and webhook receiver settings and state on
ConnectorDefinition (schema only; every connector stays disabled)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0014_merge_ti_stage_a'),
    ]

    operations = [
        migrations.AddField(
            model_name='connectordefinition', name='options',
            field=models.JSONField(blank=True, default=dict, help_text='REST request / pagination / extraction or webhook verification settings (connectors.rest / connectors.webhook validate them).'),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='consecutive_failures',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='webhook_token_hash',
            field=models.CharField(blank=True, db_index=True, help_text='SHA-256 of the receiver URL token (the token is shown once).', max_length=64),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='webhook_received_total',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='webhook_refused_total',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='webhook_last_received_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='connectordefinition', name='webhook_last_refusal',
            field=models.CharField(blank=True, help_text='Time and reason of the last refused delivery (no payload).', max_length=200),
        ),
    ]
