"""Remove authenticator (TOTP) seeds that old versions wrote to log files.

Up to v3.17.606 ``Password.generate_otp()`` logged the ``otpauth://`` URI of
entries imported from Bitwarden before v3.4.3, and the first and last four
characters of every other seed; up to v3.17.890 a malformed seed's invalid
characters were logged too. The lines stay in vault.log and its rotated copies
until they are removed.

Plain files are overwritten in place with asterisks of the same length, so a
running process that has the file open keeps appending to it and no line is
lost. Compressed copies are rewritten next to the original and swapped in.
Nothing here returns or prints a logged value: only counts and entry ids.
"""
import gzip
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Each group is a part of the line that is overwritten.
_FULL = re.compile(rb'Full URI: ([^\r\n]+)')
_PARTIAL = (
    re.compile(rb'starts_with=([^\r\n]*?)\.\.\., ends_with=\.\.\.([^\r\n]*)'),
    re.compile(rb'Secret contains invalid base32 characters: ([^\r\n]+)'),
)
_ENTRY = re.compile(rb'Password (\d+): ')


@dataclass
class ScrubResult:
    lines: int = 0
    full_ids: set = field(default_factory=set)     # the whole seed was logged
    partial_ids: set = field(default_factory=set)  # some characters of it were


def _spans(line):
    """(start, end, whole seed?) of every logged seed part still in `line`."""
    found = [(m.span(1), True) for m in _FULL.finditer(line)]
    for pattern in _PARTIAL:
        for m in pattern.finditer(line):
            found += [(m.span(i), False) for i in range(1, pattern.groups + 1)]
    return [(start, end, full) for (start, end), full in found if line[start:end].strip(b'*')]


def _scan_line(line, result):
    spans = _spans(line)
    if spans:
        result.lines += 1
        entry = _ENTRY.search(line)
        if entry:
            whole = any(full for _s, _e, full in spans)
            (result.full_ids if whole else result.partial_ids).add(int(entry.group(1)))
    return spans


def _scrub_plain(path, apply):
    result = ScrubResult()
    with open(path, 'r+b' if apply else 'rb') as fh:
        edits, offset = [], 0
        for line in fh:
            edits += [(offset + start, end - start) for start, end, _full in _scan_line(line, result)]
            offset += len(line)
        if apply:
            for start, length in edits:
                fh.seek(start)
                fh.write(b'*' * length)
            fh.flush()
            os.fsync(fh.fileno())
    return result


def _masked(line, spans):
    out = bytearray(line)
    for start, end, _full in spans:
        out[start:end] = b'*' * (end - start)
    return bytes(out)


def _scrub_gzip(path, apply):
    result = ScrubResult()
    with gzip.open(path, 'rb') as src:
        for line in src:
            _scan_line(line, result)
    if not (apply and result.lines):
        return result
    info = os.stat(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.scrub-')
    try:
        with os.fdopen(fd, 'wb') as raw, gzip.open(path, 'rb') as src:
            with gzip.GzipFile(filename='', fileobj=raw, mode='wb') as dst:
                for line in src:
                    dst.write(_masked(line, _spans(line)))
            raw.flush()
            os.fsync(raw.fileno())
        os.chmod(tmp, info.st_mode & 0o640)
        if (info.st_uid, info.st_gid) != (os.geteuid(), os.getegid()):
            os.chown(tmp, info.st_uid, info.st_gid)
        os.utime(tmp, ns=(info.st_atime_ns, info.st_mtime_ns))  # retention rules go by age
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    return result


def log_files(paths):
    """The log files under `paths` (files, or directories searched for *.log
    and their rotated copies). Links are not followed."""
    files = set()
    for path in map(Path, paths):
        candidates = [p for p in path.iterdir() if '.log' in p.name] if path.is_dir() else [path]
        files.update(p for p in candidates if p.is_file() and not p.is_symlink())
    return sorted(files)


def scrub_file(path, apply=False):
    """Find (and with `apply` overwrite) the logged seeds in one file."""
    path = Path(path)
    return (_scrub_gzip if path.suffix == '.gz' else _scrub_plain)(path, apply)
