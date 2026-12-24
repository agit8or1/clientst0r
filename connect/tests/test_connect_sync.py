"""Two-way synchronization review (79.71, 79.73, 79.74, 79.75, 79.77).

Conflict review, device and backup subjects linked to assets, certificate and
compatibility on the dashboard, the reconciliation report, one incident -> one
ticket across ticket-rmm-v1 and Connect, disconnect / reconnect without data
loss or duplicates. In-process reference peers only (mocked network): nothing
here talks to a running rem0te, OPNMGR or St0r.
"""
import time
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from .test_hub_profiles import ProfileTestCase, example, seed_psa


def _health(rev, state='online', observed=None, device='device-17'):
    return {'schema': 'rem0te.device.health/1', 'revision': rev, 'device_id': device, 'state': state,
            'observed_at': observed or int(time.time())}


def _backup(rev, state='current', observed=None, asset='asset-17'):
    return {'schema': 'st0r.backup.health/1', 'revision': rev, 'asset_id': asset, 'state': state,
            'observed_at': observed or int(time.time())}


class ConflictReviewTests(ProfileTestCase):
    def _conflict(self):
        from connect.models import SyncConflict
        env = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(env, data=_health(3, 'offline'))[1]['outcome'], 'applied')
        self.assertEqual(self.send(env, data=_health(3, 'online'))[1]['outcome'], 'conflict')
        return SyncConflict.objects.get(connection=self.conn)

    def test_conflict_keeps_the_data_that_was_not_applied(self):
        c = self._conflict()
        self.assertEqual((c.kind, c.schema, c.subject_id), ('revision', 'rem0te.device.health/1', 'device-17'))
        self.assertEqual(c.peer_data['state'], 'online')
        self.assertTrue(c.payload_hash)

    def test_list_detail_and_accept_peer(self):
        from connect.models import ConnectAuditEvent, ProfileState
        c = self._conflict()
        r = self.ui.get(reverse('connect:sync_conflicts', args=[self.conn.pk]))
        self.assertContains(r, f'data-sync-conflict="{c.pk}"')
        r = self.ui.get(reverse('connect:sync_conflict', args=[self.conn.pk, c.pk]))
        self.assertContains(r, 'data-sync-resolve')
        r = self.ui.post(reverse('connect:sync_conflict', args=[self.conn.pk, c.pk]),
                         {'resolution': 'accept_peer', 'note': 'peer is right'})
        self.assertEqual(r.status_code, 302)
        c.refresh_from_db()
        self.assertEqual((c.resolution, c.resolved_by, c.resolution_note), ('accept_peer', self.admin,
                                                                            'peer is right'))
        self.assertIsNotNone(c.resolved_at)
        self.assertEqual(ProfileState.objects.get(connection=self.conn).state, 'online')
        self.assertTrue(ConnectAuditEvent.objects.filter(operation='sync_conflict.resolved',
                                                         result='accept_peer').exists())
        # The accepted data is now what was applied: the same event again is unchanged, not a new conflict.
        env = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(env, data=dict(c.peer_data))[1]['outcome'], 'unchanged')

    def test_keep_local_and_dismiss_change_nothing(self):
        from connect import sync_review
        from connect.models import ProfileState
        c = self._conflict()
        sync_review.resolve(c.pk, 'keep_local', self.admin)
        self.assertEqual(ProfileState.objects.get(connection=self.conn).state, 'offline')
        with self.assertRaises(sync_review.Refused):
            sync_review.resolve(c.pk, 'dismissed', self.admin)      # already resolved

    def test_superseded_conflict_cannot_be_accepted(self):
        from connect import sync_review
        from connect.models import ProfileState
        c = self._conflict()
        env = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(env, data=_health(4, 'unknown'))[1]['outcome'], 'applied')
        with self.assertRaises(sync_review.Refused) as cm:
            sync_review.resolve(c.pk, 'accept_peer', self.admin)
        self.assertEqual(cm.exception.code, 'superseded')
        self.assertEqual(ProfileState.objects.get(connection=self.conn).state, 'unknown')

    def test_accept_peer_refused_after_the_grant_is_revoked(self):
        from connect import lifecycle, sync_review
        c = self._conflict()
        lifecycle.revoke_grant(self.conn.tenant_grants.get(), self.admin)
        with self.assertRaises(sync_review.Refused) as cm:
            sync_review.resolve(c.pk, 'accept_peer', self.admin)
        self.assertEqual(cm.exception.code, 'not_granted')
        sync_review.resolve(c.pk, 'keep_local', self.admin)

    def test_other_customers_conflict_is_not_found(self):
        c = self._conflict()
        with mock.patch('connect.views_sync._orgs', return_value={self.org_b.pk}):
            self.assertEqual(self.ui.get(reverse('connect:sync_conflict', args=[self.conn.pk, c.pk])).status_code,
                             404)
            r = self.ui.post(reverse('connect:sync_conflict', args=[self.conn.pk, c.pk]),
                             {'resolution': 'accept_peer'})
            self.assertEqual(r.status_code, 404)
            self.assertNotContains(self.ui.get(reverse('connect:sync_conflicts', args=[self.conn.pk])),
                                   'data-sync-conflict=')
        c.refresh_from_db()
        self.assertIsNone(c.resolved_at)

    def test_permissions(self):
        from django.contrib.auth.models import User
        c = self._conflict()
        nobody = User.objects.create_user('plain1', 'p1@example.test', 'pw-Plain-1!x')
        self.ui.force_login(nobody)
        self.assertEqual(self.ui.get(reverse('connect:sync_conflicts', args=[self.conn.pk])).status_code, 403)
        r = self.ui.post(reverse('connect:sync_conflict', args=[self.conn.pk, c.pk]), {'resolution': 'dismissed'})
        self.assertEqual(r.status_code, 403)
        c.refresh_from_db()
        self.assertIsNone(c.resolved_at)


