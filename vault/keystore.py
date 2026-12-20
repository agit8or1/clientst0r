"""Vault root key store (roadmap 151.3, docs/vault_security/ARCHITECTURE.md §2.2).

The root key file is the top of the envelope-encryption key hierarchy. It lives
outside the database, outside ``BASE_DIR``, outside ``MEDIA_ROOT`` and outside
every backup and archive the application builds (``backup_excluded_paths()``).

File format (JSON, mode 0600, directory 0700, owned by the application user)::

    {"format": "cs0r-root-1", "install_id": "<uuid>", "created": "<iso>",
     "keys":       [{"kid": "r1", "key": "<b64 32 bytes>", "created": "<iso>", "status": "active"}],
     "audit_keys": [{"kid": "a1", "key": "<b64 32 bytes>", "created": "<iso>", "status": "active"}]}

Compatibility: nothing here is generated automatically. Without the file the
install runs in *legacy mode* — vault values stay encrypted under
``APP_MASTER_KEY`` exactly as before — and ``status()`` / the Security Features
page say so. ``manage.py vault_keys init`` is the only way a file is created.

Failure is closed: a file that is group/world accessible, owned by another
user, in a group/world-writable directory, inside the application tree, a
symlink, malformed, or missing a key the database references raises a
``KeystoreError`` subclass with a message that names the problem and never the
key. Key material is held only in this process (``_CACHE``) and never logged,
printed, audited or put in an exception message.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import stat
import sys
import threading
import uuid
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.conf import settings

FORMAT = 'cs0r-root-1'
DEFAULT_PATH = '/etc/clientst0r/vault/root.key'   # dedicated 0700 directory; /etc/clientst0r itself is 0755
KEY_BYTES = 32
FINGERPRINT_INFO = b'cs0r-root-fingerprint'
STATUSES = ('active', 'decrypt_only')


class KeystoreError(Exception):
    """Base class. Messages describe the problem, never key material."""


class RootKeyMissing(KeystoreError):
    """No root key file at the configured path (legacy mode)."""


class RootKeyPermissionError(KeystoreError):
    """The file or its directory is more open than allowed, or wrongly owned."""


class RootKeyFileInvalid(KeystoreError):
    """The file cannot be parsed or fails structural checks."""


class RootKeyExists(KeystoreError):
    """``init``/restore refused to overwrite an existing file."""


class EncryptionKeyMissing(KeystoreError):
    """A key id the data needs is not present in the root key file."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _now_iso():
    return datetime.now(dt_timezone.utc).replace(microsecond=0).isoformat()


def key_path() -> Path:
    raw = getattr(settings, 'VAULT_ROOT_KEY_FILE', '') or DEFAULT_PATH
    return Path(os.path.abspath(os.path.expanduser(str(raw))))


def container_mode_requested() -> bool:
    return bool(getattr(settings, 'VAULT_ROOT_KEY_CONTAINER', False))


def _in_container() -> bool:
    """Best-effort probe: Docker, Podman or Kubernetes."""
    if os.path.exists('/.dockerenv') or os.path.exists('/run/.containerenv'):
        return True
    if os.environ.get('KUBERNETES_SERVICE_HOST'):
        return True
    try:
        with open('/proc/1/cgroup', encoding='utf-8') as fh:
            text = fh.read()
        return any(tag in text for tag in ('docker', 'kubepods', 'containerd', 'libpod'))
    except OSError:
        return False


def container_mode() -> bool:
    """Docker secrets are mounted read-only 0400/0444 by the engine and owned by
    root; that is accepted only when explicitly requested and actually in a
    container (ARCHITECTURE §2.2)."""
    return container_mode_requested() and _in_container()


def fingerprint(key: bytes) -> str:
    """First 16 hex digits of HMAC-SHA256(key, "cs0r-root-fingerprint"): tells
    which key is present without revealing anything usable about it."""
    return hmac.new(key, FINGERPRINT_INFO, hashlib.sha256).hexdigest()[:16]


def _is_within(path: Path, root) -> bool:
    if not root:
        return False
    try:
        root = Path(os.path.realpath(str(root)))
        Path(os.path.realpath(str(path))).relative_to(root)
        return True
    except ValueError:
        return False


