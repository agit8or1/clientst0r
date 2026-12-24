"""Vault access for the bearer and API channels (151.5, WP-02b).

The REST API, GraphQL, the mobile API and the browser-extension API ask
``vault.policy.decide()`` through these helpers, so each path gets the same
identity, lockdown, reach, channel-policy, suspension, approval, access-rule,
MFA, step-up, hardware-key and reason/ticket checks as the web app, and the
same stable refusal codes (``vault.permissions.CODE_*``).

Nothing here decrypts. Refusals are audited with ``vault.policy.audit_denial``
(non-durable, rate-limited per actor); metadata reads with ``audit_metadata``
(non-durable: a metadata read continues when its audit row cannot be written,
and the failure is reported, 117.10).
"""
from __future__ import annotations

import logging

from .policy import AccessRequest, audit_denial, decide
from django.utils import timezone

logger = logging.getLogger('vault')

# A stable code added in 151.5 (never renamed): an API key whose resource scope
# gives the vault read-only access may not reveal secrets (INVENTORY G-06).
CODE_API_SCOPE_WRITE_REQUIRED = 'api_scope_write_required'
API_SCOPE_MESSAGE = ("This API key has read-only access to the Password vault. Revealing a password, "
                     "license key or one-time code needs 'write' access to the Password vault: an "
                     "administrator can change the key's access under Settings, API keys "
                     "(the key itself keeps working).")


def check(request, channel, action, credential=None, *, organization_id=None,
          target_organization_id=None, reason='', ticket_id=None, audit=True):
    """(AccessRequest, Decision) for `action` on `credential` through `channel`.
    A refusal is audited unless `audit` is False."""
    access = AccessRequest(user=request.user, request=request, channel=channel, action=action,
                           credential=credential, organization_id=organization_id,
                           target_organization_id=target_organization_id, reason=reason or '',
                           ticket_id=ticket_id)
    decision = decide(access)
    if not decision.allowed and audit:
        audit_denial(access, decision)
    return access, decision


def refusal(decision):
    from .permissions import RevealDenied
    return RevealDenied.from_decision(decision)


def refusal_body(decision, password=None, message_key='error', user=None):
    """The JSON body for a refused decision (`code` always present)."""
    from .permissions import denial_body
    return denial_body(refusal(decision), password, message_key=message_key, user=user)


def listable_org_ids(request, channel, org_ids):
    """The customers among `org_ids` whose entries `request.user` may list
    through `channel` now (decide(action='list'): lockdown, suspension,
    identity and `vault_view`)."""
    allowed = set()
    for org_id in sorted({o for o in org_ids if o is not None}):
        _, decision = check(request, channel, 'list', organization_id=org_id, audit=False)
        if decision.allowed:
            allowed.add(org_id)
    return allowed


def filter_listable(request, channel, queryset):
    """`queryset` (Password rows already narrowed to what the user may see)
    without the rows decide(action='list') refuses now. Shared rows are decided
    per customer; the caller's own personal rows per row (owner only)."""
    from django.db.models import Q
    shared_orgs = (queryset.filter(is_personal=False).order_by()
                   .values_list('organization_id', flat=True).distinct())
    allowed_orgs = listable_org_ids(request, channel, list(shared_orgs))
    personal_ok = []
    for row in queryset.filter(is_personal=True).order_by().only('pk', 'organization_id', 'is_personal',
                                                                  'personal_owner_id'):
        _, decision = check(request, channel, 'list', row, audit=False)
        if decision.allowed:
            personal_ok.append(row.pk)
    return queryset.filter(Q(is_personal=False, organization_id__in=allowed_orgs) | Q(pk__in=personal_ok))


def audit_metadata(request, channel, *, password=None, organization=None, count=None, query=''):
    """Non-durable audit row for a metadata read (INVENTORY G-12): one row per
    detail read, one aggregate row per list call. Never a secret or a note."""
    from audit.guard import audit_or_report
    extra = {'channel': channel, 'event': 'vault_metadata_list' if password is None else 'vault_metadata_read'}
    if count is not None:
        extra['count'] = int(count)
    if query:
        extra['searched'] = True  # whether a search term was given, never the term
    user = request.user if getattr(request.user, 'is_authenticated', False) else None
    if password is not None:
        return audit_or_report(
            'credential_metadata_read', request=request, organization=password.organization, user=user,
            action='read', object_type='password', object_id=password.pk,
            object_repr=(password.title or '')[:255],
            description=f"Vault entry '{password.title}' metadata read via {channel}", extra_data=extra)
    return audit_or_report(
        'credential_metadata_list', request=request, organization=organization, user=user,
        action='read', object_type='password', object_id=None,
        description=f'Vault entries listed via {channel} ({count or 0})', extra_data=extra)