class SubjectLinkTests(ProfileTestCase):
    """Acceptance: endpoint and backup records of one machine match to ONE asset."""

    def setUp(self):
        super().setUp()
        from assets.models import Asset
        from backup_monitoring.models import BackupConnection, ProtectedSystem
        from integrations.models import RMMConnection, RMMDevice
        self.asset = Asset.objects.create(organization=self.org_a, name='SRV-17', asset_type='server',
                                          serial_number='SN-17')
        self.other = Asset.objects.create(organization=self.org_b, name='SRV-B', asset_type='server',
                                          serial_number='SN-17')
        rmm = RMMConnection.objects.create(organization=self.org_a, name='Rem0te', provider_type='rem0te',
                                           base_url='https://rmm3.test', is_active=False)
        self.device = RMMDevice.objects.create(organization=self.org_a, connection=rmm, external_id='device-17',
                                               device_name='SRV-17', linked_asset=self.asset)
        rmm_b = RMMConnection.objects.create(organization=self.org_b, name='Rem0te B', provider_type='rem0te',
                                             base_url='https://rmm3.test', is_active=False)
        self.device_b = RMMDevice.objects.create(organization=self.org_b, connection=rmm_b, external_id='device-17',
                                                 device_name='SRV-17')
        bc = BackupConnection.objects.create(organization=self.org_a, provider='restic', name='restic')
        self.system = ProtectedSystem.objects.create(connection=bc, customer=self.org_a, name='Some other label',
                                                     external_id='asset-17', serial_number='SN-17')
        self.speer = self.make_peer('st0r', 'https://st0r9.test')
        self.spconn, self.sconn = self.pair_inbound(self.speer)

    def _report_both(self):
        from connect.models import ProfileState
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(1))
        self.send(example('st0r-clientst0r-1', 'health.json'), data=_backup(1), peer=self.speer, pconn=self.spconn)
        return (ProfileState.objects.get(connection=self.conn), ProfileState.objects.get(connection=self.sconn))

    def test_endpoint_and_backup_match_one_asset(self):
        from connect import sync_review
        dev, bak = self._report_both()
        ds, bs = sync_review.suggestions(dev), sync_review.suggestions(bak)
        self.assertEqual(ds[0]['asset_id'], self.asset.pk)
        self.assertEqual(ds[0]['rmm_device_id'], self.device.pk)
        self.assertNotIn(self.device_b.pk, [s.get('rmm_device_id') for s in ds])     # other customer
        self.assertEqual(bs[0]['asset_id'], self.asset.pk)                              # serial of the client
        self.assertNotIn(self.other.pk, [s['asset_id'] for s in ds + bs])
        sync_review.confirm_link(dev.pk, self.admin, rmm_device_id=self.device.pk)
        sync_review.confirm_link(bak.pk, self.admin, asset_id=self.asset.pk, protected_system_id=self.system.pk)
        linked = sync_review.asset_subjects(self.asset)
        self.assertEqual(sorted(linked.values_list('schema', flat=True)),
                         ['rem0te.device.health/1', 'st0r.backup.health/1'])

    def test_asset_page_panel_shows_both_records_with_freshness(self):
        from django.contrib.auth.models import User
        from django.template.loader import render_to_string

        from connect import lifecycle, sync_review
        dev, bak = self._report_both()
        self.assertEqual(sync_review.asset_panel(self.admin, self.asset), [])          # nothing confirmed yet
        sync_review.confirm_link(dev.pk, self.admin, rmm_device_id=self.device.pk)
        sync_review.confirm_link(bak.pk, self.admin, protected_system_id=self.system.pk, asset_id=self.asset.pk)
        rows = sync_review.asset_panel(self.admin, self.asset)
        self.assertEqual(sorted((r['kind'], r['status']) for r in rows), [('backup', 'current'), ('device', 'current')])
        html = render_to_string('connect/_asset_subjects.html', {'connect_subjects': rows})
        self.assertEqual(html.count('data-connect-asset-subject='), 2)
        nobody = User.objects.create_user('plain2', 'p2@example.test', 'pw-Plain-2!x')
        self.assertEqual(sync_review.asset_panel(nobody, self.asset), [])
        self.assertEqual(sync_review.asset_panel(self.admin, self.other), [])
        lifecycle.disconnect(self.sconn, self.admin)
        rows = {r['kind']: r['status'] for r in sync_review.asset_panel(self.admin, self.asset)}
        self.assertEqual(rows, {'device': 'current', 'backup': 'disconnected'})

    def test_name_alone_is_never_a_suggestion(self):
        from assets.models import Asset
        from connect import sync_review
        from connect.models import ProfileState
        Asset.objects.create(organization=self.org_a, name='device-99', asset_type='server')
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(1, device='device-99'))
        st = ProfileState.objects.get(connection=self.conn, subject_id='device-99')
        self.assertEqual(sync_review.suggestions(st), [])

    def test_cross_customer_link_is_refused(self):
        from connect import sync_review
        from connect.models import ProfileState
        dev, _ = self._report_both()
        for kw in ({'asset_id': self.other.pk}, {'rmm_device_id': self.device_b.pk}):
            with self.assertRaises(sync_review.Refused):
                sync_review.confirm_link(dev.pk, self.admin, **kw)
        with self.assertRaises(sync_review.Refused):
            sync_review.confirm_link(dev.pk, self.admin, asset_id=self.asset.pk, org_ids={self.org_b.pk})
        self.assertEqual(ProfileState.objects.get(pk=dev.pk).link_status, '')

    def test_link_through_the_page_and_received_data_keeps_it(self):
        from connect.models import ProfileState
        dev, _ = self._report_both()
        url = reverse('connect:sync_subjects', args=[self.conn.pk])
        self.assertContains(self.ui.get(url), f'data-sync-subject="{dev.pk}"')
        r = self.ui.post(url, {'state': dev.pk, 'op': 'link', 'choice': f'{self.asset.pk}:{self.device.pk}:'})
        self.assertEqual(r.status_code, 302)
        dev.refresh_from_db()
        self.assertEqual((dev.link_status, dev.asset_id, dev.rmm_device_id), ('confirmed', self.asset.pk,
                                                                                self.device.pk))
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(2, 'offline'))
        dev = ProfileState.objects.get(pk=dev.pk)
        self.assertEqual((dev.state, dev.asset_id), ('offline', self.asset.pk))
        r = self.ui.post(url, {'state': dev.pk, 'op': 'link', 'asset_id': str(self.other.pk)})
        dev.refresh_from_db()
        self.assertEqual(dev.asset_id, self.asset.pk)                                  # refused, unchanged
        self.ui.post(url, {'state': dev.pk, 'op': 'unlink'})
        dev.refresh_from_db()
        self.assertEqual((dev.link_status, dev.asset_id), ('rejected', None))