def forbidden_location(path: Path) -> str:
    """'' when ``path`` may hold the key, else why not. The key must never sit
    where the application serves, packs or commits files."""
    for label, root in (('the application directory (BASE_DIR)', getattr(settings, 'BASE_DIR', None)),
                        ('MEDIA_ROOT', getattr(settings, 'MEDIA_ROOT', None)),
                        ('STATIC_ROOT', getattr(settings, 'STATIC_ROOT', None))):
        if root and _is_within(path, root):
            return f'{path} is inside {label}; keep the vault root key outside the application tree'
    return ''


# ---------------------------------------------------------------------------
# the parsed file
# ---------------------------------------------------------------------------

class RootKeyFile:
    """Parsed root key file. ``repr``/``str`` never show key bytes."""

    __slots__ = ('install_id', 'created', 'keys', 'audit_keys', 'path')

    def __init__(self, install_id, created, keys, audit_keys, path=None):
        self.install_id = install_id
        self.created = created
        self.keys = keys            # [{'kid', 'key' (bytes), 'created', 'status'}]
        self.audit_keys = audit_keys
        self.path = path

    def __repr__(self):
        return (f'<RootKeyFile install={self.install_id} kids={self.kids()} '
                f'audit_kids={[k["kid"] for k in self.audit_keys]}>')

    __str__ = __repr__

    def kids(self):
        return [k['kid'] for k in self.keys]

    def active(self):
        act = [k for k in self.keys if k['status'] == 'active']
        return act[-1] if act else None

    def get(self, kid):
        for k in self.keys:
            if k['kid'] == kid:
                return k
        return None

    def fingerprints(self):
        return {k['kid']: fingerprint(k['key']) for k in self.keys}

    def audit_fingerprints(self):
        return {k['kid']: fingerprint(k['key']) for k in self.audit_keys}

    def to_json_bytes(self) -> bytes:
        def enc(entries):
            return [{'kid': e['kid'], 'key': base64.b64encode(e['key']).decode('ascii'),
                     'created': e['created'], 'status': e['status']} for e in entries]
        doc = {'format': FORMAT, 'install_id': self.install_id, 'created': self.created,
               'keys': enc(self.keys), 'audit_keys': enc(self.audit_keys)}
        return (json.dumps(doc, indent=2, sort_keys=True) + '\n').encode('utf-8')

    @classmethod
    def from_json_bytes(cls, data: bytes, path=None) -> 'RootKeyFile':
        try:
            doc = json.loads(data.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise RootKeyFileInvalid('the vault root key file is not valid JSON') from None
        if not isinstance(doc, dict) or doc.get('format') != FORMAT:
            raise RootKeyFileInvalid(f'the vault root key file is not in the {FORMAT} format')
        install_id = doc.get('install_id')
        try:
            uuid.UUID(str(install_id))
        except ValueError:
            raise RootKeyFileInvalid('the vault root key file has no valid install_id') from None

        def dec(entries, prefix, required):
            if not isinstance(entries, list) or (required and not entries):
                raise RootKeyFileInvalid(f'the vault root key file has no {prefix!r} key list')
            out, seen = [], set()
            for e in entries:
                if not isinstance(e, dict):
                    raise RootKeyFileInvalid('malformed key entry in the vault root key file')
                kid = e.get('kid')
                if not isinstance(kid, str) or not kid.startswith(prefix) or not kid[1:].isdigit() or kid in seen:
                    raise RootKeyFileInvalid('malformed or duplicate key id in the vault root key file')
                seen.add(kid)
                try:
                    raw = base64.b64decode(str(e.get('key', '')), validate=True)
                except (ValueError, TypeError):
                    raise RootKeyFileInvalid(f'key {kid} in the vault root key file is not base64') from None
                if len(raw) != KEY_BYTES:
                    raise RootKeyFileInvalid(f'key {kid} in the vault root key file is not {KEY_BYTES} bytes')
                status = e.get('status', 'active')
                if status not in STATUSES:
                    raise RootKeyFileInvalid(f'key {kid} has an unknown status')
                out.append({'kid': kid, 'key': raw, 'created': str(e.get('created', '')), 'status': status})
            return out

        keys = dec(doc.get('keys'), 'r', True)
        if not any(k['status'] == 'active' for k in keys):
            raise RootKeyFileInvalid('the vault root key file has no active root key')
        audit_keys = dec(doc.get('audit_keys', []), 'a', False)
        return cls(str(install_id), str(doc.get('created', '')), keys, audit_keys, path=path)


def new_key_file(install_id=None) -> RootKeyFile:
    now = _now_iso()
    return RootKeyFile(
        install_id=str(install_id or uuid.uuid4()), created=now,
        keys=[{'kid': 'r1', 'key': os.urandom(KEY_BYTES), 'created': now, 'status': 'active'}],
        audit_keys=[{'kid': 'a1', 'key': os.urandom(KEY_BYTES), 'created': now, 'status': 'active'}],
    )


def _next_kid(entries, prefix):
    n = max((int(e['kid'][1:]) for e in entries), default=0)
    return f'{prefix}{n + 1}'


# ---------------------------------------------------------------------------
# permission checks
# ---------------------------------------------------------------------------

def permission_problems(path: Path):
    """List of (fatal, message) for ``path`` and its directory. Fatal problems
    make ``load()`` refuse. Never reads the file contents."""
    problems = []
    container = container_mode()
    euid = os.geteuid()
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return [(True, f'no vault root key file at {path}')]
    except OSError as e:
        return [(True, f'cannot stat the vault root key file {path}: {e.strerror}')]
    if stat.S_ISLNK(lst.st_mode) and not container:
        problems.append((True, f'{path} is a symbolic link; the vault root key must be a regular file'))
        return problems
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode):
        return [(True, f'{path} is not a regular file')]
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o022:
        problems.append((True, f'{path} is writable by group or others (mode {mode:04o}); run: chmod 600 {path}'))
    if mode & 0o044:
        if container:
            pass   # read-only Docker secret mounts are 0444; accepted in container mode only
        else:
            problems.append((True, f'{path} is readable by group or others (mode {mode:04o}); run: chmod 600 {path}'))
    if mode & 0o111:
        problems.append((True, f'{path} has execute bits set (mode {mode:04o}); run: chmod 600 {path}'))
    if st.st_uid != euid and not (container and st.st_uid == 0):
        problems.append((True, f'{path} is owned by uid {st.st_uid}, not the application user (uid {euid})'))

    parent = path.parent
    try:
        pst = os.stat(parent)
    except OSError as e:
        problems.append((True, f'cannot stat {parent}: {e.strerror}'))
        return problems
    pmode = stat.S_IMODE(pst.st_mode)
    if pmode & 0o022:
        problems.append((True, f'directory {parent} is writable by group or others (mode {pmode:04o}); '
                               f'run: chmod 700 {parent}'))
    elif pmode & 0o055 and not container:
        problems.append((True, f'directory {parent} is open to group or others (mode {pmode:04o}); '
                               f'run: chmod 700 {parent}'))
    if pst.st_uid not in (euid, 0):
        problems.append((True, f'directory {parent} is owned by uid {pst.st_uid}, neither the application user '
                               f'nor root'))
    where = forbidden_location(path)
    if where:
        problems.append((True, where))
    return problems


