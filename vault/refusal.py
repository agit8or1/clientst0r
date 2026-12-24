"""What a bearer client can do about a refused vault request (roadmap 151.16).

Every refused reveal, one-time code or sync answers with a stable ``code``
(vault.permissions.denial_body). The browser extension and the mobile app
cannot satisfy some refusals themselves — a high-security (client-side
protected) entry, a step-up, a hardware key, an approval, a reason or ticket
prompt — and used to show a generic error. ``guidance()`` adds one
machine-readable ``refusal`` object to the body that says what the user can do
next, so a client can show a specific message and a link to the web app.

It never changes a decision: ``vault.policy.decide()`` refused the request
before this runs, and nothing here allows, retries or weakens anything. It
discloses nothing the caller cannot already see:

* no secret, no secret metadata (no username, URL, notes, classification
  name or policy values) and no entry title;
* ``web_path`` only for an entry the caller already reached through their
  own visible list (the callers look the entry up in the caller's scope
  first and answer 404 otherwise) — a relative path on the same server;
* ``approval_request_id`` only for a pending request the caller made
  themselves for this entry.

Contract (documented in docs/browser-extension-api.md, "Refusal guidance"):

    "refusal": {
        "version": 1,
        "code": "<the stable code>",
        "user_action": "open_in_web" | "step_up" | "sign_in_with_mfa" |
                       "request_approval" | "approval_pending" | "wait" |
                       "retry_later" | "contact_administrator",
        "high_security": true | false,   # a client-side protected entry
        "message": "<plain text for the user>",
        "web_path": "/vault/..."          # optional, same server, relative
        "approval_request_id": 123,       # optional, the caller's own pending request
        "requirements": ["fresh_auth", ...]  # optional, unmet factors (names only)
    }

Fields are only ever added, never renamed (``version`` changes when a field's
meaning changes).
"""
from __future__ import annotations

CONTRACT_VERSION = 1

OPEN_IN_WEB = 'open_in_web'
STEP_UP = 'step_up'
SIGN_IN_WITH_MFA = 'sign_in_with_mfa'
REQUEST_APPROVAL = 'request_approval'
APPROVAL_PENDING = 'approval_pending'
WAIT = 'wait'
RETRY_LATER = 'retry_later'
CONTACT_ADMINISTRATOR = 'contact_administrator'

USER_ACTIONS = (OPEN_IN_WEB, STEP_UP, SIGN_IN_WITH_MFA, REQUEST_APPROVAL, APPROVAL_PENDING, WAIT, RETRY_LATER,
                CONTACT_ADMINISTRATOR)

# code -> (user action, message). Messages are fixed text: never the entry's
# name, never a policy value.
_ACTIONS = {
    'client_side_protected': (OPEN_IN_WEB, ('This is a high-security entry. It can only be opened in the Clientst0r '
                                           'web app, where it is unlocked with your vault passphrase.')),
    'channel_not_allowed': (OPEN_IN_WEB, ("This entry's security policy does not allow this app. "
                                         'Open it in the Clientst0r web app.')),
    'reason_required': (OPEN_IN_WEB, ('This entry needs an access reason. Open it in the Clientst0r web app '
                                     'and give the reason there.')),
    'ticket_required': (OPEN_IN_WEB, ('This entry needs a ticket reference. Open it in the Clientst0r web app '
                                     'and name the ticket there.')),
    'step_up_required': (STEP_UP, ('This entry needs you to confirm your identity. Open it in the Clientst0r '
                                  'web app and confirm there.')),
    'hardware_key_required': (STEP_UP, ('This entry needs confirmation with an approved security key. Open it in '
                                       'the Clientst0r web app and confirm there.')),
    'mfa_required': (SIGN_IN_WITH_MFA, ('This entry needs a sign-in verified with your second factor. Sign in to '
                                       'this app again with your authenticator, or open the entry in the web app.')),
    'approval_required': (REQUEST_APPROVAL, ('This entry needs an approval before it can be opened. Request it '
                                            'in the Clientst0r web app.')),
    'approval_already_used': (REQUEST_APPROVAL, ('The approval for this entry has already been used. Request a new '
                                                'one in the Clientst0r web app.')),
    'checked_out': (WAIT, 'Someone else has this entry checked out. Try again after they check it in.'),
    'policy_unavailable': (RETRY_LATER, 'The vault could not check access right now. Try again shortly.'),
    'audit_unavailable': (RETRY_LATER, 'This could not be recorded, so nothing was shown. Try again shortly.'),
    'lockdown_active': (CONTACT_ADMINISTRATOR, ('The vault is locked down. Access returns when an administrator '
                                               'recovers it.')),
    'vault_suspended': (CONTACT_ADMINISTRATOR, ('Vault access for your account is suspended pending review. '
                                               'Contact an administrator.')),
    'api_scope_write_required': (CONTACT_ADMINISTRATOR, ("This API key may not reveal passwords: its Password vault "
                                                        "access is read-only. Ask an administrator for 'write'.")),
}
_DEFAULT = (CONTACT_ADMINISTRATOR, ('You do not have access to this entry from this app. Contact an administrator '
                                   'if you need it.'))