class CertificateAndCompatibilityTests(ProfileTestCase):
    def test_certificate_expiry_is_kept_and_shown_with_a_warning(self):
        from connect import diagnostics, sync_review
        self.assertEqual(sync_review.certificate(self.conn)['state'], 'unknown')
        soon = (timezone.now() + timedelta(days=10)).isoformat()
        self.assertTrue(diagnostics.record_certificate(self.conn, [{'id': 'certificate', 'data': {'not_after': soon}}]))
        self.conn.refresh_from_db()
        cert = sync_review.certificate(self.conn)
        self.assertEqual(cert['state'], 'warning')
        self.assertIn(cert['days_left'], (9, 10))
        r = self.ui.get(reverse('connect:index'))
        self.assertContains(r, 'data-connect-cert="warning"')
        self.assertContains(r, 'data-connect-compat="compatible"')
        far = (timezone.now() + timedelta(days=200)).isoformat()
        diagnostics.record_certificate(self.conn, [{'id': 'certificate', 'data': {'not_after': far}}])
        self.conn.refresh_from_db()
        self.assertEqual(sync_review.certificate(self.conn)['state'], 'ok')
        self.assertFalse(diagnostics.record_certificate(self.conn, [{'id': 'tls', 'data': {}}]))
        past = (timezone.now() - timedelta(days=1)).isoformat()
        diagnostics.record_certificate(self.conn, [{'id': 'certificate', 'data': {'not_after': past}}])
        self.conn.refresh_from_db()
        self.assertEqual(sync_review.certificate(self.conn)['state'], 'expired')

    def test_compatibility(self):
        from connect import sync_review
        c = sync_review.compatibility(self.conn)
        self.assertEqual(c['state'], 'compatible')
        self.assertIn(('rem0te-clientst0r', 1), c['extensions'])
        self.assertIsNone(c['peer_sdk_version'])
        self.conn.negotiated_extensions = {}
        self.assertEqual(sync_review.compatibility(self.conn)['state'], 'limited')
        self.conn.remote_protocol_version = '9'
        self.assertEqual(sync_review.compatibility(self.conn)['state'], 'incompatible')


