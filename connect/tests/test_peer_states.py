"""Roadmap 79.26 (suspended is not revoked), 79.27 (accurate reason after a
revoke) and 79.28 (administrator-approved Quick Connect initiator port).

Both directions run against the in-memory reference peer: Clientst0r as the
side that suspends or revokes (the peer asks for tokens) and Clientst0r as
the side that meets a suspended or revoked peer (its health check)."""
import time
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from agit8or_connect import keys as sdk_keys
from agit8or_connect import quick_connect as qc
from agit8or_connect.errors import ConnectError

from .base import CS_BASE, PEER_IP
from .test_increment_c3 import _Req
from .test_increment_d import DTestCase
from .test_increment_c2 import AUTHORIZE, BROWSER_IP, QcTestCase

TEST_URL = f'{CS_BASE}/connect/v1/test'


def _token_error(peer, conn_id, **kw):
    try:
        peer.get_token(conn_id, **kw)
    except ConnectError as e:
        code = e.code['code'] if isinstance(e.code, dict) else e.code   # v1 error body (source refusal)
        return code, e.status
    return None, 200


class SuspendedAnswers(DTestCase):
    """Clientst0r suspended the connection: the peer's own key holder learns
    connection_suspended; nobody else learns anything."""

    def setUp(self):
        super().setUp()
        self.pconn, self.conn = self.pair_inbound()

    def test_key_holder_gets_connection_suspended(self):
        from connect import lifecycle
        lifecycle.suspend(self.conn, self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id), ('connection_suspended', 401))

    def test_other_key_gets_invalid_client(self):
        from connect import lifecycle
        lifecycle.suspend(self.conn, self.admin)
        stranger = sdk_keys.generate_private_key()
        self.assertEqual(_token_error(self.peer, self.pconn.id, key=stranger), ('invalid_client', 401))

    def test_unknown_source_refused_before_state_is_revealed(self):
        from connect import lifecycle
        lifecycle.suspend(self.conn, self.admin)
        self.peer_ip = '93.184.216.77'
        self.assertEqual(_token_error(self.peer, self.pconn.id)[0], 'source_not_authorised')

    def test_no_token_and_no_resource_while_suspended(self):
        from connect import lifecycle
        tok = self.peer.get_token(self.pconn.id)['access_token']
        lifecycle.suspend(self.conn, self.admin)
        self.assertEqual(self.peer.call(self.pconn.id, 'POST', TEST_URL, token=tok).status, 401)

    def test_resume_issues_tokens_again_without_pairing(self):
        from connect import lifecycle
        lifecycle.suspend(self.conn, self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id)[0], 'connection_suspended')
        lifecycle.resume(self.conn, self.admin)
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.state, 'active', self.conn.last_error)
        self.assertEqual(_token_error(self.peer, self.pconn.id), (None, 200))

    def test_kill_switch_then_release_then_resume(self):
        from connect import lifecycle
        lifecycle.engage_kill_switch(self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id), ('kill_switch', 503))
        lifecycle.release_kill_switch(self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id), ('connection_suspended', 401))
        self.conn.refresh_from_db()
        lifecycle.resume(self.conn, self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id), (None, 200))


