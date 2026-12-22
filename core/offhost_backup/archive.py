"""Build and check the plaintext side of an off-host backup archive.

The archive is a gzip'd tar streamed straight into the encrypting writer —
no unencrypted archive is ever written to disk. Members, all under
``backup/``:

    database.sqlite3   SQLite: an online copy made with SQLite's backup API
    database.sql       MySQL/MariaDB: mysqldump --single-transaction
    media/...          every regular file under MEDIA_ROOT (symlinks skipped)
    manifest.json      versions, engine, row counts, applied migrations,
                       sha256 of every other member, key fingerprints

Never included: keys.env, .env, APP_MASTER_KEY, SECRET_KEY, API_KEY_SECRET,
the AI gateway keys, the backup key itself, or the vault root key file
(vault.keystore.is_excluded_path; restored from its recovery kit instead). The database dump does hold
the secrets the application stores encrypted (vault entries, integration
credentials, this feature's own settings row) — as ciphertext under
APP_MASTER_KEY, which is why the master key must be escrowed separately.

The database dump reuses the routines of the verified pre-upgrade snapshot
(core.upgrade.snapshot): the same SQLite backup API copy and the same
mysqldump invocation with a 0600 option file for the password.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import struct
import shutil
import sqlite3
import subprocess
import tarfile
import time
import zlib
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.utils import timezone

FORMAT = 1
ROOT = 'backup'
# gzip of both archive kinds (roadmap 59.21; measured in docs/optimization/restore/gzip-levels.md): level 6 for
# content that compresses, stored (level 0) for members that do not (pictures, PDFs, archives, Office files).
GZIP_LEVEL = 6
STORE_LEVEL = 0
INCOMPRESSIBLE_RATIO = 0.95     # a sample that level 1 shrinks by less than 5% is stored
SAMPLE_MIN_SIZE = 256 << 10     # smaller members are compressed without sampling
_SAMPLE = 64 << 10
_COPY = 1 << 20


class AdaptiveGzipWriter:
    """A gzip stream whose level can change between tar members.

    Each level change ends the current gzip member and starts a new one. A gzip
    file of several members back to back is one stream (RFC 1952 section 2.2):
    gzip(1), GNU tar, Python's gzip module and tarfile's ``r:gz`` / ``r:*``
    (which older versions use) read it as a single tar.gz. ``tell()`` is the
    uncompressed offset, which tarfile's ``w`` mode needs, so the levels change
    exactly at member boundaries. The sink is not closed."""

    def __init__(self, sink, level=GZIP_LEVEL):
        self._sink = sink
        self._level = level
        self._c = None
        self._crc = self._size = 0
        self._offset = 0

    def set_level(self, level):
        if level != self._level:
            self._end_member()
            self._level = level

    def _start_member(self):
        xfl = b'\x02' if self._level == 9 else (b'\x04' if self._level <= 1 else b'\x00')
        self._sink.write(b'\x1f\x8b\x08\x00\x00\x00\x00\x00' + xfl + b'\xff')
        self._c = zlib.compressobj(self._level, zlib.DEFLATED, -zlib.MAX_WBITS)
        self._crc = self._size = 0

    def _end_member(self):
        if self._c is None:
            return
        self._sink.write(self._c.flush())
        self._sink.write(struct.pack('<II', self._crc & 0xFFFFFFFF, self._size & 0xFFFFFFFF))
        self._c = None

    def write(self, data):
        if not data:
            return 0
        if self._c is None:
            self._start_member()
        self._crc = zlib.crc32(data, self._crc)
        self._size += len(data)
        self._offset += len(data)
        out = self._c.compress(data)
        if out:
            self._sink.write(out)
        return len(data)

    def tell(self):
        return self._offset

    def flush(self):
        pass

    def close(self):
        if self._c is None and self._offset == 0:
            self._start_member()      # an empty archive is still a valid gzip stream
        self._end_member()


def level_for(path, size):
    """GZIP_LEVEL, or STORE_LEVEL when samples from the start and the middle of
    the file do not compress (already-compressed media): deflating those costs
    as much time as anything else and saves nothing."""
    if size < SAMPLE_MIN_SIZE:
        return GZIP_LEVEL
    try:
        with open(path, 'rb') as f:
            sample = f.read(_SAMPLE)
            f.seek(size // 2)
            sample += f.read(_SAMPLE)
    except OSError:
        return GZIP_LEVEL
    if sample and len(zlib.compress(sample, 1)) >= INCOMPRESSIBLE_RATIO * len(sample):
        return STORE_LEVEL
    return GZIP_LEVEL


def open_tar_writer(fileobj):
    """(tar, gz): a tarfile writing through an AdaptiveGzipWriter into ``fileobj``.
    Close the tar, then ``gz.close()``."""
    gz = AdaptiveGzipWriter(fileobj)
    return tarfile.open(fileobj=gz, mode='w', format=tarfile.PAX_FORMAT), gz


def add_file(tar, gz, path, arcname, *, reader=None):
    """Add one regular file at the level that suits it. ``reader`` wraps the open
    file (e.g. _HashingReader); returns it."""
    info = tar.gettarinfo(str(path), arcname=arcname)
    gz.set_level(level_for(path, info.size))
    with open(path, 'rb') as f:
        r = reader(f) if reader else f
        tar.addfile(info, r)
    return info, r


def add_tree(tar, gz, source_dir, arcname):
    """``tar.add(source_dir, arcname)`` with a level per file (``manage.py backup``)."""
    source_dir = Path(source_dir)
    tar.add(str(source_dir), arcname=arcname, recursive=False)
    for dirpath, dirnames, filenames in os.walk(source_dir):
        dirnames.sort()
        base = Path(dirpath)
        for name in sorted(dirnames) + sorted(filenames):
            p = base / name
            rel = f'{arcname}/{p.relative_to(source_dir).as_posix()}'
            if p.is_file() and not p.is_symlink():
                add_file(tar, gz, p, rel)
            else:
                tar.add(str(p), arcname=rel, recursive=False)
# Key tables whose row counts verification compares with the manifest.
KEY_TABLES = ('django_migrations', 'auth_user', 'organizations', 'passwords', 'audit_logs')
# Names that must never be packed (checked again at verification).
FORBIDDEN_NAMES = ('keys.env', '.env', 'env.file', 'gateway_keys.tar')


class ArchiveError(Exception):
    pass


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


class _HashingReader:
    def __init__(self, f):
        self._f = f
        self.hash = hashlib.sha256()

    def read(self, n=-1):
        data = self._f.read(n)
        self.hash.update(data)
        return data


def _engine():
    from core.upgrade.snapshot import db_engine
    return db_engine()


def dump_sqlite(src_path, dst_path):
    """Consistent online copy plus the facts verification compares against."""
    src = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True, timeout=60)
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(dst_path, 0o600)
    con = sqlite3.connect(f'file:{dst_path}?mode=ro', uri=True)
    try:
        cur = con.cursor()
        tables = sorted(r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
        counts = {}
        for t in tables:
            counts[t] = cur.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
        try:
            migrations = sorted(f'{a}.{n}' for a, n in cur.execute('SELECT app, name FROM django_migrations'))
        except sqlite3.Error:
            migrations = []
    finally:
        con.close()
    return {'engine': 'sqlite', 'file': 'database.sqlite3', 'tables': tables,
            'row_counts': counts, 'applied_migrations': migrations}


def mysqldump_options(dump_bin):
    """The dump options both archive kinds use (off-host and ``manage.py
    backup``, roadmap 59.22): consistent snapshot without locking, row by row,
    stored routines and triggers, binary columns as hex (no charset mangling),
    utf8mb4."""
    opts = ['--single-transaction', '--quick', '--routines', '--triggers', '--hex-blob', '--no-tablespaces',
            '--default-character-set=utf8mb4']
    from core.upgrade import snapshot as s
    try:
        helptext = subprocess.run([dump_bin, '--help'], capture_output=True, text=True, timeout=30).stdout
        if isinstance(helptext, str) and '--column-statistics' in helptext and s._db_vendor_is_mariadb():
            opts.append('--column-statistics=0')
    except (OSError, subprocess.SubprocessError):
        pass
    return opts


def run_mysqldump(dst_path):
    """Dump the configured MariaDB/MySQL database to ``dst_path`` (mode 0600).
    The credentials go in a 0600 option file next to it, removed afterwards,
    never on the command line."""
    from core.upgrade import snapshot as s
    dump_bin, _ = s.mysql_tools()
    if not dump_bin:
        raise ArchiveError('mysqldump (or mariadb-dump) is not installed; install the MariaDB/MySQL client tools.')
    defaults = s._mysql_defaults_file(Path(dst_path).parent)
    try:
        r = subprocess.run(
            [dump_bin, f'--defaults-extra-file={defaults}', *mysqldump_options(dump_bin),
             f'--result-file={dst_path}', s._db()['NAME']],
            capture_output=True, text=True, timeout=6 * 3600)
    finally:
        os.unlink(defaults)
    if r.returncode != 0:
        # stderr of mysqldump never contains the password (it is in the option file).
        raise ArchiveError(f'mysqldump failed: {str(r.stderr).strip()[:500]}')
    os.chmod(dst_path, 0o600)


def dump_mysql(dst_path):
    from core.upgrade import snapshot as s
    tables = s._live_tables()
    migrations = s._live_applied_migrations()
    run_mysqldump(dst_path)
    from django.db import connection
    with connection.cursor() as cursor:
        counts = s._count_rows(cursor, [t for t in KEY_TABLES if t in tables], 'mysql')
    return {'engine': 'mysql', 'file': 'database.sql', 'tables': tables,
            'row_counts': counts, 'applied_migrations': migrations}


def dump_database(staging: Path, sqlite_source=None):
    """Dump the live database into ``staging``. ``sqlite_source`` overrides the
    SQLite file (tests use a scratch database, never the production one)."""
    if sqlite_source is not None:
        return dump_sqlite(sqlite_source, staging / 'database.sqlite3')
    engine = _engine()
    if engine == 'sqlite':
        return dump_sqlite(str(settings.DATABASES['default']['NAME']), staging / 'database.sqlite3')
    if engine == 'mysql':
        return dump_mysql(staging / 'database.sql')
    raise ArchiveError(f'Off-host backup does not support the database engine "{engine}" '
                       '(SQLite and MariaDB/MySQL are supported, as for manage.py backup).')


def _key_fingerprints():
    from core.upgrade.snapshot import REQUIRED_KEYS, _setting_or_env, key_fingerprint
    return {k: key_fingerprint(k, _setting_or_env(k)) for k in REQUIRED_KEYS}


def _add_bytes(tar, name, data, mtime):
    info = tarfile.TarInfo(f'{ROOT}/{name}')
    info.size, info.mtime, info.mode = len(data), mtime, 0o600
    tar.addfile(info, io.BytesIO(data))


def write_archive(fileobj, staging: Path, *, media_root=None, sqlite_source=None, backup_key_fingerprint=''):
    """Stream the archive (tar.gz) into ``fileobj``. Returns the manifest."""
    t0 = time.monotonic()
    from config.version import VERSION
    db = dump_database(staging, sqlite_source=sqlite_source)
    db_path = staging / db['file']
    t_db = time.monotonic()
    members = {}
    media_root = Path(media_root if media_root is not None else settings.MEDIA_ROOT)
    now = int(time.time())
    media_files = media_bytes = 0
    tar, gz = open_tar_writer(fileobj)
    with tar:
        info, hr = add_file(tar, gz, db_path, f'{ROOT}/{db["file"]}', reader=_HashingReader)
        members[db['file']] = {'sha256': hr.hash.hexdigest(), 'size': info.size}
        db_path.unlink()   # not needed any more; keep staging small
        if media_root.is_dir():
            from vault.keystore import is_excluded_path
            for p in sorted(media_root.rglob('*')):
                if p.is_symlink() or not p.is_file():
                    continue
                if is_excluded_path(p):
                    continue   # the vault root key never leaves the host in a backup (151.3)
                rel = 'media/' + p.relative_to(media_root).as_posix()
                try:
                    info, hr = add_file(tar, gz, p, f'{ROOT}/{rel}', reader=_HashingReader)
                except (FileNotFoundError, PermissionError):
                    continue   # removed or unreadable mid-run; not worth failing the backup
                members[rel] = {'sha256': hr.hash.hexdigest(), 'size': info.size}
                media_files += 1
                media_bytes += info.size
        manifest = {
            'format': FORMAT,
            'kind': 'clientst0r-offhost-backup',
            'created_at': timezone.now().isoformat(),
            'app_version': VERSION,
            'db': {k: db[k] for k in ('engine', 'file')},
            'tables': db['tables'],
            'row_counts': db['row_counts'],
            'applied_migrations': db['applied_migrations'],
            'media': {'root': str(media_root), 'files': media_files, 'bytes': media_bytes},
            'members': members,
            # Fingerprints only: they tell a restorer whether the escrowed
            # keys are the right ones. The keys themselves are not here.
            'key_fingerprints': _key_fingerprints(),
            'backup_key_fingerprint': backup_key_fingerprint,
            'not_included': ['keys.env / .env (APP_MASTER_KEY, SECRET_KEY, API_KEY_SECRET, DB_*)',
                             'the backup encryption key', 'AI gateway keys', 'application code',
                             'the vault root key file (restore it from its recovery kit)'],
            'timings': {'database_seconds': round(t_db - t0, 2),
                        'total_seconds': round(time.monotonic() - t0, 2)},
        }
        gz.set_level(GZIP_LEVEL)
        _add_bytes(tar, 'manifest.json', json.dumps(manifest, indent=2, sort_keys=True).encode(), now)
    gz.close()
    return manifest


# ---------------------------------------------------------------------------
# verification of a decrypted archive
# ---------------------------------------------------------------------------


def _allowed_member(m, name, parts) -> bool:
    if not name.startswith(ROOT + '/') or name.startswith('/') or '..' in parts:
        return False
    return not (m.issym() or m.islnk()) and (m.isfile() or m.isdir())


def _member_target(base: Path, m, seen: set) -> Path:
    """Where member ``m`` goes under ``base``, or ArchiveError. Only regular
    files and directories under ``backup/`` (no absolute paths, no ``..``, no
    links, devices or FIFOs, no key files, no name twice), each target proven
    to stay inside ``base``."""
    name = m.name
    parts = PurePosixPath(name).parts
    if not _allowed_member(m, name, parts):
        raise ArchiveError(f'unexpected member in archive: {name[:120]}')
    if len(parts) == 2 and parts[1] in FORBIDDEN_NAMES:
        raise ArchiveError(f'archive contains a key file ({parts[1]}); it must never be packed')
    norm = '/'.join(p for p in parts if p not in ('', '.'))
    if norm in seen:
        raise ArchiveError(f'archive member appears twice: {name[:120]}')
    seen.add(norm)
    target = (base / norm).resolve()
    if base not in target.parents:
        raise ArchiveError(f'unexpected member in archive: {name[:120]}')
    return target


def _write_member(tar, m, target: Path) -> dict:
    """Copy one member to a new file (never through an existing path or link),
    hashing it on the way: the checksum check needs no second read."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    src = tar.extractfile(m)
    if src is None:
        raise ArchiveError(f'unreadable member in archive: {m.name[:120]}')
    h, n = hashlib.sha256(), 0
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with src, os.fdopen(fd, 'wb') as out:
        for chunk in iter(lambda: src.read(_COPY), b''):
            h.update(chunk)
            out.write(chunk)
            n += len(chunk)
    if n != m.size:
        raise ArchiveError(f'archive member is truncated: {m.name[:120]}')
    return {'sha256': h.hexdigest(), 'size': n}


