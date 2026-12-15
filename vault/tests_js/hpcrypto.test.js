// Tests of the high-security vault crypto module (static/vault/hp/hpcrypto.js), roadmap 151.16 / 151.19.
// Run: node --test vault/tests_js/   (Node >= 20, no packages, no network; CI: .github/workflows/vault-hp-js.yml)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const MODULE = path.join(__dirname, '..', '..', 'static', 'vault', 'hp', 'hpcrypto.js');
const hp = require(MODULE);

const PASS = 'correct horse battery staple 151';
const SECRET = { password: 'synthetic-hp-secret-Zq81', totp_seed: 'JBSWY3DPEHPK3PXP', notes: 'rack 4', username: 'admin' };
const ORG = 7;
const UUID = '8b5a4f2e-0000-4000-8000-000000000151';

async function rejects(promise) {
  await assert.rejects(promise);
}

test('a user key pair unlocks with its passphrase only', async () => {
  const { record, privateKey } = await hp.createUserKeypair(42, 1, PASS);
  assert.equal(record.kdf, 'PBKDF2-SHA256');
  assert.ok(record.kdf_iterations >= 600000);
  assert.equal(record.fingerprint, await hp.fingerprintOf(record.public_key));
  assert.ok(privateKey);
  const unlocked = await hp.unlockPrivateKey(record, 42, PASS);
  assert.equal(unlocked.type, 'private');
  await rejects(hp.unlockPrivateKey(record, 42, PASS + 'x'));
  // The wrap is bound to the user and version (AAD): another user id does not open it.
  await rejects(hp.unlockPrivateKey(record, 43, PASS));
  await rejects(hp.unlockPrivateKey({ ...record, version: 2 }, 42, PASS));
  // Nothing in the stored record contains the passphrase.
  assert.ok(!JSON.stringify(record).includes(PASS));
});

test('iterations below the minimum are refused', async () => {
  await rejects(hp.derivePassphraseKey(PASS, hp.b64(new Uint8Array(16)), 1000));
});

test('items encrypt for recipients and bind organisation, record and version', async () => {
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const bob = await hp.createUserKeypair(2, 1, 'another passphrase 151');
  const ik = hp.newItemKey();
  const item = await hp.encryptItem(SECRET, ik, ORG, UUID, 1);
  assert.ok(!JSON.stringify(item).includes(SECRET.password));
  const toBob = await hp.wrapItemKey(ik, UUID, 1, { user_id: 2, public_key: bob.record.public_key,
    fingerprint: bob.record.fingerprint });
  const bobKey = await hp.unwrapItemKey(toBob.wrapped_key, bob.privateKey, bob.record.public_key,
    bob.record.fingerprint, UUID, 1, 2);
  assert.deepEqual(await hp.decryptItem(item, bobKey, ORG, UUID), SECRET);
  // Alice cannot open Bob's wrapped key.
  await rejects(hp.unwrapItemKey(toBob.wrapped_key, alice.privateKey, alice.record.public_key,
    alice.record.fingerprint, UUID, 1, 1));
  // The wrapped key is bound to record, version and recipient id.
  await rejects(hp.unwrapItemKey(toBob.wrapped_key, bob.privateKey, bob.record.public_key,
    bob.record.fingerprint, UUID.replace('151', '152'), 1, 2));
  await rejects(hp.unwrapItemKey(toBob.wrapped_key, bob.privateKey, bob.record.public_key,
    bob.record.fingerprint, UUID, 2, 2));
  // Ciphertext moved to another customer or record fails authentication.
  await rejects(hp.decryptItem(item, bobKey, ORG + 1, UUID));
  await rejects(hp.decryptItem(item, bobKey, ORG, UUID.replace('151', '152')));
  await rejects(hp.decryptItem({ ...item, item_key_version: 2 }, bobKey, ORG, UUID));
  // Tampering is detected.
  const ct = hp.unb64(item.ciphertext); ct[0] ^= 1;
  await rejects(hp.decryptItem({ ...item, ciphertext: hp.b64(ct) }, bobKey, ORG, UUID));
});

test('a recipient key that does not match its fingerprint is refused', async () => {
  const bob = await hp.createUserKeypair(2, 1, PASS);
  const mallory = await hp.createUserKeypair(3, 1, PASS);
  await rejects(hp.wrapItemKey(hp.newItemKey(), UUID, 1, { user_id: 2, public_key: mallory.record.public_key,
    fingerprint: bob.record.fingerprint }));
});

