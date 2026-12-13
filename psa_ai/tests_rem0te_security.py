"""
Rem0te integration security (roadmap 117.18): containment (a switched-off
pairing, an inactive connection and the emergency kill switch stop all
Rem0te traffic in both directions), explicit mappings (one customer per
pairing, never two pairings for one organization), authorization re-checked
on every retry and replay, one open remediation proposal per computer and
action, direct-mode refusals that never become approvals, and proposed
contract features (security_findings_v1) that stay inactive.
"""
import json
from unittest.mock import patch

from django.test import Client

from connect.models import InstallationIdentity
from integrations.models import RMMConnection
from integrations.rem0te import actions, client, inbound, jobs, pairing, protocol, reconcile, testing as rt
from integrations.ticket_rmm import ENABLED
from tech_access.models import AccessAssignment

from .models import AnalysisJob, Rem0teAlertEvent, Rem0teAlertTicket, RMMRequest
from .services import rmm_actions
from .tests_assist import sign_in  # noqa: F401  (Rem0teBase signs in through it)
from .tests_rem0te import EVENTS, INFER
from .tests_rem0te_rev2 import Rev2Base

ACTION = 'windows.service.start@1'


def _switch_off(conn):
    conn.refresh_from_db()
    m = dict(conn.field_mappings or {})
    m[ENABLED] = False
    RMMConnection.objects.filter(pk=conn.pk).update(field_mappings=m)
    conn.refresh_from_db()


def _engage_kill_switch():
    ident = InstallationIdentity.objects.first() or InstallationIdentity.objects.create()
    InstallationIdentity.objects.filter(pk=ident.pk).update(kill_switch_engaged=True)


def _revoke(user):
    AccessAssignment.objects.filter(user=user).delete()


class SecurityBase(Rev2Base):
    def setUp(self):
        super().setUp()
        self.ticket.related_asset = self.asset_a
        self.ticket.save()

    def outbound(self, method=None, route=None):
        return [c for c in self.fake.calls if (method is None or c[0] == method) and (route is None or c[1] == route)]

    def propose(self, key, user=None):
        req, replay = rmm_actions.refer_fix(user or self.tech, self.ticket, self.device.pk, key,
                                            description='Spooler stopped.', action_key=ACTION)
        req.refresh_from_db()
        return req, replay


class ContainmentTests(SecurityBase):
    def test_switched_off_pairing_sends_nothing_for_queued_work(self):
        self.fake.fail = lambda m, r: ('unreachable',)
        job = self.start()
        req, _ = self.propose('key-sec-off-1')
        self.assertEqual(req.status, 'created')  # kept for a retry
        self.fake.fail = None
        _switch_off(self.conn_a)
        before = len(self.fake.calls)
        job.refresh_from_db()
        jobs.poll(job, force=True)
        actions.poll_open(connection=self.conn_a)
        self.assertEqual(len(self.fake.calls), before)
        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual((job.status, job.processor_error_code), ('failed', 'PAIRING_DISABLED'))
        self.assertEqual(req.status, 'unavailable')
        self.assertIn('switched off', req.error)

    def test_inactive_connection_sends_nothing(self):
        req, _ = self.propose('key-sec-inactive-1')
        self.assertEqual(req.remote_status, 'awaiting_approval')
        RMMConnection.objects.filter(pk=self.conn_a.pk).update(is_active=False)
        req = RMMRequest.objects.select_related('connection').get(pk=req.pk)
        before = len(self.fake.calls)
        actions.refresh(req, force=True)
        self.assertEqual(len(self.fake.calls), before)
        with self.assertRaises(client.NotSent) as cm:
            client.request(req.connection, 'GET', '/capabilities')
        self.assertEqual(cm.exception.code, 'PAIRING_DISABLED')

    def test_kill_switch_stops_outbound_and_inbound(self):
        _engage_kill_switch()
        before = len(self.fake.calls)
        with self.assertRaises(client.NotSent) as cm:
            client.request(self.conn_a, 'GET', '/capabilities', probe=True)
        self.assertEqual(cm.exception.code, 'KILL_SWITCH')
        out = reconcile.reconcile(self.conn_a, force_check=True)
        self.assertEqual(out['error'], 'KILL_SWITCH')
        self.assertEqual(len(self.fake.calls), before)
        # Inbound: refused before anything is bound or stored.
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(self.org(self.conn_a), 1, endpoint=self.device.external_id))
        self.assertEqual(r.status_code, 503, r.content)
        self.assertEqual(r.json()['error']['code'], 'KILL_SWITCH')
        self.assertFalse(Rem0teAlertEvent.objects.exists())
        self.assertFalse(Rem0teAlertTicket.objects.exists())
        self.assertNotIn(protocol.H_RESPONSE_SIGNATURE, r.headers)

    def test_switched_off_pairing_refuses_events_and_opens_no_ticket(self):
        _switch_off(self.conn_a)
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(self.org(self.conn_a), 1))
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()['error']['code'], 'PAIRING_DISABLED')
        self.assertFalse(Rem0teAlertTicket.objects.exists())
        # The other customer's pairing is unaffected.
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(self.org(self.conn_b), 1,
                                                                   alert_id='cmalertbeta00000000000001'))
        self.assertEqual(r.status_code, 200, r.content)

    def test_switched_off_pairing_signs_a_refusal_for_inference(self):
        job = self.start()
        job.refresh_from_db()
        _switch_off(self.conn_a)
        r, _ = self.inference(job, self.cheap)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()['status'], r.json()['error_code']), ('refused', 'pairing_disabled'))
        self.assertIn(protocol.H_RESPONSE_SIGNATURE, r.headers)


