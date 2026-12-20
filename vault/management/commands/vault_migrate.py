"""manage.py vault_migrate — move vault entries and integration secrets onto the vault root key
(roadmap 151.18 / 151.21, docs/vault_security/ARCHITECTURE.md §14, vault/migration_tools.py).

    restore-test --backup FILE [--kit KIT] [--backup-key-file F] [--live-key]
                                            restore the backup into a temporary database + temporary key directory
                                            and read every vault value back (the preflight needs a passing one);
                                            --kit opens the root key from the recovery kit (passphrase prompted or
                                            VAULT_KIT_PASSPHRASE), otherwise a copy of this server's key file is used
    finalize --yes | unfinalize --yes       after a passing complete verification: refuse legacy-format values on
                                            read (reversible; nothing is deleted)
    purge-legacy --dry-run | --confirm "PURGE N"
                                            at least 7 days after finalize, with a passing verification and restore
                                            test from the last 24 h: count, then delete the kept legacy copies
                                            (irreversible; rollback has nothing to restore afterwards)
    status [--json]                         counts, write switches, latest runs, jobs, next step
    preflight [--backup FILE]               root key + recovery kit + fresh backup + readability; records the result
    dry-run [--run-seconds N]               dry-run jobs for every customer / column (nothing written); with
                                            --run-seconds they run here, otherwise the scheduler runs them
    writes-on [--records|--fields] --yes    only switch new writes to the root key (after preflight + dry run)
    run [--records|--fields] [--batch-size N] --yes
                                            switch new writes on and start the migration jobs (after preflight + dry
                                            run); the scheduler advances them, or use run-jobs
    run-jobs [--max-seconds N]              advance the started migration (or dry-run) jobs in this console
    pause [--job ID] | resume [--job ID] | cancel [--job ID] --yes
    verify                                  read every converted value back; records the result
    rollback [--records|--fields] [--dry-run] --yes
                                            back to the legacy formats where nothing changed since (see the docs)

Nothing runs on its own: every step is started here or from Vault -> Vault Migration. Output shows counts, record
uuids, row keys and error classes, never values or key material.
"""
import getpass
import json
import os

from django.core.management.base import BaseCommand, CommandError

from vault import migration_tools as mt
from vault.crypto import jobs


def _os_user():
    try:
        return getpass.getuser()
    except Exception:
        return f'uid {os.geteuid()}'


