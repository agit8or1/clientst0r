"""
Contract ticket-rmm-v1 revision 3 (Rem0te 0.158+) next to revision 2
(Rem0te 0.30-0.157), on the ticket side (roadmap 51.111):

* the ticket analysis, alert -> ticket and action proposal suites of
  tests_rem0te run again against a revision-2 and a revision-3 peer;
* capability negotiation: with a revision-3 peer Clientst0r offers only what
  both sides support (Rem0te's `capabilities` list and Clientst0r's own
  implementation), and never the revision-3 routes it does not call;
* the Idempotency-Key header (P9) goes to revision-3 peers only, and equals
  the body's key;
* a peer at a newer revision than Clientst0r implements is used as revision 3.
"""
import json

from django.utils import timezone

from integrations.models import RMMDevice
from integrations.rem0te import client, pairing, schema, testing as rt

from .models import AnalysisJob, Rem0teAlertTicket
from .services import rmm_actions
from .tests_assist import sign_in  # noqa: F401  (Rem0teBase signs in through it)
from .tests_rem0te import EVENTS, ActionProposalTests, AlertTicketTests, AnalysisJobTests
from .tests_rem0te_rev2 import EP_A, Rev2Base

# Routes revision 3 adds that Clientst0r does not call yet (handoffs,
# diagnostics and remote launch are called since 51.113: tests_rem0te_51).
REV3_ONLY_ROUTES = ('/fixes', '/computers')


class AtRevision:
    """Pair both connections with a peer at REVISION before each test."""
    REVISION = 3
    VERSION = '0.158.0'

    def setUp(self):
        super().setUp()
        orgs = [rt.organization(pairing.organization_id(self.conn_a), 'cmbizalpha000000000000001', 'Alpha Dental'),
                rt.organization(pairing.organization_id(self.conn_b), 'cmbizbeta0000000000000001', 'Beta Law')]
        self.fake.caps = rt.capabilities(version=self.VERSION, revision=self.REVISION, organizations=orgs,
                                         model_profiles=[pairing.profile_slug(self.cheap),
                                                         pairing.profile_slug(self.big)])
        for conn in (self.conn_a, self.conn_b):
            doc = pairing.check(conn)
            self.assertTrue(doc['ok'] and doc['compatible'], doc)
            self.assertEqual((doc['contract_revision'], doc['negotiated_revision'], doc['validated_revision']),
                             (self.REVISION, self.REVISION, self.REVISION))
            conn.refresh_from_db()

    def tearDown(self):
        called = [c[1] for c in self.fake.calls if c[1].startswith(REV3_ONLY_ROUTES)]
        self.assertEqual(called, [], 'Clientst0r called a revision-3 route it does not implement')
        keyed = self.fake.idempotency_headers
        if self.REVISION >= 3:
            self.assertTrue(all(h is not None for _, h in keyed), keyed)
        else:
            self.assertTrue(all(h is None for _, h in keyed), keyed)
        super().tearDown()


class Revision2AnalysisJobTests(AtRevision, AnalysisJobTests):
    REVISION, VERSION = 2, '0.154.0'


class Revision3AnalysisJobTests(AtRevision, AnalysisJobTests):
    pass


class Revision2AlertTicketTests(AtRevision, AlertTicketTests):
    REVISION, VERSION = 2, '0.154.0'


class Revision3AlertTicketTests(AtRevision, AlertTicketTests):
    pass


class _ProposalsAtRevision(AtRevision):
    def test_computer_of_another_business_is_not_a_target(self):
        # From revision 2 Rem0te states the business itself and the check pins
        # it (TENANT_PIN), so the computers are reported under that business id
        # instead of the revision-1 test's made-up 'biz-alpha'.
        from integrations.ticket_rmm import settings
        pinned = settings(self.conn_a)['tenant_id']
        self.assertEqual(pinned, 'cmbizalpha000000000000001')
        RMMDevice.objects.filter(pk=self.device.pk).update(client_id=pinned)
        RMMDevice.objects.create(organization=self.a, connection=self.conn_a, external_id='cmendpointother00000000001',
                                 device_name='THEIRS', client_id='cmbizbeta0000000000000001', linked_asset=self.asset,
                                 data_refreshed_at=timezone.now())
        self.assertEqual([t.device.pk for t in rmm_actions.targets(self.ticket)], [self.device.pk])


class Revision2ActionProposalTests(_ProposalsAtRevision, ActionProposalTests):
    REVISION, VERSION = 2, '0.154.0'


class Revision3ActionProposalTests(_ProposalsAtRevision, ActionProposalTests):
    pass


class _Rev3Base(Rev2Base):
    def setUp(self):
        super().setUp()
        self.ticket.related_asset = self.asset_a
        self.ticket.save()
        self.revision(3, version='0.158.0')

    def headers(self, route):
        return [h for r, h in self.fake.idempotency_headers if r == route]


