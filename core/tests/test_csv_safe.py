"""core.csv_safe: spreadsheet formula escaping for CSV exports (v3.17.695)."""
import csv
import io
from decimal import Decimal

from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

from core import csv_safe


class SafeCellTests(SimpleTestCase):
    def test_formula_prefixes_are_neutralised(self):
        for v in ('=1+1', '+cmd', '-2+3', '@SUM(A1)', '\t=x', '\r=x', '=cmd|\' /C calc\'!A0', '-x'):
            self.assertEqual(csv_safe.safe_cell(v), "'" + v, v)

    def test_plain_text_and_numbers_unchanged(self):
        for v in ('hello', 'a=b', '', ' =x', '-12.50', '+3', '-.5', '1e5', '-1E-3', 42, -7, 1.5,
                  Decimal('-3.10'), None, True):
            self.assertEqual(csv_safe.safe_cell(v), v, repr(v))

    def test_writer_round_trip(self):
        buf = io.StringIO()
        w = csv_safe.writer(buf)
        w.writerow(['=evil()', 'ok', -5, '-5'])
        w.writerows([['@x'], ['y']])
        rows = list(csv.reader(io.StringIO(buf.getvalue())))
        self.assertEqual(rows, [["'=evil()", 'ok', '-5', '-5'], ["'@x"], ['y']])

    def test_dict_writer(self):
        buf = io.StringIO()
        w = csv_safe.DictWriter(buf, fieldnames=['a', 'b'])
        w.writeheader()
        w.writerows([{'a': '+1+1', 'b': 'fine'}])
        rows = list(csv.DictReader(io.StringIO(buf.getvalue())))
        self.assertEqual(rows, [{'a': "'+1+1", 'b': 'fine'}])


class IterRowsTests(TestCase):
    """csv_safe.iter_rows (153.82): an export's rows in the queryset's order,
    one chunk of rows in memory at a time on every database. QuerySet.iterator()
    does not bound memory on MariaDB (the driver loads the whole result), which CI
    showed for the audit log export (0.6 MB at 1,000 rows, 2.5 MB at 4,000)."""

    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        Organization.objects.bulk_create(
            [Organization(name=f'Iter {i:04d}', slug=f'iter-{i:04d}', is_active=bool(i % 3)) for i in range(1205)])

    def _qs(self):
        from core.models import Organization
        return Organization.objects.filter(slug__startswith='iter-', is_active=True).order_by('-name')

    def test_same_rows_and_order_as_the_sliced_queryset(self):
        want = list(self._qs()[:700].values_list('pk', flat=True))
        got = [o.pk for o in csv_safe.iter_rows(self._qs(), 700, chunk_size=128)]
        self.assertEqual(got, want)

    def test_reads_keys_once_then_one_query_per_chunk(self):
        n = self._qs().count()                      # 803 active
        with CaptureQueriesContext(connection) as ctx:
            rows = sum(1 for _ in csv_safe.iter_rows(self._qs(), 5000, chunk_size=300))
        self.assertEqual(rows, n)
        self.assertEqual(len(ctx.captured_queries), 1 + -(-n // 300))
        # the chunk reads carry no ORDER BY and no LIMIT: rows are reordered in Python
        for q in ctx.captured_queries[1:]:
            self.assertNotIn('ORDER BY', q['sql'].upper())

    def test_a_row_deleted_between_the_reads_is_skipped(self):
        from core.models import Organization
        rows = csv_safe.iter_rows(self._qs(), 10, chunk_size=5)
        first = next(rows)                          # reads the keys and the first chunk
        gone = list(self._qs()[:10].values_list('pk', flat=True))[7]   # in the second chunk
        Organization.objects.filter(pk=gone).delete()
        rest = [o.pk for o in rows]
        self.assertNotIn(gone, rest)
        self.assertEqual(len(rest), 8)
        self.assertNotIn(first.pk, rest)
