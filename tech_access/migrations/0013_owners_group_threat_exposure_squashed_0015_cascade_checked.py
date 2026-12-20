# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('tech_access', '0013_owners_group_threat_exposure'), ('tech_access', '0014_owners_group_threat_intel'), ('tech_access', '0015_cascade_checked')]

    dependencies = [
        ('accounts', '0081_roletemplate_threat_intel'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        _historical('tech_access', '0013_owners_group_threat_exposure').Migration.operations[0],  # RunPython
        _historical('tech_access', '0014_owners_group_threat_intel').Migration.operations[0],  # RunPython
        migrations.AlterField(
            model_name='accessassignment',
            name='group',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='assignments', to='tech_access.techniciangroup'),
        ),
        migrations.AlterField(
            model_name='accessassignment',
            name='user',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='tech_access_assignments', to=settings.AUTH_USER_MODEL),
        ),
    ]