class IdempotencyHeaderTests(_Rev3Base):
    """P9: revision 3 accepts an Idempotency-Key header equal to the body's
    key and refuses a different one; older revisions never get it."""

    def test_job_submit_carries_the_body_key_on_revision_3_only(self):
        job = self.start()
        job.refresh_from_db()
        self.assertTrue(job.processor_job_id)
        self.assertEqual(self.headers('/jobs'), [job.idempotency_key])
        self.assertEqual(self.fake.jobs[job.idempotency_key]['idempotency_key'], job.idempotency_key)

    def test_revision_2_peer_gets_no_header(self):
        self.revision(2)
        job = self.start()
        job.refresh_from_db()
        self.assertTrue(job.processor_job_id)
        self.assertEqual(self.headers('/jobs'), [None])

    def test_proposal_carries_the_body_key(self):
        req, _ = rmm_actions.refer_fix(self.tech, self.ticket, self.device.pk, 'key-r3-spooler',
                                       description='Spooler stopped.', action_key='windows.service.start@1')
        req.refresh_from_db()
        self.assertEqual((req.status, req.remote_status), ('received', 'awaiting_approval'))
        sent = req.payload['rem0te_proposal']['idempotency_key']
        self.assertEqual(self.headers('/action-proposals'), [sent])

    def test_mismatching_header_is_refused_and_explained(self):
        # Clientst0r always sends the body's key. Rewrite the header in transit
        # to prove the revision-3 peer (the fake answers like Rem0te 0.158+)
        # refuses it, records nothing, and the refusal is explained.
        self.fake.rewrite_headers = lambda h: dict(h, **{client.IDEMPOTENCY_HEADER: 'b' * 32})
        try:
            job = self.start()
        finally:
            self.fake.rewrite_headers = None
        job.refresh_from_db()
        self.assertEqual(self.fake.jobs, {})
        self.assertEqual(job.processor_error_code, 'IDEMPOTENCY_KEY_MISMATCH')
        self.assertIn('Idempotency-Key', job.error)


class CapabilityNegotiationTests(_Rev3Base):
    def test_revision_3_lists_what_rem0te_offers_and_clientst0r_offers_only_what_both_support(self):
        doc = pairing.last_check(self.conn_a)
        self.assertEqual(doc['peer_capabilities'], sorted(rt.REV3_CAPABILITIES))
        adv = pairing.advertised(self.conn_a)
        # 51.113: handoffs, diagnostics and remote control are offered when
        # Rem0te lists them; view-only sessions never (Rem0te cannot enforce them).
        self.assertEqual(adv, {'analysis.jobs', 'signed_actions', 'alerts', 'rmm_handoff', 'diagnostics_readonly',
                               'remote_control'})
        targets = rmm_actions.targets(self.ticket)
        self.assertEqual([t.device.pk for t in targets], [self.device.pk])
        usable, reason, _ = rmm_actions.action_state(self.tech, self.ticket, targets[0], 'remote_view')
        self.assertFalse(usable)
        from integrations import ticket_rmm
        self.assertEqual([d['key'] for d in ticket_rmm.diagnostics(self.conn_a)],
                         [d['key'] for d in rt.REV3_DIAGNOSTICS])
        # Without the list (or below revision 3) none of them is offered.
        self.revision(2)
        self.assertFalse({'rmm_handoff', 'diagnostics_readonly', 'remote_control'} & pairing.advertised(self.conn_a))
        self.assertEqual(ticket_rmm.diagnostics(self.conn_a), [])

    def test_signed_actions_left_out_by_rem0te_are_not_offered(self):
        caps = [c for c in rt.REV3_CAPABILITIES if c != 'signed_actions']
        self.revision(3, version='0.158.0', capabilities=caps)
        self.assertNotIn('signed_actions', pairing.advertised(self.conn_a))
        targets = rmm_actions.targets(self.ticket)
        usable, reason, _ = rmm_actions.action_state(self.tech, self.ticket, targets[0], 'fix_low')
        self.assertFalse(usable)
        self.assertIn("doesn't offer this", reason)
        # The same features at revision 2 (no list): features alone decide, as before.
        self.revision(2)
        self.assertIn('signed_actions', pairing.advertised(self.conn_a))

    def test_revision_3_without_the_optional_list_falls_back_to_features(self):
        caps = rt.capabilities(version='0.158.0', revision=3,
                               organizations=self.fake.caps['organizations'],
                               model_profiles=self.fake.caps['model_profiles'])
        caps.pop('capabilities')
        caps.pop('diagnostics')
        self.fake.caps = caps
        doc = pairing.check(self.conn_a)
        self.conn_a.refresh_from_db()
        self.assertTrue(doc['compatible'], doc)
        self.assertNotIn('peer_capabilities', doc)
        self.assertIsNone(pairing.peer_capabilities(self.conn_a))
        self.assertEqual(pairing.advertised(self.conn_a), {'analysis.jobs', 'signed_actions', 'alerts'})

    def test_check_recorded_before_the_upgrade_keeps_working(self):
        # A revision-3 check stored by a Clientst0r that implemented only
        # revision 2 has no peer_capabilities: nothing is withdrawn on upgrade.
        mappings = dict(self.conn_a.field_mappings)
        from integrations.ticket_rmm import CAPS
        doc = dict(mappings[CAPS])
        doc.pop('peer_capabilities')
        doc.pop('negotiated_revision')
        doc['validated_revision'] = 2
        mappings[CAPS] = doc
        self.conn_a.field_mappings = mappings
        self.conn_a.save()
        self.assertEqual(pairing.negotiated_revision(self.conn_a), 3)
        self.assertEqual(pairing.advertised(self.conn_a), {'analysis.jobs', 'signed_actions', 'alerts'})

    def test_outage_keeps_the_negotiated_revision(self):
        self.fake.fail = lambda m, r: ('unreachable',)
        doc = pairing.check(self.conn_a)
        self.conn_a.refresh_from_db()
        self.assertEqual(doc['code'], 'UNREACHABLE')
        self.assertEqual((doc['negotiated_revision'], doc['peer_capabilities']),
                         (3, sorted(rt.REV3_CAPABILITIES)))
        self.assertEqual(pairing.negotiated_revision(self.conn_a), 3)


