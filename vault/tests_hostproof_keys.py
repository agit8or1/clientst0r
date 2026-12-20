"""High-security vault: personal recovery kits, fingerprint pins, key-pair rotation,
M-of-N recovery and My Vault items — roadmap 151.16 / 151.19 (server side).

The browser's cryptography is reimplemented with ``cryptography`` in
vault.tests_hostproof (BrowserKey, seal, encrypt_item ...); the browser module
itself is tested under Node (vault/tests_js/hpcrypto.test.js, including Shamir
splitting and combining). These tests drive the real views with the Django test
client on SQLite and check what the server accepts, refuses, stores and audits.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from django.contrib.auth.models import User
from django.urls import reverse

from audit.models import AuditLog
from vault.models import PersonalVault
from vault.models_hostproof import (
    ClientSideProtectedError, ProtectedPersonalItem, ProtectedSecretKey, VaultKeyPin, VaultKeyRotationWrap,
    VaultRecoveryKey, VaultRecoveryRequest, VaultRecoveryShare, VaultRecoveryShareRelease, VaultUserKeypair,
)
from vault.policy import AccessRequest, decide
from vault.tests_hostproof import (
    PASSPHRASE, BrowserKey, _Base, _all_text_in_database, _post_json, _step_up, b64, decrypt_item, encrypt_item,
    open_sealed, seal, unlock_record,
)


def kit_wrap(key: BrowserKey, user_id, version):
    """The browser's createRecoveryKit, reimplemented: (code bytes, record)."""
    code = os.urandom(32)
    kit_id = hashlib.sha256(b'cs0r-hp-kit-id-1|' + code).hexdigest()[:32]
    aes = HKDF(hashes.SHA256(), 32, b'\0' * 32, f'cs0r-hp-kit-1|{user_id}|{version}'.encode()).derive(code)
    iv = os.urandom(12)
    ct = AESGCM(aes).encrypt(iv, key.pkcs8(), f'cs0r-hp-kit-1|{user_id}|{version}|{kit_id}'.encode())
    return code, {'kit_id': kit_id, 'kit_wrapped_private_key': b64(ct), 'kit_wrap_iv': b64(iv)}


def pin_mac(hex_byte='a'):
    return hex_byte * 64