class MappingTests(SecurityBase):
    def test_two_pairings_for_one_organization_are_refused_not_guessed(self):
        dup = rt.make_connection(self.a, name='Rem0te alpha (copy)')
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(self.org(self.conn_a), 1))
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(r.json()['error']['code'], 'AMBIGUOUS_MAPPING')
        self.assertFalse(Rem0teAlertTicket.objects.exists())
        self.assertFalse(Rem0teAlertEvent.objects.exists())
        # Switching the duplicate off resolves it: exactly one pairing serves the organization.
        _switch_off(dup)
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(self.org(self.conn_a), 1))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Rem0teAlertEvent.objects.get().connection_id, self.conn_a.pk)

    def test_platform_owned_rem0te_connection_never_sends_or_binds(self):
        conn = rt.make_connection(None, name='Platform Rem0te')
        s = pairing.settings(conn)
        self.assertFalse(s['enabled'])
        self.assertIn('platform-owned', s['incomplete'])
        with self.assertRaises(client.NotSent):
            client.request(conn, 'GET', '/capabilities', probe=True)
        r = rt.signed_post(self.rc, EVENTS, self.fake.alert_event(pairing.organization_id(conn), 1))
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(Rem0teAlertEvent.objects.filter(connection=conn).exists())

    def test_missing_organization_is_refused(self):
        verified = [self.conn_a, self.conn_b]
        for org in ('', 'org-', 'org-999999'):
            with self.assertRaises(inbound.InboundRefused) as cm:
                inbound.bind(verified, org)
            self.assertEqual(cm.exception.code, 'NOT_FOUND')
        self.assertEqual(inbound.bind(verified, self.org(self.conn_b)), self.conn_b)


