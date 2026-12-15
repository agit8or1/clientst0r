#!/usr/bin/env python3
"""Print the `pip==X --hash=...` entry of a hash lock (roadmap 117.16).

    python3 scripts/locked_pip_requirement.py requirements-lock.txt > pip-only.txt
    pip install --require-hashes --no-deps -r pip-only.txt

Installers bring pip to the lock's own pinned, hash-checked version before installing the rest, because
PIP_BUILD_CONSTRAINT (the hash-checked build dependencies in requirements-build-lock.txt) needs pip >= 25.3 and a
new virtualenv starts with the older pip its Python bundles. Standard library only. Exit 1 when the lock has no
hash-pinned pip entry.
"""
import re
import sys

ENTRY = re.compile(r'^pip==\S+(?: \\\n\s+--hash=sha256:[0-9a-f]{64})+', re.M)


def entry(text):
    m = ENTRY.search(text)
    return m.group(0) if m else None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print('usage: locked_pip_requirement.py <lock file>', file=sys.stderr)
        return 2
    with open(argv[0], encoding='utf-8') as f:
        found = entry(f.read())
    if not found:
        print(f'{argv[0]}: no hash-pinned pip entry', file=sys.stderr)
        return 1
    print(found)
    return 0


if __name__ == '__main__':
    sys.exit(main())
