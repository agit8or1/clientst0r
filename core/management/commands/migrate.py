"""`manage.py migrate`, unchanged except for faster migration-state rendering.

Wraps Django's own command; see core/migration_speed.py (roadmap 51.158).
Every option, the plan, the operations and the database work are Django's.
"""
from django.core.management.commands.migrate import Command as DjangoMigrateCommand

from core.migration_speed import global_swappable_cache


class Command(DjangoMigrateCommand):
    def handle(self, *args, **options):
        with global_swappable_cache():
            return super().handle(*args, **options)
