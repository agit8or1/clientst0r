"""The vault's single access decision (151.1, ARCHITECTURE §1.1).

``decide(AccessRequest) -> Decision`` answers whether a user may perform one
vault action on one credential through one channel, and if not, why and what
is missing. It writes nothing; denials are audited by the caller through
``audit_denial``. Any exception inside it is a refusal (``policy_unavailable``,
503): a policy outage never releases a credential.

Every existing check runs here unchanged, so routing a path through
``decide()`` keeps today's answers: the per-customer permission
(``user_has_org_perm``), personal entries for their owner only, portal sharing
(``visible_to_portal_user``), the approval requirement
(``requires_reveal_approval``), ``VaultAccessRule`` with its step-up flag, the
approver rules and the break-glass / approval-request preconditions. New
checks — lockdown, suspension, classification channel limits, MFA, policy
fresh-authentication windows, hardware keys, reason and ticket — read state
that later work packages add (``vault.policy_state``, ``vault.classification``)
and are inert until then.

Order of checks (first failure decides). It follows ARCHITECTURE §1.1 with one
recorded deviation: the approval check runs before access rules, MFA and
step-up, as ``gate_reveal`` always did, so a request that fails several gates
gets the same refusal code as before (clients branch on it):

1. identity  2. lockdown  3. reach (+ action preconditions)
3b. high-security (client-side protected) entries: no server-side secret path  4. channel policy
5. suspension  6. approval  7. access rules  8. MFA  9. step-up
10. hardware key  11. reason / ticket
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import policy_state
from .classification import EffectivePolicy

logger = logging.getLogger('vault')

CHANNELS = ('web', 'portal', 'api', 'mobile', 'extension', 'system', 'export')
BEARER_CHANNELS = frozenset({'api', 'mobile', 'extension'})
# Channels a customer portal user may not use. The web surface already keeps
# them out (core.portal_surface.PortalUserGuardMiddleware); since WP-02b
# (151.5) the API, mobile and extension channels refuse them too: a portal
# user's vault access is the portal's sharing rule, on the portal only.
PORTAL_USER_BLOCKED_CHANNELS = frozenset({'web', 'api', 'mobile', 'extension'})

ACTIONS = (
    'list', 'view_metadata', 'reveal_password', 'reveal_license_key', 'reveal_secure_notes',
    'totp_code', 'totp_seed', 'copy', 'create', 'edit', 'edit_secret', 'move', 'delete', 'export',
    'bulk_sync', 'share', 'unshare', 'request_approval', 'approve', 'break_glass', 'server_use',
    'hp_fetch', 'hp_write',
    'checkout',  # 151.12: hold a credential exclusively for a while (vault.approvals.check_out)
    'reveal_attachment',  # 151.9: download a file attached to the entry (core.media_views, files.views)
)

ACTION_PERMS = {
    'list': 'vault_view',
    'view_metadata': 'vault_view',
    'reveal_password': 'vault_view_password',
    'reveal_license_key': 'vault_view_password',
    'reveal_secure_notes': 'vault_view_password',
    'totp_code': 'vault_view_password',
    'totp_seed': 'vault_view_password',
    'copy': 'vault_view_password',
    'create': 'vault_create',
    'edit': 'vault_edit',
    'edit_secret': 'vault_edit',
    'move': 'vault_edit',            # plus vault_create + vault_edit in the target customer
    'delete': 'vault_delete',
    'export': 'vault_export',
    'bulk_sync': 'vault_extension_offline_cache',
    'share': 'vault_edit',
    'unshare': 'vault_edit',
    'request_approval': 'vault_view_password',
    'approve': 'vault_approve_reveal',  # see _approver_allowed: the rules of vault.views
    'break_glass': 'vault_view_password',
    'server_use': 'vault_view_password',
    'hp_fetch': 'vault_view_password',
    'hp_write': 'vault_edit',
    'checkout': 'vault_view_password',
    'reveal_attachment': 'vault_view_password',
}

# Actions that put plaintext (or a live code) in front of someone.
# 151.9: a file attached to an entry is disclosed like its secret (approval,
# access rules, MFA, step-up, hardware key, reason / ticket, audit per file).
SECRET_ACTIONS = frozenset({
    'reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code', 'totp_seed',
    'server_use', 'hp_fetch', 'reveal_attachment',
})
# Actions an approval-gated entry needs an approval for (today: every reveal and TOTP).
APPROVAL_ACTIONS = SECRET_ACTIONS - {'server_use'}
MFA_ACTIONS = SECRET_ACTIONS | {'edit_secret', 'export', 'bulk_sync', 'share', 'hp_write'}
PORTAL_ACTIONS = frozenset({'list', 'view_metadata', 'reveal_password', 'copy', 'share'})

OUTCOME_ALLOW = 'allow'
OUTCOME_DENY = 'deny'
OUTCOME_STEP_UP = 'step_up'
OUTCOME_APPROVAL = 'approval_required'

# Stable refusal codes. The first four are vault.permissions' (117.93).
CODE_STEP_UP_REQUIRED = 'step_up_required'
CODE_APPROVAL_REQUIRED = 'approval_required'
CODE_POLICY_UNAVAILABLE = 'policy_unavailable'
CODE_REVEAL_DENIED = 'reveal_denied'
CODE_PERMISSION_DENIED = 'permission_denied'
CODE_LOCKDOWN_ACTIVE = 'lockdown_active'
CODE_VAULT_SUSPENDED = 'vault_suspended'
CODE_MFA_REQUIRED = 'mfa_required'
CODE_HARDWARE_KEY_REQUIRED = 'hardware_key_required'
CODE_REASON_REQUIRED = 'reason_required'
CODE_TICKET_REQUIRED = 'ticket_required'
CODE_CHANNEL_NOT_ALLOWED = 'channel_not_allowed'
CODE_SELF_APPROVAL = 'self_approval_blocked'
CODE_APPROVAL_NOT_REQUIRED = 'approval_not_required'
CODE_BREAK_GLASS_NOT_ALLOWED = 'break_glass_not_allowed'
CODE_CHECKED_OUT = 'checked_out'  # 151.12: another user holds the credential
CODE_CLIENT_SIDE_PROTECTED = 'client_side_protected'  # 151.16: high-security entry, browser-only

NEW_DEVICE_PREFIX = 'This device is not recognised for your account. '
POLICY_UNAVAILABLE_MESSAGE = 'Vault access policy is temporarily unavailable'
REVEAL_PERMISSION_MESSAGE = 'Password reveal permission required'
PERMISSION_MESSAGE = 'You do not have permission to do that with this vault entry.'
PORTAL_DENIED_MESSAGE = 'Not authorised.'
APPROVAL_MESSAGE = 'This credential requires approval before reveal.'
LOCKDOWN_MESSAGE = 'The vault is locked down. Vault access is suspended until an administrator recovers it.'
SUSPENDED_MESSAGE = 'Vault access for this account is suspended pending review.'
MFA_MESSAGE = 'This credential needs a sign-in verified with your second factor.'
HARDWARE_KEY_MESSAGE = 'Confirm your identity with an approved security key to see this credential.'
REASON_MESSAGE = 'Give a reason (at least 10 characters) to see this credential.'
TICKET_MESSAGE = 'Name a ticket of this customer to see this credential.'
CHANNEL_MESSAGE = 'This credential cannot be used through this channel.'
SELF_APPROVAL_MESSAGE = 'You cannot approve your own reveal request.'
APPROVER_MESSAGE = 'Only staff, superuser, or a client-org admin can decide reveal requests.'
APPROVAL_NOT_REQUIRED_MESSAGE = 'This password does not require approval'
JUSTIFICATION_MESSAGE = 'Justification is required'
BREAK_GLASS_JUSTIFICATION_MESSAGE = 'Break-glass requires a justification of at least 30 characters.'
BREAK_GLASS_NOT_ALLOWED_MESSAGE = 'Break-glass is not allowed for this credential.'
CHECKED_OUT_MESSAGE = 'This credential is checked out by someone else until they check it in.'
CLIENT_SIDE_PROTECTED_MESSAGE = ('This entry is client-side protected (high-security mode): the server cannot read '
                                 'it. Open it in the web app and unlock it with your vault passphrase.')
HOST_PROOF_CHANNEL_MESSAGE = 'High-security entries can only be opened in the web app.'

# 151.16: actions that make the server read, write or hand out a stored secret
# (or move ciphertext bound to its customer). A high-security entry has no
# server-readable secret, so they are refused for it on every channel, here,
# once — API reveal, mobile, extension, exports, integrations, AI, breach
# scans and every other background job ask decide() (server_use) first.
HOST_PROOF_REFUSED_ACTIONS = frozenset({
    'reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code', 'totp_seed',
    'edit_secret', 'move', 'export', 'bulk_sync', 'server_use',
})
# Ciphertext and wrapped keys are delivered to, and accepted from, the web app only.
HOST_PROOF_ACTIONS = frozenset({'hp_fetch', 'hp_write'})

REASON_MIN_LENGTH = 10
BREAK_GLASS_MIN_LENGTH = 30

_CHANNEL_ALLOWANCE = {
    'api': 'api_allowed', 'extension': 'extension_allowed', 'mobile': 'mobile_allowed',
    'portal': 'portal_allowed',
}


@dataclass(frozen=True)
class AccessRequest:
    user: object                       # request.user (portal user, technician, token owner); None only for system jobs
    request: object                    # HttpRequest / DRF Request; None only for channel='system'
    channel: str                       # one of CHANNELS
    action: str                        # one of ACTIONS
    credential: object = None          # Password | PersonalVault | None
    organization_id: int | None = None  # used only without a credential (create, export)
    purpose: str = 'human'             # human | automated
    reason: str = ''                   # justification typed by the user
    ticket_id: int | None = None
    target_organization_id: int | None = None  # move: the customer the entry moves to
    requester_id: int | None = None    # approve: who asked for the reveal


@dataclass(frozen=True)
class Decision:
    outcome: str                       # allow | deny | step_up | approval_required
    code: str = ''                     # stable refusal code ('' when allowed)
    reason: str = ''                   # human message, never a secret
    requirements: tuple = ()           # unmet factors: fresh_auth, mfa, hardware_key, approval, reason, ticket
    policy: EffectivePolicy | None = None
    counted: bool = False              # counts toward human disclosure thresholds
    status: int = 200                  # HTTP status to answer with
    context: dict = field(default_factory=dict, compare=False)  # access-rule match etc. (no secrets)

    @property
    def allowed(self) -> bool:
        return self.outcome == OUTCOME_ALLOW

    @property
    def requires_approval(self) -> bool:
        return self.code == CODE_APPROVAL_REQUIRED

    @property
    def step_up_required(self) -> bool:
        return self.code == CODE_STEP_UP_REQUIRED


# --- helpers -------------------------------------------------------------------

def channel_for(request) -> str:
    """The channel of a request that arrived without an explicit one."""
    if request is None:
        return 'system'
    if getattr(request, 'extension_token', None) is not None:
        return 'extension'
    if getattr(request, 'auth', None) is not None:
        path = getattr(request, 'path', '') or ''
        return 'mobile' if path.startswith('/api/mobile/') else 'api'
    return 'web'


def is_bearer(req: AccessRequest) -> bool:
    if req.channel in BEARER_CHANNELS:
        return True
    if req.request is None:
        return True
    from .disclosure import has_session_auth
    return not has_session_auth(req.request)


def _is_personal(credential) -> bool:
    from .models import PersonalVault
    return isinstance(credential, PersonalVault) or bool(getattr(credential, 'is_personal', False))


def _is_personal_vault(credential) -> bool:
    """A My Vault item (PersonalVault): no customer, so no customer access rules.
    Personal *Password* rows do carry a customer and its rules apply, as today."""
    from .models import PersonalVault
    return isinstance(credential, PersonalVault)


def _personal_owner_id(credential):
    from .models import PersonalVault
    if isinstance(credential, PersonalVault):
        return credential.user_id
    return getattr(credential, 'personal_owner_id', None)


def _credential_org(req: AccessRequest):
    """Global View rule: a credential is always checked in its own customer."""
    if req.credential is not None:
        return getattr(req.credential, 'organization_id', None)
    return req.organization_id


def _deny(code, reason, status=403, *, policy=None, outcome=OUTCOME_DENY, requirements=(), context=None):
    return Decision(outcome=outcome, code=code, reason=reason, requirements=tuple(requirements),
                    policy=policy, counted=False, status=status, context=dict(context or {}))


def _reach_denial(req, policy):
    if req.channel == 'portal':
        return _deny(CODE_REVEAL_DENIED if req.action in SECRET_ACTIONS else CODE_PERMISSION_DENIED,
                     PORTAL_DENIED_MESSAGE, policy=policy)
    if req.action in SECRET_ACTIONS or req.action in ('request_approval', 'break_glass', 'copy', 'checkout'):
        return _deny(CODE_REVEAL_DENIED, REVEAL_PERMISSION_MESSAGE, policy=policy)
    return _deny(CODE_PERMISSION_DENIED, PERMISSION_MESSAGE, policy=policy)


def _identity_ok(req: AccessRequest) -> bool:
    user = req.user
    if req.channel == 'system' and req.purpose == 'automated' and user is None:
        return req.action == 'server_use'
    if user is None or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return False
    if req.channel in PORTAL_USER_BLOCKED_CHANNELS:
        from core.portal_surface import is_portal_user
        if is_portal_user(user):
            return False
    return True


def _approver_allowed(req: AccessRequest, policy=None):
    """(allowed, code) — the approver rules of vault.views._can_decide_vault_reveal.

    Self-approval is refused for every role (superusers included). 151.12: the
    one exception is the documented single-administrator fallback
    (`policy.single_admin_fallback`, only when single-admin mode is switched
    on); the requester then still needs approver rights here, and
    vault.approvals.decide_request enforces the delay and the justification."""
    from accounts.permission_utils import user_has_org_perm
    user, org_id = req.user, _credential_org(req)
    self_fallback = (user.pk == req.requester_id and policy is not None
                     and bool(getattr(policy, 'single_admin_fallback', False)))
    if user.is_superuser:
        return (user.pk != req.requester_id or self_fallback), CODE_SELF_APPROVAL
    is_staff = bool(getattr(req.request, 'is_staff_user', False)) if req.request is not None else False
    if user.pk == req.requester_id and not self_fallback:
        return False, CODE_SELF_APPROVAL
    if is_staff:
        ok = (user_has_org_perm(user, org_id, 'vault_view_password')
              and user_has_org_perm(user, org_id, 'vault_approve_reveal'))
        return ok, CODE_PERMISSION_DENIED
    from accounts.models import Membership
    ok = Membership.objects.filter(user=user, organization_id=org_id, is_active=True,
                                   is_org_admin=True).exists()
    return ok, CODE_PERMISSION_DENIED


def reach_allowed(req: AccessRequest, *, check_portal_user=True, permission=None) -> bool:
    """Identity plus customer / object permission for `req` — stages 1 and 3
    of decide(), without lockdown, policy or rules. ``can_access_password``
    is this check (without the portal-user channel rule, which it never had,
    and with its explicit `permission`)."""
    if check_portal_user:
        if not _identity_ok(req):
            return False
    else:
        user = req.user
        if user is None or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
            return False
    return _reach(req, permission=permission)


def _reach(req: AccessRequest, permission=None) -> bool:
    from accounts.permission_utils import user_has_org_perm
    user, credential, action = req.user, req.credential, req.action
    if user is None:  # automated system job, identity already restricted it to server_use
        return True
    if credential is not None and _is_personal(credential):
        # Personal entries: their owner only, on every channel, for every action.
        if _personal_owner_id(credential) != user.pk:
            return False
        return req.channel != 'portal'
    if req.channel == 'portal':
        if action not in PORTAL_ACTIONS or credential is None:
            return False
        if action == 'share':
            # 151.4: the portal org-admin sharing page. Only an active
            # customer administrator of the entry's own customer, and only for
            # an entry the MSP put in "managed by the customer's admin" mode.
            return _portal_can_share(req, credential)
        return bool(credential.visible_to_portal_user(user, is_member=_portal_membership(req, credential)[0]))
    if action == 'approve':
        return True  # decided by _approver_allowed (needs the specific refusal code)
    org_id = _credential_org(req)
    if org_id is None and credential is None:
        return False
    if action == 'move':
        target = req.target_organization_id
        if target is None:
            return False
        return (user_has_org_perm(user, org_id, 'vault_edit')
                and user_has_org_perm(user, target, 'vault_create')
                and user_has_org_perm(user, target, 'vault_edit'))
    return user_has_org_perm(user, org_id, permission or ACTION_PERMS[action])


def _portal_membership(req, credential):
    """(is_member, is_org_admin) of the requesting portal user in the
    credential's customer: one query per customer and request (memoized on
    the request), so a decided list page costs no query per row."""
    org_id = getattr(credential, 'organization_id', None)
    request = req.request
    memo = getattr(request, '_vault_portal_memberships', None) if request is not None else None
    if memo is not None and org_id in memo:
        return memo[org_id]
    from accounts.models import Membership
    row = (Membership.objects.filter(user=req.user, organization_id=org_id, is_active=True)
           .values_list('is_org_admin', flat=True).first()) if org_id is not None else None
    result = (row is not None, bool(row))
    if request is not None:
        if memo is None:
            memo = {}
            try:
                request._vault_portal_memberships = memo
            except AttributeError:
                return result
        memo[org_id] = result
    return result


def _portal_can_share(req, credential) -> bool:
    if (getattr(credential, 'is_personal', False) or not getattr(credential, 'client_visible', False)
            or getattr(credential, 'client_access_mode', '') != 'org_admin_managed'):
        return False
    is_member, is_admin = _portal_membership(req, credential)
    return is_member and is_admin


def is_host_proof(credential) -> bool:
    return getattr(credential, 'protection', 'server') == 'host_proof'


def _host_proof_denial(req, policy):
    """151.16: high-security entries are never read by the server, on any path."""
    if req.credential is not None and is_host_proof(req.credential) and req.action in HOST_PROOF_REFUSED_ACTIONS:
        return _deny(CODE_CLIENT_SIDE_PROTECTED, CLIENT_SIDE_PROTECTED_MESSAGE, policy=policy)
    if req.action in HOST_PROOF_ACTIONS and req.channel != 'web':
        return _deny(CODE_CHANNEL_NOT_ALLOWED, HOST_PROOF_CHANNEL_MESSAGE, policy=policy)
    return None


def _channel_policy_denial(req, policy):
    allowance = _CHANNEL_ALLOWANCE.get(req.channel)
    if req.action != 'list' and allowance and not getattr(policy, allowance):
        return _deny(CODE_CHANNEL_NOT_ALLOWED, CHANNEL_MESSAGE, policy=policy)
    if req.action == 'export' and not policy.export_allowed:
        return _deny(CODE_CHANNEL_NOT_ALLOWED, CHANNEL_MESSAGE, policy=policy)
    if req.action == 'bulk_sync' and not (policy.bulk_export_allowed and policy.offline_cache_allowed):
        return _deny(CODE_CHANNEL_NOT_ALLOWED, CHANNEL_MESSAGE, policy=policy)
    if req.action == 'server_use' and not policy.server_use_allowed:
        return _deny(CODE_CHANNEL_NOT_ALLOWED, CHANNEL_MESSAGE, policy=policy)
    if req.action == 'break_glass' and not policy.break_glass_allowed:
        return _deny(CODE_BREAK_GLASS_NOT_ALLOWED, BREAK_GLASS_NOT_ALLOWED_MESSAGE, policy=policy)
    return None


def _precondition_denial(req, policy):
    """The request-approval and break-glass preconditions of vault.views."""
    if req.action not in ('request_approval', 'break_glass'):
        return None
    # 151.12: approval required by the classification policy can be requested
    # too (before, only the legacy per-entry flag).
    if not (getattr(req.credential, 'requires_reveal_approval', False)
            or getattr(policy, 'approval_required', False)):
        return _deny(CODE_APPROVAL_NOT_REQUIRED, APPROVAL_NOT_REQUIRED_MESSAGE, 400, policy=policy)
    reason = (req.reason or '').strip()
    if req.action == 'request_approval' and not reason:
        return _deny(CODE_REASON_REQUIRED, JUSTIFICATION_MESSAGE, 400, policy=policy, requirements=('reason',))
    if req.action == 'break_glass' and len(reason) < BREAK_GLASS_MIN_LENGTH:
        return _deny(CODE_REASON_REQUIRED, BREAK_GLASS_JUSTIFICATION_MESSAGE, 400, policy=policy,
                     requirements=('reason',))
    return None


def _approval_satisfied(req, policy) -> bool:
    """151.12: a checkout, grant or approval bound to this credential, user,
    customer, channel and action, approved by at least `approvers_required`
    distinct people other than the requester (vault.approvals.find_usable)."""
    from . import approvals
    return approvals.find_usable(req.credential, req.user, channel=req.channel, action=req.action,
                                 policy=policy) is not None


def _mfa_satisfied(req) -> bool:
    if is_bearer(req):
        # A bearer token passes only when it was issued from an MFA-verified
        # session and says so (recorded on the token at issue, WP-02b).
        token = getattr(req.request, 'extension_token', None) or getattr(req.request, 'auth', None)
        return bool(getattr(token, 'mfa_verified', False))
    is_verified = getattr(req.user, 'is_verified', None)
    if callable(is_verified) and is_verified():
        return True
    # 151.7: a single sign-on whose provider confirmed MFA counts as the
    # session's second factor, exactly as accounts.middleware treats it.
    try:
        from accounts.sso_mfa import sso_counts_as_2fa
        return bool(sso_counts_as_2fa(req.request))
    except Exception:  # noqa: BLE001 - cannot tell: not verified
        return False


def _window_satisfied(req, seconds) -> bool:
    """A session step-up within `seconds` (0 = an unspent single-use stamp)."""
    from tech_access.protected import fresh_auth_age, fresh_auth_detail
    age = fresh_auth_age(req.request)
    if age is None:
        return False
    if seconds == 0:
        return bool(fresh_auth_detail(req.request).get('single_use_id'))
    return age <= seconds


def _step_up_satisfied(req, policy, rule_step_up) -> bool:
    from . import disclosure
    if req.request is None or not disclosure.step_up_satisfied(req.request):
        return False
    if policy.fresh_auth_seconds is not None and req.action in SECRET_ACTIONS:
        return _window_satisfied(req, policy.fresh_auth_seconds)
    return True


def _hardware_satisfied(req, policy) -> bool:
    from tech_access.protected import FRESH_AUTH_SECONDS, HARDWARE_CLASSES_APPROVED, fresh_auth_detail
    from . import disclosure
    if req.request is None or not disclosure.step_up_satisfied(req.request):
        return False
    detail = fresh_auth_detail(req.request)
    window = policy.fresh_auth_seconds if policy.fresh_auth_seconds is not None else FRESH_AUTH_SECONDS
    if detail.get('hardware_class') not in HARDWARE_CLASSES_APPROVED:
        # 151.11 lost-key recovery: an approved exemption lets the ordinary
        # step-up stand in for the key until it ends.
        return bool(policy_state.hardware_key_exempt(req.user) and _window_satisfied(req, window))
    if not _window_satisfied(req, window):
        return False
    return bool(policy_state.hardware_credential_approved(req.user, detail.get('credential_pk')))


def _ticket_ok(req) -> bool:
    if not req.ticket_id:
        return False
    from accounts.permission_utils import user_has_org_perm
    from psa.models import Ticket
    org_id = _credential_org(req)
    return (Ticket.objects.filter(pk=req.ticket_id, organization_id=org_id).exists()
            and user_has_org_perm(req.user, org_id, 'tickets_view'))


# --- the decision ----------------------------------------------------------------

def decide(req: AccessRequest) -> Decision:
    """The decision for `req`. Never raises; an internal error is a 503 refusal."""
    try:
        return _decide(req)
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.warning('Vault policy evaluation failed (%s, action %s, channel %s); refused',
                       type(exc).__name__, getattr(req, 'action', '?'), getattr(req, 'channel', '?'))
        return _deny(CODE_POLICY_UNAVAILABLE, POLICY_UNAVAILABLE_MESSAGE, 503)


def _decide(req: AccessRequest) -> Decision:
    if req.action not in ACTIONS:
        raise ValueError(f'unknown vault action {req.action!r}')
    if req.channel not in CHANNELS:
        raise ValueError(f'unknown vault channel {req.channel!r}')
    if req.request is None and req.channel != 'system':
        raise ValueError('only system jobs decide without a request')

    from .classification import resolve_policy
    policy = resolve_policy(req.credential, req.organization_id, request=req.request)

    # 1. identity
    if not _identity_ok(req):
        return _reach_denial(req, policy)

    # 2. lockdown
    lockdowns = list(policy_state.lockdowns_for_request(req) or ())
    if lockdowns:
        return _deny(CODE_LOCKDOWN_ACTIVE, LOCKDOWN_MESSAGE, 423, policy=policy,
                     context={'lockdown_ids': [getattr(x, 'pk', None) for x in lockdowns]})

    # 3. reach, then the action's own preconditions
    if not _reach(req):
        return _reach_denial(req, policy)
    if req.action == 'approve':
        ok, code = _approver_allowed(req, policy)
        if not ok:
            message = SELF_APPROVAL_MESSAGE if code == CODE_SELF_APPROVAL else APPROVER_MESSAGE
            return _deny(code, message, policy=policy)
    denial = _precondition_denial(req, policy)
    if denial is not None:
        return denial

    # 3b. high-security entries (151.16): no server-side secret path at all
    denial = _host_proof_denial(req, policy)
    if denial is not None:
        return denial

    # 4. channel policy (classification)
    denial = _channel_policy_denial(req, policy)
    if denial is not None:
        return denial

    # 5. suspension
    suspension = policy_state.suspension_for_request(req)
    if suspension is not None:
        return _deny(CODE_VAULT_SUSPENDED, SUSPENDED_MESSAGE, 429, policy=policy,
                     context={'suspension_id': getattr(suspension, 'pk', None)})

    secret = req.action in SECRET_ACTIONS
    credential_bound = req.credential is not None

    # 5b. checkout (151.12): while someone else holds the credential, nobody else discloses it.
    if credential_bound and (req.action in APPROVAL_ACTIONS or req.action == 'checkout'):
        from . import approvals
        holder = approvals.checked_out_by_other(req.credential, req.user)
        if holder is not None:
            return _deny(CODE_CHECKED_OUT, CHECKED_OUT_MESSAGE, 409, policy=policy,
                         context={'checkout_id': holder.pk})

    # 6. approval (before rules and step-up, as gate_reveal always did)
    if (credential_bound and req.action in APPROVAL_ACTIONS and policy.approval_required
            and not _approval_satisfied(req, policy)):
        return _deny(CODE_APPROVAL_REQUIRED, APPROVAL_MESSAGE, policy=policy, outcome=OUTCOME_APPROVAL,
                     requirements=('approval',))

    # 7. access rules (VaultAccessRule, fail closed through decide())
    rule_step_up = False
    context = {}
    if credential_bound and secret and req.request is not None and not _is_personal_vault(req.credential):
        from . import access_rules
        result = access_rules.evaluate(req.credential, req.user, req.request)
        context = {k: result.get(k) for k in ('matched_rule_id', 'ip', 'country') if k in result}
        context['rule_reason'] = result.get('reason') or ''
        if not result.get('allowed', False):
            return _deny(CODE_REVEAL_DENIED, result.get('reason') or 'Access denied', policy=policy,
                         context=context)
        rule_step_up = bool(result.get('step_up'))

    # 8. MFA
    if credential_bound and policy.mfa_required and req.action in MFA_ACTIONS and req.purpose == 'human':
        if not _mfa_satisfied(req):
            return _deny(CODE_MFA_REQUIRED, MFA_MESSAGE, policy=policy, requirements=('mfa',), context=context)

    # 9. freshness / step-up
    policy_step_up = secret and policy.fresh_auth_seconds is not None and req.purpose == 'human'
    # 151.13: an unrecognised device (detection rule new_device in enforce mode).
    device_step_up = (credential_bound and secret and req.purpose == 'human'
                      and policy_state.new_device_step_up_required(req))
    if device_step_up:
        context['new_device'] = True
    if credential_bound and (rule_step_up or policy_step_up or device_step_up):
        if not _step_up_satisfied(req, policy, rule_step_up or device_step_up):
            from . import disclosure
            message = (disclosure.step_up_denial_message(req.request) if req.request is not None
                       else disclosure.STEP_UP_SESSIONLESS_MESSAGE)
            if device_step_up:
                message = NEW_DEVICE_PREFIX + message
            return _deny(CODE_STEP_UP_REQUIRED, message, policy=policy, outcome=OUTCOME_STEP_UP,
                         requirements=('fresh_auth',), context=context)

    # 10. hardware key
    if credential_bound and secret and req.purpose == 'human' and (
            policy.hardware_key_required or policy_state.hardware_key_required_for(req)):
        if not _hardware_satisfied(req, policy):
            return _deny(CODE_HARDWARE_KEY_REQUIRED, HARDWARE_KEY_MESSAGE, policy=policy,
                         outcome=OUTCOME_STEP_UP, requirements=('hardware_key',), context=context)

    # 11. reason / ticket
    if credential_bound and (secret or req.action == 'break_glass') and req.purpose == 'human':
        if policy.reason_required and len((req.reason or '').strip()) < REASON_MIN_LENGTH:
            return _deny(CODE_REASON_REQUIRED, REASON_MESSAGE, policy=policy, requirements=('reason',),
                         context=context)
        if policy.ticket_required and not _ticket_ok(req):
            return _deny(CODE_TICKET_REQUIRED, TICKET_MESSAGE, policy=policy, requirements=('ticket',),
                         context=context)

    return Decision(outcome=OUTCOME_ALLOW, policy=policy, counted=(secret and req.purpose == 'human'),
                    status=200, context=context)


# --- denial audit ------------------------------------------------------------------

DENIAL_AUDIT_WINDOW = 60  # seconds: one row per actor, entry and code per window


def _denial_fields(req, decision):
    """The 151.8 audit fields for a refusal (audit.vault_fields), without the
    typed reason. Never fails the refusal."""
    try:
        from audit.vault_fields import vault_audit_fields
        return vault_audit_fields(req.request, req.credential, action=req.action, channel=req.channel,
                                  access=req, decision=decision, include_reason=False)
    except Exception:  # noqa: BLE001
        return {'event_class': 'vault'}


def audit_denial(req: AccessRequest, decision: Decision):
    """Record a refused vault action (non-durable, rate-limited per actor).

    Never records the typed reason, the secret or anything decrypted. Returns
    the audit row, or None when it was suppressed or could not be written."""
    if decision.allowed:
        return None
    try:
        # 151.13: counted for detection against whoever made the request
        # (never the credential's owner); before the audit rate limit.
        from .detection import record_denied
        record_denied(req, decision)
    except Exception:  # noqa: BLE001 - counting never turns a refusal into an error
        logger.warning('Could not count a refused vault action')
    try:
        from django.core.cache import cache
        user = req.user
        credential = req.credential
        key = 'vault.denial:{}:{}:{}:{}'.format(getattr(user, 'pk', None), type(credential).__name__,
                                                getattr(credential, 'pk', None), decision.code)
        if not cache.add(key, 1, DENIAL_AUDIT_WINDOW):
            return None
        from audit.guard import audit_or_report
        organization = getattr(credential, 'organization', None) if credential is not None else None
        object_type = 'personal_vault' if _is_personal_vault(credential) else 'password'
        return audit_or_report(
            'vault_access_denied',
            request=req.request,
            organization=organization,
            user=user if getattr(user, 'is_authenticated', False) else None,
            action='vault_access_denied',
            object_type=object_type,
            object_id=getattr(credential, 'pk', None),
            object_repr=(getattr(credential, 'title', '') or '')[:255],
            description=f'Vault {req.action} refused ({decision.code})',
            success=False,
            extra_data={**_denial_fields(req, decision),
                        'channel': req.channel, 'action': req.action, 'code': decision.code,
                        'status': decision.status, 'requirements': list(decision.requirements)},
        )
    except Exception:  # noqa: BLE001 - auditing a refusal never turns it into an error
        logger.warning('Could not record a refused vault action')
        return None