def check_permissions(path: Path):
    fatal = [m for f, m in permission_problems(path) if f]
    if fatal:
        if fatal[0].startswith('no vault root key file'):
            raise RootKeyMissing(fatal[0])
        raise RootKeyPermissionError('Refusing to load the vault root key: ' + '; '.join(fatal))


# ---------------------------------------------------------------------------
# loading and the in-process cache
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
_CACHE = {}   # path -> (stat signature, RootKeyFile)


def clear_cache():
    with _LOCK:
        _CACHE.clear()


def _signature(st):
    return (st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode, st.st_uid)


def load(path=None, *, use_cache=True) -> RootKeyFile:
    """Load and validate the root key file. Cached per process; a changed file
    (inode/mtime/size/mode) is re-read and re-checked. Raises RootKeyMissing in
    legacy mode, other KeystoreError subclasses on any problem."""
    path = Path(path) if path else key_path()
    check_permissions(path)
    st = os.stat(path)
    sig = _signature(st)
    if use_cache:
        with _LOCK:
            hit = _CACHE.get(str(path))
        if hit and hit[0] == sig:
            return hit[1]
    fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) * (not container_mode()))
    try:
        with os.fdopen(fd, 'rb') as fh:
            data = fh.read(1 << 20)
    except OSError as e:
        raise RootKeyFileInvalid(f'cannot read the vault root key file: {e.strerror}') from None
    parsed = RootKeyFile.from_json_bytes(data, path=str(path))
    with _LOCK:
        _CACHE[str(path)] = (sig, parsed)
    return parsed


