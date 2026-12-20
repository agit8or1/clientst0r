"""
Emergency vault lockdown: activation, scoped side effects, console recovery,
review list and rotation tasks (roadmap 151.14, WP-10, ARCHITECTURE.md §7).

Activation (activate())
  One transaction: the VaultLockdown row (+ VaultLockdownTarget rows for the
  `credentials` scope) is inserted, which bumps the vault policy generation
  (signal in vault.models_security), so every worker refuses matching vault
  access on its very next request (vault.policy.decide() step 2,
  `lockdown_active`, 423) and the state survives restarts. In the same
  transaction, scoped to the lockdown:
    * matching browser-extension tokens are revoked (user / customer pin;
      install and extension scopes: all);
    * pending reveal requests are cancelled and approved, unused ones expired;
    * vault session generations are bumped (install / customer / user
      counters), which ends every vault session stamp in scope;
    * a critical VaultSecurityIncident is opened;
    * a durable audit row is written (no audit, no lockdown; the console
      command alone may continue with the failure reported to audit.degraded).
  API and mobile tokens are not revoked (they serve other functions); every
  vault action through them is refused by decide(). Exports, sharing,
  approvals, break-glass and server-side secret use are vault actions too and
  are refused the same way. After commit: e-mail to security administrators
  and the affected-credential review list with rotation tasks.

Recovery (recover())
  Only the server console (manage.py vault_lockdown recover) plus the lockdown
  recovery code. The code is stored only as an Argon2id hash
  (VaultLockdownRecoveryCode), shown once when generated, never logged,
  audited, cached or put in a URL. The one other way (recover_in_ui, off by
  default, VaultSecuritySettings.ui_recovery_narrow): a one-user or
  selected-credentials lockdown lifted on the web by a vault security
  administrator other than its activator (and never the locked user), with
  identity confirmation and typed confirmation (ARCHITECTURE §7.4); install,
  customer, classification and channel scopes stay console-only. Recovery sets recovered_at (the row is kept), bumps the
  policy and session generations again, signs the affected users out of every
  web session (accounts.session_epoch), refreshes the review list and rotation
  tasks, audits and notifies. Revoked extension tokens, cancelled or expired
  approvals and ended sessions are never restored: users sign in again and
  re-pair extensions.

Session stamps
  Every sign-in (any login path: the user_logged_in signal, vault.apps) stores
  the user's vault session generation in the session. vault.policy_state
  refuses vault access for a session whose stamp no longer matches, so a
  lockdown and its recovery end the vault use of every session in scope even
  where the web sign-out does not reach.

Nothing here reads, stores or logs a secret value.
"""
from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone

from .models_security import VaultLockdown, VaultLockdownTarget, VaultSecurityIncident

logger = logging.getLogger('vault')
degraded_logger = logging.getLogger('audit.degraded')

SESSION_STAMP_KEY = '_vault_session_generation'
REVIEW_WINDOW_DAYS = 30

SCOPES = tuple(key for key, _label in VaultLockdown.SCOPE_CHOICES)
# Scopes that need vault_security_admin install-wide (customer and credentials
# scopes need it at the customer(s) they cover).
INSTALL_WIDE_SCOPES = frozenset({'install', 'user', 'classification', 'api', 'extension', 'mobile'})
CHANNEL_SCOPE_CHANNELS = {'api': ('api',), 'extension': ('extension',), 'mobile': ('mobile',)}

# The recovery code: 30 characters from a 32-letter alphabet without 0/O/1/I/L
# = 150 bits, shown in groups of five.
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_GROUPS, CODE_GROUP_LEN = 6, 5


class LockdownError(Exception):
    """A lockdown request that cannot be carried out (message is shown to the user)."""


def confirmation_phrase(scope) -> str:
    return f'LOCK {scope}'


# --- recovery code ------------------------------------------------------------------

def _hasher():
    from argon2 import PasswordHasher, Type
    # argon2-cffi defaults (RFC 9106 low-memory profile), Argon2id.
    return PasswordHasher(type=Type.ID)


def normalize_code(code) -> str:
    return ''.join(ch for ch in str(code or '').upper() if ch.isalnum())


def generate_recovery_code() -> str:
    raw = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUPS * CODE_GROUP_LEN))
    return '-'.join(raw[i:i + CODE_GROUP_LEN] for i in range(0, len(raw), CODE_GROUP_LEN))


