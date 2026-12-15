"""Fetch the exact revision an admin reviewed, and prove it is that one.

A target is (kind, ref, sha):

    release     ref is a release tag (vX.Y.Z); the tag must carry a valid SSH
                signature from a key in the trusted allowed_signers file, the
                signed tag object must be named after the ref, and the commit
                it points at must be the reviewed sha.
    prerelease  ref is a tag GitHub publishes as a pre-release (vX.Y.Z, or
                vX.Y.Z-rc.1 and the like). Exactly the same signature policy
                as a release: same trusted signers file, same checks. A
                pre-release whose tag is not signed by a trusted key is never
                installed.
    preview  ref is `main`; there is no signature (main commits are not
             signed releases), so what is pinned is the sha: origin's main
             must still point at the reviewed sha, and the fetched commit
             must be it.

The trusted signers file is, in order: settings.RELEASE_SIGNERS_FILE;
/etc/clientst0r/allowed_signers (root-owned, installed by the root helper);
deploy/root-helper/allowed_signers as committed in the revision that is
installed now (read from git, not the working tree). It is never taken from
the revision being installed, so a revision cannot vouch for itself.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from django.conf import settings

TAG_RE = re.compile(r'^v(\d{1,4})\.(\d{1,4})\.(\d{1,6})$')
# A release tag, optionally with a pre-release suffix (v3.18.0-rc.1, -beta2).
RELEASE_TAG_RE = re.compile(r'^v(\d{1,4})\.(\d{1,4})\.(\d{1,6})'
                            r'(?:-([0-9A-Za-z]{1,20}(?:[.-][0-9A-Za-z]{1,20}){0,3}))?$')
SIGNED_KINDS = ('release', 'prerelease')
SHA_RE = re.compile(r'^[0-9a-f]{40}$')
SYSTEM_SIGNERS = '/etc/clientst0r/allowed_signers'
REPO_SIGNERS = 'deploy/root-helper/allowed_signers'
PREVIEW_REF = 'main'


class RevisionError(Exception):
    pass


@dataclass
class Target:
    kind: str          # 'release' | 'prerelease' | 'preview'
    ref: str           # 'v3.17.660' | 'v3.18.0-rc.1' | 'main'
    sha: str           # full commit sha that was reviewed
    version: str = ''

    def validate(self):
        if self.kind not in ('release', 'prerelease', 'preview'):
            raise RevisionError(f'unknown target kind {self.kind!r}')
        if not SHA_RE.match(self.sha or ''):
            raise RevisionError('the target must be a full 40-character commit sha')
        if self.kind == 'release' and not TAG_RE.match(self.ref or ''):
            raise RevisionError(f'not a release tag: {self.ref!r}')
        if self.kind == 'prerelease' and not RELEASE_TAG_RE.match(self.ref or ''):
            raise RevisionError(f'not a pre-release tag: {self.ref!r}')
        if self.kind == 'preview' and self.ref != PREVIEW_REF:
            raise RevisionError(f'preview targets track {PREVIEW_REF!r}, not {self.ref!r}')
        return self

    def as_dict(self):
        return asdict(self)


# Directories git needs on PATH for the tools it runs itself (ssh-keygen for
# SSH-signed tags). The web service's unit sets PATH to the virtualenv only, so
# without these `git verify-tag` failed with "cannot run ssh-keygen" and every
# older release showed as Unavailable on Settings -> Updates.
SYSTEM_PATH_DIRS = ('/usr/local/sbin', '/usr/local/bin', '/usr/sbin', '/usr/bin', '/sbin', '/bin')


def _git_bin():
    return shutil.which('git') or '/usr/bin/git'


def git_env(base=None):
    """The environment for git: the caller's, with the standard system
    directories appended to PATH when missing (never put in front, so a
    deliberately chosen binary still wins) and prompts switched off."""
    env = dict(os.environ if base is None else base)
    parts = [p for p in env.get('PATH', '').split(os.pathsep) if p]
    parts += [d for d in SYSTEM_PATH_DIRS if d not in parts]
    env['PATH'] = os.pathsep.join(parts)
    env['GIT_TERMINAL_PROMPT'] = '0'
    return env


def git(*args, timeout=120, check=False, base_dir=None):
    r = subprocess.run([_git_bin(), '-C', str(base_dir or settings.BASE_DIR), *args],
                       capture_output=True, text=True, timeout=timeout,
                       env=git_env())
    if check and r.returncode != 0:
        raise RevisionError(f"git {' '.join(args[:2])} failed: {(r.stderr or r.stdout).strip()[:400]}")
    return r


def is_git_install():
    try:
        return git('rev-parse', '--is-inside-work-tree', timeout=10).stdout.strip() == 'true'
    except (OSError, subprocess.SubprocessError):
        return False


def head_sha():
    r = git('rev-parse', 'HEAD', timeout=10)
    return r.stdout.strip() if r.returncode == 0 else ''


def ls_remote(*refs):
    """{refname: sha} for the given refs on origin (no rate limit, no API)."""
    r = git('ls-remote', 'origin', *refs, timeout=60)
    if r.returncode != 0:
        raise RevisionError(f'cannot reach origin: {r.stderr.strip()[:300]}')
    out = {}
    for line in r.stdout.splitlines():
        if '\t' in line:
            sha, name = line.split('\t', 1)
            out[name.strip()] = sha.strip()
    return out


def remote_commit(target: Target) -> str:
    """The commit origin's ref points at right now."""
    if target.kind in SIGNED_KINDS:
        refs = ls_remote(f'refs/tags/{target.ref}', f'refs/tags/{target.ref}^{{}}')
        return refs.get(f'refs/tags/{target.ref}^{{}}') or refs.get(f'refs/tags/{target.ref}', '')
    refs = ls_remote(f'refs/heads/{PREVIEW_REF}')
    return refs.get(f'refs/heads/{PREVIEW_REF}', '')