class RetryRevalidationTests(SecurityBase):
    def test_job_retry_after_revocation_mints_no_delegation(self):
        self.fake.fail = lambda m, r: (503, 'UNAVAILABLE', 'maintenance') if r == '/jobs' else None
        job = self.start()
        job.refresh_from_db()
        self.assertFalse(job.processor_job_id)
        self.fake.fail = None
        _revoke(self.tech)
        before = len(self.outbound('POST', '/jobs'))
        jobs.poll(job, force=True)
        self.assertEqual(len(self.outbound('POST', '/jobs')), before)
        job.refresh_from_db()
        self.assertEqual((job.status, job.processor_error_code), ('failed', 'ACTOR_NOT_PERMITTED'))
        self.assertFalse(job.runs.filter(status='pending').exists())

    def test_status_read_after_deactivation_mints_no_delegation(self):
        job = self.start()
        job.refresh_from_db()
        self.assertTrue(job.processor_job_id)
        type(self.tech).objects.filter(pk=self.tech.pk).update(is_active=False)
        job = AnalysisJob.objects.select_related('actor', 'connection', 'ticket').get(pk=job.pk)
        before = len(self.fake.calls)
        jobs.poll(job, force=True)
        self.assertEqual(len(self.fake.calls), before)
        job.refresh_from_db()
        self.assertEqual(job.processor_error_code, 'ACTOR_NOT_PERMITTED')

    def test_inference_replay_is_reauthorized(self):
        job = self.start()
        job.refresh_from_db()
        with patch('psa_ai.services.gateway.call_provider', return_value=(self.output_for(job), 10, 5)):
            r, body = self.inference(job, self.cheap)
        self.assertEqual(r.json()['status'], 'ok')
        _revoke(self.tech)
        again = rt.signed_post(self.rc, INFER, body)
        self.assertEqual(again.status_code, 200)
        self.assertEqual((again.json()['status'], again.json()['error_code']), ('refused', 'actor_not_permitted'))
        self.assertNotIn('output', again.json())

    def test_proposal_resend_after_revocation_is_not_sent(self):
        self.fake.fail = lambda m, r: ('unreachable',)
        req, _ = self.propose('key-sec-retry-1')
        self.assertEqual(req.status, 'created')
        self.fake.fail = None
        _revoke(self.tech)
        before = len(self.outbound('POST', '/action-proposals'))
        actions.poll_open(connection=self.conn_a)
        self.assertEqual(len(self.outbound('POST', '/action-proposals')), before)
        req.refresh_from_db()
        self.assertEqual((req.status, req.remote_status), ('unavailable', 'ACTOR_NOT_PERMITTED'))

    def test_proposal_status_read_after_revocation_mints_no_delegation(self):
        req, _ = self.propose('key-sec-retry-2')
        self.assertEqual(req.remote_status, 'awaiting_approval')
        _revoke(self.tech)
        before = len(self.fake.calls)
        actions.refresh(RMMRequest.objects.select_related('connection', 'actor', 'ticket', 'device').get(pk=req.pk),
                        force=True)
        self.assertEqual(len(self.fake.calls), before)
        req.refresh_from_db()
        self.assertIn('no longer', req.error)
        self.assertNotEqual(req.status, 'approved')

    def test_proposal_for_a_computer_moved_to_another_customer_is_not_sent(self):
        self.fake.fail = lambda m, r: ('unreachable',)
        req, _ = self.propose('key-sec-moved-1')
        self.fake.fail = None
        self.device.organization = self.b
        self.device.save()
        before = len(self.outbound('POST', '/action-proposals'))
        actions.poll_open(connection=self.conn_a)
        self.assertEqual(len(self.outbound('POST', '/action-proposals')), before)
        req.refresh_from_db()
        self.assertEqual(req.status, 'unavailable')


class DuplicateProposalTests(SecurityBase):
    def test_second_request_for_the_same_action_on_the_same_computer_is_refused(self):
        req, _ = self.propose('key-sec-dup-1')
        self.assertEqual(req.remote_status, 'awaiting_approval')
        with self.assertRaises(rmm_actions.ActionRefused) as cm:
            self.propose('key-sec-dup-2')
        self.assertEqual(cm.exception.status, 409)
        self.assertIn(self.ticket.ticket_number, cm.exception.message)
        self.assertEqual(len(self.outbound('POST', '/action-proposals')), 1)
        self.assertEqual(RMMRequest.objects.filter(kind=RMMRequest.KIND_FIX).count(), 1)
        # The same request key again is a replay, answered with the original.
        again, replay = self.propose('key-sec-dup-1')
        self.assertTrue(replay)
        self.assertEqual(again.pk, req.pk)

    def test_closed_proposal_does_not_block_a_new_one(self):
        self.fake.fail = lambda m, r: (403, 'NOT_ALLOWED', 'no') if (m, r) == ('POST', '/action-proposals') else None
        first, _ = self.propose('key-sec-dup-3')
        self.assertEqual(first.status, 'rejected')
        self.fake.fail = None
        second, _ = self.propose('key-sec-dup-4')
        self.assertEqual(second.remote_status, 'awaiting_approval')


