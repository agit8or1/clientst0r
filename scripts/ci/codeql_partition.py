#!/usr/bin/env python3
"""Check that the Python CodeQL parts are exactly the default code-scanning suite (117.164).

codeql.yml analyses Python in slices (.github/codeql/python-part-*.qls) and merges them into one
/language:python result. That result is only a full scan when the slices together select every
query of the default suite once: none missing (a silently narrower scan) and none repeated
(duplicate alerts). This resolves the default suite and each part with the CodeQL CLI the
analysis used and exits 1 on any difference.

Usage: codeql_partition.py --codeql /path/to/codeql
"""
import argparse
import subprocess  # nosec B404 -- runs the CodeQL CLI given on the command line, no shell
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUITE = 'codeql/python-queries:codeql-suites/python-code-scanning.qls'
PARTS = sorted((ROOT / '.github' / 'codeql').glob('python-part-*.qls'))


def resolve(codeql, suite):
    out = subprocess.run([codeql, 'resolve', 'queries', '--format=text', str(suite)],
                         check=True, capture_output=True, text=True, cwd=ROOT).stdout
    return [line.strip() for line in out.splitlines() if line.strip().endswith('.ql')]


def problems(full, parts):
    """full: query paths of the default suite; parts: {name: [query paths]}. Returns the problems."""
    found = []
    seen = Counter(q for queries in parts.values() for q in queries)
    for name, queries in parts.items():
        if not queries:
            found.append(f'{name} selects no query')
    found += [f'missing from every part: {q}' for q in sorted(set(full) - set(seen))]
    found += [f'not in the default suite: {q}' for q in sorted(set(seen) - set(full))]
    found += [f'in {n} parts: {q}' for q, n in sorted(seen.items()) if n > 1]
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--codeql', required=True)
    args = ap.parse_args(argv)
    if len(PARTS) < 2:
        print(f'::error::expected the Python part suites in .github/codeql, found {len(PARTS)}')
        return 1
    full = resolve(args.codeql, SUITE)
    parts = {p.name: resolve(args.codeql, p) for p in PARTS}
    found = problems(full, parts)
    for p in found:
        print(f'::error::CodeQL Python parts: {p}')
    if not found:
        sizes = ', '.join(f'{n} {len(q)}' for n, q in parts.items())
        print(f'CodeQL Python parts are exactly the default suite: {len(full)} queries ({sizes}).')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