def api_key_may_reveal(request) -> bool:
    """False when the request's API key limits the vault resource to `read`
    (INVENTORY G-06): revealing needs write-class access. Keys without resource
    limits (made before 51.85, `resource_scopes` None) and session callers are
    unchanged. `VAULT_API_READ_SCOPE_REVEAL_UNTIL` (ISO date, settings) is the
    controlled migration path: until that date a read-scoped key still reveals,
    and every such reveal is audited as using the transition."""
    key = getattr(request, 'api_key', None)
    if key is None:
        key = getattr(getattr(request, '_request', None), 'api_key', None)
    if key is None:
        return True
    scopes = getattr(key, 'resource_scopes', None)
    if scopes is None:
        return True
    from api.resources import WRITE
    if scopes.get('vault') == WRITE:
        return True
    if scopes.get('vault') == 'read' and read_scope_transition_active():
        request._vault_read_scope_transition = True
        return True
    return False


def read_scope_transition_active() -> bool:
    from datetime import date
    from django.conf import settings
    value = (getattr(settings, 'VAULT_API_READ_SCOPE_REVEAL_UNTIL', '') or '').strip()
    if not value:
        return False
    try:
        return timezone.localdate() <= date.fromisoformat(value)
    except ValueError:
        return False  # unreadable setting: no transition (fail closed)


def api_scope_refusal():
    from .permissions import RevealDenied
    return RevealDenied(403, API_SCOPE_MESSAGE, code=CODE_API_SCOPE_WRITE_REQUIRED)


def read_scoped_vault_keys():
    """Active API keys whose resource scope gives the vault `read` only: since
    151.5 they no longer reveal secrets (system warning, migration path)."""
    from django.db.models import Q
    from django.utils import timezone
    from api.models import APIKey
    keys = (APIKey.objects.filter(is_active=True)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
            .exclude(resource_scopes__isnull=True))
    return [k for k in keys if isinstance(k.resource_scopes, dict) and k.resource_scopes.get('vault') == 'read']


# --- extension autofill host matching (INVENTORY G-10) ----------------------------

# Common second-level labels under two-letter country domains (co.uk, com.au,
# ...). Without a public-suffix library (no new dependency) this approximates
# the registrable domain; it only ever narrows matching.
_SECOND_LEVEL = frozenset({'co', 'com', 'net', 'org', 'gov', 'ac', 'edu', 'ne', 'or', 'go', 'gv', 'ltd', 'plc',
                           'nhs', 'sch', 'mil', 'nom', 'gob', 'res'})


def _is_ip(host) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip('[]'))
        return True
    except ValueError:
        return False


def registrable_domain(host):
    """The registrable domain of `host` (`login.example.co.uk` -> `example.co.uk`),
    or None for an IP address, a single label or a bare public suffix."""
    if not host or _is_ip(host):
        return None
    labels = [x for x in host.lower().strip('.').split('.') if x]
    if len(labels) < 2:
        return None
    if len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        if len(labels) < 3:
            return None  # `co.uk` itself
        return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def hosts_match(stored_host, target_host) -> bool:
    """Exact host, or the same registrable domain. A bare suffix (`com`,
    `co.uk`) or an IP address matches only itself."""
    if not stored_host or not target_host:
        return False
    if stored_host == target_host:
        return True
    a, b = registrable_domain(stored_host), registrable_domain(target_host)
    return a is not None and a == b


def system_warnings():
    """For core.system_warnings: active API keys whose vault access is
    read-only and that therefore no longer reveal secrets (151.5, G-06), so
    administrators can widen the keys that need it (migration path)."""
    keys = read_scoped_vault_keys()
    if not keys:
        return []
    transition = read_scope_transition_active()
    from django.conf import settings
    until = getattr(settings, 'VAULT_API_READ_SCOPE_REVEAL_UNTIL', '')
    names = ', '.join(sorted((k.name or k.key_prefix or str(k.pk)) for k in keys)[:5])
    return [{
        'id': 'vault_api_read_scope_reveal:' + ('transition' if transition else 'enforced'),
        'severity': 'medium' if transition else 'low',
        'category': 'api_keys',
        'title': f'API keys: {len(keys)} key(s) with read-only vault access cannot reveal secrets'
                 + (f' after {until}' if transition else ''),
        'detail': ("Revealing a password, license key or one-time code through the API needs 'write' access "
                   f"to the Password vault. Keys: {names}{' …' if len(keys) > 5 else ''}. Change a key's "
                   "access if it must reveal; it keeps working for everything else."),
        'action_url': '/api/keys/',
        'action_label': 'Review API keys',
        'source_date': None,
    }]
