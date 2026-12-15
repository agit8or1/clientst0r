"""manage.py vault_restore_check — internal step of the vault backup restore test.

Started by ``vault.restore_check`` (``manage.py vault_migrate restore-test``) in a
separate process with ``config.settings_restore_check``: its database is the
restored temporary copy and its root key file the temporary one. Refuses to run
with any other settings, so it can never be pointed at the live database.

It applies migrations when the restored database is from an older version, then
unwraps every customer key and reads every vault entry, Personal vault entry and
integration secret through the normal readers. It prints one JSON line: counts per
format, failures as refs + error classes. Never a value or key material.
"""
import json
import os

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = 'Internal: check a restored database copy (run by vault_migrate restore-test).'

    def handle(self, *args, **opts):
        if not getattr(settings, 'CLIENTST0R_RESTORE_CHECK', False):
            raise CommandError('only the vault restore test runs this command (config.settings_restore_check)')
        digest_hex = os.environ.get('CLIENTST0R_RESTORE_CHECK_DIGEST_KEY', '')
        report = {'problems': []}

        from django.db.migrations.executor import MigrationExecutor
        plan = MigrationExecutor(connection).migration_plan(
            MigrationExecutor(connection).loader.graph.leaf_nodes())
        report['migrations_applied'] = len(plan)
        if plan:
            call_command('migrate', interactive=False, verbosity=0)

        from vault.restore_check import check_database
        check_database(bytes.fromhex(digest_hex) if digest_hex else None, report)
        self.stdout.write(json.dumps(report, sort_keys=True))
