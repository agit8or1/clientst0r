"""
Protected changes: widening a protected setting takes two administrators.

Protected settings: technician access above the L1 baseline (assignments,
preset capabilities, group membership), RMM business mappings (a ticket-rmm-v1
pairing of any RMM provider), the approver list, the recovery contact, AI
provider destinations, security limits (theft-detection thresholds and
containment), high-risk / admin permissions of a connected application
(Agit8or Connect, connect/approvals.py), and the e-mail address of superusers, approvers and MSP
technicians.

Narrowing — revoking, lowering, tightening — applies at once and is
audited. Widening goes through these steps:

  1. propose()   records what would change, who it affects and what it
                 grants beyond today. Nothing changes yet.
  2. confirm()   the requester re-authenticates (password, plus their
                 authenticator code when they have one).
  3. approve()   a different approver re-authenticates and approves. The
                 change is applied in the same transaction.

Refused outright: approving your own change; approving a change that widens
your own access (self-promotion); approving a recovery-contact change that
names you or your address; approving after expiry. Every proposal, approval,
rejection and application is announced to the recovery contact as it was
*before* the change, and to the requester and the affected technician.

A one-administrator install can't widen anything until a second approver
exists; the Technician Access page says so.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import ProtectedChange, ProtectionSettings
from core.client_ip import get_client_ip

logger = logging.getLogger('tech_access')

FRESH_AUTH_SECONDS = 300
CHANGE_LIFETIME = timedelta(hours=72)
SESSION_KEY = 'tech_access_reauth_at'
SESSION_VIA = 'tech_access_reauth_via'

_APPLIERS = {}


class ProtectedChangeError(Exception):
    pass


def applier(kind):
    def register(fn):
        _APPLIERS[kind] = fn
        return fn
    return register


# --- fresh authentication --------------------------------------------------

REAUTH_FAILED = 'Password or authenticator code incorrect.'
REAUTH_LOCKED = ('Too many failed attempts. Sign out and sign in again, '
                 'or wait {minutes} minutes and try again.')
REAUTH_AUDIT_TYPE = 'step_up_reauth'


def _reauth_window_start(user):
    """Failures count from the later of the lockout window and the user's
    last sign-in: signing in again (which needs the password and, when
    required, the second factor on the sign-in page) lifts a step-up lockout."""
    from core import security_policy
    start = timezone.now() - security_policy.lockout_cooloff()
    last_login = getattr(user, 'last_login', None)
    return max(start, last_login) if last_login else start


def reauth_failures(user) -> int:
    from audit.models import AuditLog
    return AuditLog.objects.filter(user=user, action='login_failed', object_type=REAUTH_AUDIT_TYPE,
                                   timestamp__gte=_reauth_window_start(user)).count()


def reauth_locked(user) -> bool:
    from core import security_policy
    return reauth_failures(user) >= security_policy.lockout_failure_limit()


def _record_reauth_failure(user, request=None):
    from audit.models import AuditLog
    ip = None
    if request is not None:
        try:
            from core.client_ip import get_client_ip
            ip = get_client_ip(request)
        except Exception:  # noqa: BLE001 - the address is context only
            ip = (getattr(request, 'META', None) or {}).get('REMOTE_ADDR')
    try:
        AuditLog.log(user=user, action='login_failed', success=False, object_type=REAUTH_AUDIT_TYPE,
                     description='Step-up re-authentication failed',
                     ip_address=ip or None, path=getattr(request, 'path', '') or '',
                     extra_data={'event': 'step_up_reauth_failed'})
    except Exception:  # noqa: BLE001 - never turn a refusal into a 500
        logger.exception('could not record a failed re-authentication')


PASSKEY_REQUIRED = 'Your second factor is a passkey: use "Confirm with a passkey" instead.'


def verify_credentials(user, password, otp_token='', request=None) -> str:
    """'' when the password (and authenticator code, if the user has a
    confirmed device) are right, else an error to show.

    The error never says which factor was wrong, and both factors are checked
    before answering. Failures are recorded in the audit log and counted per
    user (Settings -> Security lockout attempts / duration); once the limit is
    reached every attempt is refused, even a correct one, until the window
    passes or the user signs in again (security review M1, 2026-12-08)."""
    from core import security_policy
    if user is None or not getattr(user, 'is_authenticated', False):
        return REAUTH_FAILED
    if reauth_locked(user):
        _record_reauth_failure(user, request)
        minutes = int(security_policy.lockout_cooloff().total_seconds() // 60)
        return REAUTH_LOCKED.format(minutes=minutes)
    password_ok = bool(password) and user.check_password(password)
    from django_otp.plugins.otp_totp.models import TOTPDevice
    devices = list(TOTPDevice.objects.filter(user=user, confirmed=True))
    otp_ok = True
    if devices:
        token = (otp_token or '').strip().replace(' ', '')
        otp_ok = bool(token) and any(d.verify_token(token) for d in devices)
    elif _has_passkey(user):
        # A passkey is this user's second factor: the password alone is not
        # enough; they confirm with password + passkey on the step-up page
        # (accounts.passkey_views.passkey_step_up), which calls mark_fresh_auth.
        # Same answer whether or not the password was right (no oracle); a
        # wrong password still counts towards the lockout.
        if not password_ok:
            _record_reauth_failure(user, request)
        return PASSKEY_REQUIRED
    if password_ok and otp_ok:
        return ''
    _record_reauth_failure(user, request)
    return REAUTH_FAILED


def _has_passkey(user) -> bool:
    from accounts.passkeys import has_passkey
    return has_passkey(user)


SESSION_DETAIL = 'tech_access_reauth_detail'
HARDWARE_CLASSES_APPROVED = ('approved_attested', 'approved_manual')


def _stamp_detail(request, via, credential_pk=None, hardware_class=''):
    """What the step-up was made with (vault policy, 151.1 / ARCHITECTURE §5.4):
    the method, the passkey used (when any), its hardware class, and a
    single-use id that a disclosure under an "each disclosure" policy claims.
    Never holds a secret."""
    import secrets
    request.session[SESSION_DETAIL] = {
        'via': via,
        'credential_pk': credential_pk,
        'hardware_class': hardware_class or '',
        'single_use_id': secrets.token_hex(16),
    }


def mark_fresh_auth(request, via='passkey', credential_pk=None, hardware_class=''):
    """Record a successful confirmation made another way (password + passkey
    with user verification, accounts.passkey_views.passkey_step_up_finish)."""
    request.session[SESSION_KEY] = int(timezone.now().timestamp())
    request.session[SESSION_VIA] = via
    _stamp_detail(request, via, credential_pk=credential_pk, hardware_class=hardware_class)


def fresh_auth_detail(request) -> dict:
    """The current step-up's details ({} when there is none or it is stale)."""
    if request is None or not has_fresh_auth(request):
        return {}
    detail = request.session.get(SESSION_DETAIL)
    if not isinstance(detail, dict):
        # A stamp written before 151.1: method known, no single-use id.
        return {'via': request.session.get(SESSION_VIA) or '', 'credential_pk': None,
                'hardware_class': '', 'single_use_id': ''}
    return dict(detail)


