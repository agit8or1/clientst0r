#!/usr/bin/env python3
"""Refuse a missing or inconsistent dependency lock before anything is installed.

    python3 scripts/check_requirements_lock.py [--lock requirements-lock.txt] [--requirements requirements.txt]

requirements-lock.txt pins every application dependency at one version with its sha256 hashes; the installers
run `pip install --require-hashes -r requirements-lock.txt`, so pip itself refuses a download whose hash is not
listed. This check runs first and fails closed when:

- the lock file is missing or empty;
- an entry is not pinned with `==`, or has no `--hash=sha256:` value, or uses an option other than --hash;
- a package appears twice;
- a requirement of requirements.txt (that applies to this Python) is not in the lock, or the locked version is
  outside its range -- the lock was not regenerated after requirements.txt changed.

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


def requirement_problems(requirements_text, pins):
    """Requirements of requirements.txt that the lock does not satisfy."""
    problems = []
    for raw in requirements_text.splitlines():
        line = raw.split(' #', 1)[0].strip()
        if not line or line.startswith('#') or line.startswith('-'):
            continue
        try:
            req = Requirement(line)
        except InvalidRequirement as exc:
            problems.append(f'requirements.txt: cannot parse {line!r}: {exc}')
            continue
        if req.marker is not None and not req.marker.evaluate():
            continue
        pin = pins.get(canonicalize_name(req.name))
        if pin is None:
            problems.append(f'{req.name} is in requirements.txt but not in the lock')
            continue
        try:
            ok = not req.specifier or req.specifier.contains(Version(pin[0]), prereleases=True)
        except InvalidVersion:
            ok = False
        if not ok:
            problems.append(f'{req.name}: the lock pins {pin[0]}, requirements.txt asks for {req.specifier}')
    return problems


def check(lock_path: Path, requirements_path: Path):
    """[] when the lock is usable, else the problems."""
    if not lock_path.is_file():
        return [f'{lock_path.name} is missing: dependencies are only installed from the hash-locked file']
    try:
        pins = parse_lock(lock_path.read_text(encoding='utf-8'))
    except LockError as exc:
        return str(exc).splitlines()
    if not requirements_path.is_file():
        return [f'{requirements_path.name} is missing']
    return requirement_problems(requirements_path.read_text(encoding='utf-8'), pins)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--lock', default=str(ROOT / 'requirements-lock.txt'))
    ap.add_argument('--requirements', default=str(ROOT / 'requirements.txt'))
    args = ap.parse_args(argv)
    problems = check(Path(args.lock), Path(args.requirements))
    if problems:
        print('ERROR: the dependency lock cannot be used; nothing was installed.', file=sys.stderr)
        for p in problems:
            print(f'  - {p}', file=sys.stderr)
        print('Regenerate it with scripts/lock_requirements.sh (see the header of requirements-lock.txt).',
              file=sys.stderr)
        return 1
    print(f'{Path(args.lock).name}: every package is pinned with hashes and satisfies {Path(args.requirements).name}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
