"""79.74 Connected Applications management dashboard: per-connection overview
from local records only, plus the Synchronize now and Retry failed jobs
controls. Synthetic data only."""
from django.contrib.auth.models import User
from django.db import connection as db_connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from agit8or_connect.reference_peer import ReferencePeer

from .base import ConnectTestCase

INDEX = 'connect:index'


def _outbound(conn, status, n=1, **kw):
    from connect.models import OutboundEvent
    for _ in range(n):
        OutboundEvent.objects.create(connection=conn, event_type='test.event', envelope={}, status=status, **kw)


class DashboardRenderTests(ConnectTestCase):
    def test_no_connections_shows_only_the_connect_section(self):
        r = self.ui.get(reverse(INDEX))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'data-connect-dashboard')
        self.assertContains(r, 'No connected applications yet.')
        self.assertContains(r, 'Connect an application')

    def test_one_connection_shows_local_facts(self):
        from connect.models import CustomerLink, InboundEvent, OutboundEvent
        conn, _ = self.pair_outbound()
        conn.remote_app_version = '2.4.1'
        conn.negotiated_extensions = {'customer-directory': 1}
        conn.directory_last_counts = {'conflict': 3}
        conn.last_rotation_error = 'peer refused'
        conn.save()
        _outbound(conn, OutboundEvent.QUEUED, 2)
        _outbound(conn, OutboundEvent.DEAD, 1)
        _outbound(conn, OutboundEvent.DELIVERED, 1, delivered_at=timezone.now())
        InboundEvent.objects.create(connection=conn, event_id='e1', event_type='x', status='accepted') \
            if self._inbound_ok() else None
        CustomerLink.objects.create(link_key='k' * 64, owner_id='o', connection=conn, peer_installation='p',
                                    remote_id='r1', organization=self.org_b, last_label='Beta',
                                    local_name_at_sync='Beta Customer')
        r = self.ui.get(reverse(INDEX))
        self.assertContains(r, 'data-connect-dashboard')
        self.assertContains(r, 'v2.4.1')
        self.assertContains(r, 'customer-directory/1')
        self.assertContains(r, 'Rem0te')
        self.assertContains(r, '1 granted')
        self.assertContains(r, '1 linked')
        self.assertContains(r, '3 conflicts')
        self.assertContains(r, '2 pending')
        self.assertContains(r, '1 failed')
        self.assertContains(r, 'Last rotation failed')
        self.assertContains(r, conn.base_url)

    def _inbound_ok(self):
        from connect.models import InboundEvent
        return {f.name for f in InboundEvent._meta.fields} >= {'event_id', 'event_type', 'status'}

    def test_counts_are_per_connection(self):
        from connect.models import OutboundEvent
        c1, _ = self.pair_outbound()
        c2, _ = self.pair_outbound(self.second_peer(), tenant='account-1', org=self.org_b)
        _outbound(c1, OutboundEvent.DEAD, 2)
        _outbound(c2, OutboundEvent.DEAD, 5)
        r = self.ui.get(reverse(INDEX))
        rows = {x['conn'].pk: x for x in r.context['rows']}
        self.assertEqual(rows[c1.pk]['dead'], 2)
        self.assertEqual(rows[c2.pk]['dead'], 5)
        self.assertEqual(rows[c1.pk]['grants'], 1)

    def second_peer(self):
        return ReferencePeer('https://opnmgr.test', self.net, app_type='opnmgr', display_name='OPNMGR lab',
                             tenants={'account-1': 'Northwind Synthetic'})

    def test_query_count_does_not_grow_with_connections(self):
        from connect.models import Connection
        c1, _ = self.pair_outbound()
        self.ui.get(reverse(INDEX))

        def count():
            with CaptureQueriesContext(db_connection) as q:
                self.assertEqual(self.ui.get(reverse(INDEX)).status_code, 200)
            self.last = [x['sql'] for x in q.captured_queries]
            return len(q)
        before = count()
        for i in range(6):
            c = Connection.objects.get(pk=c1.pk)
            c.pk = None
            c.id = __import__('uuid').uuid4()
            c.remote_installation_id = f'clone-{i}'
            c.save()
            _outbound(c, 'dead', 2)
        self.assertEqual(Connection.objects.count(), 7)
        after = count()
        # The dashboard's own queries (grouped counts over events, links, grants and, since 79.74
        # v3.17.926, open synchronization conflicts) do not change.
        mine = [x for x in self.last if 'COUNT(' in x or 'MAX(' in x]
        self.assertEqual(len(mine), 6)
        # The page chrome (navigation) adds a few queries once connections exist, but never one per connection
        # (6 connections were added).
        self.assertLess(after - before, 6, '\n'.join(self.last))


