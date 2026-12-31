import copy
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from agit8or_connect import catalog as sdk
from agit8or_connect.errors import ConnectError
from assets.models import Asset
from connect.models import OutboundEvent, ProfileState
from connect.tests.test_hub_profiles import ProfileTestCase
from crypto_security import conditions, findings, peers
from crypto_security.models import (
    CollectionAuthorization,
    CryptoRecord,
    CryptoSecuritySettings,
    Finding,
    PeerRequest,
    PeerState,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on

NOW = int(time.time())


def record(number=1, **changes):
    return {'record_id': f'r{number}', 'device_id': 'dev-1', 'category': 'vpn', 'algorithm': 'RSA-1024', 'purpose': 'signature',
            'state': 'enabled', 'confidence': 'high', 'component': 'Tunnel', 'observed_at': NOW, **changes}


def message(kind, revision=1, **data):
    return {'type': kind, 'data': {'schema': f'{kind}/1', 'revision': revision, 'observed_at': NOW, **data}}


class ContractTests(SimpleTestCase):
    def test_every_schema_uses_only_checked_keywords_and_names_itself(self):
        for name, spec in peers.types().items():
            with self.subTest(name):
                errors = sdk.schema_errors(spec['schema'], {}, {})
                self.assertTrue(errors)
                self.assertFalse([e for e in errors if 'unsupported' in e])
                self.assertEqual(spec['schema']['properties']['schema'], {'const': f'{name}/1'})

    def test_every_incoming_message_has_a_handler(self):
        self.assertEqual({k for k, v in peers.types().items() if v['direction'] != 'out'}, set(peers.HANDLERS))

    def test_no_message_can_carry_a_command_or_a_secret(self):
        names = str(peers.types()).lower()
        for word in ('command', 'script', 'password', 'private_key', 'psk', 'token'):
            self.assertNotIn(f"'{word}'", names)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PeerTests(ProfileTestCase):
    def setUp(self):
        super().setUp()
        turn_on(self.org_a)
        self.asset = Asset.objects.create(organization=self.org_a, name='FW-1')
        self.boss = User.objects.create_superuser('crypto-boss', password='pw-boss-1')
        now = timezone.now()
        self.scope = CollectionAuthorization.objects.create(
            organization=self.org_a, source='connect', all_assets=True, categories=['vpn'], justification='x', status='approved',
            effective_from=now - timedelta(days=1), expires_at=now + timedelta(days=30))
        ProfileState.objects.create(connection=self.conn, organization=self.org_a, profile='p', schema='s', subject_id='dev-1',
                                    state='online', received_at=now, asset=self.asset, link_status='confirmed')
        self.offer()

    def offer(self):
        """What a later release would do once the other side supports the contract."""
        patch = mock.patch.object(peers, 'OFFERED', frozenset({peers.CONTRACT}))
        patch.start()
        self.addCleanup(patch.stop)
        self.conn.negotiated_extensions = {**self.conn.negotiated_extensions, peers.CONTRACT: 1}
        self.conn.save(update_fields=['negotiated_extensions'])

    def ok(self, env, **more):
        status, body = self.send(env, **more)
        self.assertEqual(status, 200, body)
        return body['outcome'] if 'outcome' in body else body['status']

    def sent(self):
        return OutboundEvent.objects.filter(event_type__startswith='crypto.')

    def test_nothing_is_offered_or_taken_today(self):
        with mock.patch.object(peers, 'OFFERED', frozenset()):
            self.assertNotEqual(self.send(message('crypto.inventory.snapshot', records=[record()]))[0], 200)
            from connect import identity
            self.assertNotIn(peers.CONTRACT, identity.document()['extensions'])
            self.client.force_login(self.boss)
            page = self.client.get(reverse('crypto_security:peer_list', args=[self.org_a.pk]))
            self.assertContains(page, 'Integration pending')
        self.assertFalse(CryptoRecord.objects.exists())

    def test_a_snapshot_is_stored_for_the_linked_asset_only(self):
        env = message('crypto.inventory.snapshot', records=[record(), record(2, device_id='stranger')])
        self.assertEqual(self.ok(env), 'applied')
        row = CryptoRecord.objects.get()
        self.assertEqual((row.organization, row.asset, row.current.source), (self.org_a, self.asset, 'connect'))
        self.assertIn('devices not linked: 1', PeerState.objects.get().last_result)

    def test_repeated_old_and_contradicting_messages_change_nothing(self):
        env = message('crypto.inventory.delta', 5, records=[record()])
        self.assertEqual(self.ok(env, event_id='11111111-1111-4111-8111-111111111111'), 'applied')
        self.assertEqual(self.send(env, event_id='11111111-1111-4111-8111-111111111111')[1]['status'], 'duplicate')
        self.assertEqual(self.ok(env), 'unchanged')
        self.assertEqual(self.ok(message('crypto.inventory.delta', 4, records=[record(3)])), 'stale')
        self.assertEqual(self.ok(message('crypto.inventory.delta', 5, records=[record(4)])), 'conflict')
        self.assertEqual(CryptoRecord.objects.count(), 1)

    def test_a_record_that_is_gone_becomes_unknown_not_solved(self):
        self.ok(message('crypto.inventory.delta', 1, records=[record()]))
        self.ok(message('crypto.inventory.delta', 2, records=[], removed=['r1']))
        row = CryptoRecord.objects.get()
        self.assertIsNone(row.retired_at)
        self.assertLessEqual(row.current.fresh_until, timezone.now())

    def test_authorization_is_checked_when_the_message_is_handled(self):
        CollectionAuthorization.objects.update(status='revoked')
        self.ok(message('crypto.inventory.snapshot', records=[record()]))
        self.assertFalse(CryptoRecord.objects.exists())
        self.assertIn('refused: 1', PeerState.objects.get().last_result)

    def test_pause_switch_and_the_stop_of_the_other_side_hold(self):
        env = message('crypto.inventory.snapshot', records=[record()])
        CryptoSecuritySettings.objects.update(integrations_enabled=False)
        self.assertEqual(self.send(env)[0], 403)
        CryptoSecuritySettings.objects.update(integrations_enabled=True)
        self.assertEqual(self.ok(message('crypto.authorization.revoked')), 'revoked')
        self.assertEqual(self.send(env)[0], 403)
        self.client.force_login(self.boss)
        page, peer = reverse('crypto_security:peer_list', args=[self.org_a.pk]), PeerState.objects.get()
        self.client.post(page, {'peer': peer.pk, 'paused': '0'})
        self.assertEqual(self.ok(env), 'applied')
        self.client.post(page, {'peer': peer.pk, 'paused': '1'})
        self.assertEqual(self.sent().get().event_type, 'crypto.authorization.revoked')
        self.assertEqual(self.send(message('crypto.inventory.delta', 9, records=[record(2)]))[0], 403)

    def test_a_customer_without_a_grant_is_refused(self):
        self.assertNotEqual(self.send(message('crypto.inventory.snapshot', records=[record()]), tenant='cust-9')[0], 200)
        self.assertFalse(CryptoRecord.objects.exists())

    def test_wrong_data_and_key_material_are_refused(self):
        bad = [record(state='broken'), record(component='-----BEGIN PRIVATE KEY-----'), record(observed_at='now')]
        for row in bad:
            self.assertEqual(self.send(message('crypto.inventory.snapshot', records=[row]))[0], 400, row)
        env = message('crypto.inventory.snapshot', records=[{**record(), 'password': 'x'}])
        self.assertEqual(self.ok(env), 'applied')           # an undeclared member is dropped unread

    def test_status_and_capabilities_are_shown(self):
        self.ok(message('crypto.capabilities', categories=['vpn'], collector='2.0', can_remediate=True))
        self.ok(message('crypto.collection.status', state='partial', message='Two devices are off'))
        self.ok(message('crypto.integration.health', state='degraded'))
        row = PeerState.objects.get()
        self.assertEqual((row.categories, row.can_remediate, row.collection, row.health), (['vpn'], True, 'partial', 'degraded'))
        self.assertIn('application', {found.code for found in conditions.of_customer(self.org_a, timezone.now())})

    def asked(self):
        self.ok(message('crypto.capabilities', categories=['vpn'], can_remediate=True))
        self.ok(message('crypto.inventory.snapshot', records=[record()]))
        findings.refresh(self.org_a)
        finding = Finding.objects.get()
        self.client.force_login(self.boss)
        detail = reverse('crypto_security:finding_detail', args=[self.org_a.pk, finding.number])
        self.assertContains(self.client.get(detail), 'to plan this change')
        self.client.post(reverse('crypto_security:peer_request', args=[self.org_a.pk, finding.number]), {'peer': PeerState.objects.get().pk})
        return finding, PeerRequest.objects.get()

    def test_a_request_is_sent_once_and_done_never_closes_the_finding(self):
        finding, row = self.asked()
        sent = self.sent().get().envelope['data']
        self.assertEqual((sent['request_id'], sent['device_ids']), (str(row.uid), ['dev-1']))
        with self.assertRaises(ValidationError):
            peers.ask_for_change(row.peer, finding, self.boss)
        self.ok(message('crypto.remediation.status', request_id=str(row.uid), state='done'))
        row.refresh_from_db()
        finding.refresh_from_db()
        self.assertEqual((row.state, finding.is_open), ('done', True))
        fixed = [record(1, state='removed', observed_at=NOW + 60), record(2, algorithm='ML-DSA-65', observed_at=NOW + 60)]
        self.ok(message('crypto.verification.evidence', request_id=str(row.uid), records=fixed))
        findings.refresh(self.org_a)
        finding.refresh_from_db()
        self.assertEqual(finding.status, 'resolved')
        self.assertEqual(self.send(message('crypto.remediation.status', request_id='no-such', state='done'))[0], 404)

    def test_references_carry_names_and_no_rules_or_records(self):
        finding, row = self.asked()
        peers.send_policy(row.peer)
        peers.send_finding(row.peer, finding)
        sent = self.sent().get(event_type='crypto.policy.reference').envelope['data']
        self.assertEqual(set(sent), {'schema', 'revision', 'observed_at', 'policy', 'version', 'title'})
        with self.assertRaises(ConnectError):
            peers.validate('crypto.policy.reference', copy.deepcopy({**sent, 'policy': 'a b'}))
