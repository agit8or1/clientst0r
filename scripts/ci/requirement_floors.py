#!/usr/bin/env python3
"""Write each requirement pinned at its lowest permitted version.

    python scripts/ci/requirement_floors.py requirements.txt [...] > floors.txt
    pip-audit -r floors.txt --no-deps --disable-pip

`pip install -r` keeps any installed version that satisfies a requirement, so
an existing installation can stay on the oldest version a range allows. A
clean audit of what CI resolves today says nothing about that version; this
audits the floors themselves. `>=X` and `~=X` give X, `==X` gives X, `==X.*`
gives X.0; a requirement without a lower bound is listed on stderr (it should
get one) and skipped.
"""
import re
import sys
from pathlib import Path

from packaging.requirements import Requirement


def floor(req):
    lows = []
    for spec in req.specifier:
        if spec.operator in ('>=', '~=', '==', '==='):
            v = spec.version
            if v.endswith('.*'):
                v = v[:-2] + '.0'
            lows.append(v)
    if not lows:
        return None
    from packaging.version import Version
    return str(max(Version(v) for v in lows))


def main(argv):
    missing = []
    for path in argv:
        for raw in Path(path).read_text().splitlines():
            line = raw.split(' #', 1)[0].strip()
            if not line or line.startswith(('#', '-')):
                continue
            req = Requirement(line)
            if req.marker is not None and not req.marker.evaluate():
                continue
            low = floor(req)
            if low is None:
                missing.append(f'{path}: {req.name}')
                continue
            print(f'{re.sub(r"[^A-Za-z0-9._-]", "", req.name)}=={low}')
    for m in missing:
        print(f'no lower bound: {m}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