def check_remote_unchanged(target: Target):
    actual = remote_commit(target)
    if not actual:
        raise RevisionError(f'{target.ref} no longer exists on origin')
    if actual != target.sha:
        raise RevisionError(
            f'{target.ref} on origin now points at {actual[:12]}, not the reviewed '
            f'{target.sha[:12]}. Nothing was changed. Check for updates again and '
            're-review before applying.')


def fetch(target: Target):
    if target.kind in SIGNED_KINDS:
        git('fetch', '--no-tags', '--force', 'origin',
            f'+refs/tags/{target.ref}:refs/tags/{target.ref}', timeout=600, check=True)
        fetched = git('rev-parse', f'refs/tags/{target.ref}^{{commit}}', check=True).stdout.strip()
    else:
        git('fetch', '--no-tags', 'origin',
            f'+refs/heads/{PREVIEW_REF}:refs/remotes/origin/{PREVIEW_REF}', timeout=600, check=True)
        fetched = git('rev-parse', f'refs/remotes/origin/{PREVIEW_REF}^{{commit}}', check=True).stdout.strip()
    if fetched != target.sha:
        raise RevisionError(f'fetched {target.ref} is {fetched[:12]}, not the reviewed {target.sha[:12]}')
    if git('cat-file', '-e', f'{target.sha}^{{commit}}').returncode != 0:
        raise RevisionError(f'commit {target.sha[:12]} is not available after fetching')


def signers_file():
    """Path to the trusted allowed_signers file (see module docstring), or None."""
    configured = getattr(settings, 'RELEASE_SIGNERS_FILE', '') or ''
    if configured:
        return configured if os.path.isfile(configured) else None
    if os.path.isfile(SYSTEM_SIGNERS):
        return SYSTEM_SIGNERS
    r = git('show', f'HEAD:{REPO_SIGNERS}', timeout=10)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    fd, path = tempfile.mkstemp(prefix='clientst0r-signers-')
    with os.fdopen(fd, 'w') as f:
        f.write(r.stdout)
    return path


class _Signers:
    """The trusted signers file for one or more checks; a temporary copy (the
    committed file read from git) is removed afterwards."""
    def __enter__(self):
        self.path = signers_file()
        return self.path

    def __exit__(self, *exc):
        p = self.path
        if p and p.startswith(tempfile.gettempdir()) and 'clientst0r-signers-' in p:
            try:
                os.unlink(p)
            except OSError:
                pass


def check_tag_signature(ref, signers) -> tuple[bool, str]:
    """(ok, message) for the local tag `ref`: signed by a key in `signers`
    and the signed tag object is named after the ref. Nothing is fetched."""
    if not signers:
        return False, 'no trusted release signers file'
    r = git('-c', 'gpg.format=ssh', '-c', f'gpg.ssh.allowedSignersFile={signers}',
            'verify-tag', ref, timeout=60)
    if r.returncode != 0:
        return False, ((r.stderr or '').strip().splitlines()[-1:] or ['no signature'])[0]
    obj = git('cat-file', 'tag', ref).stdout
    if f'\ntag {ref}\n' not in '\n' + obj:
        return False, f'the signed tag object behind {ref} is named differently'
    return True, (r.stderr or '').strip().splitlines()[0] if r.stderr else 'signature ok'


