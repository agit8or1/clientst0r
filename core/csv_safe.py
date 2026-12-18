"""CSV exports that a spreadsheet cannot run as formulas.

A cell whose text starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage
return is read by Excel, LibreOffice and Google Sheets as a formula
(``=HYPERLINK(...)``, ``=cmd|' /C calc'!A0``, ``@SUM(...)``). Exports carry
text other people typed — ticket subjects, client names, notes — so such a
cell is written with a leading ``'``, which spreadsheets show as text and
hide (OWASP "CSV Injection").

Numbers are left alone: ints, floats and Decimals are not text, and a string
that is just a number (``-12.50``) is written unchanged so amounts stay
numeric.

Use ``csv_safe.writer(f)`` / ``csv_safe.DictWriter(f, fieldnames)`` in place of
``csv.writer`` / ``csv.DictWriter`` for anything a person downloads.
"""
import csv
import re

FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')
_NUMBER = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?')


def safe_cell(value):
    """Return `value`, with a leading ``'`` if it is text a spreadsheet would run."""
    if not isinstance(value, str) or not value.startswith(FORMULA_PREFIXES):
        return value
    if _NUMBER.fullmatch(value):
        return value
    return "'" + value


def safe_row(row):
    return [safe_cell(v) for v in row]


class _Writer:
    def __init__(self, inner):
        self._w = inner

    def writerow(self, row):
        return self._w.writerow(safe_row(row))

    def writerows(self, rows):
        for row in rows:
            self.writerow(row)

    @property
    def dialect(self):
        return self._w.dialect


def writer(f, *args, **kwargs):
    """Like ``csv.writer``; every cell goes through ``safe_cell``."""
    return _Writer(csv.writer(f, *args, **kwargs))  # nosemgrep: python.django.security.injection.csv-writer-injection.csv-writer-injection -- every cell goes through safe_cell


class DictWriter(csv.DictWriter):
    """Like ``csv.DictWriter``; every value goes through ``safe_cell``.
    The header row (field names) is code, not user data, and is written as is."""

    def writerow(self, rowdict):
        return super().writerow({k: safe_cell(v) for k, v in rowdict.items()})

    def writerows(self, rowdicts):
        for r in rowdicts:
            self.writerow(r)


class _Echo:
    """A file whose write() hands the line back, so a csv writer produces
    one CSV line per writerow() call instead of filling a buffer."""

    def write(self, value):
        return value


def iter_rows(queryset, limit, chunk_size=500):
    """The rows of ``queryset[:limit]`` (every row when `limit` is None) in its order, holding one chunk of rows
    in memory at a time on every database (153.82).

    ``QuerySet.iterator(chunk_size=...)`` streams on SQLite and PostgreSQL, but
    MySQL/MariaDB drivers load the whole result set into client memory (Django's
    documentation), so a "streamed" export there still held every row (measured
    on CI MariaDB: 1,000 audit rows 0.6 MB, 4,000 rows 2.5 MB). This reads the
    ordered primary keys first (one integer column), then each chunk by key
    through the same queryset (its filters, customer scope and select_related),
    and yields the rows in the original order: 1 + ceil(n / chunk_size) queries."""
    pks = list(queryset[:limit].values_list('pk', flat=True))
    for start in range(0, len(pks), chunk_size):
        chunk = pks[start:start + chunk_size]
        by_pk = {obj.pk: obj for obj in queryset.filter(pk__in=chunk).order_by()}
        for pk in chunk:
            obj = by_pk.get(pk)
            if obj is not None:       # deleted between the two reads
                yield obj


def streaming_response(rows, filename, *, content_type='text/csv', make_writer=None):
    """A StreamingHttpResponse that writes `rows` (any iterable of rows,
    usually a generator over ``QuerySet.iterator()``) one CSV line at a time,
    so an export never holds the whole file or every row in memory (153.82).

    The bytes are those of ``writer(HttpResponse(...))`` with the same rows:
    same dialect, same line endings, same charset. `make_writer` defaults to
    this module's formula-safe ``writer``; pass ``csv.writer`` only where the
    caller neutralises cells itself."""
    from django.http import StreamingHttpResponse
    w = (make_writer or writer)(_Echo())
    resp = StreamingHttpResponse((w.writerow(row) for row in rows), content_type=content_type)
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp
