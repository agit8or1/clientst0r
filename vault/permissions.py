"""Object-level checks shared by browser, mobile, REST and extension vault handlers."""
from accounts.permission_utils import filter_by_org_perm, user_has_org_perm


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


def can_access_password(user, password, permission='vault_view_password'):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if password.is_personal:
        return password.personal_owner_id is not None and password.personal_owner_id == user.pk
    return user_has_org_perm(user, password.organization_id, permission)


# Stable, machine-readable refusal codes (117.93). Clients (browser
# extension, mobile app, scripts) branch on `code`, never on the message
# text. Documented in docs/browser-extension-api.md ("Refusal codes").
CODE_STEP_UP_REQUIRED = 'step_up_required'
CODE_APPROVAL_REQUIRED = 'approval_required'
CODE_POLICY_UNAVAILABLE = 'policy_unavailable'
CODE_REVEAL_DENIED = 'reveal_denied'


class RevealDenied(Exception):
    """A plaintext reveal was refused. `status` is the HTTP status to answer with."""

    def __init__(self, status, detail, requires_approval=False, step_up_required=False):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.requires_approval = requires_approval
        self.step_up_required = step_up_required

    @property
    def code(self):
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


def denial_body(denial, password=None, message_key='error'):
    """The JSON body every channel returns for a refused reveal.

    Always carries `code`; the legacy boolean flags stay for older clients.
    A step-up refusal also names the entry's page in the web app
    (`web_path`, relative to the server URL) so a bearer client can send the
    user there.
    """
    body = {message_key: denial.detail, 'code': denial.code}
    if denial.requires_approval:
        body['requires_approval'] = True
    if denial.step_up_required:
        body['step_up_required'] = True
        if password is not None:
            body['web_path'] = web_path_for(password)
    return body


def _usable_approval(password, user):
    from .models import VaultRevealRequest
    approval = (VaultRevealRequest.objects
                .filter(password=password, requester=user,
                        status='approved', revealed_at__isnull=True)
                .order_by('-decided_at').first())
    if approval is None or not approval.is_currently_valid:
        return None
    return approval


def gate_reveal(request, password):
    """Raise RevealDenied unless request.user may see this password's secret now.

    Every channel that returns plaintext (or a TOTP code) must pass the same
    gates as the web reveal: the per-entry permission, the approval
    requirement, and VaultAccessRule — which fails closed.
    """
    if not can_access_password(request.user, password):
        raise RevealDenied(403, 'Password reveal permission required')
    _gate_approval_and_rules(request, password)


def gate_portal_reveal(request, password):
    """`gate_reveal` for the customer portal (v3.17.660).

    Portal users don't hold staff vault permissions; whether the entry is
    shared with them is the entry's own client-access setting
    (`visible_to_portal_user`). The approval requirement and VaultAccessRule
    apply to them exactly as to technicians — before v3.17.660 the portal
    skipped both.
    """
    if not password.visible_to_portal_user(request.user):
        raise RevealDenied(403, 'Not authorised.')
    _gate_approval_and_rules(request, password)


def _gate_approval_and_rules(request, password):
    if password.requires_reveal_approval and _usable_approval(password, request.user) is None:
        raise RevealDenied(403, 'This credential requires approval before reveal.',
                           requires_approval=True)
    try:
        from .access_rules import evaluate
        decision = evaluate(password, request.user, request)
    except Exception:
        raise RevealDenied(503, 'Vault access policy is temporarily unavailable')
    if not decision.get('allowed', False):
        raise RevealDenied(403, decision.get('reason') or 'Access denied')
    check_step_up(request, decision)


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


def claim_approval(password, user):
    """Spend one single-use approval for `user` on `password`, atomically.

    The approval is claimed with one conditional UPDATE (still approved,
    not yet revealed, not expired), so two concurrent reveals cannot both
    spend the same approval: the second one updates no row. Returns True
    when an approval was claimed or none is required.
    """
    if not password.requires_reveal_approval:
        return True
    from django.db.models import Q
    from django.utils import timezone
    from .models import VaultRevealRequest
    now = timezone.now()
    usable = (VaultRevealRequest.objects
              .filter(password=password, requester=user, status='approved',
                      revealed_at__isnull=True)
              .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now)))
    for pk in usable.order_by('-decided_at').values_list('pk', flat=True):
        claimed = (VaultRevealRequest.objects
                   .filter(pk=pk, status='approved', revealed_at__isnull=True)
                   .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
                   .update(revealed_at=now))
        if claimed == 1:
            return True
    return False


def consume_approval(password, user):
    """Spend the single-use approval for a reveal that is about to be returned.

    Raises ApprovalAlreadyUsed when the entry needs an approval and none is
    left to claim (a concurrent reveal spent it): the caller must not return
    the secret. Run it in the same transaction as the reveal's audit row.
    """
    if not claim_approval(password, user):
        raise ApprovalAlreadyUsed()