# Actions whose next step happens on the entry's page in the web app.
_WEB_ACTIONS = frozenset({OPEN_IN_WEB, STEP_UP, REQUEST_APPROVAL, APPROVAL_PENDING})
# Requirement names a client may see (decide()'s unmet factors, names only).
_REQUIREMENTS = frozenset({'fresh_auth', 'mfa', 'hardware_key', 'approval', 'reason', 'ticket'})


def _is_host_proof(password) -> bool:
    return getattr(password, 'protection', 'server') == 'host_proof'


def _entry_path(password, user_action):
    """The page in the web app where the user can act on `password`."""
    from django.urls import reverse
    if password is None or getattr(password, 'pk', None) is None:
        return None
    if user_action == REQUEST_APPROVAL and not getattr(password, 'is_personal', False):
        return reverse('vault:password_request_reveal', args=[password.pk])
    if user_action == APPROVAL_PENDING:
        return reverse('vault:reveal_request_list')
    if _is_host_proof(password) and not getattr(password, 'is_personal', False):
        return reverse('vault:hp_entry', args=[password.pk])
    from .permissions import web_path_for
    return web_path_for(password)


def _own_pending_request(password, user):
    """The id of `user`'s own pending approval request for `password`, or None."""
    if password is None or user is None or getattr(user, 'pk', None) is None:
        return None
    from .models import Password, VaultRevealRequest
    if not isinstance(password, Password):
        return None
    try:
        return (VaultRevealRequest.objects.filter(password=password, requester_id=user.pk, status='pending')
                .order_by('-requested_at').values_list('pk', flat=True).first())
    except Exception:  # noqa: BLE001 -- guidance is best effort; the refusal itself stands
        return None


def _base_action(code, high_security):
    user_action, message = _ACTIONS.get(code, _DEFAULT)
    if high_security and code != 'client_side_protected' and user_action not in (RETRY_LATER, WAIT,
                                                                                  CONTACT_ADMINISTRATOR):
        # A high-security entry opens only in the web app, whatever else it needs.
        user_action = OPEN_IN_WEB
    return user_action, message


def _note_pending(body, password, user):
    """request_approval becomes approval_pending when the caller already asked."""
    pending = _own_pending_request(password, user)
    if pending is not None:
        body['user_action'] = APPROVAL_PENDING
        body['approval_request_id'] = pending
        body['message'] = ('Your approval request for this entry is waiting for a decision. Open it in the '
                           'Clientst0r web app once it is approved.')


def guidance(code, password=None, user=None, requirements=()):
    """The ``refusal`` object for a refusal with stable `code` (see module docstring)."""
    high_security = _is_host_proof(password)
    user_action, message = _base_action(code, high_security)
    body = {'version': CONTRACT_VERSION, 'code': code, 'user_action': user_action,
            'high_security': high_security, 'message': message}
    if user_action == REQUEST_APPROVAL:
        _note_pending(body, password, user)
    if body['user_action'] in _WEB_ACTIONS:
        path = _entry_path(password, body['user_action'])
        if path:
            body['web_path'] = path
    names = [r for r in (requirements or ()) if r in _REQUIREMENTS]
    if names:
        body['requirements'] = names
    return body
