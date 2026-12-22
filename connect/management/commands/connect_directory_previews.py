"""Scheduled customer directory previews (customer-directory/1).

    manage.py connect_directory_previews

For each active connection with scheduled previews that are due: fetch the
companies the other application shares and store a preview for an
administrator to review. Nothing is created, linked or renamed here. Old
previews (30 days) are removed. Does nothing while Agit8or Connect is off.
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Fetch due customer directory previews from connected applications (never applies anything).'

    def handle(self, *args, **opts):
        from connect import directory, identity
        if not identity.enabled():
            self.stdout.write('Agit8or Connect is off; nothing to do.')
            return
        out = directory.run_due()
        pruned = directory.prune_previews()
        self.stdout.write(f"previewed {out['previewed']} connection(s); removed {pruned} old preview(s)")
