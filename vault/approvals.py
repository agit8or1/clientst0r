"""Vault approvals, two-person approval, access grants, checkouts and offboarding
(roadmap 151.12, ARCHITECTURE §9, REQUIREMENTS phase 9).

Binding. A reveal approval (``VaultRevealRequest``) is usable only by its
requester, for its credential, while the credential is still in the customer
it was requested in, on the channel and for the action it names (``any`` only
when the requester asked for it on a policy without single-use
authorisation). Spending a single-use approval is one conditional UPDATE that
carries the whole binding, so concurrent reveals on any number of workers can
spend it once (``claim``).

Two-person approval. A request needs ``approvals_required`` approve decisions
(``VaultApprovalDecision``, unique per approver) from distinct users other
than the requester. Decisions run in one transaction that first writes to the
request row (``UPDATE ... WHERE status='pending'``): on SQLite that takes the
database write lock before anything is read, on other engines it locks the
row, so two approvers deciding at the same moment are counted one after the
other and the request is approved exactly once. One deny ends the request.

No self-approval, for every role. The only exception is the documented
single-administrator fallback (``VaultSecuritySettings.single_admin_mode``,
explicitly switched on, warned about and shown as a score deduction): there a
policy that asks for two approvers asks for one, and the requester may approve
their own request after ``self_approval_delay_seconds`` (15 minutes) with a
justification of at least 10 characters; every administrator is notified.

Grants and checkouts satisfy the approval requirement only for policies
without single-use authorisation and without two-person approval; they never
widen who may reach a credential (the customer permission still decides).

Nothing here stores, logs, notifies or audits a secret value: notifications
and audit rows carry titles, user names, channels, actions and the typed
justification only. Plaintext that was already disclosed cannot be recalled;
revocation stops future retrieval and queues rotation of the credential.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

logger = logging.getLogger('vault')

REQUEST_CHANNELS = ('web', 'mobile', 'extension', 'api', 'portal')
GRANT_CHANNELS = ('web', 'mobile', 'extension', 'api')
CHANNEL_LABELS = {'web': 'Web', 'mobile': 'Mobile app', 'extension': 'Browser extension', 'api': 'REST API',
                  'portal': 'Customer portal', 'any': 'Any channel'}
REQUEST_ACTIONS = ('reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code', 'totp_seed',
                   'edit_secret', 'hp_fetch', 'reveal_attachment')
ACTION_LABELS = {'reveal_password': 'Reveal password', 'reveal_license_key': 'Reveal license key',
                 'reveal_secure_notes': 'Reveal secure notes', 'totp_code': 'One-time code',
                 'totp_seed': 'One-time code QR', 'edit_secret': 'Change secret',
                 'hp_fetch': 'Open high-security entry', 'reveal_attachment': 'Download attached file',
                 'any': 'Any reveal'}
ANY = 'any'
# 151.16 / 151.19: a high-security (client-side encrypted) entry is only ever
# opened by the browser fetching its ciphertext (`hp_fetch`, web channel);
# every server-side reveal of it is refused by decide(), so an approval for
# one could never be used. Requests for such an entry are bound to `hp_fetch`
# on the web channel, and `hp_fetch` is refused for every other entry.
HOST_PROOF_REQUEST_ACTIONS = ('hp_fetch',)
HOST_PROOF_REQUEST_CHANNELS = ('web',)

PENDING_TTL = timedelta(hours=24)
DEFAULT_APPROVAL_SECONDS = 3600
APPROVAL_MINUTE_CHOICES = (15, 60, 240, 480)
MAX_GRANT = timedelta(days=7)
MAX_CHECKOUT = timedelta(hours=24)
REASON_MIN_LENGTH = 10

DISCLOSURE_AUDIT_ACTIONS = ('reveal', 'vault_break_glass')


class ApprovalError(Exception):
    """A refused approval operation. `message` is shown to the user (never a secret)."""

    def __init__(self, message, status=400, code='approval_refused'):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Satisfier:
    """What satisfied an approval requirement: an approval, a grant or a checkout."""
    kind: str          # approval | window | grant | checkout
    pk: int
    consumed: bool = False


# --- policy helpers -----------------------------------------------------------------

def policy_for(password, request=None):
    from .classification import resolve_policy
    return resolve_policy(password, request=request)


def approval_needed(password, policy) -> bool:
    return bool(getattr(password, 'requires_reveal_approval', False)
                or (policy is not None and policy.approval_required))


def required_approvers(policy) -> int:
    return max(1, int(getattr(policy, 'approvers_required', 0) or 0)) if policy is not None else 1


def single_use_only(policy) -> bool:
    """Policies where only a single-use approval with enough approvers counts."""
    return bool(policy is not None and (policy.single_use_authorization or policy.approvers_required >= 2))


def approval_ttl_seconds(policy) -> int:
    ttl = getattr(policy, 'approval_ttl_seconds', None) if policy is not None else None
    return int(ttl) if ttl else DEFAULT_APPROVAL_SECONDS


def minute_choices(policy):
    cap = approval_ttl_seconds(policy) // 60 if getattr(policy, 'approval_ttl_seconds', None) else max(
        APPROVAL_MINUTE_CHOICES)
    choices = [m for m in APPROVAL_MINUTE_CHOICES if m <= cap]
    return choices or [max(1, cap)]


def _strength_q(policy):
    """Approvals strong enough for `policy` (enough approvers, or break-glass
    where the policy allows break-glass)."""
    q = Q(approvals_required__gte=required_approvers(policy))
    if policy is not None and policy.break_glass_allowed:
        q |= Q(is_break_glass=True)
    return q


def _binding_q(password, user, channel, action):
    return (Q(password_id=password.pk, requester_id=user.pk, organization_id=password.organization_id)
            & Q(channel__in=[channel, ANY]) & Q(action__in=[action, ANY]))


# --- finding and spending -----------------------------------------------------------

def find_usable(password, user, *, channel, action, policy, now=None, using=None):
    """The checkout, grant or approval that satisfies `password`'s approval
    requirement for `user` on `channel` / `action` right now, without spending
    anything; None when there is none. Never raises for a missing user."""
    from .models import Password, VaultAccessGrant, VaultCheckout, VaultRevealRequest
    if not isinstance(password, Password) or user is None or getattr(user, 'pk', None) is None:
        return None
    now = now or timezone.now()
    db = using or 'default'
    if not single_use_only(policy):
        checkout = (VaultCheckout.objects.using(db)
                    .filter(password=password, user=user, organization_id=password.organization_id,
                            checked_in_at__isnull=True, due_at__gt=now)
                    .select_related('approval').first())
        if checkout is not None and channel in (checkout.channels or []):
            if checkout.approval_id is not None and checkout.approval.organization_id == password.organization_id:
                return Satisfier('checkout', checkout.pk)
        grant = (VaultAccessGrant.objects.using(db)
                 .filter(password=password, user=user, organization_id=password.organization_id,
                         revoked_at__isnull=True, starts__lte=now, ends__gt=now)
                 .order_by('-ends'))
        for g in grant:
            if channel in (g.channels or []):
                return Satisfier('grant', g.pk)
        window = (VaultRevealRequest.objects.using(db)
                  .filter(_binding_q(password, user, channel, action), _strength_q(policy),
                          status='approved', grant_type=VaultRevealRequest.GRANT_WINDOW,
                          window_ends__gt=now, expires_at__gt=now)
                  .values_list('pk', flat=True).first())
        if window:
            return Satisfier('window', window)
    single = (VaultRevealRequest.objects.using(db)
              .filter(_binding_q(password, user, channel, action), _strength_q(policy),
                      status='approved', grant_type=VaultRevealRequest.GRANT_SINGLE_USE,
                      revealed_at__isnull=True, expires_at__gt=now)
              .order_by('-decided_at').values_list('pk', flat=True).first())
    if single:
        return Satisfier('approval', single)
    return None


def claim(password, user, *, channel, action, policy, now=None, using=None):
    """Satisfy the approval requirement for one disclosure, spending a
    single-use approval atomically. Returns the Satisfier, or None when nothing
    usable is left (a concurrent disclosure spent the last approval).

    The single-use claim is one conditional UPDATE carrying the full binding:
    of N concurrent callers exactly one updates the row."""
    from .models import VaultRevealRequest
    now = now or timezone.now()
    db = using or 'default'
    found = find_usable(password, user, channel=channel, action=action, policy=policy, now=now, using=db)
    if found is not None and found.kind != 'approval':
        return found
    candidates = (VaultRevealRequest.objects.using(db)
                  .filter(_binding_q(password, user, channel, action), _strength_q(policy),
                          status='approved', grant_type=VaultRevealRequest.GRANT_SINGLE_USE,
                          revealed_at__isnull=True, expires_at__gt=now)
                  .order_by('-decided_at').values_list('pk', flat=True))
    for pk in list(candidates):
        spent = (VaultRevealRequest.objects.using(db)
                 .filter(_binding_q(password, user, channel, action), _strength_q(policy),
                         pk=pk, status='approved', grant_type=VaultRevealRequest.GRANT_SINGLE_USE,
                         revealed_at__isnull=True, expires_at__gt=now)
                 .update(revealed_at=now, consumed_channel=channel))
        if spent == 1:
            return Satisfier('approval', pk, consumed=True)
    return None


def checked_out_by_other(password, user, now=None):
    """The open checkout of `password` held by someone other than `user`, or None."""
    from .models import Password, VaultCheckout
    if not isinstance(password, Password):
        return None
    now = now or timezone.now()
    qs = VaultCheckout.objects.filter(password=password, checked_in_at__isnull=True, due_at__gt=now)
    if user is not None and getattr(user, 'pk', None) is not None:
        qs = qs.exclude(user_id=user.pk)
    return qs.select_related('user').first()


# --- audit and notification -------------------------------------------------------

def _audit(operation, *, request, user, organization, description, object_type, object_id, object_repr='',
           extra=None, action='update'):
    """Durable audit row (audit.vault_fields.require_security_audit): raises
    AuditUnavailable, which rolls the caller's change back."""
    from audit.vault_fields import require_security_audit
    return require_security_audit(operation, user=user, request=request, organization=organization,
                                  action=action, object_type=object_type, object_id=object_id,
                                  object_repr=object_repr, description=description, extra=extra or {})


