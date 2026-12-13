from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0150_ti_tasks'),
    ]

    operations = [
        migrations.AddField(
            model_name='systemsetting',
            name='upgrade_auto_rehearse',
            field=models.BooleanField(default=False, help_text='Rehearse the migrations of a newly found update on a copy of the database (Settings -> Updates shows the expected downtime).'),
        ),
    ]
