"""CVE List baseline archive import (119.6).

The incremental CVE List fetcher (feeds.cvelist) covers the 30 days of the
repository's delta log. The history before that comes from an archive the
administrator downloads and places on the server: the CVE Program's daily
release asset (``<date>_all_CVEs_at_midnight.zip``, which holds a nested
``cves.zip``) or any zip with the repository layout
(``cves/<year>/<n>xxx/CVE-<year>-<n>.json``). Nothing is downloaded here and
no customer data is involved: the file is read from the local disk by the
``ti_import_cvelist_baseline`` management command.

Defensive reading (the archive is untrusted input even when an
administrator supplied it):

* only members whose name matches the repository layout are read; the
  archive's paths never reach the filesystem (nothing is extracted except a
  nested ``cves.zip``, written to a private temporary file);
* caps on the archive size, the member count, the declared and the actual
  decompressed total, each member's size and compression ratio, the nesting
  depth (one nested archive) and the number of records per run;
* encrypted members are refused; an unreadable record counts as one failed
  record and never stops the import;
* records are normalized by ``feeds.cvelist.normalize_record`` (the same
  code as the incremental fetcher) and streamed into ``intel.store.ingest``
  in its normal batches, under the CVE List source, so attribution, trust,
  merge and revision rules are those of the source.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass, field

ARCHIVE_MAX_BYTES = 1024 * 1024 * 1024            # the archive file itself
NESTED_MAX_BYTES = 1024 * 1024 * 1024             # an inner cves.zip
MAX_DECOMPRESSED = 8 * 1024 * 1024 * 1024         # every JSON member together
MAX_MEMBERS = 600000
RECORD_MAX_BYTES = 4 * 1024 * 1024
MAX_RATIO = 200.0
MAX_ERRORS = 20
CHUNK = 1024 * 1024
MEMBER_RE = re.compile(r'(?:^|/)cves/(\d{4})/(\d{1,6})xxx/(CVE-\d{4}-\d{4,9})\.json$')
NESTED_RE = re.compile(r'(?:^|/)cves\.zip$')


class BaselineError(ValueError):
    """The archive as a whole is refused (nothing imported)."""


@dataclass
class BaselineResult:
    members_seen: int = 0
    records_read: int = 0
    failed: int = 0
    skipped: int = 0            # members outside the repository layout
    truncated: bool = False     # stopped at max_records
    errors: list = field(default_factory=list)

    def error(self, msg):
        self.failed += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(msg[:300])


def _check_infos(infos, *, max_members, max_total):
    if len(infos) > max_members:
        raise BaselineError(f'The archive has more than {max_members} members.')
    if sum(i.file_size for i in infos) > max_total:
        raise BaselineError('The archive expands beyond the allowed size.')
    for info in infos:
        if info.flag_bits & 0x1:
            raise BaselineError('Encrypted archive members are not supported.')


def _read_member(archive, info, *, max_bytes=RECORD_MAX_BYTES, max_ratio=MAX_RATIO):
    """The member's bytes, refusing one larger than `max_bytes` or expanding
    beyond `max_ratio` times its compressed size (the header can lie, so the
    actual bytes are counted)."""
    if info.file_size > max_bytes:
        raise ValueError('record too large')
    limit = min(max_bytes, max(info.compress_size, 1) * max_ratio)
    with archive.open(info) as fh:
        body = fh.read(int(limit) + 1)
    if len(body) > limit:
        raise ValueError('record expands beyond the allowed size')
    return body


def _extract_nested(archive, info, directory, *, max_bytes=NESTED_MAX_BYTES, max_ratio=MAX_RATIO):
    if info.file_size > max_bytes:
        raise BaselineError('The nested cves.zip is larger than allowed.')
    limit = min(max_bytes, max(info.compress_size, 1) * max_ratio)
    fd, path = tempfile.mkstemp(prefix='cvelist-', suffix='.zip', dir=directory)
    size = 0
    with os.fdopen(fd, 'wb') as out, archive.open(info) as fin:
        while True:
            chunk = fin.read(CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise BaselineError('The nested cves.zip expands beyond the allowed size.')
            out.write(chunk)
    return path


def _open_zip(path):
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise BaselineError(f'Not a readable zip archive: {type(exc).__name__}') from None


def _parse_member(archive, info, name, total, max_total, result):
    """(record or None, running decompressed total) of one archive member; failures are counted on `result`."""
    from .cvelist import normalize_record
    try:
        body = _read_member(archive, info)
        total += len(body)
        if total > max_total:
            raise BaselineError('The archive expands beyond the allowed size.')
        doc = json.loads(body.decode('utf-8'))
        record = normalize_record(doc)
    except BaselineError:
        raise
    except (ValueError, UnicodeDecodeError, RecursionError, TypeError, AttributeError,
            KeyError, zipfile.BadZipFile) as exc:
        result.error(f'{name}: {type(exc).__name__}: {str(exc)[:150]}')
        return None, total
    if record.source_record_id != name:
        result.error(f'{name}: the file name and the record id differ')
        return None, total
    return record, total


def _member_records(archive, members, result, max_records, max_total):
    """Yield the records of `members`; the generator's return value is True when max_records stopped it."""
    total = 0
    for info in members:
        result.members_seen += 1
        match = MEMBER_RE.search(info.filename)
        if not match:
            result.skipped += 1
            continue
        if max_records is not None and result.records_read >= max_records:
            result.truncated = True
            return True
        record, total = _parse_member(archive, info, match.group(3), total, max_total, result)
        if record is None:
            continue
        result.records_read += 1
        yield record
    return False


