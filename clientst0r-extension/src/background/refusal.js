/**
 * Clientst0r Browser Extension — vault refusals (roadmap 151.16).
 *
 * The server answers a refused reveal / one-time code with a stable `code`
 * and, since 151.16, a `refusal` object saying what the user can do
 * (docs/browser-extension-api.md, "Refusal guidance"). This turns it into
 * the text and link the popup and the autofill bar show.
 *
 * Links: only a path on the configured server (no scheme, no `//host`, no
 * query or fragment) is accepted, so a response can never send the user to
 * another site. Nothing here stores anything: high-security entries have no
 * secret the extension could receive, and refusals are never cached.
 *
 * Loaded by the service worker with importScripts(); also a CommonJS module
 * for the Node tests (vault/tests_js/extension_refusal.test.js).
 */
(function (root) {
  'use strict';

  const SAFE_PATH = /^\/(?!\/)[A-Za-z0-9/_-]*$/;

  // Fallback text for servers older than 151.16 (no `refusal` object).
  const LEGACY_MESSAGES = {
    step_up_required: 'This entry needs you to confirm your identity. Reveal it in the Clientst0r web app.',
    approval_required: 'This entry needs an approval before it can be revealed. Request it in the Clientst0r web app.',
    api_scope_write_required: "This API key may not reveal passwords: its Password vault access is read-only. Ask an administrator to give the key 'write' vault access.",
    lockdown_active: 'The vault is locked down. Vault access is suspended until an administrator recovers it.',
    vault_suspended: 'Vault access for this account is suspended pending review.',
    client_side_protected: 'This is a high-security entry. It can only be opened in the Clientst0r web app.',
  };
  const USER_ACTIONS = ['open_in_web', 'step_up', 'sign_in_with_mfa', 'request_approval', 'approval_pending',
    'wait', 'retry_later', 'contact_administrator'];
  const WEB_ACTIONS = ['open_in_web', 'step_up', 'request_approval', 'approval_pending'];

  function trimServer(serverUrl) {
    return (typeof serverUrl === 'string' ? serverUrl : '').replace(/\/+$/, '');
  }

  // `${serverUrl}${path}` for a same-server path; the server root otherwise.
  function webUrlFor(serverUrl, webPath) {
    const base = trimServer(serverUrl);
    if (typeof webPath !== 'string' || !SAFE_PATH.test(webPath)) {
      return base || null;
    }
    return base ? `${base}${webPath}` : null;
  }

  // The web-app page of a high-security entry (listed with high_security).
  function highSecurityUrl(serverUrl, id) {
    const n = Number(id);
    if (!Number.isInteger(n) || n <= 0) return webUrlFor(serverUrl, null);
    return webUrlFor(serverUrl, `/vault/hp/entry/${n}/`);
  }

  function textOf(value, max) {
    return typeof value === 'string' ? value.slice(0, max) : '';
  }

  /**
   * {code, userAction, message, webUrl, approvalRequestId, highSecurity}
   * for a refusal body, or null when `data` is not a refusal.
   */
  function describeRefusal(data, serverUrl) {
    if (!data || typeof data !== 'object' || typeof data.code !== 'string') return null;
    const r = (data.refusal && typeof data.refusal === 'object') ? data.refusal : {};
    let userAction = USER_ACTIONS.indexOf(r.user_action) >= 0 ? r.user_action : '';
    if (!userAction && (data.code === 'step_up_required' || data.code === 'client_side_protected')) {
      userAction = data.code === 'step_up_required' ? 'step_up' : 'open_in_web';
    }
    if (!userAction && data.code === 'approval_required') userAction = 'request_approval';
    const message = textOf(r.message, 400) || LEGACY_MESSAGES[data.code]
      || textOf(data.error || data.detail, 400) || 'This entry cannot be opened from the extension.';
    const path = typeof r.web_path === 'string' ? r.web_path : data.web_path;
    const out = {
      code: data.code,
      userAction: userAction || 'contact_administrator',
      message,
      webUrl: WEB_ACTIONS.indexOf(userAction) >= 0 ? webUrlFor(serverUrl, path) : null,
      approvalRequestId: Number.isInteger(r.approval_request_id) ? r.approval_request_id : null,
      highSecurity: r.high_security === true || data.code === 'client_side_protected',
    };
    return out;
  }

  // The link text for a refusal's web link.
  function linkLabel(refusal) {
    if (!refusal || !refusal.webUrl) return '';
    if (refusal.userAction === 'request_approval') return 'Request approval in the web app';
    if (refusal.userAction === 'approval_pending') return 'Check the request in the web app';
    return 'Open in web app';
  }

  const api = { describeRefusal, webUrlFor, highSecurityUrl, linkLabel, LEGACY_MESSAGES };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    root.Clientst0rRefusal = api;
  }
}(typeof self !== 'undefined' ? self : this));
