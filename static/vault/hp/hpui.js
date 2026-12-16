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

  // --- recipients -------------------------------------------------------------------------------
  function renderRecipients(list, container, opts) {
    container.textContent = '';
    list.forEach(function (r) {
      var row = document.createElement('div');
      row.className = 'form-check';
      var box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'form-check-input';
      box.id = 'hp-r-' + r.user_id;
      box.value = r.user_id;
      box.checked = r.user_id === state.user_id || (opts.checkHolders && r.holds_key);
      box.disabled = r.user_id === state.user_id;
      var label = document.createElement('label');
      label.className = 'form-check-label small';
      label.htmlFor = box.id;
      label.textContent = r.name + ' — key ' + HP.formatFingerprint(r.fingerprint).slice(0, 39) + '…' +
        (r.holds_key ? ' (has access)' : '') + (r.revoked ? ' (removed)' : '');
      row.appendChild(box);
      row.appendChild(label);
      container.appendChild(row);
    });
  }
  function chosenRecipients(list, container) {
    var ids = {};
    container.querySelectorAll('input[type=checkbox]').forEach(function (b) { if (b.checked) ids[b.value] = true; });
    ids[state.user_id] = true;
    return list.filter(function (r) { return ids[r.user_id]; });
  }
  function wrapAll(itemKey, recordUuid, version, recipients) {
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
    }).catch(function (err) { status(err.message, 'error'); });
    bindUnlock(function () { show('hp-manage', true); });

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
        if (box) renderRecipients(recipients, box, { checkHolders: entry.protected });
      });
    }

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
        add.reduce(function (p, r) {
          return p.then(function () {
            return HP.wrapItemKey(itemKey, entry.record_uuid, item.item_key_version, r).then(function (w) {
              return withStepUp(function () { return api(data('share-url'), { wrap: w }); });
            });
          });
        }, Promise.resolve()).then(function () {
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
      return api(data('recipients-url')).then(function (r) {
        recipients = r.recipients;
        renderRecipients(recipients, $('hp-recipients'), {});
      }).catch(function (err) { status(err.message, 'error'); });
    });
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
      HP.encryptItem(values, key, org, recordUuid, 1).then(function (enc) {
        return wrapAll(key, recordUuid, 1, chosenRecipients(recipients, $('hp-recipients'))).then(function (w) {
          return withStepUp(function () {
            return api(data('create-url'), Object.assign({
              record_uuid: recordUuid, title: $('hp-f-title').value, password_type: $('hp-f-type').value,
              protected_metadata: meta, wraps: w }, plain, enc));
          });
        });
      }).then(function (res) {
        document.querySelectorAll('[data-hp-secret]').forEach(function (el) { el.value = ''; });
        window.location.assign(res.url);
      }).catch(function (err) { status(err.message, 'error'); });
    });
  };

  pages.recovery = function () {
    loadState().catch(function (err) { status(err.message, 'error'); });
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