def is_configured() -> bool:
    """True when a root key file exists at the configured path (it may still be
    unloadable; ``status()`` says why)."""
    return os.path.lexists(key_path())


def get_root_key(kid: str) -> bytes:
    """Raw root key bytes for ``kid``. Fails closed with EncryptionKeyMissing:
    there is no fallback to another key or to APP_MASTER_KEY."""
    try:
        f = load()
    except RootKeyMissing:
        raise EncryptionKeyMissing(f'root key {kid} is required but no vault root key file is present') from None
    entry = f.get(kid)
    if entry is None:
        raise EncryptionKeyMissing(f'root key {kid} is not in the vault root key file')
    return entry['key']


def active_root_key():
    """(kid, key bytes) of the newest active root key."""
    f = load()
    entry = f.active()
    if entry is None:
        raise EncryptionKeyMissing('the vault root key file has no active root key')
    return entry['kid'], entry['key']


def get_audit_key(kid=None):
    """(kid, key bytes) of an audit HMAC key (newest active when kid is None),
    or None when the file holds none. For audit.chain (WP-11)."""
    f = load()
    entries = f.audit_keys
    if kid is not None:
        for e in entries:
            if e['kid'] == kid:
                return e['kid'], e['key']
        raise EncryptionKeyMissing(f'audit key {kid} is not in the vault root key file')
    act = [e for e in entries if e['status'] == 'active']
    return (act[-1]['kid'], act[-1]['key']) if act else None


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------

def _fsync_dir(directory: Path):
    try:
        dfd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def ensure_private_dir(directory: Path):
    """Create the key directory 0700 if missing. An existing directory that is
    more open is refused, not silently changed (it may be shared, e.g. /etc)."""
    directory = Path(directory)
    if not directory.exists():
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
        return
    pmode = stat.S_IMODE(os.stat(directory).st_mode)
    if pmode & 0o077:
        raise RootKeyPermissionError(
            f'directory {directory} is open to group or others (mode {pmode:04o}); use a dedicated directory '
            f'with mode 0700 (for example /etc/clientst0r/vault, or run: chmod 700 {directory})')


def write_new_file(path: Path, keyfile: RootKeyFile):
    """Create ``path`` with O_CREAT|O_EXCL, mode 0600. Never overwrites."""
    path = Path(path)
    where = forbidden_location(path)
    if where:
        raise RootKeyPermissionError(where)
    if os.path.lexists(path):
        raise RootKeyExists(f'{path} already exists; refusing to overwrite a vault root key file')
    ensure_private_dir(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    old_umask = os.umask(0o077)
    try:
        try:
            fd = os.open(str(path), flags, 0o600)
        except FileExistsError:
            raise RootKeyExists(f'{path} already exists; refusing to overwrite a vault root key file') from None
    finally:
        os.umask(old_umask)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(keyfile.to_json_bytes())
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    _fsync_dir(path.parent)
    clear_cache()


def replace_file(path: Path, keyfile: RootKeyFile):
    """Atomically replace an existing key file (rotation): a new 0600 file in
    the same 0700 directory, fsync, rename over the old one, fsync the
    directory. The old keys are carried inside the new file, never dropped."""
    path = Path(path)
    check_permissions(path)
    tmp = path.with_name(f'.{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}')
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    old_umask = os.umask(0o077)
    try:
        fd = os.open(str(tmp), flags, 0o600)
    finally:
        os.umask(old_umask)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(keyfile.to_json_bytes())
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)
    clear_cache()