test('rotation: a new item key version leaves a removed recipient unable to decrypt', async () => {
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const bob = await hp.createUserKeypair(2, 1, PASS);
  const ik1 = hp.newItemKey();
  const bobWrap = await hp.wrapItemKey(ik1, UUID, 1, { user_id: 2, ...bob.record });
  const ik2 = hp.newItemKey();
  const v2 = await hp.encryptItem(SECRET, ik2, ORG, UUID, 2);
  const aliceWrap = await hp.wrapItemKey(ik2, UUID, 2, { user_id: 1, ...alice.record });
  const aliceKey = await hp.unwrapItemKey(aliceWrap.wrapped_key, alice.privateKey, alice.record.public_key,
    alice.record.fingerprint, UUID, 2, 1);
  assert.deepEqual(await hp.decryptItem(v2, aliceKey, ORG, UUID), SECRET);
  // Bob's old key (version 1) does not open version 2.
  const bobOld = await hp.unwrapItemKey(bobWrap.wrapped_key, bob.privateKey, bob.record.public_key,
    bob.record.fingerprint, UUID, 1, 2);
  await rejects(hp.decryptItem(v2, bobOld, ORG, UUID));
});

test('recovery: the recovery key holder restores access under a one-time passphrase', async () => {
  const rec = await hp.createRecoveryKey(1, 'recovery file passphrase 151');
  assert.ok(!JSON.stringify(rec.file).includes('recovery file passphrase'));
  const recoveryKey = { public_key: rec.publicKeyB64, fingerprint: rec.fingerprint };
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const ik = hp.newItemKey();
  const item = await hp.encryptItem(SECRET, ik, ORG, UUID, 1);
  const wrap = await hp.wrapItemKey(ik, UUID, 1, { user_id: 1, ...alice.record });
  const recoveryWrap = await hp.wrapPrivateKeyForRecovery(alice.privateKey, 1, 1, recoveryKey);
  // Alice forgets the passphrase. The custodian opens the recovery file and the wrap.
  await rejects(hp.openRecoveryFile(rec.file, 'wrong'));
  const recoveryPrivate = await hp.openRecoveryFile(rec.file, 'recovery file passphrase 151');
  const recovered = await hp.recoverPrivateKey(recoveryWrap, recoveryPrivate, recoveryKey, 1, 1);
  const oneTime = hp.randomPassphrase();
  assert.match(oneTime, /^[A-Z2-9]{5}(-[A-Z2-9]{5}){4}$/);
  const rewrapped = await hp.wrapPrivateKey(recovered, 1, 1, oneTime);
  const unlocked = await hp.unlockPrivateKey({ ...alice.record, ...rewrapped }, 1, oneTime);
  const key = await hp.unwrapItemKey(wrap.wrapped_key, unlocked, alice.record.public_key, alice.record.fingerprint,
    UUID, 1, 1);
  assert.deepEqual(await hp.decryptItem(item, key, ORG, UUID), SECRET);
  // The recovery wrap is bound to the user: it does not open as another user's.
  await rejects(hp.recoverPrivateKey(recoveryWrap, recoveryPrivate, recoveryKey, 2, 1));
});

test('python interop fixture opens (written by vault.tests_hostproof)', { skip: !process.env.HP_INTEROP_FIXTURE }, async () => {
  const fx = JSON.parse(fs.readFileSync(process.env.HP_INTEROP_FIXTURE, 'utf8'));
  const priv = await hp.unlockPrivateKey(fx.keypair, fx.user_id, fx.passphrase);
  const ik = await hp.unwrapItemKey(fx.wrapped_key, priv, fx.keypair.public_key, fx.keypair.fingerprint,
    fx.record_uuid, fx.item.item_key_version, fx.user_id);
  assert.deepEqual(await hp.decryptItem(fx.item, ik, fx.org_id, fx.record_uuid), fx.payload);
});

test('the module never touches storage, cookies, the DOM or the network', () => {
  const source = fs.readFileSync(MODULE, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  for (const word of ['localStorage', 'sessionStorage', 'indexedDB', 'document.', 'fetch(', 'XMLHttpRequest',
    'Math.random', 'eval(']) {
    assert.ok(!source.includes(word), word);
  }
});
