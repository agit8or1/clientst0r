/*
 * Clientst0r high-security vault: client-side cryptography (roadmap 151.16 / 151.19).
 *
 * Plain WebCrypto only (no library; the one construction written here is Shamir secret sharing over
 * GF(2^8), for the optional M-of-N split of the install recovery key):
 *   - passphrase key:   PBKDF2-SHA256 (>= 600 000 iterations, 16-byte salt) -> AES-256-GCM key
 *   - user key pair:    ECDH P-256 (private key kept as PKCS#8, wrapped with AES-256-GCM)
 *   - sealing to a public key (ECIES): ephemeral ECDH P-256 -> HKDF-SHA256 -> AES-256-GCM
 *   - item encryption:  random 256-bit item key, AES-256-GCM, 96-bit random IV
 *   - personal recovery kit: random 256-bit kit key (shown once as Base32) -> HKDF-SHA256 -> AES-256-GCM
 *     wrap of the private key
 *   - fingerprint pins: HMAC-SHA256 under a key only the private-key holder can derive
 *     (ECDH of the user's own key pair -> HKDF-SHA256), so a pin the server altered fails to verify
 *   - M-of-N recovery: the recovery private key split with Shamir (GF(2^8), AES polynomial 0x11b), each
 *     share sealed to one custodian; shares move between custodians only re-sealed to the combiner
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
    kit: function (userId, version, kitIdHex) {
      return 'cs0r-hp-kit-1|' + userId + '|' + version + '|' + kitIdHex;
    },
    pin: function (ownerId, ownerVersion, subjectId, fingerprint, verified) {
      return 'cs0r-hp-pin-1|' + ownerId + '|' + ownerVersion + '|' + subjectId + '|' + fingerprint + '|' + verified;
    },
    share: function (recoveryVersion, recoveryFingerprint, custodianId, custodianFingerprint, threshold, count) {
      return 'cs0r-hp-share-1|' + recoveryVersion + '|' + recoveryFingerprint + '|' + custodianId + '|' +
        custodianFingerprint + '|' + threshold + '|' + count;
    },
    release: function (requestId, recoveryFingerprint, fromUserId, toUserId, toFingerprint) {
      return 'cs0r-hp-release-1|' + requestId + '|' + recoveryFingerprint + '|' + fromUserId + '|' + toUserId + '|' +
        toFingerprint;
    },
  };
  /** My Vault (personal) items have no customer: their AAD scope is the owner, "u<user id>". */
  function personalScope(userId) { return 'u' + userId; }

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

  // --- personal recovery kit (151.19) ----------------------------------------------------------
  var B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  function base32(bytes) {
    var bits = 0, value = 0, out = '';
    for (var i = 0; i < bytes.length; i++) {
      value = (value << 8) | bytes[i];
      bits += 8;
      while (bits >= 5) { out += B32[(value >>> (bits - 5)) & 31]; bits -= 5; }
    }
    if (bits > 0) out += B32[(value << (5 - bits)) & 31];
    return out;
  }
  function unbase32(text) {
    var clean = String(text).toUpperCase().replace(/[\s-]/g, '');
    var bits = 0, value = 0, out = [];
    for (var i = 0; i < clean.length; i++) {
      var v = B32.indexOf(clean[i]);
      if (v < 0) throw new Error('The recovery kit code contains a character that is not in it.');
      value = (value << 5) | v;
      bits += 5;
      if (bits >= 8) { out.push((value >>> (bits - 8)) & 0xff); bits -= 8; }
    }
    return new Uint8Array(out);
  }
  async function kitId(kitBytes) {
    return hex(await subtle.digest('SHA-256', concat(enc.encode('cs0r-hp-kit-id-1|'), kitBytes))).slice(0, 32);
  }
  async function kitKey(kitBytes, userId, version) {
    var ikm = await subtle.importKey('raw', kitBytes, 'HKDF', false, ['deriveKey']);
    return subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(32),
      info: enc.encode('cs0r-hp-kit-1|' + userId + '|' + version) }, ikm, { name: 'AES-GCM', length: 256 }, false,
    ['encrypt', 'decrypt']);
  }
  /**
   * A personal recovery kit for `privateKey`: a random 256-bit code shown to the user once (Base32, 13 groups
   * of 4) and a second wrap of the private key under it. Returns {code, record (what the server stores)}.
   */
  async function createRecoveryKit(privateKey, userId, version) {
    var kitBytes = random(32);
    try {
      var id = await kitId(kitBytes);
      var key = await kitKey(kitBytes, userId, version);
      var pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', privateKey));
      var box = await gcmEncrypt(key, pkcs8, aad.kit(userId, version, id));
      wipe(pkcs8);
      var code = base32(kitBytes).match(/.{1,4}/g).join('-');
      return { code: code, record: { kit_id: id, kit_wrapped_private_key: box.ct, kit_wrap_iv: box.iv } };
    } finally {
      wipe(kitBytes);
    }
  }
  /** Open the kit wrap of `record` (the user's key record) with the code the user typed. */
  async function openRecoveryKit(record, userId, code) {
    var kitBytes = unbase32(code);
    try {
      if (kitBytes.length !== 32) throw new Error('That is not a complete recovery kit code.');
      var id = await kitId(kitBytes);
      if (!record.kit_id || id !== record.kit_id) throw new Error('That recovery kit is not the one on file for this key.');
      var key = await kitKey(kitBytes, userId, record.version);
      var pkcs8 = await gcmDecrypt(key, record.kit_wrap_iv, record.kit_wrapped_private_key,
        aad.kit(userId, record.version, id));
      try {
        return await importPrivateKey(pkcs8);
      } finally {
        wipe(pkcs8);
      }
    } finally {
      wipe(kitBytes);
    }
  }

  // --- fingerprint pins (151.19) ----------------------------------------------------------------
  /**
   * The key that authenticates this user's pins: ECDH of the user's own private and public key (a value
   * only the holder of the private key can compute) -> HKDF-SHA256 -> HMAC-SHA256. The server stores pins
   * with their MAC; a pin it altered or invented does not verify, so a swapped recipient key shows as
   * changed instead of silently trusted.
   */
  async function pinKey(privateKey, ownSpkiB64) {
    var own = await importPublicKey(ownSpkiB64);
    var shared = new Uint8Array(await subtle.deriveBits({ name: 'ECDH', public: own }, privateKey, 256));
    var ikm = await subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey']);
    wipe(shared);
    return subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(await subtle.digest('SHA-256',
      unb64(ownSpkiB64))), info: enc.encode('cs0r-hp-pin-1') }, ikm, { name: 'HMAC', hash: 'SHA-256', length: 256 },
    false, ['sign', 'verify']);
  }
  function pinText(pin) {
    return aad.pin(pin.owner_id, pin.owner_version, pin.subject_id, pin.fingerprint, pin.verified ? 1 : 0);
  }
  /** MAC of a pin {owner_id, owner_version, subject_id, fingerprint, verified}. */
  async function pinMac(key, pin) {
    return hex(await subtle.sign('HMAC', key, enc.encode(pinText(pin))));
  }
  async function pinValid(key, pin) {
    if (!pin || typeof pin.mac !== 'string' || !/^[0-9a-f]{64}$/.test(pin.mac)) return false;
    var mac = new Uint8Array(pin.mac.match(/../g).map(function (h) { return parseInt(h, 16); }));
    return subtle.verify('HMAC', key, mac, enc.encode(pinText(pin)));
  }
  /**
   * Compare a directory key {user_id, fingerprint} with this user's pin for that person:
   * 'new' (no pin yet: trust on first use, unverified), 'pinned' / 'verified' (same key),
   * 'changed' (the person's key differs from the pinned one) or 'tampered' (the stored pin does not verify).
   */
  async function pinStatus(key, pin, directoryEntry) {
    if (!pin) return 'new';
    if (!(await pinValid(key, pin)) || pin.subject_id !== directoryEntry.user_id) return 'tampered';
    if (pin.fingerprint !== directoryEntry.fingerprint) return 'changed';
    return pin.verified ? 'verified' : 'pinned';
  }

  // --- Shamir secret sharing over GF(2^8) (151.19) ------------------------------------------------
  // Tables for the AES field (x^8 + x^4 + x^3 + x + 1), generator 3. Table lookups are not constant time;
  // splitting and combining run once, in the custodian's own browser, on a key that never leaves it.
  var GF_EXP = new Uint8Array(510);
  var GF_LOG = new Uint8Array(256);
  (function () {
    var x = 1;
    for (var i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      var x2 = (x << 1) ^ ((x & 0x80) ? 0x11b : 0);
      x = (x2 ^ x) & 0xff;
    }
    for (var j = 255; j < 510; j++) GF_EXP[j] = GF_EXP[j - 255];
  }());
  function gfMul(a, b) {
    return (a === 0 || b === 0) ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];
  }
  function gfDiv(a, b) {
    if (b === 0) throw new Error('Division by zero.');
    return a === 0 ? 0 : GF_EXP[(GF_LOG[a] + 255 - GF_LOG[b]) % 255];
  }
  /** Split `secret` (Uint8Array) into `n` shares, any `m` of which rebuild it. Share = [x, y...]. */
  function shamirSplit(secret, n, m) {
    if (!(secret instanceof Uint8Array) || !secret.length) throw new Error('Nothing to split.');
    if (!(Number.isInteger(n) && Number.isInteger(m) && m >= 2 && n >= m && n <= 255)) {
      throw new Error('Choose at least 2 required shares and no more shares than custodians (at most 255).');
    }
    var shares = [];
    for (var i = 0; i < n; i++) {
      var share = new Uint8Array(secret.length + 1);
      share[0] = i + 1;
      shares.push(share);
    }
    var coeffs = new Uint8Array(m - 1);
    for (var j = 0; j < secret.length; j++) {
      webcrypto.getRandomValues(coeffs);
      for (var s = 0; s < n; s++) {
        var x = s + 1, acc = 0;
        for (var k = m - 2; k >= 0; k--) acc = gfMul(acc ^ coeffs[k], x);
        shares[s][j + 1] = acc ^ secret[j];
      }
    }
    wipe(coeffs);
    return shares;
  }
  /** Rebuild the secret from shares (Lagrange interpolation at 0). Fewer than m shares give unrelated bytes. */
  function shamirCombine(shares) {
    if (!Array.isArray(shares) || shares.length < 2) throw new Error('At least two shares are needed.');
    var len = shares[0].length, xs = [];
    shares.forEach(function (sh) {
      if (!(sh instanceof Uint8Array) || sh.length !== len || len < 2) throw new Error('The shares do not belong together.');
      if (sh[0] === 0 || xs.indexOf(sh[0]) >= 0) throw new Error('A share is repeated or damaged.');
      xs.push(sh[0]);
    });
    var out = new Uint8Array(len - 1);
    for (var j = 1; j < len; j++) {
      var acc = 0;
      for (var i = 0; i < shares.length; i++) {
        var basis = 1;
        for (var k = 0; k < shares.length; k++) {
          if (k !== i) basis = gfMul(basis, gfDiv(xs[k], xs[k] ^ xs[i]));
        }
        acc ^= gfMul(shares[i][j], basis);
      }
      out[j - 1] = acc;
    }
    return out;
  }

  /** The SPKI (base64) of the public half of an ECDH private CryptoKey. */
  async function publicKeyOfPrivate(privateKey) {
    var jwk = await subtle.exportKey('jwk', privateKey);
    var pub = await subtle.importKey('jwk', { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y, ext: true }, CURVE,
      true, []);
    return b64(await subtle.exportKey('spki', pub));
  }

  /**
   * A new install recovery key split among custodians {user_id, public_key, fingerprint}: any `threshold` of
   * them can rebuild it, fewer learn nothing about it. Each share is sealed to one custodian's key; nothing
   * else of the private half exists afterwards.
   */
  async function createSplitRecoveryKey(version, custodians, threshold) {
    if (!Array.isArray(custodians)) throw new Error('Choose the custodians.');
    var pair = await generateKeyPair();
    var pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', pair.privateKey));
    var parts = shamirSplit(pkcs8, custodians.length, threshold);
    wipe(pkcs8);
    try {
      var shares = [];
      for (var i = 0; i < custodians.length; i++) {
        var c = custodians[i];
        if (await fingerprintOf(c.public_key) !== c.fingerprint) throw new Error('A custodian key does not match its fingerprint.');
        shares.push({ user_id: c.user_id, fingerprint: c.fingerprint, index: parts[i][0],
          sealed_share: await seal(parts[i], c.public_key,
            aad.share(version, pair.fingerprint, c.user_id, c.fingerprint, threshold, custodians.length)) });
      }
      return { publicKeyB64: pair.publicKeyB64, fingerprint: pair.fingerprint, threshold: threshold,
        share_count: custodians.length, shares: shares };
    } finally {
      parts.forEach(wipe);
    }
  }
  /** A custodian opens their own share. `recoveryKey` = {version, fingerprint, threshold, share_count}. */
  async function openShare(share, recoveryKey, privateKey, own) {
    var bytes = await open(share.sealed_share, privateKey, own.public_key,
      aad.share(recoveryKey.version, recoveryKey.fingerprint, own.user_id, own.fingerprint, recoveryKey.threshold,
        recoveryKey.share_count));
    if (bytes[0] !== share.index) {
      wipe(bytes);
      throw new Error('The share is damaged.');
    }
    return bytes;
  }
  /** Re-seal an opened share to the custodian who combines (for one recovery request). */
  async function releaseShare(shareBytes, requestId, recoveryFingerprint, fromUserId, to) {
    if (await fingerprintOf(to.public_key) !== to.fingerprint) throw new Error('The requester key does not match its fingerprint.');
    return seal(shareBytes, to.public_key, aad.release(requestId, recoveryFingerprint, fromUserId, to.user_id, to.fingerprint));
  }
  async function openRelease(sealed, requestId, recoveryFingerprint, fromUserId, privateKey, own) {
    return open(sealed, privateKey, own.public_key,
      aad.release(requestId, recoveryFingerprint, fromUserId, own.user_id, own.fingerprint));
  }
  /** Rebuild the recovery private key from opened shares; refuses unless it matches `recoveryFingerprint`. */
  async function combineRecoveryKey(shareBytesList, recoveryFingerprint) {
    var pkcs8 = shamirCombine(shareBytesList);
    var key;
    try {
      key = await importPrivateKey(pkcs8);
    } catch (e) {
      throw new Error('These shares do not rebuild the recovery key (too few, or from another key).');
    } finally {
      wipe(pkcs8);
    }
    if (await fingerprintOf(await publicKeyOfPrivate(key)) !== recoveryFingerprint) {
      throw new Error('These shares do not rebuild the recovery key (too few, or from another key).');
    }
    return key;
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
    personalScope: personalScope,
    base32: base32,
    unbase32: unbase32,
    createRecoveryKit: createRecoveryKit,
    openRecoveryKit: openRecoveryKit,
    pinKey: pinKey,
    pinMac: pinMac,
    pinValid: pinValid,
    pinStatus: pinStatus,
    shamirSplit: shamirSplit,
    shamirCombine: shamirCombine,
    publicKeyOfPrivate: publicKeyOfPrivate,
    createSplitRecoveryKey: createSplitRecoveryKey,
    openShare: openShare,
    releaseShare: releaseShare,
    openRelease: openRelease,
    combineRecoveryKey: combineRecoveryKey,
  };
}));