def plan_rotation(current: RootKeyFile) -> RootKeyFile:
    """New RootKeyFile with a fresh active root key; every existing root key is
    kept as decrypt_only. Pure: writes nothing."""
    now = _now_iso()
    keys = [dict(k, status='decrypt_only') for k in current.keys]
    keys.append({'kid': _next_kid(current.keys, 'r'), 'key': os.urandom(KEY_BYTES), 'created': now,
                 'status': 'active'})
    return RootKeyFile(current.install_id, current.created, keys, [dict(a) for a in current.audit_keys],
                       path=current.path)


def plan_audit_rotation(current: RootKeyFile) -> RootKeyFile:
    """New RootKeyFile with a fresh active audit key (151.8): new audit-log
    entries are sealed with it; every earlier audit key stays in the file as
    decrypt_only so the entries it sealed still verify. Root keys unchanged.
    Pure: writes nothing."""
    now = _now_iso()
    audit = [dict(a, status='decrypt_only') for a in current.audit_keys]
    audit.append({'kid': _next_kid(current.audit_keys, 'a'), 'key': os.urandom(KEY_BYTES), 'created': now,
                  'status': 'active'})
    return RootKeyFile(current.install_id, current.created, [dict(k) for k in current.keys], audit,
                       path=current.path)


# ---------------------------------------------------------------------------
# database references (VaultRootKeyRef) and status
# ---------------------------------------------------------------------------

def record_refs(keyfile: RootKeyFile, created_by=''):
    """Upsert a VaultRootKeyRef per root key (kid, fingerprint, status) and the
    install id on VaultCryptoState. Stores fingerprints only."""
    from vault.models_keystore import VaultCryptoState, VaultRootKeyRef
    for k in keyfile.keys:
        ref, created = VaultRootKeyRef.objects.get_or_create(
            kid=k['kid'], defaults={'fingerprint': fingerprint(k['key']), 'status': k['status'],
                                    'created_by': created_by[:150]})
        if not created:
            if ref.fingerprint != fingerprint(k['key']):
                raise RootKeyFileInvalid(
                    f'root key {k["kid"]} in the file does not match the key this database was set up with '
                    f'(fingerprint {fingerprint(k["key"])} vs recorded {ref.fingerprint})')
            if ref.status != k['status'] and ref.status != 'retired':
                ref.status = k['status']
                ref.save(update_fields=['status'])
    state = VaultCryptoState.load()
    if not state.install_id:
        state.install_id = keyfile.install_id
        state.save(update_fields=['install_id', 'updated_at'])


def _db_refs():
    try:
        from vault.models_keystore import VaultRootKeyRef
        return list(VaultRootKeyRef.objects.order_by('created_at', 'kid'))
    except Exception:
        return None


def _last_verification():
    try:
        from vault.models_keystore import VaultRecoveryVerification
        return VaultRecoveryVerification.objects.filter(kind='root_kit', ok=True).order_by('-at').first()
    except Exception:
        return None


def status() -> dict:
    """Everything an operator needs to know, with no key material:
    mode ('legacy' | 'ready' | 'error'), path, problems, kids present versus
    referenced, fingerprints, install id, last kit verification."""
    path = key_path()
    out = {'path': str(path), 'container_mode': container_mode(), 'mode': 'legacy', 'problems': [],
           'warnings': [], 'present_kids': [], 'referenced_kids': [], 'missing_kids': [],
           'unrecorded_kids': [], 'mismatched_kids': [], 'fingerprints': {}, 'audit_kids': [],
           'active_kid': None, 'install_id': None, 'kit_verified_at': None, 'kit_current': False}
    refs = _db_refs()
    if refs is not None:
        out['referenced_kids'] = [r.kid for r in refs if r.status != 'retired']
    try:
        f = load()
    except RootKeyMissing:
        out['mode'] = 'error' if out['referenced_kids'] else 'legacy'
        if out['referenced_kids']:
            out['problems'].append(f'no vault root key file at {path}, but the database references root keys '
                                   f'{", ".join(out["referenced_kids"])}; restore it with vault_keys restore-kit')
            out['missing_kids'] = list(out['referenced_kids'])
        return out
    except KeystoreError as e:
        out['mode'] = 'error'
        out['problems'].append(str(e))
        return out
    out['present_kids'] = f.kids()
    out['fingerprints'] = f.fingerprints()
    out['audit_kids'] = [a['kid'] for a in f.audit_keys]
    out['active_kid'] = (f.active() or {}).get('kid')
    out['install_id'] = f.install_id
    out['mode'] = 'ready'
    if refs is not None:
        recorded = {r.kid: r for r in refs}
        out['missing_kids'] = [k for k in out['referenced_kids'] if k not in out['present_kids']]
        out['unrecorded_kids'] = [k for k in out['present_kids'] if k not in recorded]
        out['mismatched_kids'] = [k for k in out['present_kids']
                                  if k in recorded and recorded[k].fingerprint != out['fingerprints'][k]]
    if out['missing_kids']:
        out['mode'] = 'error'
        out['problems'].append('root keys referenced by the database are missing from the file: '
                               + ', '.join(out['missing_kids']))
    if out['mismatched_kids']:
        out['mode'] = 'error'
        out['problems'].append('root keys in the file do not match the database fingerprints: '
                               + ', '.join(out['mismatched_kids']))
    if out['unrecorded_kids']:
        out['warnings'].append('root keys not yet recorded in the database: ' + ', '.join(out['unrecorded_kids'])
                               + ' (run vault_keys status --record)')
    v = _last_verification()
    if v is not None:
        out['kit_verified_at'] = v.at
        out['kit_current'] = sorted(v.kids or []) == sorted(out['present_kids'])
    if not out['kit_current']:
        out['warnings'].append('no verified recovery kit covers the current root keys; run vault_keys '
                               'export-recovery-kit and verify-recovery-kit')
    return out