class KitTests(_Base):
    def test_kit_needs_step_up_stores_only_the_wrap_and_is_audited(self):
        key = self.enrol(self.alice)
        code, record = kit_wrap(key, self.alice.pk, 1)
        c = self.client_for(self.alice, step_up=False)
        r = _post_json(c, reverse('vault:hp_kit_set'), {'version': 1, **record})
        self.assertEqual((r.status_code, r.json()['code']), (403, 'step_up_required'))
        _step_up(c)
        r = _post_json(c, reverse('vault:hp_kit_set'), {'version': 1, **record})
        self.assertEqual(r.status_code, 200, r.content)
        kp = VaultUserKeypair.objects.get(user=self.alice)
        self.assertEqual(kp.kit_id, record['kit_id'])
        self.assertIsNotNone(kp.kit_created_at)
        text = _all_text_in_database()
        self.assertNotIn(base64.b32encode(code).decode().rstrip('='), text)
        self.assertNotIn(b64(code), text)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_hp_kit_created').exists())
        # the owner's state delivers the (still encrypted) kit wrap
        state = c.get(reverse('vault:hostproof_state')).json()['keypair']
        self.assertTrue(state['has_kit'])
        self.assertEqual(state['kit_wrapped_private_key'], record['kit_wrapped_private_key'])

    def test_kit_shape_and_version_checks(self):
        key = self.enrol(self.alice)
        _code, record = kit_wrap(key, self.alice.pk, 1)
        c = self.client_for(self.alice)
        for body in ({'version': 2, **record}, {'version': 1, **record, 'kit_id': 'xyz'},
                     {'version': 1, **record, 'kit_wrap_iv': b64(b'1' * 8)},
                     {'version': 1, **record, 'kit_wrapped_private_key': b64(b'1' * 20)}):
            self.assertIn(_post_json(c, reverse('vault:hp_kit_set'), body).status_code, (400, 409))
        self.assertEqual(VaultUserKeypair.objects.get(user=self.alice).kit_id, '')

    def test_using_the_kit_sets_a_new_passphrase_with_step_up(self):
        key = self.enrol(self.alice)
        _code, record = kit_wrap(key, self.alice.pk, 1)
        c = self.client_for(self.alice)
        self.assertEqual(_post_json(c, reverse('vault:hp_kit_set'), {'version': 1, **record}).status_code, 200)
        new = key.wrap('a brand new passphrase 151')
        c2 = self.client_for(self.alice, step_up=False)
        r = _post_json(c2, reverse('vault:hp_rewrap'), {'version': 1, 'via_kit': True, **new})
        self.assertEqual((r.status_code, r.json()['code']), (403, 'step_up_required'))
        _step_up(c2)
        r = _post_json(c2, reverse('vault:hp_rewrap'), {'version': 1, 'via_kit': True, **new})
        self.assertEqual(r.status_code, 200, r.content)
        kp = VaultUserKeypair.objects.get(user=self.alice)
        unlocked = unlock_record(c2.get(reverse('vault:hostproof_state')).json()['keypair'], self.alice.pk,
                                 'a brand new passphrase 151')
        self.assertEqual(unlocked.private_numbers().private_value, key.private.private_numbers().private_value)
        self.assertTrue(kp.kit_id)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_hp_kit_used').exists())

    def test_via_kit_without_a_kit_is_refused(self):
        key = self.enrol(self.alice)
        r = _post_json(self.client_for(self.alice), reverse('vault:hp_rewrap'),
                       {'version': 1, 'via_kit': True, **key.wrap('a brand new passphrase 151')})
        self.assertEqual((r.status_code, r.json()['code']), (400, 'kit_requires_passphrase'))

    def test_remove_kit(self):
        key = self.enrol(self.alice)
        _code, record = kit_wrap(key, self.alice.pk, 1)
        c = self.client_for(self.alice)
        _post_json(c, reverse('vault:hp_kit_set'), {'version': 1, **record})
        self.assertEqual(_post_json(c, reverse('vault:hp_kit_remove'), {'version': 1}).status_code, 200)
        kp = VaultUserKeypair.objects.get(user=self.alice)
        self.assertEqual((kp.kit_id, kp.kit_wrapped_private_key), ('', ''))


class PinTests(_Base):
    def test_pins_round_trip_and_audit_key_changes(self):
        self.enrol(self.alice)
        bob = self.enrol(self.bob)
        c = self.client_for(self.alice)
        pin = {'subject_id': self.bob.pk, 'fingerprint': bob.fingerprint, 'verified': False, 'mac': pin_mac('a'),
               'owner_version': 1}
        self.assertEqual(_post_json(c, reverse('vault:hp_pins'), {'pins': [pin]}).status_code, 200)
        state = c.get(reverse('vault:hostproof_state')).json()
        self.assertEqual([(p['subject_id'], p['fingerprint'], p['mac']) for p in state['pins']],
                         [(self.bob.pk, bob.fingerprint, pin_mac('a'))])
        # Accepting a new key (after comparing it) moves the pin and is audited.
        _post_json(c, reverse('vault:hp_pins'), {'pins': [{**pin, 'fingerprint': 'b' * 64, 'mac': pin_mac('c'),
                                                           'verified': True}]})
        row = VaultKeyPin.objects.get(owner=self.alice, subject=self.bob)
        self.assertEqual((row.fingerprint, row.verified), ('b' * 64, True))
        changes = [a.extra_data['pins'] for a in AuditLog.objects.filter(extra_data__operation='vault_hp_pins').order_by('pk')]
        self.assertEqual([c['change'] for batch in changes for c in batch], ['pinned', 'key_change_accepted'])

    def test_pin_shape_checks(self):
        self.enrol(self.alice)
        bob = self.enrol(self.bob)
        c = self.client_for(self.alice)
        good = {'subject_id': self.bob.pk, 'fingerprint': bob.fingerprint, 'verified': False, 'mac': pin_mac(),
                'owner_version': 1}
        for bad in ({**good, 'mac': 'zz'}, {**good, 'fingerprint': 'short'}, {**good, 'owner_version': 2},
                    {**good, 'subject_id': self.alice.pk}, {**good, 'subject_id': 999999}):
            self.assertIn(_post_json(c, reverse('vault:hp_pins'), {'pins': [bad]}).status_code, (400, 409), bad)
        self.assertFalse(VaultKeyPin.objects.exists())

    def test_a_user_only_sees_their_own_pins(self):
        self.enrol(self.alice)
        bob = self.enrol(self.bob)
        self.enrol(self.carol)
        _post_json(self.client_for(self.alice), reverse('vault:hp_pins'), {'pins': [
            {'subject_id': self.bob.pk, 'fingerprint': bob.fingerprint, 'verified': True, 'mac': pin_mac(),
             'owner_version': 1}]})
        self.assertEqual(self.client_for(self.carol).get(reverse('vault:hostproof_state')).json()['pins'], [])


class RotationTests(_Base):
    def _rotate(self, user, old: BrowserKey, *, client=None):
        """The browser's rotation: start, re-wrap everything listed, finish."""
        c = client or self.client_for(user)
        latest = VaultUserKeypair.objects.filter(user=user).order_by('-version').first().version
        new = BrowserKey(user, version=latest + 1, passphrase='rotated passphrase 151 x')
        r = _post_json(c, reverse('vault:hp_rotation_start'), new.record)
        self.assertEqual(r.status_code, 200, r.content)
        inv = c.get(reverse('vault:hp_rotation_inventory')).json()
        wraps = []
        for i in inv['items']:
            ik = old.open_item_key(i['wrapped_key'], i['record_uuid'], i['item_key_version'])
            wraps.append({'kind': 'item', 'object_id': i['key_id'],
                          'wrapped': new.wrap_item_key(ik, i['record_uuid'], i['item_key_version'])['wrapped_key']})
        for p in inv['personal']:
            ik = old.open_item_key(p['wrapped_key'], p['record_uuid'], p['item_key_version'])
            wraps.append({'kind': 'personal', 'object_id': p['item_id'],
                          'wrapped': new.wrap_item_key(ik, p['record_uuid'], p['item_key_version'])['wrapped_key']})
        for pin in inv['pins']:
            wraps.append({'kind': 'pin', 'object_id': pin['subject_id'], 'wrapped': pin_mac('d')})
        if wraps:
            r = _post_json(c, reverse('vault:hp_rotation_wraps'), {'version': new.version, 'wraps': wraps})
            self.assertEqual(r.status_code, 200, r.content)
        return c, new, inv

    def test_rotation_rewraps_every_held_entry_and_retires_the_old_key(self):
        self.enrol(self.alice)
        self.enrol(self.bob)
        ik, payload = self.protect(recipients=[self.alice, self.bob])
        old = self.keys[self.alice.pk]
        c, new, inv = self._rotate(self.alice, old)
        self.assertEqual(len(inv['items']), 1)
        self.assertNotIn('ciphertext', json.dumps(inv))          # wrapped keys only
        r = _post_json(c, reverse('vault:hp_rotation_finish'), {'version': new.version})
        self.assertEqual(r.status_code, 200, r.content)
        kps = {k.version: k.status for k in VaultUserKeypair.objects.filter(user=self.alice)}
        self.assertEqual(kps, {1: 'superseded', 2: 'active'})
        # The new key opens the entry; the old wrap was cleared.
        got = c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        self.assertEqual(got['keypair_version'], 2)
        back = decrypt_item(got, new.open_item_key(got['wrapped_key'], self.entry.record_uuid, 1),
                            self.entry.organization_id, self.entry.record_uuid)
        self.assertEqual(back, payload)
        self.assertFalse(ProtectedSecretKey.objects.filter(recipient=self.alice, keypair__version=1)
                         .exclude(wrapped_key='').exists())
        # Bob is unaffected.
        bob_got = self.client_for(self.bob).post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        self.assertEqual(self.keys[self.bob.pk].open_item_key(bob_got['wrapped_key'], self.entry.record_uuid, 1), ik)
        self.assertFalse(VaultKeyRotationWrap.objects.exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_hp_rotated').exists())

    def test_finish_reports_entries_changed_meanwhile_and_resumes(self):
        self.enrol(self.alice)
        self.enrol(self.bob)
        self.protect(recipients=[self.alice, self.bob])
        old = self.keys[self.alice.pk]
        c, new, _inv = self._rotate(self.alice, old)
        # Bob re-keys the entry during Alice's rotation: her staged wrap is for version 1.
        bob_c = self.client_for(self.bob)
        got = bob_c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        ik2 = os.urandom(32)
        body = {**encrypt_item({'password': 'v2'}, ik2, self.entry.organization_id, self.entry.record_uuid, 2),
                'rekey': True, 'protected_metadata': got['protected_metadata'],
                'wraps': [self.keys[u.pk].wrap_item_key(ik2, self.entry.record_uuid, 2) for u in (self.alice, self.bob)]}
        self.assertEqual(_post_json(bob_c, reverse('vault:hp_write', args=[self.entry.pk]), body).status_code, 200)
        r = _post_json(c, reverse('vault:hp_rotation_finish'), {'version': new.version})
        self.assertEqual((r.status_code, r.json()['code']), (409, 'rotation_incomplete'))
        self.assertEqual(len(r.json()['missing']['items']), 1)
        self.assertEqual(VaultUserKeypair.objects.get(user=self.alice, version=1).status, 'active')
        # Second round: re-wrap what is listed as not staged, then finish.
        inv = c.get(reverse('vault:hp_rotation_inventory')).json()
        todo = [i for i in inv['items'] if not i['staged']]
        self.assertEqual([i['item_key_version'] for i in todo], [2])
        wraps = [{'kind': 'item', 'object_id': i['key_id'],
                  'wrapped': new.wrap_item_key(old.open_item_key(i['wrapped_key'], i['record_uuid'], 2),
                                               i['record_uuid'], 2)['wrapped_key']} for i in todo]
        _post_json(c, reverse('vault:hp_rotation_wraps'), {'version': new.version, 'wraps': wraps})
        r = _post_json(c, reverse('vault:hp_rotation_finish'), {'version': new.version})
        self.assertEqual(r.status_code, 200, r.content)
        got = c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        self.assertEqual(new.open_item_key(got['wrapped_key'], self.entry.record_uuid, 2), ik2)

    def test_rotation_needs_step_up_and_refuses_foreign_keys(self):
        self.enrol(self.alice)
        self.enrol(self.bob)
        self.protect(recipients=[self.alice, self.bob])
        c = self.client_for(self.alice, step_up=False)
        new = BrowserKey(self.alice, version=2)
        r = _post_json(c, reverse('vault:hp_rotation_start'), new.record)
        self.assertEqual((r.status_code, r.json()['code']), (403, 'step_up_required'))
        _step_up(c)
        self.assertEqual(_post_json(c, reverse('vault:hp_rotation_start'), new.record).status_code, 200)
        bob_key = ProtectedSecretKey.objects.get(recipient=self.bob)
        r = _post_json(c, reverse('vault:hp_rotation_wraps'), {'version': 2, 'wraps': [
            {'kind': 'item', 'object_id': bob_key.pk, 'wrapped': bob_key.wrapped_key}]})
        self.assertEqual((r.status_code, r.json()['code']), (409, 'stale_item'))
        # Cancelling leaves the old key in place.
        self.assertEqual(_post_json(c, reverse('vault:hp_rotation_cancel'), {'version': 2}).status_code, 200)
        self.assertEqual(list(VaultUserKeypair.objects.filter(user=self.alice).values_list('version', 'status')),
                         [(1, 'active')])

    def test_pending_key_is_never_a_recipient_or_delivered(self):
        self.enrol(self.alice)
        self.enrol(self.bob)
        self.protect()
        c = self.client_for(self.alice)
        _post_json(c, reverse('vault:hp_rotation_start'), BrowserKey(self.alice, version=2).record)
        got = c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        self.assertEqual(got['keypair_version'], 1)
        recipients = self.client_for(self.bob).get(reverse('vault:hp_recipients', args=[self.entry.pk])).json()
        alice = [r for r in recipients['recipients'] if r['user_id'] == self.alice.pk][0]
        self.assertEqual(alice['version'], 1)

    def test_pins_are_remacced_and_my_vault_items_rewrapped(self):
        self.enrol(self.alice)
        bob = self.enrol(self.bob)
        c = self.client_for(self.alice)
        _post_json(c, reverse('vault:hp_pins'), {'pins': [
            {'subject_id': self.bob.pk, 'fingerprint': bob.fingerprint, 'verified': True, 'mac': pin_mac('a'),
             'owner_version': 1}]})
        item = PersonalHelpers.create(self, self.alice)
        c, new, inv = self._rotate(self.alice, self.keys[self.alice.pk], client=c)
        self.assertEqual((len(inv['personal']), len(inv['pins'])), (1, 1))
        self.assertEqual(_post_json(c, reverse('vault:hp_rotation_finish'), {'version': new.version}).status_code, 200)
        pin = VaultKeyPin.objects.get(owner=self.alice)
        self.assertEqual((pin.mac, pin.owner_keypair_version), (pin_mac('d'), 2))
        secret = ProtectedPersonalItem.objects.get(item=item)
        self.assertEqual(secret.keypair.version, 2)
        got = c.post(reverse('vault:hp_personal_fetch', args=[item.pk])).json()
        self.assertEqual(decrypt_item(got, new.open_item_key(got['wrapped_key'], str(item.record_uuid), 1),
                                      f'u{self.alice.pk}', str(item.record_uuid)), {'content': 'my private note'})


class PersonalHelpers:
    @staticmethod
    def create(case, user, content='my private note'):
        key = case.keys[user.pk]
        rid = str(uuid.uuid4())
        ik = os.urandom(32)
        w = key.wrap_item_key(ik, rid, 1)
        body = {'record_uuid': rid, 'title': 'HP personal note', 'category': 'syn',
                **encrypt_item({'content': content}, ik, f'u{user.pk}', rid, 1),
                'wrapped_key': w['wrapped_key'], 'fingerprint': w['fingerprint']}
        r = _post_json(case.client_for(user), reverse('vault:hp_personal_create'), body)
        case.assertEqual(r.status_code, 200, r.content)
        return PersonalVault.objects.get(pk=r.json()['id'])


class PersonalItemTests(_Base):
    def test_create_stores_ciphertext_only_and_fetch_is_audited(self):
        self.enrol(self.alice)
        item = PersonalHelpers.create(self, self.alice, content='synthetic-hp-personal-151')
        self.assertEqual((item.protection, item.encrypted_content), ('host_proof', ''))
        self.assertNotIn('synthetic-hp-personal-151', _all_text_in_database())
        c = self.client_for(self.alice)
        got = c.post(reverse('vault:hp_personal_fetch', args=[item.pk])).json()
        self.assertEqual(got['scope'], f'u{self.alice.pk}')
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='personal_vault_hp_fetch').exists())
        with self.assertRaises(ClientSideProtectedError):
            item.get_content()
        # The server-side My Vault pages hand over to the high-security page.
        self.assertRedirects(c.get(reverse('vault:personal_vault_detail', args=[item.pk])),
                             reverse('vault:hp_personal', args=[item.pk]), fetch_redirect_response=False)
        self.assertRedirects(c.get(reverse('vault:personal_vault_edit', args=[item.pk])),
                             reverse('vault:hp_personal', args=[item.pk]), fetch_redirect_response=False)
        self.assertEqual(c.get(reverse('vault:hp_personal', args=[item.pk])).status_code, 200)
        # decide() refuses the server-side read as client-side protected (not by an internal error).
        from django.test import RequestFactory
        web = RequestFactory().post('/')
        web.user = self.alice
        for channel, req in (('web', web), ('system', None)):
            d = decide(AccessRequest(user=self.alice, request=req, channel=channel, action='reveal_secure_notes',
                                     credential=item))
            self.assertFalse(d.allowed)
            self.assertEqual(d.code, 'client_side_protected', channel)

    def test_other_users_get_nothing(self):
        self.enrol(self.alice)
        self.enrol(self.bob)
        item = PersonalHelpers.create(self, self.alice)
        c = self.client_for(self.bob)
        self.assertEqual(c.post(reverse('vault:hp_personal_fetch', args=[item.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('vault:hp_personal', args=[item.pk])).status_code, 404)
        self.assertEqual(self.client_for(self.admin).post(reverse('vault:hp_personal_fetch', args=[item.pk]))
                         .status_code, 404)

    def test_a_wrap_to_someone_else_is_refused(self):
        self.enrol(self.alice)
        bob = self.enrol(self.bob)
        rid = str(uuid.uuid4())
        ik = os.urandom(32)
        w = bob.wrap_item_key(ik, rid, 1)
        body = {'record_uuid': rid, 'title': 'x', **encrypt_item({'content': 'c'}, ik, f'u{self.alice.pk}', rid, 1),
                'wrapped_key': w['wrapped_key'], 'fingerprint': w['fingerprint']}
        r = _post_json(self.client_for(self.alice), reverse('vault:hp_personal_create'), body)
        self.assertEqual((r.status_code, r.json()['code']), (409, 'recipient_key_changed'))
        self.assertFalse(PersonalVault.objects.exists())

    def test_protect_an_existing_note_clears_the_server_copy_only_after_verification(self):
        key = self.enrol(self.alice)
        item = PersonalVault(user=self.alice, title='old note')
        item.set_content('synthetic-old-note-151')
        item.save()
        c = self.client_for(self.alice)
        page = c.get(reverse('vault:hp_personal', args=[item.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='personal_vault_reveal').exists())
        rid = str(item.record_uuid)
        ik = os.urandom(32)
        w = key.wrap_item_key(ik, rid, 1)
        body = {**encrypt_item({'content': 'synthetic-old-note-151'}, ik, f'u{self.alice.pk}', rid, 1),
                'wrapped_key': w['wrapped_key'], 'fingerprint': w['fingerprint']}
        self.assertEqual(_post_json(c, reverse('vault:hp_personal_protect', args=[item.pk]), body).status_code, 200)
        item.refresh_from_db()
        self.assertEqual(item.get_content(), 'synthetic-old-note-151')    # nothing cleared yet
        got = c.post(reverse('vault:hp_personal_fetch', args=[item.pk])).json()
        r = _post_json(c, reverse('vault:hp_personal_confirm', args=[item.pk]),
                       {'verified': True, 'ciphertext_sha256': 'wrong'})
        self.assertEqual(r.status_code, 409)
        r = _post_json(c, reverse('vault:hp_personal_confirm', args=[item.pk]),
                       {'verified': True, 'ciphertext_sha256': hashlib.sha256(got['ciphertext'].encode()).hexdigest()})
        self.assertEqual(r.status_code, 200, r.content)
        item.refresh_from_db()
        self.assertEqual((item.protection, item.encrypted_content), ('host_proof', ''))
        self.assertNotIn('synthetic-old-note-151', _all_text_in_database())

    def test_write_and_rekey(self):
        key = self.enrol(self.alice)
        item = PersonalHelpers.create(self, self.alice)
        c = self.client_for(self.alice)
        rid = str(item.record_uuid)
        ik2 = os.urandom(32)
        w = key.wrap_item_key(ik2, rid, 2)
        body = {**encrypt_item({'content': 'v2'}, ik2, f'u{self.alice.pk}', rid, 2), 'rekey': True,
                'wrapped_key': w['wrapped_key'], 'fingerprint': w['fingerprint'], 'title': 'renamed'}
        self.assertEqual(_post_json(c, reverse('vault:hp_personal_write', args=[item.pk]), body).status_code, 200)
        got = c.post(reverse('vault:hp_personal_fetch', args=[item.pk])).json()
        self.assertEqual(got['item_key_version'], 2)
        self.assertEqual(decrypt_item(got, key.open_item_key(got['wrapped_key'], rid, 2), f'u{self.alice.pk}', rid),
                         {'content': 'v2'})
        item.refresh_from_db()
        self.assertEqual(item.title, 'renamed')


class SplitRecoveryTests(_Base):
    """M-of-N: the server stores sealed shares, routes releases and enforces
    the threshold for a reset. The Shamir maths is tested under Node."""

    def setUp(self):
        super().setUp()
        self.admin3 = User.objects.create_superuser('hp-admin3', 'hp-admin3@example.test', 'pw-hp-admin-151!')
        for u in (self.admin, self.admin2, self.admin3):
            self.enrol(u)
        self.rk = BrowserKey(self.admin, version=1)   # stands in for the recovery key pair

    def _create_split(self, custodians, threshold=2, by=None):
        c = self.client_for(by or self.admin)
        shares = []
        for i, u in enumerate(custodians, start=1):
            k = self.keys[u.pk]
            aad = (f'cs0r-hp-share-1|1|{self.rk.fingerprint}|{u.pk}|{k.fingerprint}|{threshold}|{len(custodians)}')
            shares.append({'user_id': u.pk, 'fingerprint': k.fingerprint, 'index': i,
                           'sealed_share': seal(bytes([i]) + os.urandom(138), k.public_b64, aad)})
        body = {'mode': 'split', 'version': 1, 'public_key': self.rk.public_b64, 'fingerprint': self.rk.fingerprint,
                'threshold': threshold, 'share_count': len(custodians), 'shares': shares, 'custodians_informed': True}
        return _post_json(c, reverse('vault:hp_recovery_key_create'), body)

    def _opt_in(self, user):
        key = self.keys[user.pk]
        wrap = seal(key.pkcs8(), self.rk.public_b64, f'cs0r-hp-rec-1|{user.pk}|1|{self.rk.fingerprint}')
        r = _post_json(self.client_for(user), reverse('vault:hp_rewrap'),
                       {'version': 1, 'recovery_wrapped_private_key': wrap,
                        'recovery_key_fingerprint': self.rk.fingerprint})
        self.assertEqual(r.status_code, 200, r.content)

    def test_split_key_stores_sealed_shares_only(self):
        r = self._create_split([self.admin, self.admin2, self.admin3])
        self.assertEqual(r.status_code, 200, r.content)
        key = VaultRecoveryKey.objects.get()
        self.assertEqual((key.threshold, key.share_count), (2, 3))
        self.assertEqual(sorted(VaultRecoveryShare.objects.values_list('index', flat=True)), [1, 2, 3])
        self.assertNotIn(b64(self.rk.pkcs8()), _all_text_in_database())
        row = AuditLog.objects.get(extra_data__operation='vault_hp_recovery_key')
        self.assertEqual((row.extra_data['mode'], row.extra_data['threshold']), ('split', 2))

    def test_split_shape_and_custodian_checks(self):
        # a custodian who is not a vault security administrator
        self.enrol(self.alice)
        self.assertEqual(self._create_split([self.admin, self.alice]).status_code, 403)
        self.assertEqual(self._create_split([self.admin, self.admin2], threshold=3).status_code, 400)
        self.assertEqual(self._create_split([self.admin], threshold=2).status_code, 400)
        self.assertFalse(VaultRecoveryKey.objects.exists())

    def test_request_release_collect_and_threshold_for_reset(self):
        self._create_split([self.admin, self.admin2, self.admin3], threshold=3)
        self.enrol(self.alice)
        self._opt_in(self.alice)
        c1 = self.client_for(self.admin)
        r = _post_json(c1, reverse('vault:hp_recovery_request'), {'target_user_id': self.alice.pk,
                                                                   'reason': 'forgot passphrase, ticket 151'})
        self.assertEqual(r.status_code, 200, r.content)
        rid = r.json()['id']
        # a reset without enough shares is refused
        r = c1.get(reverse('vault:hp_recovery_user', args=[self.alice.pk]))
        self.assertEqual((r.status_code, r.json()['code']), (409, 'not_enough_shares'))
        self.assertEqual(_post_json(c1, reverse('vault:hp_recovery_request_collect', args=[rid]), {}).status_code, 409)
        requester = self.keys[self.admin.pk]
        for u in (self.admin2, self.admin3):
            c = self.client_for(u)
            m = c.get(reverse('vault:hp_recovery_request_material', args=[rid])).json()
            self.assertEqual(m['requester']['fingerprint'], requester.fingerprint)
            share = open_sealed(m['share']['sealed_share'], self.keys[u.pk].private, self.keys[u.pk].public_b64,
                                f'cs0r-hp-share-1|1|{self.rk.fingerprint}|{u.pk}|{self.keys[u.pk].fingerprint}|3|3')
            sealed = seal(share, requester.public_b64,
                          f'cs0r-hp-release-1|{rid}|{self.rk.fingerprint}|{u.pk}|{self.admin.pk}|'
                          f'{requester.fingerprint}')
            r = _post_json(c, reverse('vault:hp_recovery_request_release', args=[rid]),
                           {'sealed_for_requester': sealed, 'requester_fingerprint': requester.fingerprint})
            self.assertEqual(r.status_code, 200, r.content)
            # twice is refused
            self.assertEqual(_post_json(c, reverse('vault:hp_recovery_request_release', args=[rid]),
                                        {'sealed_for_requester': sealed,
                                         'requester_fingerprint': requester.fingerprint}).status_code, 409)
        got = _post_json(c1, reverse('vault:hp_recovery_request_collect', args=[rid]), {}).json()
        self.assertEqual(len(got['releases']), 2)
        self.assertIsNotNone(got['own_share'])
        for rel in got['releases']:
            open_sealed(rel['sealed'], requester.private, requester.public_b64,
                        f'cs0r-hp-release-1|{rid}|{self.rk.fingerprint}|{rel["from_user_id"]}|{self.admin.pk}|'
                        f'{requester.fingerprint}')
        # delivered once: the sealed releases are cleared
        self.assertFalse(VaultRecoveryShareRelease.objects.exclude(sealed_for_requester='').exists())
        # the reset now proceeds and completes the request
        self.assertEqual(c1.get(reverse('vault:hp_recovery_user', args=[self.alice.pk])).status_code, 200)
        new = self.keys[self.alice.pk].wrap('ONE-TIME-PASS-151-XXXXX')
        r = _post_json(c1, reverse('vault:hp_recovery_user', args=[self.alice.pk]), {'version': 1, **new})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(VaultRecoveryRequest.objects.get(pk=rid).status, 'complete')
        ops = set(AuditLog.objects.values_list('extra_data__operation', flat=True))
        self.assertTrue({'vault_hp_recovery_request', 'vault_hp_recovery_share_released',
                         'vault_hp_recovery_shares_collected', 'vault_hp_recovery_reset'} <= ops)

    def test_release_rules(self):
        self._create_split([self.admin, self.admin2], threshold=2)
        self.enrol(self.alice)
        self._opt_in(self.alice)
        rid = _post_json(self.client_for(self.admin), reverse('vault:hp_recovery_request'),
                         {'target_user_id': self.alice.pk, 'reason': 'forgot passphrase, ticket 151'}).json()['id']
        dummy = seal(os.urandom(139), self.keys[self.admin.pk].public_b64, 'x')
        fp = self.keys[self.admin.pk].fingerprint
        # the requester does not release to themselves
        r = _post_json(self.client_for(self.admin), reverse('vault:hp_recovery_request_release', args=[rid]),
                       {'sealed_for_requester': dummy, 'requester_fingerprint': fp})
        self.assertEqual(r.json()['code'], 'own_request')
        # a non-custodian administrator
        r = _post_json(self.client_for(self.admin3), reverse('vault:hp_recovery_request_release', args=[rid]),
                       {'sealed_for_requester': dummy, 'requester_fingerprint': fp})
        self.assertEqual(r.json()['code'], 'not_custodian')
        # a stale requester fingerprint
        r = _post_json(self.client_for(self.admin2), reverse('vault:hp_recovery_request_release', args=[rid]),
                       {'sealed_for_requester': dummy, 'requester_fingerprint': '0' * 64})
        self.assertEqual(r.json()['code'], 'recipient_key_changed')
        # a non-administrator
        r = _post_json(self.client_for(self.bob), reverse('vault:hp_recovery_request_release', args=[rid]),
                       {'sealed_for_requester': dummy, 'requester_fingerprint': fp})
        self.assertEqual(r.status_code, 403)
        # nobody may request their own recovery
        r = _post_json(self.client_for(self.admin2), reverse('vault:hp_recovery_request'),
                       {'target_user_id': self.admin2.pk, 'reason': 'forgot passphrase, ticket 151'})
        self.assertEqual(r.json()['code'], 'self_recovery')

    def test_a_reset_with_a_split_key_needs_a_request(self):
        self._create_split([self.admin, self.admin2], threshold=2)
        self.enrol(self.alice)
        self._opt_in(self.alice)
        r = self.client_for(self.admin).get(reverse('vault:hp_recovery_user', args=[self.alice.pk]))
        self.assertEqual((r.status_code, r.json()['code']), (409, 'request_required'))

    def test_recovery_page_renders_split_state(self):
        self._create_split([self.admin, self.admin2], threshold=2)
        r = self.client_for(self.admin).get(reverse('vault:hp_recovery'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '2 of 2')
        self.assertContains(r, 'hp-custodian-candidates')
