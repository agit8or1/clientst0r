"""153.82: the managed-devices CSV export is streamed and reads each device's
customer, asset and connection with the row.

* Characterization: bytes equal to the previous implementation (the oracle
  below) on devices with formula-like text, unicode, unmapped devices,
  devices with and without an asset, encrypted yes / no / not reported.
* Query count does not grow with devices (it was three queries per device).
* Customer filtering is the view's own (ViewTests in mdm/tests.py covers the
  other customer's device being absent from the CSV).
"""
import csv
from datetime import timedelta

from django.db import connection
from django.http import HttpResponse, StreamingHttpResponse
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from assets.models import Asset
from core.models import Organization
from mdm import views
from mdm.models import MdmDevice
from mdm.tests import make_conn


def _old_devices_csv(qs):
    """mdm.views._devices_csv before 153.82 (oracle)."""
    resp = HttpResponse(content_type='text/csv')
    w = csv.writer(resp)
    w.writerow(['Customer', 'Device', 'Platform', 'OS version', 'Serial', 'Model', 'Ownership', 'Assigned user',
                'Compliance', 'Encrypted', 'Last check-in (UTC)', 'Enrollment', 'Asset', 'Match', 'Source',
                'Last sync (UTC)'])
    for d in qs[:20000]:
        w.writerow([views._safe_cell(x) for x in (
            d.organization.name if d.organization_id else 'Unmapped', d.name, d.get_platform_display(), d.os_version,
            d.serial_number, d.model, d.get_ownership_display(), d.assigned_user_email or d.assigned_user_name,
            d.get_compliance_display(), {True: 'yes', False: 'no'}.get(d.encrypted, 'not reported'),
            d.last_checkin_at.strftime('%Y-%m-%d %H:%M') if d.last_checkin_at else '',
            d.enrollment, d.asset.name if d.asset_id else '', d.get_link_status_display(),
            d.connection.get_provider_display(),
            d.connection.last_sync_at.strftime('%Y-%m-%d %H:%M') if d.connection.last_sync_at else '')])
    return resp


def _body(resp):
    return b''.join(resp.streaming_content) if resp.streaming else resp.content


class DeviceCsvStreamingTests(TestCase):

    def setUp(self):
        self.a = Organization.objects.create(name='Ünit A', slug='mdm-stream-a')
        self.conn = make_conn(self.a, 'intune', name='stream-conn')
        self.conn.last_sync_at = timezone.now()
        self.conn.save()
        self.asset = Asset.objects.create(organization=self.a, name='=LAPTOP asset', asset_type='laptop')
        self._devices(0, 12)

    def _devices(self, start, n):
        now = timezone.now()
        for i in range(start, start + n):
            MdmDevice.objects.create(
                connection=self.conn, organization=self.a if i % 4 else None, provider_id=f'p{i}',
                name=['DEV-%d' % i, '+cmd %d' % i, 'Zoë %d' % i][i % 3], serial_number=f'S{i}',
                platform=['windows', 'ios', 'android'][i % 3], encrypted=[True, False, None][i % 3],
                assigned_user_email='' if i % 2 else f'u{i}@example.com', assigned_user_name='@name',
                last_checkin_at=now - timedelta(hours=i) if i % 5 else None,
                asset=self.asset if i % 3 == 0 else None)

    def _qs(self):
        return MdmDevice.objects.filter(connection=self.conn).order_by('organization__name', 'name')

    def test_bytes_identical_to_the_previous_export(self):
        new = views._devices_csv(self._qs())
        self.assertIsInstance(new, StreamingHttpResponse)
        self.assertEqual(new['Content-Type'], 'text/csv')
        self.assertEqual(new['Content-Disposition'], 'attachment; filename="managed-devices.csv"')
        self.assertEqual(_body(new), _old_devices_csv(self._qs()).content)

    def test_queries_do_not_grow_with_devices(self):
        def count():
            with CaptureQueriesContext(connection) as q:
                _body(views._devices_csv(self._qs()))
            return len(q)
        small = count()
        self._devices(100, 30)
        self.assertEqual(count(), small)
