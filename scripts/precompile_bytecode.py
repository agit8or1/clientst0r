#!/usr/bin/env python3
"""Pre-compile the bytecode of the project's packages before the graceful
reload, so reloaded workers boot warm (deploy/update_instructions.sh, Step 5).

`python -m compileall -j 0 DIR1 DIR2 ...` starts a fresh process pool for
every directory argument: with ~55 package directories that cost 6-10 s even
when nothing needed compiling. This compiles every file of all the given
directories through ONE pool (roadmap 51.157): about 1 s on the same tree.

Exit status 0 when every file compiled, 1 otherwise (a syntax error), like
compileall.
"""
import compileall
import functools
import os
import sys
from concurrent.futures import ProcessPoolExecutor


def source_files(dirs):
    files = []
    for d in dirs:
        for root, subdirs, names in os.walk(d):
            subdirs[:] = sorted(x for x in subdirs if x != '__pycache__')
            files.extend(os.path.join(root, n) for n in sorted(names) if n.endswith('.py'))
    return files


def main(argv):
    files = source_files(argv)
    if not files:
        return 0
    workers = max(1, min(32, os.cpu_count() or 1))
    compile_one = functools.partial(compileall.compile_file, quiet=1)
    if workers == 1:
        results = list(map(compile_one, files))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(compile_one, files, chunksize=32))
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
