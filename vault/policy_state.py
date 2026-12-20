"""
Lockdown, suspension and generation state for the vault policy (151.2, WP-03).

The query functions vault.policy.decide() (WP-01) calls. Each request costs
one primary-key SELECT (the policy generation); the active lockdowns and
suspensions are a per-process snapshot keyed by that generation, reloaded
whenever another worker (or this one) changed them. Every change to a
lockdown, lockdown target, suspension or the security settings bumps the
generation (signals in vault.models_security), so it applies on the very next
request on every worker and survives restarts.

Fail closed: when the state cannot be read these functions raise
vault.generation.PolicyStateUnavailable; the caller denies with
`policy_unavailable`.

Public functions
  current_generation(request=None, fresh=False)   policy generation (int)
  policy_generation(...)                           alias of current_generation
  active_lockdowns(request=None)                   tuple[LockdownInfo]
  active_lockdowns_for(user=None, organization=None, password=None,
                       channel=None, classification=None, request=None)
                                                   lockdowns that apply
  is_locked_down(...same arguments...)             bool
  active_suspension(user, channel=None, request=None) -> SuspensionInfo | None
  is_suspended(user, channel=None, request=None)   bool
  session_generation / session_stamp_valid         re-exported from vault.generation
  can_view_vault_security(user, organization=None) vault_security_view
  can_admin_vault_security(user, organization=None) vault_security_admin

Channels: 'web', 'portal', 'api', 'graphql', 'mobile', 'extension',
'background'. Lockdown scope 'api' covers 'api' and 'graphql'; 'extension'
covers 'extension'; 'mobile' covers 'mobile'.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import FrozenSet, Optional, Tuple

from django.db import DEFAULT_DB_ALIAS
from django.utils import timezone

from .generation import (  # noqa: F401  (re-exported for the policy service)
    PolicyStateUnavailable, current_generation, session_generation, session_stamp_valid,
)

SCOPE_CHANNELS = {
    'api': frozenset({'api', 'graphql'}),
    'extension': frozenset({'extension'}),
    'mobile': frozenset({'mobile'}),
}


@dataclass(frozen=True)
class LockdownInfo:
    id: int
    scope: str
    organization_id: Optional[int]
    target_user_id: Optional[int]
    classification: str
    password_ids: FrozenSet[int]
    activation_generation: int
    activated_at: object

    def applies(self, *, user_id=None, organization_id=None, password_id=None, channel=None,
                classification=None) -> bool:
        if self.scope == 'install':
            return True
        if self.scope == 'customer':
            return organization_id is not None and organization_id == self.organization_id
        if self.scope == 'user':
            return user_id is not None and user_id == self.target_user_id
        if self.scope == 'credentials':
            return password_id is not None and password_id in self.password_ids
        if self.scope == 'classification':
            return bool(classification) and classification == self.classification
        if self.scope in SCOPE_CHANNELS:
            return channel in SCOPE_CHANNELS[self.scope]
        return True  # an unknown scope locks everything (fail closed)


@dataclass(frozen=True)
class SuspensionInfo:
    id: int
    user_id: int
    rule_key: str
    channels: FrozenSet[str]   # empty = every channel
    expires_at: object         # None = until lifted

    def active_at(self, now) -> bool:
        return self.expires_at is None or self.expires_at > now

    def covers(self, channel) -> bool:
        return not self.channels or channel is None or channel in self.channels


@dataclass(frozen=True)
class _Snapshot:
    generation: int
    lockdowns: Tuple[LockdownInfo, ...]
    suspensions: Tuple[SuspensionInfo, ...]


_lock = threading.Lock()
_snapshots = {}  # alias -> _Snapshot


def _load(generation, alias) -> _Snapshot:
    from django.db.models import Q

    from .models_security import VaultLockdown, VaultLockdownTarget, VaultSuspension
    rows = list(VaultLockdown.objects.using(alias).filter(recovered_at__isnull=True)
                .values_list('id', 'scope', 'organization_id', 'target_user_id', 'classification',
                             'activation_generation', 'activated_at'))
    targets = {}
    cred_ids = [r[0] for r in rows if r[1] == 'credentials']
    if cred_ids:
        for lockdown_id, password_id in (VaultLockdownTarget.objects.using(alias)
                                         .filter(lockdown_id__in=cred_ids)
                                         .values_list('lockdown_id', 'password_id')):
            targets.setdefault(lockdown_id, set()).add(password_id)
    lockdowns = tuple(
        LockdownInfo(id=r[0], scope=r[1], organization_id=r[2], target_user_id=r[3], classification=r[4] or '',
                     password_ids=frozenset(targets.get(r[0], ())), activation_generation=r[5],
                     activated_at=r[6])
        for r in rows)
    now = timezone.now()
    suspensions = tuple(
        SuspensionInfo(id=s[0], user_id=s[1], rule_key=s[2], channels=frozenset(s[3] or ()), expires_at=s[4])
        for s in VaultSuspension.objects.using(alias).filter(lifted_at__isnull=True)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .values_list('id', 'user_id', 'rule_key', 'channels', 'expires_at'))
    return _Snapshot(generation, lockdowns, suspensions)


def snapshot(request=None, *, fresh=False, using=None) -> _Snapshot:
    """The active lockdowns and suspensions for the current generation.

    The generation is read first and the rows after it, so a snapshot is
    never filed under a newer generation than the rows it holds (a change
    committed in between is caught by the next request's re-read).

    Inside a transaction that changed vault security state the rows (and the
    generation) may never commit: if it rolls back, a later committed change
    can reuse the same generation number. Such a read is returned to the
    caller but never cached (151.13 fix: the earlier version tied it to the
    transaction block object, which Django reuses across calls and threads)."""
    from .generation import state_written_in_open_transaction
    alias = using or DEFAULT_DB_ALIAS
    uncommitted = state_written_in_open_transaction(alias)
    generation = current_generation(request, fresh=fresh or uncommitted, using=using)
    if not uncommitted:
        cached = _snapshots.get(alias)
        if cached is not None and cached.generation == generation:
            return cached
    try:
        snap = _load(generation, alias)
    except Exception as exc:
        raise PolicyStateUnavailable(exc.__class__.__name__) from exc
    if uncommitted:
        return snap
    with _lock:
        current = _snapshots.get(alias)
        if current is None or current.generation <= generation:
            _snapshots[alias] = snap
    return snap


def clear_snapshot_cache():
    """Drop this process's snapshots (tests)."""
    with _lock:
        _snapshots.clear()


def policy_generation(request=None, *, fresh=False, using=None) -> int:
    return current_generation(request, fresh=fresh, using=using)


def active_lockdowns(request=None, *, using=None) -> Tuple[LockdownInfo, ...]:
    return snapshot(request, using=using).lockdowns


def _id(value):
    value = getattr(value, 'pk', value)
    return int(value) if value is not None else None


def active_lockdowns_for(user=None, organization=None, password=None, channel=None, classification=None,
                         request=None, *, using=None) -> Tuple[LockdownInfo, ...]:
    """The active lockdowns that apply to this access. `password` may be a
    Password (its customer and classification are taken from it when not
    given) or a pk. `organization` is the customer being acted on."""
    if password is not None and hasattr(password, 'pk'):
        if organization is None:
            organization = getattr(password, 'organization_id', None)
        if classification is None:
            classification = getattr(password, 'classification', None)
    user_id = _id(user) if user is not None and getattr(user, 'is_authenticated', True) else None
    kwargs = dict(user_id=user_id, organization_id=_id(organization), password_id=_id(password),
                  channel=channel, classification=classification or None)
    return tuple(ld for ld in active_lockdowns(request, using=using) if ld.applies(**kwargs))


def is_locked_down(user=None, organization=None, password=None, channel=None, classification=None,
                   request=None, *, using=None) -> bool:
    return bool(active_lockdowns_for(user, organization, password, channel, classification, request,
                                     using=using))


def active_suspension(user, channel=None, request=None, *, using=None) -> Optional[SuspensionInfo]:
    """The user's active suspension covering `channel` (None = any)."""
    user_id = _id(user)
    if not user_id:
        return None
    now = timezone.now()
    for s in snapshot(request, using=using).suspensions:
        if s.user_id == user_id and s.active_at(now) and s.covers(channel):
            return s
    return None


def is_suspended(user, channel=None, request=None, *, using=None) -> bool:
    return active_suspension(user, channel, request, using=using) is not None


# --- who may see and act on vault security --------------------------------------------

def _security_perm(user, key, organization=None) -> bool:
    from accounts.permission_utils import staff_holds_at, staff_holds_everywhere
    if organization is None:
        return staff_holds_everywhere(user, key)
    return staff_holds_at(user, organization, key)


def can_view_vault_security(user, organization=None) -> bool:
    """`vault_security_view`: at the customer, or install-wide when
    organization is None (superusers, and MSP staff holding it for every
    customer). Admins can always view."""
    return (_security_perm(user, 'vault_security_view', organization)
            or _security_perm(user, 'vault_security_admin', organization))


def can_admin_vault_security(user, organization=None) -> bool:
    """`vault_security_admin`, same scoping as can_view_vault_security."""
    return _security_perm(user, 'vault_security_admin', organization)


# --- adapters for vault.policy.decide() (151.1) ----------------------------------
# decide() passes its AccessRequest. These keep the 151.1 call signatures and read
# the state above; any exception makes decide() refuse with policy_unavailable.

def _policy_password(req):
    from vault.models import Password
    cred = getattr(req, 'credential', None)
    return cred if isinstance(cred, Password) else None


def lockdowns_for_request(req):
    """Active lockdowns matching an AccessRequest (install, customer, user, credential,
    classification, channel). A personal vault entry is matched by user and channel only."""
    password = _policy_password(req)
    org = getattr(password, 'organization_id', None) if password is not None else None
    if org is None and getattr(req, 'credential', None) is None:
        org = getattr(req, 'organization_id', None)
    found = active_lockdowns_for(user=getattr(req, 'user', None), organization=org, password=password,
                                 channel=getattr(req, 'channel', None), request=getattr(req, 'request', None))
    return found or session_lockdown_for_request(req)


# 151.13: a detection suspension blocks disclosures, and the actions that let someone
# else disclose (approving a reveal request, sharing); listing, metadata, sign-in,
# approval requests and edits keep working (ARCHITECTURE section 6.3).
SUSPENDED_ACTIONS = frozenset({
    'reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code', 'totp_seed', 'copy',
    'export', 'bulk_sync', 'break_glass', 'server_use', 'hp_fetch', 'approve', 'share',
})


def suspension_for_request(req):
    user = getattr(req, 'user', None)
    if user is None:
        return None
    if getattr(req, 'action', None) not in SUSPENDED_ACTIONS:
        return None
    return active_suspension(user, channel=getattr(req, 'channel', None), request=getattr(req, 'request', None))


def hardware_key_required_for(req) -> bool:
    """A HardwareKeyRequirement rule covers this access and the install
    mode is `enforced_by_rules` (151.11, accounts.hardware_keys)."""
    from accounts.hardware_keys import required_for_request
    return required_for_request(req)


def hardware_credential_approved(user, credential_pk) -> bool:
    """The step-up's passkey still belongs to `user` and is still an approved
    hardware key (re-checked on every use: revocation applies at once)."""
    from accounts.hardware_keys import credential_approved_for
    return credential_approved_for(user, credential_pk)


def hardware_key_exempt(user) -> bool:
    """An approved, unexpired HardwareKeyExemption (lost-key recovery)."""
    from accounts.hardware_keys import exempt
    return exempt(user)


def _unknown_device_in_enforce_mode(request, user_id) -> bool:
    """The new-device rule is enforced and this request's device is not one the user has disclosed from
    (False for the user's first device)."""
    from .models_detection import MODE_ENFORCE, VaultDetectionRule, VaultKnownDevice
    required = False
    if VaultDetectionRule.objects.filter(key='new_device', enabled=True, mode=MODE_ENFORCE).exists():
        from audit.vault_fields import device_id
        device = device_id(request) or ''
        known = VaultKnownDevice.objects.filter(user_id=user_id)
        if not (device and known.filter(device_id=device).exists()):
            required = known.exists()
    return required


def new_device_step_up_required(req) -> bool:
    """151.13 enforce mode of the unrecognised-device rule: a browser session
    disclosing from a device the user has not disclosed from before must
    confirm its identity first. The first device an account is seen with is
    enrolled silently (as in monitor mode); a request without a device id is
    treated as unrecognised once the user has a known device (fail closed).
    Bearer channels are not affected (their tokens are issued from an
    authenticated session). Memoised per request."""
    if getattr(req, 'channel', None) != 'web':
        return False
    request = getattr(req, 'request', None)
    user = getattr(req, 'user', None)
    user_id = getattr(user, 'pk', None)
    if request is None or not user_id:
        return False
    memo = getattr(request, '_vault_new_device_memo', None)
    if memo is not None and memo[0] == user_id:
        return memo[1]
    required = _unknown_device_in_enforce_mode(request, user_id)
    try:
        request._vault_new_device_memo = (user_id, required)
    except Exception:  # noqa: BLE001 - an immutable request object: no memo
        pass
    return required


# --- vault session stamps (151.14, WP-10) -------------------------------------------

SESSION_ENDED = LockdownInfo(id=0, scope='session_ended', organization_id=None, target_user_id=None,
                             classification='', password_ids=frozenset(), activation_generation=0,
                             activated_at=None)


def session_lockdown_for_request(req):
    """A browser session whose vault session stamp was ended by a lockdown or
    its recovery (vault.lockdown) is refused like a lockdown until the user
    signs in again. Bearer channels and system jobs carry no session stamp."""
    request = getattr(req, 'request', None)
    if request is None:
        return ()
    from .lockdown import session_stamp_ok
    return () if session_stamp_ok(request, getattr(req, 'user', None)) else (SESSION_ENDED,)