class DashboardControlTests(ConnectTestCase):
    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user('viewer1', 'v1@example.test', 'pw-View-1!x')

    def url(self, conn):
        return reverse('connect:detail', args=[conn.pk])

    def test_retry_failed_requeues_all_dead_events_and_audits(self):
        from connect.models import ConnectAuditEvent, OutboundEvent
        conn, _ = self.pair_outbound()
        _outbound(conn, OutboundEvent.DEAD, 3)
        r = self.ui.get(self.url(conn))
        self.assertContains(r, 'data-connect-retry-failed')
        before = ConnectAuditEvent.objects.count()
        r = self.ui.post(self.url(conn), {'op': 'retry_failed'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(conn.outbound_events.filter(status=OutboundEvent.DEAD).count(), 0)
        self.assertEqual(conn.outbound_events.filter(status=OutboundEvent.QUEUED, requeued_at__isnull=False).count(), 3)
        self.assertGreater(ConnectAuditEvent.objects.count(), before)

    def test_retry_failed_refused_without_manage_permission(self):
        from connect.models import OutboundEvent
        conn, _ = self.pair_outbound()
        _outbound(conn, OutboundEvent.DEAD, 1)
        c = Client()
        c.force_login(self.viewer)
        r = c.post(self.url(conn), {'op': 'retry_failed'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(conn.outbound_events.filter(status=OutboundEvent.DEAD).count(), 1)

    def test_retry_failed_button_hidden_without_failures(self):
        conn, _ = self.pair_outbound()
        self.assertNotContains(self.ui.get(self.url(conn)), 'data-connect-retry-failed')

    def test_sync_refused_without_manage_permission(self):
        conn, _ = self.pair_outbound()
        c = Client()
        c.force_login(self.viewer)
        self.assertEqual(c.post(self.url(conn), {'op': 'sync'}).status_code, 403)

    def test_sync_not_offered_without_the_extension(self):
        from connect.models import DirectoryPreview
        conn, _ = self.pair_outbound()
        self.assertNotContains(self.ui.get(self.url(conn)), 'data-connect-sync')
        self.ui.post(self.url(conn), {'op': 'sync'})
        self.assertEqual(DirectoryPreview.objects.filter(connection=conn).count(), 0)

    def test_sync_runs_a_directory_preview_and_audits(self):
        from connect.models import ConnectAuditEvent, DirectoryPreview
        peer = ReferencePeer('https://opnmgr.test', self.net, app_type='opnmgr', display_name='OPNMGR lab',
                             tenants={'account-1': 'Northwind Synthetic'}, directory=True)
        conn, pconn = self.pair_outbound(peer, tenant='account-1')
        pconn.directory_ids = ['account-1']
        self.assertContains(self.ui.get(self.url(conn)), 'data-connect-sync')
        before = ConnectAuditEvent.objects.count()
        r = self.ui.post(self.url(conn), {'op': 'sync'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(DirectoryPreview.objects.filter(connection=conn).count(), 1)
        self.assertGreater(ConnectAuditEvent.objects.count(), before)