def recovery_code_configured(using=None) -> bool:
    from .models_lockdown import get_recovery_code_row
    row = get_recovery_code_row(using)
    return bool(row is not None and row.code_hash)


def verify_recovery_code(code, using=None) -> bool:
    """True when `code` matches the stored hash. False when no code is set,
    the code is wrong or the hash cannot be checked (fail closed)."""
    from .models_lockdown import get_recovery_code_row
    row = get_recovery_code_row(using)
    normalized = normalize_code(code)
    if row is None or not row.code_hash or not normalized:
        return False
    try:
        return bool(_hasher().verify(row.code_hash, normalized))
    except Exception:  # VerifyMismatchError, InvalidHash, ...: never a pass
        return False


def any_active_lockdown(using=None) -> bool:
    return VaultLockdown.objects.db_manager(using).filter(recovered_at__isnull=True).exists()


def set_recovery_code(*, user=None, via='console', current_code=None, replace_lost=False, request=None,
                      using=None) -> str:
    """Generate a new recovery code, store its hash and return the code (to be
    shown once). Rules:
      * while any lockdown is active the code can be replaced only with the
        current code (console), so nobody can lift a lockdown by setting a new
        code first;
      * replacing an existing code needs the current code, except on the
        console with `replace_lost` while no lockdown is active;
      * every change is audited (without the code)."""
    from audit.vault_fields import require_security_audit

    from .models_lockdown import save_recovery_code_hash
    existing = recovery_code_configured(using)
    active = any_active_lockdown(using)
    has_current = current_code is not None and verify_recovery_code(current_code, using)
    if active and not (via == 'console' and has_current):
        raise LockdownError('A lockdown is active. The recovery code can only be replaced on the server '
                            'console with the current code.')
    if existing and not has_current and not (via == 'console' and replace_lost):
        raise LockdownError('A recovery code is already set. Replacing it needs the current code'
                            + ('' if via == 'console' else ' or the server console') + '.')
    code = generate_recovery_code()
    code_hash = _hasher().hash(normalize_code(code))
    with transaction.atomic(using=using):
        row = save_recovery_code_hash(code_hash, user=user, via=via, using=using)
        require_security_audit(
            'vault_lockdown_recovery_code_set', user=user, request=request,
            object_type='vault_lockdown_recovery_code', object_id=row.pk,
            description=('Lockdown recovery code replaced' if existing else 'Lockdown recovery code set')
            + f' ({via})',
            extra={'via': via, 'version': row.version, 'replaced': existing,
                   'replaced_without_current_code': bool(existing and not has_current)})
    return code


# --- vault session stamps -----------------------------------------------------------

def stamp_session(request, user) -> None:
    """Record the user's current vault session generation in the session
    (user_logged_in receiver, every login path). A failed read leaves no stamp;
    the next vault decision stamps lazily or refuses (policy_state)."""
    session = getattr(request, 'session', None) if request is not None else None
    if session is None or user is None or not getattr(user, 'pk', None):
        return
    from .generation import PolicyStateUnavailable, session_generation
    try:
        session[SESSION_STAMP_KEY] = session_generation(user)
    except PolicyStateUnavailable:
        session.pop(SESSION_STAMP_KEY, None)


def _session_user_matches(request, user) -> bool:
    session = getattr(request, 'session', None)
    if session is None or user is None:
        return False
    try:
        return str(session.get('_auth_user_id')) == str(user.pk)
    except Exception:
        return False


def session_stamp_ok(request, user) -> bool:
    """True when the request's session may use the vault: not a session
    request (bearer channels, system jobs), or its vault stamp is current.
    A session without a stamp (signed in before 151.14) is stamped now.
    Raises PolicyStateUnavailable when the state cannot be read (decide()
    turns that into policy_unavailable)."""
    if request is None or not _session_user_matches(request, user):
        return True
    cached = getattr(request, '_vault_session_stamp_ok', None)
    if cached is not None:
        return cached
    from .generation import session_generation
    current = session_generation(user)
    session = request.session
    stamp = session.get(SESSION_STAMP_KEY)
    if stamp is None:
        session[SESSION_STAMP_KEY] = current
        ok = True
    else:
        try:
            ok = int(stamp) == current
        except (TypeError, ValueError):
            ok = False
    try:
        request._vault_session_stamp_ok = ok
    except Exception:  # pragma: no cover
        pass
    return ok


