from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0071_profile_dispatch_preferences'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='workspace_tucked_tabs',
            field=models.JSONField(blank=True, default=list,
                                   help_text='Customer 360 sections shown under More on the customer page instead of as tabs.'),
        ),
    ]
