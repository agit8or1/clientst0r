#!/usr/bin/env python3
"""Refuse a missing or inconsistent dependency lock before anything is installed.

    python3 scripts/check_requirements_lock.py                 # the core lock and every optional lock
    python3 scripts/check_requirements_lock.py --lock requirements-lock.txt --requirements requirements.txt
    python3 scripts/check_requirements_lock.py --lock requirements-graphql-lock.txt \
        --requirements requirements-graphql.txt --core-lock requirements-lock.txt

requirements-lock.txt pins every application dependency at one version with its sha256 hashes; the installers
run `pip install --require-hashes -r requirements-lock.txt`, so pip itself refuses a download whose hash is not
listed. The optional sets (GraphQL: requirements-graphql-lock.txt, LDAP: requirements-optional-lock.txt, roadmap
117.82) are locked against the core lock: they list only the packages the core lock does not, and are installed
together with it (`pip install --require-hashes -r requirements-lock.txt -r requirements-graphql-lock.txt`), so a
shared package is always the core lock's version and hashes. This check runs first and fails closed when:

- the lock file is missing or empty;
- an entry is not pinned with `==`, or has no `--hash=sha256:` value, or uses an option other than --hash;
- a package appears twice;
- a requirement of requirements.txt (that applies to this Python) is not in the lock, or the locked version is
  outside its range -- the lock was not regenerated after requirements.txt changed;
- for an optional lock: it lists a package the core lock already pins (the two would disagree or duplicate), or a
  requirement of its requirements file is satisfied by neither lock.

Exit 0 when the lock is usable, 1 when it is not (with the reasons), 2 on a usage error. Uses only the standard
library plus `packaging` (pip's vendored copy when the venv has none yet), so it runs before the first install.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import InvalidVersion, Version
except ImportError:  # a fresh venv: pip carries its own copy
    from pip._vendor.packaging.requirements import InvalidRequirement, Requirement
    from pip._vendor.packaging.utils import canonicalize_name
    from pip._vendor.packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parent.parent
CORE = ('requirements-lock.txt', 'requirements.txt')
# Optional sets, each locked on top of the core lock (roadmap 117.82): (lock, requirements file).
OPTIONAL = (('requirements-graphql-lock.txt', 'requirements-graphql.txt'),
            ('requirements-optional-lock.txt', 'requirements-optional.txt'))
# Build dependencies of source builds (roadmap 117.16), passed to pip as PIP_BUILD_CONSTRAINT. Not installed into
# the application; a package it shares with the core lock must be the core lock's version.
BUILD = ('requirements-build-lock.txt', 'requirements-build.txt')
HASH = re.compile(r'^--hash=sha256:[0-9a-f]{64}$')


class LockError(Exception):
    pass


def _logical_lines(text):
    """Requirement entries with their continuation lines joined; comments dropped."""
    out, current = [], ''
    for raw in text.splitlines():
        line = raw.split(' #', 1)[0].rstrip() if not raw.lstrip().startswith('#') else ''
        if not line.strip():
            if current:
                out.append(current)
                current = ''
            continue
        if line.endswith('\\'):
            current += line[:-1].strip() + ' '
            continue
        current += line.strip()
        out.append(current)
        current = ''
    if current:
        out.append(current.strip())
    return [x.strip() for x in out if x.strip()]


def parse_lock(text):
    """{canonical name: (version, [hashes])}, or LockError listing every problem."""
    pins, problems = {}, []
    for entry in _logical_lines(text):
        parts = entry.split()
        spec, options = parts[0], parts[1:]
        if spec.startswith('-'):
            problems.append(f'option lines are not allowed in the lock: {entry[:80]}')
            continue
        try:
            req = Requirement(spec)
        except InvalidRequirement as exc:
            problems.append(f'cannot parse {spec!r}: {exc}')
            continue
        specs = list(req.specifier)
        if len(specs) != 1 or specs[0].operator != '==' or '*' in specs[0].version:
            problems.append(f'{req.name}: not pinned to one exact version (==)')
            continue
        hashes = [o for o in options if HASH.match(o)]
        other = [o for o in options if not HASH.match(o)]
        if other:
            problems.append(f'{req.name}: unexpected option(s) {" ".join(other)[:80]}')
        if not hashes:
            problems.append(f'{req.name}: no sha256 hash')
        name = canonicalize_name(req.name)
        if name in pins:
            problems.append(f'{req.name}: listed twice')
        pins[name] = (specs[0].version, hashes)
    if not pins and not problems:
        problems.append('the lock lists no packages')
    if problems:
        raise LockError('\n'.join(problems))
    return pins


def requirement_problems(requirements_text, pins, source='requirements.txt'):
    """Requirements of the requirements file that the lock does not satisfy."""
    problems = []
    for raw in requirements_text.splitlines():
        line = raw.split(' #', 1)[0].strip()
        if not line or line.startswith('#') or line.startswith('-'):
            continue
        try:
            req = Requirement(line)
        except InvalidRequirement as exc:
            problems.append(f'{source}: cannot parse {line!r}: {exc}')
            continue
        if req.marker is not None and not req.marker.evaluate():
            continue
        pin = pins.get(canonicalize_name(req.name))
        if pin is None:
            problems.append(f'{req.name} is in {source} but not in the lock')
            continue
        try:
            ok = not req.specifier or req.specifier.contains(Version(pin[0]), prereleases=True)
        except InvalidVersion:
            ok = False
        if not ok:
            problems.append(f'{req.name}: the lock pins {pin[0]}, {source} asks for {req.specifier}')
    return problems


def check(lock_path: Path, requirements_path: Path, core_lock_path: Path | None = None):
    """[] when the lock is usable, else the problems.

    With core_lock_path the lock is an optional set locked on top of the core lock: it may not repeat a package
    the core lock pins, and its requirements are checked against both locks together."""
    if not lock_path.is_file():
        return [f'{lock_path.name} is missing: dependencies are only installed from the hash-locked file']
    try:
        pins = parse_lock(lock_path.read_text(encoding='utf-8'))
    except LockError as exc:
        return str(exc).splitlines()
    if not requirements_path.is_file():
        return [f'{requirements_path.name} is missing']
    problems = []
    if core_lock_path is not None:
        if not core_lock_path.is_file():
            return [f'{core_lock_path.name} is missing: {lock_path.name} is installed together with it']
        try:
            core = parse_lock(core_lock_path.read_text(encoding='utf-8'))
        except LockError as exc:
            return [f'{core_lock_path.name}: {p}' for p in str(exc).splitlines()]
        for name in sorted(set(pins) & set(core)):
            problems.append(f'{name}: already pinned by {core_lock_path.name}; an optional lock lists only the '
                            f'packages the core lock does not (regenerate it)')
        pins = {**core, **pins}
    return problems + requirement_problems(requirements_path.read_text(encoding='utf-8'), pins,
                                           requirements_path.name)


def check_build(lock_path: Path, requirements_path: Path, core_lock_path: Path):
    """[] when the build-dependency lock is usable: hash-pinned, satisfies its requirements file and agrees with
    the core lock on every package both pin."""
    problems = check(lock_path, requirements_path)
    if problems:
        return problems
    pins = parse_lock(lock_path.read_text(encoding='utf-8'))
    try:
        core = parse_lock(core_lock_path.read_text(encoding='utf-8'))
    except (OSError, LockError):
        return []   # reported for the core lock itself
    return [f'{name}: {lock_path.name} pins {pins[name][0]}, {core_lock_path.name} pins {core[name][0]}'
            for name in sorted(set(pins) & set(core)) if pins[name][0] != core[name][0]]


def check_all(root: Path = ROOT):
    """The core lock and every optional lock of the repository: {lock name: problems}."""
    core_lock = root / CORE[0]
    out = {CORE[0]: check(core_lock, root / CORE[1])}
    for lock, reqs in OPTIONAL:
        out[lock] = check(root / lock, root / reqs, core_lock)
    out[BUILD[0]] = check_build(root / BUILD[0], root / BUILD[1], core_lock)
    return out


def _report(lock_name, requirements_name, problems):
    if problems:
        print(f'ERROR: {lock_name} cannot be used; nothing was installed.', file=sys.stderr)
        for p in problems:
            print(f'  - {p}', file=sys.stderr)
        print('Regenerate it with scripts/lock_requirements.sh (see the header of requirements-lock.txt).',
              file=sys.stderr)
        return 1
    print(f'{lock_name}: every package is pinned with hashes and satisfies {requirements_name}.')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--lock', help='one lock to check (default: the core lock and every optional lock)')
    ap.add_argument('--requirements', default=None, help='its requirements file (default: requirements.txt)')
    ap.add_argument('--core-lock', default=None,
                    help='check --lock as an optional set installed together with this core lock')
    args = ap.parse_args(argv)
    if args.lock is None:
        if args.requirements or args.core_lock:
            ap.error('--requirements and --core-lock need --lock')
        reqs = dict([CORE, *OPTIONAL, BUILD])
        return max(_report(lock, reqs[lock], problems) for lock, problems in check_all().items())
    requirements = Path(args.requirements or ROOT / 'requirements.txt')
    core = Path(args.core_lock) if args.core_lock else None
    return _report(Path(args.lock).name, requirements.name, check(Path(args.lock), requirements, core))


if __name__ == '__main__':
    sys.exit(main())