def verify_release_tag(target: Target) -> str:
    """Raise unless the tag is signed by a trusted key, named after itself
    and points at the reviewed commit. Returns the verify-tag message.
    Releases and pre-releases are held to exactly the same policy."""
    with _Signers() as signers:
        if not signers:
            raise RevisionError('no trusted release signers file; cannot verify a release')
        ok, msg = check_tag_signature(target.ref, signers)
    if not ok:
        if 'named differently' in msg:
            raise RevisionError(msg)
        raise RevisionError(f'{target.ref} is not signed by a trusted release key; refusing to '
                            f'install it ({msg})')
    commit = git('rev-parse', f'{target.ref}^{{commit}}', check=True).stdout.strip()
    if commit != target.sha:
        raise RevisionError(f'{target.ref} points at {commit[:12]}, not the reviewed {target.sha[:12]}')
    return msg


def check_commit_signature(sha, signers) -> tuple[bool, str]:
    """(ok, message): the local commit `sha` carries an SSH signature from a
    key in `signers` (roadmap 117.56, preview builds). Nothing is fetched."""
    if not signers:
        return False, 'no trusted release signers file'
    if not SHA_RE.match(sha or ''):
        return False, 'not a full commit sha'
    r = git('-c', 'gpg.format=ssh', '-c', f'gpg.ssh.allowedSignersFile={signers}',
            'verify-commit', sha, timeout=60)
    if r.returncode != 0:
        return False, ((r.stderr or '').strip().splitlines()[-1:] or ['no signature'])[0]
    return True, (r.stderr or '').strip().splitlines()[0] if r.stderr else 'signature ok'


def verify_preview_commit(target: Target) -> tuple[bool, str]:
    """Check the reviewed preview commit's signature (roadmap 117.56).

    Returns (signed, message). An unsigned or untrusted commit is refused
    when settings.UPDATE_PREVIEW_REQUIRE_SIGNATURE is on; otherwise it is
    reported and installed as before (commits on main are not signed yet,
    so requiring it is the owner's decision: docs/UPGRADE_AND_RECOVERY.md,
    "Signed preview builds")."""
    with _Signers() as signers:
        ok, msg = check_commit_signature(target.sha, signers)
    if not ok and getattr(settings, 'UPDATE_PREVIEW_REQUIRE_SIGNATURE', False):
        raise RevisionError(f'preview commit {target.sha[:12]} is not signed by a trusted release key and '
                            f'signed preview builds are required; refusing to install it ({msg})')
    return ok, msg


def local_tag_signatures(tags: dict) -> dict:
    """{tag: (ok, message)} for tags that exist locally *as the same tag
    object origin has* ({tag: remote tag-object sha}). Tags missing locally,
    or differing from origin, are left out: they are verified at install."""
    out = {}
    if not tags:
        return out
    with _Signers() as signers:
        for tag, obj in tags.items():
            r = git('rev-parse', '--verify', '-q', f'refs/tags/{tag}', timeout=10)
            if r.returncode != 0 or r.stdout.strip() != obj:
                continue
            out[tag] = check_tag_signature(tag, signers)
    return out


def commit_available(sha) -> bool:
    return bool(SHA_RE.match(sha or '')) and \
        git('cat-file', '-e', f'{sha}^{{commit}}', timeout=10).returncode == 0


def migration_files_at(sha) -> list[str] | None:
    """Every migration module path in revision `sha`, or None if unreadable."""
    r = git('ls-tree', '-r', '--name-only', sha, timeout=60)
    if r.returncode != 0:
        return None
    return [p for p in r.stdout.splitlines()
            if '/migrations/' in p and p.endswith('.py') and not p.endswith('/__init__.py')]


def show_file(sha, path) -> str:
    r = git('show', f'{sha}:{path}', timeout=30)
    if r.returncode != 0:
        raise RevisionError(f'{path} not found at {sha[:12]}')
    return r.stdout


def version_at(sha) -> str:
    m = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]", show_file(sha, 'config/version.py'), re.M)
    return m.group(1) if m else ''


def new_migrations(from_sha, to_sha):
    """Migration files the target adds relative to the installed revision."""
    r = git('diff', '--name-only', '--diff-filter=A', f'{from_sha}', f'{to_sha}', '--',
            '*/migrations/0*.py', timeout=60)
    if r.returncode != 0:
        return None
    return [p for p in r.stdout.splitlines() if p.strip()]


def extract_to_private_file(sha, path) -> Path:
    """Write a file from the target revision to a fresh 0700 temp file."""
    content = show_file(sha, path)
    fd, tmp = tempfile.mkstemp(prefix='clientst0r-update-', suffix='.sh')
    with os.fdopen(fd, 'w') as f:
        f.write(content)
    os.chmod(tmp, 0o700)
    return Path(tmp)