def fresh_auth_age(request):
    """Seconds since the last step-up, or None when there is none."""
    ts = request.session.get(SESSION_KEY)
    if not isinstance(ts, int) or isinstance(ts, bool):
        return None
    age = int(timezone.now().timestamp()) - ts
    return age if age >= 0 else None


def claim_single_use(request, single_use_id) -> bool:
    """Spend the step-up's single-use id: True once, then False. The step-up
    window itself is left alone (other pages keep their 300 s confirmation)."""
    if not single_use_id:
        return False
    detail = request.session.get(SESSION_DETAIL)
    if not isinstance(detail, dict) or detail.get('single_use_id') != single_use_id:
        return False
    detail = dict(detail, single_use_id='')
    request.session[SESSION_DETAIL] = detail
    return True


def confirmed_with_passkey(request) -> bool:
    """The session confirmed password + passkey within FRESH_AUTH_SECONDS.
    Pages that check the password and code in the same request accept this
    instead for a user whose second factor is a passkey."""
    return bool(request is not None and has_fresh_auth(request)
                and request.session.get(SESSION_VIA) == 'passkey' and _has_passkey(request.user))


def reauthenticate(request, password, otp_token='') -> str:
    if (password and confirmed_with_passkey(request) and not reauth_locked(request.user)
            and request.user.check_password(password)):
        # Right password, and the passkey was confirmed (with user
        # verification) on the step-up page within FRESH_AUTH_SECONDS. The
        # window is not extended: it still ends FRESH_AUTH_SECONDS after the
        # passkey confirmation. A wrong password falls through to
        # verify_credentials, which counts it towards the lockout.
        return ''
    error = verify_credentials(request.user, password, otp_token, request=request)
    if not error:
        request.session[SESSION_KEY] = int(timezone.now().timestamp())
        request.session[SESSION_VIA] = 'password'
        _stamp_detail(request, 'password')
    else:
        # 151.13: the user's own failed confirmation feeds vault detection.
        try:
            from vault.detection import record_stepup_failure
            record_stepup_failure(request.user)
        except Exception:  # noqa: BLE001 - never changes the answer
            pass
    return error


