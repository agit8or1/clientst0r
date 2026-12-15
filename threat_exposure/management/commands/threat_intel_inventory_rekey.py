"""Re-key stored inventory rows from SHA-1 to SHA-256 keys (audit 2026-12-15 item 2).

    manage.py threat_intel_inventory_rekey --status
    manage.py threat_intel_inventory_rekey [--dry-run] [--batch 500] [--sleep 0.2] [--max-batches N]
    manage.py threat_intel_inventory_rekey --rollback [--dry-run]
    manage.py threat_intel_inventory_rekey --finalise [--force]

Optional: the inventory writer and the correlation re-key rows on their own as
sources synchronize; this command does it at once for the rows it can prove.
Each batch is a short transaction; an interrupted run is resumed by running it
again. Details: threat_exposure/inventory/rekey.py and fingerprints.py.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from threat_exposure.inventory import rekey


class Command(BaseCommand):
    help = 'Re-key inventory observations and matches from SHA-1 to SHA-256 keys (batched, resumable).'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--status', action='store_true', help='Only print the counts.')
        mode.add_argument('--rollback', action='store_true',
                          help='Restore the kept SHA-1 keys (before going back to an older release).')
        mode.add_argument('--finalise', action='store_true',
                          help='Clear the kept SHA-1 keys. No rollback is possible afterwards.')
        parser.add_argument('--dry-run', action='store_true', help='Count what would change; change nothing.')
        parser.add_argument('--force', action='store_true', help='--finalise even while legacy keys remain.')
        parser.add_argument('--batch', type=int, default=rekey.DEFAULT_BATCH,
                            help=f'Rows per transaction (default {rekey.DEFAULT_BATCH}, at most {rekey.MAX_BATCH}).')
        parser.add_argument('--sleep', type=float, default=0.2,
                            help='Seconds between batches, so other writers get the database (default 0.2).')
        parser.add_argument('--max-batches', type=int, default=0, help='Stop after this many batches (0 = all).')

    def handle(self, *args, **o):
        sleep = max(0.0, min(float(o['sleep']), 10.0))
        if o['status']:
            result = rekey.status()
        elif o['rollback']:
            result = rekey.rollback(batch=o['batch'], sleep=sleep, dry_run=o['dry_run'])
        elif o['finalise']:
            try:
                result = rekey.finalise(batch=o['batch'], sleep=sleep, force=o['force'])
            except ValueError as e:
                raise CommandError(str(e)) from None
        else:
            kw = dict(batch=o['batch'], sleep=sleep, max_batches=o['max_batches'], dry_run=o['dry_run'])
            result = {'observations': rekey.rekey_observations(**kw), 'matches': rekey.rekey_matches(**kw),
                      'dry_run': o['dry_run']}
        self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
