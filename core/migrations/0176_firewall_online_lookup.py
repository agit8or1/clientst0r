from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0175_crypto_security_task'),
    ]

    operations = [
        migrations.AddField(
            model_name='firewallsettings',
            name='geoip_online_lookup',
            field=models.BooleanField(default=True, help_text='Ask DB-IP online (encrypted) for the country of a visitor while the local country database is missing'),
        ),
    ]