# --- scope helpers ------------------------------------------------------------------

@dataclass
class ScopeSpec:
    scope: str
    organization: object = None
    target_user: object = None
    classification: str = ''
    password_ids: tuple = ()


def _validate_spec(spec: ScopeSpec):
    from .models import Password
    if spec.scope not in SCOPES:
        raise LockdownError('Choose a lockdown scope.')
    if spec.scope == 'customer' and spec.organization is None:
        raise LockdownError('Choose the customer to lock down.')
    if spec.scope == 'user' and spec.target_user is None:
        raise LockdownError('Choose the user to lock down.')
    if spec.scope == 'classification':
        valid = {k for k, _ in Password._meta.get_field('classification').choices}
        if spec.classification not in valid:
            raise LockdownError('Choose a classification to lock down.')
    if spec.scope == 'credentials':
        ids = sorted({int(i) for i in spec.password_ids})
        if not ids:
            raise LockdownError('Select at least one credential to lock down.')
        found = set(Password.objects.filter(pk__in=ids, is_personal=False).values_list('pk', flat=True))
        if found != set(ids):
            raise LockdownError('Some selected credentials do not exist.')
        spec.password_ids = tuple(ids)
    return spec


def scope_organization_ids(spec: ScopeSpec):
    """The customers whose vault_security_admin activation needs (None = install-wide)."""
    from .models import Password
    if spec.scope == 'customer':
        return {spec.organization.pk}
    if spec.scope == 'credentials':
        return set(Password.objects.filter(pk__in=spec.password_ids).values_list('organization_id', flat=True))
    return None


def can_activate(user, spec: ScopeSpec) -> bool:
    from .policy_state import can_admin_vault_security
    if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return False
    orgs = scope_organization_ids(spec)
    if orgs is None:
        return can_admin_vault_security(user, None)
    if not orgs:
        return False
    from core.models import Organization
    return all(can_admin_vault_security(user, org) for org in Organization.objects.filter(pk__in=orgs))


def _passwords_in_scope(lockdown):
    """Queryset of non-personal credentials the lockdown covers by object
    (None for the channel scopes and the user scope, which cover access paths
    rather than credentials)."""
    from .models import Password
    qs = Password.objects.filter(is_personal=False)
    if lockdown.scope == 'install':
        return qs
    if lockdown.scope == 'customer':
        return qs.filter(organization_id=lockdown.organization_id)
    if lockdown.scope == 'credentials':
        return qs.filter(pk__in=VaultLockdownTarget.objects.filter(lockdown=lockdown).values('password_id'))
    if lockdown.scope == 'classification':
        return qs.filter(classification=lockdown.classification)
    return None


def affected_user_ids(lockdown):
    """Users whose sessions the lockdown ends (vault session generation at
    activation; web sign-out at recovery). Over-inclusion only costs a sign-in."""
    from django.contrib.auth import get_user_model

    from accounts.models import Membership, UserProfile, UserType
    User = get_user_model()
    if lockdown.scope == 'install':
        return set(User.objects.filter(is_active=True).values_list('pk', flat=True))
    if lockdown.scope == 'user':
        return {lockdown.target_user_id} if lockdown.target_user_id else set()
    if lockdown.scope == 'customer':
        ids = set(Membership.objects.filter(organization_id=lockdown.organization_id, is_active=True)
                  .values_list('user_id', flat=True))
        ids |= set(UserProfile.objects.filter(user_type=UserType.STAFF, user__is_active=True)
                   .values_list('user_id', flat=True))
        ids |= set(User.objects.filter(is_superuser=True, is_active=True).values_list('pk', flat=True))
        return ids
    # credentials / classification / channel scopes: whoever disclosed in scope recently.
    since = lockdown.activated_at - timedelta(days=REVIEW_WINDOW_DAYS)
    rows = _disclosure_rows(lockdown, since, lockdown.recovered_at or timezone.now())
    return {uid for uid in rows.values_list('user_id', flat=True).distinct() if uid}


# --- side effects -------------------------------------------------------------------

