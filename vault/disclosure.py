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

from django.db import transaction

from .permissions import RevealDenied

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


class DisclosureDenied(RevealDenied):
    """vault.policy.decide() refused the disclosure (151.1): nothing was
    audited, claimed or decrypted. `code`, `status` and `decision` say why."""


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


def disclosure_rate_limited(request, group, rate) -> bool:
    """Count one allowed disclosure for the signed-in user; True when over the limit."""
    from django_ratelimit.core import is_ratelimited
    return bool(is_ratelimited(request, group=group, key='user', rate=rate, increment=True))


def rate_limited_page(message):
    """The 429 answer for a page or download over its hourly limit."""
    from django.http import HttpResponse
    response = no_store(HttpResponse(message, status=429, content_type='text/plain'))
    response['Retry-After'] = '3600'
    return response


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
                      field='password', extra=None, object_type='password', access=None, decision=None):
    """Write the audit row for disclosing `password`'s `field` or raise.

    Runs in its own savepoint so a failed write cannot leave the caller's
    transaction broken, and is logged to ``audit.degraded`` (never with the
    secret) so administrators see the audit subsystem failing.

    The row carries the 151.8 fields (audit.vault_fields: channel, action,
    record_uuid, classification, auth_method, device_id, ticket_id, reason,
    result, correlation_id, policy_generation, approval_id); `extra` is
    added last and keeps the keys callers already record.
    """
    user = request.user
    try:
        with transaction.atomic():
            from audit.vault_fields import find_spent_approval, vault_audit_fields
            data = vault_audit_fields(
                request, password, action=(getattr(access, 'action', None) or action), channel=channel,
                access=access, decision=decision, result='allowed',
                approval_id=find_spent_approval(password, user, decision))
            data.update({'field': field, 'channel': channel})
            if extra:
                data.update(extra)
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
    except Exception as exc:
        degraded_logger.error(
            'Credential disclosure refused: audit record could not be written '
            '(entry %s, channel %s, %s)', password.pk, channel, type(exc).__name__)
        raise DisclosureAuditError(AUDIT_UNAVAILABLE_MESSAGE) from exc


def _disclosure_denied(decision):
    return DisclosureDenied.from_decision(decision)


def _decide_in_transaction(access):
    """decide() inside the disclosure transaction, re-run when the policy
    generation moved while it ran (a lockdown or policy change committed in
    between, ARCHITECTURE §1.2 / §7.3)."""
    from . import policy_state
    from .policy import decide
    request = getattr(access, 'request', None)
    if request is not None:
        # 151.14: decide() reads the generation memoized on the request, which an
        # earlier decision in the same view (detail lookup) read before this
        # transaction began. Re-read it now, inside the transaction (BEGIN
        # IMMEDIATE on SQLite), so a lockdown committed in between is seen; the
        # per-request session-stamp verdict is dropped for the same reason.
        policy_state.policy_generation(request, fresh=True)
        try:
            del request._vault_session_stamp_ok
        except AttributeError:
            pass
    before = policy_state.policy_generation()
    decision = decide(access)
    if policy_state.policy_generation() != before:
        decision = decide(access)
    return decision


def _needs_single_use(access, decision):
    from .policy import SECRET_ACTIONS
    policy = decision.policy
    return bool(policy is not None and access.action in SECRET_ACTIONS and access.purpose == 'human'
                and (policy.single_use_authorization or policy.fresh_auth_seconds == 0))


STEP_UP_CLAIM_KEEP_SECONDS = 86400


def _claim_stamp_row(user, single_use_id) -> bool:
    """Spend `single_use_id` in the database: one unique INSERT, so of N
    concurrent disclosures of one session exactly one succeeds (the session
    copy alone is read by every concurrent request before any of them saves
    it). Runs in a savepoint of the caller's (disclosure) transaction and
    rolls back with it. Audit 2026-12-15, item 5."""
    import hashlib
    from datetime import timedelta
    from django.db import IntegrityError
    from django.utils import timezone
    from .models_security import VaultStepUpClaim
    digest = hashlib.sha256(b'cs0r-stepup|' + single_use_id.encode()).hexdigest()
    try:
        with transaction.atomic():
            VaultStepUpClaim.objects.create(stamp_hash=digest, user_id=getattr(user, 'pk', None) or 0)
    except IntegrityError:
        return False
    # A stamp is valid for minutes; spent ids older than a day can go.
    VaultStepUpClaim.objects.filter(
        user_id=getattr(user, 'pk', None) or 0,
        claimed_at__lt=timezone.now() - timedelta(seconds=STEP_UP_CLAIM_KEEP_SECONDS)).delete()
    return True


def _claim_single_use_stamp(request):
    from tech_access.protected import claim_single_use, fresh_auth_detail
    try:
        single_use_id = fresh_auth_detail(request).get('single_use_id')
        if not single_use_id or not claim_single_use(request, single_use_id):
            return False
    except Exception:  # noqa: BLE001 - no session, no stamp: refuse
        return False
    return _claim_stamp_row(request.user, single_use_id)


_FIELD_ACTIONS = {
    'password': 'reveal_password', 'license_key': 'reveal_license_key',
    'secure_notes': 'reveal_secure_notes', 'totp_code': 'totp_code', 'totp_seed': 'totp_seed',
    'attachment': 'reveal_attachment',
}


