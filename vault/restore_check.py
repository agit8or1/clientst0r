"""Backup restore test (roadmap 151.18, audit 2026-12-15 §9, docs/vault_security/RECOVERY.md).

Proves that a backup can be brought back and that every vault secret in it opens
with the keys the operator would have after a disaster, without touching the live
installation:

1. The archive is authenticated and unpacked into a new private (0700) temporary
   directory:
     * ``manage.py backup`` archives (``.tar.gz.enc`` / ``.tar.gz``): Fernet
       authentication of the whole file for ``.enc``, then the integrity manifest
       (``core.backup_integrity``); an unencrypted archive without a manifest is
       refused (it cannot be checked);
     * off-host archives (``CS0RBK1``): every segment authenticated with the
       backup key, then the archive manifest checksums (``core.offhost_backup``).
2. The database file is copied into that directory as a clean, separate SQLite
   database. MySQL/MariaDB dumps are not restored here (that needs a scratch
   database server); the test reports that and fails rather than pretending.
3. A temporary key directory (0700) receives the root key file: opened from the
   recovery kit with its passphrase (the real disaster path), or a copy of this
   server's key file, or nothing (legacy mode: everything is on APP_MASTER_KEY).
4. A separate process (``manage.py vault_restore_check`` with
   ``config.settings_restore_check``) opens that database with those keys and the
   configured APP_MASTER_KEY, applies migrations when the backup is from an older
   version, unwraps every customer key and reads every vault entry, Personal vault
   entry and integration secret back through the normal readers.

The result is recorded as a ``VaultMigrationRun`` (stage ``restore_test``) with the
backup's name, size, time and SHA-256, counts per format and the refs and error
classes of whatever failed; it is audited. The preflight of the migration requires
a passing restore test of the backup it relies on.

Nothing here prints, logs, audits or stores a secret value or key material. The
temporary directory (which briefly holds a decrypted copy of the database and the
key file) is removed when the test ends, whatever the outcome.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess  # nosec B404 -- runs this application's own manage.py with a fixed argument list
import sys
import tarfile
import tempfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

SQLITE_MAGIC = b'SQLite format 3\x00'
OFFHOST_MAGIC = b'CS0RBK1\n'
CHECK_TIMEOUT = 3600
ENV_DB = 'CLIENTST0R_RESTORE_CHECK_DB'
ENV_KEY_FILE = 'CLIENTST0R_RESTORE_CHECK_KEY_FILE'
ENV_DIGEST_KEY = 'CLIENTST0R_RESTORE_CHECK_DIGEST_KEY'


MAX_LISTED = 200


def _err(exc):
    return type(exc).__name__


class RestoreTestError(Exception):
    """A step of the restore test failed; the message names no value or key."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- owner-only private directory
    return path


def _safe_extract(tar_path: Path, dest: Path):
    base = dest.resolve()
    with tarfile.open(tar_path, 'r:*') as tar:
        members = tar.getmembers()
        for m in members:
            parts = Path(m.name).parts
            if m.name.startswith('/') or '..' in parts or m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
                raise RestoreTestError(f'unexpected archive member {m.name[:120]!r}')
        # Member by member, each target proven to stay inside dest: no
        # extractall, no links, no device files, no permissions from the archive.
        for m in members:
            target = (base / m.name).resolve()
            if target != base and base not in target.parents:
                raise RestoreTestError(f'unexpected archive member {m.name[:120]!r}')
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
                continue
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            src = tar.extractfile(m)
            if src is None:
                raise RestoreTestError(f'unreadable archive member {m.name[:120]!r}')
            with src, open(target, 'wb') as out:
                shutil.copyfileobj(src, out)
    root = dest / 'backup'
    if not root.is_dir():
        raise RestoreTestError('the archive has no backup/ directory')
    return root


