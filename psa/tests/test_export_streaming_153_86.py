"""153.86: payroll and mileage CSV exports.

* Payroll: the submission totals read every entry; the entries are prefetched,
  so the export makes the same number of queries for 2 or 12 submissions (was
  two per submission). Bytes unchanged (the previous implementation is kept
  below as the oracle).
* Mileage: streamed, rows read in key chunks; bytes equal to the previous
  buffered export on formula-like text, unicode, line breaks, trips without a
  ticket or computed distance.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.http import HttpResponse, StreamingHttpResponse
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core import csv_safe
from core.models import Organization, SystemSetting
from psa.models import (MileageLog, Queue, Ticket, TicketPriority, TicketStatus, TicketTimeEntry, TicketType,
                        TimesheetSubmission)
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


def _body(resp):
    return b''.join(resp.streaming_content) if resp.streaming else resp.content


def _old_payroll_csv(qs, start, end):
    """timesheet_payroll_export's response before 153.86 (oracle)."""
    resp = HttpResponse(content_type='text/csv')
    w = csv_safe.writer(resp)
    w.writerow(['Username', 'Email', 'Period start', 'Period end', 'Total minutes', 'Billable minutes',
                'Approved at', 'Approved by'])
    for sub in qs:
        w.writerow([sub.user.username, sub.user.email or '', sub.period_start.isoformat(),
                    sub.period_end.isoformat(), sub.total_minutes, sub.total_billable_minutes,
                    sub.decided_at.isoformat() if sub.decided_at else '',
                    sub.decided_by.username if sub.decided_by_id else ''])
    return resp.content


def _old_mileage_csv(qs):
    """mileage_report ?format=csv before 153.86 (oracle)."""
    resp = HttpResponse(content_type='text/csv')
    w = csv_safe.writer(resp)
    w.writerow(['Date', 'Technician', 'Customer', 'Ticket', 'Miles', 'Automatic', 'Computed miles',
                'Purpose', 'Notes'])
    for log in qs.order_by('trip_date', 'pk'):
        w.writerow([log.trip_date.isoformat(), getattr(log.technician, 'username', ''), log.organization.name,
                    getattr(log.ticket, 'ticket_number', ''), log.miles, 'yes' if log.is_auto else 'no',
                    log.computed_miles if log.computed_miles is not None else '', log.purpose, log.notes])
    return resp.content


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExportTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.org = Organization.objects.create(name='Zoë =Export Co', slug='export-15386')
        cls.su = User.objects.create_superuser('exp-root', 'root@x.com', 'pw')
        cls.ticket = Ticket.objects.create(
            organization=cls.org, subject='Trip', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.first())
        cls.start = date(2026, 3, 2)

    def _client(self):
        c = Client()
        c.force_login(self.su)
        s = c.session
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def _submissions(self, n, offset=0):
        for i in range(offset, offset + n):
            tech = User.objects.create_user(f'pay-{i:03d}', f'p{i}@x.com' if i % 3 else '', 'pw')
            sub = TimesheetSubmission.objects.create(
                user=tech, period_start=self.start + timedelta(days=7 * (i % 3)),
                period_end=self.start + timedelta(days=7 * (i % 3) + 6), status='approved',
                decided_by=self.su if i % 2 else None, decided_at=timezone.now() if i % 2 else None)
            at = timezone.make_aware(timezone.datetime(2026, 3, 3, 9, 0))
            for j in range(1 + i % 3):
                TicketTimeEntry.objects.create(ticket=self.ticket, user=tech, started_at=at,
                                               ended_at=at + timedelta(minutes=15 * (j + 1) + i),
                                               is_billable=bool(j % 2), submission=sub)

    def _payroll(self):
        c = self._client()
        with CaptureQueriesContext(connection) as ctx:
            r = c.get('/psa/timesheet-approvals/payroll-export/', {'start': '2026-03-01', 'end': '2026-03-31'})
        self.assertEqual(r.status_code, 200)
        return r, len(ctx.captured_queries)

    def test_payroll_bytes_unchanged(self):
        self._submissions(7)
        r, _q = self._payroll()
        qs = (TimesheetSubmission.objects.filter(status='approved', period_start__gte=date(2026, 3, 1),
                                                 period_start__lte=date(2026, 3, 31))
              .select_related('user', 'decided_by').order_by('user__username', 'period_start'))
        self.assertEqual(_body(r), _old_payroll_csv(qs, None, None))
        self.assertEqual(_body(r).count(b'\r\n'), 8)

    def test_payroll_queries_do_not_grow_with_submissions(self):
        self._submissions(2)
        self._payroll()                          # warm-up: first-request caches, not the rows
        _r, small = self._payroll()
        self._submissions(10, offset=2)
        _r, large = self._payroll()
        self.assertEqual(large, small)

    def test_mileage_streamed_bytes_unchanged(self):
        tech = User.objects.create_user('mile-tech', 'm@x.com', 'pw')
        rows = [
            dict(technician=self.su, ticket=self.ticket, miles=Decimal('12.5'), is_auto=True,
                 computed_miles=Decimal('12.5'), purpose='=HYPERLINK("x")', notes='line\nbreak, "quoted"'),
            dict(technician=self.su, ticket=None, miles=Decimal('3'), purpose='Café run', notes='+1'),
            dict(technician=tech, ticket=None, miles=Decimal('7.25'), purpose='', notes=''),
        ]
        for i, kw in enumerate(rows * 3):
            MileageLog.objects.create(organization=self.org, trip_date=timezone.localdate() - timedelta(days=i % 4),
                                      **kw)
        r = self._client().get('/psa/field/mileage/report/', {'format': 'csv'})
        self.assertIsInstance(r, StreamingHttpResponse)
        self.assertEqual(r['Content-Type'], 'text/csv')
        today = timezone.localdate()
        start, end = today.replace(day=1), today
        self.assertIn(f'attachment; filename="mileage-{start}-{end}.csv"', r['Content-Disposition'])
        qs = MileageLog.objects.filter(trip_date__gte=start, trip_date__lte=end, technician=self.su).select_related(
            'technician', 'organization', 'ticket')
        self.assertEqual(_body(r), _old_mileage_csv(qs))
