"""Rehearse an update's database migrations on a copy of this database.

    manage.py upgrade_rehearse                    the channel's recommended update
    manage.py upgrade_rehearse --ref v3.17.900 --sha <40-hex>
    manage.py upgrade_rehearse --kind preview --ref main --sha <40-hex>
    manage.py upgrade_rehearse --show             the stored result

Nothing live changes: the revision is checked out into a temporary git
worktree, the database is copied with SQLite's backup API into a private
scratch directory, `migrate` runs there with a hard timeout, and both are
removed afterwards (core/upgrade/rehearsal.py). Settings -> Updates shows the
result as the expected downtime before Apply.
"""
import json
import sys

from django.core.management.base import BaseCommand, CommandError

from core.upgrade import rehearsal
from core.upgrade.revision import RevisionError, Target


class Command(BaseCommand):
    help = 'Rehearse an update\'s migrations on a copy of the database (nothing live changes)'

    def add_arguments(self, parser):
        parser.add_argument('--ref', help='release tag (vX.Y.Z) or main')
        parser.add_argument('--sha', help='the full commit sha')
        parser.add_argument('--kind', choices=['release', 'prerelease', 'preview'], default=None)
        parser.add_argument('--timeout', type=int, default=rehearsal.DEFAULT_TIMEOUT // 60,
                            help='minutes before the rehearsal is stopped (default %(default)s)')
        parser.add_argument('--show', action='store_true', help='print the stored result and exit')
        parser.add_argument('--json', action='store_true', help='print the result as JSON')
        parser.add_argument('--user-id', type=int, help=argparse_suppress())
        parser.add_argument('--trigger', default='manual', help=argparse_suppress())

    def handle(self, *args, **opts):
        out = self.stdout.write
        if opts['show']:
            data = rehearsal.current()
            if not data:
                out('No rehearsal has run yet.')
                return
            self._report(data, opts['json'])
            return
        if opts['sha']:
            kind = opts['kind'] or ('preview' if opts['ref'] in (None, 'main') else 'release')
            try:
                target = Target(kind, opts['ref'] or 'main', opts['sha']).validate()
            except RevisionError as e:
                raise CommandError(str(e))
        else:
            from core.upgrade import channels
            state = channels.resolve(force_refresh=True)
            if state['error'] or not state['target']:
                raise CommandError(state['error'] or 'No newer update on this channel to rehearse.')
            t = state['target']
            target = Target(t['kind'], t['ref'], t['sha'], t.get('version') or '')
        user = None
        if opts.get('user_id'):
            from django.contrib.auth import get_user_model
            user = get_user_model().objects.filter(pk=opts['user_id']).first()
        result = rehearsal.run(target, user=user, timeout=max(1, opts['timeout']) * 60,
                               emit=None if opts['json'] else out, trigger=opts['trigger'])
        self._report(result, opts['json'])
        if result['status'] != 'ok':
            sys.exit(3 if result['status'] in ('failed', 'timeout') else 4)

    def _report(self, data, as_json):
        if as_json:
            self.stdout.write(json.dumps({k: v for k, v in data.items() if k != 'migrations'},
                                         indent=1, default=str))
            return
        out = self.stdout.write
        t = data.get('target') or {}
        out(f"Rehearsal of {t.get('ref')} @ {(t.get('sha') or '')[:12]}: {data.get('status')}"
            f" (finished {data.get('finished_at') or 'not yet'})")
        if data.get('status') == 'ok':
            n = data.get('expected_downtime_minutes') or 0
            out(f"{data.get('applied_count')} migration(s) in {data.get('migrate_seconds')}s; "
                + (f'expected downtime about {n} min' if n else 'no migrations: no downtime expected'))
        for m in data.get('slowest') or []:
            out(f"  {m['seconds']:>8.1f}s  {m['name']}")
        if data.get('error'):
            out(data['error'])


def argparse_suppress():
    import argparse
    return argparse.SUPPRESS