class RevokedAnswers(DTestCase):
    """Clientst0r revoked the connection: for a week, from the addresses it
    used, the token endpoint (only) tells the key holder connection_revoked."""

    def setUp(self):
        super().setUp()
        self.pconn, self.conn = self.pair_inbound()

    def test_key_holder_gets_connection_revoked_and_never_a_token(self):
        from connect import lifecycle
        lifecycle.revoke(self.conn, self.admin)
        self.assertEqual(_token_error(self.peer, self.pconn.id), ('connection_revoked', 401))
        self.assertEqual(_token_error(self.peer, self.pconn.id), ('connection_revoked', 401))

    def test_notice_rules_are_token_only_and_time_limited(self):
        from connect import lifecycle, source_policy
        from connect.models import SourceRule
        tok = self.peer.get_token(self.pconn.id)['access_token']
        lifecycle.revoke(self.conn, self.admin)
        rows = SourceRule.objects.filter(connection=self.conn, status='temporary')
        self.assertTrue(rows.exists())
        self.assertEqual(set(rows.values_list('purpose', flat=True)), {'revoked'})
        limit = timezone.now() + source_policy.REVOCATION_NOTICE_WINDOW + timedelta(minutes=1)
        self.assertTrue(all(r.expires_at and r.expires_at <= limit for r in rows))
        self.assertFalse(SourceRule.objects.filter(connection=self.conn, status='active').exists())
        # Every other endpoint is refused before authentication, as before.
        r = self.peer.call(self.pconn.id, 'POST', TEST_URL, token=tok)
        self.assertEqual(r.status, 403)
        self.assertIn(b'source_not_authorised', r.body)

    def test_other_key_gets_invalid_client(self):
        from connect import lifecycle
        lifecycle.revoke(self.conn, self.admin)
        stranger = sdk_keys.generate_private_key()
        self.assertEqual(_token_error(self.peer, self.pconn.id, key=stranger), ('invalid_client', 401))

    def test_other_source_refused(self):
        from connect import lifecycle
        lifecycle.revoke(self.conn, self.admin)
        self.peer_ip = '93.184.216.77'
        self.assertEqual(_token_error(self.peer, self.pconn.id)[0], 'source_not_authorised')

    def test_notice_ends(self):
        from connect import lifecycle, source_policy
        from connect.models import SourceRule
        lifecycle.revoke(self.conn, self.admin)
        SourceRule.objects.filter(connection=self.conn).update(expires_at=timezone.now() - timedelta(seconds=1))
        source_policy._bump()
        source_policy.reset_cache()
        self.assertEqual(_token_error(self.peer, self.pconn.id)[0], 'source_not_authorised')

    def test_no_notice_when_the_peer_ended_it(self):
        from connect import lifecycle
        from connect.models import SourceRule
        lifecycle.revoke(self.conn, None, reason='peer_disconnected')
        self.assertFalse(SourceRule.objects.filter(connection=self.conn, status__in=('active', 'temporary'))
                         .exists())
        self.assertEqual(_token_error(self.peer, self.pconn.id)[0], 'source_not_authorised')


class PeerSuspended(DTestCase):
    """Clientst0r meets a suspended peer: "Suspended by the other
    application", no block, slow checks, and back by itself on resume."""

    def test_suspend_then_resume_recovers_without_pairing(self):
        from connect import client, status
        conn, pconn = self.outbound()
        self.peer.suspend(pconn.id)
        client.clear_cache()
        now = conn.next_check_at
        conn = self.check(conn, now)
        self.assertEqual((conn.state, conn.health, conn.circuit), ('active', 'peer_susp', 'open'))
        self.assertEqual(status.display(conn).key, 'peer_suspended')
        self.assertEqual(conn.security_block_code, '')
        # Not hammered: the slowest step of the ladder (15 min ±20 %).
        self.assertGreaterEqual((conn.next_check_at - now).total_seconds(), 900 * 0.8 - 1)
        self.assertIn('suspended', conn.last_error)
        conn = self.check(conn, conn.next_check_at)
        self.assertEqual((conn.state, conn.health), ('active', 'peer_susp'))
        self.peer.resume(pconn.id)
        conn = self.check(conn, conn.next_check_at)
        self.assertEqual((conn.state, conn.health, conn.circuit), ('active', 'connected', 'closed'))

    def test_cached_token_is_refreshed_before_judging(self):
        from connect import client
        conn, pconn = self.outbound()
        client.get_token(conn)              # a cached token
        self.peer.suspend(pconn.id)
        conn = self.check(conn, conn.next_check_at)
        self.assertEqual((conn.state, conn.health), ('active', 'peer_susp'))

    def test_alert_status_recorded(self):
        from connect import alerts, client
        conn, pconn = self.outbound()
        self.peer.suspend(pconn.id)
        client.clear_cache()
        conn = self.check(conn, conn.next_check_at)
        conn.refresh_from_db()
        self.assertEqual(conn.status_key, 'peer_suspended')
        self.assertIn(conn.pk, list(alerts.attention_queryset().values_list('pk', flat=True)))

    def test_call_from_resumed_peer_brings_the_check_forward(self):
        from connect import client
        from connect.models import Connection
        conn, pconn = self.outbound()
        self.peer.suspend(pconn.id)
        client.clear_cache()
        conn = self.check(conn, conn.next_check_at)
        later = conn.next_check_at
        self.peer.resume(pconn.id)
        r = self.peer.call(pconn.id, 'POST', TEST_URL)
        self.assertEqual(r.status, 200, r.body)
        self.assertLess(Connection.objects.get(pk=conn.pk).next_check_at, later)


