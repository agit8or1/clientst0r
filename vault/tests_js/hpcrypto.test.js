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

// --- 151.19: Shamir M-of-N, personal recovery kits, fingerprint pins, key-pair rotation ---------------

test('shamir: any m of n shares rebuild the secret; m-1 do not', () => {
  const secret = new Uint8Array(138);
  require('node:crypto').webcrypto.getRandomValues(secret);
  const shares = hp.shamirSplit(secret, 5, 3);
  assert.equal(shares.length, 5);
  shares.forEach((s, i) => { assert.equal(s[0], i + 1); assert.equal(s.length, 139); });
  // every 3-subset rebuilds it
  for (let a = 0; a < 5; a++) for (let b = a + 1; b < 5; b++) for (let c = b + 1; c < 5; c++) {
    assert.deepEqual(hp.shamirCombine([shares[a], shares[b], shares[c]]), secret);
  }
  assert.deepEqual(hp.shamirCombine(shares), secret);         // more than m works too
  // two shares give unrelated bytes
  const two = hp.shamirCombine([shares[0], shares[3]]);
  assert.notDeepEqual(two, secret);
  // a single share reveals nothing byte-wise equal beyond chance (sanity: not a copy of the secret)
  assert.notDeepEqual(shares[0].subarray(1), secret);
  assert.throws(() => hp.shamirSplit(secret, 2, 3));
  assert.throws(() => hp.shamirSplit(secret, 3, 1));
  assert.throws(() => hp.shamirCombine([shares[0], shares[0]]));
});

test('shamir: known vector over GF(2^8) (2-of-2 with a fixed coefficient)', () => {
  // p(x) = s ^ c*x; with s = 0x53, c = 0xCA: p(1) = 0x99, p(2) = 0x53 ^ (0xCA*2 in GF) = 0x53 ^ 0x8F = 0xDC
  const shares = [new Uint8Array([1, 0x53 ^ 0xCA]), new Uint8Array([2, 0x53 ^ 0x8F])];
  assert.deepEqual(hp.shamirCombine(shares), new Uint8Array([0x53]));
});

test('split recovery key: 2 of 3 custodians rebuild it through releases, 1 cannot', async () => {
  const custodians = [];
  for (const id of [11, 12, 13]) {
    const kp = await hp.createUserKeypair(id, 1, PASS);
    custodians.push({ id, kp, pub: { user_id: id, public_key: kp.record.public_key, fingerprint: kp.record.fingerprint } });
  }
  const made = await hp.createSplitRecoveryKey(1, custodians.map((c) => c.pub), 2);
  assert.equal(made.shares.length, 3);
  assert.equal(made.threshold, 2);
  const rk = { version: 1, fingerprint: made.fingerprint, threshold: 2, share_count: 3, public_key: made.publicKeyB64 };
  // custodian 11 combines; custodian 13 releases their share to 11 for request 5
  const own = await hp.openShare(made.shares[0], rk, custodians[0].kp.privateKey, custodians[0].pub);
  const s13 = await hp.openShare(made.shares[2], rk, custodians[2].kp.privateKey, custodians[2].pub);
  const released = await hp.releaseShare(s13, 5, rk.fingerprint, 13, custodians[0].pub);
  // the release opens only for request 5, from 13, to 11
  await rejects(hp.openRelease(released, 6, rk.fingerprint, 13, custodians[0].kp.privateKey, custodians[0].pub));
  await rejects(hp.openRelease(released, 5, rk.fingerprint, 13, custodians[1].kp.privateKey, custodians[1].pub));
  const got13 = await hp.openRelease(released, 5, rk.fingerprint, 13, custodians[0].kp.privateKey, custodians[0].pub);
  const recPriv = await hp.combineRecoveryKey([own, got13], rk.fingerprint);
  // The rebuilt key opens a user's recovery wrap.
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const wrap = await hp.wrapPrivateKeyForRecovery(alice.privateKey, 1, 1, rk);
  const recovered = await hp.recoverPrivateKey(wrap, recPriv, rk, 1, 1);
  assert.equal(await hp.publicKeyOfPrivate(recovered), alice.record.public_key);
  // one share alone is refused; a share opened by the wrong custodian fails
  await rejects(hp.combineRecoveryKey([own, own.slice()], rk.fingerprint));
  await rejects(hp.openShare(made.shares[1], rk, custodians[0].kp.privateKey, custodians[0].pub));
  // a share for another threshold (AAD) does not open
  await rejects(hp.openShare(made.shares[0], { ...rk, threshold: 3 }, custodians[0].kp.privateKey, custodians[0].pub));
  // shares from another split key do not rebuild this one
  const other = await hp.createSplitRecoveryKey(2, custodians.map((c) => c.pub), 2);
  const rk2 = { version: 2, fingerprint: other.fingerprint, threshold: 2, share_count: 3 };
  const o2 = await hp.openShare(other.shares[1], rk2, custodians[1].kp.privateKey, custodians[1].pub);
  await rejects(hp.combineRecoveryKey([own, o2], rk.fingerprint));
  assert.ok(!JSON.stringify(made).includes(hp.b64(own)));
});

