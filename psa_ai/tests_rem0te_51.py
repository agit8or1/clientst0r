"""
Rem0te follow-ups from the 51.9x/51.11x reviews:

* 51.96 — one open Rem0te proposal per computer and catalog action, across
  request keys, also when two requests are created at the same moment;
* 51.114 — ticket analysis is offered only when the paired Rem0te offers it
  (`features.ticket_analysis`, and `analysis.jobs` in a revision-3 list);
* 51.113 — the revision-3 ticket-panel routes, behind the install setting
  that stays off until the cross-peer test passes (off = earlier behaviour).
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
        from integrations.rem0te import identity
        RMMDevice.objects.filter(pk=self.device.pk).update(os_type='windows')
        self.device.refresh_from_db()
        identity.set_revision3_routes(True)

    def post(self, name, data):
        return self.c.post(f'/psa/rmm/{self.ticket.ticket_number}/{name}/', data)

    def rcalls(self, route):
        return [c for c in self.fake.calls if c[1] == route]

    def test_actions_are_offered(self):
        from integrations import ticket_rmm
        from integrations.rem0te import pairing, testing as rt
        from rmm_permissions import catalog
        self.assertEqual(pairing.advertised(self.conn_a), {'analysis.jobs', 'signed_actions', 'alerts', 'rmm_handoff',
                                                           'diagnostics_readonly', 'remote_control'})
        self.assertEqual([d['key'] for d in ticket_rmm.diagnostics(self.conn_a)],
                         [d['key'] for d in rt.REV3_DIAGNOSTICS])
        self.assertEqual([catalog.rem0te_scope(k) for k in ('rmm.handoff', 'diagnostics.run',
                                                             'remote.request_control')],
                         ['handoffs:create', 'diagnostics:read', 'remote:launch'])
        target = rmm_actions.find_target(self.ticket, self.device.pk)
        for action in ('handoff', 'diagnostic', 'remote_control'):
            ok, reason, _ = rmm_actions.action_state(self.tech, self.ticket, target, action)
            self.assertTrue(ok, f'{action}: {reason}')
        ok, _, _ = rmm_actions.action_state(self.tech, self.ticket, target, 'remote_view')
        self.assertFalse(ok)  # view-only never: Rem0te cannot enforce it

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


class Revision3RoutesOffTests(_Rev3Base):
    """51.113: the setting is off by default (until the cross-peer test with
    a real Rem0te passes) and off is the earlier behaviour exactly: nothing
    offered, no revision-3 route called, no delegation scope for them."""

    def test_off_by_default(self):
        from integrations.rem0te import identity
        self.assertFalse(identity.revision3_routes_enabled())

    def test_off_offers_and_sends_nothing(self):
        from integrations import ticket_rmm
        from integrations.models import RMMDevice
        from integrations.rem0te import pairing, reconcile
        from rmm_permissions import catalog
        RMMDevice.objects.filter(pk=self.device.pk).update(os_type='windows')
        self.assertEqual(pairing.advertised(self.conn_a), {'analysis.jobs', 'signed_actions', 'alerts'})
        self.assertEqual(ticket_rmm.diagnostics(self.conn_a), [])
        for key in ('rmm.handoff', 'diagnostics.run', 'remote.request_control'):
            self.assertIsNone(catalog.rem0te_scope(key), key)
        target = rmm_actions.targets(self.ticket)[0]
        for action in ('handoff', 'diagnostic', 'remote_control', 'remote_view'):
            self.assertFalse(rmm_actions.action_state(self.tech, self.ticket, target, action)[0], action)
        base = f'/psa/rmm/{self.ticket.ticket_number}'
        self.c.post(f'{base}/launch/', {'device': self.device.pk, 'mode': 'control'})
        self.c.post(f'{base}/diagnostic/', {'device': self.device.pk, 'diagnostic': 'disk_space',
                                            'idempotency_key': 'diag-off-none'})
        reconcile.reconcile(self.conn_a)
        self.assertFalse(RMMRequest.objects.filter(kind__in=('handoff', 'diagnostic')).exists())
        self.assertEqual([c for c in self.fake.calls if c[1].startswith(('/remote', '/diagnostics', '/handoffs'))],
                         [])

    def test_switch_is_superuser_only_and_audited(self):
        from django.contrib.auth.models import User
        from audit.models import AuditLog
        from integrations.rem0te import identity, pairing
        url = '/integrations/rmm/rem0te/setup/identity/'
        self.c.post(url, {'op': 'revision3_routes', 'enabled': '1'})  # a technician
        self.assertFalse(identity.revision3_routes_enabled())
        admin = User.objects.create_superuser('r3admin', 'r3admin@example.test', 'pw-r3-admin-1!')
        self.c.force_login(admin)
        page = self.c.get('/integrations/rmm/rem0te/setup/')
        self.assertContains(page, 'data-rem0te-rev3-routes="off"')
        self.assertContains(page, 'after the cross-peer test')
        self.c.post(url, {'op': 'revision3_routes', 'enabled': '1'})
        self.assertTrue(identity.revision3_routes_enabled())
        self.assertIn('rmm_handoff', pairing.advertised(self.conn_a))
        self.c.post(url, {'op': 'revision3_routes', 'enabled': '0'})
        self.assertFalse(identity.revision3_routes_enabled())
        rows = AuditLog.objects.filter(object_type='rem0te_identity', description__startswith='Rem0te revision-3')
        self.assertEqual([r.extra_data['revision3_routes'] for r in rows.order_by('pk')], [True, False])
        self.assertEqual({r.user_id for r in rows}, {admin.pk})


def protocol_key_other():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.generate()


class Revision3FixReferralAndSummaryTests(_Rev3Base):
    """51.113: fix referrals without a catalog action (P4) with their signed
    events (P5), and the computer summary (P10), behind the same setting."""

    def setUp(self):
        super().setUp()
        from integrations.models import RMMDevice
        from integrations.rem0te import identity
        RMMDevice.objects.filter(pk=self.device.pk).update(os_type='windows')
        self.device.refresh_from_db()
        identity.set_revision3_routes(True)

    def refer(self, key='key-51-113-fix', action_key=''):
        return rmm_actions.refer_fix(self.tech, self.ticket, self.device.pk, key, title='Reinstall the driver',
                                     description='Nothing prints; call pat@alpha.test.', action_key=action_key)

    def test_referral_goes_to_fixes_as_a_staff_note(self):
        import json
        req, replay = self.refer()
        req.refresh_from_db()
        self.assertFalse(replay)
        self.assertEqual((req.status, req.remote_id), ('received', str(req.id)))
        sent = [c for c in self.fake.calls if c[1] == '/fixes']
        self.assertEqual(len(sent), 1)
        body = json.loads(sent[0][2])
        self.assertEqual(body, req.payload['rem0te_body'])
        self.assertIsNone(body['fix']['action'])          # free text never becomes a command
        self.assertNotIn('pat@alpha.test', json.dumps(body))
        self.assertEqual([c for c in self.fake.calls if c[1] == '/action-proposals'], [])
        # A replay is the original; Rem0te is not asked twice.
        again, replay = self.refer()
        self.assertTrue(replay)
        self.assertEqual(again.pk, req.pk)
        self.assertEqual(len([c for c in self.fake.calls if c[1] == '/fixes']), 1)

    def test_catalog_action_still_uses_action_proposals(self):
        req, _ = self.refer(key='key-51-113-cat', action_key=ACTION)
        req.refresh_from_db()
        self.assertIn('rem0te_proposal', req.payload)
        self.assertNotIn('rem0te_body', req.payload)
        self.assertEqual([c for c in self.fake.calls if c[1] == '/fixes'], [])

    def test_signed_events_move_the_referral_and_forgeries_do_not(self):
        from integrations.rem0te import reconcile, routes_r3, testing as rt
        req, _ = self.refer()
        view = next(iter(self.fake.fixes.values()))
        forged = self.fake.fix_event(view, 2, 'rejected', key=protocol_key_other())
        self.assertEqual(routes_r3.apply_signed_fix_event(self.conn_a, forged)[0], 401)
        self.fake.fix_events.clear()
        self.fake.fix_event(view, 2, 'approved')
        self.fake.fix_event(view, 3, 'running')
        RMMRequest.objects.filter(pk=req.pk).update(updated_at=req.updated_at.replace(year=2020))
        reconcile.reconcile(self.conn_a)
        req.refresh_from_db()
        self.assertEqual((req.status, req.last_event_sequence), ('running', 3))
        done = self.fake.fix_event(view, 4, 'succeeded', verification={
            'outcome': 'succeeded', 'observed': {'spooler': 'Running'}, 'reported_at': rt._iso_now()})
        r = rt.signed_post(self.rc, '/api/integration/v1/events', done)
        self.assertEqual((r.status_code, r.json().get('status')), (200, 'applied'), r.content)
        req.refresh_from_db()
        self.assertEqual(req.status, 'succeeded')
        self.assertIn('verify', req.status_note)
        r = rt.signed_post(self.rc, '/api/integration/v1/events', done)
        self.assertEqual(r.json().get('status'), 'duplicate')

    def test_an_answer_that_is_not_a_referral_is_refused(self):
        real = self.fake._route_r3

        def as_proposal(method, route, body, q, claims):
            resp = real(method, route, body, q, claims)
            if route == '/fixes' and method == 'POST':
                import json
                data = json.loads(resp._content)
                data.update(kind='proposal', action={'id': 'windows.service.start', 'version': 1})
                resp._content = json.dumps(data).encode()
            return resp
        with patch.object(self.fake, '_route_r3', side_effect=as_proposal):
            req, _ = self.refer()
        req.refresh_from_db()
        self.assertEqual(req.status, 'failed')
        self.assertIn('does not match', req.error)

    def test_proposal_poller_leaves_referrals_alone(self):
        from integrations.rem0te import actions
        req, _ = self.refer()
        RMMRequest.objects.filter(pk=req.pk).update(status='created', remote_id='')
        actions.poll_open(connection=self.conn_a)
        req.refresh_from_db()
        self.assertEqual(req.status, 'created')   # not "No Rem0te proposal stored"

    def test_off_refuses_a_referral_without_an_action(self):
        from integrations.rem0te import identity
        identity.set_revision3_routes(False)
        with self.assertRaises(rmm_actions.ActionRefused):
            self.refer(key='key-51-113-off')
        self.assertEqual([c for c in self.fake.calls if c[1] == '/fixes'], [])

    def test_computer_summary_is_read_on_request(self):
        from integrations.rem0te import pairing
        self.fake.computer_summary(pairing.organization_id(self.conn_a), self.device.external_id)
        page = self.c.get(f'/psa/t/{self.ticket.ticket_number}/')
        self.assertEqual([c for c in self.fake.calls if c[1].startswith('/computers/')], [])  # not on render
        r = self.c.post(f'/psa/rmm/{self.ticket.ticket_number}/computer-summary/', {'device': self.device.pk})
        self.assertEqual(r.status_code, 200, getattr(r, 'content', b'')[:300])
        self.assertContains(r, '3 (1 critical')
        self.assertEqual(r['Cache-Control'], 'no-store')
        calls = [c for c in self.fake.calls if c[1].startswith('/computers/')]
        self.assertEqual(len(calls), 1)
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='psa_ai.ComputerSummary').exists())
        self.assertIsNotNone(page)

    def test_summary_for_another_organization_is_refused(self):
        self.fake.computer_summary('org-someone-else', self.device.external_id)
        with self.assertRaises(rmm_actions.ActionRefused):
            rmm_actions.computer_summary(self.tech, self.ticket, self.device.pk)

    def test_summary_off_sends_nothing(self):
        from integrations.rem0te import identity, pairing
        identity.set_revision3_routes(False)
        self.fake.computer_summary(pairing.organization_id(self.conn_a), self.device.external_id)
        with self.assertRaises(rmm_actions.ActionRefused):
            rmm_actions.computer_summary(self.tech, self.ticket, self.device.pk)
        self.assertEqual([c for c in self.fake.calls if c[1].startswith('/computers/')], [])