def unpack(backup: Path, work: Path, *, backup_key_text=None) -> dict:
    """Authenticate and unpack ``backup`` into ``work``. Returns
    {'format', 'db_file', 'integrity', 'engine'}; raises RestoreTestError."""
    with open(backup, 'rb') as fh:
        head = fh.read(len(OFFHOST_MAGIC))
    if head == OFFHOST_MAGIC:
        from core.offhost_backup import archive as arc
        from core.offhost_backup import crypto
        if not backup_key_text:
            raise RestoreTestError('this is an off-host archive: give its backup key (--backup-key-file)')
        plain = work / 'archive.tar.gz'
        try:
            crypto.decrypt_file(backup, plain, backup_key_text)
        except crypto.BackupCryptoError as e:
            raise RestoreTestError(f'the archive did not authenticate with the backup key ({e})') from None
        ok, checks, manifest = arc.check_extracted(plain, _private_dir(work / 'x'))
        plain.unlink(missing_ok=True)
        if not ok:
            failed = '; '.join(f'{name}: {detail}' for name, good, detail in checks if not good)
            raise RestoreTestError(f'the off-host archive failed its checks ({failed[:300]})')
        db = manifest.get('db') or {}
        return {'format': 'offhost', 'engine': db.get('engine', ''),
                'db_file': work / 'x' / 'backup' / db.get('file', ''),
                'integrity': 'every segment authenticated with the backup key; manifest checksums match'}

    from core.backup_integrity import BackupIntegrityError, ManifestMissing, verify
    encrypted = backup.suffix == '.enc'
    tar_path = backup
    if encrypted:
        from cryptography.fernet import InvalidToken
        from vault.encryption import get_multi_fernet
        try:
            data = get_multi_fernet().decrypt(backup.read_bytes())
        except InvalidToken:
            raise RestoreTestError('the encrypted archive did not authenticate: it was changed, or it was made '
                                   'with another APP_MASTER_KEY') from None
        tar_path = work / 'archive.tar.gz'
        fd = os.open(tar_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        del data
    try:
        root = _safe_extract(tar_path, _private_dir(work / 'x'))
    except (tarfile.TarError, OSError, EOFError) as e:
        raise RestoreTestError(f'the archive cannot be read ({type(e).__name__})') from None
    finally:
        if encrypted:
            tar_path.unlink(missing_ok=True)
    try:
        result = verify(root)
        integrity = f'manifest authentic; {result["files"]} file(s) match'
    except ManifestMissing:
        if not encrypted:
            raise RestoreTestError('this unencrypted archive has no integrity manifest, so changes to it cannot '
                                   'be detected; make a new backup') from None
        integrity = 'archive authenticated by its encryption (older backup without a manifest)'
    except BackupIntegrityError as e:
        raise RestoreTestError(f'integrity check failed: {e}') from None
    meta = {}
    try:
        meta = json.loads((root / 'metadata.json').read_text())
    except (OSError, ValueError):
        pass
    engine = 'sqlite' if 'sqlite3' in str(meta.get('database_engine', '')) else (
        'mysql' if 'mysql' in str(meta.get('database_engine', '')) else '')
    return {'format': 'backup', 'engine': engine, 'db_file': root / 'database.sql', 'integrity': integrity}


def _key_file(work: Path, *, kit_path=None, passphrase=None, use_live_key=True):
    """(path or None, source label). Writes the root key file into a private temp dir."""
    from vault import keystore, recovery_kit
    keydir = _private_dir(work / 'keys')
    path = keydir / 'root.key'
    if kit_path:
        try:
            kit = recovery_kit.parse_kit(Path(kit_path).read_bytes())
            opened = recovery_kit.open_kit(kit, passphrase or '')
        except OSError:
            raise RestoreTestError('the recovery kit file cannot be read') from None
        except recovery_kit.KitError as e:
            raise RestoreTestError(f'the recovery kit did not open ({e})') from None
        keystore.write_new_file(path, opened)
        return path, 'recovery_kit'
    if use_live_key and keystore.is_configured():
        keystore.write_new_file(path, keystore.load(use_cache=False))
        return path, 'live_key_file'
    return None, 'none'


def run_check(db_file: Path, key_file, *, digest_key=None, timeout=CHECK_TIMEOUT) -> dict:
    """Run ``manage.py vault_restore_check`` in a separate process against
    ``db_file`` with ``key_file``. Returns its JSON report."""
    env = dict(os.environ)
    env['DJANGO_SETTINGS_MODULE'] = 'config.settings_restore_check'
    env[ENV_DB] = str(db_file)
    env[ENV_KEY_FILE] = str(key_file or '')
    env.pop(ENV_DIGEST_KEY, None)
    if digest_key:
        env[ENV_DIGEST_KEY] = digest_key.hex()   # environment, not argv: argv is visible to every local user
    manage = Path(settings.BASE_DIR) / 'manage.py'
    try:
        proc = subprocess.run(  # nosec B603 -- fixed argv: this interpreter and this application's manage.py
            [sys.executable, str(manage), 'vault_restore_check'], env=env, cwd=str(settings.BASE_DIR),
            capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise RestoreTestError(f'the restored database was not checked within {timeout} seconds') from None
    line = ''
    for candidate in reversed((proc.stdout or '').splitlines()):
        if candidate.startswith('{'):
            line = candidate
            break
    if proc.returncode != 0 or not line:
        tail = (proc.stderr or '').strip().splitlines()[-1:] or ['no output']
        raise RestoreTestError(f'the check of the restored database did not complete ({tail[0][:200]})')
    try:
        return json.loads(line)
    except ValueError:
        raise RestoreTestError('the check of the restored database returned no report') from None


def restore_test(backup_path, *, kit_path=None, passphrase=None, backup_key_text=None, use_live_key=True,
                 user=None, label='', request=None, record=True, digest_key=None, timeout=CHECK_TIMEOUT):
    """Run the whole restore test. Returns (ok, report, backup description) and,
    with ``record``, the VaultMigrationRun. ``digest_key`` (tests): the report
    carries one HMAC over every (ref, purpose, plaintext) read back."""
    backup = Path(backup_path)
    if not backup.is_file():
        raise RestoreTestError('the backup file does not exist or is not a regular file')
    st = backup.stat()
    desc = {'kind': 'file', 'path': str(backup), 'name': backup.name, 'size': st.st_size,
            'made_at': timezone.datetime.fromtimestamp(st.st_mtime, tz=timezone.get_current_timezone()).isoformat(),
            'sha256': _sha256(backup)}
    report = {'key_source': None}
    ok = False
    work = Path(tempfile.mkdtemp(prefix='cs0r-restore-test-'))
    try:
        os.chmod(work, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- owner-only private directory
        try:
            unpacked = unpack(backup, work, backup_key_text=backup_key_text)
            report.update(format=unpacked['format'], integrity=unpacked['integrity'], engine=unpacked['engine'])
            db_src = unpacked['db_file']
            if not db_src.is_file():
                raise RestoreTestError('the archive holds no database dump')
            with open(db_src, 'rb') as fh:
                magic = fh.read(len(SQLITE_MAGIC))
            if magic != SQLITE_MAGIC:
                raise RestoreTestError('the database dump is a MySQL/MariaDB dump; restoring it needs a scratch '
                                       'database server, which this test does not set up (restore it into a '
                                       'staging server and run manage.py vault_migrate verify there)')
            db_file = _private_dir(work / 'db') / 'restored.sqlite3'
            shutil.copyfile(db_src, db_file)
            os.chmod(db_file, 0o600)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- owner-only file
            shutil.rmtree(work / 'x', ignore_errors=True)   # the extracted copy is no longer needed
            key_file, source = _key_file(work, kit_path=kit_path, passphrase=passphrase, use_live_key=use_live_key)
            report['key_source'] = source
            check = run_check(db_file, key_file, digest_key=digest_key, timeout=timeout)
            report['check'] = check
            ok = bool(check.get('ok'))
            if not ok:
                report['problems'] = check.get('problems') or ['values in the restored database did not decrypt']
        except RestoreTestError as e:
            report['problems'] = [str(e)]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    run = None
    if record:
        from vault import migration_tools as mt
        run = mt.record_restore_test(ok=ok, backup=desc, report=report, user=user, label=label, request=request)
    return ok, report, desc, run


def check_database(digest_key=None, report=None):
    """Read every customer key, vault entry and integration secret of the current
    database back with the configured keys. Used by ``manage.py
    vault_restore_check`` on the restored copy (and by tests on the source, to
    compare). Returns the report dict (refs and error classes; never a value).
    ``digest_key`` (bytes): one HMAC-SHA256 over every (ref, purpose, plaintext)."""
    import hashlib
    import hmac
    report = report if report is not None else {'problems': []}
    report.setdefault('problems', [])
    digest = hmac.new(digest_key, digestmod=hashlib.sha256) if digest_key else None
    from vault import keystore
    from vault import secret_fields as sf
    from vault import secret_fields_v3 as v3
    from vault.crypto import CRYPTO_VERSION_ENVELOPE, jobs, keys
    from vault.models import Password, PersonalVault
    from vault.models_envelope import VaultCustomerKey
    from vault.models_keystore import VaultRootKeyRef

    # root keys: what the database references against what the key file holds
    held, fps = [], {}
    try:
        if keystore.is_configured():
            loaded = keystore.load(use_cache=False)
            held, fps = loaded.kids(), loaded.fingerprints()
    except keystore.KeystoreError as e:
        report['problems'].append(f'the root key file does not load ({_err(e)})')
    refs = list(VaultRootKeyRef.objects.exclude(status='retired').values_list('kid', 'fingerprint'))
    referenced = sorted(k for k, _fp in refs)
    missing = [k for k in referenced if k not in held]
    mismatched = sorted(k for k, fp in refs if k in fps and fp and fps[k] != fp)
    report['root_keys'] = {'referenced': referenced, 'held': sorted(held), 'missing': missing,
                           'mismatched': mismatched}
    if missing:
        report['problems'].append(f'root key(s) {", ".join(missing)} referenced by the backup are not in the key '
                                  f'file used (an older key file or recovery kit is needed)')
    if mismatched:
        report['problems'].append(f'root key(s) {", ".join(mismatched)} in the key file used are not the keys the '
                                  f'backup was made with (different fingerprint: a replaced key file; the recovery '
                                  f'kit of the old key file is needed)')

    # customer keys
    ck = {'checked': 0, 'failed': []}
    for row in VaultCustomerKey.objects.exclude(status='retired').order_by('pk'):
        ck['checked'] += 1
        try:
            keys.unwrap_customer_key(row)
        except Exception as e:  # noqa: BLE001 - reported by class
            ck['failed'].append({'ref': f'{row.scope_label} v{row.version} ({row.root_kid})', 'error': _err(e)})
    ck['failed_count'] = len(ck['failed'])
    ck['failed'] = ck['failed'][:MAX_LISTED]
    report['customer_keys'] = ck

    # vault entries
    rec = {'checked': 0, 'legacy': 0, 'v3': 0, 'host_proof_skipped': 0, 'failed': []}
    pairs = []
    for model in (Password, PersonalVault):
        pks = list(model._base_manager.order_by('pk').values_list('pk', flat=True))
        for start in range(0, len(pks), 200):
            chunk = pks[start:start + 200]
            raws = jobs._raw_columns(model, chunk)
            for r in model._base_manager.filter(pk__in=chunk).order_by('pk'):
                if getattr(r, 'protection', 'server') != 'server':
                    rec['host_proof_skipped'] += 1
                    continue
                rec['checked'] += 1
                rec['v3' if r.crypto_version >= CRYPTO_VERSION_ENVELOPE else 'legacy'] += 1
                try:
                    values = jobs.record_plaintexts(r, raws[r.pk])
                except Exception as e:  # noqa: BLE001
                    rec['failed'].append({'ref': str(r.record_uuid), 'error': _err(e)})
                    continue
                if digest is not None:
                    for column, (purpose, plaintext) in values.items():
                        pairs.append((f'{model.__name__}:{r.record_uuid}', purpose, plaintext))
    rec['failed_count'] = len(rec['failed'])
    rec['failed'] = rec['failed'][:MAX_LISTED]
    report['records'] = rec

    # integration and service secrets
    fl = {'checked': 0, 'enc2': 0, 'enc3': 0, 'other': 0, 'failed': []}
    from django.db.models import ExpressionWrapper, F, TextField
    for model, field in v3.iter_fields():
        # The stored value as text, without the field's decrypting converter.
        rows = (model._base_manager.annotate(_raw=ExpressionWrapper(F(field.name), output_field=TextField()))
                .exclude(_raw__isnull=True).exclude(_raw='').values_list('pk', '_raw'))
        for pk, raw in rows:
            ref = f'{v3.field_label(model, field)}#{pk}'
            if v3.is_v3(raw):
                kind = 'enc3'
            elif sf.is_sealed_v2(raw):
                kind = 'enc2'
            else:
                fl['other'] += 1   # plaintext written before encryption, or another legacy form
                continue
            fl['checked'] += 1
            fl[kind] += 1
            try:
                plaintext = sf.unseal(raw, field.row_aad(pk))
            except Exception as e:  # noqa: BLE001
                fl['failed'].append({'ref': ref, 'error': _err(e)})
                continue
            if digest is not None:
                pairs.append((ref, 'field', plaintext))
    fl['failed_count'] = len(fl['failed'])
    fl['failed'] = fl['failed'][:MAX_LISTED]
    report['fields'] = fl

    if ck['failed_count']:
        report['problems'].append(f'{ck["failed_count"]} customer key(s) do not unwrap with the root key file used')
    if rec['failed_count']:
        report['problems'].append(f'{rec["failed_count"]} vault entr(ies) do not decrypt')
    if fl['failed_count']:
        report['problems'].append(f'{fl["failed_count"]} integration secret(s) do not decrypt')
    if digest is not None:
        for ref, purpose, plaintext in sorted(pairs):
            digest.update(json.dumps([ref, purpose, plaintext]).encode('utf-8'))
        report['digest'] = digest.hexdigest()
    report['ok'] = not report['problems']
    return report
