"""Timed restore drill at production scale (roadmap 59.13).

Seeds a synthetic install (the scale500 tier of 153.150: 500 customers / 10,000 endpoints / 100,000 tickets, plus
synthetic uploaded files and vault entries under a disposable root key), takes an off-host backup with the product's
own tooling (``manage.py offhost_backup run`` to a mounted-directory destination), then restores it onto a clean
install with the documented procedure (docs/BACKUP_AND_RESTORE.md "Restoring after losing the host", vault root key
from its recovery kit as in docs/vault_security/RECOVERY.md), verifies it and times every phase:

    nice -n 10 python scripts/bench/restore_drill.py --disposable --tier 500 \\
        [--work-dir /var/tmp/clientst0r-restore-drill/scale500] [--media-mb 1024] [--reuse-source] [--keep]

    # MariaDB/MySQL (CI job .github/workflows/restore-drill.yml): scratch databases on a local server
    DRILL_MYSQL_USER=root DRILL_MYSQL_PASSWORD=... DRILL_MYSQL_HOST=127.0.0.1 \\
        python scripts/bench/restore_drill.py --disposable --tier 500 --mysql

"Clean host" here means a new, empty install directory (database, MEDIA_ROOT, vault key directory, .env) on the same
machine, run by the same code checkout and Python environment; no fresh operating system or virtualenv. Transfer is a
local file copy (no network). Both installs live under the drill directory, which restore_drill_guard checks (under
/var/tmp or TMPDIR, never the production install, marked as disposable). The production database, media, .env and
vault keys are never read. Large files are deleted at the end unless --keep (their sizes are in the report).

Results: JSON and Markdown in --out-dir (docs/optimization/restore/ by default) with machine, engine, Python, commit,
dataset, file sizes, per-phase times and the load average; hardware figures are read from /proc, never assumed.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import bench_profiles  # noqa: E402  (pure)
import restore_drill_guard as G  # noqa: E402  (pure)

DEFAULT_OUT = ROOT / 'docs' / 'optimization' / 'restore'
DEFAULT_WORK = pathlib.Path('/var/tmp/clientst0r-restore-drill')
# Phases counted in the recovery time: from the archive at the backup destination to the application serving.
RECOVERY_PHASES = ('transfer', 'restore_keys_env', 'check_archive', 'decrypt', 'extract', 'compare_fingerprints',
                   'restore_database', 'restore_media', 'restore_vault_root_key', 'migrations', 'start_app')
# Tables the backup run itself writes (its run row is created before the dump; the audit entry after it).
WRITTEN_BY_BACKUP = ('core_offhost_backup_run', 'core_offhost_backup_config', 'audit_logs')


NOTES = [
    'Settings: scripts/bench/restore_drill_settings.py, i.e. config.settings with the production database options '
    '(SQLite: WAL journal; MariaDB: the production connection options), without the 2FA, lockout and IP firewall middleware (the pages are fetched with a session the drill '
    'creates), in-memory cache and mail. Pages are served by gunicorn (2 sync workers) on 127.0.0.1.',
    'Each management command is its own process; Django start-up and system checks take several seconds of every '
    'command phase (migrations is `migrate` plus `migrate --check`, both no-ops on the same version).',
    'Uploaded files are random bytes (they do not compress, like PDFs, pictures and Office files).',
]


class DrillFailed(Exception):
    pass


# ---------------------------------------------------------------------------
# process helpers
# ---------------------------------------------------------------------------

class Drill:
    """Paths, engine and timings of one drill run."""

    def __init__(self, work, engine, tier, mysql=None):
        self.work, self.engine, self.tier, self.mysql = work, engine, tier, mysql or {}
        self.source, self.target = work / 'source', work / 'target'
        self.escrow, self.offhost = work / 'escrow', work / 'offhost'
        self.phases, self.sizes, self.notes = {}, {}, []

    def env(self, install):
        e = {k: v for k, v in os.environ.items() if not k.startswith(('DJANGO_', 'DB_', 'APP_MASTER_KEY'))}
        e.update(DJANGO_SETTINGS_MODULE='restore_drill_settings', DRILL_INSTALL=str(install),
                 TMPDIR=str(self.work / 'tmp'), ITDOCS_LOG_DIR=str(self.work / 'logs'),
                 PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT), str(HERE), os.environ.get('PYTHONPATH')])))
        return e

    def run(self, install, args, *, label, check=True, stdin=None):
        """Run a command for an install; output goes to the drill log, never to the report."""
        log = self.work / 'logs' / f'{label}.log'
        with open(log, 'ab') as fh:
            r = subprocess.run(args, env=self.env(install), cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT,
                               stdin=stdin, check=False)
        if check and r.returncode != 0:
            raise DrillFailed(f'{label} failed (exit {r.returncode}); see {log}')
        return r.returncode

    def manage(self, install, *args, label):
        return self.run(install, [sys.executable, str(ROOT / 'manage.py'), *args], label=label)

    def django_step(self, install, *args, label):
        return self.run(install, [sys.executable, str(HERE / 'restore_drill_django.py'), *args], label=label)

    def timed(self, name, fn, *a, **kw):
        t0 = time.perf_counter()
        print(f'[{datetime.datetime.now():%H:%M:%S}] {name} ...', flush=True)
        out = fn(*a, **kw)
        self.phases[name] = round(time.perf_counter() - t0, 2)
        print(f'    {name}: {self.phases[name]:.1f} s', flush=True)
        return out


# ---------------------------------------------------------------------------
# installs and keys
# ---------------------------------------------------------------------------

def _new_keys():
    import base64
    return {'SECRET_KEY': secrets.token_urlsafe(50), 'API_KEY_SECRET': secrets.token_urlsafe(50),
            'APP_MASTER_KEY': base64.b64encode(os.urandom(32)).decode()}


def _db_env(d, role):
    if d.engine == 'sqlite':
        return {'DB_ENGINE': 'sqlite3', 'SQLITE_JOURNAL_MODE': 'WAL'}
    m = d.mysql
    return {'DB_ENGINE': 'mysql', 'DB_NAME': m[f'{role}_name'], 'DB_USER': m['user'], 'DB_PASSWORD': m['password'],
            'DB_HOST': m['host'], 'DB_PORT': m['port']}


def make_install(d, install, keys, role):
    for sub in ('db', 'media', 'staging', 'backups', 'uploads'):
        (install / sub).mkdir(parents=True, exist_ok=True, mode=0o700)
    env = dict(keys)
    env['VAULT_ROOT_KEY_FILE'] = str(install / 'vaultkeys' / 'root.key')
    env.update(_db_env(d, role))
    G.write_env_file(install / 'install.env', env)


def mysql_cli(d, sql=None, *, stdin=None, database=''):
    """The mysql client with a 0600 option file (no password on the command line)."""
    cnf = d.work / 'tmp' / 'drill-my.cnf'
    G.write_private(cnf, f"[client]\nuser={d.mysql['user']}\npassword=\"{d.mysql['password']}\"\n"
                         f"host={d.mysql['host']}\nport={d.mysql['port']}\n")
    args = ['mysql', f'--defaults-extra-file={cnf}', '--default-character-set=utf8mb4']
    if sql:
        args += ['-e', sql]
    if database:
        args.append(database)
    r = subprocess.run(args, stdin=stdin, capture_output=stdin is None, check=False)
    if r.returncode != 0:
        raise DrillFailed(f'mysql client failed: {(r.stderr or b"").decode()[:300]}')
    return r


def create_scratch_db(d, name):
    G.check_scratch_mysql(name, d.mysql['host'])
    mysql_cli(d, f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')


# ---------------------------------------------------------------------------
# seed (not part of the recovery time)
# ---------------------------------------------------------------------------

def seed_source(d, args):
    keys = _new_keys()
    d.source.mkdir(mode=0o700)
    make_install(d, d.source, keys, 'source')
    d.escrow.mkdir(mode=0o700)
    G.write_env_file(d.escrow / 'keys.env', keys)   # what the operator escrows: the .env secrets
    if d.engine == 'mysql':
        create_scratch_db(d, d.mysql['source_name'])
    profile = bench_profiles.TIERS[args.tier]
    extra = ['--template', args.template] if d.engine == 'sqlite' and args.template else []
    d.timed('seed_dataset', d.django_step, d.source, 'seed', profile, str(d.work / 'seed.json'), *extra, label='seed')
    d.timed('seed_extras', d.django_step, d.source, 'prepare-source', str(d.work), '--media-mb', str(args.media_mb),
            label='prepare-source')


def take_backup(d):
    d.django_step(d.source, 'snapshot', str(d.work / 'source-counts.json'), label='snapshot-source')
    d.timed('backup', d.manage, d.source, 'offhost_backup', 'run', label='backup')
    archives = sorted(d.offhost.glob('clientst0r-offhost-*.csbk'))
    if not archives:
        raise DrillFailed('the off-host backup wrote no archive')
    return archives[-1]


# ---------------------------------------------------------------------------
# restore phases (documented procedure)
# ---------------------------------------------------------------------------

def restore_keys_env(d):
    """Step 2 of the procedure: the escrowed secrets into the new host's .env, with the new host's database."""
    keys = G.read_env_file(d.escrow / 'keys.env')
    make_install(d, d.target, keys, 'target')


def decrypt(d, archive):
    out = d.target / 'restore.tar.gz'
    d.manage(d.target, 'offhost_backup', 'decrypt', str(archive), str(out), '--key-file',
             str(d.escrow / 'backup-key.txt'), label='decrypt')
    return out


def extract(d, plain):
    dest = d.target / 'restore'
    dest.mkdir(mode=0o700)
    r = subprocess.run(['tar', '-xzf', str(plain), '-C', str(dest)], capture_output=True, check=False)
    if r.returncode != 0:
        raise DrillFailed(f'tar failed: {r.stderr.decode()[:300]}')
    return dest / 'backup'


def restore_database(d, backup):
    if d.engine == 'sqlite':
        dst = d.target / 'db' / G.SQLITE_NAME
        shutil.copyfile(backup / 'database.sqlite3', dst)
        os.chmod(dst, 0o600)
        return
    create_scratch_db(d, d.mysql['target_name'])
    with open(backup / 'database.sql', 'rb') as fh:
        mysql_cli(d, stdin=fh, database=d.mysql['target_name'])


def restore_media(d, backup):
    src = backup / 'media'
    if src.is_dir():
        shutil.copytree(src, d.target / 'media', dirs_exist_ok=True)


def restore_vault_key(d):
    d.manage(d.target, 'vault_keys', 'restore-kit', str(d.escrow / 'root-kit.json'), '--passphrase-file',
             str(d.escrow / 'kit-passphrase.txt'), label='restore-kit')


def probe_vault_without_root_key(d):
    """Not a procedure step and not timed in the recovery: what the restored database opens before the vault root
    key file is back (legacy entries need only APP_MASTER_KEY; envelope entries need the root key)."""
    out = d.work / 'tmp' / 'vault-probe.json'
    d.django_step(d.target, 'vault-probe', str(d.work), str(out), label='vault-probe')
    p = json.loads(out.read_text())
    return {'sampled': p['sampled'], 'decrypted_ok': p['decrypted_ok'], 'failed': len(p['failures']),
            'note': 'before vault_keys restore-kit; envelope entries are expected to fail here'}


def migrations(d):
    d.manage(d.target, 'migrate', '--noinput', label='migrate')
    d.manage(d.target, 'migrate', '--check', label='migrate-check')


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _get(url, cookie=None, timeout=60):
    req = urllib.request.Request(url, headers={'Host': '127.0.0.1', **({'Cookie': cookie} if cookie else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310 -- fixed http://127.0.0.1 URL
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b''


def start_app(d):
    """Start the restored application (gunicorn, 2 workers) and wait for /health/ to answer 200."""
    port = _free_port()
    log = open(d.work / 'logs' / 'gunicorn.log', 'ab')
    proc = subprocess.Popen([sys.executable, '-m', 'gunicorn', 'config.wsgi:application', '-b', f'127.0.0.1:{port}',
                             '-w', '2', '--timeout', '300'], env=d.env(d.target), cwd=str(ROOT), stdout=log,
                            stderr=subprocess.STDOUT)
    d.app = (proc, port, log)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise DrillFailed('the restored application exited on start; see logs/gunicorn.log')
        try:
            status, body = _get(f'http://127.0.0.1:{port}/health/', timeout=5)
            if status == 200:
                d.health = json.loads(body)
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.25)
    raise DrillFailed('/health/ did not answer 200 within 180 s')


def stop_app(d):
    proc, _port, log = getattr(d, 'app', (None, None, None))
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def compare_fingerprints(d, backup):
    manifest = json.loads((backup / 'manifest.json').read_text())
    out = d.work / 'tmp' / 'fingerprints.json'
    d.django_step(d.target, 'fingerprints', str(backup / 'manifest.json'), str(out), label='fingerprints')
    got = json.loads(out.read_text())
    if got['mismatched']:
        raise DrillFailed(f'escrowed keys do not match the archive: {got["mismatched"]}')
    return manifest


def run_restore(d, archive):
    incoming = d.target / 'incoming'
    incoming.mkdir(parents=True, mode=0o700)
    local = d.timed('transfer', shutil.copy2, archive, incoming / archive.name)
    d.timed('restore_keys_env', restore_keys_env, d)
    d.timed('check_archive', d.manage, d.target, 'offhost_backup', 'check-archive', str(local), '--key-file',
            str(d.escrow / 'backup-key.txt'), label='check-archive')
    plain = d.timed('decrypt', decrypt, d, local)
    backup = d.timed('extract', extract, d, plain)
    d.manifest = d.timed('compare_fingerprints', compare_fingerprints, d, backup)
    d.timed('restore_database', restore_database, d, backup)
    d.timed('restore_media', restore_media, d, backup)
    d.vault_probe = probe_vault_without_root_key(d)
    d.timed('restore_vault_root_key', restore_vault_key, d)
    d.timed('migrations', migrations, d)
    d.timed('start_app', start_app, d)
    d.sizes.update(archive_bytes=archive.stat().st_size, decrypted_tar_bytes=plain.stat().st_size,
                   extracted_bytes=G.dir_size(backup),
                   database_in_archive_bytes=(backup / d.manifest['db']['file']).stat().st_size)
    return backup


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------

def _counts_check(d, restored):
    expected = json.loads((d.work / 'source-counts.json').read_text())
    diffs = G.compare_counts(expected, restored)
    unexpected = [x for x in diffs if x[0] not in WRITTEN_BY_BACKUP]
    return {'tables': len(expected), 'rows': sum(expected.values()),
            'differences_written_by_backup': [list(x) for x in diffs if x[0] in WRITTEN_BY_BACKUP],
            'differences': [list(x) for x in unexpected], 'ok': not unexpected}


def _media_check(d):
    expected = json.loads((d.work / 'expected.json').read_text())['media_checksums']
    missing, changed, extra = G.compare_checksums(expected, G.tree_checksums(d.target / 'media'))
    return {'files': len(expected), 'missing': missing[:20], 'changed': changed[:20], 'extra': extra[:20],
            'ok': not (missing or changed)}


def _pages_check(d, ctx):
    _proc, port, _log = d.app
    cookie = f'sessionid={ctx["session_key"]}'
    rows = []
    for label, path in ctx['pages']:
        url = f'http://127.0.0.1:{port}' + path
        t0 = time.perf_counter()
        status, body = _get(url, cookie=cookie)
        rows.append({'page': label, 'path': path, 'status': status, 'bytes': len(body),
                     'ms': round((time.perf_counter() - t0) * 1000)})
    return {'pages': rows, 'ok': all(r['status'] == 200 for r in rows)}


def verify(d):
    out = d.work / 'tmp' / 'verify.json'
    d.django_step(d.target, 'verify-target', str(d.work), str(out), label='verify')
    v = json.loads(out.read_text())
    result = {'row_counts': _counts_check(d, v.pop('row_counts')), 'media_checksums': _media_check(d),
              'vault': v['vault'], 'attachments': v['attachments'], 'vault_root_key': v['keystore'],
              'health': getattr(d, 'health', None)}
    result['health'] = dict(result['health'] or {}, ok=bool(result['health'] and result['health'].get('ok')))
    result['pages'] = _pages_check(d, v['http_context'])
    result['ok'] = all(x.get('ok') for x in result.values() if isinstance(x, dict) and 'ok' in x)
    return result


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def _read_first(path, prefix):
    try:
        with open(path) as fh:
            return next((ln.split(':', 1)[1].strip() for ln in fh if ln.startswith(prefix)), None)
    except OSError:
        return None


def machine():
    mem = _read_first('/proc/meminfo', 'MemTotal')
    disk = shutil.disk_usage(DEFAULT_WORK.parent)
    return {'cpu': _read_first('/proc/cpuinfo', 'model name'), 'cpus': os.cpu_count(),
            'ram_gb': round(int(mem.split()[0]) / 1024 / 1024, 1) if mem else None,
            'platform': platform.platform(), 'python': platform.python_version(),
            'disk_free_gb_at_start': round(disk.free / 1e9, 1)}


def versions(d):
    import sqlite3
    sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    sys.path.insert(0, str(ROOT))
    from config.version import VERSION
    if d.engine == 'sqlite':
        db = f'SQLite {sqlite3.sqlite_version}'
    else:
        db = mysql_cli(d, 'SELECT VERSION()').stdout.decode().split()[-1]
        db = f'MariaDB/MySQL {db}'
    return {'commit': sha, 'app_version': VERSION, 'database': db}


def _md_header(doc):
    m = doc['meta']
    return [f"# Restore drill, tier {m['tier']} ({m['requested']['customers']:,} customers / "
            f"{m['requested']['assets']:,} endpoints), {m['database']}", '',
            f"Run {m['date']} on commit `{m['commit'][:9]}` (v{m['app_version']}). Generated by "
            "`scripts/bench/restore_drill.py`; do not edit by hand. Result: "
            f"**{'PASS' if doc['verification']['ok'] else 'FAIL'}**.", '',
            '## Environment', '',
            f"- Machine: {m['cpu'] or 'unknown CPU'}, {m['cpus']} logical CPUs, {m['ram_gb']} GB RAM "
            f"({m['platform']}); load average at start {m['load_average_start']}, at end {m['load_average_end']}",
            f"- Python {m['python']}, database {m['database']}",
            f"- Clean host: {m['clean_host']}",
            f"- Dataset: {json.dumps(m['dataset'], default=str)}", '']


def _md_verification(doc):
    lines = [f"- {k}: {'ok' if v.get('ok') else 'FAILED'} {json.dumps(_brief(v), default=str)}"
             for k, v in doc['verification'].items() if isinstance(v, dict)]
    probe = doc.get('vault_before_root_key')
    if probe:
        lines += ['', f"Vault before the root key file was restored: {probe['decrypted_ok']} of {probe['sampled']} "
                      f"sampled entries opened ({probe['note']})."]
    return lines


def render_markdown(doc):
    rec = doc['recovery_seconds']
    lines = _md_header(doc) + ['## Sizes', '', '| Item | Size |', '|---|---:|']
    lines += [f'| {k} | {v / 1e6:,.1f} MB |' for k, v in doc['sizes'].items()]
    lines += ['', '## Phases', '', '| Phase | Seconds | In recovery time |', '|---|---:|---|']
    lines += [f"| {k} | {v:,.1f} | {'yes' if k in RECOVERY_PHASES else 'no'} |" for k, v in doc['phases'].items()]
    lines += ['', f"**Recovery time** (archive at the backup destination to the application answering /health/): "
                  f"**{rec:,.1f} s** ({rec / 60:.1f} min). Verification afterwards: "
                  f"{doc['phases'].get('verify', 0):,.1f} s.", '', '## Verification', '']
    lines += _md_verification(doc)
    lines += ['', '## Notes', ''] + [f'- {n}' for n in doc['notes']] + ['']
    return '\n'.join(lines)


def _brief(v):
    return {k: x for k, x in v.items() if k != 'ok' and not (isinstance(x, list) and not x)}


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def _mysql_from_env(tier):
    e = os.environ
    return {'user': e.get('DRILL_MYSQL_USER', 'root'), 'password': e.get('DRILL_MYSQL_PASSWORD', ''),
            'host': e.get('DRILL_MYSQL_HOST', '127.0.0.1'), 'port': e.get('DRILL_MYSQL_PORT', '3306'),
            'source_name': f'scale_drill_src{tier}', 'target_name': f'scale_drill_dst{tier}'}


def _remove(path):
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _reset_previous_run(d):
    """A previous run's clean host and archives; the guard already checked the drill directory."""
    for sub in ('logs', 'tmp'):
        (d.work / sub).mkdir(exist_ok=True, mode=0o700)
    _remove(d.target)
    for leftover in d.offhost.glob('clientst0r-offhost-*.csbk') if d.offhost.is_dir() else ():
        leftover.unlink()
    if d.source.is_dir():
        d.offhost.mkdir(exist_ok=True, mode=0o700)   # the backup destination ("the share") of a reused source


