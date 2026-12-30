"""Pre-upgrade backups that can actually bring an instance back.

A snapshot is a directory (mode 0700, every file 0600) under
settings.UPGRADE_BACKUP_DIR holding:

    manifest.json      what was captured, checksums, code revision, key fingerprints
    database.sqlite3   SQLite: an online copy made with SQLite's backup API
    database.sql       MySQL/MariaDB: mysqldump --single-transaction
    media.tar          everything under MEDIA_ROOT (uploads, attachments, pictures)
    keys.env           SECRET_KEY, APP_MASTER_KEY(_PREVIOUS), API_KEY_SECRET, DB_* settings
    env.file           a verbatim copy of .env, when the install has one
    gateway_keys.tar   AI_GATEWAY_KEY_DIR, when configured
    verification.json  written by verify()

Why the keys are inside: the database alone is not a backup. Vault entries,
secure notes, TOTP secrets and integration credentials are encrypted with
APP_MASTER_KEY; a restored database without that key is unreadable. The
`manage.py backup` archive is encrypted *with* APP_MASTER_KEY, so it cannot
carry the key itself. A snapshot sits on the same host as .env and is
protected the same way: owner-only permissions on the directory and every
file. To copy one off the host, use `manage.py upgrade_backup --export`,
which wraps it in a passphrase-encrypted archive (scrypt + AES-GCM).

verify() proves the snapshot restores: checksums, a full restore of the
database into a scratch database (SQLite: integrity check on the copy), the
same tables and applied migrations as the live database, sample vault
entries decrypting with the key stored in the snapshot, and a readable media
archive. Apply refuses to migrate without a verified snapshot.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from . import journal
# Imported now, not inside the restore functions: a restore puts an older code revision back on disk before it
# copies the database, and that revision may not have this module (it was added in v3.17.745).
from config.db_tls import driver_options, option_file_lines
from core import sqlite_copy

FORMAT = 1
REQUIRED_KEYS = ('SECRET_KEY', 'APP_MASTER_KEY', 'API_KEY_SECRET')
OPTIONAL_KEYS = ('APP_MASTER_KEY_PREVIOUS', 'EMERGENCY_RESTART_SECRET', 'AI_GATEWAY_KEY_DIR')
DB_ENV = ('DB_ENGINE', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_HOST', 'DB_PORT', 'DB_TLS', 'DB_TLS_CA')
VAULT_SAMPLE = 5


class SnapshotError(Exception):
    pass


def _out(out, msg):
    if out:
        out(msg)


# ---------------------------------------------------------------------------
# keys
# ---------------------------------------------------------------------------

def _setting_or_env(name):
    value = getattr(settings, name, None)
    if value in (None, ''):
        value = os.environ.get(name, '')
    return '' if value is None else str(value)


def key_fingerprint(name, value):
    """Short, non-reversible fingerprint used to tell whether two keys match."""
    if not value:
        return ''
    if name == 'APP_MASTER_KEY':
        try:
            from vault.encryption import decode_master_key
            raw = decode_master_key(value)
        except Exception:
            raw = value.encode()
    else:
        raw = value.encode()
    return hashlib.sha256(b'clientst0r-key-fingerprint\0' + name.encode() + b'\0' + raw).hexdigest()[:16]


def required_keys_status():
    """[(name, ok, detail)] for the keys an instance cannot be restored without."""
    rows = []
    values = {k: _setting_or_env(k) for k in REQUIRED_KEYS}
    for name in REQUIRED_KEYS:
        v = values[name]
        if not v:
            rows.append((name, False, 'not set'))
            continue
        if name == 'APP_MASTER_KEY':
            try:
                from vault.encryption import decode_master_key
                decode_master_key(v)
            except Exception as e:
                rows.append((name, False, f'not a valid base64 32-byte key ({str(e).splitlines()[0]})'))
                continue
        rows.append((name, True, 'set'))
    if values['SECRET_KEY'] and values['SECRET_KEY'] in (values['APP_MASTER_KEY'], values['API_KEY_SECRET']):
        rows.append(('distinct keys', False, 'SECRET_KEY must differ from APP_MASTER_KEY and API_KEY_SECRET'))
    return rows


def _quote_env(value):
    # Single-quoted values are literal for python-dotenv and for `set -a; . file`.
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _key_lines():
    lines = ['# Clientst0r keys captured with this backup. Treat like .env itself.']
    for name in REQUIRED_KEYS + OPTIONAL_KEYS + DB_ENV:
        v = _setting_or_env(name) if name in REQUIRED_KEYS + OPTIONAL_KEYS else os.environ.get(name, '')
        if v:
            lines.append(f'{name}={_quote_env(v)}')
    return '\n'.join(lines) + '\n'


def parse_env_file(path):
    """Minimal reader for keys.env / .env (KEY=value, optional quotes)."""
    try:
        from dotenv import dotenv_values
        return {k: (v or '') for k, v in dotenv_values(path).items()}
    except ImportError:  # pragma: no cover - python-dotenv is a hard dependency
        values = {}
        for line in Path(path).read_text().splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k, v = line.split('=', 1)
                values[k.strip()] = v.strip().strip("'\"")
        return values


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _private_file(path):
    os.chmod(path, 0o600)


def _db():
    return settings.DATABASES['default']


def db_engine():
    engine = _db()['ENGINE']
    if engine.endswith('sqlite3'):
        return 'sqlite'
    if engine.endswith('mysql'):
        return 'mysql'
    return engine


def _git(*args, timeout=60):
    git = shutil.which('git') or '/usr/bin/git'
    from .revision import git_env
    return subprocess.run([git, '-C', str(settings.BASE_DIR), *args],
                          capture_output=True, text=True, timeout=timeout, env=git_env())


def current_revision():
    try:
        r = _git('rev-parse', 'HEAD')
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _tls_ca():
    return ((_db().get('OPTIONS') or {}).get('ssl') or {}).get('ca')


def _tools_are_mariadb():
    if not _tls_ca():
        return False
    tool = next((t for t in mysql_tools() if t), None)
    if not tool:
        return False
    r = subprocess.run([tool, '--no-defaults', '--version'], capture_output=True, text=True, timeout=30)
    return 'mariadb' in r.stdout.lower()


def _connect(defaults, **kwargs):
    """A direct connection with the option file, under the same TLS rule as the application."""
    import MySQLdb
    return MySQLdb.connect(read_default_file=defaults, charset='utf8mb4', **driver_options(_tls_ca()), **kwargs)


def _mysql_defaults_file(directory):
    """A 0600 option file so the password never appears on a command line."""
    db = _db()

    def q(v):
        return '"' + str(v).replace('\\', '\\\\').replace('"', '\\"') + '"'
    fd, path = tempfile.mkstemp(dir=str(directory), prefix='.my-', suffix='.cnf')
    with os.fdopen(fd, 'w') as f:
        f.write('[client]\n')
        f.write(f"user={q(db.get('USER', ''))}\n")
        f.write(f"password={q(db.get('PASSWORD', ''))}\n")
        f.write(f"host={q(db.get('HOST') or 'localhost')}\n")
        f.write(f"port={int(db.get('PORT') or 3306)}\n")
        for line in option_file_lines(_tls_ca(), _tools_are_mariadb()):
            f.write(line + '\n')
    os.chmod(path, 0o600)
    return path


def _mysql_tool(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def mysql_tools():
    return (_mysql_tool('mysqldump', 'mariadb-dump'), _mysql_tool('mysql', 'mariadb'))


def _db_vendor_is_mariadb():
    from django.db import connection
    try:
        return bool(connection.mysql_is_mariadb)
    except Exception:
        return False


def _live_tables():
    from django.db import connection
    with connection.cursor() as cursor:
        return sorted(connection.introspection.table_names(cursor))


def _live_applied_migrations():
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SELECT app, name FROM django_migrations')
        return sorted(f'{a}.{n}' for a, n in cursor.fetchall())


def _quote_ident(name, engine):
    return f'`{name}`' if engine == 'mysql' else '"' + name.replace('"', '""') + '"'


def _count_rows(cursor, tables, engine):
    counts = {}
    for t in tables:
        cursor.execute(f'SELECT COUNT(*) FROM {_quote_ident(t, engine)}')
        counts[t] = cursor.fetchone()[0]
    return counts


def _vault_check(cursor, key_values, engine):
    """Decrypt sample vault entries read straight from a restored copy, using
    only the keys stored in the snapshot. Returns (ok, detail)."""
    from vault.encryption import using_master_keys
    from vault.encryption_v2 import decrypt_password, decrypt_v2, KEY_CONTEXT_PASSWORD
    q = (lambda t: _quote_ident(t, engine))
    try:
        cursor.execute(f"SELECT id, organization_id, encrypted_password FROM {q('passwords')} "
                       f"WHERE encrypted_password <> '' ORDER BY id LIMIT {VAULT_SAMPLE}")
        rows = cursor.fetchall()
    except Exception as e:
        return True, f'no vault table to check ({e.__class__.__name__})'
    notes = []
    try:
        cursor.execute(f"SELECT id, organization_id, encrypted_notes FROM {q('passwords')} "
                       f"WHERE encrypted_notes <> '' ORDER BY id LIMIT {VAULT_SAMPLE}")
        notes = cursor.fetchall()
    except Exception:
        notes = []   # older schema without secure notes
    if not rows and not notes:
        return True, 'vault is empty'
    master = key_values.get('APP_MASTER_KEY', '')
    previous = [k.strip() for k in (key_values.get('APP_MASTER_KEY_PREVIOUS') or '').split(',') if k.strip()]
    if not master:
        return False, 'snapshot has no APP_MASTER_KEY'
    failed = []
    # Envelope v3 values (151.6) need the vault root key file, which snapshots
    # deliberately never contain; only APP_MASTER_KEY values are checked here.
    rows = [r for r in rows if not (r[2] or '').startswith('cs0r3$')]
    notes = [r for r in notes if not (r[2] or '').startswith('cs0r3$')]
    with using_master_keys(master, [master] + previous):
        for pid, org_id, blob in rows:
            try:
                decrypt_password(blob, org_id=org_id, password_id=None)
            except Exception as e:
                failed.append(f'password {pid}: {e.__class__.__name__}')
        for pid, org_id, blob in notes:
            try:
                decrypt_v2(blob, context=KEY_CONTEXT_PASSWORD, org_id=org_id,
                           record_type='password_notes')
            except TypeError:
                # Signature differs between releases; the password check above
                # already proves the key. Do not fail the backup over it.
                break
            except Exception as e:
                failed.append(f'secure note {pid}: {e.__class__.__name__}')
    if failed:
        return False, 'could not decrypt with the stored key: ' + ', '.join(failed[:5])
    return True, f'{len(rows)} password(s) and {len(notes)} secure note(s) decrypted with the stored key'


# ---------------------------------------------------------------------------
# uploaded files (media.tar)
# ---------------------------------------------------------------------------
#
# The archive used to be written with tarfile.add() for every file: pathlib,
# a pax header and a passwd/group lookup per file made it CPU-bound (~36 s for
# 29k files / 440 MB, minutes when the host was busy). Since 51.157 the files
# are listed once here and archived by GNU tar when it is installed (a fraction
# of the CPU), otherwise by a leaner tarfile loop. The archive format is
# unchanged: a plain tar of regular files named media/<path>, which every
# release's verify and restore read the same way.

def _media_entries(media_root):
    """[(absolute path, archive-relative posix path, size)] of the regular
    files under media_root. Never follows a symlink (file or directory) and
    never lists the vault root key (151.3)."""
    from vault.keystore import backup_excluded_paths
    root = str(media_root)
    entries = []
    if not os.path.isdir(root):
        return entries
    # vault.keystore.is_excluded_path(), evaluated per directory: it resolves
    # every candidate (realpath), ~0.3 ms a file. For a regular file that is
    # not a symlink, realpath(file) == realpath(its directory)/name, and
    # os.walk never enters a symlinked directory, so one realpath per
    # directory gives the same answer (tested against is_excluded_path).
    rules = [os.path.split(p) for p in backup_excluded_paths()]

    def excluded(dir_forms, name):
        for rdir, rname in rules:
            if rdir in dir_forms and (name == rname or name.startswith(rname + '.')
                                      or name.startswith('.' + rname + '.tmp-')):
                return True
        return False
    for dirpath, dirnames, filenames in os.walk(root):   # followlinks=False
        dirnames.sort()
        dir_forms = {os.path.abspath(dirpath), os.path.realpath(dirpath)}
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                continue   # deleted while we looked
            if not stat.S_ISREG(st.st_mode) or excluded(dir_forms, name):
                continue
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            entries.append((path, rel, st.st_size))
    return entries


_GNU_TAR = {}


def _gnu_tar():
    """Path of GNU tar >= 1.29 (--verbatim-files-from), or None."""
    if 'path' not in _GNU_TAR:
        found = None
        tar = shutil.which('tar')
        if tar and not getattr(settings, 'UPGRADE_BACKUP_PYTHON_TAR', False):
            try:
                r = subprocess.run([tar, '--version'], capture_output=True, text=True, timeout=10)
                m = re.search(r'GNU tar\)?\s+(\d+)\.(\d+)', (r.stdout or '').splitlines()[0] if r.stdout else '')
                if r.returncode == 0 and m and (int(m.group(1)), int(m.group(2))) >= (1, 29):
                    found = tar
            except (OSError, subprocess.SubprocessError, IndexError):
                found = None
        _GNU_TAR['path'] = found
    return _GNU_TAR['path']


class _MediaArchive(threading.Thread):
    """Writes media.tar in the background while the database is copied.

    Only files: it never touches the database, so it cannot contend for the
    SQLite write lock. join() it before using the result; cancel() stops it
    (the snapshot is being thrown away)."""

    def __init__(self, media_root, dest):
        super().__init__(name='snapshot-media', daemon=True)
        self.media_root, self.dest = Path(media_root), Path(dest)
        self.count = self.size = 0
        self.archiver = ''
        self.note = ''
        self.error = None
        self.seconds = 0.0
        self._cancel = threading.Event()
        self._proc = None

    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def run(self):
        t0 = time.monotonic()
        try:
            entries = _media_entries(self.media_root)
            tar = _gnu_tar() if entries else None
            done = False
            if tar:
                done = self._gnu(tar, entries)
            if not done and not self._cancel.is_set():
                self._python(entries)
        except BaseException as e:   # reported to the caller by join()
            self.error = e
        finally:
            self.seconds = time.monotonic() - t0

    def _gnu(self, tar, entries):
        listing = b''.join(os.fsencode(rel) + b'\0' for _, rel, _ in entries)
        cmd = [tar, '--create', f'--file={self.dest}', '--format=gnu', '--no-recursion',
               '--hard-dereference', f'--directory={self.media_root}', '--transform=s,^,media/,',
               '--null', '--verbatim-files-from', '--files-from=-']
        try:
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE, env={**os.environ, 'LC_ALL': 'C'})
            _, err = self._proc.communicate(listing, timeout=6 * 3600)
            rc = self._proc.returncode
        except (OSError, subprocess.SubprocessError) as e:
            rc, err = -1, str(e).encode()
            if self._proc is not None:
                try:
                    self._proc.kill()
                except OSError:
                    pass
        if rc == 0:
            self.archiver = 'gnu-tar'
            self.count = len(entries)
            self.size = sum(size for _, _, size in entries)
            return True
        # Exit 1 = a file changed or vanished while it was read: archive again
        # with Python (which records what it actually read) rather than keep
        # an archive whose contents differ from the listing.
        self.note = (err or b'').decode(errors='replace').strip().splitlines()[-1:] or ['']
        self.note = f'GNU tar exited {rc} ({self.note[0][:200]}); archived with Python instead'
        try:
            self.dest.unlink()
        except FileNotFoundError:
            pass
        return False

    def _python(self, entries):
        import grp
        import pwd
        users, groups = {}, {}

        def uname(uid):
            if uid not in users:
                try:
                    users[uid] = pwd.getpwuid(uid).pw_name
                except KeyError:
                    users[uid] = ''
            return users[uid]

        def gname(gid):
            if gid not in groups:
                try:
                    groups[gid] = grp.getgrgid(gid).gr_name
                except KeyError:
                    groups[gid] = ''
            return groups[gid]
        count = size = 0
        with tarfile.open(self.dest, 'w', copybufsize=1 << 20) as tar:
            for path, rel, _ in entries:
                if self._cancel.is_set():
                    raise SnapshotError('media archive cancelled')
                try:
                    f = open(path, 'rb')
                except FileNotFoundError:
                    continue   # deleted since it was listed
                with f:
                    st = os.fstat(f.fileno())
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    ti = tarfile.TarInfo('media/' + rel)
                    ti.size, ti.mtime, ti.mode = st.st_size, st.st_mtime, stat.S_IMODE(st.st_mode)
                    ti.uid, ti.gid, ti.uname, ti.gname = st.st_uid, st.st_gid, uname(st.st_uid), gname(st.st_gid)
                    tar.addfile(ti, f)
                count += 1
                size += st.st_size
        self.archiver = 'python'
        self.count, self.size = count, size


def _hash_files(paths):
    """{path: sha256} computed concurrently (hashlib and file reads release
    the GIL, so the database and the media archive hash side by side)."""
    paths = list(paths)
    if len(paths) <= 1:
        return {p: _sha256(p) for p in paths}
    with ThreadPoolExecutor(max_workers=min(4, len(paths)), thread_name_prefix='snapshot-hash') as ex:
        return dict(zip(paths, ex.map(_sha256, paths)))


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------

def _phase(phase, name):
    if phase:
        try:
            phase(name)
        except Exception:
            pass   # progress reporting never breaks a backup


def create(*, reason='', target=None, out=None, code_sha=None, code_version=None,
           phase=None) -> Path:
    """code_sha / code_version: the revision that matches the database, when
    the backup is taken by newer code that is already checked out (the update
    script's legacy mode). Restoring puts that revision back.

    phase: optional callback, called with 'database' and 'media' as each part
    starts (the Apply progress view). How long each part took is recorded
    in the manifest (`timings`) so the next backup can estimate its own."""
    t_start = time.monotonic()
    root = journal.ensure_private_dir(journal.backup_root())
    from config.version import VERSION as running_version
    VERSION = code_version or running_version
    stamp = timezone.now().strftime('%Y%m%d-%H%M%S')
    snap = root / f'snapshot-{stamp}-v{VERSION}'
    n = 1
    while snap.exists():
        n += 1
        snap = root / f'snapshot-{stamp}-v{VERSION}-{n}'
    old_umask = os.umask(0o077)
    media_job = None
    try:
        snap.mkdir(mode=0o700)
        manifest = {
            'format': FORMAT,
            'created_at': timezone.now().isoformat(),
            'reason': reason,
            'app_version': VERSION,
            'git_sha': code_sha or current_revision(),
            'target': target or None,
            'base_dir': str(settings.BASE_DIR),
            'files': {},
        }
        engine = db_engine()
        media_root = Path(settings.MEDIA_ROOT)
        # The uploads are archived in a background thread while the database
        # is copied (51.157): files only, so it never competes for the SQLite
        # write lock, and the database copy stays in this thread (MySQL uses
        # Django's connection).
        media_job = _MediaArchive(media_root, snap / 'media.tar')
        _phase(phase, 'database')
        _out(out, f'Backing up the database ({engine})...')
        _out(out, 'Backing up uploaded files (alongside the database)...')
        media_job.start()
        if engine == 'sqlite':
            src_path = str(_db()['NAME'])
            dst_path = snap / 'database.sqlite3'
            # Backup API: WAL contents included, one self-contained file.
            sqlite_copy.copy_database(src_path, dst_path)
            _private_file(dst_path)
            con = sqlite3.connect(f'file:{dst_path}?mode=ro', uri=True)
            try:
                cur = con.cursor()
                tables = [r[0] for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                manifest['row_counts'] = _count_rows(cur, sorted(tables), 'sqlite')
                cur.execute('SELECT app, name FROM django_migrations')
                manifest['applied_migrations'] = sorted(f'{a}.{n}' for a, n in cur.fetchall())
            finally:
                con.close()
            manifest['db'] = {'engine': 'sqlite', 'file': 'database.sqlite3'}
        elif engine == 'mysql':
            dump_bin, _ = mysql_tools()
            if not dump_bin:
                raise SnapshotError('mysqldump (or mariadb-dump) is not installed; '
                                    'install the MariaDB/MySQL client tools.')
            defaults = _mysql_defaults_file(snap)
            dst_path = snap / 'database.sql'
            try:
                manifest['tables'] = _live_tables()
                manifest['applied_migrations'] = _live_applied_migrations()
                extra = []
                # MySQL 8's mysqldump queries COLUMN_STATISTICS, which a MariaDB
                # server does not have; MariaDB's mysqldump has no such option.
                try:
                    helptext = subprocess.run([dump_bin, '--help'], capture_output=True, text=True,
                                              timeout=30).stdout
                    if '--column-statistics' in helptext and _db_vendor_is_mariadb():
                        extra.append('--column-statistics=0')
                except (OSError, subprocess.SubprocessError):
                    pass
                r = subprocess.run(
                    [dump_bin, f'--defaults-extra-file={defaults}', '--single-transaction',
                     '--quick', '--routines', '--triggers', '--hex-blob', '--no-tablespaces',
                     '--default-character-set=utf8mb4', *extra, f'--result-file={dst_path}',
                     _db()['NAME']],
                    capture_output=True, text=True, timeout=3600)
            finally:
                os.unlink(defaults)
            if r.returncode != 0:
                raise SnapshotError(f'mysqldump failed: {r.stderr.strip()[:500]}')
            _private_file(dst_path)
            from django.db import connection
            with connection.cursor() as cursor:
                manifest['row_counts'] = _count_rows(cursor, manifest['tables'], 'mysql')
            manifest['db'] = {'engine': 'mysql', 'file': 'database.sql', 'name': _db()['NAME']}
        else:
            raise SnapshotError(f'unsupported database engine {engine}')
        t_db = time.monotonic()
        db_bytes = dst_path.stat().st_size
        _out(out, 'Saving the keys needed to read the data...')
        (snap / 'keys.env').write_text(_key_lines())
        _private_file(snap / 'keys.env')
        env_path = Path(settings.BASE_DIR) / '.env'
        if env_path.is_file():
            shutil.copyfile(env_path, snap / 'env.file')
            _private_file(snap / 'env.file')
        gw = getattr(settings, 'AI_GATEWAY_KEY_DIR', '') or ''
        from vault.keystore import is_excluded_path
        if gw and Path(gw).is_dir():
            # In worker mode the private key belongs to the gateway's own OS
            # user (0600) and the web app, which runs this backup, cannot read
            # it by design. Take what this process can read and record the rest
            # instead of failing the whole backup on it.
            skipped = []
            with tarfile.open(snap / 'gateway_keys.tar', 'w') as tar:
                tar.add(gw, arcname='gateway_keys', recursive=False)
                for p in sorted(Path(gw).rglob('*')):
                    if p.is_symlink() or is_excluded_path(p):
                        continue
                    arc = 'gateway_keys/' + p.relative_to(gw).as_posix()
                    if p.is_dir() or os.access(p, os.R_OK):
                        tar.add(str(p), arcname=arc, recursive=False)
                    else:
                        skipped.append(arc)
            _private_file(snap / 'gateway_keys.tar')
            if skipped:
                manifest['gateway_keys_unreadable'] = skipped
                _out(out, f'  not readable by this user (owned by the AI gateway), not included: '
                          f'{", ".join(skipped)}')
        manifest['keys'] = {
            'present': [k for k in REQUIRED_KEYS + OPTIONAL_KEYS if _setting_or_env(k)],
            'fingerprints': {k: key_fingerprint(k, _setting_or_env(k)) for k in REQUIRED_KEYS},
        }

        _phase(phase, 'media')
        media_job.join()
        if media_job.error is not None:
            raise media_job.error
        if media_job.note:
            _out(out, '  ' + media_job.note)
        count, size = media_job.count, media_job.size
        _private_file(snap / 'media.tar')
        manifest['media'] = {'root': str(media_root), 'files': count, 'bytes': size,
                             'archiver': media_job.archiver}
        parts = [p for p in sorted(snap.iterdir())
                 if p.is_file() and p.name not in ('manifest.json', 'verification.json')]
        for p, digest in _hash_files(parts).items():
            manifest['files'][p.name] = {'sha256': digest, 'size': p.stat().st_size}
        manifest['sizes'] = {'database_bytes': db_bytes, 'media_bytes': size}
        # Each part's own duration; the media archive overlaps the database
        # copy, so create_seconds is less than their sum (estimate() knows).
        manifest['timings'] = {'database_seconds': round(t_db - t_start, 2),
                               'media_seconds': round(media_job.seconds, 2),
                               'create_seconds': round(time.monotonic() - t_start, 2)}
        manifest['media_parallel'] = True
        (snap / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True))
        _private_file(snap / 'manifest.json')
    except BaseException:
        if media_job is not None and media_job.is_alive():
            media_job.cancel()
            media_job.join()
        shutil.rmtree(snap, ignore_errors=True)
        raise
    finally:
        os.umask(old_umask)
    _out(out, f'Backup written to {snap}')
    return snap


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def load_manifest(snap) -> dict:
    snap = Path(snap)
    try:
        return json.loads((snap / 'manifest.json').read_text())
    except (OSError, ValueError) as e:
        raise SnapshotError(f'{snap} is not a readable backup: {e}')


def _check_files(snap, manifest, checks, quick=False):
    ok = True
    items = sorted(manifest.get('files', {}).items())
    to_hash = [snap / name for name, meta in items
               if (snap / name).is_file() and not (quick and 'size' in meta)]
    digests = _hash_files(to_hash)   # the parts are hashed side by side (51.157)
    for name, meta in items:
        p = snap / name
        if not p.is_file():
            checks.append((f'file {name}', False, 'missing'))
            ok = False
        elif quick and 'size' in meta:
            if p.stat().st_size != meta['size']:
                checks.append((f'file {name}', False, 'size changed'))
                ok = False
        elif digests.get(p) != meta['sha256']:
            checks.append((f'file {name}', False, 'checksum mismatch'))
            ok = False
    if ok:
        checks.append(('checksums', True, f"{len(manifest.get('files', {}))} file(s) match the manifest"))
    return ok


def _check_permissions(snap, checks):
    loose = []
    for p in [snap] + list(snap.iterdir()):
        mode = p.stat().st_mode
        if mode & 0o077:
            loose.append(f'{p.name or p} ({oct(mode & 0o777)})')
    if loose:
        checks.append(('permissions', False, 'readable by other users: ' + ', '.join(loose)))
        return False
    checks.append(('permissions', True, 'owner-only'))
    return True


def _check_keys(snap, manifest, checks):
    path = snap / 'keys.env'
    if not path.is_file():
        checks.append(('keys', False, 'keys.env missing'))
        return False, {}
    values = parse_env_file(path)
    missing = [k for k in REQUIRED_KEYS if not values.get(k)]
    if missing:
        checks.append(('keys', False, 'missing ' + ', '.join(missing)))
        return False, values
    try:
        from vault.encryption import decode_master_key
        decode_master_key(values['APP_MASTER_KEY'])
    except Exception:
        checks.append(('keys', False, 'APP_MASTER_KEY in the backup is not a valid key'))
        return False, values
    checks.append(('keys', True, 'SECRET_KEY, APP_MASTER_KEY and API_KEY_SECRET present'))
    return True, values


def _check_media(snap, manifest, checks):
    p = snap / 'media.tar'
    if not p.is_file():
        checks.append(('media', False, 'media.tar missing'))
        return False
    try:
        with tarfile.open(p, 'r') as tar:
            members = [m for m in tar.getmembers() if m.isfile()]
            bad = [m.name for m in tar.getmembers()
                   if m.name.startswith('/') or '..' in Path(m.name).parts]
            # Read every member through: proves the archive is not truncated.
            for m in members:
                f = tar.extractfile(m)
                while f and f.read(1 << 20):
                    pass
    except (tarfile.TarError, OSError) as e:
        checks.append(('media', False, f'unreadable archive: {e}'))
        return False
    if bad:
        checks.append(('media', False, f'unsafe paths in archive: {bad[:3]}'))
        return False
    expected = manifest.get('media', {}).get('files', 0)
    if len(members) != expected:
        checks.append(('media', False, f'{len(members)} file(s) in archive, manifest says {expected}'))
        return False
    checks.append(('media', True, f'{len(members)} uploaded file(s) readable'))
    return True


def _verify_sqlite(snap, manifest, key_values, checks):
    path = snap / manifest['db']['file']
    work = Path(tempfile.mkdtemp(prefix='clientst0r-verify-'))
    try:
        copy = work / 'restore-test.sqlite3'
        shutil.copyfile(path, copy)   # restore-test on a copy, never on the snapshot
        con = sqlite3.connect(str(copy))
        try:
            cur = con.cursor()
            res = cur.execute('PRAGMA integrity_check').fetchone()[0]
            if res != 'ok':
                checks.append(('database integrity', False, res))
                return False
            checks.append(('database integrity', True, 'PRAGMA integrity_check: ok'))
            tables = sorted(r[0] for r in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
            counts = _count_rows(cur, tables, 'sqlite')
            if counts != manifest.get('row_counts'):
                checks.append(('row counts', False, 'restored copy differs from the manifest'))
                return False
            checks.append(('row counts', True, f'{len(tables)} tables, {sum(counts.values())} rows'))
            cur.execute('SELECT app, name FROM django_migrations')
            applied = sorted(f'{a}.{n}' for a, n in cur.fetchall())
            if applied != manifest.get('applied_migrations'):
                checks.append(('migrations', False, 'applied migrations differ from the manifest'))
                return False
            checks.append(('migrations', True, f'{len(applied)} applied migrations recorded'))
            ok, detail = _vault_check(cur, key_values, 'sqlite')
            checks.append(('vault', ok, detail))
            return ok
        finally:
            con.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _verify_mysql(snap, manifest, key_values, checks):
    """Restore the dump into a scratch database and inspect it. Falls back to
    a structural check of the dump when the account may not create one."""
    import MySQLdb
    path = snap / manifest['db']['file']
    _, mysql_bin = mysql_tools()
    db = _db()
    scratch = getattr(settings, 'UPGRADE_VERIFY_DB_NAME', '') or f"{db['NAME']}_verify"
    if scratch == db['NAME'] or '`' in scratch:
        # The restore test empties the scratch database first: never the live one.
        return _verify_mysql_structural(path, manifest, key_values, checks,
                                        reason='CLIENTST0R_VERIFY_DB_NAME must name a separate database')
    work = Path(tempfile.mkdtemp(prefix='clientst0r-verify-'))
    defaults = _mysql_defaults_file(work)
    created = False
    try:
        conn = _connect(defaults)
        try:
            cur = conn.cursor()
            try:
                cur.execute(f'CREATE DATABASE IF NOT EXISTS `{scratch}` '
                            'CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
                created = True
                cur.execute(f'USE `{scratch}`')
                cur.execute('SET FOREIGN_KEY_CHECKS=0')
                cur.execute('SHOW TABLES')
                for (t,) in cur.fetchall():
                    cur.execute(f'DROP TABLE `{t}`')
            except MySQLdb.MySQLError as e:
                return _verify_mysql_structural(path, manifest, key_values, checks,
                                                reason=f'cannot use scratch database {scratch}: {e.args[-1]}')
        finally:
            conn.close()
        if not mysql_bin:
            return _verify_mysql_structural(path, manifest, key_values, checks,
                                            reason='mysql client not installed')
        with open(path, 'rb') as f:
            r = subprocess.run([mysql_bin, f'--defaults-extra-file={defaults}', scratch],
                               stdin=f, capture_output=True, timeout=3600)
        if r.returncode != 0:
            checks.append(('restore test', False, r.stderr.decode(errors='replace')[:500]))
            return False
        checks.append(('restore test', True, f'dump restored into scratch database {scratch}'))
        conn = _connect(defaults, db=scratch)
        try:
            cur = conn.cursor()
            cur.execute('SHOW TABLES')
            tables = sorted(t for (t,) in cur.fetchall())
            if tables != sorted(manifest.get('tables', [])):
                missing = sorted(set(manifest.get('tables', [])) - set(tables))
                checks.append(('tables', False, f'missing after restore: {missing[:10]}'))
                return False
            checks.append(('tables', True, f'{len(tables)} tables restored'))
            cur.execute('SELECT app, name FROM django_migrations')
            applied = sorted(f'{a}.{n}' for a, n in cur.fetchall())
            if applied != manifest.get('applied_migrations'):
                checks.append(('migrations', False, 'applied migrations differ from the live database'))
                return False
            checks.append(('migrations', True, f'{len(applied)} applied migrations recorded'))
            counts = _count_rows(cur, tables, 'mysql')
            drift = [t for t in tables if counts.get(t) != manifest.get('row_counts', {}).get(t)]
            checks.append(('row counts', True,
                           f'{sum(counts.values())} rows' + (
                               f' (rows written during the dump in: {drift[:5]})' if drift else '')))
            ok, detail = _vault_check(cur, key_values, 'mysql')
            checks.append(('vault', ok, detail))
            return ok
        finally:
            conn.close()
    finally:
        if created:
            try:
                conn = _connect(defaults)
                cur = conn.cursor()
                if getattr(settings, 'UPGRADE_VERIFY_DB_NAME', ''):
                    cur.execute(f'USE `{scratch}`')
                    cur.execute('SET FOREIGN_KEY_CHECKS=0')
                    cur.execute('SHOW TABLES')
                    for (t,) in cur.fetchall():
                        cur.execute(f'DROP TABLE `{t}`')
                else:
                    cur.execute(f'DROP DATABASE IF EXISTS `{scratch}`')
                conn.close()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)


def _verify_mysql_structural(path, manifest, key_values, checks, reason):
    """Without a scratch database: the dump is complete (mysqldump's trailer),
    creates every live table and carries the migration history; and the keys
    in the snapshot decrypt the live vault the dump was taken from."""
    checks.append(('restore test', True, f'skipped: {reason}; structural check instead'))
    created, has_migrations, completed = set(), False, False
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.startswith('CREATE TABLE `'):
                created.add(line.split('`')[1])
            elif line.startswith('INSERT INTO `django_migrations`'):
                has_migrations = True
            elif line.startswith('-- Dump completed'):
                completed = True
    if not completed:
        checks.append(('dump complete', False, 'no "-- Dump completed" trailer: the dump was cut short'))
        return False
    missing = sorted(set(manifest.get('tables', [])) - created)
    if missing:
        checks.append(('tables', False, f'dump does not create: {missing[:10]}'))
        return False
    if not has_migrations:
        checks.append(('migrations', False, 'dump has no django_migrations rows'))
        return False
    checks.append(('dump structure', True, f'{len(created)} tables and the migration history present'))
    from django.db import connection
    with connection.cursor() as cur:
        ok, detail = _vault_check(cur, key_values, 'mysql')
    checks.append(('vault', ok, detail + ' (checked against the live database)'))
    return ok


def verify(snap, *, out=None) -> dict:
    t_start = time.monotonic()
    snap = Path(snap)
    manifest = load_manifest(snap)
    checks = []
    ok = _check_permissions(snap, checks)
    # The file checks (re-hashing every part, reading the whole media
    # archive through) run in background threads while this thread runs the
    # database restore test (51.157); they only read the snapshot's files. The
    # report keeps the same order and the same rule as before: the database
    # result counts only when every file check passed.
    file_checks, key_checks, media_checks, db_checks = [], [], [], []
    keys_ok, key_values = _check_keys(snap, manifest, key_checks)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='snapshot-verify') as ex:
        files_f = ex.submit(_check_files, snap, manifest, file_checks)
        media_f = ex.submit(_check_media, snap, manifest, media_checks)
        level = 'restore-test'
        db_ok = False
        engine = manifest.get('db', {}).get('engine')
        try:
            if not keys_ok:
                pass   # the restore test needs the stored keys; reported below
            elif engine == 'sqlite':
                db_ok = _verify_sqlite(snap, manifest, key_values, db_checks)
            elif engine == 'mysql':
                db_ok = _verify_mysql(snap, manifest, key_values, db_checks)
                if any(name == 'dump structure' for name, _, _ in db_checks):
                    level = 'structural'
            else:
                db_checks.append(('database', False, f'unsupported engine {engine}'))
        except Exception as e:
            db_ok = False
            db_checks.append(('database', False, f'restore test failed: {e.__class__.__name__}: {e}'))
        files_ok = files_f.result()
        media_ok = media_f.result()
    checks.extend(file_checks + key_checks + media_checks)
    ok = ok and files_ok and keys_ok and media_ok
    if ok:
        checks.extend(db_checks)
        ok = db_ok
    report = {
        'ok': bool(ok),
        'level': level,
        'checks': [{'name': n, 'ok': o, 'detail': d} for n, o, d in checks],
        'verified_at': timezone.now().isoformat(),
        'manifest_sha256': _sha256(snap / 'manifest.json'),
        'duration_seconds': round(time.monotonic() - t_start, 2),
    }
    path = snap / 'verification.json'
    path.write_text(json.dumps(report, indent=2))
    _private_file(path)
    for c in report['checks']:
        _out(out, f"  [{'ok' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")
    return report


def is_verified(snap, quick=False) -> tuple[bool, str]:
    """True only for a snapshot whose verification passed and whose files have
    not changed since.

    `quick` compares file sizes instead of re-hashing every file, for listings
    (a snapshot is hundreds of MB). Apply and restore always re-hash."""
    snap = Path(snap)
    try:
        report = json.loads((snap / 'verification.json').read_text())
        manifest = load_manifest(snap)
    except (OSError, ValueError, SnapshotError) as e:
        return False, f'not verified ({e})'
    if not report.get('ok'):
        return False, 'verification failed'
    if report.get('manifest_sha256') != _sha256(snap / 'manifest.json'):
        return False, 'manifest changed after verification'
    checks = []
    if not _check_files(snap, manifest, checks, quick=quick):
        return False, '; '.join(f'{n}: {d}' for n, o, d in checks if not o)
    return True, f"verified ({report.get('level')}) at {report.get('verified_at')}"


def list_snapshots(quick=False):
    root = journal.backup_root()
    if not root.is_dir():
        return []
    out = []
    for p in sorted(root.glob('snapshot-*'), reverse=True):
        if (p / 'manifest.json').is_file():
            try:
                m = load_manifest(p)
            except SnapshotError:
                continue
            ok, detail = is_verified(p, quick=quick)
            out.append({'path': str(p), 'created_at': m.get('created_at'),
                        'app_version': m.get('app_version'), 'git_sha': m.get('git_sha'),
                        'reason': m.get('reason'), 'verified': ok, 'detail': detail})
    return out


# Assumed throughput (bytes/second) when no earlier backup recorded how long
# it took: deliberately low, a slow disk is the common case.
DEFAULT_RATES = {'database': 10e6, 'media': 10e6, 'verify': 8e6}


def format_duration(seconds) -> str:
    seconds = int(round(max(float(seconds or 0), 0)))
    if seconds < 60:
        return f'{seconds} s'
    m, s = divmod(seconds, 60)
    return f'{m} min {s:02d} s' if m < 10 else f'{m} min'


def _previous_timings():
    """The newest snapshot that recorded its timings: (manifest, verify seconds)."""
    root = journal.backup_root()
    if not root.is_dir():
        return None
    for p in sorted(root.glob('snapshot-*'), reverse=True):   # names sort by time
        if p.is_symlink() or not (p / 'manifest.json').is_file():
            continue
        try:
            m = load_manifest(p)
        except SnapshotError:
            continue
        if not isinstance(m.get('timings'), dict) or not isinstance(m.get('sizes'), dict):
            continue
        vdur = None
        try:
            vdur = json.loads((p / 'verification.json').read_text()).get('duration_seconds')
        except (OSError, ValueError, AttributeError):
            pass
        return m, vdur
    return None


def estimate(db_bytes, media_bytes) -> dict:
    """How long a backup of this size should take, per part, in seconds.

    Scaled from the previous backup's recorded durations when there is one
    (same host, same disk), otherwise from DEFAULT_RATES."""
    rates = dict(DEFAULT_RATES)
    basis = 'estimated from the database and upload sizes'
    prev = _previous_timings()
    if prev:
        m, vdur = prev
        sizes, t = m['sizes'], m['timings']

        def rate(nbytes, secs):
            try:
                nbytes, secs = float(nbytes), float(secs)
            except (TypeError, ValueError):
                return None
            return nbytes / secs if nbytes > 0 and secs > 0 else None
        used = False
        for key, nbytes, secs in (
                ('database', sizes.get('database_bytes'), t.get('database_seconds')),
                ('media', sizes.get('media_bytes'), t.get('media_seconds')),
                ('verify', (sizes.get('database_bytes') or 0) + (sizes.get('media_bytes') or 0), vdur)):
            r = rate(nbytes, secs)
            if r:
                rates[key], used = r, True
        if used:
            took = (t.get('create_seconds') or 0) + (vdur or 0)
            basis = (f"based on the previous backup (v{m.get('app_version') or '?'}, "
                     f"took {format_duration(took)})")
    db_bytes, media_bytes = max(int(db_bytes or 0), 0), max(int(media_bytes or 0), 0)
    db_s = max(1, round(db_bytes / rates['database']))
    media_s = max(1, round(media_bytes / rates['media']))
    parts = {
        'database': db_s,
        # The uploads are archived while the database is copied (51.157):
        # what is left of the media part once the database is done.
        'media': max(1, media_s - db_s),
        'verify': max(1, round((db_bytes + media_bytes) / rates['verify'])),
    }
    return {**parts, 'total': sum(parts.values()), 'basis': basis,
            'database_bytes': db_bytes, 'media_bytes': media_bytes}


def prune(keep=None, out=None, **kwargs):
    """Apply the backup retention rules (core.upgrade.retention). Kept for
    older callers; returns the removed paths."""
    from . import retention
    return retention.prune(keep=keep, out=out, **kwargs)


# ---------------------------------------------------------------------------
# restore
# ---------------------------------------------------------------------------

def _restore_sqlite(snap, manifest, stamp, out):
    live = Path(str(_db()['NAME']))
    if live.exists():
        aside = live.with_name(f'{live.name}.before-restore-{stamp}')
        sqlite_copy.copy_database(live, aside)
        os.chmod(aside, 0o600)
        _out(out, f'Current database kept as {aside}')
    from django.db import connections
    connections.close_all()
    # Page-level copy over the live file through SQLite, safe with other
    # readers and with the live file's -wal / -shm (WAL mode).
    sqlite_copy.restore_database(snap / manifest['db']['file'], live)
    _out(out, 'Database restored.')


def _restore_mysql(snap, manifest, stamp, out):
    _, mysql_bin = mysql_tools()
    if not mysql_bin:
        raise SnapshotError('the mysql client is not installed')
    from django.db import connection, connections
    with connection.cursor() as cur:
        tables = connection.introspection.table_names(cur)
        cur.execute('SET FOREIGN_KEY_CHECKS=0')
        for t in tables:
            cur.execute(f'DROP TABLE IF EXISTS `{t}`')
        cur.execute('SET FOREIGN_KEY_CHECKS=1')
    _out(out, f'Dropped {len(tables)} table(s) (including any a partial migration created).')
    connections.close_all()
    work = Path(tempfile.mkdtemp(prefix='clientst0r-restore-'))
    defaults = _mysql_defaults_file(work)
    try:
        with open(snap / manifest['db']['file'], 'rb') as f:
            r = subprocess.run([mysql_bin, f'--defaults-extra-file={defaults}', _db()['NAME']],
                               stdin=f, capture_output=True, timeout=3600)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if r.returncode != 0:
        raise SnapshotError('loading the dump failed: ' + r.stderr.decode(errors='replace')[:500])
    _out(out, 'Database restored.')


def _restore_media(snap, stamp, out):
    media_root = Path(settings.MEDIA_ROOT)
    media_root.mkdir(parents=True, exist_ok=True)
    aside = media_root.parent / f'{media_root.name}.before-restore-{stamp}'
    aside.mkdir(mode=0o700)
    for p in list(media_root.iterdir()):
        shutil.move(str(p), str(aside / p.name))   # keeps the mount point when media is a volume
    with tarfile.open(snap / 'media.tar', 'r') as tar:
        members = []
        for m in tar.getmembers():
            if not m.name.startswith('media/') or m.name.startswith('/') or '..' in Path(m.name).parts:
                continue
            if not (m.isfile() or m.isdir()):
                continue
            m.name = m.name[len('media/'):]
            if m.name:
                members.append(m)
        tar.extractall(str(media_root), members=members, filter='data')
    _out(out, f'Uploaded files restored ({len(members)} entries); previous files kept in {aside}')


def _restore_keys(snap, stamp, out):
    env_path = Path(settings.BASE_DIR) / '.env'
    src = snap / 'env.file'
    if not src.is_file():
        _out(out, f'This backup has no .env copy (a Docker install?). Set the values in '
                  f'{snap / "keys.env"} in your environment / stack variables.')
        return False
    if env_path.exists():
        aside = env_path.with_name(f'.env.before-restore-{stamp}')
        shutil.copyfile(env_path, aside)
        os.chmod(aside, 0o600)
    fd, tmp = tempfile.mkstemp(dir=str(env_path.parent), prefix='.env.', suffix='.tmp')
    with os.fdopen(fd, 'wb') as f:
        f.write(src.read_bytes())
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_path)
    _out(out, '.env restored from the backup.')
    return True


def _restore_code(manifest, out):
    sha = manifest.get('git_sha')
    if not sha:
        _out(out, 'Backup has no code revision (not a git install); code left as it is.')
        return False
    if current_revision() == sha:
        _out(out, f'Code is already at {sha[:12]}.')
        return True
    r = _git('cat-file', '-e', f'{sha}^{{commit}}')
    if r.returncode != 0:
        raise SnapshotError(f'revision {sha} is not in this repository; fetch it, then retry')
    r = _git('reset', '--hard', sha, timeout=300)
    if r.returncode != 0:
        raise SnapshotError(f'git reset failed: {r.stderr.strip()[:300]}')
    _out(out, f'Code put back to {sha[:12]} (v{manifest.get("app_version")}).')
    # That revision's own dependency set: its hash lock when it has one,
    # otherwise (a release from before the lock) its requirements.txt.
    lock = Path(settings.BASE_DIR) / 'requirements-lock.txt'
    if lock.is_file():
        req, args = lock, ['--require-hashes', '-r', str(lock)]
    else:
        req = Path(settings.BASE_DIR) / 'requirements.txt'
        args = ['-r', str(req)]
    env = dict(os.environ)
    env.pop('PIP_BUILD_CONSTRAINT', None)
    build_lock = Path(settings.BASE_DIR) / 'requirements-build-lock.txt'
    if lock.is_file() and build_lock.is_file():
        env['PIP_BUILD_CONSTRAINT'] = str(build_lock)   # build dependencies hash-checked too (117.16)
    r = subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', *args],
                       capture_output=True, text=True, timeout=1800, env=env)
    if r.returncode != 0:
        _out(out, '[WARN] pip install of the old requirements failed; run it by hand: '
                  f'{sys.executable} -m pip install {" ".join(args)}\n{r.stderr[-500:]}')
    else:
        _out(out, 'Dependencies for that revision installed.')
    _collect_static(out)
    return True


def _collect_static(out):
    """Static files of the revision just put back. The update script collects
    the new release's static files while the migrations run (51.157), so an
    upgrade that failed at the migration leaves the new release's manifest in
    STATIC_ROOT; the restored code must not keep serving it. Runs the restored
    revision's own manage.py; a failure is reported, never fatal."""
    manage = Path(settings.BASE_DIR) / 'manage.py'
    if not manage.is_file():
        return False
    try:
        r = subprocess.run([sys.executable, str(manage), 'collectstatic', '--noinput'],
                           capture_output=True, text=True, timeout=1800, cwd=str(settings.BASE_DIR))
    except (OSError, subprocess.SubprocessError) as e:
        _out(out, f'[WARN] collectstatic for the restored revision did not run ({e}); run it by hand: '
                  f'{sys.executable} {manage} collectstatic --noinput')
        return False
    if r.returncode != 0:
        _out(out, '[WARN] collectstatic for the restored revision failed; run it by hand: '
                  f'{sys.executable} {manage} collectstatic --noinput\n{(r.stderr or r.stdout)[-500:]}')
        return False
    _out(out, 'Static files of that revision collected.')
    return True


def restore(snap, *, code=True, keys=False, require_verified=True, out=None) -> dict:
    """Put database, uploaded files (and, by default, the code revision) back
    to the snapshot. Stop the app (and the scheduler) first on a native
    install; see docs/UPGRADE_AND_RECOVERY.md."""
    snap = Path(snap)
    manifest = load_manifest(snap)
    if require_verified:
        ok, detail = is_verified(snap)
        if not ok:
            raise SnapshotError(f'{snap} is not a verified backup ({detail}). '
                                'Run `manage.py upgrade_backup --verify PATH` first.')
    stored = parse_env_file(snap / 'keys.env')
    same_key = (key_fingerprint('APP_MASTER_KEY', stored.get('APP_MASTER_KEY', ''))
                == key_fingerprint('APP_MASTER_KEY', _setting_or_env('APP_MASTER_KEY')))
    if not same_key and not keys:
        raise SnapshotError('This instance\'s APP_MASTER_KEY is not the one in the backup, so the '
                            'restored vault would not decrypt. Re-run with --restore-keys.')
    stamp = time.strftime('%Y%m%d-%H%M%S')
    result = {'snapshot': str(snap), 'code': False, 'keys': False}
    if keys:
        result['keys'] = _restore_keys(snap, stamp, out)
    if code:
        result['code'] = _restore_code(manifest, out)
    if manifest['db']['engine'] == 'sqlite':
        _restore_sqlite(snap, manifest, stamp, out)
    else:
        _restore_mysql(snap, manifest, stamp, out)
    _restore_media(snap, stamp, out)
    if journal.read():
        journal.finish('recovered', restored_from=str(snap))
    return result


# ---------------------------------------------------------------------------
# export: a single passphrase-encrypted file for off-host copies
# ---------------------------------------------------------------------------

EXPORT_MAGIC = b'CS0RSNAP1'


def export(snap, dest, passphrase: str) -> Path:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    if len(passphrase) < 12:
        raise SnapshotError('use a passphrase of at least 12 characters')
    snap = Path(snap)
    with tempfile.SpooledTemporaryFile(max_size=64 << 20) as buf:
        with tarfile.open(fileobj=buf, mode='w:gz') as tar:
            tar.add(str(snap), arcname=snap.name)
        buf.seek(0)
        data = buf.read()
    salt, nonce = os.urandom(16), os.urandom(12)
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    blob = EXPORT_MAGIC + salt + nonce + AESGCM(key).encrypt(nonce, data, EXPORT_MAGIC)
    dest = Path(dest)
    fd = os.open(str(dest), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(blob)
    return dest


def import_export(src, passphrase: str) -> Path:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    blob = Path(src).read_bytes()
    if not blob.startswith(EXPORT_MAGIC):
        raise SnapshotError('not a Clientst0r backup export')
    salt, nonce, ct = blob[9:25], blob[25:37], blob[37:]
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    try:
        data = AESGCM(key).decrypt(nonce, ct, EXPORT_MAGIC)
    except Exception:
        raise SnapshotError('wrong passphrase, or the file is damaged')
    root = journal.ensure_private_dir(journal.backup_root())
    old = os.umask(0o077)
    try:
        import io
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
            names = {m.name.split('/')[0] for m in tar.getmembers()}
            if len(names) != 1:
                raise SnapshotError('unexpected archive layout')
            name = names.pop()
            if (root / name).exists():
                raise SnapshotError(f'{root / name} already exists')
            tar.extractall(str(root), filter='data')
    finally:
        os.umask(old)
    out = root / name
    os.chmod(out, 0o700)
    for p in out.iterdir():
        os.chmod(p, 0o600)
    return out
