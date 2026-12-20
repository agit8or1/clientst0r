"""Vault security classifications and effective policy resolution (151.1, ARCHITECTURE §1.3, §4.2).

`resolve_policy(credential, organization_id)` returns the `EffectivePolicy` that
`vault.policy.decide()` enforces:

1. the built-in defaults for the credential's classification (``DEFAULTS``,
   the owner's table in ARCHITECTURE §4.2);
2. the global ``VaultClassificationPolicy`` row (organization NULL), and
3. the customer row: for a field the global row lists in ``mandatory_fields``
   the stricter of the two values wins, other fields take the customer value;
4. the credential's own overrides (``Password.policy_overrides``), always
   stricter-of, plus the legacy ``requires_reveal_approval`` flag, which is an
   ``approval_required`` override.

Existing credentials are ``standard`` (the migration default), which enables
no new check: every credential without a classification, overrides or policy
rows resolves to the Standard defaults plus its legacy approval flag, which
reproduces the pre-151.7 behaviour exactly.

151.7 (WP-06) adds on top of WP-01's table:

* ``BUILTIN_MANDATORY`` - floors of the owner's table that no row relaxes
  (Critical: no bulk export, mandatory reason);
* a per-process snapshot of the policy rows and the single-administrator
  setting keyed by the vault policy generation (one cached read per request;
  a row change bumps the generation, so it applies on the next request on
  every worker). A generation that cannot be read raises
  ``PolicyStateUnavailable`` and ``decide()`` refuses (fail closed);
* the single-administrator fallback (ARCHITECTURE §4.2);
* ``EDITABLE_FIELDS`` - the fields the policy pages and the override editor
  offer, i.e. the ones some request path enforces today;
* ``lockout_problems()`` - why a policy could not be satisfied by anybody, so
  a credential is never classified into a state nobody can open.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, fields, replace

STANDARD = 'standard'
SENSITIVE = 'sensitive'
PRIVILEGED = 'privileged'
CRITICAL = 'critical'
CLASSIFICATIONS = (STANDARD, SENSITIVE, PRIVILEGED, CRITICAL)

# "Stricter" per field type (ARCHITECTURE §1.3).
REQUIREMENT_FIELDS = frozenset({
    'mfa_required', 'approval_required', 'reason_required', 'ticket_required', 'hardware_key_required',
    'notify_on_access', 'notify_admins', 'host_proof_default', 'single_use_authorization',
    'require_approval_outside_hours',
})
ALLOWANCE_FIELDS = frozenset({
    'api_allowed', 'extension_allowed', 'mobile_allowed', 'portal_allowed', 'export_allowed',
    'bulk_export_allowed', 'break_glass_allowed', 'offline_cache_allowed', 'server_use_allowed',
})
# Smaller wins; None means "no window" (the least strict value), 0 means every time.
WINDOW_FIELDS = frozenset({'fresh_auth_seconds', 'auto_lock_seconds', 'approval_ttl_seconds'})
COUNT_FIELDS = frozenset({'approvers_required'})


@dataclass(frozen=True)
class EffectivePolicy:
    classification: str = STANDARD
    mfa_required: bool = False
    approval_required: bool = False
    approvers_required: int = 0
    reason_required: bool = False
    ticket_required: bool = False
    hardware_key_required: bool = False
    notify_on_access: bool = False
    notify_admins: bool = False
    host_proof_default: bool = False
    single_use_authorization: bool = False
    require_approval_outside_hours: bool = False
    api_allowed: bool = True
    extension_allowed: bool = True
    mobile_allowed: bool = True
    portal_allowed: bool = True
    export_allowed: bool = True
    bulk_export_allowed: bool = True
    break_glass_allowed: bool = True
    offline_cache_allowed: bool = True
    server_use_allowed: bool = True
    fresh_auth_seconds: int | None = None
    auto_lock_seconds: int | None = 900
    approval_ttl_seconds: int | None = None
    # Single-administrator fallback (derived from VaultSecuritySettings, never
    # settable by a row or an override): one approval with a mandatory reason;
    # the approval engine may let the requester approve after this delay.
    single_admin_fallback: bool = False
    self_approval_delay_seconds: int | None = None
    # Where the values came from, for the UI and the audit row (never secrets).
    sources: tuple = field(default=('default',), compare=False)

    def as_dict(self):
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != 'sources'}


_DERIVED_FIELDS = ('classification', 'sources', 'single_admin_fallback', 'self_approval_delay_seconds')
POLICY_FIELDS = tuple(f.name for f in fields(EffectivePolicy) if f.name not in _DERIVED_FIELDS)

# ARCHITECTURE §4.2, the owner's default table.
DEFAULTS = {
    STANDARD: EffectivePolicy(classification=STANDARD),
    SENSITIVE: EffectivePolicy(
        classification=SENSITIVE, auto_lock_seconds=300, mfa_required=True, fresh_auth_seconds=300,
        bulk_export_allowed=False),
    PRIVILEGED: EffectivePolicy(
        classification=PRIVILEGED, auto_lock_seconds=60, mfa_required=True, fresh_auth_seconds=60,
        bulk_export_allowed=False, export_allowed=False, api_allowed=False, host_proof_default=True,
        notify_on_access=True),
    CRITICAL: EffectivePolicy(
        classification=CRITICAL, auto_lock_seconds=60, mfa_required=True, fresh_auth_seconds=0,
        bulk_export_allowed=False, export_allowed=False, api_allowed=False, host_proof_default=True,
        notify_on_access=True, notify_admins=True, single_use_authorization=True,
        approval_required=True, approvers_required=2, reason_required=True, break_glass_allowed=False,
        server_use_allowed=False),
}


LABELS = {STANDARD: 'Standard', SENSITIVE: 'Sensitive', PRIVILEGED: 'Privileged', CRITICAL: 'Critical'}
RANK = {STANDARD: 0, SENSITIVE: 1, PRIVILEGED: 2, CRITICAL: 3}

# Floors of the owner's table ("no bulk exports", "mandatory access reason")
# that neither the global row, a customer row nor a credential relaxes.
BUILTIN_MANDATORY = {
    CRITICAL: frozenset({'bulk_export_allowed', 'reason_required'}),
}

SINGLE_ADMIN_SELF_APPROVAL_DELAY = 15 * 60

# Fields the policy pages and the override editor offer: the ones a request
# path enforces today (vault.policy.decide() steps 4, 8 and 9, reached by the
# REST API, extension and portal gates and by every disclose() of a
# classified entry). The other fields of the table are kept in DEFAULTS and
# resolved for the packages that enforce them (approvals, notifications,
# exports, hardware keys, host-proof) and become editable when they land.
EDITABLE_FIELDS = (
    'mfa_required', 'fresh_auth_seconds',
    'api_allowed', 'extension_allowed', 'mobile_allowed', 'portal_allowed',
)
FIELD_LABELS = {
    'mfa_required': 'Second factor required for the session',
    'fresh_auth_seconds': 'Re-confirm identity before each reveal within',
    'api_allowed': 'Reveal through the REST API',
    'extension_allowed': 'Reveal through the browser extension',
    'mobile_allowed': 'Reveal through the mobile app',
    'portal_allowed': 'Reveal in the customer portal',
}
# Choices for the window field: None = no window, 0 = every reveal.
FRESH_AUTH_CHOICES = ((None, 'Not required'), (900, '15 minutes'), (300, '5 minutes'), (60, '1 minute'),
                      (0, 'Every reveal'))

# Factors a request path can satisfy today. lockout_problems() refuses a
# policy that needs one that is not available, so a credential is never
# classified into a state nobody can open. The packages that add each factor
# set it to True: reason/ticket prompts on every reveal path (WP-02a/b),
# approvals requested for policy-required approval and two-person approval
# (WP-08), approved hardware keys (WP-07).
FACTOR_AVAILABLE = {
    # 151.7: the web vault prompts for both on every reveal path (password,
    # license key, secure notes, TOTP code, QR code, attachments) and sends
    # them with the retry (vault.reveal_context). Channels without a prompt
    # (portal, mobile, extension, REST) refuse with reason_required /
    # ticket_required, so such an entry stays openable in the web vault.
    'reason': True,
    'ticket': True,
    'policy_approval': True,       # 151.12: vault.approvals (request for any approval-required policy)
    'two_person_approval': True,   # 151.12: VaultApprovalDecision counting
    'hardware_key': True,          # 151.11 (WP-07): accounts.hardware_keys
}
FACTOR_LABELS = {
    'reason': 'an access reason prompt on the reveal paths',
    'ticket': 'a ticket prompt on the reveal paths',
    'policy_approval': 'approval requests for approval required by classification',
    'two_person_approval': 'two-person approval',
    'hardware_key': 'approved hardware security keys',
}


def stricter(name, a, b):
    """The stricter of two values of policy field `name`."""
    if name in REQUIREMENT_FIELDS:
        return bool(a) or bool(b)
    if name in ALLOWANCE_FIELDS:
        return bool(a) and bool(b)
    if name in WINDOW_FIELDS:
        if a is None:
            return b
        if b is None:
            return a
        return min(int(a), int(b))
    if name in COUNT_FIELDS:
        return max(int(a or 0), int(b or 0))
    raise KeyError(name)


def _clean(settings):
    """Known fields only, from a stored JSON object; anything else is ignored."""
    if not isinstance(settings, dict):
        return {}
    return {k: v for k, v in settings.items() if k in POLICY_FIELDS}


def _apply_stricter(policy, overrides, source):
    overrides = _clean(overrides)
    if not overrides:
        return policy
    values = {k: stricter(k, getattr(policy, k), v) for k, v in overrides.items()}
    return replace(policy, sources=policy.sources + (source,), **values)


def _apply_customer(policy, settings, mandatory, source):
    settings = _clean(settings)
    if not settings:
        return policy
    mandatory = set(mandatory or ())
    values = {}
    for k, v in settings.items():
        values[k] = stricter(k, getattr(policy, k), v) if k in mandatory else v
    return replace(policy, sources=policy.sources + (source,), **values)


def classification_of(credential):
    value = getattr(credential, 'classification', None) or STANDARD
    return value if value in DEFAULTS else STANDARD


# --- policy rows: per-process snapshot keyed by the policy generation ---------------

@dataclass(frozen=True)
class _RowSnapshot:
    generation: int
    rows: dict              # (organization_id or None, classification) -> (settings, mandatory_fields)
    single_admin_mode: bool


_snapshots = {}
_snapshot_lock = threading.Lock()


def _load_rows(generation, alias):
    from .models_classification import VaultClassificationPolicy
    from .models_security import VaultSecuritySettings
    rows = {}
    for org_id, classification, settings, mandatory in (
            VaultClassificationPolicy.objects.using(alias)
            .values_list('organization_id', 'classification', 'settings', 'mandatory_fields')):
        rows[(org_id, classification)] = (settings if isinstance(settings, dict) else {},
                                          tuple(mandatory) if isinstance(mandatory, (list, tuple)) else ())
    single_admin = bool(VaultSecuritySettings.objects.using(alias).filter(pk=1, single_admin_mode=True).exists())
    return _RowSnapshot(generation, rows, single_admin)


def row_snapshot(request=None, *, using=None) -> _RowSnapshot:
    """The policy rows for the current policy generation (generation read
    first, rows after, so a snapshot is never filed under a newer generation
    than the rows it holds). Raises PolicyStateUnavailable when the
    generation cannot be read; any database error propagates (fail closed)."""
    from django.db import DEFAULT_DB_ALIAS
    from .generation import current_generation
    alias = using or DEFAULT_DB_ALIAS
    generation = current_generation(request, using=using)
    cached = _snapshots.get(alias)
    if cached is not None and cached.generation == generation:
        return cached
    # 151.4: one load per request and generation even when the process-wide
    # cache cannot be used (inside a transaction), so a decided list page
    # costs no query per row. Keyed by generation: a change committed during
    # the request (re-read fresh inside a disclosure) loads the rows again.
    memo = _request_memo(request, alias, generation)
    if memo is not None:
        return memo
    snap = _load_rows(generation, alias)
    _remember_on_request(request, alias, snap)
    from django.db import connections
    if connections[alias].in_atomic_block:
        # Rows read inside a transaction may be uncommitted (and the bump that
        # goes with them may roll back, after which a later committed change
        # reuses the same generation number): never cache them.
        return snap
    _cache_snapshot(alias, generation, snap)
    return snap


def _request_memo(request, alias, generation):
    """The snapshot this request already loaded for `alias` and `generation`, or None."""
    memo = getattr(request, '_vault_row_snapshot', None) if request is not None else None
    if memo is not None and memo[0] == alias and memo[1].generation == generation:
        return memo[1]
    return None


def _remember_on_request(request, alias, snap):
    if request is not None:
        try:
            request._vault_row_snapshot = (alias, snap)
        except AttributeError:
            pass


def _cache_snapshot(alias, generation, snap):
    """Process-wide cache; never replaces a snapshot of a newer generation."""
    with _snapshot_lock:
        current = _snapshots.get(alias)
        if current is None or current.generation <= generation:
            _snapshots[alias] = snap


def clear_row_cache():
    with _snapshot_lock:
        _snapshots.clear()


def _policy_rows(classification, organization_id, request=None):
    """((settings, mandatory) of the global row, (settings, mandatory) of the
    customer row), None for a missing row."""
    snap = row_snapshot(request)
    customer = snap.rows.get((organization_id, classification)) if organization_id else None
    return snap.rows.get((None, classification)), customer


def single_admin_mode(request=None) -> bool:
    return row_snapshot(request).single_admin_mode


def baseline_policy(classification, organization_id=None, request=None) -> EffectivePolicy:
    """Defaults + global row + customer row for `classification` (no
    credential overrides, no legacy flag, no single-admin fallback)."""
    classification = classification if classification in DEFAULTS else STANDARD
    policy = DEFAULTS[classification]
    floors = BUILTIN_MANDATORY.get(classification, frozenset())
    global_row, customer_row = _policy_rows(classification, organization_id, request)
    mandatory = set(floors)
    if global_row is not None:
        settings, row_mandatory = global_row
        mandatory |= {m for m in row_mandatory if m in POLICY_FIELDS}
        values = _clean(settings)
        # The global row replaces defaults, except the built-in floors.
        values = {k: (stricter(k, getattr(policy, k), v) if k in floors else v) for k, v in values.items()}
        if values:
            policy = replace(policy, sources=policy.sources + ('global',), **values)
    if customer_row is not None:
        policy = _apply_customer(policy, customer_row[0], mandatory, 'customer')
    return policy


def mandatory_fields_for(classification, request=None) -> frozenset:
    """Fields a customer row cannot relax for `classification`."""
    global_row, _ = _policy_rows(classification, None, request)
    row = {m for m in (global_row[1] if global_row else ()) if m in POLICY_FIELDS}
    return frozenset(row) | BUILTIN_MANDATORY.get(classification, frozenset())


def _single_admin_fallback(policy):
    if policy.approvers_required < 2:
        return policy
    return replace(policy, approvers_required=1, approval_required=True, reason_required=True,
                   notify_admins=True, single_admin_fallback=True,
                   self_approval_delay_seconds=SINGLE_ADMIN_SELF_APPROVAL_DELAY,
                   sources=policy.sources + ('single_admin',))


def resolve_policy(credential, organization_id=None, request=None) -> EffectivePolicy:
    """The effective policy for `credential` (a Password, PersonalVault or None).

    `organization_id` is used only when there is no credential (create, export);
    a credential always resolves against its own customer. `request` lets the
    policy generation be read once per request."""
    classification = classification_of(credential) if credential is not None else STANDARD
    org_id = getattr(credential, 'organization_id', None) if credential is not None else organization_id
    policy = baseline_policy(classification, org_id, request)
    if credential is not None:
        policy = _apply_stricter(policy, getattr(credential, 'policy_overrides', None), 'credential')
        if getattr(credential, 'requires_reveal_approval', False) and not policy.approval_required:
            policy = replace(policy, approval_required=True, sources=policy.sources + ('legacy_approval',))
    if single_admin_mode(request):
        policy = _single_admin_fallback(policy)
    return policy


def is_baseline(credential) -> bool:
    """True when `credential` has nothing that could add a check beyond the
    pre-151.7 behaviour: Standard, no overrides. (Policy rows for Standard are
    checked by the caller through resolve_policy.)"""
    return classification_of(credential) == STANDARD and not _clean(getattr(credential, 'policy_overrides', None))


def classification_label(value) -> str:
    return LABELS.get(value, LABELS[STANDARD])


# --- overrides: stricter-only ------------------------------------------------------

def normalise_overrides(values) -> dict:
    """Clean an override mapping to EDITABLE_FIELDS with the right types, keeping
    only values that add a restriction (True requirement, False allowance, a
    window). Raises ValueError for a value of the wrong type."""
    out = {}
    for name, value in (values or {}).items():
        if name not in EDITABLE_FIELDS:
            continue
        if name in WINDOW_FIELDS:
            if value in (None, ''):
                continue
            seconds = int(value)
            if seconds < 0:
                raise ValueError(name)
            out[name] = seconds
        elif name in REQUIREMENT_FIELDS:
            if value is True:
                out[name] = True
        elif name in ALLOWANCE_FIELDS:
            if value is False:
                out[name] = False
    return out


def relaxes(old_overrides, new_overrides) -> list:
    """The override fields `new_overrides` relaxes compared with `old_overrides`
    (a dropped requirement, a re-allowed channel, a longer window)."""
    old, new = _clean(old_overrides), _clean(new_overrides)
    out = []
    for name, value in old.items():
        if name not in new:
            out.append(name)
            continue
        if stricter(name, value, new[name]) != new[name]:
            out.append(name)
    return sorted(out)


def is_lowering(old_classification, new_classification) -> bool:
    return RANK.get(new_classification, 0) < RANK.get(old_classification, 0)


# --- can anybody satisfy it? ---------------------------------------------------------

def _users_with_second_factor():
    ids = set()
    from django_otp.plugins.otp_totp.models import TOTPDevice
    ids.update(TOTPDevice.objects.filter(confirmed=True).values_list('user_id', flat=True))
    try:
        from accounts.models import PasskeyCredential
        ids.update(PasskeyCredential.objects.values_list('user_id', flat=True))
    except ImportError:  # pragma: no cover - passkeys always installed here
        pass
    return ids


def _someone_with_mfa_can_reveal(credential, organization_id):
    from django.contrib.auth import get_user_model
    from accounts.permission_utils import user_has_org_perm
    candidates = _users_with_second_factor()
    if not candidates:
        return False
    owner_id = getattr(credential, 'personal_owner_id', None) if credential is not None else None
    if credential is not None and getattr(credential, 'is_personal', False) and owner_id:
        return owner_id in candidates
    if organization_id is None:
        return False
    users = get_user_model().objects.filter(pk__in=candidates, is_active=True)
    return any(user_has_org_perm(u, organization_id, 'vault_view_password') for u in users.iterator())


def _approver_ids(organization_id):
    """Active users who may decide reveal requests for `organization_id`
    (the approver rules of vault.policy._approver_allowed)."""
    from django.contrib.auth import get_user_model
    from accounts.models import Membership
    from accounts.permission_utils import user_has_org_perm
    ids = set(get_user_model().objects.filter(is_active=True, is_superuser=True).values_list('pk', flat=True))
    ids.update(Membership.objects.filter(organization_id=organization_id, is_active=True, is_org_admin=True,
                                         user__is_active=True).values_list('user_id', flat=True))
    for u in get_user_model().objects.filter(is_active=True, is_superuser=False).exclude(pk__in=ids).iterator():
        if (user_has_org_perm(u, organization_id, 'vault_view_password')
                and user_has_org_perm(u, organization_id, 'vault_approve_reveal')):
            ids.add(u.pk)
    return ids


def _enough_approvers(credential, organization_id, required) -> bool:
    """Someone who can reveal the entry has `required` approvers other than themselves."""
    if organization_id is None or (credential is not None and getattr(credential, 'is_personal', False)):
        return False
    from django.contrib.auth import get_user_model
    from accounts.permission_utils import user_has_org_perm
    approvers = _approver_ids(organization_id)
    if len(approvers) < required:
        return False
    for u in get_user_model().objects.filter(is_active=True).iterator():
        if user_has_org_perm(u, organization_id, 'vault_view_password') and len(approvers - {u.pk}) >= required:
            return True
    return False


def _hardware_key_problem(organization_id):
    """151.11: a hardware-key requirement needs the feature on and somebody
    who can reveal here with an approved key enrolled."""
    from accounts import hardware_keys
    if not hardware_keys.enrolment_available():
        return 'It needs a hardware security key, and security keys are turned off for this installation.'
    from django.contrib.auth import get_user_model
    from accounts.permission_utils import user_has_org_perm
    from accounts.models import PasskeyCredential
    holders = (PasskeyCredential.objects.filter(revoked_at__isnull=True, confirmed=True)
               .exclude(hardware_class=PasskeyCredential.HARDWARE_UNVERIFIED).values_list('user_id', flat=True))
    for user in get_user_model().objects.filter(is_active=True, pk__in=holders).iterator():
        if hardware_keys.has_approved_key(user) and (
                organization_id is None or user_has_org_perm(user, organization_id, 'vault_view_password')):
            return ''
    return 'It needs a hardware security key, and no active user who can reveal this entry has an approved one.'


def needed_factors(policy) -> list:
    """Factors from FACTOR_AVAILABLE that `policy` needs, in a stable order."""
    needs = []
    if policy.reason_required:
        needs.append('reason')
    if policy.ticket_required:
        needs.append('ticket')
    if policy.approval_required and policy.approvers_required >= 2:
        needs.append('two_person_approval')
    if policy.hardware_key_required:
        needs.append('hardware_key')
    return needs


def lockout_problems(policy, credential=None, organization_id=None) -> list:
    """Why nobody could open a credential under `policy` (empty = fine).

    Checked before a credential is classified or its overrides change, so a
    classification never makes an entry unopenable (REQUIREMENTS Phase 4: no
    reclassification that prevents legitimate access)."""
    problems = []
    for factor in needed_factors(policy):
        if not FACTOR_AVAILABLE.get(factor, False):
            problems.append(f'It needs {FACTOR_LABELS[factor]}, which this installation does not provide yet.')
    if (policy.approval_required and not getattr(credential, 'requires_reveal_approval', False)
            and not FACTOR_AVAILABLE['policy_approval']):
        problems.append('It needs approval; turn on "Requires reveal approval" for this entry so approval '
                        'can be requested.')
    if policy.approval_required and policy.approvers_required >= 2:
        org_id = getattr(credential, 'organization_id', None) if credential is not None else organization_id
        if not _enough_approvers(credential, org_id, policy.approvers_required):
            problems.append(f'It needs approval from {policy.approvers_required} people other than the person '
                            f'revealing, and this customer does not have that many approvers. Add approvers or '
                            f'switch on single-administrator mode.')
    if policy.hardware_key_required:
        org_id = getattr(credential, 'organization_id', None) if credential is not None else organization_id
        problem = _hardware_key_problem(org_id)
        if problem:
            problems.append(problem)
    if policy.mfa_required:
        org_id = getattr(credential, 'organization_id', None) if credential is not None else organization_id
        if not _someone_with_mfa_can_reveal(credential, org_id):
            problems.append('It needs a second factor, and no active user who can reveal this entry has one '
                            'enrolled.')
    return problems


def assignable(classification, credential=None, organization_id=None, request=None) -> list:
    """lockout_problems() for moving `credential` to `classification` with its
    current overrides and legacy flag."""
    probe = credential
    if credential is not None:
        from copy import copy
        probe = copy(credential)
        probe.classification = classification
    else:
        from types import SimpleNamespace
        probe = SimpleNamespace(classification=classification, organization_id=organization_id,
                                policy_overrides={}, requires_reveal_approval=False, is_personal=False)
    return lockout_problems(resolve_policy(probe, organization_id, request), probe, organization_id)