def prepare_work(args):
    profile = bench_profiles.TIERS[args.tier]
    work = pathlib.Path(args.work_dir or DEFAULT_WORK / f'{profile}-{"mysql" if args.mysql else "sqlite"}')
    work = G.check_drill_dir(work, confirmed=args.confirmed, create=True)
    if args.template:
        args.template = str(G.check_template(args.template))
    d = Drill(work, 'mysql' if args.mysql else 'sqlite', args.tier, _mysql_from_env(args.tier) if args.mysql else None)
    _reset_previous_run(d)
    if args.reuse_source and (work / 'expected.json').is_file():
        d.notes.append('Source install reused from an earlier run of this drill (--reuse-source).')
        return d
    for p in (d.source, d.escrow, work / 'expected.json'):
        _remove(p)
    seed_source(d, args)
    return d


def cleanup(d, keep):
    d.sizes['source_database_bytes'] = (G.dir_size(d.source / 'db') if d.engine == 'sqlite' else d.sizes.get(
        'source_database_bytes', 0))
    if keep == 'all':
        return
    for p in (d.target, d.offhost, d.work / 'tmp'):
        shutil.rmtree(p, ignore_errors=True)
    d.notes.append('Target install, archive copies and decrypted files deleted after the run; the source install was '
                   + ('kept for --reuse-source.' if keep == 'source' else 'deleted too.'))


