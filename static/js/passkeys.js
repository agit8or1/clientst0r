/*
 * Passkeys (WebAuthn) — registration, sign-in second factor and step-up.
 * Server side: accounts/passkey_views.py. No inline script (CSP): each
 * page marks its form with data-passkey="register" | "verify" | "step-up"
 * and data-options-url / data-finish-url.
 */
(function () {
  'use strict';

  function b64urlToBuf(value) {
    var s = value.replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) { s += '='; }
    var bin = window.atob(s);
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) { out[i] = bin.charCodeAt(i); }
    return out.buffer;
  }

  function bufToB64url(buf) {
    var bytes = new Uint8Array(buf);
    var bin = '';
    for (var i = 0; i < bytes.length; i++) { bin += String.fromCharCode(bytes[i]); }
    return window.btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function csrf(form) {
    var input = form.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  function post(url, form, body) {
    return window.fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf(form)},
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().catch(function () { return {ok: false, error: 'Unexpected response.'}; });
    });
  }

  function show(form, message, ok) {
    var box = form.querySelector('[data-passkey-status]');
    if (!box) { return; }
    box.textContent = message;
    box.className = 'alert mt-3 ' + (ok ? 'alert-success' : 'alert-danger');
    box.hidden = false;
  }

  function creationOptions(pk) {
    pk.challenge = b64urlToBuf(pk.challenge);
    pk.user.id = b64urlToBuf(pk.user.id);
    (pk.excludeCredentials || []).forEach(function (c) { c.id = b64urlToBuf(c.id); });
    return pk;
  }

  function requestOptions(pk) {
    pk.challenge = b64urlToBuf(pk.challenge);
    (pk.allowCredentials || []).forEach(function (c) { c.id = b64urlToBuf(c.id); });
    return pk;
  }

  function run(form) {
    var mode = form.getAttribute('data-passkey');
    var button = form.querySelector('button[type="submit"]');
    if (!window.PublicKeyCredential || !navigator.credentials) {
      show(form, 'This browser does not support passkeys.', false);
      return;
    }
    if (button) { button.disabled = true; }
    var extra = {};
    var nextInput = form.querySelector('input[name="next"]');
    if (nextInput) { extra.next = nextInput.value; }
    var nameInput = form.querySelector('input[name="name"]');
    if (nameInput) { extra.name = nameInput.value; }
    var pwInput = form.querySelector('input[name="password"]');
    if (pwInput) { extra.password = pwInput.value; }

    post(form.getAttribute('data-options-url'), form, {}).then(function (res) {
      if (!res.ok) { throw new Error(res.error || 'Could not start.'); }
      if (mode === 'register') {
        return navigator.credentials.create({publicKey: creationOptions(res.publicKey)});
      }
      return navigator.credentials.get({publicKey: requestOptions(res.publicKey)});
    }).then(function (cred) {
      if (!cred) { throw new Error('No passkey was chosen.'); }
      var r = cred.response;
      var body = {id: cred.id, rawId: bufToB64url(cred.rawId), type: cred.type, response: {
        clientDataJSON: bufToB64url(r.clientDataJSON)
      }};
      if (mode === 'register') {
        body.response.attestationObject = bufToB64url(r.attestationObject);
        if (typeof r.getTransports === 'function') { body.response.transports = r.getTransports(); }
      } else {
        body.response.authenticatorData = bufToB64url(r.authenticatorData);
        body.response.signature = bufToB64url(r.signature);
        if (r.userHandle) { body.response.userHandle = bufToB64url(r.userHandle); }
      }
      Object.keys(extra).forEach(function (k) { body[k] = extra[k]; });
      return post(form.getAttribute('data-finish-url'), form, body);
    }).then(function (res) {
      if (res.redirect) { window.location.assign(res.redirect); }
      if (!res.ok) { throw new Error(res.error || 'The passkey could not be verified.'); }
      show(form, 'Done.', true);
    }).catch(function (err) {
      var msg = (err && err.name === 'NotAllowedError')
        ? 'The passkey request was cancelled or timed out.' : (err && err.message) || 'Failed.';
      show(form, msg, false);
    }).then(function () {
      if (button) { button.disabled = false; }
      if (pwInput) { pwInput.value = ''; }
    });
  }

  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form || !form.hasAttribute || !form.hasAttribute('data-passkey')) { return; }
    event.preventDefault();
    run(form);
  });
})();
