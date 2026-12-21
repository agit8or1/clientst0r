"""Safety guard and file helpers of the timed restore drill (roadmap 59.13, scripts/bench/restore_drill.py).

Pure: no Django import, so the guard runs before anything touches a database or a file, and the unit tests
(scripts/bench/test_restore_drill.py) run anywhere.

Every location the drill writes to is inside one drill directory that must
* be under /var/tmp or this process's temporary directory (TMPDIR),
* not be, contain or sit inside the production install (/home/administrator) or any directory holding a
  db.sqlite3, .env or keys.env, and
* carry the marker file ``.restore-drill.json`` (kind ``clientst0r-restore-drill``), written only when the drill
  creates the directory with ``--disposable`` and the directory was empty or new.
A MariaDB/MySQL drill database must be named bench_*/scratch_*/scale_* on 127.0.0.1/localhost
(bench_profiles.check_scratch_server's rule).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import tempfile

PROD_ROOT = pathlib.Path('/home/administrator')
ALLOWED_ROOTS = (pathlib.Path('/var/tmp'), pathlib.Path(tempfile.gettempdir()))
MARKER_NAME = '.restore-drill.json'
MARKER_KIND = 'clientst0r-restore-drill'
CONFIRM_FLAG = '--disposable'
INSTALLS = ('source', 'target')
SQLITE_NAME = 'clientst0r.sqlite3'
SCRATCH_DB_NAME = r'^(bench|scratch|scale)_[a-z0-9_]{1,40}$'
SCRATCH_DB_HOSTS = ('127.0.0.1', 'localhost')
# Files whose presence marks a real install; the drill refuses a directory that holds one at its top.
INSTALL_FILES = ('db.sqlite3', '.env', 'keys.env', 'manage.py')


class Refused(SystemExit):
    """A guard refusal; a SystemExit so the command line exits non-zero."""


def _under_allowed_root(p, allowed_roots):
    return any(r.resolve() in p.parents for r in allowed_roots)


def _touches_production(p, prod_root):
    prod = prod_root.resolve()
    return p == prod or prod in p.parents or p in prod.parents


def _refuse_location(p, allowed_roots, prod_root):
    if _touches_production(p, prod_root):
        raise Refused(f'Refusing: {p} is, contains or is inside the production install {prod_root}.')
    if not _under_allowed_root(p, allowed_roots):
        roots = ', '.join(str(r) for r in allowed_roots)
        raise Refused(f'Refusing: {p} is not under an allowed location ({roots}).')
    if p.exists() and not p.is_dir():
        raise Refused(f'Refusing: {p} exists and is not a directory.')
    found = [n for n in INSTALL_FILES if (p / n).exists()]
    if found:
        raise Refused(f'Refusing: {p} holds {", ".join(found)}; it looks like a real install.')


def _create_marked(p, marker):
    if p.exists() and any(p.iterdir()):
        raise Refused(f'Refusing: {p} is not empty and has no drill marker.')
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(p, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- owner-only
    marker.write_text(json.dumps({'kind': MARKER_KIND}) + '\n', encoding='utf-8')
    return p


def check_drill_dir(path, *, confirmed, create=False, allowed_roots=ALLOWED_ROOTS, prod_root=PROD_ROOT):
    """Return the resolved drill directory, or raise Refused. With create=True a new or empty directory is
    made and marked; otherwise the marker must already be there."""
    if not confirmed:
        raise Refused(f'Refusing: pass {CONFIRM_FLAG} to confirm the drill directory is disposable.')
    if not path:
        raise Refused('Refusing: no drill directory given.')
    p = pathlib.Path(path).expanduser().resolve()
    _refuse_location(p, allowed_roots, prod_root)
    marker = p / MARKER_NAME
    if marker.is_file():
        _read_marker(marker)
        return p
    if not create:
        raise Refused(f'Refusing: {marker} is missing; only directories the drill created are used.')
    return _create_marked(p, marker)


def _read_marker(marker):
    try:
        doc = json.loads(marker.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise Refused(f'Refusing: {marker} is unreadable ({exc.__class__.__name__}).')
    if not isinstance(doc, dict) or doc.get('kind') != MARKER_KIND:
        raise Refused(f'Refusing: {marker} is not a restore drill marker.')
    return doc


def check_install_dir(path, *, allowed_roots=ALLOWED_ROOTS, prod_root=PROD_ROOT):
    """An install directory (source or target) inside a marked drill directory; used by the drill settings."""
    if not path:
        raise Refused('Refusing: DRILL_INSTALL is not set.')
    p = pathlib.Path(path).expanduser().resolve()
    if p.name not in INSTALLS:
        raise Refused(f'Refusing: {p} is not a drill install directory ({", ".join(INSTALLS)}).')
    check_drill_dir(p.parent, confirmed=True, allowed_roots=allowed_roots, prod_root=prod_root)
    return p


def check_template(path, *, allowed_roots=ALLOWED_ROOTS, prod_root=PROD_ROOT):
    """A seeding template (read only): an existing file under an allowed root, not in the production install and
    not named db.sqlite3."""
    p = pathlib.Path(path).expanduser().resolve()
    if _touches_production(p, prod_root) or p.name == 'db.sqlite3':
        raise Refused(f'Refusing: {p} is not a benchmark template.')
    if not _under_allowed_root(p, allowed_roots) or not p.is_file():
        raise Refused(f'Refusing: {p} is not an existing file under an allowed location.')
    return p


def check_scratch_mysql(name, host):
    if not re.match(SCRATCH_DB_NAME, name or ''):
        raise Refused(f'Refusing: database name {name!r} is not a scratch name (bench_*, scratch_*, scale_*).')
    if host not in SCRATCH_DB_HOSTS:
        raise Refused(f'Refusing: database host {host!r} is not one of {SCRATCH_DB_HOSTS}.')
    return name


def read_env_file(path):
    """KEY=VALUE lines (``#`` comments, blank lines ignored), as a dict. No shell expansion."""
    out = {}
    for line in pathlib.Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        out[k.strip()] = v.strip()
    return out


def write_private(path, text):
    """Write text to a new or truncated file created with mode 0600."""
    path = pathlib.Path(path)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        fh.write(text)
    return path


def write_env_file(path, values):
    return write_private(path, ''.join(f'{k}={v}\n' for k, v in values.items()))


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def tree_checksums(root):
    """{relative posix path: sha256} of every regular file under root (symlinks skipped)."""
    root = pathlib.Path(root)
    sums = {}
    if not root.is_dir():
        return sums
    for p in sorted(root.rglob('*')):
        if p.is_symlink() or not p.is_file():
            continue
        sums[p.relative_to(root).as_posix()] = file_sha256(p)
    return sums


def compare_checksums(expected, actual):
    """(missing, changed, extra) lists of relative paths."""
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(k for k in set(expected) & set(actual) if expected[k] != actual[k])
    return missing, changed, extra


def compare_counts(expected, actual):
    """Tables whose restored row count differs: [(table, expected, actual)]."""
    return [(t, n, actual.get(t)) for t, n in sorted(expected.items()) if actual.get(t) != n]


def dir_size(path):
    path = pathlib.Path(path)
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink()) if path.is_dir() else 0
