"""Object-level checks shared by browser, mobile, REST and extension vault handlers."""
from accounts.permission_utils import filter_by_org_perm


def personal_scope(user, qs=None):
    """`qs` without other users' personal (My Vault) entries (51.147).

    A personal entry is visible only to its owner, on every channel and for
    every role — superusers and MSP staff included. Entries flagged personal
    with no owner are visible to nobody.
    """
    from django.db.models import Q
    if qs is None:
        from .models import Password
        qs = Password.objects.all()
    owner_id = getattr(user, 'pk', None) if user is not None and user.is_authenticated else None
    if owner_id is None:
        return qs.filter(is_personal=False)
    return qs.filter(Q(is_personal=False) | Q(is_personal=True, personal_owner_id=owner_id))


def is_visible_personal(user, password):
    """False when `password` is someone else's personal entry."""
    if not getattr(password, 'is_personal', False):
        return True
    return (user is not None and user.is_authenticated
            and password.personal_owner_id is not None and password.personal_owner_id == user.pk)


def visible_passwords(user, qs=None):
    """Entries whose existence (title, username, counts) `user` may see.

    `vault_view` in the entry's customer decides — the same rule as the
    /vault/ section gate, search, REST, GraphQL, mobile and the extension.
    Seeing an entry is separate from revealing it (`vault_view_password`).
    Other users' personal entries are never included (51.147).
    """
    if qs is None:
        from .models import Password
        qs = Password.objects.all()
    return personal_scope(user, filter_by_org_perm(qs, user, 'vault_view'))


# The vault action each customer permission answers for (vault.policy.ACTION_PERMS).
PERMISSION_ACTIONS = {
    'vault_view': 'view_metadata',
    'vault_view_password': 'reveal_password',
    'vault_create': 'create',
    'vault_edit': 'edit',
    'vault_delete': 'delete',
    'vault_export': 'export',
    'vault_extension_use': 'reveal_password',
    'vault_extension_offline_cache': 'bulk_sync',
}


def can_access_password(user, password, permission='vault_view_password'):
    """May `user` reach `password` with `permission`? Identity (signed in,
    active), personal entries for their owner only, otherwise the permission
    in the entry's own customer. The reach stage of vault.policy.decide()."""
    from .policy import AccessRequest, reach_allowed
    action = PERMISSION_ACTIONS.get(permission, 'view_metadata')
    return reach_allowed(AccessRequest(user=user, request=None, channel='web', action=action,
                                       credential=password),
                         check_portal_user=False, permission=permission)


# Stable, machine-readable refusal codes (117.93). Clients (browser
# extension, mobile app, scripts) branch on `code`, never on the message
# text. Documented in docs/browser-extension-api.md ("Refusal codes").
CODE_STEP_UP_REQUIRED = 'step_up_required'
CODE_APPROVAL_REQUIRED = 'approval_required'
CODE_POLICY_UNAVAILABLE = 'policy_unavailable'
CODE_REVEAL_DENIED = 'reveal_denied'
# 151.1 (vault.policy): lockdown, suspension and classification refusals.
CODE_LOCKDOWN_ACTIVE = 'lockdown_active'
CODE_VAULT_SUSPENDED = 'vault_suspended'
CODE_MFA_REQUIRED = 'mfa_required'
CODE_HARDWARE_KEY_REQUIRED = 'hardware_key_required'
CODE_REASON_REQUIRED = 'reason_required'
CODE_TICKET_REQUIRED = 'ticket_required'
CODE_CHANNEL_NOT_ALLOWED = 'channel_not_allowed'
# 151.5 (WP-02b): an API key whose vault access is read-only asked for a secret.
CODE_API_SCOPE_WRITE_REQUIRED = 'api_scope_write_required'


class RevealDenied(Exception):
    """A plaintext reveal was refused. `status` is the HTTP status to answer with."""

    def __init__(self, status, detail, requires_approval=False, step_up_required=False, code=None,
                 decision=None):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.requires_approval = requires_approval
        self.step_up_required = step_up_required
        self._code = code
        self.decision = decision

    @classmethod
    def from_decision(cls, decision):
        """The refusal for a vault.policy Decision that is not `allow`."""
        return cls(decision.status, decision.reason, requires_approval=decision.requires_approval,
                   step_up_required=decision.step_up_required, code=decision.code or None,
                   decision=decision)

    @property
    def code(self):
        if self._code:
            return self._code
        if self.step_up_required:
            return CODE_STEP_UP_REQUIRED
        if self.requires_approval:
            return CODE_APPROVAL_REQUIRED
        if self.status == 503:
            return CODE_POLICY_UNAVAILABLE
        return CODE_REVEAL_DENIED


def web_path_for(password):
    """Path of the entry's page in the web app (where a step-up can be met)."""
    from django.urls import reverse
    if password is None:
        return None
    name = 'vault:personal_vault_detail' if password.is_personal else 'vault:password_detail'
    return reverse(name, args=[password.pk])