def _admin_emails():
    from django.contrib.auth import get_user_model
    return list(get_user_model().objects.filter(is_superuser=True, is_active=True)
                .exclude(email='').values_list('email', flat=True))


def notify_admins(subject, body):
    """Email every active superuser. Titles, user names and the typed
    justification only; never a secret. Never fails the caller."""
    try:
        from django.core.mail import send_mail
        emails = _admin_emails()
        if emails:
            send_mail(subject=subject[:200], message=body, from_email=None, recipient_list=emails,
                      fail_silently=True)
    except Exception:  # noqa: BLE001
        logger.warning('Vault approval notification could not be sent')


def _notify_after_commit(subject, body):
    transaction.on_commit(lambda: notify_admins(subject, body), robust=True)


# --- requests -----------------------------------------------------------------------

def validate_request(policy, *, channel, action, grant_type):
    """Refusal message for a requested binding, or ''."""
    from .models import VaultRevealRequest
    if channel not in REQUEST_CHANNELS + (ANY,):
        return 'Unknown channel.'
    if action not in REQUEST_ACTIONS + (ANY,):
        return 'Unknown action.'
    if grant_type not in (VaultRevealRequest.GRANT_SINGLE_USE, VaultRevealRequest.GRANT_WINDOW,
                          VaultRevealRequest.GRANT_CHECKOUT):
        return 'Unknown approval type.'
    if single_use_only(policy):
        if channel == ANY or action == ANY:
            return 'This credential needs an approval for one channel and one action.'
        if grant_type != VaultRevealRequest.GRANT_SINGLE_USE:
            return 'This credential can only be approved for a single disclosure.'
    if grant_type == VaultRevealRequest.GRANT_CHECKOUT and action != ANY:
        return 'A checkout approval covers every reveal of the entry; choose "Any reveal".'
    return ''


