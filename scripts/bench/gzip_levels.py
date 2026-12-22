"""Measure tar.gz levels on backup content (roadmap 59.21).

The off-host and ``manage.py backup`` archives are a tar.gz. This times the same
stream (``tarfile`` mode ``w|gz``, 1 MiB buffer) at several gzip levels over the
given files or directories and reports seconds, output size and throughput, so
the level is chosen from numbers. The output goes to a counting sink: nothing
is written to disk, and the inputs are only read.

    python scripts/bench/gzip_levels.py --label database DB.sqlite3 --label uploads MEDIA_DIR \\
        [--levels 1,3,6,9] [--json OUT.json]

Each input is measured on its own (a database and already-compressed uploads behave very differently); the total
row adds them up, which is what one archive of all of them costs (gzip keeps no state across members that matters at
these sizes: its window is 32 KB).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import platform
import tarfile
import time


class _Count:
    def __init__(self):
        self.n = 0

    def write(self, b):
        self.n += len(b)
        return len(b)

    def flush(self):
        pass


def _files(path):
    p = pathlib.Path(path)
    if p.is_file():
        return [p]
    return sorted(x for x in p.rglob('*') if x.is_file() and not x.is_symlink())


def measure(paths, level):
    sink = _Count()
    raw = 0
    t0 = time.perf_counter()
    with tarfile.open(fileobj=sink, mode='w|gz', compresslevel=level, bufsize=1 << 20) as tar:
        for f in paths:
            raw += f.stat().st_size
            tar.add(str(f), arcname=f.name, recursive=False)
    s = time.perf_counter() - t0
    return {'level': level, 'seconds': round(s, 2), 'input_bytes': raw, 'output_bytes': sink.n,
            'ratio': round(sink.n / raw, 4) if raw else None, 'mb_per_s': round(raw / 1e6 / s, 1) if s else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--label', nargs=2, action='append', metavar=('NAME', 'PATH'), required=True)
    ap.add_argument('--levels', default='1,3,6,9')
    ap.add_argument('--json')
    args = ap.parse_args(argv)
    levels = [int(x) for x in args.levels.split(',')]
    groups = {name: _files(path) for name, path in args.label}
    out = {'python': platform.python_version(), 'cpu_count': os.cpu_count(), 'results': {}}
    for name, files in groups.items():
        out['results'][name] = []
        for lv in levels:
            r = measure(files, lv)
            out['results'][name].append(r)
            print(f'{name:10} level {lv}: {r["seconds"]:7.2f} s  {r["input_bytes"] / 1e6:9.1f} MB -> '
                  f'{r["output_bytes"] / 1e6:9.1f} MB ({r["ratio"]})  {r["mb_per_s"]} MB/s', flush=True)
    out['results']['total'] = [
        {'level': lv, 'seconds': round(sum(r[i]['seconds'] for r in out['results'].values()), 2),
         'input_bytes': sum(r[i]['input_bytes'] for r in out['results'].values()),
         'output_bytes': sum(r[i]['output_bytes'] for r in out['results'].values())}
        for i, lv in enumerate(levels)]
    for r in out['results']['total']:
        print(f'{"total":10} level {r["level"]}: {r["seconds"]:7.2f} s  {r["input_bytes"] / 1e6:9.1f} MB -> '
              f'{r["output_bytes"] / 1e6:9.1f} MB', flush=True)
    out['load_average'] = [round(x, 2) for x in os.getloadavg()]
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(out, indent=1) + '\n')
    return out


if __name__ == '__main__':
    main()
