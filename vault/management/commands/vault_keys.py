"""manage.py vault_keys — the vault root key file and its offline recovery kit
(roadmap 151.3, docs/vault_security/ROOT_KEY.md).

    init                                  create the root key file (never overwrites)
    status [--json] [--record]            mode, path, kids present vs referenced, kit verification
    export-recovery-kit --out FILE|-      encrypted kit (Argon2id + AES-256-GCM)       alias: export-kit
    verify-recovery-kit FILE              decrypt in memory, compare with live keys   alias: verify-kit
    restore-kit FILE                      recreate the key file on a rebuilt host
    rotate-root [--apply]                 add a new active root key (dry run unless --apply)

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
            'restore-kit': self._restore, 'rotate-root': self._rotate,
        }[op]
        try:
            handler(opts)
        except (keystore.KeystoreError, recovery_kit.KitError) as e:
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
        self.stdout.write('Nothing in the database is encrypted under the root key yet, so nothing needs re-wrapping '
                          'now; once envelope encryption is on, re-wrapping runs as a rotation job.')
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
