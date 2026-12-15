#!/usr/bin/env python3
"""Split the Django test modules into N shards for CI (tests-mariadb.yml).

Finds the same modules `manage.py test` discovers with its default pattern
(test*.py inside importable packages), then assigns whole modules to shards,
largest first, each to the currently lightest shard (file size is the cost
estimate). Every module lands in exactly one shard, and the assignment only
depends on the files, so a shard is reproducible locally:

    python3 scripts/ci/test_shards.py --shards 4 --shard 0
"""
import argparse
import fnmatch
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {'.git', 'venv', 'node_modules', 'static', 'staticfiles', 'media', 'mobile', 'mobile-app',
             'local_apps', '__pycache__', 'scripts', 'docs', 'templates'}


def modules(root=ROOT):
    """Dotted names of test modules Django's discovery would load."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.'))
        if rel == Path('.'):
            continue
        # Only importable packages are discovered (every level has __init__.py).
        parts = rel.parts
        if not all((root.joinpath(*parts[:i + 1]) / '__init__.py').is_file() for i in range(len(parts))):
            dirnames[:] = []
            continue
        for name in sorted(filenames):
            if fnmatch.fnmatch(name, 'test*.py'):
                found.append(('.'.join(parts + (name[:-3],)), (Path(dirpath) / name).stat().st_size))
    return found


def shard(items, count):
    buckets = [[0, []] for _ in range(count)]
    for label, cost in sorted(items, key=lambda x: (-x[1], x[0])):
        lightest = min(range(count), key=lambda i: (buckets[i][0], i))
        buckets[lightest][0] += cost
        buckets[lightest][1].append(label)
    return [sorted(labels) for _, labels in buckets]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--shards', type=int, required=True)
    parser.add_argument('--shard', type=int, required=True)
    args = parser.parse_args(argv)
    if not 0 <= args.shard < args.shards:
        parser.error('--shard must be between 0 and --shards - 1')
    labels = shard(modules(), args.shards)[args.shard]
    if not labels:
        print('no test modules found', file=sys.stderr)
        return 1
    print(' '.join(labels))
    return 0


if __name__ == '__main__':
    sys.exit(main())
