"""Retire the Classic dashboard (Phase 67.16, v3.17.NEXT).

Every profile that saved the Classic dashboard moves to the dashboard
everyone else uses. Their new-dashboard layout (dashboard_layout,
dashboard_global_layout) was never touched by the Classic switch, so it is
still there. The reverse step leaves the values alone: the Classic code is
gone, so restoring 'classic' would mean nothing.
"""
from django.db import migrations, models


def to_modern(apps, schema_editor):
    UserProfile = apps.get_model('accounts', 'UserProfile')
    UserProfile.objects.exclude(dashboard_variant='modern').update(dashboard_variant='modern')


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0072_profile_workspace_tucked_tabs'),
    ]

    operations = [
        migrations.RunPython(to_modern, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='userprofile',
            name='dashboard_variant',
            field=models.CharField(
                choices=[('modern', 'Dashboard')], default='modern',
                help_text='Retired: every user has the same dashboard.', max_length=12),
        ),
    ]
