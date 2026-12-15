/*
 * Clientst0r high-security vault: client-side cryptography (roadmap 151.16 / 151.19).
 *
 * Plain WebCrypto only (no library, no custom primitives):
 *   - passphrase key:   PBKDF2-SHA256 (>= 600 000 iterations, 16-byte salt) -> AES-256-GCM key
 *   - user key pair:    ECDH P-256 (private key kept as PKCS#8, wrapped with AES-256-GCM)
 *   - sealing to a public key (ECIES): ephemeral ECDH P-256 -> HKDF-SHA256 -> AES-256-GCM
 *   - item encryption:  random 256-bit item key, AES-256-GCM, 96-bit random IV
 * Every AES-GCM operation carries additional authenticated data that binds the value to its
 * purpose, record and owner, so ciphertext moved to another record or recipient fails to open.
 *
 * Works in browsers (window.crypto) and in Node >= 20 (globalThis.crypto), which the tests use
 * (vault/tests_js/hpcrypto.test.js). Exposed as window.CS0RHP in browsers and module.exports in Node.
 *
 * Decrypted values only ever live in JS variables; this module never touches the DOM, storage,
 * cookies or the network.
 */
(function (root, factory) {
  'use strict';
  var api = factory(root.crypto || (typeof require === 'function' ? require('node:crypto').webcrypto : null));
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.CS0RHP = api;
  }
}(typeof globalThis !== 'undefined' ? globalThis : this, function (webcrypto) {
  'use strict';
  if (!webcrypto || !webcrypto.subtle) {
    throw new Error('WebCrypto is not available (a secure https:// page is required).');
  }
  var subtle = webcrypto.subtle;
  var enc = new TextEncoder();
  var dec = new TextDecoder();

  var PBKDF2_ITERATIONS = 600000;
  var PBKDF2_MIN_ITERATIONS = 600000;
  var FORMAT_ITEM = 'cs0r-hp-1';
  var FORMAT_SEAL = 'cs0r-ecies-1';
  var CURVE = { name: 'ECDH', namedCurve: 'P-256' };

  // --- encoding -----------------------------------------------------------------------------
  function b64(bytes) {
    var u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    var s = '';
    for (var i = 0; i < u8.length; i += 0x8000) {
      s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    }
    return btoa(s);
  }
  function unb64(text) {
    var s = atob(String(text));
    var out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function hex(bytes) {
    return Array.prototype.map.call(new Uint8Array(bytes), function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('');
  }
  function random(n) {
    var out = new Uint8Array(n);
    webcrypto.getRandomValues(out);
    return out;
  }
  function concat(a, b) {
    var out = new Uint8Array(a.length + b.length);
    out.set(a, 0);
    out.set(b, a.length);
    return out;
  }
  /** Overwrite a typed array (best effort: JS gives no guarantee against copies). */
  function wipe(u8) {
    if (u8 && u8.fill) u8.fill(0);
  }

  // --- additional authenticated data (must match vault/hostproof.py) ------------------------
  var aad = {
    keypair: function (userId, version) { return 'cs0r-hp-kp-1|' + userId + '|' + version; },
    item: function (orgId, recordUuid, itemKeyVersion) {
      return 'cs0r-hp-item-1|' + orgId + '|' + recordUuid + '|' + itemKeyVersion;
    },
    itemKey: function (recordUuid, itemKeyVersion, recipientId, recipientFingerprint) {
      return 'cs0r-hp-ik-1|' + recordUuid + '|' + itemKeyVersion + '|' + recipientId + '|' + recipientFingerprint;
    },
    recovery: function (userId, version, recoveryFingerprint) {
      return 'cs0r-hp-rec-1|' + userId + '|' + version + '|' + recoveryFingerprint;
    },
    recoveryFile: function (version, fingerprint) {
      return 'cs0r-hp-recfile-1|' + version + '|' + fingerprint;
    },
  };

  // --- primitives ---------------------------------------------------------------------------
  async function gcmEncrypt(key, plaintextBytes, aadText) {
    var iv = random(12);
    var ct = await subtle.encrypt({ name: 'AES-GCM', iv: iv, additionalData: enc.encode(aadText), tagLength: 128 },
      key, plaintextBytes);
    return { iv: b64(iv), ct: b64(ct) };
  }
  async function gcmDecrypt(key, ivB64, ctB64, aadText) {
    var pt = await subtle.decrypt({ name: 'AES-GCM', iv: unb64(ivB64), additionalData: enc.encode(aadText),
      tagLength: 128 }, key, unb64(ctB64));
    return new Uint8Array(pt);
  }

  /** PBKDF2-SHA256 passphrase -> non-extractable AES-256-GCM key. */
  async function derivePassphraseKey(passphrase, saltB64, iterations) {
    if (!passphrase) throw new Error('A passphrase is required.');
    iterations = iterations || PBKDF2_ITERATIONS;
    if (iterations < PBKDF2_MIN_ITERATIONS) throw new Error('Key derivation iterations below the minimum.');
    var base = await subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
    return subtle.deriveKey({ name: 'PBKDF2', hash: 'SHA-256', salt: unb64(saltB64), iterations: iterations },
      base, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  }

  async function fingerprintOf(spkiB64) {
    return hex(await subtle.digest('SHA-256', unb64(spkiB64)));
  }
  /** "abcd ef01 ..." for people comparing fingerprints. */
  function formatFingerprint(fp) {
    return String(fp).match(/.{1,4}/g).join(' ');
  }

  async function generateKeyPair() {
    var pair = await subtle.generateKey(CURVE, true, ['deriveBits']);
    var spki = b64(await subtle.exportKey('spki', pair.publicKey));
    return { publicKey: pair.publicKey, privateKey: pair.privateKey, publicKeyB64: spki,
      fingerprint: await fingerprintOf(spki) };
  }
  function importPublicKey(spkiB64) {
    return subtle.importKey('spki', unb64(spkiB64), CURVE, true, []);
  }
  function importPrivateKey(pkcs8Bytes) {
    // Extractable: re-wrapping under a new passphrase or the recovery key needs the PKCS#8 bytes.
    return subtle.importKey('pkcs8', pkcs8Bytes, CURVE, true, ['deriveBits']);
  }

  /** ECIES seal: only the holder of the private key for `recipientSpkiB64` can open it. */
  async function seal(bytes, recipientSpkiB64, aadText) {
    var recipient = await importPublicKey(recipientSpkiB64);
    var eph = await subtle.generateKey(CURVE, true, ['deriveBits']);
    var epk = new Uint8Array(await subtle.exportKey('spki', eph.publicKey));
    var key = await sealKey(eph.privateKey, recipient, epk, unb64(recipientSpkiB64), aadText);
    var box = await gcmEncrypt(key, bytes, aadText);
    return JSON.stringify({ v: FORMAT_SEAL, epk: b64(epk), iv: box.iv, ct: box.ct });
  }
  async function open(sealedJson, privateKey, ownSpkiB64, aadText) {
    var box = JSON.parse(sealedJson);
    if (!box || box.v !== FORMAT_SEAL) throw new Error('Unknown sealed-key format.');
    var epk = unb64(box.epk);
    var ephPublic = await subtle.importKey('spki', epk, CURVE, false, []);
    var key = await sealKey(privateKey, ephPublic, epk, unb64(ownSpkiB64), aadText);
    return gcmDecrypt(key, box.iv, box.ct, aadText);
  }
  async function sealKey(privateKey, publicKey, epkSpki, recipientSpki, aadText) {
    var shared = new Uint8Array(await subtle.deriveBits({ name: 'ECDH', public: publicKey }, privateKey, 256));
    var salt = new Uint8Array(await subtle.digest('SHA-256', concat(epkSpki, recipientSpki)));
    var ikm = await subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey']);
    wipe(shared);
    return subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: salt, info: enc.encode('cs0r-hp-seal-1|' + aadText) },
      ikm, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  }

  // --- user key pair --------------------------------------------------------------------------
  /**
   * A new key pair for `userId`, its private key wrapped under `passphrase`.
   * Returns {record (what the server stores), privateKey (CryptoKey, keep in memory only)}.
   */
  async function createUserKeypair(userId, version, passphrase, iterations) {
    var pair = await generateKeyPair();
    var wrapped = await wrapPrivateKey(pair.privateKey, userId, version, passphrase, iterations);
    return {
      privateKey: pair.privateKey,
      record: Object.assign({ version: version, public_key: pair.publicKeyB64, fingerprint: pair.fingerprint },
        wrapped),
    };
  }
  async function wrapPrivateKey(privateKey, userId, version, passphrase, iterations) {
    iterations = iterations || PBKDF2_ITERATIONS;
    var salt = b64(random(16));
    var kek = await derivePassphraseKey(passphrase, salt, iterations);
    var pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', privateKey));
    var box = await gcmEncrypt(kek, pkcs8, aad.keypair(userId, version));
    wipe(pkcs8);
    return { kdf: 'PBKDF2-SHA256', kdf_iterations: iterations, kdf_salt: salt,
      wrapped_private_key: box.ct, wrap_iv: box.iv };
  }
  /** Unlock: passphrase + the server's record -> private CryptoKey. Throws on a wrong passphrase. */
  async function unlockPrivateKey(record, userId, passphrase) {
    var kek = await derivePassphraseKey(passphrase, record.kdf_salt, record.kdf_iterations);
    var pkcs8 = await gcmDecrypt(kek, record.wrap_iv, record.wrapped_private_key, aad.keypair(userId, record.version));
    try {
      return await importPrivateKey(pkcs8);
    } finally {
      wipe(pkcs8);
    }
  }
  async function wrapPrivateKeyForRecovery(privateKey, userId, version, recoveryKey) {
    var pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', privateKey));
    try {
      return await seal(pkcs8, recoveryKey.public_key, aad.recovery(userId, version, recoveryKey.fingerprint));
    } finally {
      wipe(pkcs8);
    }
  }
  /** Recovery custodian: open a user's recovery wrap with the recovery private key. */
  async function recoverPrivateKey(recoveryWrapped, recoveryPrivateKey, recoveryKey, userId, version) {
    var pkcs8 = await open(recoveryWrapped, recoveryPrivateKey, recoveryKey.public_key,
      aad.recovery(userId, version, recoveryKey.fingerprint));
    try {
      return await importPrivateKey(pkcs8);
    } finally {
      wipe(pkcs8);
    }
  }

  // --- recovery key (install-wide) --------------------------------------------------------------
  /** A new recovery key pair; the private half is returned as a passphrase-protected file. */
  async function createRecoveryKey(version, filePassphrase, iterations) {
    iterations = iterations || PBKDF2_ITERATIONS;
    var pair = await generateKeyPair();
    var salt = b64(random(16));
    var kek = await derivePassphraseKey(filePassphrase, salt, iterations);
    var pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', pair.privateKey));
    var box = await gcmEncrypt(kek, pkcs8, aad.recoveryFile(version, pair.fingerprint));
    wipe(pkcs8);
    return {
      publicKeyB64: pair.publicKeyB64,
      fingerprint: pair.fingerprint,
      file: { type: 'clientst0r-vault-recovery-key', format: 1, version: version, fingerprint: pair.fingerprint,
        public_key: pair.publicKeyB64, kdf: 'PBKDF2-SHA256', kdf_iterations: iterations, kdf_salt: salt,
        iv: box.iv, wrapped_private_key: box.ct },
    };
  }
  async function openRecoveryFile(file, filePassphrase) {
    if (!file || file.type !== 'clientst0r-vault-recovery-key') throw new Error('Not a recovery key file.');
    if (await fingerprintOf(file.public_key) !== file.fingerprint) throw new Error('Recovery key file is damaged.');
    var kek = await derivePassphraseKey(filePassphrase, file.kdf_salt, file.kdf_iterations);
    var pkcs8 = await gcmDecrypt(kek, file.iv, file.wrapped_private_key, aad.recoveryFile(file.version, file.fingerprint));
    try {
      return await importPrivateKey(pkcs8);
    } finally {
      wipe(pkcs8);
    }
  }

  // --- items ------------------------------------------------------------------------------------
  function newItemKey() {
    return random(32);
  }
  async function itemCryptoKey(itemKeyBytes) {
    return subtle.importKey('raw', itemKeyBytes, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
  }
  /** Encrypt the payload object {password, totp_seed, secure_notes, license_key, notes, username, url}. */
  async function encryptItem(payload, itemKeyBytes, orgId, recordUuid, itemKeyVersion) {
    var bytes = enc.encode(JSON.stringify(payload));
    var box = await gcmEncrypt(await itemCryptoKey(itemKeyBytes), bytes, aad.item(orgId, recordUuid, itemKeyVersion));
    wipe(bytes);
    return { format: FORMAT_ITEM, item_key_version: itemKeyVersion, ciphertext: box.ct, iv: box.iv };
  }
  async function decryptItem(item, itemKeyBytes, orgId, recordUuid) {
    var bytes = await gcmDecrypt(await itemCryptoKey(itemKeyBytes), item.iv, item.ciphertext,
      aad.item(orgId, recordUuid, item.item_key_version));
    try {
      return JSON.parse(dec.decode(bytes));
    } finally {
      wipe(bytes);
    }
  }
  /** Seal an item key to one recipient {user_id, public_key, fingerprint}. */
  async function wrapItemKey(itemKeyBytes, recordUuid, itemKeyVersion, recipient) {
    var fp = await fingerprintOf(recipient.public_key);
    if (fp !== recipient.fingerprint) throw new Error('Recipient key does not match its fingerprint.');
    return {
      user_id: recipient.user_id,
      fingerprint: fp,
      wrapped_key: await seal(itemKeyBytes, recipient.public_key,
        aad.itemKey(recordUuid, itemKeyVersion, recipient.user_id, fp)),
    };
  }
  async function unwrapItemKey(wrappedKey, privateKey, ownSpkiB64, ownFingerprint, recordUuid, itemKeyVersion, userId) {
    return open(wrappedKey, privateKey, ownSpkiB64, aad.itemKey(recordUuid, itemKeyVersion, userId, ownFingerprint));
  }

  /** A readable random one-time passphrase (recovery resets): 25 characters, ~125 bits. */
  function randomPassphrase() {
    var alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
    var bytes = random(25);
    var out = '';
    for (var i = 0; i < bytes.length; i++) {
      out += alphabet[bytes[i] & 31];
      if (i % 5 === 4 && i < bytes.length - 1) out += '-';
    }
    wipe(bytes);
    return out;
  }

  return {
    PBKDF2_ITERATIONS: PBKDF2_ITERATIONS,
    PBKDF2_MIN_ITERATIONS: PBKDF2_MIN_ITERATIONS,
    FORMAT_ITEM: FORMAT_ITEM,
    FORMAT_SEAL: FORMAT_SEAL,
    aad: aad,
    b64: b64,
    unb64: unb64,
    wipe: wipe,
    fingerprintOf: fingerprintOf,
    formatFingerprint: formatFingerprint,
    derivePassphraseKey: derivePassphraseKey,
    seal: seal,
    open: open,
    createUserKeypair: createUserKeypair,
    wrapPrivateKey: wrapPrivateKey,
    unlockPrivateKey: unlockPrivateKey,
    wrapPrivateKeyForRecovery: wrapPrivateKeyForRecovery,
    recoverPrivateKey: recoverPrivateKey,
    createRecoveryKey: createRecoveryKey,
    openRecoveryFile: openRecoveryFile,
    newItemKey: newItemKey,
    encryptItem: encryptItem,
    decryptItem: decryptItem,
    wrapItemKey: wrapItemKey,
    unwrapItemKey: unwrapItemKey,
    randomPassphrase: randomPassphrase,
  };
}));