class NewerRevisionTests(_Rev3Base):
    def test_revision_4_peer_is_used_as_revision_3(self):
        newer = schema.IMPLEMENTED_REVISION + 1
        self.revision(newer, version='0.300.0', future_feature={'on': True})
        doc = pairing.last_check(self.conn_a)
        self.assertEqual((doc['contract_revision'], doc['validated_revision'], doc['negotiated_revision']),
                         (newer, 3, 3))
        self.assertEqual(doc['unknown_fields'], ['future_feature'])
        self.assertTrue(any(f'revision {newer}' in w for w in doc['warnings']))
        self.assertEqual(pairing.advertised(self.conn_a), {'analysis.jobs', 'signed_actions', 'alerts', 'rmm_handoff',
                                                           'diagnostics_readonly', 'remote_control'})
        job = self.start()
        job.refresh_from_db()
        self.assertTrue(job.processor_job_id)
        self.assertEqual(self.headers('/jobs'), [job.idempotency_key])

    def test_newer_peer_that_breaks_revision_3_is_refused_not_crashed(self):
        newer = schema.IMPLEMENTED_REVISION + 1
        caps = dict(self.fake.caps, contract_revision=newer, capabilities=['analysis.jobs', 'teleport'])
        self.fake.caps = caps
        doc = pairing.check(self.conn_a)
        self.conn_a.refresh_from_db()
        self.assertEqual(doc['code'], 'CONTRACT_MISMATCH')
        self.assertFalse(doc['compatible'])
        self.assertFalse(pairing.is_processor(self.conn_a))
        self.assertEqual(pairing.advertised(self.conn_a), set())
        self.assertNotIn('teleport', json.dumps(doc['error']))  # values are never echoed, only paths


class Revision3AlertAndPatchTests(_Rev3Base):
    def test_patch_summary_alert_on_a_revision_3_peer(self):
        ps = rt.patch_summary(failed_kbs=['KB5043080'])
        ev = self.fake.alert_event(pairing.organization_id(self.conn_a), 1, kind='REBOOT_PENDING', patch=ps,
                                   endpoint=EP_A)
        r = rt.signed_post(self.rc, EVENTS, ev)
        self.assertEqual(r.status_code, 200, r.content)
        row = Rem0teAlertTicket.objects.get()
        self.assertEqual((row.patch_summary, row.ticket.related_asset), (ps, self.asset_a))

    def test_revision_3_check_matches_rem0tes_recorded_example(self):
        ex = json.loads((schema.EXAMPLE_DIR / 'revision-3' / 'capabilities.json').read_text())
        body = ex['response']['body']
        self.assertEqual(schema.errors_from_peer('capabilities', body, 3), ([], [], 3))
        # The revision-2 schema refuses the two revision-3 lists ...
        errs = schema.errors('capabilities', body, revision=2)
        self.assertTrue(any('capabilities' in e for e in errs) and any('diagnostics' in e for e in errs), errs)
        # ... and a document claiming revision 2 while carrying them is a mismatch.
        self.fake.caps = dict(self.fake.caps, contract_revision=2)
        doc = pairing.check(self.conn_a)
        self.assertEqual(doc['code'], 'CONTRACT_MISMATCH')
        self.assertIn('revision-3 document', doc['error'])


class Revision3DeviceUnchangedTests(_Rev3Base):
    def test_computers_still_match_by_rem0te_id_only(self):
        from assets.models import Asset
        other = Asset.objects.create(organization=self.a, name='Elsewhere', hostname='FRONTDESK-01',
                                     asset_type='desktop')
        RMMDevice.objects.create(organization=self.a, connection=self.conn_a, external_id='cmendpointz0000000000000001',
                                 device_name='FRONTDESK-01', linked_asset=other, data_refreshed_at=timezone.now())
        ev = self.fake.alert_event(pairing.organization_id(self.conn_a), 1, endpoint=EP_A)
        self.assertEqual(rt.signed_post(self.rc, EVENTS, ev).status_code, 200)
        self.assertEqual(Rem0teAlertTicket.objects.get().ticket.related_asset, self.asset_a)
        self.assertFalse(AnalysisJob.objects.exists())
