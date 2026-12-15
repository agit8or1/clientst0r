"""
Rem0te follow-ups from the 51.9x/51.11x reviews:

* 51.96 — one open Rem0te proposal per computer and catalog action, across
  request keys, also when two requests are created at the same moment;
* 51.114 — ticket analysis is offered only when the paired Rem0te offers it
  (`features.ticket_analysis`, and `analysis.jobs` in a revision-3 list).
"""
from unittest.mock import patch

from django.db import IntegrityError

from .models import RMMRequest
from .services import profiles, rmm_actions
from .tests_rem0te_rev3 import _Rev3Base

ACTION = 'windows.service.start@1'


class OpenProposalLockTests(_Rev3Base):
    def refer(self, key, user=None):
        return rmm_actions.refer_fix(user or self.tech, self.ticket, self.device.pk, key,
                                     description='Spooler stopped.', action_key=ACTION)

    def test_proposal_holds_the_lock_and_a_second_key_is_refused(self):
        req, _ = self.refer('key-51-96-first')
        req.refresh_from_db()
        target = rmm_actions.find_target(self.ticket, self.device.pk)
        self.assertEqual(req.open_proposal_lock, rmm_actions.proposal_lock(target, req.payload['rem0te_proposal']))
        with self.assertRaises(rmm_actions.ActionRefused) as ctx:
            self.refer('key-51-96-second')
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn(self.ticket.ticket_number, ctx.exception.message)
        # A replay of the same key is the original, not a duplicate.
        again, replay = self.refer('key-51-96-first')
        self.assertTrue(replay)
        self.assertEqual(again.pk, req.pk)
        self.assertEqual(RMMRequest.objects.filter(kind=RMMRequest.KIND_FIX).count(), 1)
        self.assertEqual(len([c for c in self.fake.calls if c[1] == '/action-proposals']), 1)

    def test_concurrent_requests_with_different_keys_send_one_proposal(self):
        # The friendly pre-check runs before either row exists (both requests
        # read at the same moment): the unique lock decides.
        with patch.object(rmm_actions, '_refuse_duplicate_proposal'):
            first, _ = self.refer('key-51-96-race-a')
            with self.assertRaises(rmm_actions.ActionRefused) as ctx:
                self.refer('key-51-96-race-b')
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(list(RMMRequest.objects.filter(kind=RMMRequest.KIND_FIX).values_list('pk', flat=True)),
                         [first.pk])
        self.assertEqual(len([c for c in self.fake.calls if c[1] == '/action-proposals']), 1)

    def test_lock_is_unique_in_the_database(self):
        req, _ = self.refer('key-51-96-db')
        req.refresh_from_db()
        clone = RMMRequest(organization=req.organization, ticket=req.ticket, connection=req.connection,
                           device_external_id=req.device_external_id, tenant_id=req.tenant_id, actor=req.actor,
                           kind=req.kind, payload_digest='x', idempotency_key='other-key-1',
                           open_proposal_lock=req.open_proposal_lock)
        with self.assertRaises(IntegrityError):
            clone.save()

    def test_closed_proposal_releases_the_lock(self):
        req, _ = self.refer('key-51-96-closed')
        RMMRequest.objects.filter(pk=req.pk).update(status='rejected')
        nxt, replay = self.refer('key-51-96-next')
        self.assertFalse(replay)
        req.refresh_from_db()
        nxt.refresh_from_db()
        self.assertIsNone(req.open_proposal_lock)
        self.assertTrue(nxt.open_proposal_lock)

    def test_non_proposals_hold_no_lock(self):
        req, _ = self.refer('key-51-96-only')
        self.assertFalse(RMMRequest.objects.exclude(pk=req.pk).exclude(open_proposal_lock=None).exists())