test('personal recovery kit: the code restores the private key; a wrong code does not', async () => {
  const alice = await hp.createUserKeypair(1, 3, PASS);
  const kit = await hp.createRecoveryKit(alice.privateKey, 1, 3);
  assert.match(kit.code, /^([A-Z2-7]{4}-){12}[A-Z2-7]{4}$/);
  const record = { ...alice.record, ...kit.record };
  assert.ok(!JSON.stringify(record).includes(kit.code.replace(/-/g, '')));
  const back = await hp.openRecoveryKit(record, 1, kit.code.toLowerCase().replace(/-/g, ' '));
  assert.equal(await hp.publicKeyOfPrivate(back), alice.record.public_key);
  const other = await hp.createRecoveryKit(alice.privateKey, 1, 3);
  await rejects(hp.openRecoveryKit(record, 1, other.code));                     // another kit
  await rejects(hp.openRecoveryKit(record, 2, kit.code));                       // bound to the user
  await rejects(hp.openRecoveryKit({ ...record, version: 4 }, 1, kit.code));    // and to the key version
  await rejects(hp.openRecoveryKit(record, 1, kit.code.slice(0, 20)));          // incomplete
});

test('pins: a stored pin verifies; a changed key or an altered pin is reported', async () => {
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const bob = await hp.createUserKeypair(2, 1, PASS);
  const mallory = await hp.createUserKeypair(2, 2, PASS);
  const key = await hp.pinKey(alice.privateKey, alice.record.public_key);
  const pin = { owner_id: 1, owner_version: 1, subject_id: 2, fingerprint: bob.record.fingerprint, verified: true };
  pin.mac = await hp.pinMac(key, pin);
  assert.equal(await hp.pinStatus(key, pin, { user_id: 2, fingerprint: bob.record.fingerprint }), 'verified');
  assert.equal(await hp.pinStatus(key, { ...pin, verified: false, mac: await hp.pinMac(key, { ...pin, verified: false }) },
    { user_id: 2, fingerprint: bob.record.fingerprint }), 'pinned');
  assert.equal(await hp.pinStatus(key, pin, { user_id: 2, fingerprint: mallory.record.fingerprint }), 'changed');
  assert.equal(await hp.pinStatus(key, null, { user_id: 2, fingerprint: bob.record.fingerprint }), 'new');
  // The server rewrote the pin to the substituted key: the MAC fails.
  assert.equal(await hp.pinStatus(key, { ...pin, fingerprint: mallory.record.fingerprint },
    { user_id: 2, fingerprint: mallory.record.fingerprint }), 'tampered');
  // Another user's pin key does not verify Alice's pins.
  const bobKey = await hp.pinKey(bob.privateKey, bob.record.public_key);
  assert.equal(await hp.pinValid(bobKey, pin), false);
  // Deterministic: the same private key derives the same pin key after unlocking again.
  const again = await hp.pinKey(await hp.unlockPrivateKey(alice.record, 1, PASS), alice.record.public_key);
  assert.equal(await hp.pinValid(again, pin), true);
});

test('key-pair rotation: item keys re-wrapped to the new key open; the old key no longer matches', async () => {
  const old = await hp.createUserKeypair(1, 1, PASS);
  const ik = hp.newItemKey();
  const item = await hp.encryptItem(SECRET, ik, ORG, UUID, 1);
  const w1 = await hp.wrapItemKey(ik, UUID, 1, { user_id: 1, ...old.record });
  const fresh = await hp.createUserKeypair(1, 2, 'a new passphrase for 151');
  const opened = await hp.unwrapItemKey(w1.wrapped_key, old.privateKey, old.record.public_key, old.record.fingerprint,
    UUID, 1, 1);
  const w2 = await hp.wrapItemKey(opened, UUID, 1, { user_id: 1, ...fresh.record });
  const k2 = await hp.unwrapItemKey(w2.wrapped_key, fresh.privateKey, fresh.record.public_key, fresh.record.fingerprint,
    UUID, 1, 1);
  assert.deepEqual(await hp.decryptItem(item, k2, ORG, UUID), SECRET);
  await rejects(hp.unwrapItemKey(w2.wrapped_key, old.privateKey, old.record.public_key, old.record.fingerprint,
    UUID, 1, 1));
});

test('personal (My Vault) items bind to the owner scope', async () => {
  const alice = await hp.createUserKeypair(1, 1, PASS);
  const ik = hp.newItemKey();
  const item = await hp.encryptItem({ secure_notes: 'my note' }, ik, hp.personalScope(1), UUID, 1);
  assert.deepEqual(await hp.decryptItem(item, ik, 'u1', UUID), { secure_notes: 'my note' });
  await rejects(hp.decryptItem(item, ik, 'u2', UUID));
  await rejects(hp.decryptItem(item, ik, 1, UUID));
  assert.ok(alice);
});
