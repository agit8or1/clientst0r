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

``_write_audit`` is the central durable-audit helper (audit.guard.require_audit,
117.10). Since 117.50 every channel (web, extension, REST, mobile, portal)
passes the read itself as ``reveal=`` so the secret is decrypted only after
the audit row is written: when the audit log is unavailable nothing is
decrypted or shown.
"""
from __future__ import annotations

import logging
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.db import transaction
from .security import protect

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


class VaultAccessDenied(DisclosureAuditError):
    status = 403


class DisclosureReadError(Exception):
    """The secret could not be decrypted or read after the disclosure was
    recorded; the audit row and the approval use were rolled back, nothing
    is disclosed. `cause` is the original exception's class name (never the
    secret)."""
    status = 500

    def __init__(self, cause='', original=None):
        super().__init__('The credential could not be read.')
        self.cause = cause
        self.original = original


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
                      field='password', extra=None, object_type='password'):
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
            protect(request, password.organization_id, channel, password.pk)
            return _write_audit(
                request=request,
                organization=password.organization,
                user=user,
                action=action,
                object_type=object_type,
                object_id=password.pk,
                object_repr=(password.title or '')[:255],
                description=description,
                extra_data=data,
            )
    except PermissionDenied as exc:
        raise VaultAccessDenied(str(exc)) from exc
    except Exception as exc:
        degraded_logger.error(
            'Credential disclosure refused: audit record could not be written '
            '(entry %s, channel %s, %s)', password.pk, channel, type(exc).__name__)
        raise DisclosureAuditError(AUDIT_UNAVAILABLE_MESSAGE) from exc


def disclose(request, password, *, description, channel, field='password',
             action='reveal', consume=True, extra=None, reveal=None, object_type='password'):
    """Audit the disclosure and spend the single-use approval, atomically,
    then (with `reveal`) read the secret.

    Raises DisclosureAuditError (nothing consumed) when the audit row cannot
    be written, and ApprovalAlreadyUsedError (status 403) when the entry
    needs a single-use approval and a concurrent reveal already spent it.

    `reveal` (117.50) is a callable that decrypts / reads the secret; it runs
    only after the audit row is written, in the same transaction, and its
    result is returned. When it fails the audit row and the approval use are
    rolled back (a decrypt failure is not recorded as a reveal) and
    DisclosureReadError is raised. Without `reveal`, call this after the
    secret has been read and before it is returned.
    """
    from .permissions import ApprovalAlreadyUsed, consume_approval
    try:
        with transaction.atomic():
            # The approval is claimed first with one conditional UPDATE, so a
            # concurrent reveal that lost the race writes no audit row (117.72).
            if consume:
                consume_approval(password, request.user)
            record_disclosure(request, password, action=action, description=description,
                              channel=channel, field=field, extra=extra, object_type=object_type)
            if reveal is None:
                return None
            try:
                return reveal()
            except Exception as exc:
                logger.error('Credential %s could not be read after its disclosure was recorded '
                             '(%s); rolled back', password.pk, type(exc).__name__)
                raise DisclosureReadError(type(exc).__name__, exc) from None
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
