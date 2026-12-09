#!/usr/bin/env python3
"""Check that the installed packages satisfy the requirement files.

    python scripts/verify_requirements.py requirements.txt [more.txt ...] [--json]

`pip install -r` does upgrade a package whose installed version is below a
raised floor, but a failed or skipped install leaves the old version in place
and the app would start on it. The update scripts run this right after the
install and roll back when anything is missing or outside its specifier.

Exit 0 when every applicable requirement is satisfied, 1 otherwise, 2 on a
usage error. Lines with an environment marker that does not apply here, and
options (-r, -c, --index-url ...), are skipped. Nothing is installed.
"""
import json
import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement


def read_requirements(path):
    out = []
    for raw in Path(path).read_text().splitlines():
        line = raw.split(' #', 1)[0].strip()
        if not line or line.startswith('#') or line.startswith('-'):
            continue
        try:
            out.append(Requirement(line))
        except InvalidRequirement as exc:
            raise SystemExit(f'{path}: cannot parse {line!r}: {exc}')
    return out


def check(requirements, version_of=None):
    """[(requirement, installed version or None, problem or None)] for each
    applicable requirement. `version_of(name)` returns the installed version
    or raises metadata.PackageNotFoundError (injectable for tests)."""
    version_of = version_of or metadata.version
    results = []
    for req in requirements:
        if req.marker is not None and not req.marker.evaluate():
            continue
        try:
            installed = version_of(req.name)
        except metadata.PackageNotFoundError:
            results.append((req, None, 'not installed'))
            continue
        if req.specifier and not req.specifier.contains(installed, prereleases=True):
            results.append((req, installed, f'installed {installed} does not satisfy {req.specifier}'))
        else:
            results.append((req, installed, None))
    return results


def main(argv):
    as_json = '--json' in argv
    files = [a for a in argv if a != '--json']
    if not files:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    rows = []
    for path in files:
        for req, installed, problem in check(read_requirements(path)):
            rows.append({'file': path, 'name': req.name, 'specifier': str(req.specifier),
                         'installed': installed, 'problem': problem})
    bad = [r for r in rows if r['problem']]
    if as_json:
        print(json.dumps({'checked': len(rows), 'unsatisfied': bad, 'packages': rows}, indent=1))
    else:
        for r in bad:
            print(f"UNSATISFIED {r['file']}: {r['name']}{r['specifier']} — {r['problem']}")
        print(f'{len(rows)} requirements checked, {len(bad)} unsatisfied')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