class ReconciliationReportTests(ProfileTestCase):
    def test_current_stale_disconnected_and_conflicting(self):
        from connect import lifecycle, sync_review
        env = example('rem0te-clientst0r-1', 'health.json')
        self.send(env, data=_health(1, device='fresh-1'))
        self.send(env, data=_health(1, device='old-1', observed=int(time.time()) - 5 * 3600))
        self.send(env, data=_health(2, 'offline', device='fresh-1'))
        self.send(env, data=_health(2, 'online', device='fresh-1'))           # conflict
        rep = sync_review.report(self.conn)
        self.assertEqual((rep['totals']['current'], rep['totals']['stale'], rep['totals']['conflicting']), (1, 1, 1))
        self.assertEqual(rep['overall'], 'conflicts')
        self.assertIsNotNone(rep['last_success_at'])
        r = self.ui.get(reverse('connect:sync_report', args=[self.conn.pk]))
        self.assertContains(r, 'data-sync-overall="conflicts"')
        r = self.ui.get(reverse('connect:sync_report_csv', args=[self.conn.pk]))
        body = b''.join(r).decode() if r.streaming else r.content.decode()
        self.assertTrue(body.startswith('customer,schema,subject'))
        self.assertIn('old-1', body)
        self.assertIn('stale', body)
        lifecycle.revoke_grant(self.conn.tenant_grants.get(), self.admin)
        rep = sync_review.report(self.conn)
        self.assertEqual((rep['totals']['current'], rep['totals']['disconnected']), (0, 2))
        lifecycle.disconnect(self.conn, self.admin)
        self.conn.refresh_from_db()
        self.assertEqual(sync_review.report(self.conn)['overall'], 'disconnected')

    def test_report_is_customer_scoped(self):
        from connect import sync_review
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(1))
        self.assertEqual(sync_review.report(self.conn, {self.org_b.pk})['totals']['total'], 0)
        with mock.patch('connect.views_sync._orgs', return_value={self.org_b.pk}):
            body = b''.join(self.ui.get(reverse('connect:sync_report_csv', args=[self.conn.pk]))).decode()
        self.assertNotIn('device-17', body)


def _rem0te_event(alert_id, seq=1, etype='alert.raised'):
    return {'type': etype, 'sequence': seq, 'event_id': f'ev-{alert_id}-{seq}',
            'alert': {'alert_id': alert_id, 'state': 'open', 'severity': 'critical', 'kind': 'OFFLINE',
                      'title': 'Device offline', 'computer_name': 'SRV-17', 'rem0te_endpoint_id': 'device-17',
                      'first_seen_at': '2026-12-01T00:00:00Z', 'occurrences': 1}}