def system_warnings():
    """Entries for core.system_warnings. Silent in legacy mode with no
    references (an install that never opted in)."""
    from django.utils import timezone
    s = status()
    if s['mode'] == 'legacy':
        return []
    out = []
    if s['mode'] == 'error':
        out.append({
            'id': 'vault_root_key_error', 'severity': 'critical', 'category': 'vault_keystore',
            'title': 'The vault root key file cannot be used',
            'detail': '; '.join(s['problems'])[:300],
            'action_url': '', 'action_label': '', 'source_date': timezone.now(),
        })
    elif not s['kit_current']:
        out.append({
            'id': f'vault_root_kit_unverified:{s["active_kid"]}', 'severity': 'medium',
            'category': 'vault_keystore',
            'title': 'No verified recovery kit for the vault root key',
            'detail': ('Without an offline recovery kit, losing this server loses the root key. On the server run: '
                       'python manage.py vault_keys export-recovery-kit --out FILE, then verify-recovery-kit FILE.'),
            'action_url': '', 'action_label': '', 'source_date': timezone.now(),
        })
    return out


# ---------------------------------------------------------------------------
# backup and bundle exclusion
# ---------------------------------------------------------------------------

def backup_excluded_paths():
    """Paths no backup, snapshot, archive or diagnostic bundle may contain:
    the root key file and its rotation temp files (matched as a prefix)."""
    path = key_path()
    real = Path(os.path.realpath(str(path)))
    return sorted({str(path), str(real)})


def is_excluded_path(candidate) -> bool:
    """True when ``candidate`` is the root key file, a temp/rotation file next
    to it, or resolves to one of those."""
    cand = {os.path.abspath(str(candidate)), os.path.realpath(str(candidate))}
    for p in backup_excluded_paths():
        directory, name = os.path.split(p)
        for c in cand:
            cdir, cname = os.path.split(c)
            if c == p:
                return True
            if cdir == directory and (cname.startswith(name + '.') or cname.startswith('.' + name + '.tmp-')):
                return True
    return False


# ---------------------------------------------------------------------------
# trusted console
# ---------------------------------------------------------------------------

WEB_SERVER_MODULES = ('gunicorn', 'uwsgi', 'daphne', 'uvicorn', 'hypercorn', 'mod_wsgi')


def refuse_outside_console():
    """Key management runs only from a shell on the server (manage.py), never
    inside a web worker (a view calling call_command)."""
    loaded = [m for m in WEB_SERVER_MODULES if m in sys.modules]
    prog = os.path.basename(sys.argv[0] if sys.argv else '')
    if loaded or any(m in prog for m in WEB_SERVER_MODULES) or os.environ.get('SERVER_SOFTWARE'):
        raise KeystoreError('vault key management runs only from a console on the server (manage.py vault_keys), '
                            'not inside the web server')
