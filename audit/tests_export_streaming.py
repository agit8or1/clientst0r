"""153.82: the audit log CSV export is streamed.

* Characterization: the streamed bytes equal those of the previous
  implementation (kept below as the oracle) on the same rows: formula-like
  text, unicode, empty fields, failures, system entries.
* The export is a StreamingHttpResponse whose rows come from the database a
  chunk at a time: the Python memory peak while it is written does not grow
  with the number of rows the way the buffered response did.
* Same rows: customer filter and 5,000-row cap as before.
"""
import tracemalloc
from datetime import timedelta

from django.http import HttpResponse, StreamingHttpResponse
from django.test import TestCase
from django.utils import timezone

from audit import views
from audit.models import AuditLog
from core import csv_safe
from core.models import Organization


def _old_export_csv(logs):
    """export_audit_logs(logs, 'csv') before 153.82 (oracle)."""
    response = HttpResponse(content_type='text/csv')
    writer = csv_safe.writer(response)
    writer.writerow(['Timestamp', 'User', 'Action', 'Object Type', 'Object ID', 'Object', 'IP Address', 'Success',
                     'Details'])
    for log in logs[:5000]:
        writer.writerow([
            log.timestamp.strftime('%Y-%m-%d %H:%M:%S'), log.username or 'System', log.action,
            log.object_type or '', log.object_id or '', log.object_repr or '', log.ip_address or '',
            'Yes' if log.success else 'No', log.description or '',
        ])
    return response


def _rows(org, n, start=0):
    base = timezone.now() - timedelta(days=1)
    objs = []
    for i in range(start, start + n):
        objs.append(AuditLog(
            organization=org, username=['alice', '', '=cmd|calc', 'Zoë'][i % 4], action=['create', 'update',
                                                                                     'delete'][i % 3],
            object_type='psa.Ticket' if i % 5 else '', object_id=i if i % 7 else None,
            object_repr=f'Ticket "{i}", line\nbreak' if i % 2 else '+SUM(A1)', ip_address='10.0.0.1' if i % 3 else None,
            success=bool(i % 4), description=('x' * 200 if i % 9 == 0 else f'détail {i}'),
            timestamp=base + timedelta(seconds=i)))
    AuditLog.objects.bulk_create(objs)


def _body(resp):
    return b''.join(resp.streaming_content) if resp.streaming else resp.content


class AuditCsvStreamingTests(TestCase):

    def setUp(self):
        self.a = Organization.objects.create(name='Stream A', slug='stream-a')
        self.b = Organization.objects.create(name='Stream B', slug='stream-b')
        _rows(self.a, 60)
        _rows(self.b, 5, start=1000)

    def _qs(self, org):
        return AuditLog.objects.filter(organization=org).order_by('-timestamp')

    def test_bytes_identical_to_the_previous_export(self):
        new = views.export_audit_logs(self._qs(self.a), 'csv')
        self.assertIsInstance(new, StreamingHttpResponse)
        self.assertEqual(new['Content-Type'], 'text/csv')
        self.assertIn('attachment; filename="audit_logs_', new['Content-Disposition'])
        self.assertEqual(_body(new), _old_export_csv(self._qs(self.a)).content)

    def test_only_the_customers_rows(self):
        body = _body(views.export_audit_logs(self._qs(self.b), 'csv')).decode()
        self.assertEqual(body.count('\r\n'), 6)   # header + 5

    def test_cap_kept(self):
        _rows(self.a, 5000, start=2000)
        body = _body(views.export_audit_logs(self._qs(self.a), 'csv'))
        self.assertEqual(body.count(b'\r\n'), 5001)

    def test_memory_does_not_grow_with_rows(self):
        """Peak Python allocation while the response is produced and read, at
        1,000 and 4,000 rows: the buffered export held every line (and every
        row object), so its peak grew about fourfold (measured 4.9x for 5x the
        rows); the stream's grows far less (2.6x for 5x)."""
        org = Organization.objects.create(name='Stream M', slug='stream-m')
        org2 = Organization.objects.create(name='Stream N', slug='stream-n')
        _rows(org, 1000, start=10000)
        _rows(org2, 4000, start=20000)

        def peak(qs):
            tracemalloc.start()
            try:
                for _chunk in views.export_audit_logs(qs, 'csv').streaming_content:
                    pass
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        peak(self._qs(org))   # warm-up (query compilation, imports)
        small, large = peak(self._qs(org)), peak(self._qs(org2))
        self.assertLess(large, small * 3, f'1,000 rows {small} B, 4,000 rows {large} B')


def _old_export_json(logs):
    """export_audit_logs(logs, 'json') before 153.86 (oracle)."""
    import json
    data = [{
        'timestamp': log.timestamp.isoformat(), 'user': log.username or 'System', 'action': log.action,
        'object_type': log.object_type or '', 'object_id': log.object_id, 'object_repr': log.object_repr or '',
        'ip_address': log.ip_address or '', 'success': log.success, 'description': log.description or '',
        'user_agent': log.user_agent or '',
    } for log in logs[:5000]]
    return HttpResponse(json.dumps(data, indent=2), content_type='application/json')


class AuditJsonStreamingTests(TestCase):
    """153.86: the JSON export is streamed with the bytes of json.dumps(rows, indent=2)."""

    def setUp(self):
        self.a = Organization.objects.create(name='Json A', slug='json-a')
        _rows(self.a, 40)
        AuditLog.objects.filter(organization=self.a, object_id__isnull=False).update(
            user_agent='Mozilla/5.0 "quoted"\n\tZoë ✓')

    def _qs(self, org):
        return AuditLog.objects.filter(organization=org).order_by('-timestamp')

    def test_bytes_identical_to_the_previous_export(self):
        new = views.export_audit_logs(self._qs(self.a), 'json')
        self.assertIsInstance(new, StreamingHttpResponse)
        self.assertEqual(new['Content-Type'], 'application/json')
        self.assertIn('attachment; filename="audit_logs_', new['Content-Disposition'])
        self.assertEqual(_body(new), _old_export_json(self._qs(self.a)).content)

    def test_empty_and_single(self):
        empty = Organization.objects.create(name='Json E', slug='json-e')
        self.assertEqual(_body(views.export_audit_logs(self._qs(empty), 'json')), b'[]')
        one = Organization.objects.create(name='Json O', slug='json-o')
        _rows(one, 1, start=500)
        self.assertEqual(_body(views.export_audit_logs(self._qs(one), 'json')),
                         _old_export_json(self._qs(one)).content)

    def test_cap_kept(self):
        import json
        _rows(self.a, 5000, start=2000)
        self.assertEqual(len(json.loads(_body(views.export_audit_logs(self._qs(self.a), 'json')))), 5000)