def _revoke_extension_tokens(lockdown) -> int:
    from .models import WebExtensionAuthToken
    qs = WebExtensionAuthToken.objects.filter(revoked_at__isnull=True)
    if lockdown.scope in ('install', 'extension'):
        pass
    elif lockdown.scope == 'user':
        qs = qs.filter(user_id=lockdown.target_user_id)
    elif lockdown.scope == 'customer':
        qs = qs.filter(organization_id=lockdown.organization_id)
    else:
        return 0
    return qs.update(revoked_at=timezone.now(), revoked_reason=f'lockdown:{lockdown.pk}'[:40])


def _end_approvals(lockdown) -> dict:
    """Cancel pending reveal requests and expire approved, unused ones in scope."""
    from .models import VaultRevealRequest
    qs = VaultRevealRequest.objects.all()
    if lockdown.scope == 'install':
        pass
    elif lockdown.scope == 'user':
        qs = qs.filter(requester_id=lockdown.target_user_id)
    else:
        passwords = _passwords_in_scope(lockdown)
        if passwords is None:
            return {'cancelled': 0, 'expired': 0}
        qs = qs.filter(password_id__in=passwords.values('pk'))
    now = timezone.now()
    cancelled = qs.filter(status='pending').update(
        status='cancelled', decided_at=now, decision_notes=f'Cancelled by vault lockdown {lockdown.pk}')
    expired = (qs.filter(status='approved', revealed_at__isnull=True)
               .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
               .update(status='expired', expires_at=now))
    return {'cancelled': cancelled, 'expired': expired}


def _bump_sessions(lockdown, user_ids=None) -> int:
    """End the vault session stamps in scope. Returns how many counters moved."""
    from .generation import bump_session_generation
    if lockdown.scope == 'install':
        bump_session_generation('install')
        return 1
    if lockdown.scope == 'customer':
        bump_session_generation('organization', lockdown.organization_id)
    ids = affected_user_ids(lockdown) if user_ids is None else user_ids
    for uid in sorted(ids):
        bump_session_generation('user', uid)
    return len(ids) + (1 if lockdown.scope == 'customer' else 0)


def _scope_text(lockdown) -> str:
    label = dict(VaultLockdown.SCOPE_CHOICES).get(lockdown.scope, lockdown.scope)
    if lockdown.scope == 'customer':
        return f'{label}: customer #{lockdown.organization_id}'
    if lockdown.scope == 'user':
        return f'{label}: user #{lockdown.target_user_id}'
    if lockdown.scope == 'classification':
        return f'{label}: {lockdown.classification}'
    if lockdown.scope == 'credentials':
        return f'{label}: {VaultLockdownTarget.objects.filter(lockdown=lockdown).count()} credential(s)'
    return label


def activate(spec: ScopeSpec, *, actor=None, reason='', request=None, via='ui', actor_label=''):
    """Activate a lockdown. Callers check the permission, step-up and typed
    confirmation (views_lockdown) or console access (the command) first.
    Returns the VaultLockdown. Raises LockdownError, or AuditUnavailable when
    the audit row cannot be written (UI: nothing is activated)."""
    from audit.guard import AuditUnavailable
    from audit.vault_fields import require_security_audit

    from .generation import read_policy_generation
    spec = _validate_spec(spec)
    reason = (reason or '').strip()
    if len(reason) < 10:
        raise LockdownError('Give a reason of at least 10 characters.')
    if not recovery_code_configured():
        raise LockdownError('Set the lockdown recovery code first: a lockdown can only be recovered on the '
                            'server console with it.')
    effects = {}
    with transaction.atomic():
        lockdown = VaultLockdown.objects.create(
            scope=spec.scope, organization=spec.organization if spec.scope == 'customer' else None,
            target_user=spec.target_user if spec.scope == 'user' else None,
            classification=spec.classification if spec.scope == 'classification' else '',
            reason=reason[:2000], activated_by=actor if getattr(actor, 'pk', None) else None)
        if spec.scope == 'credentials':
            VaultLockdownTarget.objects.bulk_create(
                [VaultLockdownTarget(lockdown=lockdown, password_id=pid) for pid in spec.password_ids])
            # bulk_create sends no post_save: bump once more so the targets are in the snapshot.
            from .generation import bump_policy_generation
            bump_policy_generation()
        lockdown.activation_generation = read_policy_generation()
        effects['extension_tokens_revoked'] = _revoke_extension_tokens(lockdown)
        effects.update(_end_approvals(lockdown))
        effects['session_counters_bumped'] = _bump_sessions(lockdown)
        incident, _created = VaultSecurityIncident.record(
            f'lockdown:{lockdown.pk}', rule_key='emergency_lockdown', severity='critical',
            actor_id=getattr(actor, 'pk', None), source=via,
            organization=spec.organization if spec.scope == 'customer' else None,
            summary=f'Emergency vault lockdown activated ({_scope_text(lockdown)}). Reason: {reason[:500]}',
            lockdown=lockdown)
        lockdown.incident = incident
        lockdown.save(update_fields=['activation_generation', 'incident'])
        extra = {'lockdown_id': lockdown.pk, 'scope': lockdown.scope, 'via': via,
                 'organization_id': lockdown.organization_id, 'target_user_id': lockdown.target_user_id,
                 'classification': lockdown.classification, 'password_ids': list(spec.password_ids)[:500],
                 'effects': effects, 'actor_label': actor_label[:100]}
        try:
            require_security_audit(
                'vault_lockdown_activated', user=actor if getattr(actor, 'pk', None) else None, request=request,
                object_type='vault_lockdown', object_id=lockdown.pk, object_repr=f'lockdown {lockdown.pk}',
                organization=lockdown.organization if lockdown.scope == 'customer' else None, action='create',
                description=f'Emergency vault lockdown activated ({_scope_text(lockdown)})', extra=extra)
        except AuditUnavailable:
            if via != 'console':
                raise
            # The console keeps working when the audit system is down (ARCHITECTURE §7.2).
            degraded_logger.error('Vault lockdown %s activated from the console without an audit row '
                                  '(audit unavailable); scope %s', lockdown.pk, lockdown.scope)
    lockdown._effects = effects
    transaction.on_commit(lambda: _after_activation(lockdown.pk))
    return lockdown


