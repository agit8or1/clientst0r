#!/usr/bin/env python3
"""The files attached to a published release, made from its commit, and their check.

    release_files.py build COMMIT VERSION OUTDIR    source archive, browser extension ZIP, commit.txt
    release_files.py sums OUTDIR                    write SHA256SUMS over everything in the folder
    release_files.py verify OUTDIR                  every file listed, present and unchanged; nothing extra

The same commit always gives the same bytes, so anyone can rebuild and compare. Standard library and git only.
"""
import gzip
import hashlib
import io
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = 'clientst0r-extension'
SUMS = 'SHA256SUMS'
STAMP = (1980, 1, 1, 0, 0, 0)


def archive(commit, prefix='', path=None, root=ROOT):
    args = ['git', '-c', 'core.autocrlf=false', 'archive', '--format=tar', f'--prefix={prefix}', commit]
    return subprocess.run(args + ([path] if path else []), cwd=root, check=True, capture_output=True).stdout


def gzipped(data) -> bytes:
    out = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=out, compresslevel=9, mtime=0) as f:
        f.write(data)
    return out.getvalue()


def zipped(tar_bytes) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for member in sorted((m for m in tar.getmembers() if m.isfile()), key=lambda m: m.name):
            info = zipfile.ZipInfo(member.name, STAMP)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, tar.extractfile(member).read())
    return out.getvalue()


def build(commit, version, folder, root=ROOT):
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise SystemExit('the version must look like 1.2.3')
    full = subprocess.run(['git', 'rev-parse', '--verify', f'{commit}^{{commit}}'], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()
    folder.mkdir(parents=True, exist_ok=True)
    stem = f'clientst0r-{version}'
    (folder / f'{stem}-source.tar.gz').write_bytes(gzipped(archive(full, f'{stem}/', root=root)))
    (folder / f'{stem}-browser-extension.zip').write_bytes(zipped(archive(full, path=EXTENSION, root=root)))
    (folder / 'commit.txt').write_text(full + '\n')


def digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    return sorted(p for p in folder.iterdir() if p.is_file() and p.name != SUMS)


def sums(folder):
    (folder / SUMS).write_text(''.join(f'{digest(p)}  {p.name}\n' for p in files(folder)))


def verify(folder) -> list:
    listed = dict(reversed(line.split('  ', 1)) for line in (folder / SUMS).read_text().splitlines())
    present = {p.name: digest(p) for p in files(folder)}
    return ([f'{n} is missing' for n in sorted(set(listed) - set(present))]
            + [f'{n} is not listed' for n in sorted(set(present) - set(listed))]
            + [f'{n} was changed' for n in sorted(set(listed) & set(present)) if listed[n] != present[n]])


def main(argv) -> int:
    if len(argv) == 4 and argv[0] == 'build':
        build(argv[1], argv[2], Path(argv[3]))
    elif len(argv) == 2 and argv[0] == 'sums':
        sums(Path(argv[1]))
    elif len(argv) == 2 and argv[0] == 'verify':
        found = verify(Path(argv[1]))
        print('\n'.join(found) or 'release files: OK')
        return 1 if found else 0
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