def is_host_proof(password) -> bool:
    return getattr(password, 'protection', 'server') == 'host_proof'


def request_actions_for(password):
    """The actions a request for `password` may name (without `any`)."""
    if is_host_proof(password):
        return HOST_PROOF_REQUEST_ACTIONS
    return tuple(a for a in REQUEST_ACTIONS if a not in HOST_PROOF_REQUEST_ACTIONS)


def request_channels_for(password):
    """The channels a request for `password` may name (without `any`)."""
    if is_host_proof(password):
        return HOST_PROOF_REQUEST_CHANNELS
    return REQUEST_CHANNELS


def binding_refusal(password, *, channel, action):
    """Refusal message when the binding can never be used for `password`
    (a server-side reveal of a high-security entry, or an `hp_fetch` of an
    ordinary one), or ''. `any` stays subject to validate_request."""
    if action != ANY and action not in request_actions_for(password):
        if is_host_proof(password):
            return ('This entry is high-security (client-side encrypted): ask for approval to open it in the '
                    'web app ("Open high-security entry").')
        return 'This entry is not high-security; choose a reveal action.'
    if channel != ANY and channel not in request_channels_for(password):
        return 'High-security entries can only be opened in the web app.'
    return ''


def _ticket_for(ticket_id, password, user):
    if not ticket_id:
        return None
    from accounts.permission_utils import user_has_org_perm
    from psa.models import Ticket
    ticket = Ticket.objects.filter(pk=ticket_id, organization_id=password.organization_id).first()
    if ticket is None or not user_has_org_perm(user, password.organization_id, 'tickets_view'):
        raise ApprovalError('Name a ticket of this customer that you can see.')
    return ticket


def create_request(http_request, password, *, justification, channel='web', action='reveal_password',
                   grant_type='single_use', ticket_id=None, policy=None):
    """Create a pending reveal request bound to `password`, the signed-in user,
    the credential's customer, `channel` and `action`. The caller ran
    decide(action='request_approval'). Audited durably in the same transaction."""
    from .models import VaultRevealRequest
    user = http_request.user
    policy = policy if policy is not None else policy_for(password, http_request)
    problem = (validate_request(policy, channel=channel, action=action, grant_type=grant_type)
               or binding_refusal(password, channel=channel, action=action))
    if problem:
        raise ApprovalError(problem)
    if policy.ticket_required and not ticket_id:
        raise ApprovalError('This credential needs a ticket for the request.')
    ticket = _ticket_for(ticket_id, password, user)
    required = required_approvers(policy)
    with transaction.atomic():
        existing = (VaultRevealRequest.objects
                    .filter(password=password, requester=user, status='pending', channel=channel, action=action,
                            grant_type=grant_type, requested_at__gt=timezone.now() - PENDING_TTL)
                    .first())
        if existing is not None:
            return existing, False
        _audit('vault_reveal_requested', request=http_request, user=user, organization=password.organization,
               action='vault_reveal_requested', object_type='password', object_id=password.pk,
               object_repr=password.title,
               description=f'Reveal approval requested: {justification[:200]}',
               extra={'channel_requested': channel, 'action_requested': action, 'grant_type': grant_type,
                      'approvals_required': required, 'ticket_id': getattr(ticket, 'pk', None)})
        req = VaultRevealRequest.objects.create(
            password=password, requester=user, organization_id=password.organization_id,
            justification=justification[:5000], channel=channel, action=action, grant_type=grant_type,
            ticket=ticket, approvals_required=required)
    return req, True


def request_policy(req, http_request=None):
    return policy_for(req.password, http_request)


def _same_person_email(a, b) -> bool:
    ea = (getattr(a, 'email', '') or '').strip().lower()
    eb = (getattr(b, 'email', '') or '').strip().lower()
    return bool(ea) and ea == eb


def approver_refusal(http_request, approver, password, requester_id, policy):
    """None when ``approver`` may approve (or grant) for ``requester_id`` on
    ``password``; else (message, status, code). The rules of
    vault.policy._approver_allowed, plus: an approver whose e-mail address is
    the requester's is treated as the same person (a second account of the
    requester). Two-person approval cannot detect a second account with a
    different address; RECOVERY.md and VAULT_SECURITY.md say so."""
    from django.contrib.auth import get_user_model
    from .policy import CODE_SELF_APPROVAL, AccessRequest, _approver_allowed
    ok, code = _approver_allowed(AccessRequest(user=approver, request=http_request, channel='web', action='approve',
                                               credential=password, requester_id=requester_id), policy)
    if not ok:
        if code == CODE_SELF_APPROVAL:
            return ('You cannot approve your own reveal request.', 403, 'self_approval_blocked')
        return ('You cannot approve reveals of this customer\'s credentials.', 403, 'not_allowed')
    if requester_id is not None and approver.pk != requester_id:
        requester = get_user_model().objects.filter(pk=requester_id).only('email').first()
        if requester is not None and _same_person_email(approver, requester):
            return ('This account has the requester\'s e-mail address; a different person must approve.', 403,
                    'self_approval_blocked')
    return None