def extract_stream(fileobj, dest: Path) -> dict:
    """Extract a tar.gz read sequentially from ``fileobj`` into ``dest``
    (member by member, see _member_target; no extractall, no permissions or
    owners from the archive). Returns {path under backup/: {sha256, size}}
    for every file, computed while it was written."""
    base = Path(dest).resolve()
    files, seen = {}, set()
    # gzip.GzipFile, not tarfile's r|gz: archives are multi-member gzip streams (AdaptiveGzipWriter).
    with gzip.GzipFile(fileobj=fileobj, mode='rb') as gzf, tarfile.open(fileobj=gzf, mode='r|', bufsize=_COPY) as tar:
        for m in tar:
            target = _member_target(base, m, seen)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
                continue
            rel = target.relative_to(base / ROOT).as_posix()
            files[rel] = _write_member(tar, m, target)
    return files


def _read_and_extract(fileobj, work: Path, decrypt):
    """Run the extraction and, for an encrypted stream, prove its end. Returns
    (files, decrypt_error, archive_error)."""
    from .crypto import BackupCryptoError
    try:
        files = extract_stream(fileobj, work)
        if decrypt is not None:
            decrypt.drain()
        return files, None, None
    except BackupCryptoError as e:
        return None, e, None
    except (tarfile.TarError, OSError, EOFError, ArchiveError, zlib.error) as e:
        if decrypt is not None:
            try:
                decrypt.drain()      # damage in the ciphertext is the better explanation
            except BackupCryptoError as ce:
                return None, ce, None
            except Exception:  # noqa: BLE001 -- the archive error below is reported instead
                pass
        return None, None, e