class PeerRevoked(DTestCase):
    def test_revoked_by_peer_is_named(self):
        from connect import client
        conn, pconn = self.outbound()
        self.peer.revoke(pconn.id)
        client.clear_cache()
        conn = self.check(conn, conn.next_check_at)
        self.assertEqual((conn.state, conn.security_block_code), ('security_blocked', 'peer_revoked'))
        self.assertEqual(conn.security_block_detail.get('peer_code'), 'connection_revoked')
        self.assertIn('Revoked by the peer', conn.last_error)
        self.assertIsNone(conn.next_check_at)

    def test_revoked_with_cached_token_is_not_reported_as_source(self):
        from connect import client
        conn, pconn = self.outbound()
        client.get_token(conn)
        self.peer.revoke(pconn.id)
        conn = self.check(conn, conn.next_check_at)
        self.assertEqual((conn.state, conn.security_block_code), ('security_blocked', 'peer_revoked'))
        self.assertIn('Revoked by the peer', conn.last_error)

    def test_invalid_client_keeps_the_generic_reason(self):
        from connect import client
        from unittest import mock
        conn, _ = self.outbound()
        client.clear_cache()
        with mock.patch('connect.client.get_token', side_effect=ConnectError('invalid_client', 'unknown', 401)):
            conn = self.check(conn, conn.next_check_at)
        self.assertEqual(conn.security_block_code, 'peer_revoked')
        self.assertNotIn('Revoked by the peer', conn.last_error)