class Command(BaseCommand):
    help = 'Migrate vault entries and integration secrets to the vault root key (administrator-started, audited).'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='op', required=True)
        p = sub.add_parser('status', help='Counts, switches, runs, jobs and the next step')
        p.add_argument('--json', action='store_true')
        p = sub.add_parser('preflight', help='Check root key, recovery kit, backup and readability')
        p.add_argument('--backup', help='Backup file to rely on (default: newest manage.py backup archive, or the '
                                        'last successful off-host backup; made in the last 24 hours)')
        p = sub.add_parser('dry-run', help='Run the migration logic without writing anything')
        p.add_argument('--run-seconds', type=int, default=0, help='Run the dry-run jobs here for up to N seconds')
        p.add_argument('--batch-size', type=int, default=0)
        for name in ('writes-on', 'run', 'rollback'):
            p = sub.add_parser(name)
            g = p.add_mutually_exclusive_group()
            g.add_argument('--records', action='store_true', help='Vault entries only')
            g.add_argument('--fields', action='store_true', help='Integration and service secrets only')
            p.add_argument('--yes', action='store_true', help='Confirm (required)')
            if name == 'run':
                p.add_argument('--batch-size', type=int, default=0)
            if name == 'rollback':
                p.add_argument('--dry-run', action='store_true', help='Report only; change nothing')
        p = sub.add_parser('run-jobs', help='Advance started migration jobs in this console')
        p.add_argument('--max-seconds', type=int, default=0)
        p.add_argument('--dry-run-jobs', action='store_true', help='Advance the latest dry run instead')
        for name in ('pause', 'resume', 'cancel'):
            p = sub.add_parser(name)
            p.add_argument('--job', type=int)
            if name == 'cancel':
                p.add_argument('--yes', action='store_true', help='Confirm (required)')
        sub.add_parser('verify', help='Read every converted value back')
        p = sub.add_parser('restore-test', help='Restore a backup into a temporary database and read every vault '
                                                'value back with the restored keys')
        p.add_argument('--backup', required=True, help='manage.py backup archive or off-host archive')
        p.add_argument('--kit', help='Recovery kit file: the root key comes from it (the disaster path)')
        p.add_argument('--backup-key-file', help='File holding the off-host backup key (csbk1_...)')
        for name in ('finalize', 'unfinalize'):
            p = sub.add_parser(name)
            p.add_argument('--yes', action='store_true', help='Confirm (required)')
        p = sub.add_parser('purge-legacy', help='Delete the kept legacy copies after finalize (irreversible)')
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument('--dry-run', action='store_true', help='Count what would be deleted (required first)')
        g.add_argument('--confirm', help='The phrase PURGE <count> from the dry run')

    def handle(self, *args, **opts):
        self.label = f'console:{_os_user()}'
        op = opts['op']
        try:
            getattr(self, '_' + op.replace('-', '_'))(opts)
        except (mt.MigrationRefused, jobs.RotationError) as e:
            raise CommandError(f'refused: {e}') from None

    # ------------------------------------------------------------------
    def _scope(self, opts):
        if opts.get('records'):
            return {'records': True, 'fields': False}
        if opts.get('fields'):
            return {'records': False, 'fields': True}
        return {'records': True, 'fields': True}

    def _need_yes(self, opts, what):
        if not opts.get('yes'):
            raise CommandError(f'{what}: add --yes to confirm (see manage.py vault_migrate status first)')

    def _run_line(self, run):
        if run is None:
            return 'never'
        state = 'running' if run.ok is None else ('passed' if run.ok else 'FAILED')
        return f'#{run.pk} {run.at:%Y-%m-%d %H:%M} {state} by {run.by_label or "-"}: {run.detail}'

    def _status(self, opts):
        st = mt.status()
        if opts.get('json'):
            out = dict(st)
            out['runs'] = {k: (None if r is None else {'id': r.pk, 'at': r.at.isoformat(), 'ok': r.ok,
                                                       'detail': r.detail}) for k, r in st['runs'].items()}
            out['active_jobs'] = [{'id': j.pk, 'kind': j.kind, 'status': j.status, 'dry_run': j.dry_run,
                                   'scope': j.scope_label, 'processed': j.processed, 'total': j.total,
                                   'failed': j.failed_count} for j in st['active_jobs']]
            self.stdout.write(json.dumps(out, indent=2, default=str))
            return
        ks = st['key_store']
        self.stdout.write(f'Root key file: {ks["mode"]}  active key: {ks["active_kid"] or "-"}  '
                          f'recovery kit covers current keys: {"yes" if ks["kit_current"] else "no"}')
        for p in ks['problems']:
            self.stdout.write(self.style.WARNING(f'  ! {p}'))
        self.stdout.write(f'New vault entries use the root key: {"yes" if st["envelope_writes"] else "no"}; '
                          f'integration secrets: {"yes" if st["field_writes"] else "no"}')
        r, f = st['counts']['records'], st['counts']['fields']
        self.stdout.write(f'Vault entries: {r["legacy"]} legacy, {r["v3"]} on the root key, '
                          f'{r["host_proof_skipped"]} host-proof (not migrated on the server)')
        self.stdout.write(f'Integration secrets: {f["enc2"]} under APP_MASTER_KEY, {f["enc3"]} on the active root '
                          f'key, {f["enc3_old_kid"]} on an older root key, {f["other"]} not encrypted')
        for stage, run in st['runs'].items():
            self.stdout.write(f'  {stage:9} {self._run_line(run)}')
        for j in st['active_jobs']:
            self.stdout.write(f'  job #{j.pk} {j.kind}{" (dry run)" if j.dry_run else ""} {j.scope_label}: '
                              f'{j.status} {j.processed}/{j.total}, {j.failed_count} failed')
        self.stdout.write(self.style.SUCCESS(f'Next step: {st["next_step"]} — {st["next_step_detail"]}'))

    def _report_problems(self, run):
        rep = run.report or {}
        for p in rep.get('problems', []):
            self.stdout.write(self.style.ERROR(f'  ! {p}'))
        un = rep.get('unreadable') or {}
        for item in (un.get('records') or [])[:50]:
            self.stdout.write(f'  unreadable entry {item["ref"]}: {item["error"]}')
        for item in (un.get('fields') or [])[:50]:
            self.stdout.write(f'  unreadable secret {item["ref"]}: {item["error"]}')

    def _restore_test(self, opts):
        from vault import restore_check as rt
        passphrase = None
        if opts.get('kit'):
            passphrase = os.environ.get('VAULT_KIT_PASSPHRASE') or getpass.getpass('Recovery kit passphrase: ')
        key_text = None
        if opts.get('backup_key_file'):
            try:
                with open(opts['backup_key_file'], encoding='utf-8') as fh:
                    key_text = fh.read().strip()
            except OSError:
                raise CommandError('the backup key file cannot be read') from None
        try:
            ok, report, desc, run = rt.restore_test(opts['backup'], kit_path=opts.get('kit'), passphrase=passphrase,
                                                    backup_key_text=key_text, label=self.label)
        except rt.RestoreTestError as e:
            raise CommandError(f'restore test refused: {e}') from None
        self.stdout.write(f'Backup: {desc["name"]} {desc["size"]} bytes sha256 {desc["sha256"]}')
        if report.get('integrity'):
            self.stdout.write(f'Integrity: {report["integrity"]}')
        self.stdout.write(f'Root key from: {report.get("key_source") or "-"}')
        check = report.get('check') or {}
        if check:
            r, f, k = check['records'], check['fields'], check['customer_keys']
            self.stdout.write(f'Vault entries read back: {r["checked"]} ({r["legacy"]} legacy, {r["v3"]} envelope), '
                              f'{r["failed_count"]} failed; customer keys: {k["checked"]}, {k["failed_count"]} '
                              f'failed; integration secrets: {f["checked"]} ({f["enc2"]} enc2$, {f["enc3"]} enc3$), '
                              f'{f["failed_count"]} failed; migrations applied to the copy: '
                              f'{check.get("migrations_applied", 0)}')
            for item in (r['failed'] + k['failed'] + f['failed'])[:50]:
                self.stdout.write(f'  {item["ref"]}: {item["error"]}')
        for p in report.get('problems', []):
            self.stdout.write(self.style.ERROR(f'  ! {p}'))
        if not ok:
            raise CommandError(f'restore test #{run.pk} failed')
        self.stdout.write(self.style.SUCCESS(f'Restore test #{run.pk} passed; the temporary copy was removed.'))

    def _finalize(self, opts):
        self._need_yes(opts, 'finalizing (legacy reads off)')
        run = mt.finalize(label=self.label)
        self.stdout.write(self.style.SUCCESS(f'Finalized (#{run.pk}): {run.detail}. Reverse with: '
                                             f'manage.py vault_migrate unfinalize --yes'))

    def _purge_legacy(self, opts):
        if opts.get('dry_run'):
            run = mt.purge_dry_run(label=self.label)
            if not run.ok:
                raise CommandError(f'purge dry run #{run.pk}: {run.detail}')
            total = (run.report or {}).get('counts', {}).get('total', 0)
            self.stdout.write(f'Purge dry run #{run.pk}: {run.detail}.')
            for kind, n in sorted(((run.report or {}).get('counts', {}).get('by_kind') or {}).items()):
                self.stdout.write(f'  {kind}: {n}')
            self.stdout.write(f'To delete them (irreversible) within the hour: manage.py vault_migrate purge-legacy '
                              f'--confirm "{mt.purge_confirmation_phrase(total)}"')
            return
        run = mt.purge_legacy_copies(confirm=opts.get('confirm') or '', label=self.label)
        if not run.ok:
            raise CommandError(f'purge #{run.pk}: {run.detail}')
        self.stdout.write(self.style.SUCCESS(f'Purge #{run.pk}: {run.detail}.'))

    def _unfinalize(self, opts):
        self._need_yes(opts, 'reversing the finalize step (legacy reads on)')
        run = mt.unfinalize(label=self.label)
        self.stdout.write(self.style.SUCCESS(f'Finalize reversed (#{run.pk}): {run.detail}.'))

    def _preflight(self, opts):
        run = mt.preflight(backup_path=opts.get('backup'), label=self.label)
        c = run.report.get('counts', {})
        self.stdout.write(f'Entries: {c.get("records", {}).get("legacy", 0)} legacy; integration secrets: '
                          f'{c.get("fields", {}).get("enc2", 0)} under APP_MASTER_KEY')
        if run.backup:
            self.stdout.write(f'Backup: {run.backup.get("kind")} {run.backup.get("path", "")} '
                              f'{run.backup.get("made_at")}')
        self._report_problems(run)
        if not run.ok:
            raise CommandError(f'preflight #{run.pk} failed')
        self.stdout.write(self.style.SUCCESS(f'Preflight #{run.pk} passed. Next: manage.py vault_migrate dry-run'))

    def _print_run_jobs(self, run):
        for j in mt._jobs_of(run):
            j.refresh_from_db()
            self.stdout.write(f'  job #{j.pk} {j.kind} {j.scope_label}: {j.status} {j.processed}/{j.total}, '
                              f'{j.failed_count} failed')
            for e in (j.error_summary or [])[:20]:
                self.stdout.write(f'    {e.get("ref")}: {e.get("error")}')

    def _dry_run(self, opts):
        run = mt.start_dry_run(label=self.label, batch_size=opts.get('batch_size') or None,
                               run_seconds=opts.get('run_seconds') or None)
        self._print_run_jobs(run)
        if run.ok is None:
            self.stdout.write(f'Dry run #{run.pk} started; the scheduler runs it (or: vault_migrate run-jobs '
                              f'--dry-run-jobs). Check with vault_migrate status.')
        elif run.ok:
            self.stdout.write(self.style.SUCCESS(f'Dry run #{run.pk} passed; nothing was written. '
                                                 f'Next: manage.py vault_migrate run --yes'))
        else:
            raise CommandError(f'dry run #{run.pk} failed; nothing was written')

    def _writes_on(self, opts):
        self._need_yes(opts, 'switching new writes to the root key')
        mt.enable_writes(label=self.label, **self._scope(opts))
        self.stdout.write(self.style.SUCCESS('New writes now use the vault root key.'))

    def _run(self, opts):
        self._need_yes(opts, 'starting the migration')
        run = mt.start_migration(label=self.label, batch_size=opts.get('batch_size') or None, **self._scope(opts))
        self._print_run_jobs(run)
        self.stdout.write(self.style.SUCCESS(f'Migration #{run.pk} started. The scheduler advances it every '
                                             f'minute, or run: manage.py vault_migrate run-jobs'))

    def _run_jobs(self, opts):
        run = mt.latest_run('dry_run' if opts.get('dry_run_jobs') else 'run')
        if run is None:
            raise CommandError('no run to advance')
        run = mt.drive_jobs(run, max_seconds=opts.get('max_seconds') or None)
        self._print_run_jobs(run)
        self.stdout.write(self._run_line(run))

    def _pause(self, opts):
        done = mt.pause(job_id=opts.get('job'), label=self.label)
        self.stdout.write(f'{len(done)} job(s) paused.')

    def _resume(self, opts):
        done = mt.resume(job_id=opts.get('job'), label=self.label)
        self.stdout.write(f'{len(done)} job(s) resumed.')

    def _cancel(self, opts):
        self._need_yes(opts, 'cancelling migration jobs')
        done = mt.cancel(job_id=opts.get('job'), label=self.label)
        self.stdout.write(f'{len(done)} job(s) cancelled; converted items stay converted (rollback undoes them).')

    def _verify(self, opts):
        run = mt.verify(label=self.label)
        for item in (run.report.get('failures') or [])[:50]:
            self.stdout.write(f'  {item["ref"]}: {item["error"]}')
        if not run.ok:
            raise CommandError(f'verification #{run.pk} failed: {run.detail}')
        self.stdout.write(self.style.SUCCESS(f'Verification #{run.pk}: {run.detail}'))

    def _rollback(self, opts):
        if not opts.get('dry_run'):
            self._need_yes(opts, 'rolling back to the legacy formats')
        run = mt.rollback(label=self.label, dry_run=bool(opts.get('dry_run')), **self._scope(opts))
        for item in run.report.get('records_kept', [])[:50]:
            self.stdout.write(f'  stays on v3: {item["ref"]} ({item["reason"]})')
        for item in run.report.get('fields_failed', [])[:50]:
            self.stdout.write(f'  not re-sealed: {item["ref"]} ({item["reason"]})')
        self.stdout.write((self.style.SUCCESS if run.ok else self.style.WARNING)(f'Rollback #{run.pk}: {run.detail}'))