def _dataset(d):
    try:
        return json.loads((d.work / 'seed.json').read_text())
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument(G.CONFIRM_FLAG, dest='confirmed', action='store_true',
                    help='confirm the drill directory is disposable (required)')
    ap.add_argument('--tier', choices=sorted(bench_profiles.TIERS, key=int), default='500')
    ap.add_argument('--mysql', action='store_true', help='MariaDB/MySQL scratch databases from DRILL_MYSQL_*')
    ap.add_argument('--work-dir')
    ap.add_argument('--media-mb', type=int, default=1024, help='synthetic uploaded files to create (MB)')
    ap.add_argument('--template', help='SQLite seeding only: a migrated empty database to start from '
                                       '(seed_scale --save-template); speeds up seeding, not used by the restore')
    ap.add_argument('--reuse-source', action='store_true', help='reuse the seeded source install of an earlier run')
    ap.add_argument('--keep', choices=('none', 'source', 'all'), default='none')
    ap.add_argument('--out-dir', default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    load_start = os.getloadavg()
    d = prepare_work(args)
    try:
        archive = take_backup(d)
        d.sizes['source_media_bytes'] = G.dir_size(d.source / 'media')
        run_restore(d, archive)
        d.sizes['target_database_bytes'] = G.dir_size(d.target / 'db') if d.engine == 'sqlite' else 0
        verification = d.timed('verify', verify, d)
    finally:
        stop_app(d)
    return finish(d, args, verification, load_start)


def finish(d, args, verification, load_start):
    keep = {'none': None, 'source': 'source', 'all': 'all'}[args.keep]
    found_versions = versions(d)   # before the cleanup: on MariaDB it uses the client option file in tmp/
    cleanup(d, keep)
    if keep is None:
        shutil.rmtree(d.source, ignore_errors=True)
        shutil.rmtree(d.escrow, ignore_errors=True)
    profile = bench_profiles.TIERS[args.tier]
    meta = {**machine(), **found_versions, 'tier': args.tier, 'engine': d.engine,
            'requested': bench_profiles.PROFILES[profile], 'dataset': _dataset(d),
            'media_mb_requested': args.media_mb, 'date': datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
            'load_average_start': [round(x, 2) for x in load_start],
            'load_average_end': [round(x, 2) for x in os.getloadavg()],
            'clean_host': 'new empty install directory, database, MEDIA_ROOT, vault key directory and .env on the '
                          'same machine; same code checkout and Python environment; transfer is a local copy'}
    doc = {'meta': meta, 'phases': d.phases, 'sizes': {k: v for k, v in d.sizes.items() if v},
           'recovery_seconds': round(sum(d.phases.get(p, 0) for p in RECOVERY_PHASES), 1),
           'verification': verification, 'vault_before_root_key': getattr(d, 'vault_probe', None),
           'notes': d.notes + NOTES}
    out = pathlib.Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f'tier{args.tier}-{d.engine}'
    (out / f'{stem}.json').write_text(json.dumps(doc, indent=1, default=str) + '\n')
    (out / f'{stem}.md').write_text(render_markdown(doc))
    print(f'wrote {out / stem}.json and .md; recovery {doc["recovery_seconds"]} s; '
          f'verification {"PASS" if verification["ok"] else "FAIL"}', flush=True)
    if not verification['ok']:
        raise SystemExit(1)
    return doc


if __name__ == '__main__':
    main()