def check_stream(fileobj, work: Path, *, decrypt=None):
    """Single pass (roadmap 59.21): extract the plaintext tar.gz read from
    ``fileobj`` into ``work``, hashing every file as it is written, then run
    every check of the restore verification on the result. ``decrypt`` is the
    crypto.DecryptingReader feeding ``fileobj``, if any: its end is read so a
    truncated or extended archive fails. Never touches the live database.
    Returns (ok, checks, manifest); nothing in ``work`` may be used unless ok."""
    checks = []
    files, crypto_error, archive_error = _read_and_extract(fileobj, work, decrypt)
    if crypto_error is not None:
        checks.append(('decrypt', False, str(crypto_error)))
        return False, checks, {}
    if decrypt is not None:
        checks.append(('decrypt', True, 'every segment authenticated with the backup key'))
    if archive_error is not None:
        checks.append(('archive listing', False, f'cannot read archive: {archive_error}'))
        return False, checks, {}
    return _check_contents(files, work / ROOT, checks)


def check_extracted(plain_tar_path, work: Path):
    """Extract a decrypted tar.gz file into ``work`` and check it. Never touches
    the live database. Returns (ok, checks, manifest)."""
    with open(plain_tar_path, 'rb') as f:
        return check_stream(f, work)


def _checksum_problems(files, listed):
    """Hashes computed during extraction against the manifest: every listed file
    present and equal, and no file the manifest does not list."""
    bad = []
    for rel, meta in listed.items():
        got = files.get(rel)
        if got is None:
            bad.append(f'{rel}: missing')
        elif not isinstance(meta, dict) or got['sha256'] != meta.get('sha256'):
            bad.append(f'{rel}: checksum mismatch')
    return bad + [f'{rel}: not in the manifest' for rel in sorted(set(files) - set(listed) - {'manifest.json'})]