def _after_activation(lockdown_id):
    lockdown = VaultLockdown.objects.filter(pk=lockdown_id).first()
    if lockdown is None:
        return
    try:
        build_rotation_tasks(lockdown)
    except Exception:
        logger.exception('Building the review list of vault lockdown %s failed', lockdown_id)
    notify(lockdown, 'activated')


def recover(lockdown_id, code, *, operator_label='', via='console'):
    """Lift a lockdown. Console only (the command passes via='console'); the
    recovery code is required and checked against its Argon2id hash. Returns
    the lockdown. Raises LockdownError on any refusal (audited)."""
    from audit.guard import audit_or_report

    from .keystore import KeystoreError, refuse_outside_console
    if via != 'console':
        raise LockdownError('A lockdown can only be recovered on the server console.')
    try:
        refuse_outside_console()  # never from inside a web worker (a view calling this)
    except KeystoreError:
        raise LockdownError('A lockdown can only be recovered on the server console, not inside the web server.')
    lockdown = VaultLockdown.objects.filter(pk=lockdown_id).first()
    if lockdown is None:
        raise LockdownError(f'No lockdown {lockdown_id}.')
    if lockdown.recovered_at is not None:
        raise LockdownError(f'Lockdown {lockdown_id} was already recovered.')
    if not verify_recovery_code(code):
        audit_or_report('vault_lockdown_recovery_refused', user=None, action='update',
                        object_type='vault_lockdown', object_id=lockdown.pk, object_repr=f'lockdown {lockdown.pk}',
                        description='Vault lockdown recovery refused: wrong or missing recovery code',
                        extra_data={'event_class': 'vault', 'lockdown_id': lockdown.pk, 'via': via,
                                    'operator': operator_label[:100]},
                        success=False)
        raise LockdownError('The recovery code is not correct.')
    return _apply_recovery(lockdown, method='console', operator_label=operator_label, via=via)


def _note_recovery(lockdown, author, where, signed_out, reason):
    from .models_security import VaultIncidentNote
    VaultIncidentNote.objects.create(
        incident_id=lockdown.incident_id, author=author,
        body=f'Lockdown {lockdown.pk} recovered {where}. Revoked tokens, approvals and '
             f'sessions were not restored; {signed_out} user(s) must sign in again.'
             + (f' Reason: {reason[:500]}' if reason else ''))


