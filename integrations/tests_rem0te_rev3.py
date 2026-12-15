"""
Contract ticket-rmm-v1 revision 3 (Rem0te 0.158+, vendored from 0.194.3;
roadmap 51.110): Rem0te's recorded revision-3 exchanges
(contract/examples/revision-3, TEST-ONLY keys) reproduced with Clientst0r's
own primitives and validated against the vendored schemas, the per-revision
schema lookup, and pairing with revision 2, 3 and newer peers.
"""
import json

from django.test import SimpleTestCase

from integrations.rem0te import protocol, schema

from .tests_rem0te_rev2 import _Rem0teCase, body_bytes, key

EX3 = schema.EXAMPLE_DIR / 'revision-3'
INDEX3 = json.loads((EX3 / 'index.json').read_text())

# Each revision-3 example's request and response body, by schema.
REQUEST_SCHEMA = {
    'diagnostic-request': 'diagnostic-request', 'fix-request.proposal': 'fix-request',
    'fix-request.referral': 'fix-request', 'handoff': 'handoff-request', 'remote-launch': 'remote-launch-request',
    'event.diagnostic-completed': 'signed-diagnostic-event', 'event.fix-approved': 'signed-fix-event',
    'event.fix-succeeded': 'signed-fix-event', 'error.idempotency-key-mismatch': 'diagnostic-request',
    'error.remote-launch-view-only': 'remote-launch-request',
}
RESPONSE_SCHEMA = {
    'capabilities': 'capabilities', 'computer-summary': 'computer-summary',
    'diagnostic-request': 'diagnostic-request-view', 'fix-request.proposal': 'fix-view',
    'fix-request.referral': 'fix-view', 'handoff': 'handoff', 'remote-launch': 'remote-launch',
    'error.idempotency-key-mismatch': 'error', 'error.remote-launch-view-only': 'error',
}


def example3(name):
    return json.loads((EX3 / name).read_text())


class Revision3ExampleTests(SimpleTestCase):
    def test_index_is_revision_3(self):
        self.assertEqual((INDEX3['contract'], INDEX3['contract_revision']), ('ticket-rmm-v1', 3))
        self.assertEqual(len(INDEX3['examples']), 12)

    def test_every_example_validates_against_the_vendored_schemas(self):
        n = 0
        for e in INDEX3['examples']:
            x, stem = example3(e['file']), e['file'][:-len('.json')]
            for side, names in (('request', REQUEST_SCHEMA), ('response', RESPONSE_SCHEMA)):
                if stem in names:
                    self.assertEqual(schema.errors(names[stem], x[side]['body']), [], f'{stem} {side}')
                    n += 1
        self.assertEqual(n, 19)

    def test_request_signatures_reproduce_byte_for_byte(self):
        signed = 0
        for e in INDEX3['examples']:
            req = example3(e['file'])['request']
            h = {k.lower(): v for k, v in req['headers'].items()}
            to_rem0te = e['direction'] == 'clientst0r_to_rem0te'
            priv = protocol.load_private_key(key('clientst0r-request.TEST-ONLY.pem' if to_rem0te
                                                 else 'rem0te-self.TEST-ONLY.pem'))
            audience = INDEX3['peer']['audience'] if to_rem0te else INDEX3['peer']['peer_audience']
            msg = protocol.request_signing_string(audience, req['method'], req['path'], h['rem0te-timestamp'],
                                                  h['rem0te-nonce'], protocol.sha256_hex(body_bytes(req.get('body'))))
            self.assertEqual(protocol.sign(priv, msg), h['rem0te-signature'], e['name'])
            self.assertEqual(h['rem0te-key-id'], INDEX3['peer']['request_key_id'] if to_rem0te
                             else INDEX3['rem0te']['key_id'], e['name'])
            signed += 1
        self.assertEqual(signed, 12)

    def test_idempotency_header_equals_the_body_key_or_is_refused(self):
        ok = example3('diagnostic-request.json')['request']
        self.assertEqual(ok['headers']['idempotency-key'], ok['body']['idempotency_key'])
        bad = example3('error.idempotency-key-mismatch.json')
        self.assertNotEqual(bad['request']['headers']['idempotency-key'], bad['request']['body']['idempotency_key'])
        self.assertEqual((bad['response']['status'], bad['response']['body']['error']['code']),
                         (400, 'IDEMPOTENCY_KEY_MISMATCH'))

    def test_revision_3_events_are_signed_as_job_events(self):
        keys = protocol.keyring([{'kid': 'rem0te-example-1', 'public_key_pem': key('rem0te-self.pub.pem')}])
        for name in ('event.diagnostic-completed.json', 'event.fix-approved.json', 'event.fix-succeeded.json'):
            body = example3(name)['request']['body']
            self.assertEqual(protocol.verify_event_signature(body['event'], body['signature'], keys), '', name)
            self.assertNotEqual(protocol.verify_event_signature(body['event'], body['signature'], keys, alert=True),
                                '', name)

    def test_capabilities_lists_are_revision_3_only(self):
        caps = example3('capabilities.json')['response']['body']
        self.assertEqual(caps['contract_revision'], 3)
        self.assertNotIn('remote_view', caps['capabilities'])  # view-only is not enforced on Rem0te's launch path
        self.assertEqual(schema.errors_from_peer('capabilities', caps, 3), ([], [], 3))
        errs = schema.errors('capabilities', caps, revision=2)
        self.assertIn('capabilities: unknown field', errs)
        self.assertIn('diagnostics: unknown field', errs)