def decide_request(http_request, req, *, approve, notes='', minutes=None, now=None):
    """Record one approver's decision on a pending request.

    Returns the request (refreshed). Raises ApprovalError for a refusal. The
    caller ran decide(action='approve') for the approver (reach, approver
    rules, lockdown, suspension); the self-approval rules are enforced here
    too, so this function is safe on its own."""
    from .models import VaultApprovalDecision, VaultRevealRequest
    approver = http_request.user
    now = now or timezone.now()
    policy = request_policy(req, http_request)
    if req.organization_id != req.password.organization_id:
        raise ApprovalError('The entry moved to another customer after this request; ask again.', 409)
    self_approval = approver.pk == req.requester_id
    # Defence in depth (audit 2026-12-15 §6): the approver rules of
    # vault.policy (approve permission at the entry's customer, or client-org
    # admin there; no self-approval outside the single-administrator
    # fallback) are enforced here as well, so no caller can skip them.
    refusal = approver_refusal(http_request, approver, req.password, req.requester_id, policy)
    if refusal:
        raise ApprovalError(*refusal)
    if self_approval:
        delay = policy.self_approval_delay_seconds
        if not (policy.single_admin_fallback and approve and delay is not None):
            raise ApprovalError('You cannot approve your own reveal request.', 403, 'self_approval_blocked')
        if len((req.justification or '').strip()) < REASON_MIN_LENGTH:
            raise ApprovalError('A self-approved request needs a justification of at least 10 characters.',
                                403, 'self_approval_blocked')
        if now < req.requested_at + timedelta(seconds=delay):
            wait = int((req.requested_at + timedelta(seconds=delay) - now).total_seconds() // 60) + 1
            raise ApprovalError(f'Single-administrator mode: you can approve your own request in {wait} '
                                f'minute(s).', 403, 'self_approval_delay')
    if req.status == 'pending' and req.requested_at + PENDING_TTL <= now:
        VaultRevealRequest.objects.filter(pk=req.pk, status='pending').update(status='expired')
        raise ApprovalError('This request expired; ask again.', 400, 'request_expired')
    choices = minute_choices(policy)
    minutes = int(minutes) if minutes else (60 if 60 in choices else max(choices))
    if minutes not in choices and minutes > max(choices):
        minutes = max(choices)
    notes = (notes or '').strip()[:5000]
    with transaction.atomic():
        # Write first: takes the SQLite write lock / the row lock before any read.
        locked = (VaultRevealRequest.objects.filter(pk=req.pk, status='pending')
                  .update(approvals_received=F('approvals_received')))
        if locked != 1:
            req.refresh_from_db()
            raise ApprovalError(f'Request already {req.status}.', 400, 'already_decided')
        try:
            with transaction.atomic():
                VaultApprovalDecision.objects.create(
                    request=req, approver=approver, approver_username=approver.get_username()[:150],
                    decision='approve' if approve else 'deny', notes=notes, self_approval=self_approval,
                    decided_at=now)
        except IntegrityError:
            raise ApprovalError('You already decided this request.', 400, 'already_decided') from None
        count = (VaultApprovalDecision.objects.filter(request=req, decision='approve')
                 .filter(Q(self_approval=True) | ~Q(approver_id=req.requester_id))
                 .exclude(approver__isnull=True).count())
        title = req.password.title
        _audit('vault_reveal_approved' if approve else 'vault_reveal_denied', request=http_request,
               user=approver, organization=req.password.organization,
               action='vault_reveal_approved' if approve else 'vault_reveal_denied',
               object_type='vault.VaultRevealRequest', object_id=req.pk, object_repr=str(req)[:255],
               description=(f'Approved reveal request for {title} ({count}/{req.approvals_required})' if approve
                            else f'Denied reveal request for {title}'),
               extra={'approval_id': req.pk, 'approvals_received': count,
                      'approvals_required': req.approvals_required, 'self_approval': self_approval,
                      'channel_bound': req.channel, 'action_bound': req.action})
        if not approve:
            VaultRevealRequest.objects.filter(pk=req.pk, status='pending').update(
                status='denied', decided_by=approver, decided_at=now, decision_notes=notes)
        elif count >= req.approvals_required:
            ends = now + timedelta(minutes=minutes)
            update = dict(status='approved', decided_by=approver, decided_at=now, decision_notes=notes,
                          approvals_received=count, expires_at=ends)
            if req.grant_type in (VaultRevealRequest.GRANT_WINDOW, VaultRevealRequest.GRANT_CHECKOUT):
                update['window_ends'] = ends
            VaultRevealRequest.objects.filter(pk=req.pk, status='pending').update(**update)
        else:
            VaultRevealRequest.objects.filter(pk=req.pk).update(approvals_received=count)
        if self_approval:
            _notify_after_commit(
                f'[Vault] Self-approved reveal (single-administrator mode): {title}',
                f'{approver.get_username()} approved their own reveal request for "{title}" after the '
                f'single-administrator delay.\n\nJustification:\n{req.justification}\n\n'
                f'Review at /vault/reveal-requests/')
    req.refresh_from_db()
    if req.status == 'approved':
        # The mobile app's approval push (api_mobile.signals) listens to saves.
        _send_approved_signal(req)
    return req


def _send_approved_signal(req):
    """Fire post_save for a request approved by a conditional UPDATE so the
    existing receivers (mobile push) see the pending -> approved transition."""
    try:
        from django.db.models.signals import post_save
        from .models import VaultRevealRequest
        setattr(req, '_api_mobile_prev_status', 'pending')
        post_save.send(sender=VaultRevealRequest, instance=req, created=False, update_fields={'status'},
                       raw=False, using='default')
    except Exception:  # noqa: BLE001 - a push never fails an approval
        logger.warning('Approval notification signal failed')


def cancel_request(http_request, req):
    """The requester withdraws a pending or unused approved request."""
    from .models import VaultRevealRequest
    user = http_request.user
    if req.requester_id != user.pk:
        raise ApprovalError('Only the requester can withdraw a request.', 403)
    with transaction.atomic():
        n = (VaultRevealRequest.objects
             .filter(pk=req.pk, requester=user)
             .filter(Q(status='pending') | Q(status='approved', revealed_at__isnull=True))
             .update(status='cancelled', decision_notes='Withdrawn by the requester'))
        if n != 1:
            raise ApprovalError('This request can no longer be withdrawn.', 400)
        _audit('vault_reveal_cancelled', request=http_request, user=user, organization=req.password.organization,
               action='vault_reveal_cancelled', object_type='vault.VaultRevealRequest', object_id=req.pk,
               object_repr=str(req)[:255], description=f'Withdrew reveal request for {req.password.title}')


def break_glass(http_request, password, *, justification, action='reveal_password', policy=None):
    """Emergency self-approval: one single-use web approval, approved at once.
    The caller ran decide(action='break_glass') (reach, lockdown, suspension,
    `break_glass_allowed`, 30-character justification) and rate limits it.
    Every use opens a critical security incident and notifies administrators."""
    from .models import VaultRevealRequest
    user = http_request.user
    policy = policy if policy is not None else policy_for(password, http_request)
    if is_host_proof(password) or action in HOST_PROOF_REQUEST_ACTIONS:
        # A high-security entry is opened only with an approval decided by
        # someone other than the requester; break-glass self-approval stays
        # refused for it (fail closed).
        raise ApprovalError('Break-glass cannot open a high-security entry; request an approval instead.',
                            403, 'break_glass_not_allowed')
    if action not in REQUEST_ACTIONS or action == 'edit_secret':
        raise ApprovalError('Unknown action.')
    with transaction.atomic():
        _audit('vault_break_glass', request=http_request, user=user, organization=password.organization,
               action='vault_break_glass', object_type='password', object_id=password.pk,
               object_repr=password.title, description=f'BREAK-GLASS reveal: {justification[:200]}',
               extra={'action_bound': action, 'channel_bound': 'web'})
        req = VaultRevealRequest.objects.create(
            password=password, requester=user, organization_id=password.organization_id,
            justification=justification[:5000], is_break_glass=True, channel='web', action=action,
            approvals_required=1)
        req.approve(user=user, notes='[BREAK-GLASS] self-approved emergency access',
                    window_minutes=min(60, approval_ttl_seconds(policy) // 60 or 60))
        VaultRevealRequest.objects.filter(pk=req.pk).update(approvals_received=1)
        try:
            from .models import VaultSecurityIncident
            VaultSecurityIncident.record(
                f'break_glass:{req.pk}', rule_key='break_glass', severity='critical', actor_id=user.pk,
                organization=password.organization,
                summary=f'Break-glass access to "{password.title}" by {user.get_username()}; review the '
                        f'justification and rotate the credential if the use was not expected.')
        except Exception:  # noqa: BLE001 - the audit row above is the durable record
            logger.warning('Break-glass incident could not be recorded')
    req.refresh_from_db()
    return req


# --- grants ------------------------------------------------------------------------

def grant_refusal(policy, password) -> str:
    if not approval_needed(password, policy):
        return 'This entry does not require approval, so a grant would change nothing.'
    if single_use_only(policy):
        return 'This entry needs two-person or single-use approval; a standing grant cannot replace it.'
    return ''


def create_grant(http_request, password, grantee, *, hours, channels, reason, ticket_id=None, policy=None):
    """A time-boxed standing approval for `grantee`. The caller ran
    decide(action='approve', requester_id=grantee.pk) for the granting user."""
    from accounts.permission_utils import user_has_org_perm
    from .models import VaultAccessGrant
    actor = http_request.user
    policy = policy if policy is not None else policy_for(password, http_request)
    problem = grant_refusal(policy, password)
    if problem:
        raise ApprovalError(problem)
    if grantee.pk == actor.pk:
        raise ApprovalError('You cannot grant access to yourself.', 403, 'self_approval_blocked')
    refusal = approver_refusal(http_request, actor, password, grantee.pk, None)
    if refusal:
        raise ApprovalError(*refusal)
    if not grantee.is_active or not user_has_org_perm(grantee, password.organization_id, 'vault_view_password'):
        raise ApprovalError('That user cannot reveal credentials of this customer; a grant does not add that.')
    channels = [c for c in channels if c in GRANT_CHANNELS]
    if not channels:
        raise ApprovalError('Choose at least one channel.')
    if len((reason or '').strip()) < REASON_MIN_LENGTH:
        raise ApprovalError('Give a reason of at least 10 characters.')
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        raise ApprovalError('Choose how long the grant lasts.') from None
    if hours <= 0:
        raise ApprovalError('Choose how long the grant lasts.')
    duration = min(timedelta(hours=hours), MAX_GRANT)
    ticket = _ticket_for(ticket_id, password, actor)
    now = timezone.now()
    with transaction.atomic():
        grant = VaultAccessGrant.objects.create(
            password=password, organization_id=password.organization_id, user=grantee, granted_by=actor,
            starts=now, ends=now + duration, channels=channels, reason=reason.strip()[:2000], ticket=ticket)
        _audit('vault_access_granted', request=http_request, user=actor, organization=password.organization,
               action='vault_access_granted', object_type='vault.VaultAccessGrant', object_id=grant.pk,
               object_repr=password.title,
               description=f'Granted {grantee.get_username()} access to {password.title} until '
                           f'{grant.ends:%Y-%m-%d %H:%M}',
               extra={'grantee_id': grantee.pk, 'channels': channels, 'ends': grant.ends.isoformat()})
    return grant


def revoke_grant(http_request, grant, reason='revoked'):
    from .models import VaultAccessGrant
    actor = http_request.user if http_request is not None else None
    with transaction.atomic():
        n = VaultAccessGrant.objects.filter(pk=grant.pk, revoked_at__isnull=True).update(
            revoked_at=timezone.now(), revoked_by=actor, revoke_reason=reason)
        if n != 1:
            raise ApprovalError('This grant has already ended.')
        _audit('vault_access_grant_revoked', request=http_request, user=actor,
               organization=grant.password.organization, action='vault_access_grant_revoked',
               object_type='vault.VaultAccessGrant', object_id=grant.pk, object_repr=grant.password.title,
               description=f'Revoked the access grant of {grant.user.get_username()} to {grant.password.title}')


def can_manage_grant(user, grant_or_checkout) -> bool:
    """Approver rights in the entry's customer (the rules of decide('approve'),
    without the self check) or the holder themselves."""
    if user.pk == grant_or_checkout.user_id:
        return True
    from accounts.models import Membership
    from accounts.permission_utils import user_has_org_perm
    org_id = grant_or_checkout.organization_id
    if user.is_superuser:
        return True
    if (user_has_org_perm(user, org_id, 'vault_view_password')
            and user_has_org_perm(user, org_id, 'vault_approve_reveal')):
        return True
    return Membership.objects.filter(user=user, organization_id=org_id, is_active=True,
                                     is_org_admin=True).exists()


# --- checkouts --------------------------------------------------------------------

def checkout_refusal(policy) -> str:
    if single_use_only(policy):
        return 'This entry needs two-person or single-use approval for every disclosure; it cannot be checked out.'
    return ''


def check_out(http_request, password, *, hours, reason, channels=('web',), rotate_on_checkin=True, policy=None):
    """Check `password` out to the signed-in user. The caller ran
    decide(action='checkout'). When the entry needs approval, an approved
    checkout request (grant type `checkout`) is spent here, atomically."""
    from .models import VaultCheckout, VaultRevealRequest
    user = http_request.user
    policy = policy if policy is not None else policy_for(password, http_request)
    problem = checkout_refusal(policy)
    if problem:
        raise ApprovalError(problem)
    if len((reason or '').strip()) < REASON_MIN_LENGTH:
        raise ApprovalError('Give a reason of at least 10 characters.')
    channels = [c for c in channels if c in GRANT_CHANNELS] or ['web']
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        raise ApprovalError('Choose how long you need it.') from None
    if hours <= 0:
        raise ApprovalError('Choose how long you need it.')
    now = timezone.now()
    due = now + min(timedelta(hours=hours), MAX_CHECKOUT)
    with transaction.atomic():
        approval_pk = None
        if approval_needed(password, policy):
            usable = (VaultRevealRequest.objects
                      .filter(password=password, requester=user, organization_id=password.organization_id,
                              status='approved', grant_type=VaultRevealRequest.GRANT_CHECKOUT,
                              revealed_at__isnull=True, expires_at__gt=now)
                      .filter(_strength_q(policy)).order_by('-decided_at').values_list('pk', 'window_ends'))
            for pk, window_ends in list(usable):
                if VaultRevealRequest.objects.filter(pk=pk, status='approved', revealed_at__isnull=True).update(
                        revealed_at=now, consumed_channel='web') == 1:
                    approval_pk = pk
                    if window_ends is not None:
                        due = min(due, window_ends)
                    break
            if approval_pk is None:
                raise ApprovalError('Checking out this entry needs an approved checkout request.', 403,
                                    'approval_required')
        try:
            with transaction.atomic():
                checkout = VaultCheckout.objects.create(
                    password=password, organization_id=password.organization_id, user=user,
                    reason=reason.strip()[:2000], channels=channels, approval_id=approval_pk,
                    checked_out_at=now, due_at=due, rotate_on_checkin=bool(rotate_on_checkin))
        except IntegrityError:
            raise ApprovalError('This entry is already checked out.', 409, 'checked_out') from None
        _audit('vault_checkout', request=http_request, user=user, organization=password.organization,
               action='vault_checkout', object_type='vault.VaultCheckout', object_id=checkout.pk,
               object_repr=password.title,
               description=f'Checked out {password.title} until {due:%Y-%m-%d %H:%M}',
               extra={'approval_id': approval_pk, 'channels': channels, 'rotate_on_checkin': checkout.rotate_on_checkin})
    return checkout


def _queue_rotation(password, *, former_user, reason, offboarding=None):
    """Open a rotation task (accounts.CredentialRotationTask, at most one open
    per entry). Personal entries are never queued. Returns True when queued."""
    if getattr(password, 'is_personal', False):
        return False
    from accounts.models import CredentialRotationTask
    if CredentialRotationTask.objects.filter(password=password, status='open').exists():
        return False
    try:
        with transaction.atomic():
            CredentialRotationTask.objects.create(password=password, organization_id=password.organization_id,
                                                  former_user=former_user, offboarding=offboarding,
                                                  reason=reason[:255])
        return True
    except IntegrityError:  # a concurrent caller opened it
        return False


def check_in(http_request, checkout, *, close_reason='checked_in', now=None):
    from .models import VaultCheckout
    actor = http_request.user if http_request is not None else None
    now = now or timezone.now()
    with transaction.atomic():
        n = VaultCheckout.objects.filter(pk=checkout.pk, checked_in_at__isnull=True).update(
            checked_in_at=now, checked_in_by=actor, close_reason=close_reason)
        if n != 1:
            raise ApprovalError('This checkout is already closed.')
        queued = False
        if checkout.rotate_on_checkin:
            queued = _queue_rotation(checkout.password, former_user=checkout.user,
                                     reason=f'Checked in after a checkout by {checkout.user.get_username()}')
        _audit('vault_checkin', request=http_request, user=actor, organization=checkout.password.organization,
               action='vault_checkin', object_type='vault.VaultCheckout', object_id=checkout.pk,
               object_repr=checkout.password.title,
               description=f'Checked in {checkout.password.title} ({close_reason})',
               extra={'rotation_queued': queued, 'close_reason': close_reason})
    return queued


# --- sweep ------------------------------------------------------------------------

def sweep(now=None) -> dict:
    """Expire what has ended (the scheduler's `vault_grant_sweep`). Every use
    checks the end time itself, so this records state; it never extends
    anything."""
    from .models import VaultAccessGrant, VaultCheckout, VaultRevealRequest
    now = now or timezone.now()
    result = {}
    result['requests_expired'] = (VaultRevealRequest.objects
                                  .filter(status='pending', requested_at__lte=now - PENDING_TTL)
                                  .update(status='expired'))
    result['approvals_expired'] = (VaultRevealRequest.objects
                                   .filter(status='approved', revealed_at__isnull=True)
                                   .filter(Q(expires_at__lte=now) | Q(expires_at__isnull=True))
                                   .update(status='expired'))
    result['grants_expired'] = (VaultAccessGrant.objects.filter(revoked_at__isnull=True, ends__lte=now)
                                .update(revoked_at=now, revoke_reason='expired'))
    rotations = 0
    closed = 0
    for checkout in (VaultCheckout.objects.filter(checked_in_at__isnull=True, due_at__lte=now)
                     .select_related('password', 'user')[:500]):
        with transaction.atomic():
            if VaultCheckout.objects.filter(pk=checkout.pk, checked_in_at__isnull=True).update(
                    checked_in_at=now, close_reason='expired') != 1:
                continue
            closed += 1
            if checkout.rotate_on_checkin and _queue_rotation(
                    checkout.password, former_user=checkout.user,
                    reason=f'Checkout by {checkout.user.get_username()} ran past its due time'):
                rotations += 1
    result['checkouts_closed'] = closed
    result['rotations_queued'] = rotations
    if any(result.values()):
        try:
            from audit.guard import audit_or_report
            audit_or_report('vault_grant_sweep', user=None, action='update', object_type='vault_security_event',
                            description='Vault approvals, grants and checkouts expired: ' + ', '.join(
                                f'{k} {v}' for k, v in result.items() if v),
                            extra_data={'event_class': 'vault', **result})
        except Exception:  # noqa: BLE001
            logger.warning('Vault grant sweep could not be audited')
    return result


# --- revocation, offboarding, access review ------------------------------------------

def revoke_for_user(user, *, actor=None, request=None, reason='offboarded', organization_id=None) -> dict:
    """Cancel pending and unused approvals, revoke active grants and close open
    checkouts of `user` (optionally in one customer). Runs in the caller's
    transaction. Returns counts."""
    from .models import VaultAccessGrant, VaultCheckout, VaultRevealRequest
    now = timezone.now()
    reqs = VaultRevealRequest.objects.filter(requester=user).filter(
        Q(status='pending') | Q(status='approved', revealed_at__isnull=True))
    grants = VaultAccessGrant.objects.filter(user=user, revoked_at__isnull=True)
    checkouts = VaultCheckout.objects.filter(user=user, checked_in_at__isnull=True)
    if organization_id is not None:
        reqs = reqs.filter(organization_id=organization_id)
        grants = grants.filter(organization_id=organization_id)
        checkouts = checkouts.filter(organization_id=organization_id)
    out = {
        'approvals_cancelled': reqs.update(status='cancelled', decision_notes=f'Cancelled ({reason})'),
        'grants_revoked': grants.update(revoked_at=now, revoked_by=actor, revoke_reason=reason),
    }
    rotations = 0
    closed = 0
    for checkout in list(checkouts.select_related('password')):
        if VaultCheckout.objects.filter(pk=checkout.pk, checked_in_at__isnull=True).update(
                checked_in_at=now, checked_in_by=actor, close_reason=reason) == 1:
            closed += 1
            if _queue_rotation(checkout.password, former_user=user,
                               reason=f'Checkout by {user.get_username()} ended ({reason})'):
                rotations += 1
    out['checkouts_closed'] = closed
    out['rotations_queued'] = rotations
    return out


def disclosed_entries(user, organization_id=None):
    """Shared vault entries `user` disclosed, from the audit log: entry id ->
    (count, last time, channels). Personal entries are not listed."""
    from audit.models import AuditLog
    rows = (AuditLog.objects.filter(user=user, object_type__in=('password', 'vault.Password'))
            .filter(Q(extra_data__operation='credential_disclosure') | Q(action__in=DISCLOSURE_AUDIT_ACTIONS))
            .exclude(success=False))
    if organization_id is not None:
        rows = rows.filter(organization_id=organization_id)
    out = {}
    for object_id, ts, extra in rows.values_list('object_id', 'timestamp', 'extra_data').iterator():
        if object_id is None:
            continue
        entry = out.setdefault(int(object_id), {'count': 0, 'last': None, 'channels': set()})
        entry['count'] += 1
        if entry['last'] is None or ts > entry['last']:
            entry['last'] = ts
        channel = (extra or {}).get('channel') if isinstance(extra, dict) else None
        if channel:
            entry['channels'].add(channel)
    return out


def offboarding_report(user) -> dict:
    """What a departing person could still use or has seen in the vault
    (titles and metadata only)."""
    from accounts.models import CredentialRotationTask
    from .models import Password, VaultAccessGrant, VaultCheckout, VaultRevealRequest, WebExtensionAuthToken
    disclosed = disclosed_entries(user)
    entries = {p.pk: p for p in Password.objects.filter(pk__in=list(disclosed), is_personal=False)
               .select_related('organization')}
    open_tasks = set(CredentialRotationTask.objects.filter(password_id__in=list(entries), status='open')
                     .values_list('password_id', flat=True))
    accessed = []
    for pk, info in sorted(disclosed.items(), key=lambda kv: kv[1]['last'], reverse=True):
        p = entries.get(pk)
        if p is None:
            continue
        accessed.append({'password': p, 'count': info['count'], 'last': info['last'],
                         'channels': sorted(info['channels']), 'rotation_open': pk in open_tasks})
    now = timezone.now()
    return {
        'user': user,
        'accessed': accessed,
        'approvals': list(VaultRevealRequest.objects.filter(requester=user).filter(
            Q(status='pending') | Q(status='approved', revealed_at__isnull=True)).select_related('password')),
        'grants': list(VaultAccessGrant.objects.filter(user=user, revoked_at__isnull=True, ends__gt=now)
                       .select_related('password', 'granted_by')),
        'checkouts': list(VaultCheckout.objects.filter(user=user, checked_in_at__isnull=True)
                          .select_related('password')),
        'extension_tokens': WebExtensionAuthToken.objects.filter(user=user, revoked_at__isnull=True).count(),
        'personal_entries': Password.objects.filter(is_personal=True, personal_owner=user).count(),
    }


def offboard_vault(http_request, user) -> dict:
    """Revoke every vault approval, grant, checkout and extension token of
    `user` and queue rotation for the shared entries they disclosed, in one
    transaction with its durable audit row. The account itself is not
    deactivated here (that is the Phase 111 offboarding, which calls this)."""
    from .models import Password, WebExtensionAuthToken
    actor = http_request.user if http_request is not None else None
    now = timezone.now()
    with transaction.atomic():
        summary = revoke_for_user(user, actor=actor, request=http_request, reason='offboarded')
        summary['extension_tokens_revoked'] = WebExtensionAuthToken.objects.filter(
            user=user, revoked_at__isnull=True).update(revoked_at=now, revoked_reason='offboarded')
        queued = 0
        for p in Password.objects.filter(pk__in=list(disclosed_entries(user)), is_personal=False):
            if _queue_rotation(p, former_user=user, reason=f'{user.get_username()} was offboarded and disclosed '
                                                           f'this entry'):
                queued += 1
        summary['rotations_queued'] = summary.get('rotations_queued', 0) + queued
        _audit('vault_offboarding', request=http_request, user=actor, organization=None,
               action='vault_offboarding', object_type='user', object_id=user.pk,
               object_repr=user.get_username(),
               description=f'Revoked vault access of {user.get_username()} and queued rotation',
               extra=dict(summary))
    return summary


def access_review(organization) -> dict:
    """Per customer: who can reveal, which classifications they can satisfy
    today, last disclosure and what they hold (grants, approvals, checkouts)."""
    from django.contrib.auth import get_user_model
    from django.db.models import Count
    from accounts.permission_utils import user_has_org_perm
    from audit.models import AuditLog
    from .classification import LABELS, _users_with_second_factor
    from .models import Password, VaultAccessGrant, VaultCheckout, VaultRevealRequest
    counts = dict(Password.objects.filter(organization=organization, is_personal=False)
                  .values_list('classification').annotate(n=Count('id')))
    with_mfa = _users_with_second_factor()
    now = timezone.now()
    people = []
    users = get_user_model().objects.filter(is_active=True).order_by('username')[:1000]
    for u in users:
        if not user_has_org_perm(u, organization.pk, 'vault_view_password'):
            continue
        has_mfa = u.pk in with_mfa
        last = (AuditLog.objects.filter(user=u, organization=organization,
                                        object_type__in=('password', 'vault.Password'))
                .filter(Q(extra_data__operation='credential_disclosure') | Q(action__in=DISCLOSURE_AUDIT_ACTIONS))
                .order_by('-timestamp').values_list('timestamp', flat=True).first())
        confirmed = (AuditLog.objects.filter(organization=organization, object_type='vault.access_review',
                                             object_id=u.pk).order_by('-timestamp')
                     .values_list('timestamp', flat=True).first())
        people.append({
            'user': u,
            'mfa': has_mfa,
            'classes': {
                'standard': True,
                'sensitive': has_mfa,
                'privileged': has_mfa,
                'critical': has_mfa,
            },
            'last_disclosure': last,
            'last_confirmed': confirmed,
            'grants': VaultAccessGrant.objects.filter(user=u, organization=organization, revoked_at__isnull=True,
                                                      ends__gt=now).count(),
            'approvals': VaultRevealRequest.objects.filter(requester=u, organization=organization).filter(
                Q(status='pending') | Q(status='approved', revealed_at__isnull=True)).count(),
            'checkouts': VaultCheckout.objects.filter(user=u, organization=organization,
                                                      checked_in_at__isnull=True).count(),
        })
    return {'organization': organization, 'people': people,
            'counts': [(key, LABELS[key], counts.get(key, 0)) for key in LABELS]}


def confirm_review(http_request, organization, user):
    with transaction.atomic():
        _audit('vault_access_review_confirmed', request=http_request, user=http_request.user,
               organization=organization, action='vault_access_review_confirmed',
               object_type='vault.access_review', object_id=user.pk, object_repr=user.get_username(),
               description=f'Confirmed vault access of {user.get_username()} at {organization.name}')


def revoke_review(http_request, organization, user) -> dict:
    with transaction.atomic():
        summary = revoke_for_user(user, actor=http_request.user, request=http_request, reason='access_review',
                                  organization_id=organization.pk)
        _audit('vault_access_review_revoked', request=http_request, user=http_request.user,
               organization=organization, action='vault_access_review_revoked',
               object_type='vault.access_review', object_id=user.pk, object_repr=user.get_username(),
               description=f'Revoked vault approvals, grants and checkouts of {user.get_username()} at '
                           f'{organization.name}', extra=dict(summary))
    return summary