def _apply_recovery(lockdown, *, method, operator_label='', via='console', actor=None, request=None,
                    reason=''):
    """Lift `lockdown` (console or web recovery, already authorised). One
    transaction: recovered fields, policy and session generations, sign-out
    of the affected users, incident note and the durable audit row (no
    audit, no recovery)."""
    from audit.vault_fields import require_security_audit

    from .generation import bump_policy_generation
    now = timezone.now()
    where = 'on the server console' if method == 'console' else 'on the web by a second administrator'
    actor_row = actor if getattr(actor, 'pk', None) else None
    with transaction.atomic():
        updated = VaultLockdown.objects.filter(pk=lockdown.pk, recovered_at__isnull=True).update(
            recovered_at=now, recovery_method=method, recovered_by=actor_row)
        if not updated:
            raise LockdownError(f'Lockdown {lockdown.pk} was already recovered.')
        lockdown.refresh_from_db()
        bump_policy_generation()  # update() sends no post_save
        user_ids = affected_user_ids(lockdown)
        counters = _bump_sessions(lockdown, user_ids)
        from accounts import session_epoch
        signed_out = session_epoch.bump_many(user_ids, when=now) if user_ids else 0
        if lockdown.incident_id:
            _note_recovery(lockdown, actor_row, where, signed_out, reason)
        require_security_audit(
            'vault_lockdown_recovered', user=actor_row, request=request,
            object_type='vault_lockdown', object_id=lockdown.pk,
            object_repr=f'lockdown {lockdown.pk}',
            organization=lockdown.organization if lockdown.scope == 'customer' else None, action='update',
            description=f'Emergency vault lockdown recovered {where} ({_scope_text(lockdown)})',
            extra={'lockdown_id': lockdown.pk, 'scope': lockdown.scope, 'via': via, 'method': method,
                   'operator': operator_label[:100], 'users_signed_out': signed_out,
                   'session_counters_bumped': counters, 'reason': (reason or '')[:500],
                   'activated_by_id': lockdown.activated_by_id})
    build_rotation_tasks(lockdown)
    label = operator_label or getattr(actor, 'username', '')
    transaction.on_commit(lambda: notify(lockdown, 'recovered'))
    transaction.on_commit(lambda: report_emergency_access(lockdown, 'lockdown_recovery', label, actor=actor))
    return lockdown


# --- web recovery of narrow scopes (151.14, ARCHITECTURE §7.4) ------------------------

UI_RECOVERY_SCOPES = frozenset({'user', 'credentials'})


def ui_recovery_enabled() -> bool:
    from .models_security import VaultSecuritySettings
    return bool(VaultSecuritySettings.get_solo().ui_recovery_narrow)


def ui_recovery_refusal(lockdown, actor) -> str:
    """'' when `actor` may lift `lockdown` on the web, else why not."""
    return _ui_recovery_precondition(lockdown, actor) or _ui_recovery_permission(lockdown, actor)


def _ui_recovery_precondition(lockdown, actor) -> str:
    """Setting, state, scope and second-administrator rules of ``ui_recovery_refusal``."""
    if not ui_recovery_enabled():
        return 'Web recovery is off: lockdowns are recovered on the server console with the recovery code.'
    if lockdown.recovered_at is not None:
        return f'Lockdown {lockdown.pk} was already recovered.'
    if lockdown.scope not in UI_RECOVERY_SCOPES:
        return ('Whole-install, customer, classification and channel lockdowns can only be recovered on the '
                'server console with the recovery code.')
    if not getattr(actor, 'pk', None) or not getattr(actor, 'is_active', False):
        return 'Sign in first.'
    if lockdown.activated_by_id is None or lockdown.activated_by_id == actor.pk:
        return ('A lockdown is lifted on the web only by a vault security administrator other than the one who '
                'activated it (console activations: console recovery only).')
    if lockdown.scope == 'user' and lockdown.target_user_id == actor.pk:
        return 'You cannot lift a lockdown of your own account.'
    return ''


def _ui_recovery_permission(lockdown, actor) -> str:
    """Permission rule of ``ui_recovery_refusal``: install-wide, or at every customer of the credentials."""
    from .policy_state import can_admin_vault_security
    if lockdown.scope == 'user':
        if not can_admin_vault_security(actor, None):
            return 'Lifting a user lockdown needs the vault security administrator permission install-wide.'
    else:
        from .models import Password
        orgs = set(Password.objects.filter(
            pk__in=VaultLockdownTarget.objects.filter(lockdown=lockdown).values('password_id'))
            .values_list('organization_id', flat=True))
        if not can_admin_vault_security(actor, None) and not (
                orgs and all(can_admin_vault_security(actor, o) for o in orgs)):
            return ('Lifting this lockdown needs the vault security administrator permission at every customer '
                    'its credentials belong to.')
    return ''


