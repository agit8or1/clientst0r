"""Every management command this project ships can be loaded (153.53).

`manage.py help` lists every module under */management/commands/; one that
does not import or has no Command class fails only when an operator runs it.
Two such modules were removed in 153.53 (export_equipment_fixtures imported
models that no longer exist; seed_kb_articles_generator had no Command).
"""
from django.conf import settings
from django.core.management import get_commands, load_command_class
from django.core.management.base import BaseCommand
from django.test import SimpleTestCase


class ProjectManagementCommandsLoadTests(SimpleTestCase):
    def test_every_project_command_loads(self):
        project_apps = {a.split('.')[0] for a in settings.INSTALLED_APPS if not a.startswith('django.')}
        checked = 0
        for name, app in sorted(get_commands().items()):
            if app.split('.')[0] not in project_apps or app.startswith(('two_factor', 'axes', 'rest_framework',
                                                                       'django_', 'graphene', 'corsheaders')):
                continue
            with self.subTest(command=name, app=app):
                self.assertIsInstance(load_command_class(app, name), BaseCommand)
            checked += 1
        self.assertGreater(checked, 50)

    def test_removed_commands_stay_removed(self):
        commands = get_commands()
        self.assertNotIn('export_equipment_fixtures', commands)
        self.assertNotIn('seed_kb_articles_generator', commands)
