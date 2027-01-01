from django.db import migrations, models

from core.migration_ops import AddFields


class Migration(migrations.Migration):

    dependencies = [
        ('monitoring', '0017_websitemonitor_site'),
    ]

    operations = [
        AddFields('websitemonitor', [
            ('ssl_cipher', models.CharField(blank=True, max_length=80, verbose_name='cipher used')),
            ('ssl_key', models.CharField(blank=True, max_length=60, verbose_name='certificate key')),
            ('ssl_signature', models.CharField(blank=True, max_length=60, verbose_name='certificate signature')),
        ]),
    ]
