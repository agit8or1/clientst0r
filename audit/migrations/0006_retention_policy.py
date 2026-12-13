"""Roadmap 151.8 (WP-11): audit retention policies and integrity-check
bookkeeping. No change to AuditLog columns: sealed rows are untouched."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('audit', '0005_auditlog_org_kept_on_customer_delete'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='auditchainstate',
            name='first_broken_seq',
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='auditchainstate',
            name='root_key_required',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='auditchainstate',
            name='verify_summary',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name='AuditRetentionPolicy',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action_class', models.CharField(max_length=40, unique=True)),
                ('keep_days', models.PositiveIntegerField()),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('updated_by', models.ForeignKey(blank=True, null=True,
                                                 on_delete=django.db.models.deletion.SET_NULL,
                                                 related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'audit_retention_policies',
                'ordering': ['action_class'],
            },
        ),
    ]