class DirectModeTests(SecurityBase):
    def test_direct_mode_refusal_never_becomes_an_approval_or_a_retry(self):
        self.fake.fail = lambda m, r: ((403, 'DIRECT_MODE_PORTAL_ONLY', 'portal only')
                                       if (m, r) == ('POST', '/action-proposals') else None)
        req, _ = self.propose('key-sec-direct-1')
        self.assertEqual((req.status, req.remote_status), ('unavailable', 'DIRECT_MODE_PORTAL_ONLY'))
        self.assertEqual((req.approval_url, req.remote_id), ('', ''))
        self.fake.fail = None
        before = len(self.fake.calls)
        actions.poll_open(connection=self.conn_a)
        actions.refresh(req, force=True)
        self.assertEqual(len(self.fake.calls), before)
        req.refresh_from_db()
        self.assertEqual(req.status, 'unavailable')
        # Clientst0r has no route that approves or executes a Rem0te action.
        from django.urls import get_resolver
        names = [str(p.pattern) for p in get_resolver().url_patterns]
        self.assertFalse(any('approve' in n and 'rem0te' in n for n in names))


class ProposedFeaturesInactiveTests(SecurityBase):
    """security_findings_v1 (proposed revision 7, P17) and ticket.create_request
    (P16) are not agreed: Clientst0r serves no capabilities document listing
    them and refuses their bodies, signed or not."""

    def signed_body(self, kind):
        event = {'contract': protocol.CONTRACT, 'event_id': 'e' * 36, 'type': kind, 'occurred_at': '2026-12-10T00:00:00.000Z',
                 'peer_id': rt.PEER_ID, 'organization_id': self.org(self.conn_a)}
        prefix = {'security.snapshot': 'rem0te-security-event-v1\n',
                  'ticket.create_request': 'rem0te-ticket-request-v1\n'}[kind]
        sig = {'alg': 'Ed25519', 'kid': rt.KID, 'sig': protocol.sign(rt.rem0te_key(), prefix + protocol.canonical_json(event))}
        key = 'security_snapshot' if kind == 'security.snapshot' else 'ticket_request'
        return {key: event, 'signature': sig}

    def test_security_snapshot_and_ticket_request_are_refused(self):
        tickets = Rem0teAlertTicket.objects.count()
        for kind in ('security.snapshot', 'ticket.create_request'):
            r = rt.signed_post(self.rc, EVENTS, self.signed_body(kind))
            self.assertEqual(r.status_code, 400, r.content)
            self.assertEqual(r.json()['error']['code'], 'UNSUPPORTED_EVENT')
            self.assertNotIn(protocol.H_RESPONSE_SIGNATURE, r.headers)
        self.assertEqual(Rem0teAlertTicket.objects.count(), tickets)
        self.assertFalse(Rem0teAlertEvent.objects.exists())

    def test_no_capabilities_document_advertises_proposed_features(self):
        from psa_ai import integration_api
        self.assertEqual(sorted(p.name for p in integration_api.urlpatterns), ['events', 'inference'])
        r = Client().get('/api/integration/v1/capabilities')
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(b'security_findings_v1', r.content)
        # Revision 3 is agreed and implemented (51.110); revisions 4-8 (P11-P18,
        # security_findings_v1 among them) are proposals and are not.
        self.assertEqual(pairing.IMPLEMENTED_REVISION, 3)

    def test_mixed_envelope_is_refused(self):
        ev = self.fake.alert_event(self.org(self.conn_a), 1)
        body = dict(ev, event=json.loads(json.dumps(ev['alert_event'])))
        r = rt.signed_post(self.rc, EVENTS, body)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Rem0teAlertEvent.objects.exists())