def has_fresh_auth(request) -> bool:
    ts = request.session.get(SESSION_KEY)
    # Written by reauthenticate() as whole seconds; anything else is not fresh.
    if not isinstance(ts, int) or isinstance(ts, bool):
        return False
    age = int(timezone.now().timestamp()) - ts
    return 0 <= age <= FRESH_AUTH_SECONDS


def confirm_identity(request, *, password_field='confirm_password', otp_field='confirm_otp',
                     missing='Confirm your password (and authenticator code).') -> str:
    """Step-up for a form that carries the password (and authenticator code) itself: '' when the
    user confirmed their identity with this POST or recently, otherwise the message to show."""
    password = request.POST.get(password_field, '')
    if password:
        err = reauthenticate(request, password, request.POST.get(otp_field, ''))
        if err:
            return err
    return '' if has_fresh_auth(request) else missing


def form_step_up(request, password_field='password', otp_field='otp') -> bool:
    """confirm_identity for a form posting `password` / `otp`: True when confirmed; a wrong password or code
    is shown as a message (no password at all just means not confirmed)."""
    err = confirm_identity(request, password_field=password_field, otp_field=otp_field)
    if err and request.POST.get(password_field):
        from django.contrib import messages
        messages.error(request, err)
    return not err


# --- approvers and notifications ------------------------------------------

def approvers():
    from django.contrib.auth import get_user_model
    User = get_user_model()
    chosen = ProtectionSettings.load().approvers.filter(is_active=True, is_superuser=True)
    if chosen.exists():
        return chosen
    return User.objects.filter(is_active=True, is_superuser=True)


def is_approver(user) -> bool:
    return bool(user and user.is_authenticated and approvers().filter(pk=user.pk).exists())


def can_widen_at_all(requester) -> bool:
    return approvers().exclude(pk=requester.pk).exists()


def _notify(change, event, recovery_email=None):
    """Tell the verified recovery contact (as captured before the change),
    the requester and the affected technician. No secrets, no ticket text."""
    settings_obj = ProtectionSettings.load()
    recipients = set()
    contact = recovery_email if recovery_email is not None else (
        settings_obj.recovery_email if settings_obj.recovery_verified_at else '')
    if contact:
        recipients.add(contact)
    for u in (change.requested_by, change.target_user):
        if u is not None and u.email:
            recipients.add(u.email)
    if change.kind == 'account_email' and change.payload.get('old_email'):
        # The address being replaced hears about it at every step, including
        # after it stops being the account's address.
        recipients.add(change.payload['old_email'])
    if not recipients:
        return []
    who = change.requested_by.get_username() if change.requested_by else 'someone'
    body = (f'Protected change #{change.pk} was {event}.\n\n'
            f'Change: {change.summary}\n'
            f'Requested by: {who}\n'
            f'Grants beyond the current state: {", ".join(change.widening) or "nothing"}\n\n'
            'If you did not expect this, sign in and review Settings → Security → Technician Access.')
    try:
        send_mail(f'[Clientst0r] Protected change {event}', body, None, sorted(recipients), fail_silently=True)
    except Exception:  # mail is best effort; the audit log is the record
        logger.exception('protected change notification failed')
    return sorted(recipients)


def _audit(user, change, verb, request=None):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update', object_type='protected_change', object_id=change.pk,
                 object_repr=change.summary[:255], description=f'Protected change {verb}: {change.summary}',
                 ip_address=(get_client_ip(request) if request else None),
                 path=(request.path if request else ''),
                 extra_data={'kind': change.kind, 'widening': change.widening, 'status': change.status,
                             'requested_by': change.requested_by.get_username() if change.requested_by else '',
                             'reviewed_by': change.reviewed_by.get_username() if change.reviewed_by else '',
                             'target': change.target_user.get_username() if change.target_user else ''})


