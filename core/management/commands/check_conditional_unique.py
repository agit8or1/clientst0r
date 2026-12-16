"""Report (and optionally rebuild) conditional unique constraints on MariaDB/MySQL.

MariaDB has no partial indexes; core.mysql_partial_unique emulates them after
every migrate (roadmap 51.159). This lists each constraint's state and exits 1
when one is not enforced (for example because existing rows already break it:
resolve those rows, then run with --apply).
"""
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections

from core import mysql_partial_unique as mpu


class Command(BaseCommand):
    help = 'Report conditional unique constraints that are not enforced on MariaDB/MySQL.'

    def add_arguments(self, parser):
        parser.add_argument('--database', default=DEFAULT_DB_ALIAS)
        parser.add_argument('--apply', action='store_true',
                            help='Create the missing ones now (same as the step after migrate).')

    def handle(self, *args, database=DEFAULT_DB_ALIAS, apply=False, **options):
        connection = connections[database]
        if connection.vendor != 'mysql':
            self.stdout.write(f'{connection.vendor}: conditional unique constraints are native; nothing to do.')
            return
        if apply:
            mpu.reconcile(apps, using=database, verbosity=options['verbosity'], stdout=self.stdout)
        have = {comment[len(mpu.COMMENT_PREFIX):].rsplit(' ', 1)[0] for comment in mpu.existing(connection).values()}
        missing = []
        for model, constraint in mpu.conditional_constraints(apps):
            state = 'enforced' if constraint.name in have else 'NOT ENFORCED'
            if constraint.name not in have:
                missing.append(constraint.name)
            self.stdout.write(f'{state:13} {model._meta.label} {constraint.name}')
        if missing:
            raise CommandError(f'{len(missing)} conditional unique constraint(s) not enforced: {", ".join(missing)}')
        self.stdout.write(self.style.SUCCESS('All conditional unique constraints are enforced.'))
