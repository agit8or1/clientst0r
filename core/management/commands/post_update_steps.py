"""The optional, non-critical steps at the end of an update, in one process.

deploy/update_instructions.sh used to start a separate `manage.py` for each
of these, and every one of them paid the full Django start-up (~6-8 s on a
large install) for a second or two of work. They now run here, in the same
order, with the same log lines, and each one is isolated exactly as before:
a step that fails logs a [WARN] line and the next step still runs. This
command itself always exits 0 unless Django cannot start at all, which the
update script reports as a warning too (roadmap 51.157).

The GeoIP freshness check only touches a file and the network (never the
database), so it runs in a background thread alongside the database steps;
its line is printed when it has finished. Everything that writes to the
database runs one after the other in this thread: on SQLite there is only
ever one writer.
"""
import sys
import threading
import time

from django.core.management import call_command
from django.core.management.base import BaseCommand


# (command, arguments, line printed on success, line printed on failure)
DB_STEPS = (
    # Only diagrams without a picture: --force would replace the ones people
    # drew with a placeholder (51.164).
    ('generate_diagram_previews', (), 'Diagram previews generated',
     '[WARN] Diagram preview generation failed (non-critical)'),
    ('generate_workflow_diagrams', (), 'Workflow diagrams generated',
     '[WARN] Workflow diagram generation failed (non-critical)'),
    # PSA reference data: queues, statuses, priorities, types, service
    # catalog. Idempotent: skips rows that already exist.
    ('psa_seed_defaults', (), 'PSA defaults seeded (queues, statuses, priorities, types, catalog)',
     '[WARN] PSA seed_defaults failed (non-critical)'),
    # Starter workflow rules for every active organization. Idempotent:
    # matched by (organization, rule name); existing rows are skipped.
    ('psa_seed_sample_workflows', (), 'PSA sample workflows installed',
     '[WARN] PSA sample workflows install failed (non-critical)'),
    # "MSP Overview" reporting dashboard; skipped when it already has widgets.
    ('seed_default_dashboard', (), 'Default dashboard seeded',
     '[WARN] Default dashboard seed failed (non-critical)'),
)

GEOIP_MAX_AGE_DAYS = 25


class _Lines:
    """A stdout stand-in that keeps the output of a background step."""

    def __init__(self):
        self.text = []

    def write(self, s):
        self.text.append(s)

    def flush(self):
        pass

    def lines(self):
        return [ln for ln in ''.join(self.text).splitlines() if ln.strip()]


class Command(BaseCommand):
    help = 'Run the optional post-update steps (non-critical) in one process'

    def add_arguments(self, parser):
        parser.add_argument('--skip-geoip', action='store_true',
                            help='do not check or download the GeoIP database (sandbox / rehearsal)')
        parser.add_argument('--log-marker', default='',
                            help='print status lines as "MARKER message" for the update script to '
                                 'timestamp with its own clock (Django changes this process\'s time zone)')

    # -- output --------------------------------------------------------------
    def log(self, message):
        """A status line. With --log-marker the update script adds its own
        "[YYYY-MM-DD HH:MM:SS]" (the host's clock and zone, like every other
        line it prints); run by hand, the timestamp is added here."""
        if self.marker:
            self.stdout.write(f'{self.marker} {message}')
        else:
            self.stdout.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}")
        self.stdout.flush()

    # -- steps -----------------------------------------------------------------
    def _run(self, name, args, stdout):
        """True when the command finished; False when it raised or exited
        non-zero. Never raises."""
        try:
            call_command(name, *args, stdout=stdout, stderr=stdout)
            return True
        except SystemExit as e:
            ok = e.code in (None, 0)
        except Exception as e:
            stdout.write(f'{name}: {e.__class__.__name__}: {e}\n')
            ok = False
        if not ok:
            # Each step used to get a fresh process: never hand a failed
            # step's broken connection or open transaction to the next one.
            from django.db import connections
            connections.close_all()
        return ok

    def _geoip(self, result):
        out = _Lines()
        result['ok'] = self._run_file_only('update_geoip_db', ('--max-age-days', str(GEOIP_MAX_AGE_DAYS)), out)
        result['lines'] = out.lines()

    def _run_file_only(self, name, args, stdout):
        """For a step that never touches the database (run in a thread)."""
        try:
            call_command(name, *args, stdout=stdout, stderr=stdout)
            return True
        except SystemExit as e:
            return e.code in (None, 0)
        except Exception as e:
            stdout.write(f'{e}\n')
            return False

    def handle(self, *args, **opts):
        self.marker = (opts.get('log_marker') or '').strip()
        geoip, thread = {}, None
        if not opts['skip_geoip']:
            thread = threading.Thread(target=self._geoip, args=(geoip,), name='geoip-check', daemon=True)
            thread.start()
        failed = 0
        for name, cmd_args, ok_line, fail_line in DB_STEPS:
            if self._run(name, cmd_args, self.stdout):
                self.log(ok_line)
            else:
                failed += 1
                self.log(fail_line)
        if thread is not None:
            # requests' own timeout (120 s) bounds the download.
            thread.join(timeout=300)
            if thread.is_alive():
                self.log('[WARN] GeoIP database check still running after 5 min; left to finish (non-critical)')
            elif geoip.get('ok'):
                self.log((geoip.get('lines') or ['GeoIP database checked'])[-1])
            else:
                failed += 1
                detail = (geoip.get('lines') or ['unknown error'])[-1]
                self.log(f'[WARN] GeoIP database update failed (non-critical): {detail}')
        self.stdout.flush()
        sys.stdout.flush()
        return None
