/*
 * Clientst0r high-security vault pages (roadmap 151.16 / 151.17 / 151.19).
 *
 * Wires the pages under /vault/hp/ to the crypto module (hpcrypto.js, window.CS0RHP).
 * The passphrase, the unlocked private key, item keys and decrypted values live only in this
 * script's variables: never in the DOM except the field the user asked to see, never in storage,
 * cookies or URLs. The page locks itself (forgets them) after 5 minutes without activity, when
 * the tab is hidden for 5 minutes, or when the server reports a lockdown (/vault/hp/state/).
 */
(function () {
  'use strict';
  var HP = window.CS0RHP;
  var app = document.getElementById('hp-app');
  if (!app || !HP) return;

  var AUTO_LOCK_MS = 5 * 60 * 1000;
  var CLIPBOARD_CLEAR_MS = 30 * 1000;
  var session = { privateKey: null, keypair: null, userId: null, timer: null };
  var state = null;

  // --- helpers ----------------------------------------------------------------------------------
  function $(id) { return document.getElementById(id); }
  function data(name) { return app.getAttribute('data-' + name) || ''; }
  function csrf() {
    var input = document.querySelector('#hp-app input[name=csrfmiddlewaretoken]');
    return input ? input.value : '';
  }
  function status(message, kind) {
    var box = $('hp-status');
    if (!box) return;
    box.textContent = message || '';
    box.className = 'alert mt-3 ' + (kind === 'error' ? 'alert-danger' : kind === 'ok' ? 'alert-success' : 'alert-info');
    box.classList.toggle('d-none', !message);
  }
  function show(id, on) { var el = $(id); if (el) el.classList.toggle('d-none', !on); }

  function api(url, body) {
    var opts = { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' };
    if (body !== undefined) {
      opts.method = 'POST';
      opts.headers['Content-Type'] = 'application/json';
      opts.headers['X-CSRFToken'] = csrf();
      opts.body = JSON.stringify(body);
    }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) {
          var err = new Error(j.error || ('Request failed (' + r.status + ')'));
          err.code = j.code || '';
          err.status = r.status;
          throw err;
        }
        return j;
      });
    });
  }

  /** Run fn; if the server wants a fresh identity confirmation, ask for it once and retry. */
  function withStepUp(fn) {
    return fn().catch(function (err) {
      if (err.code !== 'step_up_required') throw err;
      return askStepUp().then(fn);
    });
  }
  function askStepUp() {
    return new Promise(function (resolve, reject) {
      var form = $('hp-stepup');
      if (!form) { reject(new Error('Confirm your identity on the entry page first.')); return; }
      show('hp-stepup', true);
      status('Confirm your sign-in password (and authenticator code) to continue.', 'info');
      $('hp-stepup-password').focus();
      form.onsubmit = function (ev) {
        ev.preventDefault();
        var fd = new FormData();
        fd.append('password', $('hp-stepup-password').value);
        fd.append('otp', $('hp-stepup-otp').value);
        fd.append('csrfmiddlewaretoken', csrf());
        fetch(data('confirm-url'), { method: 'POST', body: fd, credentials: 'same-origin' })
          .then(function (r) { return r.json().then(function (j) { return [r.ok, j]; }); })
          .then(function (res) {
            $('hp-stepup-password').value = '';
            $('hp-stepup-otp').value = '';
            if (!res[0]) { status(res[1].error || 'Identity not confirmed.', 'error'); return; }
            show('hp-stepup', false);
            form.onsubmit = null;
            resolve();
          }).catch(reject);
      };
    });
  }

  function lock(reason) {
    session.privateKey = null;
    session.keypair = null;
    session.pinKey = null;
    document.querySelectorAll('[data-hp-secret]').forEach(function (el) {
      if ('value' in el) el.value = ''; else el.textContent = '';
    });
    show('hp-unlocked', false);
    show('hp-unlock', !!(state && state.enrolled));
    if (reason) status(reason, 'info');
  }
  function touch() {
    clearTimeout(session.timer);
    if (session.privateKey) session.timer = setTimeout(function () { lock('Locked after 5 minutes without activity.'); }, AUTO_LOCK_MS);
  }
  ['click', 'keydown'].forEach(function (ev) { document.addEventListener(ev, touch, true); });

  function loadState() {
    return api(data('state-url')).then(function (s) {
      state = s;
      if (s.state !== 'unlocked') lock('The vault is locked down; high-security entries cannot be opened now.');
      return s;
    });
  }
  setInterval(function () { if (session.privateKey) loadState().catch(function () { lock('Locked: the server could not confirm the vault state.'); }); }, 30000);

  function unlock(passphrase) {
    if (!state || !state.keypair) return Promise.reject(new Error('You have no high-security vault key on this account yet.'));
    return HP.unlockPrivateKey(state.keypair, state.user_id, passphrase).then(function (key) {
      session.privateKey = key;
      session.keypair = state.keypair;
      session.userId = state.user_id;
      touch();
      return key;
    }, function () { throw new Error('Wrong vault passphrase.'); });
  }
  function bindUnlock(onUnlocked) {
    var form = $('hp-unlock-form');
    if (!form) return;
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var field = $('hp-passphrase');
      var pass = field.value;
      field.value = '';
      status('Unlocking…');
      unlock(pass).then(function () {
        status('');
        show('hp-unlock', false);
        show('hp-unlocked', true);
        if (state.keypair.must_change_passphrase) {
          status('Your key was reset by a recovery custodian. Choose a new passphrase now (My vault key page).', 'error');
        }
        return onUnlocked && onUnlocked();
      }).catch(function (err) { status(err.message, 'error'); });
    });
  }

  function strongEnough(p1, p2) {
    if (p1 !== p2) return 'The two passphrases differ.';
    if (p1.length < 14) return 'Use at least 14 characters (a few unrelated words work well).';
    if (new Set(p1).size < 6) return 'That passphrase is too repetitive.';
    return '';
  }
  function copyText(text) {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(function () {
      status('Copied. The clipboard is cleared in 30 seconds where the browser allows it.', 'ok');
      setTimeout(function () { navigator.clipboard.writeText('').catch(function () {}); }, CLIPBOARD_CLEAR_MS);
    });
  }
  function sha256hex(text) {
    return crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)).then(function (d) {
      return Array.prototype.map.call(new Uint8Array(d), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
    });
  }

  // RFC 6238 TOTP (SHA-1, 30 s, 6 digits) from a Base32 seed or an otpauth:// URI, in the browser.
  function totp(seed) {
    var secret = seed;
    if (/^otpauth:\/\//i.test(seed)) {
      try { secret = new URL(seed).searchParams.get('secret') || ''; } catch (e) { secret = ''; }
    }
    secret = secret.replace(/[\s=]/g, '').toUpperCase();
    var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    var bits = '', bytes = [];
    for (var i = 0; i < secret.length; i++) {
      var v = alphabet.indexOf(secret[i]);
      if (v < 0) return Promise.reject(new Error('Unreadable TOTP seed.'));
      bits += ('00000' + v.toString(2)).slice(-5);
    }
    for (var j = 0; j + 8 <= bits.length; j += 8) bytes.push(parseInt(bits.slice(j, j + 8), 2));
    var counter = Math.floor(Date.now() / 1000 / 30);
    var msg = new Uint8Array(8);
    for (var k = 7; k >= 0; k--) { msg[k] = counter & 0xff; counter = Math.floor(counter / 256); }
    return crypto.subtle.importKey('raw', new Uint8Array(bytes), { name: 'HMAC', hash: 'SHA-1' }, false, ['sign'])
      .then(function (key) { return crypto.subtle.sign('HMAC', key, msg); })
      .then(function (sig) {
        var h = new Uint8Array(sig);
        var o = h[h.length - 1] & 0xf;
        var code = ((h[o] & 0x7f) << 24 | h[o + 1] << 16 | h[o + 2] << 8 | h[o + 3]) % 1000000;
        return ('000000' + code).slice(-6);
      });
  }

  // --- recipients and fingerprint pins (151.19) ---------------------------------------------------
  // Each recipient is compared with this user's pin of their key. The pins are stored on the server with a
  // MAC only this user's unlocked key can compute (HP.pinKey), so a key the server swapped shows as changed
  // and a pin it rewrote shows as altered; both block wrapping to that person until the user compares the
  // fingerprint again (in person or by phone) and re-pins it.
  var pinStatusOf = {};
  function pinFor(userId) {
    return (state && state.pins || []).filter(function (p) { return p.subject_id === userId; })[0] || null;
  }
  function pinKeyPromise() {
    if (!session.pinKey) session.pinKey = HP.pinKey(session.privateKey, session.keypair.public_key);
    return session.pinKey;
  }
  function computePinStatuses(list) {
    if (!session.privateKey) return Promise.resolve();
    return pinKeyPromise().then(function (key) {
      return Promise.all(list.map(function (r) {
        if (r.user_id === state.user_id) { pinStatusOf[r.user_id] = 'self'; return null; }
        return HP.pinStatus(key, pinFor(r.user_id), r).then(function (st) { pinStatusOf[r.user_id] = st; });
      }));
    });
  }
  function savePins(entries) {
    // entries: [{user_id, fingerprint, verified}]
    if (!entries.length) return Promise.resolve();
    return pinKeyPromise().then(function (key) {
      return Promise.all(entries.map(function (e) {
        var pin = { owner_id: state.user_id, owner_version: session.keypair.version, subject_id: e.user_id,
          fingerprint: e.fingerprint, verified: !!e.verified };
        return HP.pinMac(key, pin).then(function (mac) { pin.mac = mac; return pin; });
      }));
    }).then(function (pins) {
      return api(data('pins-url'), { pins: pins }).then(function () {
        var others = (state.pins || []).filter(function (p) {
          return !pins.some(function (n) { return n.subject_id === p.subject_id; });
        });
        state.pins = others.concat(pins);
      });
    });
  }
  /** Pin first-contact recipients (trust on first use, unverified) after wrapping to them. */
  function pinNewRecipients(list) {
    return savePins(list.filter(function (r) { return pinStatusOf[r.user_id] === 'new'; })
      .map(function (r) { return { user_id: r.user_id, fingerprint: r.fingerprint, verified: false }; }));
  }
  function blockedRecipients(list) {
    return list.filter(function (r) {
      var st = pinStatusOf[r.user_id];
      return st === 'changed' || st === 'tampered';
    });
  }
  var PIN_LABEL = {
    verified: ['ui-badge--done', 'fingerprint verified'],
    pinned: ['ui-badge--neutral', 'pinned, not verified'],
    'new': ['ui-badge--neutral', 'first use: compare the fingerprint'],
    changed: ['ui-badge--danger', 'KEY CHANGED since you pinned it'],
    tampered: ['ui-badge--danger', 'stored pin was altered'],
  };
  function renderRecipients(list, container, opts) {
    return computePinStatuses(list).then(function () {
      container.textContent = '';
      list.forEach(function (r) {
        var st = pinStatusOf[r.user_id];
        var row = document.createElement('div');
        row.className = 'form-check d-flex flex-wrap align-items-center gap-2';
        row.setAttribute('data-hp-recipient', r.user_id);
        row.setAttribute('data-hp-pin', st || '');
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.className = 'form-check-input';
        box.id = 'hp-r-' + r.user_id;
        box.value = r.user_id;
        box.checked = r.user_id === state.user_id || (opts.checkHolders && r.holds_key);
        box.disabled = r.user_id === state.user_id || ((st === 'changed' || st === 'tampered') && !r.holds_key);
        var label = document.createElement('label');
        label.className = 'form-check-label small';
        label.htmlFor = box.id;
        label.textContent = r.name + ' — key ' + HP.formatFingerprint(r.fingerprint).slice(0, 39) + '…' +
          (r.holds_key ? ' (has access)' : '') + (r.revoked ? ' (removed)' : '');
        row.appendChild(box);
        row.appendChild(label);
        if (st && PIN_LABEL[st]) {
          var badge = document.createElement('span');
          badge.className = 'ui-badge ' + PIN_LABEL[st][0];
          badge.textContent = PIN_LABEL[st][1];
          row.appendChild(badge);
        }
        if (st && st !== 'self' && st !== 'verified') {
          var verify = document.createElement('button');
          verify.type = 'button';
          verify.className = 'btn btn-sm btn-link p-0';
          verify.setAttribute('data-hp-verify', r.user_id);
          verify.textContent = st === 'changed' || st === 'tampered' ? 'Compare and accept the new key' : 'Mark verified';
          row.appendChild(verify);
        }
        container.appendChild(row);
      });
    });
  }
  function bindVerify(container, getList, rerender) {
    container.addEventListener('click', function (ev) {
      var t = ev.target.closest('[data-hp-verify]');
      if (!t) return;
      var uid = Number(t.getAttribute('data-hp-verify'));
      var r = getList().filter(function (x) { return x.user_id === uid; })[0];
      if (!r) return;
      var ok = window.confirm('Compare this fingerprint with ' + r.name + ' in person or by phone (not by e-mail or chat):\n\n' +
        HP.formatFingerprint(r.fingerprint) + '\n\nPress OK only if it matches exactly.');
      if (!ok) return;
      savePins([{ user_id: uid, fingerprint: r.fingerprint, verified: true }])
        .then(function () { status('Fingerprint of ' + r.name + ' verified and pinned.', 'ok'); return rerender(); })
        .catch(function (err) { status(err.message, 'error'); });
    });
  }
  function chosenRecipients(list, container) {
    var ids = {};
    container.querySelectorAll('input[type=checkbox]').forEach(function (b) { if (b.checked) ids[b.value] = true; });
    ids[state.user_id] = true;
    return list.filter(function (r) { return ids[r.user_id]; });
  }
  function wrapAll(itemKey, recordUuid, version, recipients) {
    var blocked = blockedRecipients(recipients);
    if (blocked.length) {
      return Promise.reject(new Error('The key of ' + blocked.map(function (r) { return r.name; }).join(', ') +
        ' changed since you pinned it (or the stored pin was altered). Compare the fingerprint with them and accept it first.'));
    }
    return Promise.all(recipients.map(function (r) { return HP.wrapItemKey(itemKey, recordUuid, version, r); }));
  }
  function protectedMetadata() {
    var out = [];
    document.querySelectorAll('input[name=hp-protect-meta]').forEach(function (b) { if (b.checked) out.push(b.value); });
    return out;
  }

  // --- pages ------------------------------------------------------------------------------------
  var pages = {};

  pages.keys = function () {
    loadState().then(function (s) {
      show('hp-enrol', !s.enrolled);
      show('hp-unlock', s.enrolled);
      show('hp-kit-use', !!(s.keypair && s.keypair.has_kit));
      if (s.pending_rotation) status('A key rotation was started and not finished. Rotate again to finish it.', 'info');
    }).catch(function (err) { status(err.message, 'error'); });
    bindUnlock(function () { show('hp-manage', true); });
    bindKit();
    bindRotation();

    var enrolForm = $('hp-enrol-form');
    if (enrolForm) enrolForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var p1 = $('hp-new-pass').value, p2 = $('hp-new-pass2').value;
      var problem = strongEnough(p1, p2);
      if (problem) { status(problem, 'error'); return; }
      var optIn = $('hp-recovery-optin') && $('hp-recovery-optin').checked && state.recovery_key;
      var ack = $('hp-ack-loss') && $('hp-ack-loss').checked;
      if (!optIn && !ack) { status('Without recovery, confirm that a lost passphrase means lost data.', 'error'); return; }
      status('Creating your key (this takes a few seconds)…');
      HP.createUserKeypair(state.user_id, state.next_version, p1).then(function (made) {
        $('hp-new-pass').value = ''; $('hp-new-pass2').value = '';
        var body = Object.assign({ acknowledge_loss: !!ack }, made.record);
        var wrap = optIn ? HP.wrapPrivateKeyForRecovery(made.privateKey, state.user_id, state.next_version, state.recovery_key)
          .then(function (w) { body.recovery_wrapped_private_key = w; body.recovery_key_fingerprint = state.recovery_key.fingerprint; })
          : Promise.resolve();
        return wrap.then(function () { return withStepUp(function () { return api(data('enrol-url'), body); }); });
      }).then(function () {
        status('Your high-security vault key is ready.', 'ok');
        window.location.reload();
      }).catch(function (err) { status(err.message, 'error'); });
    });

    var passForm = $('hp-pass-form');
    if (passForm) passForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var p1 = $('hp-change-pass').value, p2 = $('hp-change-pass2').value;
      var problem = strongEnough(p1, p2);
      if (problem) { status(problem, 'error'); return; }
      status('Re-wrapping your key…');
      HP.wrapPrivateKey(session.privateKey, session.userId, session.keypair.version, p1).then(function (w) {
        $('hp-change-pass').value = ''; $('hp-change-pass2').value = '';
        return api(data('rewrap-url'), Object.assign({ version: session.keypair.version }, w));
      }).then(function () { status('Passphrase changed.', 'ok'); window.location.reload(); })
        .catch(function (err) { status(err.message, 'error'); });
    });

    var recForm = $('hp-recovery-form');
    if (recForm) recForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var optOut = $('hp-recovery-optout') && $('hp-recovery-optout').checked;
      var p = optOut ? Promise.resolve({ version: session.keypair.version, recovery_opt_out: true })
        : HP.wrapPrivateKeyForRecovery(session.privateKey, session.userId, session.keypair.version, state.recovery_key)
          .then(function (w) {
            return { version: session.keypair.version, recovery_wrapped_private_key: w,
              recovery_key_fingerprint: state.recovery_key.fingerprint };
          });
      p.then(function (body) { return api(data('rewrap-url'), body); })
        .then(function () { status('Recovery setting saved.', 'ok'); window.location.reload(); })
        .catch(function (err) { status(err.message, 'error'); });
    });
  };

  // --- 151.19: personal recovery kit, key-pair rotation (keys page) -------------------------------
  function bindKit() {
    var make = $('hp-kit-create');
    if (make) make.addEventListener('click', function () {
      if (!session.privateKey) { status('Unlock first.', 'error'); return; }
      if (session.keypair.has_kit && !window.confirm('Replace your recovery kit? The old code stops working.')) return;
      status('Creating your recovery kit…');
      var made;
      HP.createRecoveryKit(session.privateKey, session.userId, session.keypair.version).then(function (kit) {
        made = kit;
        return withStepUp(function () {
          return api(data('kit-url'), Object.assign({ version: session.keypair.version }, kit.record));
        });
      }).then(function () {
        $('hp-kit-code').textContent = made.code;
        made.code = '';
        show('hp-kit-box', true);
        session.keypair.has_kit = true;
        status('Recovery kit created. Write the code down or print this page now: it is shown only once and is not stored anywhere.', 'ok');
      }).catch(function (err) { status(err.message, 'error'); });
    });
    var printBtn = $('hp-kit-print');
    if (printBtn) printBtn.addEventListener('click', function () { window.print(); });
    var hide = $('hp-kit-done');
    if (hide) hide.addEventListener('click', function () {
      $('hp-kit-code').textContent = '';
      show('hp-kit-box', false);
      status('The code is no longer shown on this page.', 'ok');
    });
    var remove = $('hp-kit-remove');
    if (remove) remove.addEventListener('click', function () {
      if (!window.confirm('Remove your recovery kit? Its code stops working.')) return;
      withStepUp(function () { return api(data('kit-remove-url'), { version: session.keypair.version }); })
        .then(function () { status('Recovery kit removed.', 'ok'); window.location.reload(); })
        .catch(function (err) { status(err.message, 'error'); });
    });
    var useForm = $('hp-kit-use-form');
    if (useForm) useForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var code = $('hp-kit-use-code').value;
      var p1 = $('hp-kit-new-pass').value, p2 = $('hp-kit-new-pass2').value;
      var problem = strongEnough(p1, p2);
      if (problem) { status(problem, 'error'); return; }
      if (!state || !state.keypair) { status('You have no key on this account.', 'error'); return; }
      status('Opening your key with the recovery kit…');
      HP.openRecoveryKit(state.keypair, state.user_id, code).then(function (key) {
        $('hp-kit-use-code').value = '';
        return HP.wrapPrivateKey(key, state.user_id, state.keypair.version, p1);
      }).then(function (w) {
        $('hp-kit-new-pass').value = ''; $('hp-kit-new-pass2').value = '';
        return withStepUp(function () {
          return api(data('rewrap-url'), Object.assign({ version: state.keypair.version, via_kit: true }, w));
        });
      }).then(function () { status('Your key is protected by the new passphrase. Unlock with it now.', 'ok'); window.location.reload(); })
        .catch(function (err) { status(err.message === 'The operation failed for an operation-specific reason' ? 'That recovery kit code does not open this key.' : err.message, 'error'); });
    });
  }

  function rewrapInventory(inv, made, newVersion) {
    var uid = session.userId, oldKp = session.keypair;
    var newPub = { user_id: uid, public_key: made.record.public_key, fingerprint: made.record.fingerprint };
    var jobs = [];
    inv.items.filter(function (i) { return !i.staged; }).forEach(function (i) {
      jobs.push(HP.unwrapItemKey(i.wrapped_key, session.privateKey, oldKp.public_key, oldKp.fingerprint, i.record_uuid,
        i.item_key_version, uid).then(function (ik) {
        return HP.wrapItemKey(ik, i.record_uuid, i.item_key_version, newPub).then(function (w) {
          HP.wipe(ik);
          return { kind: 'item', object_id: i.key_id, wrapped: w.wrapped_key };
        });
      }));
    });
    inv.personal.filter(function (i) { return !i.staged; }).forEach(function (i) {
      jobs.push(HP.unwrapItemKey(i.wrapped_key, session.privateKey, oldKp.public_key, oldKp.fingerprint, i.record_uuid,
        i.item_key_version, uid).then(function (ik) {
        return HP.wrapItemKey(ik, i.record_uuid, i.item_key_version, newPub).then(function (w) {
          HP.wipe(ik);
          return { kind: 'personal', object_id: i.item_id, wrapped: w.wrapped_key };
        });
      }));
    });
    inv.shares.filter(function (sh) { return !sh.staged; }).forEach(function (sh) {
      var rk = sh.recovery_key;
      jobs.push(HP.openShare(sh, rk, session.privateKey, { user_id: uid, public_key: oldKp.public_key,
        fingerprint: oldKp.fingerprint }).then(function (bytes) {
        return HP.seal(bytes, newPub.public_key, HP.aad.share(rk.version, rk.fingerprint, uid, newPub.fingerprint,
          rk.threshold, rk.share_count)).then(function (sealed) {
          HP.wipe(bytes);
          return { kind: 'share', object_id: sh.share_id, wrapped: sealed };
        });
      }));
    });
    var newPinKey = HP.pinKey(made.privateKey, made.record.public_key);
    (inv.pins || []).forEach(function (p) {
      jobs.push(newPinKey.then(function (key) {
        return HP.pinMac(key, { owner_id: uid, owner_version: newVersion, subject_id: p.subject_id,
          fingerprint: p.fingerprint, verified: p.verified });
      }).then(function (mac) { return { kind: 'pin', object_id: p.subject_id, wrapped: mac }; }));
    });
    return Promise.all(jobs);
  }
  function postWraps(wraps, version) {
    var batches = [];
    for (var i = 0; i < wraps.length; i += 100) batches.push(wraps.slice(i, i + 100));
    return batches.reduce(function (p, b) {
      return p.then(function () { return api(data('rotate-wraps-url'), { version: version, wraps: b }); });
    }, Promise.resolve());
  }
  function bindRotation() {
    var form = $('hp-rotate-form');
    if (!form) return;
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (!session.privateKey) { status('Unlock first.', 'error'); return; }
      var p1 = $('hp-rotate-pass').value, p2 = $('hp-rotate-pass2').value;
      var problem = strongEnough(p1, p2);
      if (problem) { status(problem, 'error'); return; }
      var version = state.pending_rotation || state.next_version;
      var made;
      status('Creating your new key pair…');
      HP.createUserKeypair(session.userId, version, p1).then(function (m) {
        made = m;
        $('hp-rotate-pass').value = ''; $('hp-rotate-pass2').value = '';
        var body = Object.assign({}, made.record);
        var rk = state.recovery_key;
        if (session.keypair.recovery_opt_in && rk && rk.fingerprint === session.keypair.recovery_key_fingerprint) {
          return HP.wrapPrivateKeyForRecovery(made.privateKey, session.userId, version, rk).then(function (w) {
            body.recovery_wrapped_private_key = w;
            body.recovery_key_fingerprint = rk.fingerprint;
            return body;
          });
        }
        return body;
      }).then(function (body) {
        return withStepUp(function () { return api(data('rotate-start-url'), body); });
      }).then(function () {
        var attempt = 0;
        function round() {
          attempt += 1;
          status('Re-wrapping everything you hold to the new key (round ' + attempt + ')…');
          return api(data('rotate-url')).then(function (inv) {
            return rewrapInventory(inv, made, version);
          }).then(function (wraps) {
            return wraps.length ? postWraps(wraps, version) : null;
          }).then(function () {
            return withStepUp(function () { return api(data('rotate-finish-url'), { version: version }); });
          }).catch(function (err) {
            if (err.code === 'rotation_incomplete' && attempt < 4) return round();
            throw err;
          });
        }
        return round();
      }).then(function () {
        status('Key rotated: everything you hold is now wrapped to your new key. Create a new recovery kit: the old one opened the old key only.', 'ok');
        setTimeout(function () { window.location.reload(); }, 1500);
      }).catch(function (err) { status(err.message, 'error'); });
    });
  }

  function readJson(id) {
    var el = $(id);
    return el ? JSON.parse(el.textContent) : null;
  }

  pages.entry = function () {
    var entry = readJson('hp-entry-data');
    var item = null, itemKey = null, payload = null, recipients = [];
    loadState().then(function (s) {
      show('hp-unlock', s.enrolled);
      show('hp-not-enrolled', !s.enrolled);
    }).catch(function (err) { status(err.message, 'error'); });

    function loadRecipients() {
      return api(data('recipients-url')).then(function (r) {
        recipients = r.recipients;
        var box = $('hp-recipients');
        if (box) return renderRecipients(recipients, box, { checkHolders: entry.protected });
      });
    }
    if ($('hp-recipients')) bindVerify($('hp-recipients'), function () { return recipients; }, loadRecipients);

    function reveal(field) {
      return withStepUp(function () { return api(data('reveal-url') + '?field=' + field, {}); })
        .then(function (j) { return j[field] || ''; })
        .catch(function (err) {
          if (err.status === 404) return '';
          if (err.code === 'approval_required') throw new Error('This entry needs an approved reveal request before it can be protected.');
          throw err;
        });
    }

    function protect() {
      var meta = protectedMetadata();
      status('Reading the current values through the audited reveal…');
      var values = {};
      return ['password', 'secure_notes', 'license_key', 'totp_seed'].reduce(function (p, f) {
        return p.then(function () {
          if (f === 'totp_seed' && !entry.has_totp) return null;
          if (f === 'license_key' && !entry.has_license_key) return null;
          if (f === 'secure_notes' && !entry.has_secure_notes) return null;
          return reveal(f).then(function (v) { if (v) values[f] = v; });
        });
      }, Promise.resolve()).then(function () {
        meta.forEach(function (m) { if (entry.metadata[m]) values[m] = entry.metadata[m]; });
        var key = HP.newItemKey();
        var chosen = chosenRecipients(recipients, $('hp-recipients'));
        status('Encrypting in this browser…');
        return HP.encryptItem(values, key, entry.organization_id, entry.record_uuid, 1).then(function (enc) {
          return wrapAll(key, entry.record_uuid, 1, chosen).then(function (wraps) {
            return withStepUp(function () {
              return api(data('protect-url'), Object.assign({ wraps: wraps, protected_metadata: meta }, enc));
            }).then(function () { return enc; });
          });
        }).then(function () {
          status('Verifying: fetching the stored ciphertext back and decrypting it here…');
          return withStepUp(function () { return api(data('fetch-url'), {}); });
        }).then(function (got) {
          return HP.unwrapItemKey(got.wrapped_key, session.privateKey, session.keypair.public_key,
            session.keypair.fingerprint, entry.record_uuid, got.item_key_version, session.userId)
            .then(function (k) { return HP.decryptItem(got, k, entry.organization_id, entry.record_uuid); })
            .then(function (back) {
              if (JSON.stringify(back) !== JSON.stringify(values)) throw new Error('Verification failed: nothing was changed.');
              return sha256hex(got.ciphertext);
            });
        }).then(function (digest) {
          return api(data('confirm-url-entry'), { verified: true, ciphertext_sha256: digest });
        }).then(function () {
          return pinNewRecipients(chosenRecipients(recipients, $('hp-recipients')));
        }).then(function () {
          Object.keys(values).forEach(function (k) { values[k] = ''; });
          status('Protected. The server copy of the secret was removed.', 'ok');
          window.location.reload();
        });
      });
    }

    function open() {
      status('Fetching the ciphertext…');
      return withStepUp(function () { return api(data('fetch-url'), {}); }).catch(function (err) {
        // 151.16: an approval-gated high-security entry needs an approved
        // "Open high-security entry" request, decided by someone else.
        if (err.code === 'approval_required') {
          throw new Error('This entry needs an approved request before it can be opened: on the entry page, ' +
            'under Access, request approval for "Open high-security entry". Someone other than you must approve it.');
        }
        if (err.code === 'approval_already_used') {
          throw new Error('Your approval was already used. Request a new one on the entry page to open this entry again.');
        }
        // 117.143: the per-user hourly limit; nothing was opened and no approval was used.
        if (err.code === 'rate_limited' || err.status === 429) {
          throw new Error(err.message || 'Rate limit reached: you can open at most 30 high-security entries per hour. Try again later.');
        }
        throw err;
      }).then(function (got) {
        item = got;
        return HP.unwrapItemKey(got.wrapped_key, session.privateKey, session.keypair.public_key,
          session.keypair.fingerprint, entry.record_uuid, got.item_key_version, session.userId);
      }).then(function (k) {
        itemKey = k;
        return HP.decryptItem(item, k, entry.organization_id, entry.record_uuid);
      }).then(function (p) {
        payload = p;
        status('');
        ['password', 'username', 'url', 'notes', 'secure_notes', 'license_key', 'totp_seed'].forEach(function (f) {
          var input = $('hp-f-' + f);
          if (input) input.value = p[f] || '';
        });
        show('hp-open', true);
        show('hp-rekey-warning', !!item.rekey_required);
        show('hp-rotate-warning', !!item.rotate_at_source);
        if (p.totp_seed) refreshTotp();
        return loadRecipients();
      });
    }
    function refreshTotp() {
      if (!payload || !payload.totp_seed) return;
      totp(payload.totp_seed).then(function (c) { var el = $('hp-totp'); if (el) el.textContent = c; })
        .catch(function (e) { status(e.message, 'error'); });
    }
    setInterval(function () { if (session.privateKey && payload) refreshTotp(); }, 10000);

    function collect() {
      var out = {};
      ['password', 'username', 'url', 'notes', 'secure_notes', 'license_key', 'totp_seed'].forEach(function (f) {
        var input = $('hp-f-' + f);
        var v = input ? input.value : '';
        var isMeta = f === 'username' || f === 'url' || f === 'notes';
        if (v && (!isMeta || protectedMetadata().indexOf(f) >= 0)) out[f] = v;
      });
      return out;
    }
    function save(rekey) {
      var meta = protectedMetadata();
      var values = collect();
      var version = rekey ? item.item_key_version + 1 : item.item_key_version;
      var key = rekey ? HP.newItemKey() : itemKey;
      return HP.encryptItem(values, key, entry.organization_id, entry.record_uuid, version).then(function (enc) {
        var body = Object.assign({ protected_metadata: meta }, enc);
        if (!rekey) return body;
        var holders = recipients.filter(function (r) { return r.holds_key; });
        return wrapAll(key, entry.record_uuid, version, holders).then(function (w) {
          body.rekey = true; body.wraps = w; return body;
        });
      }).then(function (body) { return withStepUp(function () { return api(data('write-url'), body); }); })
        .then(function () { status(rekey ? 'Re-keyed: removed people can no longer decrypt the current value.' : 'Saved.', 'ok'); return open(); });
    }

    bindUnlock(function () {
      if (entry.protected) return open().catch(function (err) { status(err.message, 'error'); });
      return loadRecipients().catch(function (err) { status(err.message, 'error'); });
    });
    var protectBtn = $('hp-protect-btn');
    if (protectBtn) protectBtn.addEventListener('click', function () {
      protect().catch(function (err) { status(err.message, 'error'); });
    });
    app.addEventListener('click', function (ev) {
      var t = ev.target.closest('[data-hp-action]');
      if (!t) return;
      var action = t.getAttribute('data-hp-action');
      if (action === 'toggle') {
        var input = $(t.getAttribute('data-hp-target'));
        input.type = input.type === 'password' ? 'text' : 'password';
      } else if (action === 'copy') {
        copyText($(t.getAttribute('data-hp-target')).value);
      } else if (action === 'copy-totp') {
        copyText($('hp-totp').textContent);
      } else if (action === 'save') {
        save(false).catch(function (err) { status(err.message, 'error'); });
      } else if (action === 'rekey') {
        save(true).catch(function (err) { status(err.message, 'error'); });
      } else if (action === 'share') {
        var ids = {};
        $('hp-recipients').querySelectorAll('input[type=checkbox]').forEach(function (b) { if (b.checked) ids[b.value] = true; });
        var add = recipients.filter(function (r) { return ids[r.user_id] && !r.holds_key; });
        var remove = recipients.filter(function (r) { return !ids[r.user_id] && r.holds_key && r.user_id !== state.user_id; });
        var blocked = blockedRecipients(add);
        if (blocked.length) {
          status('The key of ' + blocked.map(function (r) { return r.name; }).join(', ') + ' changed since you pinned it. ' +
            'Compare the fingerprint with them and accept it first.', 'error');
          return;
        }
        add.reduce(function (p, r) {
          return p.then(function () {
            return HP.wrapItemKey(itemKey, entry.record_uuid, item.item_key_version, r).then(function (w) {
              return withStepUp(function () { return api(data('share-url'), { wrap: w }); });
            });
          });
        }, Promise.resolve()).then(function () {
          return pinNewRecipients(add);
        }).then(function () {
          return remove.reduce(function (p, r) {
            return p.then(function () { return withStepUp(function () { return api(data('unshare-url'), { user_id: r.user_id }); }); });
          }, Promise.resolve());
        }).then(function () {
          status(remove.length ? 'Access removed. Re-key now so removed people cannot decrypt, and change the secret at its source.'
            : 'Access updated.', remove.length ? 'error' : 'ok');
          return open();
        }).catch(function (err) { status(err.message, 'error'); });
      }
    });
  };

  pages.new = function () {
    var recipients = [];
    var org = Number(data('organization-id'));
    loadState().then(function (s) {
      show('hp-unlock', s.enrolled);
      show('hp-not-enrolled', !s.enrolled);
    }).catch(function (err) { status(err.message, 'error'); });
    bindUnlock(function () {
      return loadNewRecipients().catch(function (err) { status(err.message, 'error'); });
    });
    function loadNewRecipients() {
      return api(data('recipients-url')).then(function (r) {
        recipients = r.recipients;
        return renderRecipients(recipients, $('hp-recipients'), {});
      });
    }
    bindVerify($('hp-recipients'), function () { return recipients; }, loadNewRecipients);
    $('hp-new-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (!session.privateKey) { status('Unlock first.', 'error'); return; }
      var meta = protectedMetadata();
      var values = {}, plain = {};
      ['password', 'username', 'url', 'notes', 'secure_notes', 'license_key', 'totp_seed'].forEach(function (f) {
        var v = $('hp-f-' + f).value;
        var isMeta = f === 'username' || f === 'url' || f === 'notes';
        if (isMeta && meta.indexOf(f) < 0) { plain[f] = v; return; }
        if (v) values[f] = v;
      });
      var recordUuid = crypto.randomUUID();
      var key = HP.newItemKey();
      var chosen = chosenRecipients(recipients, $('hp-recipients'));
      HP.encryptItem(values, key, org, recordUuid, 1).then(function (enc) {
        return wrapAll(key, recordUuid, 1, chosen).then(function (w) {
          return withStepUp(function () {
            return api(data('create-url'), Object.assign({
              record_uuid: recordUuid, title: $('hp-f-title').value, password_type: $('hp-f-type').value,
              protected_metadata: meta, wraps: w }, plain, enc));
          });
        });
      }).then(function (res) {
        return pinNewRecipients(chosen).then(function () { return res; });
      }).then(function (res) {
        document.querySelectorAll('[data-hp-secret]').forEach(function (el) { el.value = ''; });
        window.location.assign(res.url);
      }).catch(function (err) { status(err.message, 'error'); });
    });
  };

  // --- 151.16: high-security My Vault items -----------------------------------------------------
  pages.personal = function () {
    var entry = readJson('hp-entry-data');
    var item = null, itemKey = null;
    loadState().then(function (s) {
      show('hp-unlock', s.enrolled);
      show('hp-not-enrolled', !s.enrolled);
    }).catch(function (err) { status(err.message, 'error'); });
    function self() {
      return { user_id: session.userId, public_key: session.keypair.public_key, fingerprint: session.keypair.fingerprint };
    }
    function fetchItem() {
      return withStepUp(function () { return api(data('fetch-url'), {}); }).catch(function (err) {
        if (err.code === 'rate_limited' || err.status === 429) {
          throw new Error(err.message || 'Rate limit reached: try again later.');
        }
        throw err;
      });
    }
    function openItem(got) {
      return HP.unwrapItemKey(got.wrapped_key, session.privateKey, session.keypair.public_key,
        session.keypair.fingerprint, got.record_uuid, got.item_key_version, session.userId)
        .then(function (k) { return HP.decryptItem(got, k, got.scope, got.record_uuid).then(function (p) { return [k, p]; }); });
    }
    function open() {
      status('Fetching the ciphertext…');
      return fetchItem().then(function (got) {
        item = got;
        return openItem(got);
      }).then(function (kp) {
        itemKey = kp[0];
        $('hp-f-content').value = kp[1].content || '';
        status('');
        show('hp-open', true);
      });
    }
    function sealedToSelf(ik, recordUuid, version) {
      return HP.wrapItemKey(ik, recordUuid, version, self()).then(function (w) {
        return { wrapped_key: w.wrapped_key, fingerprint: w.fingerprint };
      });
    }
    bindUnlock(function () {
      show('hp-unlocked', true);
      if (entry.protected) return open().catch(function (err) { status(err.message, 'error'); });
    });
    var createForm = $('hp-personal-new-form');
    if (createForm) createForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (!session.privateKey) { status('Unlock first.', 'error'); return; }
      var recordUuid = crypto.randomUUID();
      var ik = HP.newItemKey();
      var scope = HP.personalScope(session.userId);
      HP.encryptItem({ content: $('hp-f-content').value }, ik, scope, recordUuid, 1).then(function (enc) {
        return sealedToSelf(ik, recordUuid, 1).then(function (w) {
          return withStepUp(function () {
            return api(data('create-url'), Object.assign({ record_uuid: recordUuid, title: $('hp-f-title').value,
              category: $('hp-f-category').value }, enc, w));
          });
        });
      }).then(function (res) {
        $('hp-f-content').value = '';
        window.location.assign(res.url);
      }).catch(function (err) { status(err.message, 'error'); });
    });
    var protectBtn = $('hp-personal-protect');
    if (protectBtn) protectBtn.addEventListener('click', function () {
      if (!session.privateKey) { status('Unlock first.', 'error'); return; }
      var values = { content: entry.content };
      var ik = HP.newItemKey();
      status('Encrypting in this browser…');
      HP.encryptItem(values, ik, entry.scope, entry.record_uuid, 1).then(function (enc) {
        return sealedToSelf(ik, entry.record_uuid, 1).then(function (w) {
          return withStepUp(function () { return api(data('protect-url'), Object.assign({}, enc, w)); });
        });
      }).then(function () {
        status('Verifying: fetching the stored ciphertext back and decrypting it here…');
        return fetchItem();
      }).then(function (got) {
        return openItem(got).then(function (kp) {
          if (JSON.stringify(kp[1]) !== JSON.stringify(values)) throw new Error('Verification failed: nothing was changed.');
          return sha256hex(got.ciphertext);
        });
      }).then(function (digest) {
        return api(data('confirm-url-entry'), { verified: true, ciphertext_sha256: digest });
      }).then(function () {
        values.content = '';
        status('Protected. The server copy of this note was removed.', 'ok');
        window.location.reload();
      }).catch(function (err) { status(err.message, 'error'); });
    });
    app.addEventListener('click', function (ev) {
      var t = ev.target.closest('[data-hp-action]');
      if (!t) return;
      var action = t.getAttribute('data-hp-action');
      if (action !== 'save-personal' && action !== 'rekey-personal') return;
      var rekey = action === 'rekey-personal';
      var version = rekey ? item.item_key_version + 1 : item.item_key_version;
      var key = rekey ? HP.newItemKey() : itemKey;
      HP.encryptItem({ content: $('hp-f-content').value }, key, item.scope, item.record_uuid, version).then(function (enc) {
        var body = Object.assign({ title: $('hp-f-title').value, category: $('hp-f-category').value }, enc);
        if (!rekey) return body;
        return sealedToSelf(key, item.record_uuid, version).then(function (w) {
          return Object.assign(body, w, { rekey: true });
        });
      }).then(function (body) {
        return withStepUp(function () { return api(data('write-url'), body); });
      }).then(function () { status(rekey ? 'Re-keyed and saved.' : 'Saved (encrypted in this browser).', 'ok'); return open(); })
        .catch(function (err) { status(err.message, 'error'); });
    });
  };

  pages.recovery = function () {
    loadState().then(function (s) { show('hp-unlock', s.enrolled); }).catch(function (err) { status(err.message, 'error'); });
    bindUnlock(function () { status('Vault key unlocked: you can release your recovery share or combine shares.', 'ok'); });
    var candidates = readJson('hp-custodian-candidates') || [];
    function ownPublic() {
      return { user_id: session.userId, public_key: session.keypair.public_key, fingerprint: session.keypair.fingerprint };
    }
    function download(name, obj) {
      var blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
      var a = $('hp-download');
      a.href = URL.createObjectURL(blob);
      a.download = name;
      a.textContent = 'Download ' + name + ' again';
      show('hp-download-box', true);
      a.click();
    }
    var createForm = $('hp-reckey-form');
    if (createForm) createForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var p1 = $('hp-recfile-pass').value, p2 = $('hp-recfile-pass2').value;
      var problem = strongEnough(p1, p2);
      if (problem) { status(problem, 'error'); return; }
      if (!$('hp-rec-stored').checked) { status('Confirm where the recovery key will be kept.', 'error'); return; }
      var version = Number(data('next-version'));
      status('Generating the recovery key in this browser…');
      HP.createRecoveryKey(version, p1).then(function (made) {
        $('hp-recfile-pass').value = ''; $('hp-recfile-pass2').value = '';
        download('clientst0r-vault-recovery-key-v' + version + '.json', made.file);
        $('hp-rec-fp').textContent = HP.formatFingerprint(made.fingerprint);
        return withStepUp(function () {
          return api(data('reckey-url'), { version: version, public_key: made.publicKeyB64, fingerprint: made.fingerprint,
            label: $('hp-rec-label').value, stored_offline: true });
        });
      }).then(function () {
        status('Recovery key created. Keep the downloaded file and its passphrase offline, apart from each other. ' +
          'It is not stored on this server and cannot be downloaded again.', 'ok');
      }).catch(function (err) { status(err.message, 'error'); });
    });
    var splitForm = $('hp-split-form');
    if (splitForm) splitForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var ids = {};
      splitForm.querySelectorAll('input[name=hp-custodian]:checked').forEach(function (b) { ids[b.value] = true; });
      var chosen = candidates.filter(function (c) { return ids[c.user_id]; });
      var threshold = Number($('hp-split-threshold').value);
      if (chosen.length < 2 || threshold < 2 || threshold > chosen.length) {
        status('Choose at least two custodians and a number of required shares between 2 and the number of custodians.', 'error');
        return;
      }
      if (!$('hp-split-informed').checked) { status('Confirm that the custodians know they hold a share.', 'error'); return; }
      var version = Number(data('next-version'));
      status('Generating the recovery key and splitting it in this browser…');
      HP.createSplitRecoveryKey(version, chosen, threshold).then(function (made) {
        return withStepUp(function () {
          return api(data('reckey-url'), { mode: 'split', version: version, public_key: made.publicKeyB64,
            fingerprint: made.fingerprint, threshold: made.threshold, share_count: made.share_count, shares: made.shares,
            label: $('hp-split-label').value, custodians_informed: true });
        });
      }).then(function () {
        status('Recovery key created and split: ' + threshold + ' of ' + chosen.length + ' custodians are needed to use it. ' +
          'No complete copy of its private half exists anywhere.', 'ok');
        setTimeout(function () { window.location.reload(); }, 1500);
      }).catch(function (err) { status(err.message, 'error'); });
    });
    var requestForm = $('hp-request-form');
    if (requestForm) requestForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      withStepUp(function () {
        return api(data('request-url'), { target_user_id: Number($('hp-request-user').value), reason: $('hp-request-reason').value });
      }).then(function () { status('Recovery requested. The other custodians can now release their shares.', 'ok'); window.location.reload(); })
        .catch(function (err) { status(err.message, 'error'); });
    });
    function requestUrl(name, id) { return data(name).replace('/0/', '/' + id + '/'); }
    app.addEventListener('click', function (ev) {
      var rel = ev.target.closest('[data-hp-release]');
      if (rel) {
        if (!session.privateKey) { status('Unlock your vault key first (above) to open your share.', 'error'); return; }
        var rid = Number(rel.getAttribute('data-hp-release'));
        var m;
        withStepUp(function () { return api(requestUrl('material-url', rid)); }).then(function (got) {
          m = got;
          var ok = window.confirm('Release your share to ' + (got.requester.name || ('user ' + got.requester.user_id)) +
            ' for the recovery of user ' + got.request.target_user_id + '?\n\nRequester key fingerprint:\n' +
            HP.formatFingerprint(got.requester.fingerprint) + '\n\nCompare it with them before you press OK.');
          if (!ok) throw new Error('Not released.');
          return HP.openShare(got.share, got.recovery_key, session.privateKey, ownPublic());
        }).then(function (bytes) {
          return HP.releaseShare(bytes, rid, m.recovery_key.fingerprint, session.userId, m.requester).then(function (sealed) {
            HP.wipe(bytes);
            return withStepUp(function () {
              return api(requestUrl('release-url', rid), { sealed_for_requester: sealed, requester_fingerprint: m.requester.fingerprint });
            });
          });
        }).then(function () { status('Share released to the requester for this request only.', 'ok'); window.location.reload(); })
          .catch(function (err) { status(err.message, 'error'); });
        return;
      }
      var comb = ev.target.closest('[data-hp-combine]');
      if (comb) {
        if (!session.privateKey) { status('Unlock your vault key first (above).', 'error'); return; }
        var cid = Number(comb.getAttribute('data-hp-combine'));
        if (!window.confirm('Combine the released shares and reset the vault key of this user? You will see a one-time passphrase to hand to them in person.')) return;
        var oneTime = HP.randomPassphrase();
        var collected, target;
        withStepUp(function () { return api(requestUrl('collect-url', cid), {}); }).then(function (got) {
          collected = got;
          target = got.target_user_id;
          var rk = got.recovery_key;
          var opened = got.releases.map(function (r) {
            return HP.openRelease(r.sealed, cid, rk.fingerprint, r.from_user_id, session.privateKey, ownPublic());
          });
          if (got.own_share) opened.push(HP.openShare(got.own_share, rk, session.privateKey, ownPublic()));
          return Promise.all(opened);
        }).then(function (shares) {
          return HP.combineRecoveryKey(shares, collected.recovery_key.fingerprint).then(function (recPriv) {
            shares.forEach(HP.wipe);
            return recPriv;
          });
        }).then(function (recPriv) {
          var url = data('recover-url').replace('/0/', '/' + target + '/');
          return api(url).then(function (w) {
            return HP.recoverPrivateKey(w.recovery_wrapped_private_key, recPriv, w.recovery_key, target, w.version)
              .then(function (userKey) { return HP.wrapPrivateKey(userKey, target, w.version, oneTime); })
              .then(function (wrapped) { return api(url, Object.assign({ version: w.version }, wrapped)); });
          });
        }).then(function () {
          $('hp-onetime').textContent = oneTime;
          show('hp-onetime-box', true);
          status('Key reset with ' + collected.recovery_key.threshold + ' shares. Give the one-time passphrase to the user in person.', 'ok');
        }).catch(function (err) { status(err.message || 'Recovery failed.', 'error'); });
      }
    });
    var retire = $('hp-reckey-retire');
    if (retire) retire.addEventListener('click', function () {
      if (!window.confirm('Retire the recovery key? Users can no longer opt in to it; existing opt-ins stay recoverable with its file.')) return;
      withStepUp(function () { return api(data('retire-url'), {}); })
        .then(function () { window.location.reload(); }).catch(function (err) { status(err.message, 'error'); });
    });
    app.addEventListener('click', function (ev) {
      var t = ev.target.closest('[data-hp-recover]');
      if (!t) return;
      var userId = Number(t.getAttribute('data-hp-recover'));
      var fileInput = $('hp-recfile');
      var filePass = $('hp-recfile-open-pass').value;
      if (!fileInput.files.length || !filePass) { status('Choose the recovery key file and enter its passphrase first.', 'error'); return; }
      if (!window.confirm('Reset the high-security vault key of this user? You will see a one-time passphrase to hand to them in person.')) return;
      var url = data('recover-url').replace('/0/', '/' + userId + '/');
      var oneTime = HP.randomPassphrase();
      fileInput.files[0].text().then(function (text) {
        return HP.openRecoveryFile(JSON.parse(text), filePass);
      }).then(function (recPrivate) {
        return withStepUp(function () { return api(url); }).then(function (w) {
          return HP.recoverPrivateKey(w.recovery_wrapped_private_key, recPrivate, w.recovery_key, userId, w.version)
            .then(function (userKey) { return HP.wrapPrivateKey(userKey, userId, w.version, oneTime); })
            .then(function (wrapped) { return api(url, Object.assign({ version: w.version }, wrapped)); });
        });
      }).then(function () {
        $('hp-recfile-open-pass').value = '';
        $('hp-onetime').textContent = oneTime;
        show('hp-onetime-box', true);
        status('Key reset. Give the one-time passphrase to the user in person; they must choose a new one when they unlock.', 'ok');
      }).catch(function (err) { status(err.message || 'Recovery failed (wrong file or passphrase?).', 'error'); });
    });
  };

  var page = pages[data('page')];
  if (page) page();
}());