class AnalysisAvailabilityTests(_Rev3Base):
    def ok(self):
        return profiles.availability(self.ticket, self.tech, 'analyze')

    def test_offered_when_rem0te_offers_analysis(self):
        ok, reasons = self.ok()
        self.assertTrue(ok, reasons)
        self.assertTrue(profiles.processor_offers_analysis(self.conn_a))

    def test_revision_3_list_without_analysis_jobs(self):
        from integrations.rem0te import testing as rt
        self.revision(3, version='0.158.0', capabilities=[c for c in rt.REV3_CAPABILITIES if c != 'analysis.jobs'])
        ok, reasons = self.ok()
        self.assertFalse(ok)
        self.assertTrue(any('does not offer ticket analysis' in r for r in reasons), reasons)
        r = self.preview('analyze').json()
        self.assertFalse(r['available'])
        jobs_before = len([c for c in self.fake.calls if c[1] == '/jobs'])
        self.assertEqual(self.submit({'mode': 'analyze', 'idempotency_key': 'k' * 16,
                                      'evidence_digest': 'x'}).status_code, 403)
        self.assertEqual(len([c for c in self.fake.calls if c[1] == '/jobs']), jobs_before)

    def test_features_without_ticket_analysis_any_revision(self):
        from integrations.rem0te import testing as rt
        for rev in (2, 3):
            with self.subTest(revision=rev):
                feats = dict(rt.capabilities()['features'], ticket_analysis=False)
                self.revision(rev, version='0.158.0' if rev == 3 else '0.30.1', features=feats)
                ok, reasons = self.ok()
                self.assertFalse(ok)
                self.assertTrue(any('does not offer ticket analysis' in r for r in reasons), reasons)

    def test_revision_2_unchanged(self):
        self.revision(2)
        ok, reasons = self.ok()
        self.assertTrue(ok, reasons)