def _check_contents(files, root: Path, checks):
    checks.append(('archive listing', True, f'{len(files)} members'))
    try:
        manifest = json.loads((root / 'manifest.json').read_text())
    except (OSError, ValueError) as e:
        checks.append(('manifest', False, f'manifest.json missing or unreadable: {e.__class__.__name__}'))
        return False, checks, {}
    if not isinstance(manifest, dict) or manifest.get('kind') != 'clientst0r-offhost-backup':
        checks.append(('manifest', False, 'not a Clientst0r off-host backup manifest'))
        return False, checks, manifest if isinstance(manifest, dict) else {}
    checks.append(('manifest', True, f"v{manifest.get('app_version')}, {manifest.get('created_at')}"))

    listed = manifest.get('members') or {}
    bad = _checksum_problems(files, listed)
    if bad:
        checks.append(('checksums', False, '; '.join(bad[:5])))
        return False, checks, manifest
    checks.append(('checksums', True, f"{len(listed)} files match the manifest"))
    return _check_database(manifest, root, checks), checks, manifest


def _check_database(manifest, root: Path, checks):
    engine = (manifest.get('db') or {}).get('engine')
    db_file = root / (manifest.get('db') or {}).get('file', '')
    if engine == 'sqlite':
        return verify_sqlite(db_file, manifest, checks)
    if engine == 'mysql':
        return verify_mysql_dump(db_file, manifest, checks)
    checks.append(('database', False, f'unknown engine {engine!r}'))
    return False


