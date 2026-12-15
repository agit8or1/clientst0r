"""Roadmap 51.158: the migrate command's swappable-setting cache (core/migration_speed.py)."""
from django.apps import apps as global_apps
from django.apps.registry import Apps
from django.core.management import get_commands, load_command_class
from django.db import models
from django.db.migrations.state import ModelState, ProjectState
from django.test import SimpleTestCase


class GlobalSwappableCacheTests(SimpleTestCase):
    def test_migrate_command_is_the_wrapper(self):
        self.assertEqual(get_commands()['migrate'], 'core')
        command = load_command_class('core', 'migrate')
        from django.core.management.commands.migrate import Command as DjangoMigrate
        self.assertIsInstance(command, DjangoMigrate)

    def test_same_answers_as_django(self):
        from core.migration_speed import global_swappable_cache
        labels = ['auth.user', 'auth.User', 'core.organization', 'auth.group', 'nope.nothing']
        expected = [Apps.get_swappable_settings_name.__wrapped__(global_apps, label) for label in labels]
        with global_swappable_cache() as active:
            self.assertTrue(active)
            self.assertEqual([global_apps.get_swappable_settings_name(label) for label in labels], expected)
        self.assertEqual(expected[0], 'AUTH_USER_MODEL')
        self.assertIsNone(expected[2])

    def test_state_rendering_does_not_empty_the_cache_and_patch_is_removed(self):
        from core.migration_speed import global_swappable_cache
        with global_swappable_cache():
            cached = global_apps.get_swappable_settings_name
            cached('auth.user')
            self.assertEqual(cached.cache_info().currsize, 1)
            # Rendering a migration state clears the StateApps caches (and, without
            # the patch, Django's class-level cache of the global registry too).
            state = ProjectState()
            state.add_model(ModelState('speedtest', 'Thing', [('id', models.AutoField(primary_key=True))]))
            state.apps.clear_cache()
            self.assertEqual(cached.cache_info().currsize, 1)
            # The global registry's own clear_cache (installed apps / user model change) still empties it.
            global_apps.clear_cache()
            self.assertEqual(cached.cache_info().currsize, 0)
        self.assertNotIn('get_swappable_settings_name', vars(global_apps))

    def test_nested_use_is_a_noop(self):
        from core.migration_speed import global_swappable_cache
        with global_swappable_cache() as outer:
            with global_swappable_cache() as inner:
                self.assertTrue(outer)
                self.assertFalse(inner)
            self.assertIn('get_swappable_settings_name', vars(global_apps))
        self.assertNotIn('get_swappable_settings_name', vars(global_apps))
