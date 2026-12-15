# Security audit 2026-12-15 (item 5): single-use step-up stamps are claimed with a unique INSERT.

import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0032_migration_tooling'),
    ]

    operations = [
        migrations.CreateModel(
            name='VaultStepUpClaim',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('stamp_hash', models.CharField(max_length=64, unique=True)),
                ('user_id', models.BigIntegerField()),
                ('claimed_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
            ],
            options={
                'db_table': 'vault_stepup_claim',
            },
        ),
    ]