# --- lifecycle --------------------------------------------------------------

def propose(kind, summary, payload, widening, requested_by, target_user=None, affected=(), request=None):
    change = ProtectedChange.objects.create(
        kind=kind, summary=summary[:300], payload=payload, widening=list(widening),
        affected_users=sorted({int(u) for u in affected}), target_user=target_user,
        requested_by=requested_by, expires_at=timezone.now() + CHANGE_LIFETIME)
    change.notified = _notify(change, 'proposed')
    change.save(update_fields=['notified'])
    _audit(requested_by, change, 'proposed', request)
    return change


def _live(change):
    if change.status != ProtectedChange.PENDING:
        raise ProtectedChangeError(f'This change is already {change.get_status_display().lower()}.')
    if change.expires_at <= timezone.now():
        change.status = ProtectedChange.EXPIRED
        change.save(update_fields=['status'])
        raise ProtectedChangeError('This change expired. Propose it again.')


def confirm(change, request):
    _live(change)
    if request.user.pk != change.requested_by_id:
        raise ProtectedChangeError('Only the requester can confirm their own change.')
    if not has_fresh_auth(request):
        raise ProtectedChangeError('Re-enter your password first.')
    change.requester_reauth_at = timezone.now()
    change.save(update_fields=['requester_reauth_at'])
    _audit(request.user, change, 'confirmed by requester', request)


def approval_refusal(change, reviewer) -> str:
    if not is_approver(reviewer):
        return 'You are not an approver for protected changes.'
    if reviewer.pk == change.requested_by_id:
        return 'A second administrator must approve this; you proposed it.'
    if change.target_user_id and reviewer.pk == change.target_user_id:
        return 'You cannot approve a change that widens your own access.'
    if reviewer.pk in (change.affected_users or []):
        return 'You cannot approve a change that affects your own access.'
    if change.kind == 'recovery_contact':
        new = (change.payload.get('recovery_email') or '').lower()
        if new and reviewer.email and new == reviewer.email.lower():
            return 'You cannot approve a recovery contact that is your own address.'
    if change.kind == 'account_email':
        new = (change.payload.get('new_email') or '').lower()
        if new and reviewer.email and new == reviewer.email.lower():
            return 'You cannot approve moving an account to your own address.'
    if change.kind == 'approvers' and reviewer.pk in (change.payload.get('add') or []):
        return 'You cannot approve adding yourself as an approver.'
    if not change.requester_reauth_at:
        return 'The requester has not confirmed this change yet.'
    return ''


def approve(change, request):
    reviewer = request.user
    with transaction.atomic():
        change = ProtectedChange.objects.select_for_update().get(pk=change.pk)
        _live(change)
        refusal = approval_refusal(change, reviewer)
        if refusal:
            raise ProtectedChangeError(refusal)
        if not has_fresh_auth(request):
            raise ProtectedChangeError('Re-enter your password first.')
        before_contact = ProtectionSettings.load()
        contact = before_contact.recovery_email if before_contact.recovery_verified_at else ''
        fn = _APPLIERS.get(change.kind)
        if fn is None:
            raise ProtectedChangeError('This kind of change cannot be applied.')
        fn(change, reviewer)
        now = timezone.now()
        change.status, change.reviewed_by, change.reviewed_at, change.reviewer_reauth_at = (
            ProtectedChange.APPLIED, reviewer, now, now)
        change.save()
    change.notified = sorted(set(change.notified or []) | set(_notify(change, 'approved and applied', contact)))
    change.save(update_fields=['notified'])
    _audit(reviewer, change, 'approved and applied', request)
    return change


def reject(change, request, cancel=False):
    _live(change)
    if cancel and request.user.pk != change.requested_by_id:
        raise ProtectedChangeError('Only the requester can cancel.')
    if not cancel and not is_approver(request.user):
        raise ProtectedChangeError('You are not an approver for protected changes.')
    change.status = ProtectedChange.CANCELLED if cancel else ProtectedChange.REJECTED
    change.reviewed_by, change.reviewed_at = request.user, timezone.now()
    change.save()
    _notify(change, 'cancelled' if cancel else 'rejected')
    _audit(request.user, change, change.status, request)
