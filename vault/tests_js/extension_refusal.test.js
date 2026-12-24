// Tests of the browser extension's refusal handling (clientst0r-extension/src/background/refusal.js), roadmap 151.16.
// Run: node --test vault/tests_js/extension_refusal.test.js   (Node >= 20, no packages, no network; CI: .github/workflows/vault-hp-js.yml)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const r = require(path.join(__dirname, '..', '..', 'clientst0r-extension', 'src', 'background', 'refusal.js'));

const SERVER = 'https://psa.example.test';

test('high-security refusal: specific message and a link to the entry on the configured server', () => {
  const out = r.describeRefusal({
    error: 'This entry is client-side protected', code: 'client_side_protected',
    refusal: { version: 1, code: 'client_side_protected', user_action: 'open_in_web', high_security: true,
               message: 'This is a high-security entry. It can only be opened in the Clientst0r web app.',
               web_path: '/vault/hp/entry/42/' },
  }, SERVER + '/');
  assert.equal(out.code, 'client_side_protected');
  assert.equal(out.userAction, 'open_in_web');
  assert.equal(out.highSecurity, true);
  assert.match(out.message, /high-security/);
  assert.equal(out.webUrl, SERVER + '/vault/hp/entry/42/');
  assert.equal(r.linkLabel(out), 'Open in web app');
});

test('approval pending carries the request id and a link to the request list', () => {
  const out = r.describeRefusal({
    code: 'approval_required',
    refusal: { version: 1, code: 'approval_required', user_action: 'approval_pending', high_security: false,
               message: 'Your approval request is waiting.', web_path: '/vault/reveal-requests/',
               approval_request_id: 17 },
  }, SERVER);
  assert.equal(out.userAction, 'approval_pending');
  assert.equal(out.approvalRequestId, 17);
  assert.equal(out.webUrl, SERVER + '/vault/reveal-requests/');
  assert.equal(r.linkLabel(out), 'Check the request in the web app');
});

test('links never leave the configured server', () => {
  for (const bad of ['https://evil.example/x', '//evil.example/x', '/vault/../x?y=1', 'javascript:alert(1)',
    '/vault/x#frag', '\\\\evil', ' /vault/1/', 42, null]) {
    const out = r.describeRefusal({ code: 'step_up_required', refusal: { user_action: 'step_up', web_path: bad } },
      SERVER);
    assert.equal(out.webUrl, SERVER, String(bad));
  }
  assert.equal(r.webUrlFor('', '/vault/1/'), null);
  assert.equal(r.highSecurityUrl(SERVER, '5'), SERVER + '/vault/hp/entry/5/');
  assert.equal(r.highSecurityUrl(SERVER, '5/../../x'), SERVER);
  assert.equal(r.highSecurityUrl(SERVER, -1), SERVER);
});

test('actions handled outside the web app get no link', () => {
  for (const action of ['retry_later', 'wait', 'contact_administrator', 'sign_in_with_mfa']) {
    const out = r.describeRefusal({ code: 'x', refusal: { user_action: action, web_path: '/vault/1/' } }, SERVER);
    assert.equal(out.webUrl, null, action);
    assert.equal(r.linkLabel(out), '');
  }
});

test('older servers (no refusal object) still get a specific message', () => {
  const out = r.describeRefusal({ error: 'x', code: 'step_up_required', web_path: '/vault/passwords/3/' }, SERVER);
  assert.equal(out.userAction, 'step_up');
  assert.equal(out.message, r.LEGACY_MESSAGES.step_up_required);
  assert.equal(out.webUrl, SERVER + '/vault/passwords/3/');
  const hp = r.describeRefusal({ error: 'x', code: 'client_side_protected' }, SERVER);
  assert.equal(hp.highSecurity, true);
  assert.equal(hp.userAction, 'open_in_web');
  const unknown = r.describeRefusal({ error: 'Nope.', code: 'something_new' }, SERVER);
  assert.equal(unknown.userAction, 'contact_administrator');
  assert.equal(unknown.message, 'Nope.');
  assert.equal(r.describeRefusal({ error: 'no code' }, SERVER), null);
  assert.equal(r.describeRefusal(null, SERVER), null);
});

test('an unknown user_action from the server is not trusted', () => {
  const out = r.describeRefusal({ code: 'reveal_denied', refusal: { user_action: 'open_anything', web_path: '/x/' } },
    SERVER);
  assert.equal(out.userAction, 'contact_administrator');
  assert.equal(out.webUrl, null);
});

test('messages are bounded and never taken from non-strings', () => {
  const out = r.describeRefusal({ code: 'reveal_denied', refusal: { message: 'x'.repeat(5000) } }, SERVER);
  assert.equal(out.message.length, 400);
  const obj = r.describeRefusal({ code: 'reveal_denied', error: { toString() { return 'p'; } } }, SERVER);
  assert.equal(obj.message, 'This entry cannot be opened from the extension.');
});