class SchemaRevisionLookupTests(SimpleTestCase):
    def test_each_revision_gets_its_own_copy(self):
        self.assertNotIn('capabilities', schema.load('capabilities', 2)['properties'])
        self.assertIn('capabilities', schema.load('capabilities', 3)['properties'])
        self.assertNotIn('contract_revision', schema.load('capabilities', 1)['properties'])
        # Unchanged schemas are the same file in every revision.
        self.assertEqual(schema.load('job-request', 1), schema.load('job-request', 3))

    def test_schemas_a_revision_introduced_do_not_exist_below_it(self):
        for name in ('fix-request', 'diagnostic-request', 'remote-launch', 'handoff-request', 'computer-summary'):
            schema.load(name, 3)
            with self.assertRaises(KeyError):
                schema.load(name, 2)
        with self.assertRaises(KeyError):
            schema.load('patch-summary', 1)
        for rev in (0, schema.IMPLEMENTED_REVISION + 1):
            with self.assertRaises(KeyError):
                schema.load('job-request', rev)

    def test_reported_revision_is_tried_first(self):
        # A revision-2 document is also valid revision 3 (optional fields);
        # it is recorded as the revision the peer reports.
        caps = json.loads((schema.EXAMPLE_DIR / 'capabilities.json').read_text())['response']['body']
        self.assertEqual(schema.errors_from_peer('capabilities', caps, 2), ([], [], 2))
        self.assertEqual(schema.errors_from_peer('capabilities', dict(caps, contract_revision=3), 3), ([], [], 3))
        self.assertEqual(schema.negotiated(2), 2)
        self.assertEqual(schema.negotiated(3), 3)
        self.assertEqual(schema.negotiated(9), schema.IMPLEMENTED_REVISION)
        self.assertEqual(schema.negotiated(None), 1)


class Revision3PairingTests(_Rem0teCase):
    def rev3(self, **over):
        return self.rev2(**dict({'contract_revision': 3, 'rem0te_version': '0.158.0',
                                 'capabilities': ['analysis.jobs', 'rmm_handoff', 'diagnostics_readonly',
                                                  'remote_control', 'signed_actions'],
                                 'diagnostics': []}, **over))

    def test_revision_3_peer_pairs_strictly_and_binds_its_business(self):
        self.fake.caps = self.rev3()
        doc = self.check()
        self.assertTrue(doc['ok'] and doc['compatible'], doc)
        self.assertEqual((doc['contract_revision'], doc['validated_revision'], doc['negotiated_revision']), (3, 3, 3))
        self.assertEqual(doc['unknown_fields'], [])
        self.assertFalse(any('revision 3' in w for w in doc['warnings']), doc['warnings'])
        self.assertEqual(doc['business_binding']['status'], 'match')
        self.assertEqual(doc['peer_capabilities'],
                         ['analysis.jobs', 'diagnostics_readonly', 'remote_control', 'rmm_handoff', 'signed_actions'])
        from integrations.rem0te import pairing, setup
        self.assertEqual(pairing.advertised(self.conn), {'analysis.jobs', 'signed_actions', 'alerts', 'rmm_handoff',
                                                         'diagnostics_readonly', 'remote_control'})
        contract = next(i for i in setup.checklist(self.conn) if i['key'] == 'contract')
        self.assertIn('uses revision 3', contract['detail'])
        self.assertIn('implements 1–3', contract['detail'])

    def test_revision_2_peer_unchanged(self):
        self.fake.caps = self.rev2()
        doc = self.check()
        self.assertEqual((doc['contract_revision'], doc['validated_revision'], doc['negotiated_revision']), (2, 2, 2))
        self.assertNotIn('peer_capabilities', doc)
        from integrations.rem0te import pairing, setup
        contract = next(i for i in setup.checklist(self.conn) if i['key'] == 'contract')
        self.assertIn('uses revision 2', contract['detail'])
        self.assertEqual(pairing.negotiated_revision(self.conn), 2)

    def test_unknown_capability_name_in_revision_3_is_refused(self):
        self.fake.caps = self.rev3(capabilities=['analysis.jobs', 'teleport'])
        doc = self.check()
        self.assertEqual(doc['code'], 'CONTRACT_MISMATCH')
        self.assertFalse(doc['compatible'])

    def test_revision_2_claim_with_revision_3_fields_is_refused(self):
        self.fake.caps = self.rev3(contract_revision=2)
        doc = self.check()
        self.assertEqual(doc['code'], 'CONTRACT_MISMATCH')
        self.assertIn('revision-3 document', doc['error'])