class OneIncidentOneTicketTests(ProfileTestCase):
    """incident_id (rem0te-clientst0r/1) == alert_id (ticket-rmm-v1): one ticket whichever channel is first."""

    def setUp(self):
        super().setUp()
        from connect.models import Connection
        seed_psa()
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        self.conn.refresh_from_db()

    def _rmm(self):
        from integrations.models import RMMConnection
        return RMMConnection.objects.create(organization=self.org_a, provider_type='rem0te', name='Rem0te (v1)',
                                            base_url='https://rmm3.test', is_active=True)

    def test_connect_first_then_ticket_rmm_v1_with_replays(self):
        from connect.models import ProfileIncident
        from integrations.rem0te import alerts
        from psa.models import Ticket
        from psa_ai.models import Rem0teAlertTicket
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        eid = '7d1f1b0e-5a52-4c1e-9d0f-0000000000e1'
        self.send(env, event_id=eid)
        inc = ProfileIncident.objects.get()
        self.assertIsNotNone(inc.ticket_id, inc.ticket_note)
        rmm = self._rmm()
        outcome, row, _ = alerts._apply(rmm, _rem0te_event(inc.incident_id))
        self.assertEqual(outcome, alerts.LINKED_CONNECT)
        self.assertEqual(row.ticket_id, inc.ticket_id)
        alerts._apply(rmm, _rem0te_event(inc.incident_id))                      # ticket-rmm-v1 replay
        self.assertEqual(self.send(env, event_id=eid)[1]['status'], 'duplicate')  # Connect replay, same id
        self.assertEqual(self.send(env)[1]['outcome'], 'unchanged')             # Connect replay, new id
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertEqual(Rem0teAlertTicket.objects.count(), 1)

    def test_ticket_rmm_v1_first_then_connect(self):
        from connect.models import ProfileIncident
        from integrations.rem0te import alerts
        from psa.models import Ticket
        rmm = self._rmm()
        _, row, _ = alerts._apply(rmm, _rem0te_event('inc-45'))
        self.assertIsNotNone(row.ticket_id)
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        self.send(env)
        self.send(env)
        self.assertEqual(ProfileIncident.objects.get().ticket_id, row.ticket_id)
        self.assertEqual(Ticket.objects.count(), 1)


class DisconnectReconnectTests(ProfileTestCase):
    def test_disconnect_keeps_local_data_and_reconnect_does_not_duplicate(self):
        from connect import directory, hub, lifecycle
        from connect.models import (
            Connection,
            CustomerLink,
            ProfileIncident,
            ProfileState,
        )
        from psa.models import Ticket
        seed_psa()
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        CustomerLink.objects.create(link_key='k' * 64, owner_id='me', connection=self.conn,
                                    peer_installation=self.conn.remote_installation_id, remote_id='cust-1',
                                    organization=self.org_a, last_label='Peer One', local_name_at_sync=self.org_a.name)
        alert = example('rem0te-clientst0r-1', 'rem0te.json')
        self.send(alert)
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(1))
        ticket_id = ProfileIncident.objects.get().ticket_id
        self.assertIsNotNone(ticket_id)

        lifecycle.disconnect(self.conn, self.admin)
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.state, Connection.REVOKED)
        self.assertEqual((ProfileState.objects.count(), ProfileIncident.objects.count(),
                          CustomerLink.objects.count()), (1, 1, 1))
        self.assertTrue(Ticket.objects.filter(pk=ticket_id).exists())
        self.org_a.refresh_from_db()
        device = next(h for h in hub.organization_rows([self.org_a.pk])[0]['health_list'] if h['name'] == 'device')
        self.assertEqual(device['state'], 'unavailable')                      # never shown as current

        pconn2, conn2 = self.pair_inbound(self.ppeer)
        Connection.objects.filter(pk=conn2.pk).update(profile_tickets=True)
        self.assertEqual(conn2.remote_installation_id, self.conn.remote_installation_id)
        self.send(alert, pconn=pconn2)
        self.send(alert, pconn=pconn2)                                         # replay after reconnect
        self.send(example('rem0te-clientst0r-1', 'health.json'), data=_health(2), pconn=pconn2)
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertEqual(ProfileIncident.objects.get(connection=conn2).ticket_id, ticket_id)
        device = next(h for h in hub.organization_rows([self.org_a.pk])[0]['health_list'] if h['name'] == 'device')
        self.assertEqual((device['state'], device['counts']), ('reported', {'online': 1}))
        self.assertEqual(directory._earlier_links(conn2), {'cust-1': self.org_a.pk})
        row = {'suggestions': []}
        directory._with_earlier(row, self.org_a.pk, {self.org_a.pk: self.org_a.name}, set())
        self.assertEqual(row['suggestions'][0]['org_id'], self.org_a.pk)
