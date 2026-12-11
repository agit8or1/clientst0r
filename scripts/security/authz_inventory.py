#!/usr/bin/env python3
"""
Regenerate (or check) the machine-readable authorization inventory (117.5):
docs/security/authz-inventory.json, derived from the URL configuration and the
view code by core.authz_inventory.

    python3 scripts/security/authz_inventory.py            # write the file
    python3 scripts/security/authz_inventory.py --check    # exit 1 when stale or failing
    python3 scripts/security/authz_inventory.py --unknown  # list UNKNOWN endpoints

The CI gate is core.tests.security.test_authz_inventory (117.6).
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--unknown', action='store_true')
    parser.add_argument('--review', action='store_true', help='list endpoints whose object check was not detected')
    args = parser.parse_args()
    import logging
    logging.disable(logging.INFO)
    import django
    django.setup()
    from core.authz_inventory.detector import INVENTORY_PATH, build_inventory, render
    inv = build_inventory()
    text = render(inv)
    failures = [e for e in inv['endpoints'] if e['classification'] == 'UNKNOWN']
    if args.unknown:
        for e in failures:
            print(e['route'], e['name'], e['view'], e.get('unrecognized', ''))
    if args.review:
        for e in inv['endpoints']:
            if e.get('review'):
                print(e['route'], e['view'], '|', e['review'], '|', e['permission_notes'][:3])
    print(inv['summary'], file=sys.stderr)
    if args.check:
        current = INVENTORY_PATH.read_text() if INVENTORY_PATH.exists() else ''
        stale = current != text
        if stale:
            print('authz inventory is stale: run python3 scripts/security/authz_inventory.py', file=sys.stderr)
            import difflib
            diff = list(difflib.unified_diff(current.splitlines(), text.splitlines(),
                                             'committed', 'generated', n=0, lineterm=''))
            for line in diff[:40]:
                print(line[:300], file=sys.stderr)
            if len(diff) > 40:
                print(f'... {len(diff) - 40} more diff lines', file=sys.stderr)
        if failures:
            print(f'{len(failures)} endpoint(s) without a recognised authorization requirement', file=sys.stderr)
        if inv['unused_allowlist_entries']:
            print('unused allowlist entries:', inv['unused_allowlist_entries'], file=sys.stderr)
        return 1 if (stale or failures or inv['unused_allowlist_entries']) else 0
    if not (args.unknown or args.review):
        INVENTORY_PATH.write_text(text)
        print(f'wrote {INVENTORY_PATH.relative_to(ROOT)}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
