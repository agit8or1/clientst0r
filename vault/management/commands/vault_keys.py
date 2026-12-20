"""manage.py vault_keys — the vault root key file and its offline recovery kit
(roadmap 151.3, docs/vault_security/ROOT_KEY.md).

    init                                  create the root key file (never overwrites)
    status [--json] [--record]            mode, path, kids present vs referenced, kit verification
    export-recovery-kit --out FILE|-      encrypted kit (Argon2id + AES-256-GCM)       alias: export-kit
    verify-recovery-kit FILE              decrypt in memory, compare with live keys   alias: verify-kit
    restore-kit FILE                      recreate the key file on a rebuilt host
    rotate-root [--apply]                 add a new active root key (dry run unless --apply); with --apply
                                          also creates the (not yet started) job that re-wraps customer keys
    rotate-audit-key [--apply]            add a new active audit-chain key (dry run unless --apply); earlier
                                          audit keys stay decrypt-only so sealed entries still verify (151.8)
    rotate-customer --org ID|--user NAME [--apply]   new customer key version + re-wrap job (151.10)
    rotate-credential UUID [--apply]      new record key for one entry + re-encryption job (151.10)
    run-job ID [--max-seconds N]          start (or resume) a job and run it here, with progress
    pause-job ID                          pause a running job at its next batch boundary
    jobs [--json] [--all]                 list rotation jobs: progress, rate, failures (no values)
    retire --kid rN | --customer-key ID | --data-key ID
                                          mark a key retired once nothing references it (never deletes)

Runs only from a console on the server. Output shows key ids, fingerprints and
paths, never key material; the kit file (or stdout with --out -) is the one
place key material leaves the server, encrypted, when the operator asks for it.
Nothing here runs automatically: an install without the file stays in legacy
mode (APP_MASTER_KEY only), unchanged.
"""
import getpass
import json
import os
import stat
import sys
from pathlib import Path

from django.db import transaction
from django.db.models import Q
from django.core.management.base import BaseCommand, CommandError

from vault import keystore, recovery_kit


def _os_user():
    try:
        return getpass.getuser()
    except Exception:
        return f'uid {os.geteuid()}'


def _audit(description, extra, success=True):
    """Durable record of every key-management action: ids and fingerprints only."""
    try:
        from audit.models import AuditLog
        AuditLog.log(user=None, action='update', object_type='vault_root_key', description=description[:500],
                     extra_data=dict(extra, source='manage.py vault_keys', os_user=_os_user()), success=success)
    except Exception as e:  # the key operation itself already happened; say so loudly
        sys.stderr.write(f'WARNING: could not write the audit log entry ({e.__class__.__name__}).\n')


def _audit_required(description, extra):
    """Durable record of a key change (151.8): written in the change's
    transaction before the key file is touched; when it cannot be written the
    change is refused (fail closed) and nothing is changed."""
    from audit.guard import AuditUnavailable
    from audit.vault_fields import require_security_audit
    try:
        require_security_audit(extra.get('event', 'vault_root_key_change'), description=description[:500],
                               object_type='vault_root_key',
                               extra=dict(extra, source='manage.py vault_keys', os_user=_os_user()))
    except AuditUnavailable:
        raise CommandError('the audit log entry for this key change could not be written, so nothing was '
                           'changed; fix the audit log (database) and try again') from None