def _classified_access(request, password, channel, field):
    """151.7: an AccessRequest for a caller that passed none, when the entry's
    classification policy asks for more than the pre-151.7 checks (a
    classification above Standard, a credential override or a policy row).

    Callers that are not routed through decide() yet (WP-02a/b) still get the
    classification enforced at the point of disclosure; for an unclassified
    entry nothing changes (None is returned and the legacy path runs).
    Fails closed: when the policy cannot be resolved an AccessRequest is
    returned anyway and decide() refuses with policy_unavailable."""
    from .models import Password
    if not isinstance(password, Password):
        return None
    from dataclasses import replace
    from .classification import DEFAULTS, STANDARD, resolve_policy
    from .policy import CHANNELS, AccessRequest
    try:
        policy = resolve_policy(password, request=request)
        if replace(policy, approval_required=False) == DEFAULTS[STANDARD]:
            return None  # baseline: the legacy flag alone is handled by the existing path
    except Exception:  # noqa: BLE001 - decide() resolves again and refuses
        pass
    return AccessRequest(user=request.user, request=request,
                         channel=channel if channel in CHANNELS else 'web',
                         action=_FIELD_ACTIONS.get(field, 'reveal_password'), credential=password)


def disclose(request, password, *, description, channel, field='password',
             action='reveal', consume=True, extra=None, reveal=None, object_type='password',
             access, limit=None):
    """Audit the disclosure and spend the single-use approval, atomically,
    then (with `reveal`) read the secret.

    `access` (151.1) is the vault.policy.AccessRequest for this disclosure.
    It is required (151.9 removed the pre-151.1 shim): decide() runs first
    inside the transaction (re-run if the policy generation changes
    meanwhile); a refusal raises DisclosureDenied (a RevealDenied) before
    anything is audited, claimed or decrypted. Under an "each disclosure"
    policy the step-up's single-use stamp is claimed too.

    Raises DisclosureAuditError (nothing consumed) when the audit row cannot
    be written, and ApprovalAlreadyUsedError (status 403) when the entry
    needs a single-use approval and a concurrent reveal already spent it.

    `reveal` (117.50) is a callable that decrypts / reads the secret; it runs
    only after the audit row is written, in the same transaction, and its
    result is returned. When it fails the audit row and the approval use are
    rolled back (a decrypt failure is not recorded as a reveal) and
    DisclosureReadError is raised. Without `reveal`, call this after the
    secret has been read and before it is returned.

    `limit` (117.143) is an optional callable run inside the transaction once
    the policy allows the disclosure and before the approval is claimed: a
    rate limit that counts only attempts that would disclose. Whatever it
    raises propagates with nothing audited, claimed or read.
    """
    from . import permissions
    from .permissions import ApprovalAlreadyUsed
    if access is None:  # fail closed: no decision, no disclosure (151.9)
        raise ValueError('disclose(): an AccessRequest (access=) is required')
    if access is not None and (access.credential is None or access.credential.pk != password.pk
                               or type(access.credential) is not type(password)):
        raise ValueError('disclose(): access.credential must be the entry being disclosed')
    try:
        with transaction.atomic():
            decision = None
            if access is not None:
                decision = _decide_in_transaction(access)
                if not decision.allowed:
                    raise _disclosure_denied(decision)
            if limit is not None:
                limit()
            # The approval is claimed first with one conditional UPDATE, so a
            # concurrent reveal that lost the race writes no audit row (117.72).
            # 151.12: the claim is bound to this channel and action; a TOTP code
            # spends an approval too (G-02) unless a checkout, grant or
            # time-window approval covers it (those are never spent).
            bound_action = getattr(access, 'action', None) or _FIELD_ACTIONS.get(field, 'reveal_password')
            bound_channel = getattr(access, 'channel', None) or channel
            if consume or bound_action == 'totp_code':
                policy = decision.policy if decision is not None else None
                if (policy is not None and policy.approval_required
                        and not getattr(password, 'requires_reveal_approval', False)):
                    # Approval required by classification policy, not the legacy flag.
                    permissions.consume_approval(password, request.user, force=True, channel=bound_channel,
                                                 action=bound_action, policy=policy)
                else:
                    permissions.consume_approval(password, request.user, channel=bound_channel,
                                                 action=bound_action, policy=policy)
            if decision is not None and _needs_single_use(access, decision):
                if not _claim_single_use_stamp(request):
                    from .policy import CODE_STEP_UP_REQUIRED, OUTCOME_STEP_UP, Decision
                    raise _disclosure_denied(Decision(
                        outcome=OUTCOME_STEP_UP, code=CODE_STEP_UP_REQUIRED,
                        reason=step_up_denial_message(request), requirements=('fresh_auth',),
                        policy=decision.policy, status=403))
            record_disclosure(request, password, action=action, description=description,
                              channel=channel, field=field, extra=extra, object_type=object_type,
                              access=access, decision=decision)
            _count_for_detection(request, password, access, channel, field, action)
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


def _count_for_detection(request, password, access, channel, field, action):
    """151.13: count the disclosure for suspicious-access detection in this
    transaction (rules are evaluated after commit). A disclosure that cannot
    be counted is not made: raises DisclosureAuditError (fail closed)."""
    from .detection import record_disclosure as count_disclosure
    try:
        count_disclosure(request, password, access=access, channel=channel, field=field, action=action)
    except Exception as exc:
        degraded_logger.error('Credential disclosure refused: access counter could not be written '
                              '(entry %s, channel %s, %s)', password.pk, channel, type(exc).__name__)
        raise DisclosureAuditError(AUDIT_UNAVAILABLE_MESSAGE) from exc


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