def verify_sqlite(db_file, manifest, checks):
    try:
        con = sqlite3.connect(f'file:{db_file}?mode=ro', uri=True)
    except sqlite3.Error as e:
        checks.append(('database integrity', False, f'cannot open: {e}'))
        return False
    try:
        cur = con.cursor()
        res = cur.execute('PRAGMA integrity_check').fetchone()[0]
        if res != 'ok':
            checks.append(('database integrity', False, f'PRAGMA integrity_check: {res[:200]}'))
            return False
        checks.append(('database integrity', True, 'PRAGMA integrity_check: ok'))
        expected = manifest.get('row_counts') or {}
        wrong, seen = [], []
        for t in KEY_TABLES:
            if t not in expected:
                continue
            try:
                n = cur.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
            except sqlite3.Error as e:
                wrong.append(f'{t}: {e}')
                continue
            seen.append(f'{t}={n}')
            if n != expected[t]:
                wrong.append(f'{t}: {n} rows, manifest says {expected[t]}')
        if wrong:
            checks.append(('row counts', False, '; '.join(wrong[:5])))
            return False
        if 'django_migrations' in expected and not cur.execute('SELECT COUNT(*) FROM django_migrations').fetchone()[0]:
            checks.append(('row counts', False, 'django_migrations is empty'))
            return False
        checks.append(('row counts', True, ', '.join(seen) or 'no key tables in this database'))
        return True
    except sqlite3.DatabaseError as e:
        checks.append(('database integrity', False, f'not a readable SQLite database: {e}'))
        return False
    finally:
        con.close()


def verify_mysql_dump(path, manifest, checks):
    """Structural check of a mysqldump file: complete trailer, a CREATE TABLE
    for every table the manifest lists, and the migration history."""
    created, has_migrations, completed = set(), False, False
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                if line.startswith('CREATE TABLE `'):
                    created.add(line.split('`')[1])
                elif line.startswith('INSERT INTO `django_migrations`'):
                    has_migrations = True
                elif line.startswith('-- Dump completed'):
                    completed = True
    except OSError as e:
        checks.append(('database dump', False, f'cannot read: {e}'))
        return False
    if not completed:
        checks.append(('database dump', False, 'no "-- Dump completed" trailer: the dump was cut short'))
        return False
    missing = sorted(set(manifest.get('tables') or []) - created)
    if missing:
        checks.append(('database dump', False, f'dump does not create: {missing[:10]}'))
        return False
    if not has_migrations:
        checks.append(('database dump', False, 'dump has no django_migrations rows'))
        return False
    checks.append(('database dump', True, f'{len(created)} tables and the migration history present'))
    return True


def private_dir(path: Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- owner-only private directory
    return path


def rmtree(path):
    shutil.rmtree(path, ignore_errors=True)