def denial_body(denial, password=None, message_key='error', user=None):
    """The JSON body every channel returns for a refused reveal.

    Always carries `code`; the legacy boolean flags stay for older clients.
    A step-up refusal also names the entry's page in the web app
    (`web_path`, relative to the server URL) so a bearer client can send the
    user there. Since 151.16 it also carries `refusal` (vault.refusal): what
    the user can do next, for the extension and the mobile app. `user` (the
    caller) only lets it name the caller's own pending approval request.
    """
    from .refusal import guidance
    decision = getattr(denial, 'decision', None)
    body = {message_key: denial.detail, 'code': denial.code,
            'refusal': guidance(denial.code, password, user,
                                getattr(decision, 'requirements', ()) if decision is not None else ())}
    if denial.requires_approval:
        body['requires_approval'] = True
    if denial.step_up_required:
        body['step_up_required'] = True
        if password is not None:
            body['web_path'] = web_path_for(password)
    if denial.code in (CODE_REASON_REQUIRED, CODE_TICKET_REQUIRED):
        # 151.7: the web vault asks for the access reason / ticket and retries.
        body['reason_required' if denial.code == CODE_REASON_REQUIRED else 'ticket_required'] = True
    if denial.code == CODE_HARDWARE_KEY_REQUIRED:
        # 151.11: confirm with an approved security key on the passkey step-up page.
        from django.urls import reverse
        body['hardware_key_required'] = True
        body['step_up_url'] = reverse('accounts:passkey_step_up') + '?hardware=1'
        if password is not None:
            body['web_path'] = web_path_for(password)
    return body


def _usable_approval(password, user, *, channel='web', action='reveal_password', policy=None):
    """The approval (or grant / checkout) that would satisfy `password`'s
    approval requirement for `user` on `channel` / `action` (151.12 binding),
    without spending it; None when there is none."""
    from . import approvals
    if policy is None:
        policy = approvals.policy_for(password)
    return approvals.find_usable(password, user, channel=channel, action=action, policy=policy)


def gate_reveal(request, password, *, channel=None, action='reveal_password', reason='', ticket_id=None):
    """Raise RevealDenied unless request.user may see this password's secret now.

    Every channel that returns plaintext (or a TOTP code) must pass the same
    gates as the web reveal: the per-entry permission, the approval
    requirement, and VaultAccessRule — which fails closed. Since 151.1 this is
    vault.policy.decide(); the channel defaults to the request's own.
    Returns the Decision when allowed.
    """
    from .policy import AccessRequest, channel_for, decide
    decision = decide(AccessRequest(user=request.user, request=request,
                                    channel=channel or channel_for(request), action=action,
                                    credential=password, reason=reason, ticket_id=ticket_id))
    if not decision.allowed:
        raise RevealDenied.from_decision(decision)
    return decision


def gate_portal_reveal(request, password):
    """`gate_reveal` for the customer portal (v3.17.660).

    Portal users don't hold staff vault permissions; whether the entry is
    shared with them is the entry's own client-access setting
    (`visible_to_portal_user`). The approval requirement and VaultAccessRule
    apply to them exactly as to technicians — before v3.17.660 the portal
    skipped both.
    """
    return gate_reveal(request, password, channel='portal')


def check_step_up(request, decision):
    """Raise RevealDenied when an access rule asks for a fresh re-authentication
    the request does not have (117.20). Bearer channels never have one."""
    if not decision.get('step_up'):
        return
    from .disclosure import step_up_denial_message, step_up_satisfied
    if not step_up_satisfied(request):
        raise RevealDenied(403, step_up_denial_message(request), step_up_required=True)


class ApprovalAlreadyUsed(RevealDenied):
    """The single-use approval this reveal relied on was spent by another
    request in the meantime (117.72)."""

    def __init__(self):
        super().__init__(403, 'This credential requires approval before reveal.',
                         requires_approval=True)


def claim_approval(password, user, force=False, *, channel='web', action='reveal_password', policy=None):
    """Spend one single-use approval for `user` on `password`, atomically.

    The approval is claimed with one conditional UPDATE (still approved,
    not yet revealed, not expired), so two concurrent reveals cannot both
    spend the same approval: the second one updates no row. Returns True
    when an approval was claimed or none is required. `force` claims one even
    without the legacy flag (approval required by classification policy).

    151.12: the UPDATE carries the binding — credential, requester, the
    credential's current customer, `channel` (or `any`) and `action` (or
    `any`) and enough approvers for `policy` — so an approval is never spent
    on another credential, customer, user, channel or action. An active
    checkout, access grant or time-window approval satisfies the requirement
    without being spent (vault.approvals.claim).
    """
    if not password.requires_reveal_approval and not force:
        return True
    from . import approvals
    if policy is None:
        policy = approvals.policy_for(password)
    return approvals.claim(password, user, channel=channel, action=action, policy=policy) is not None


def consume_approval(password, user, force=False, *, channel='web', action='reveal_password', policy=None):
    """Spend the single-use approval for a reveal that is about to be returned.

    Raises ApprovalAlreadyUsed when the entry needs an approval and none is
    left to claim (a concurrent reveal spent it): the caller must not return
    the secret. Run it in the same transaction as the reveal's audit row.
    """
    if not claim_approval(password, user, force=force, channel=channel, action=action, policy=policy):
        raise ApprovalAlreadyUsed()
