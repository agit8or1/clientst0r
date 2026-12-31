import json
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from crypto_security import authorization as auth
from crypto_security.engine import cbom
from crypto_security.ingest import Fact, reconcile, store
from crypto_security.models import CryptoRecord, Observation

from .test_authorization import AuthorizationTests, turn_on

SECRET = 'MIIEvQIBADANBgkqh-not-a-real-key'


class IngestTests(AuthorizationTests):
    """Uses the authorization fixtures; only the tests below run here."""

    def setUp(self):
        turn_on(self.org, self.other)
        self.scope = self.approved(all_assets=True)

    def fact(self, **kwargs):
        return Fact(**{'category': 'vpn', 'algorithm': 'secp256r1', 'purpose': 'key_establishment',
                       'state': 'enabled', 'confidence': 'high', 'asset': self.asset, 'component': 'Tunnel A',
                       **kwargs})

    def put(self, *facts, source='import', **kwargs):
        return store(self.org, facts, source=source, **kwargs)

    def test_repeats_add_no_rows_and_changes_add_history(self):
        now = timezone.now()
        self.assertEqual(self.put(self.fact(), now=now).created, 1)
        self.assertEqual(self.put(self.fact(algorithm='prime256v1'), now=now + timedelta(hours=1)).unchanged, 1)
        record = CryptoRecord.objects.get()
        self.assertEqual((record.algorithm_key, record.algorithm_name), ('p256', 'secp256r1'))
        self.assertEqual((record.observations.count(), record.last_seen_at), (1, now + timedelta(hours=1)))
        self.assertEqual(self.put(self.fact(state='disabled'), now=now + timedelta(hours=2)).updated, 1)
        record.refresh_from_db()
        self.assertEqual((record.observations.count(), record.current.state), (2, 'disabled'))

    def test_an_older_file_does_not_replace_newer_evidence(self):
        now = timezone.now()
        self.put(self.fact(state='disabled'), now=now)
        self.put(self.fact(state='enabled', observed_at=now - timedelta(days=9)), now=now)
        self.assertEqual(CryptoRecord.objects.get().current.state, 'disabled')

    def test_nothing_is_stored_without_authorization(self):
        outcome = self.put(self.fact(asset=self.foreign), self.fact(category='email'), self.fact(algorithm=' '),
                           self.fact(state='hacked'), self.fact(observed_at=timezone.now() + timedelta(days=2)))
        self.assertEqual(dict(outcome.refused), {'other_customer': 1, 'not_authorized': 1, 'algorithm_missing': 1,
                                                 'unknown_value': 1, 'wrong_date': 1})
        self.assertFalse(CryptoRecord.objects.exists())

    def test_a_revocation_stops_the_rest_of_a_running_batch(self):
        def facts():
            yield self.fact()
            auth.revoke(self.scope, self.boss)
            yield self.fact(component='Tunnel B')
        with mock.patch('crypto_security.ingest.BLOCK', 1):
            outcome = store(self.org, facts(), source='import')
        self.assertEqual((outcome.created, dict(outcome.refused)), (1, {'not_authorized': 1}))

    def test_the_same_use_twice_in_one_block_is_one_record(self):
        now = timezone.now()
        self.put(self.fact(observed_at=now - timedelta(days=2)), self.fact(state='disabled', observed_at=now),
                 self.fact(observed_at=now - timedelta(days=1)), now=now)
        row = CryptoRecord.objects.get()
        self.assertEqual((row.current.state, row.observations.count()), ('disabled', 2))

    def test_checking_authorizations_does_not_grow_with_the_records(self):
        def reads(number):
            with CaptureQueriesContext(connection) as seen:
                self.put(*[self.fact(component=f'{number}-{i}') for i in range(number)])
            return sum('authorization' in q['sql'] and q['sql'].startswith('SELECT') for q in seen.captured_queries)
        self.assertEqual(reads(3), reads(40))

    def test_disagreement_is_flagged_and_both_sides_are_kept(self):
        self.approved(all_assets=True, source='manual')
        self.put(self.fact())
        self.put(self.fact(state='disabled'), source='manual')
        record = CryptoRecord.objects.get()
        self.assertTrue(record.conflicting)
        self.assertEqual((record.current.source, record.observations.count()), ('import', 2))
        reconcile(record, timezone.now() + timedelta(days=100))
        self.assertEqual((record.conflicting, record.current.source), (False, 'manual'))

    def test_people_and_vendors_attest_they_do_not_observe(self):
        for source in ('manual', 'vendor'):
            self.approved(all_assets=True, source=source)
            self.put(self.fact(state='observed', confidence='confirmed', component=source), source=source)
            row = Observation.objects.get(source=source)
            self.assertEqual((row.state, row.confidence), (f'{source}_attested', 'medium'))

    def test_history_survives_removal_of_the_asset(self):
        self.put(self.fact())
        self.asset.delete()
        record = CryptoRecord.objects.get()
        self.assertEqual((record.asset_id, record.asset_name), (None, 'fw-1'))


