"""
Credential disclosure: what every channel that hands out a vault secret
(password, license key, secure notes, TOTP code or seed) does around it.

* ``record_disclosure`` writes the audit row *durably* before the secret
  leaves, and raises ``DisclosureAuditError`` when it cannot: the caller then
  returns no secret (fail closed). Approval consumption happens in the same
  transaction (``disclose``), so a reveal whose audit write failed does not
  also burn the requester's single-use approval.
* ``no_store`` marks a response that carries a secret as not cacheable by the
  browser or any shared cache (``Cache-Control: no-store``, ``Pragma``,
  ``Expires``). ``no_store_view`` does the same for every response of a view.
* ``step_up_satisfied`` / ``confirm_identity``: a VaultAccessRule can require
  a fresh re-authentication (password plus authenticator code, or password
  plus passkey) before a secret is shown. Channels without a browser session
  (API keys, browser extension, mobile tokens) can never satisfy it, so such
  entries are refused there.

The central "durable audit" helper of the audit workstream (117.10) may
replace ``_write_audit`` when the branches are merged; the contract stays
the same: raise rather than return without a row.
"""
from __future__ import annotations

import logging
from functools import wraps

from django.db import transaction

logger = logging.getLogger('vault')
degraded_logger = logging.getLogger('audit.degraded')

NO_STORE = 'no-store, no-cache, must-revalidate, max-age=0, private'

AUDIT_UNAVAILABLE_MESSAGE = ('This reveal could not be recorded, so it was not shown. '
                             'Try again shortly.')
STEP_UP_MESSAGE = ('Confirm your password (and authenticator code) to see this credential. '
                   'An access rule for this entry requires it.')
STEP_UP_SESSIONLESS_MESSAGE = ('An access rule for this entry requires confirming your identity '
                               'in the web app; it cannot be revealed here.')


class DisclosureAuditError(Exception):
    """The audit record for a disclosure could not be written."""
    status = 503


class ApprovalAlreadyUsedError(DisclosureAuditError):
    """The single-use approval was spent by a concurrent reveal (117.72);
    nothing is disclosed and no reveal is recorded."""
    status = 403
    requires_approval = True


def no_store(response):
    """Mark `response` (Django or DRF) as never cacheable. Returns it."""
    response['Cache-Control'] = NO_STORE
    response['Pragma'] = 'no-cache'
    response['Expires'] = '0'
    return response


def no_store_view(view_func):
    """Decorator: every response of the view is ``no_store``."""
    @wraps(view_func)
    def _wrapped(*args, **kwargs):
        return no_store(view_func(*args, **kwargs))
    return _wrapped


def _client_ip(request):
    try:
        from core.client_ip import get_client_ip
        return get_client_ip(request)
    except Exception:
        return request.META.get('REMOTE_ADDR')


def _write_audit(**fields):
    """The central durable audit write (audit.guard.require_audit, 117.10):
    commits with the caller's transaction, adds the correlation ID and API key
    details, redacts secrets, reports audit degradation; raises when it fails."""
    from audit.guard import require_audit
    return require_audit('credential_disclosure', **fields)


def record_disclosure(request, password, *, action='reveal', description, channel,
                      field='password', extra=None):
    """Write the audit row for disclosing `password`'s `field` or raise.

    Runs in its own savepoint so a failed write cannot leave the caller's
    transaction broken, and is logged to ``audit.degraded`` (never with the
    secret) so administrators see the audit subsystem failing.
    """
    user = request.user
    data = {'field': field, 'channel': channel}
    if extra:
        data.update(extra)
    try:
        with transaction.atomic():
            return _write_audit(
                request=request,
                organization=password.organization,
                user=user,
                action=action,
                object_type='password',
                object_id=password.pk,
                object_repr=(password.title or '')[:255],
                description=description,
                extra_data=data,
            )
    except Exception as exc:
        degraded_logger.error(
            'Credential disclosure refused: audit record could not be written '
            '(entry %s, channel %s, %s)', password.pk, channel, type(exc).__name__)
        raise DisclosureAuditError(AUDIT_UNAVAILABLE_MESSAGE) from exc


def disclose(request, password, *, description, channel, field='password',
             action='reveal', consume=True, extra=None):
    """Audit the disclosure and spend the single-use approval, atomically.

    Raises DisclosureAuditError (nothing consumed) when the audit row cannot
    be written, and ApprovalAlreadyUsedError (status 403) when the entry
    needs a single-use approval and a concurrent reveal already spent it.
    Call it after the secret has been decrypted (so a decrypt failure is
    not recorded as a reveal) and before it is returned.
    """
    from .permissions import ApprovalAlreadyUsed, consume_approval
    try:
        with transaction.atomic():
            # The approval is claimed first with one conditional UPDATE, so a
            # concurrent reveal that lost the race writes no audit row (117.72).
            if consume:
                consume_approval(password, request.user)
            record_disclosure(request, password, action=action, description=description,
                              channel=channel, field=field, extra=extra)
    except ApprovalAlreadyUsed as exc:
        raise ApprovalAlreadyUsedError(exc.detail) from exc


# --- step-up (fresh re-authentication) ---------------------------------------

def _session(request):
    try:
        return request.session
    except Exception:
        return None


def has_session_auth(request) -> bool:
    """True for a browser session sign-in (not an API key / bearer token)."""
    session = _session(request)
    return bool(session is not None and getattr(session, 'session_key', None)
                and getattr(request, 'extension_token', None) is None  # browser extension bearer
                and getattr(request, 'auth', None) is None)  # DRF API key / mobile token


def step_up_satisfied(request) -> bool:
    """The session confirmed the user's identity within the last few minutes."""
    if not has_session_auth(request):
        return False
    from tech_access.protected import has_fresh_auth
    try:
        return has_fresh_auth(request)
    except Exception:
        return False


def step_up_denial_message(request) -> str:
    return STEP_UP_MESSAGE if has_session_auth(request) else STEP_UP_SESSIONLESS_MESSAGE