class Command(BaseCommand):
    help = 'Manage the vault root key file and its encrypted offline recovery kit (console only).'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='op', required=True)
        p = sub.add_parser('init', help='Create the root key file (refuses to overwrite)')
        p.add_argument('--path', help='Key file path (default: settings.VAULT_ROOT_KEY_FILE)')

        p = sub.add_parser('status', help='Show the key store state (no key material)')
        p.add_argument('--json', action='store_true')
        p.add_argument('--record', action='store_true',
                       help='Record present root keys in the database (after a restore or a failed init)')

        p = sub.add_parser('export-recovery-kit', aliases=['export-kit'],
                           help='Write an encrypted offline recovery kit')
        p.add_argument('--out', required=True, help='Kit file to create (0600, never overwritten), or - for stdout')
        p.add_argument('--passphrase-file', help='Read the passphrase from this file instead of prompting')

        p = sub.add_parser('verify-recovery-kit', aliases=['verify-kit'],
                           help='Decrypt a kit in memory and compare it with the live keys')
        p.add_argument('kit')
        p.add_argument('--passphrase-file')

        p = sub.add_parser('restore-kit', help='Recreate the root key file from a recovery kit')
        p.add_argument('kit')
        p.add_argument('--path', help='Key file path (default: settings.VAULT_ROOT_KEY_FILE)')
        p.add_argument('--passphrase-file')
        p.add_argument('--allow-other-install', action='store_true',
                       help='Restore a kit whose install id differs from the one this database recorded')

        p = sub.add_parser('rotate-root', help='Add a new active root key; old keys stay decrypt-only')
        p.add_argument('--apply', action='store_true', help='Write the change (default: dry run)')

        p = sub.add_parser('rotate-audit-key', help='Add a new active audit-chain key; old ones stay verify-only')
        p.add_argument('--apply', action='store_true', help='Write the change (default: dry run)')

        # Rotation jobs (151.10, vault.crypto.jobs)
        p = sub.add_parser('rotate-customer', help='Rotate one customer key (or one user\'s Personal vault key)')
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument('--org', type=int, help='Customer (organization) id')
        g.add_argument('--user', help='User name (Personal vault)')
        p.add_argument('--apply', action='store_true', help='Create the job (default: show the plan)')
        p.add_argument('--batch-size', type=int, default=200)

        p = sub.add_parser('rotate-credential', help='Rotate the record key of one entry')
        p.add_argument('record_uuid')
        p.add_argument('--apply', action='store_true', help='Create the job (default: show the plan)')

        p = sub.add_parser('run-job', help='Start or resume a rotation job and run it in this console')
        p.add_argument('job_id', type=int)
        p.add_argument('--max-seconds', type=float, help='Stop after this long (resume later)')

        p = sub.add_parser('pause-job', help='Pause a running rotation job')
        p.add_argument('job_id', type=int)

        p = sub.add_parser('jobs', help='List rotation jobs')
        p.add_argument('--json', action='store_true')
        p.add_argument('--all', action='store_true', help='Include finished jobs older than 30 days')

        p = sub.add_parser('retire', help='Mark a key retired once nothing references it (never deletes)')
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument('--kid', help='Root key id, e.g. r1')
        g.add_argument('--customer-key', type=int, help='Customer key row id (see jobs / status)')
        g.add_argument('--data-key', type=int, help='Record key row id')

    # ------------------------------------------------------------------
    def handle(self, *args, **opts):
        try:
            keystore.refuse_outside_console()
        except keystore.KeystoreError as e:
            raise CommandError(str(e))
        op = opts['op']
        handler = {
            'init': self._init, 'status': self._status,
            'export-recovery-kit': self._export, 'export-kit': self._export,
            'verify-recovery-kit': self._verify, 'verify-kit': self._verify,
            'restore-kit': self._restore, 'rotate-root': self._rotate, 'rotate-audit-key': self._rotate_audit,
            'rotate-customer': self._rotate_customer, 'rotate-credential': self._rotate_credential,
            'run-job': self._run_job, 'pause-job': self._pause_job, 'jobs': self._jobs, 'retire': self._retire,
        }[op]
        from vault.crypto.jobs import RotationError
        try:
            handler(opts)
        except (keystore.KeystoreError, recovery_kit.KitError, RotationError) as e:
            raise CommandError(str(e))

    # ------------------------------------------------------------------
    def _passphrase(self, opts, confirm):
        path = opts.get('passphrase_file')
        if path:
            st = os.stat(path)
            if stat.S_IMODE(st.st_mode) & 0o077:
                self.stderr.write(self.style.WARNING(
                    f'{path} is readable by other users; delete it after use.'))
            with open(path, encoding='utf-8') as fh:
                value = fh.read().rstrip('\r\n')
            if not value:
                raise CommandError('the passphrase file is empty')
            return value
        if not sys.stdin.isatty():
            raise CommandError('no terminal to prompt for the passphrase; use --passphrase-file')
        first = getpass.getpass('Recovery kit passphrase: ')
        if confirm:
            if getpass.getpass('Repeat the passphrase: ') != first:
                raise CommandError('the passphrases do not match')
        return first

    def _show_keys(self, f):
        for k in f.keys:
            self.stdout.write(f'  {k["kid"]:<5} {k["status"]:<13} fingerprint {keystore.fingerprint(k["key"])}')
        for a in f.audit_keys:
            self.stdout.write(f'  {a["kid"]:<5} {"audit":<13} fingerprint {keystore.fingerprint(a["key"])}')

    # ------------------------------------------------------------------
    def _init(self, opts):
        path = Path(opts['path']) if opts.get('path') else keystore.key_path()
        from vault.models_keystore import VaultRootKeyRef
        refs = list(VaultRootKeyRef.objects.values_list('kid', flat=True))
        if refs:
            raise CommandError(
                f'this database already references root keys ({", ".join(refs)}); a new key file would not '
                f'match them. Restore the original with: manage.py vault_keys restore-kit KIT')
        f = keystore.new_key_file()
        with transaction.atomic():
            _audit_required(f'Created the vault root key file ({", ".join(f.kids())})',
                            {'event': 'vault_root_key_init', 'kids': f.kids(), 'fingerprints': f.fingerprints(),
                             'path': str(path)})
            keystore.write_new_file(path, f)
        try:
            keystore.record_refs(f, created_by=_os_user())
        except Exception as e:
            self.stderr.write(self.style.WARNING(
                f'The key file was written but the database could not record it ({e.__class__.__name__}); '
                f'run: manage.py vault_keys status --record'))
        self.stdout.write(self.style.SUCCESS(f'Created {path} (mode 0600).'))
        self.stdout.write(f'Install id {f.install_id}')
        self._show_keys(f)
        if path != keystore.key_path():
            self.stdout.write(self.style.WARNING(
                f'Set VAULT_ROOT_KEY_FILE={path} in the environment so the application finds it.'))
        self.stdout.write(self.style.WARNING(
            'Nothing is encrypted with this key yet. Next: export and verify an offline recovery kit:\n'
            '  manage.py vault_keys export-recovery-kit --out FILE\n'
            '  manage.py vault_keys verify-recovery-kit FILE'))

    # ------------------------------------------------------------------
    def _status(self, opts):
        if opts.get('record'):
            f = keystore.load()
            keystore.record_refs(f, created_by=_os_user())
            self.stdout.write('Recorded root keys: ' + ', '.join(f.kids()))
        s = keystore.status()
        if opts.get('json'):
            out = dict(s, kit_verified_at=s['kit_verified_at'].isoformat() if s['kit_verified_at'] else None)
            self.stdout.write(json.dumps(out, indent=2, sort_keys=True))
        else:
            labels = {'legacy': 'legacy (no root key file; vault data uses APP_MASTER_KEY as before)',
                      'ready': 'ready', 'error': 'ERROR'}
            self.stdout.write(f'Mode:            {labels[s["mode"]]}')
            self.stdout.write(f'Key file:        {s["path"]}' + (' (container mode)' if s['container_mode'] else ''))
            if s['install_id']:
                self.stdout.write(f'Install id:      {s["install_id"]}')
            self.stdout.write(f'Present kids:    {", ".join(s["present_kids"]) or "-"}'
                              + (f' (active {s["active_kid"]})' if s['active_kid'] else ''))
            self.stdout.write(f'Referenced kids: {", ".join(s["referenced_kids"]) or "-"}')
            for kid, fp in s['fingerprints'].items():
                self.stdout.write(f'  {kid:<5} fingerprint {fp}')
            if s['audit_kids']:
                self.stdout.write(f'Audit kids:      {", ".join(s["audit_kids"])}')
            self.stdout.write('Recovery kit:    ' + (
                f'verified {s["kit_verified_at"]:%Y-%m-%d %H:%M} UTC'
                + ('' if s['kit_current'] else ' (does not cover the current keys)')
                if s['kit_verified_at'] else 'never verified'))
            for w in s['warnings']:
                self.stdout.write(self.style.WARNING(f'Warning: {w}'))
            for p in s['problems']:
                self.stdout.write(self.style.ERROR(f'Problem: {p}'))
        if s['mode'] == 'error':
            raise CommandError('the vault root key store is not usable; see the problems above')

    # ------------------------------------------------------------------
    def _export(self, opts):
        live = keystore.load()
        out = opts['out']
        if out != '-':
            out_path = Path(out)
            if os.path.lexists(out_path):
                raise CommandError(f'{out_path} already exists; choose a new file name')
            if keystore.is_excluded_path(out_path) or keystore.forbidden_location(out_path):
                raise CommandError(f'{out_path} is not a place for a recovery kit; write it to removable media '
                                   f'or a directory outside the application')
        passphrase = self._passphrase(opts, confirm=True)
        kit = recovery_kit.build_kit(live, passphrase)
        data = recovery_kit.kit_to_bytes(kit)
        if out == '-':
            self.stdout.write(data.decode('utf-8'), ending='')
            dest = 'stdout'
        else:
            old = os.umask(0o077)
            try:
                fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            finally:
                os.umask(old)
            with os.fdopen(fd, 'wb') as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            dest = out
        _audit(f'Exported a vault root key recovery kit ({", ".join(kit["kids"])})',
               {'event': 'vault_root_kit_export', 'kids': kit['kids'], 'fingerprints': kit['fingerprints'],
                'destination': 'stdout' if out == '-' else os.path.abspath(out)})
        msg = (f'Recovery kit written to {dest} for keys {", ".join(kit["kids"])}. Store it offline, away from '
               f'this server, and keep the passphrase separately. Then run verify-recovery-kit on it.')
        (self.stderr if out == '-' else self.stdout).write(self.style.SUCCESS(msg))

    # ------------------------------------------------------------------
    def _read_kit(self, path):
        try:
            with open(path, 'rb') as fh:
                return recovery_kit.parse_kit(fh.read(recovery_kit.MAX_KIT_BYTES + 1))
        except OSError as e:
            raise CommandError(f'cannot read {path}: {e.strerror}')

    def _verify(self, opts):
        from vault.models_keystore import VaultRecoveryVerification, VaultRootKeyRef
        kit = self._read_kit(opts['kit'])
        passphrase = self._passphrase(opts, confirm=False)
        record = {'kind': 'root_kit', 'by_label': _os_user()[:150], 'kids': kit['kids'],
                  'fingerprints': kit['fingerprints']}
        try:
            opened = recovery_kit.open_kit(kit, passphrase)
        except recovery_kit.KitError as e:
            VaultRecoveryVerification.objects.create(ok=False, detail=str(e)[:300], **record)
            _audit('Recovery kit verification failed', {'event': 'vault_root_kit_verify', 'ok': False,
                                                         'kids': kit['kids']}, success=False)
            raise
        try:
            live = keystore.load()
        except keystore.RootKeyMissing:
            live = None
        if live is not None:
            diffs = recovery_kit.compare_with_live(opened, live)
        else:
            refs = {r.kid: r.fingerprint for r in VaultRootKeyRef.objects.exclude(status='retired')}
            fps = opened.fingerprints()
            diffs = [f'key {k} referenced by the database is {"missing from" if k not in fps else "different in"} '
                     f'the kit' for k, fp in refs.items() if fps.get(k) != fp]
            if not refs:
                diffs.append('no root key file and no recorded keys to compare the kit with')
        ok = not diffs
        detail = 'kit matches the live keys' if ok else '; '.join(diffs)
        VaultRecoveryVerification.objects.create(ok=ok, detail=detail[:300], **record)
        _audit(f'Recovery kit verification {"succeeded" if ok else "failed"}',
               {'event': 'vault_root_kit_verify', 'ok': ok, 'kids': kit['kids']}, success=ok)
        if not ok:
            raise CommandError('the recovery kit does not match: ' + detail)
        self.stdout.write(self.style.SUCCESS(
            f'Recovery kit verified: it opens with this passphrase and holds keys {", ".join(opened.kids())} '
            f'matching the live key file. Recorded as the latest recovery verification.'))

    # ------------------------------------------------------------------
    def _restore(self, opts):
        from vault.models_keystore import VaultCryptoState, VaultRootKeyRef
        path = Path(opts['path']) if opts.get('path') else keystore.key_path()
        if os.path.lexists(path):
            raise CommandError(f'{path} already exists; restore-kit never overwrites a key file')
        kit = self._read_kit(opts['kit'])
        passphrase = self._passphrase(opts, confirm=False)
        opened = recovery_kit.open_kit(kit, passphrase)
        state = VaultCryptoState.objects.filter(pk=1).first()
        if state and state.install_id and state.install_id != opened.install_id and not opts['allow_other_install']:
            raise CommandError('this kit belongs to a different installation than this database recorded; '
                               'use --allow-other-install only if you are sure')
        fps = opened.fingerprints()
        wrong = [r.kid for r in VaultRootKeyRef.objects.exclude(status='retired') if fps.get(r.kid) != r.fingerprint]
        if wrong:
            raise CommandError('the kit does not hold the root keys this database references: ' + ', '.join(wrong))
        with transaction.atomic():
            _audit_required(f'Restored the vault root key file from a recovery kit ({", ".join(opened.kids())})',
                            {'event': 'vault_root_key_restore', 'kids': opened.kids(), 'fingerprints': fps,
                             'path': str(path)})
            keystore.write_new_file(path, opened)
        keystore.record_refs(opened, created_by=_os_user())
        self.stdout.write(self.style.SUCCESS(f'Restored {path} (mode 0600) with keys {", ".join(opened.kids())}.'))
        self._show_keys(opened)

    # ------------------------------------------------------------------
    def _rotate(self, opts):
        path = keystore.key_path()
        current = keystore.load()
        planned = keystore.plan_rotation(current)
        new = planned.active()
        self.stdout.write(f'Key file: {path}')
        self.stdout.write('Current root keys:')
        for k in current.keys:
            self.stdout.write(f'  {k["kid"]:<5} {k["status"]}')
        self.stdout.write('After rotation:')
        for k in planned.keys:
            self.stdout.write(f'  {k["kid"]:<5} {k["status"]}' + ('  (new)' if k is new else ''))
        self.stdout.write('No key is removed: earlier root keys stay in the file as decrypt-only.')
        from vault.crypto import jobs
        from vault.models_envelope import VaultCustomerKey
        n_keks = VaultCustomerKey.objects.count()
        if n_keks:
            self.stdout.write(f'{n_keks} customer key(s) are wrapped under the root key. With --apply a re-wrap job '
                              f'is created (not started); start it with vault_keys run-job ID or from '
                              f'Vault -> Key rotation.')
        else:
            self.stdout.write('Nothing in the database is encrypted under the root key yet, so nothing needs '
                              're-wrapping.')
        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply to rotate.'))
            return
        if keystore.container_mode():
            raise CommandError('the key file is a read-only container secret; rotate by generating a new secret '
                               'outside the container')
        with transaction.atomic():
            _audit_required(f'Rotated the vault root key: new active key {new["kid"]}',
                            {'event': 'vault_root_key_rotate', 'kids': planned.kids(),
                             'fingerprints': planned.fingerprints(), 'new_kid': new['kid']})
            keystore.replace_file(path, planned)
        keystore.record_refs(planned, created_by=_os_user())
        self.stdout.write(self.style.SUCCESS(f'Rotated: {new["kid"]} is the active root key '
                                             f'(fingerprint {keystore.fingerprint(new["key"])}).'))
        self.stdout.write(self.style.WARNING('Your existing recovery kit does not hold the new key. Export and '
                                             'verify a new kit now.'))
        if n_keks:
            job = jobs.create_job('root_rewrap', label=_os_user())
            self.stdout.write(self.style.WARNING(
                f'Created re-wrap job #{job.pk} for {job.total} customer key(s); it is not started. A job writes '
                f'under the new key only after a verified recovery kit covers it, so: export and verify the new '
                f'kit, then run: manage.py vault_keys run-job {job.pk}'))

    def _rotate_audit(self, opts):
        """151.8: a new audit-chain key. Entries written from now on are sealed
        with it (chain_kid root:aN); entries sealed before keep their key, which
        stays in the file as decrypt_only, so the whole chain still verifies.
        The change's audit row is written (sealed with the old key) in the same
        transaction before the file is replaced; when it cannot be written
        nothing changes."""
        path = keystore.key_path()
        current = keystore.load()
        planned = keystore.plan_audit_rotation(current)
        new = planned.audit_keys[-1]
        self.stdout.write(f'Key file: {path}')
        self.stdout.write('Current audit keys:')
        for a in current.audit_keys:
            self.stdout.write(f'  {a["kid"]:<5} {a["status"]}')
        if not current.audit_keys:
            self.stdout.write('  (none: the audit chain uses the APP_MASTER_KEY-derived key)')
        self.stdout.write('After rotation:')
        for a in planned.audit_keys:
            self.stdout.write(f'  {a["kid"]:<5} {a["status"]}' + ('  (new)' if a is new else ''))
        self.stdout.write('No key is removed: earlier audit keys stay in the file so the entries they sealed '
                          'still verify.')
        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply to rotate.'))
            return
        if keystore.container_mode():
            raise CommandError('the key file is a read-only container secret; rotate by generating a new secret '
                               'outside the container')
        with transaction.atomic():
            _audit_required(f'Rotated the audit chain key: new active audit key {new["kid"]}',
                            {'event': 'vault_audit_key_rotate', 'audit_kids': [a['kid'] for a in planned.audit_keys],
                             'audit_fingerprints': planned.audit_fingerprints(), 'new_kid': new['kid']})
            keystore.replace_file(path, planned)
        self.stdout.write(self.style.SUCCESS(f'Rotated: {new["kid"]} seals new audit entries '
                                             f'(fingerprint {keystore.fingerprint(new["key"])}).'))
        self.stdout.write(self.style.WARNING('Your existing recovery kit does not hold the new audit key. Export '
                                             'and verify a new kit now, then run: manage.py audit_chain verify'))

    # ------------------------------------------------------------------
    # rotation jobs (151.10)
    def _show_plan(self, kind, **scope):
        from vault.crypto import jobs
        plan = jobs.plan(kind, **scope)
        self.stdout.write(f'Plan: {plan["detail"]}.')
        self.stdout.write('No key is removed: the old key stays decrypt-only until you retire it.')
        return plan

    def _created(self, job, apply):
        self.stdout.write(self.style.SUCCESS(f'Created job #{job.pk} ({job.get_kind_display()}, {job.total} '
                                             f'item(s)); it is not started.'))
        self.stdout.write(f'Run it here:   manage.py vault_keys run-job {job.pk}')
        self.stdout.write('Or start it on Vault -> Key rotation; the scheduler then advances it every minute.')

    def _rotate_customer(self, opts):
        from django.contrib.auth import get_user_model
        from core.models import Organization
        from vault.crypto import jobs
        org = user = None
        if opts.get('org') is not None:
            org = Organization.objects.filter(pk=opts['org']).first()
            if org is None:
                raise CommandError(f'no customer with id {opts["org"]}')
            self.stdout.write(f'Customer: {org.name} (id {org.pk})')
        else:
            user = get_user_model().objects.filter(username=opts['user']).first()
            if user is None:
                raise CommandError(f'no user named {opts["user"]}')
            self.stdout.write(f'Personal vault of {user.username}')
        self._show_plan('customer_kek', organization=org, owner_user=user)
        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply to create the job.'))
            return
        job = jobs.create_job('customer_kek', organization=org, owner_user=user, batch_size=opts['batch_size'],
                              label=_os_user())
        self._created(job, True)

    def _rotate_credential(self, opts):
        import uuid as _uuid
        from vault.crypto import jobs
        try:
            rid = _uuid.UUID(opts['record_uuid'])
        except ValueError:
            raise CommandError('not a record id (UUID)')
        self._show_plan('credential_dek', record_uuid=rid)
        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply to create the job.'))
            return
        job = jobs.create_job('credential_dek', record_uuid=rid, label=_os_user())
        self._created(job, True)

    def _get_job(self, job_id):
        from vault.models_rotation import VaultKeyRotationJob
        job = VaultKeyRotationJob.objects.filter(pk=job_id).first()
        if job is None:
            raise CommandError(f'no rotation job #{job_id}')
        return job

    def _job_line(self, job):
        from vault.crypto import jobs
        pr = jobs.progress(job)
        rate = f', {pr["rate_per_s"]}/s' if pr['rate_per_s'] else ''
        eta = f', about {pr["eta_seconds"]} s left' if pr['eta_seconds'] and job.status == 'running' else ''
        return (f'#{job.pk:<5} {job.kind:<15} {job.status:<10} {job.processed}/{job.total} ({pr["percent"]}%)'
                f'{rate}{eta}, {job.failed_count} failed, scope {job.scope_label}'
                + (f', keys {job.old_kid or "-"} -> {job.new_kid or "-"}' if job.old_kid or job.new_kid else '')
                + (' [dry run]' if job.dry_run else ''))

    def _run_job(self, opts):
        from vault.crypto import jobs
        job = self._get_job(opts['job_id'])
        if job.status in ('pending', 'paused', 'failed'):
            job = jobs.start_job(job, label=_os_user())
            self.stdout.write(f'Started job #{job.pk}.')
        elif job.status not in ('running', 'verifying'):
            raise CommandError(f'job #{job.pk} is {job.status}')
        deadline = None
        if opts.get('max_seconds'):
            import time as _time
            deadline = _time.monotonic() + opts['max_seconds']
        import time as _time
        while True:
            left = None if deadline is None else max(0.0, deadline - _time.monotonic())
            if left is not None and left <= 0:
                break
            ran = jobs.run_job(job.pk, max_seconds=min(left, 10.0) if left is not None else 10.0)
            job = self._get_job(job.pk)
            if ran is None:
                raise CommandError(f'job #{job.pk} is being run by another process (scheduler or console); its '
                                   f'progress shows in vault_keys jobs')
            self.stdout.write(self._job_line(job))
            if job.status not in ('running', 'verifying'):
                break
        for e in (job.error_summary or [])[:20]:
            self.stdout.write(f'  failed: {e.get("ref")} ({e.get("error")})')
        if job.status == 'complete':
            self.stdout.write(self.style.SUCCESS(
                f'Job #{job.pk} complete and verified ({job.processed} item(s); longest write lock '
                f'{job.lock_ms_max} ms). The old key stays decrypt-only; retire it with vault_keys retire once '
                f'a backup has been taken.' if not job.dry_run else f'Dry run complete: {job.detail}.'))
        elif job.status == 'failed':
            raise CommandError(f'job #{job.pk} failed: {job.detail}')

    def _pause_job(self, opts):
        from vault.crypto import jobs
        job = jobs.pause_job(self._get_job(opts['job_id']), label=_os_user())
        self.stdout.write(self.style.SUCCESS(f'Job #{job.pk} paused; resume with vault_keys run-job {job.pk}.'))

    def _jobs(self, opts):
        from datetime import timedelta
        from django.utils import timezone
        from vault.crypto import jobs
        from vault.models_rotation import VaultKeyRotationJob
        qs = VaultKeyRotationJob.objects.select_related('organization', 'owner_user').order_by('-pk')
        if not opts.get('all'):
            qs = qs.filter(Q(status__in=('pending', 'running', 'paused', 'verifying', 'failed'))
                           | Q(created_at__gte=timezone.now() - timedelta(days=30)))
        rows = list(qs[:200])
        if opts.get('json'):
            out = [{'id': j.pk, 'kind': j.kind, 'status': j.status, 'scope': j.scope_label, 'dry_run': j.dry_run,
                    'total': j.total, 'processed': j.processed, 'failed': j.failed_count, 'conflicts': j.conflicts,
                    'old_kid': j.old_kid, 'new_kid': j.new_kid, 'batches': j.batches, 'lock_ms_max': j.lock_ms_max,
                    'lock_ms_total': j.lock_ms_total, 'work_ms_total': j.work_ms_total, 'detail': j.detail,
                    'errors': j.error_summary, 'progress': jobs.progress(j),
                    'started_by': j.started_by_label, 'verified_at': j.verified_at.isoformat() if j.verified_at
                    else None} for j in rows]
            self.stdout.write(json.dumps(out, indent=2, sort_keys=True))
            return
        if not rows:
            self.stdout.write('No rotation jobs.')
        for j in rows:
            self.stdout.write(self._job_line(j))
            if j.detail:
                self.stdout.write(f'        {j.detail}')

    def _retire(self, opts):
        from vault.crypto import jobs
        if opts.get('kid'):
            jobs.retire_root_kid(opts['kid'], label=_os_user())
            self.stdout.write(self.style.SUCCESS(
                f'Root key {opts["kid"]} is retired in the database. It stays in the key file (decrypt-only); '
                f'removing it from the file is a manual step after a verified backup and a new recovery kit.'))
        elif opts.get('customer_key'):
            jobs.retire_customer_key(opts['customer_key'], label=_os_user())
            self.stdout.write(self.style.SUCCESS('Customer key retired (kept, never deleted).'))
        else:
            jobs.retire_data_key(opts['data_key'], label=_os_user())
            self.stdout.write(self.style.SUCCESS('Record key retired (kept, never deleted).'))