class Revision3RouteTests(_Rev3Base):
    """51.113: handoff (P7), read-only diagnostics (P2/P3) and remote launch
    (P6) from the ticket panel to a revision-3 Rem0te that lists them."""

    def setUp(self):
        super().setUp()
        from integrations.models import RMMDevice
        RMMDevice.objects.filter(pk=self.device.pk).update(os_type='windows')
        self.device.refresh_from_db()

    def post(self, name, data):
        return self.c.post(f'/psa/rmm/{self.ticket.ticket_number}/{name}/', data)

    def rcalls(self, route):
        return [c for c in self.fake.calls if c[1] == route]

    def test_actions_are_offered(self):
        target = rmm_actions.find_target(self.ticket, self.device.pk)
        for action in ('handoff', 'diagnostic', 'remote_control'):
            ok, reason, _ = rmm_actions.action_state(self.tech, self.ticket, target, action)
            self.assertTrue(ok, f'{action}: {reason}')

    def test_handoff_is_recorded_by_rem0te(self):
        import json
        page = self.c.get(f'/psa/rmm/{self.ticket.ticket_number}/handoff/', {'device': self.device.pk})
        self.assertEqual(page.status_code, 200)
        data = {'device': self.device.pk, 'idempotency_key': page.context['idempotency_key'],
                'context_digest': page.context['context_digest'], 'note': 'Call pat@alpha.test first'}
        self.assertEqual(self.post('handoff', data).status_code, 302)
        req = RMMRequest.objects.get(kind='handoff')
        self.assertEqual(req.status, 'sent')
        self.assertTrue(req.remote_id.startswith('cmnote'))
        sent = json.loads(self.rcalls('/handoffs')[0][2])
        self.assertEqual(sent, req.payload['rem0te_body'])
        self.assertEqual(sent['request_id'], str(req.id))
        self.assertEqual(sent['rem0te_endpoint_id'], self.device.external_id)
        self.assertNotIn('pat@alpha.test', json.dumps(sent))
        self.assertNotIn('hunter2', json.dumps(sent))
        # A double submit is the same request; Rem0te is not asked twice.
        self.post('handoff', data)
        self.assertEqual(RMMRequest.objects.filter(kind='handoff').count(), 1)
        self.assertEqual(len(self.rcalls('/handoffs')), 1)

    def test_diagnostic_result_arrives_by_signed_event(self):
        from integrations.rem0te import reconcile, routes_r3, testing as rt
        r = self.post('diagnostic', {'device': self.device.pk, 'diagnostic': 'disk_space',
                                     'idempotency_key': 'diag-51-113-key'})
        self.assertEqual(r.status_code, 302)
        req = RMMRequest.objects.get(kind='diagnostic')
        self.assertEqual((req.status, req.remote_id), ('received', str(req.id)))
        view = next(iter(self.fake.diagnostics.values()))
        self.assertEqual(view['diagnostic'], 'disk_space')
        result = {'drives': [{'letter': 'C:', 'freeGb': 21.4}], 'owner': 'pat@alpha.test'}
        # A forged event (another key) is refused; the request does not move.
        forged = self.fake.diagnostic_event(view, 2, 'completed', result=result,
                                            key=protocol_key_other())
        self.assertEqual(routes_r3.apply_signed_diagnostic_event(self.conn_a, forged)[0], 401)
        self.fake.diag_events.clear()
        self.fake.diagnostic_event(view, 2, 'running')
        self.fake.diagnostic_event(view, 3, 'completed', result=result)
        RMMRequest.objects.filter(pk=req.pk).update(updated_at=req.updated_at.replace(year=2020))
        reconcile.reconcile(self.conn_a)
        req.refresh_from_db()
        self.assertEqual(req.status, 'completed')
        self.assertIn('21.4', req.result_text)
        self.assertNotIn('pat@alpha.test', req.result_text)  # redacted like every RMM result
        self.assertEqual(req.last_event_sequence, 3)
        # Pushed again: a duplicate, nothing changes.
        again = self.fake.diag_events[view['request_id']][-1]
        r = rt.signed_post(self.rc, '/api/integration/v1/events', again)
        self.assertEqual((r.status_code, r.json().get('status')), (200, 'duplicate'), r.content)

    def test_unknown_diagnostic_is_refused_before_sending(self):
        r = self.post('diagnostic', {'device': self.device.pk, 'diagnostic': 'format_disk',
                                     'idempotency_key': 'diag-51-113-bad'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(RMMRequest.objects.filter(kind='diagnostic').exists())
        self.assertEqual(self.rcalls('/diagnostics/requests'), [])

    def test_remote_control_launch_redirects_to_rem0te_once(self):
        r = self.post('launch', {'device': self.device.pk, 'mode': 'control'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith('https://rem0te.example.com/integration-launch/'))
        self.assertEqual(r['Cache-Control'], 'no-store')
        from audit.models import AuditLog
        row = AuditLog.objects.filter(object_type='psa_ai.RemoteLaunch').latest('pk')
        self.assertTrue(row.success)
        self.assertNotIn('integration-launch', row.description + str(row.extra_data))  # the URL is never stored

    def test_launch_to_another_host_is_refused(self):
        self.fake.launch_host = 'evil.example.net'
        r = self.post('launch', {'device': self.device.pk, 'mode': 'control'})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('evil.example.net', r['Location'])
        from audit.models import AuditLog
        self.assertFalse(AuditLog.objects.filter(object_type='psa_ai.RemoteLaunch').latest('pk').success)

    def test_view_only_is_never_offered(self):
        r = self.post('launch', {'device': self.device.pk, 'mode': 'view'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rcalls('/remote/launch'), [])

    def test_not_listed_or_revision_2_sends_nothing(self):
        from integrations.rem0te import testing as rt
        for rev, caps in ((3, ['analysis.jobs', 'signed_actions']), (2, None)):
            with self.subTest(revision=rev):
                over = {'capabilities': caps} if caps is not None else {}
                self.revision(rev, version='0.158.0' if rev == 3 else '0.30.1', **over)
                targets = rmm_actions.targets(self.ticket)
                for action in ('handoff', 'diagnostic', 'remote_control'):
                    self.assertFalse(rmm_actions.action_state(self.tech, self.ticket, targets[0], action)[0], action)
                self.post('launch', {'device': self.device.pk, 'mode': 'control'})
                self.post('diagnostic', {'device': self.device.pk, 'diagnostic': 'disk_space',
                                         'idempotency_key': f'diag-r{rev}-none'})
        self.assertEqual([c for c in self.fake.calls if c[1] in ('/remote/launch', '/diagnostics/requests',
                                                                 '/handoffs')], [])
        self.assertIsNotNone(rt)


def protocol_key_other():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.generate()