class InitiatorPorts(QcTestCase):
    """79.28: ports besides 443 for a Quick Connect initiator, approved by a
    second administrator."""

    def invitation(self, base):
        import uuid
        key = sdk_keys.generate_private_key()
        jws, _ = qc.build_invitation(key, initiator_app=self.qpeer.app, responder_origin=CS_BASE,
                                     attempt=str(uuid.uuid4()), base=base,
                                     redirect_uri=base + '/agit8or-connect/qc-callback', egress=[PEER_IP],
                                     requested_scopes=self.SCOPES,
                                     code_challenge=qc.pkce_challenge(qc.generate_pkce_verifier()),
                                     nonce=qc.generate_nonce())
        return jws

    def review(self, jws):
        return self.ui.get(AUTHORIZE, {'invitation': jws, 'state': qc.generate_state()}, REMOTE_ADDR=BROWSER_IP)

    def approve_port(self, port):
        from connect import approvals, qc_ports  # noqa: F401  (registers the applier)
        from tech_access import protected
        pc = qc_ports.propose_add(port, _Req(self.admin))
        protected.confirm(pc, _Req(self.admin))
        return protected.approve(pc, _Req(self.admin2))

    def test_validation(self):
        from connect import qc_ports
        for bad in ('443', '0', '70000', '80', '22', '3306', '6379', 'abc', ''):
            with self.assertRaises(ValidationError, msg=bad):
                qc_ports.validate_port(bad, current=[])
        with self.assertRaises(ValidationError):
            qc_ports.validate_port('8443', current=[8443])
        with self.assertRaises(ValidationError):
            qc_ports.validate_port('8443', current=[9443, 9444, 9445, 9446])
        self.assertEqual(qc_ports.validate_port(' 8443 ', current=[]), 8443)

    def test_other_port_refused_until_approved_by_a_second_admin(self):
        from connect import qc_ports
        from connect.models import ConnectChange
        jws = self.invitation('https://qc.test:8443')
        r = self.review(jws)
        self.assertContains(r, 'data-qc-error="invalid_base"', status_code=400)
        pc = qc_ports.propose_add('8443', _Req(self.admin))
        # Proposed is not approved.
        self.assertEqual(qc_ports.allowed_initiator_ports(), (443,))
        self.assertEqual(ConnectChange.objects.get(kind='qc_ports').status, 'awaiting_second')
        from tech_access import protected
        protected.confirm(pc, _Req(self.admin))
        with self.assertRaises(protected.ProtectedChangeError):
            protected.approve(pc, _Req(self.admin))          # the proposer cannot approve
        from connect import approvals  # noqa: F401
        protected.approve(pc, _Req(self.admin2))
        self.assertEqual(qc_ports.allowed_initiator_ports(), (443, 8443))
        self.assertEqual(self.review(self.invitation('https://qc.test:8443')).status_code, 200)
        # Still not any port.
        self.assertContains(self.review(self.invitation('https://qc.test:9443')), 'data-qc-error="invalid_base"',
                            status_code=400)

    def test_needs_fresh_password(self):
        from connect import qc_ports

        class Stale(_Req):
            def __init__(self, user):
                super().__init__(user)
                self.session = {}
        with self.assertRaises(qc_ports.PortRefused):
            qc_ports.propose_add('8443', Stale(self.admin))
        with self.assertRaises(qc_ports.PortRefused):
            qc_ports.remove('8443', Stale(self.admin))

    def test_needs_a_second_administrator(self):
        from connect import qc_ports
        self.admin2.is_superuser = False
        self.admin2.save()
        with self.assertRaises(qc_ports.PortRefused):
            qc_ports.propose_add('8443', _Req(self.admin))

    def test_refused_under_kill_switch(self):
        from connect import lifecycle, qc_ports
        lifecycle.engage_kill_switch(self.admin)
        with self.assertRaises(qc_ports.PortRefused):
            qc_ports.propose_add('8443', _Req(self.admin))

    def test_stale_proposal_refused(self):
        from connect import approvals, identity, qc_ports  # noqa: F401
        from connect.models import InstallationIdentity
        from tech_access import protected
        pc = qc_ports.propose_add('8443', _Req(self.admin))
        protected.confirm(pc, _Req(self.admin))
        InstallationIdentity.objects.filter(pk=identity.get().pk).update(qc_initiator_ports=[9443])
        with self.assertRaises(protected.ProtectedChangeError):
            protected.approve(pc, _Req(self.admin2))
        self.assertEqual(qc_ports.approved_ports(), [9443])

    def test_apply_only_through_protected_change(self):
        from connect import qc_ports, source_policy
        from connect.models import ConnectChange
        qc_ports.propose_add('8443', _Req(self.admin))
        ch = ConnectChange.objects.get(kind='qc_ports')
        with self.assertRaises(source_policy.ChangeRefused):
            qc_ports.apply_change(ch, self.admin2, protected=False)
        with self.assertRaises(source_policy.ChangeRefused):
            qc_ports.apply_change(ch, self.admin, protected=True)     # the proposer
        self.assertEqual(qc_ports.approved_ports(), [])

    def test_remove_narrows_at_once_and_is_audited(self):
        from connect import qc_ports
        from connect.models import ConnectAuditEvent
        self.approve_port('8443')
        self.assertEqual(qc_ports.approved_ports(), [8443])
        self.assertTrue(ConnectAuditEvent.objects.filter(operation='qc.initiator_port_added').exists())
        qc_ports.remove('8443', _Req(self.admin))
        self.assertEqual(qc_ports.allowed_initiator_ports(), (443,))
        self.assertTrue(ConnectAuditEvent.objects.filter(operation='qc.initiator_port_removed').exists())
        with self.assertRaises(ValidationError):
            qc_ports.remove('8443', _Req(self.admin))

    def test_network_page(self):
        UI = '/settings/integrations/connected-apps/'
        r = self.ui.get(UI + 'network/')
        self.assertContains(r, 'data-qc-ports')
        self.fresh()
        r = self.ui.post(UI + 'network/', {'op': 'qc_port_add', 'port': '8443'})
        self.assertEqual(r.status_code, 302)
        from connect.models import ConnectChange
        self.assertTrue(ConnectChange.objects.filter(kind='qc_ports', status='awaiting_second').exists())
        r = self.ui.post(UI + 'network/', {'op': 'qc_port_add', 'port': '22'}, follow=True)
        self.assertEqual(ConnectChange.objects.filter(kind='qc_ports').count(), 1)

    def test_network_page_post_needs_manage_permission(self):
        from django.contrib.auth.models import User
        from django.test import Client
        UI = '/settings/integrations/connected-apps/'
        u = User.objects.create_user('viewer', 'v@example.test', 'pw-Viewer-1!x')
        c = Client()
        c.force_login(u)
        r = c.post(UI + 'network/', {'op': 'qc_port_add', 'port': '8443'})
        self.assertIn(r.status_code, (403, 404, 302))
        from connect.models import ConnectChange
        self.assertFalse(ConnectChange.objects.filter(kind='qc_ports').exists())