# The inherited tests already run in test_authorization.
for _name in [n for n in dir(AuthorizationTests) if n.startswith('test_')]:
    setattr(IngestTests, _name, None)


def bom(**kwargs):
    return json.dumps({'bomFormat': 'CycloneDX', 'specVersion': '1.6', **kwargs}).encode()


class CbomTests(SimpleTestCase):
    def test_reads_components_and_dependencies(self):
        found = cbom.read(bom(components=[
            {'type': 'library', 'bom-ref': 'lib', 'name': 'openssl', 'version': '3.5.0', 'components': [
                {'type': 'cryptographic-asset', 'bom-ref': 'alg', 'name': 'RSA-2048', 'cryptoProperties': {
                    'assetType': 'algorithm', 'algorithmProperties': {'cryptoFunctions': ['keygen', 'sign']}}}]},
            {'type': 'cryptographic-asset', 'bom-ref': 'tls', 'name': 'TLS', 'cryptoProperties': {
                'assetType': 'protocol', 'protocolProperties': {'type': 'tls', 'version': '1.3'}}}],
            dependencies=[{'ref': 'lib', 'dependsOn': ['alg', 'missing']}]))
        self.assertEqual([(c.name, c.kind, c.purpose) for c in found.components],
                         [('openssl', 'component', 'unknown'), ('RSA-2048', 'algorithm', 'signature'),
                          ('TLS', 'protocol', 'unknown')])
        self.assertEqual(found.dependencies, {'lib': ['alg']})

    def test_key_material_is_never_kept(self):
        found = cbom.read(bom(components=[{'type': 'cryptographic-asset', 'name': 'key', 'cryptoProperties': {
            'assetType': 'related-crypto-material',
            'relatedCryptoMaterialProperties': {'type': 'private-key', 'value': SECRET}}}]))
        self.assertEqual((found.components, found.key_material_skipped), ([], 1))
        self.assertNotIn(SECRET, repr(found))

    def test_bad_files_are_refused_without_quoting_them(self):
        deep = b'{"bomFormat":"CycloneDX","specVersion":"1.6","x":' + b'[' * 100 + b']' * 100 + b'}'
        twice = bom(components=[{'bom-ref': 'a', 'name': 'x'}, {'bom-ref': 'a', 'name': 'y'}])
        for data in (b'', b'<xml/>', b'[]', b'{"a":NaN}', b'\xff\xfe', bom(specVersion='9.9'), deep, twice,
                     b'[' * 200000, SECRET.encode()):
            with self.assertRaises(cbom.BomRefused) as caught:
                cbom.read(data)
            self.assertNotIn(SECRET, str(caught.exception))
        with mock.patch.object(cbom, 'MAX_COMPONENTS', 1), self.assertRaises(cbom.BomRefused):
            cbom.read(bom(components=[{'name': 'a'}, {'name': 'b'}]))

    def test_wrong_types_do_not_crash(self):
        found = cbom.read(bom(components=[None, 5, {'name': ['x']}, {'name': 'ok', 'cryptoProperties': 'x',
                                                                    'supplier': 3}], dependencies='x'))
        self.assertEqual([c.name for c in found.components], ['ok'])