def recovery_confirmation_phrase(lockdown) -> str:
    return f'RECOVER {lockdown.pk}'


def recover_in_ui(lockdown_id, *, actor, request=None, reason=''):
    """Lift a user or selected-credentials lockdown from the web. The view
    checks the identity confirmation and typed phrase first; this re-checks
    every rule (setting on, narrow scope, a second administrator, the
    permission for the whole scope) and audits refusals."""
    from audit.guard import audit_or_report
    lockdown = VaultLockdown.objects.filter(pk=lockdown_id).first()
    if lockdown is None:
        raise LockdownError(f'No lockdown {lockdown_id}.')
    reason = (reason or '').strip()
    refusal = ui_recovery_refusal(lockdown, actor)
    if not refusal and len(reason) < 10:
        refusal = 'Give a reason of at least 10 characters.'
    if refusal:
        audit_or_report('vault_lockdown_recovery_refused', user=actor if getattr(actor, 'pk', None) else None,
                        request=request, action='update', object_type='vault_lockdown', object_id=lockdown.pk,
                        object_repr=f'lockdown {lockdown.pk}',
                        description=f'Vault lockdown web recovery refused: {refusal[:200]}',
                        extra_data={'event_class': 'vault', 'lockdown_id': lockdown.pk, 'via': 'ui'},
                        success=False)
        raise LockdownError(refusal)
    return _apply_recovery(lockdown, method='ui', via='ui', actor=actor, request=request, reason=reason,
                           operator_label=getattr(actor, 'username', ''))


def report_emergency_access(lockdown, kind, operator_label='', actor=None):
    """Record a lockdown recovery as emergency access for suspicious-access
    detection (151.13): always an incident and an immediate notification.
    Called after the recovery commits; the recovery is already audited
    (vault_lockdown_recovered). Console recoveries have no signed-in user, so
    the incident carries no user. Never raises."""
    try:
        from .detection import emergency_access
        return emergency_access(user=actor, kind=kind,
                                organization=getattr(lockdown, 'organization_id', None),
                                reference=f'lockdown:{lockdown.pk}:{kind}')
    except Exception:  # pragma: no cover - detection never blocks a recovery
        logger.exception('vault lockdown: emergency access report failed for lockdown %s', getattr(lockdown, 'pk', None))
        return None


# --- review list and rotation tasks -------------------------------------------------

PASSWORD_OBJECT_TYPES = ('password', 'vault.Password')


def _disclosure_rows(lockdown, since, until):
    """Audit rows of successful credential disclosures in scope and window."""
    from audit.models import AuditLog
    qs = AuditLog.objects.filter(timestamp__gte=since, timestamp__lte=until, success=True,
                                 object_type__in=PASSWORD_OBJECT_TYPES, object_id__isnull=False)
    qs = qs.filter(Q(extra_data__operation='credential_disclosure') | Q(action='reveal'))
    passwords = _passwords_in_scope(lockdown)
    if lockdown.scope == 'customer':
        qs = qs.filter(organization_id=lockdown.organization_id)
    elif passwords is not None and lockdown.scope != 'install':
        qs = qs.filter(object_id__in=passwords.values('pk'))
    elif lockdown.scope == 'user':
        qs = qs.filter(user_id=lockdown.target_user_id)
    elif lockdown.scope in CHANNEL_SCOPE_CHANNELS:
        qs = qs.filter(extra_data__channel__in=CHANNEL_SCOPE_CHANNELS[lockdown.scope])
    return qs


def review_window(lockdown):
    since = lockdown.activated_at - timedelta(days=REVIEW_WINDOW_DAYS)
    until = lockdown.recovered_at or timezone.now()
    return since, until


