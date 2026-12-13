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

Steps 2 to 4 read models and fields that WP-06 adds (``classification``,
``policy_overrides``, ``VaultClassificationPolicy``). Until they exist every
credential resolves to the Standard defaults plus its legacy approval flag,
which reproduces today's behaviour exactly: Standard enables no new check.
"""
from __future__ import annotations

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
    # Where the values came from, for the UI and the audit row (never secrets).
    sources: tuple = field(default=('default',), compare=False)

    def as_dict(self):
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != 'sources'}


POLICY_FIELDS = tuple(f.name for f in fields(EffectivePolicy) if f.name not in ('classification', 'sources'))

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


def _policy_rows(classification, organization_id):
    """(global row, customer row) of VaultClassificationPolicy, or None each.

    The model arrives with WP-06; until then there are no rows."""
    try:
        from . import models as vault_models
    except Exception:  # noqa: BLE001 - app registry not ready
        return None, None
    model = getattr(vault_models, 'VaultClassificationPolicy', None)
    if model is None:
        return None, None
    from django.db.models import Q
    scope = Q(organization__isnull=True)
    if organization_id:
        scope |= Q(organization_id=organization_id)
    rows = {row.organization_id: row for row in model.objects.filter(scope, classification=classification)}
    return rows.get(None), (rows.get(organization_id) if organization_id else None)


def resolve_policy(credential, organization_id=None) -> EffectivePolicy:
    """The effective policy for `credential` (a Password, PersonalVault or None).

    `organization_id` is used only when there is no credential (create, export);
    a credential always resolves against its own customer."""
    classification = classification_of(credential) if credential is not None else STANDARD
    policy = DEFAULTS[classification]
    org_id = getattr(credential, 'organization_id', None) if credential is not None else organization_id
    global_row, customer_row = _policy_rows(classification, org_id)
    mandatory = ()
    if global_row is not None:
        mandatory = getattr(global_row, 'mandatory_fields', None) or ()
        policy = replace(policy, sources=policy.sources + ('global',),
                         **_clean(getattr(global_row, 'settings', None)))
    if customer_row is not None:
        policy = _apply_customer(policy, getattr(customer_row, 'settings', None), mandatory, 'customer')
    if credential is not None:
        policy = _apply_stricter(policy, getattr(credential, 'policy_overrides', None), 'credential')
        if getattr(credential, 'requires_reveal_approval', False) and not policy.approval_required:
            policy = replace(policy, approval_required=True, sources=policy.sources + ('legacy_approval',))
    return policy