def _checked_members(archive, outer, max_members, max_total):
    members = [i for i in archive.infolist() if not i.is_dir()]
    if archive is not outer:
        _check_infos(members, max_members=max_members, max_total=max_total)
    return members


def _check_size(path, archive_max_bytes):
    try:
        size = os.path.getsize(path)
    except OSError:
        raise BaselineError('The archive file cannot be read.') from None
    if size > archive_max_bytes:
        raise BaselineError('The archive file is larger than allowed.')


def _archives_to_read(outer, infos, tmp):
    """The archive holding the CVE members: `outer`, or the single nested cves.zip opened from it."""
    nested = [i for i in infos if NESTED_RE.search(i.filename)]
    if nested and not any(MEMBER_RE.search(i.filename) for i in infos):
        if len(nested) > 1:
            raise BaselineError('The archive holds more than one nested cves.zip.')
        return [_open_zip(_extract_nested(outer, nested[0], tmp))]
    return [outer]


def iter_records(path, result, *, max_records=None, max_members=None, max_total=None, archive_max_bytes=None):
    """Yield one FeedRecord per readable CVE JSON 5 record of the archive at
    `path`; failures and skips are counted on `result`. BaselineError when
    the archive as a whole is refused (raised before the first record, or
    while opening a nested archive)."""
    max_members = MAX_MEMBERS if max_members is None else max_members
    max_total = MAX_DECOMPRESSED if max_total is None else max_total
    archive_max_bytes = ARCHIVE_MAX_BYTES if archive_max_bytes is None else archive_max_bytes
    _check_size(path, archive_max_bytes)
    with tempfile.TemporaryDirectory(prefix='cvelist-baseline-') as tmp:
        os.chmod(tmp, 0o700)
        outer = _open_zip(path)
        with outer:
            infos = [i for i in outer.infolist() if not i.is_dir()]
            _check_infos(infos, max_members=max_members, max_total=max_total)
            for archive in _archives_to_read(outer, infos, tmp):
                with archive:
                    members = _checked_members(archive, outer, max_members, max_total)
                    if (yield from _member_records(archive, members, result, max_records, max_total)):
                        return


def import_archive(source, path, *, user=None, max_records=None, dry_run=False):
    """Import the archive into `source` (the CVE List IntelSource). Returns
    (BaselineResult, IngestResult or None for a dry run). Records one
    IntelFetchRun (trigger backfill) with the counts; the source checkpoint
    is left alone, so the delta-log fetcher continues where it was."""
    from django.utils import timezone

    from ..intel.store import ingest
    from ..models import IntelFetchRun
    result = BaselineResult()
    if dry_run:
        for _rec in iter_records(path, result, max_records=max_records):
            pass
        return result, None
    now = timezone.now()
    run = IntelFetchRun.objects.create(source=source, trigger='backfill', started_by=user, started_at=now,
                                       checkpoint_before=dict(source.checkpoint or {}))
    try:
        stored = ingest(source, iter_records(path, result, max_records=max_records), fetch_run=run, now=now)
    except BaselineError as exc:
        run.ok, run.error, run.finished_at = False, f'baseline refused: {exc}'[:2000], timezone.now()
        run.checkpoint_after = run.checkpoint_before
        run.save()
        raise
    errors = result.errors + list(stored.errors)
    run.ok = stored.ok
    run.records_in = result.records_read
    run.records_new, run.records_updated = stored.new, stored.updated
    run.records_failed = result.failed + stored.failed
    run.error = ('; '.join(([stored.error] if stored.error else []) + errors[:10]))[:2000]
    run.checkpoint_after = run.checkpoint_before
    run.finished_at = timezone.now()
    run.save()
    source.imported_count += stored.new
    source.updated_count += stored.updated
    source.failed_count += run.records_failed
    source.save(update_fields=['imported_count', 'updated_count', 'failed_count', 'updated_at'])
    return result, stored