def review_list(lockdown, limit=500):
    """Credentials in scope disclosed in the 30 days before activation (and
    until recovery): [{password_id, count, last, users: [(user_id, username, count, last)]}]."""
    since, until = review_window(lockdown)
    rows = _disclosure_rows(lockdown, since, until)
    per_password = list(rows.values('object_id').annotate(n=Count('id'), last=Max('timestamp'))
                        .order_by('-last')[:limit])
    ids = [r['object_id'] for r in per_password]
    per_user = {}
    for r in (rows.filter(object_id__in=ids).values('object_id', 'user_id', 'username')
              .annotate(n=Count('id'), last=Max('timestamp')).order_by('-last')):
        per_user.setdefault(r['object_id'], []).append(
            {'user_id': r['user_id'], 'username': r['username'], 'count': r['n'], 'last': r['last']})
    return [{'password_id': r['object_id'], 'count': r['n'], 'last': r['last'],
             'users': per_user.get(r['object_id'], [])} for r in per_password]


def build_rotation_tasks(lockdown) -> int:
    """Create (or refresh the counts of) one rotation task per credential on
    the review list. Idempotent; never changes a task's status. Returns how
    many tasks were created."""
    from .models import Password
    from .models_lockdown import VaultRotationTask
    items = review_list(lockdown, limit=5000)
    if not items:
        return 0
    orgs = dict(Password.objects.filter(pk__in=[i['password_id'] for i in items])
                .values_list('pk', 'organization_id'))
    existing = set(VaultRotationTask.objects.filter(lockdown=lockdown).values_list('password_id', flat=True))
    new = [VaultRotationTask(lockdown=lockdown, password_id=i['password_id'],
                             organization_id=orgs.get(i['password_id']), disclosure_count=i['count'],
                             last_disclosed_at=i['last'])
           for i in items if i['password_id'] in orgs and i['password_id'] not in existing]
    with transaction.atomic():
        VaultRotationTask.objects.bulk_create(new, ignore_conflicts=True)
        for i in items:
            if i['password_id'] in existing:
                VaultRotationTask.objects.filter(lockdown=lockdown, password_id=i['password_id']).update(
                    disclosure_count=i['count'], last_disclosed_at=i['last'])
    return len(new)


# --- notifications ------------------------------------------------------------------

def security_admin_emails():
    """Active users holding vault_security_admin install-wide; superusers when none."""
    from django.contrib.auth import get_user_model

    from accounts.models import UserProfile, UserType

    from .policy_state import can_admin_vault_security
    User = get_user_model()
    staff_ids = UserProfile.objects.filter(user_type=UserType.STAFF).values('user_id')
    candidates = User.objects.filter(is_active=True).filter(Q(is_superuser=True) | Q(pk__in=staff_ids)) \
        .exclude(email='')
    emails = sorted({u.email for u in candidates if can_admin_vault_security(u, None)})
    if not emails:
        emails = sorted(set(User.objects.filter(is_active=True, is_superuser=True).exclude(email='')
                            .values_list('email', flat=True)))
    return emails


def notify(lockdown, event):
    """E-mail security administrators (no secrets, ids only). Never raises."""
    try:
        from core.mailer import brand_name, default_from_email, get_smtp_connection, site_url
        from core.models import SystemSetting
        settings = SystemSetting.get_settings()
        if not settings.smtp_enabled or not settings.smtp_host:
            return
        recipients = security_admin_emails()
        if not recipients:
            return
        brand = brand_name(settings)
        base = site_url(settings)
        verb = 'activated' if event == 'activated' else 'recovered'
        subject = f'[{brand}] Emergency vault lockdown {verb}'
        lines = [f'Emergency vault lockdown {lockdown.pk} was {verb}.', '', f'Scope: {_scope_text(lockdown)}']
        if event == 'activated':
            lines += ['', 'Matching vault access is refused on every channel until it is recovered on the '
                          'server console with the lockdown recovery code.']
        else:
            lines += ['', 'Revoked extension tokens, cancelled approvals and ended sessions were not restored. '
                          'Review the affected credentials and rotate them at their source.']
        lines += ['', f'Lockdown page: {base}/vault/lockdown/{lockdown.pk}/']
        body = '\n'.join(lines)
        from_email = default_from_email(settings)
        connection = get_smtp_connection(settings)
        if connection is None:
            return

        def _send():
            from core.mailer import send_to_recipients
            try:
                send_to_recipients(connection, from_email, recipients, subject, body)
            except Exception:
                logger.warning('Vault lockdown notification could not be sent', exc_info=True)
        threading.Thread(target=_send, daemon=True).start()
    except Exception:
        logger.warning('Vault lockdown notification could not be prepared', exc_info=True)
