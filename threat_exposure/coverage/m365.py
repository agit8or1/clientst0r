"""Read the Microsoft 365 / Entra data the last sync stored
(integrations.M365Connection.cached_data). Nothing here calls Microsoft: the
sync itself runs from the integrations module.

What the sync holds and what it does not:

* users (enabled accounts only), directory roles with members, conditional
  access policies (state, conditions, grant controls), Entra devices
  (isCompliant / isManaged), Secure Score, Defender alerts, shared mailboxes;
* no per-user MFA registration, no sign-in activity and no security-defaults
  state. MFA that per-user settings or security defaults enforce is therefore
  invisible here: a missing conditional access policy never proves MFA is
  missing, and the pre-fill leaves such a control unknown.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

STALE_AFTER = timedelta(days=7)
REPORT_ONLY = 'enabledForReportingButNotEnforced'
# Microsoft's administrative directory roles are all named "... Administrator";
# reader roles ("Directory Readers", "Global Reader") are not privileged.
PRIVILEGED_SUFFIX = 'administrator'


@dataclass
class TenantData:
    connection: object
    name: str
    synced_at: object
    connected: bool
    users: list = field(default_factory=list)
    members: list = field(default_factory=list)      # enabled member accounts (no guests)
    guests: list = field(default_factory=list)
    admins: list = field(default_factory=list)       # unique UPNs holding an administrator role
    roles: list = field(default_factory=list)
    policies: list = field(default_factory=list)
    devices: list = field(default_factory=list)
    secure_score: dict = field(default_factory=dict)
    defender_alerts: list = field(default_factory=list)
    shared_mailboxes: list = field(default_factory=list)

    @property
    def source(self):
        return {'type': 'integrations.M365Connection', 'id': self.connection.pk,
                'label': f'Microsoft 365 "{self.name}" sync'}


def _dicts(value):
    return [v for v in value if isinstance(v, dict) and not v.get('permission_error')] \
        if isinstance(value, list) else []


def tenants(org, now=None):
    """TenantData for each Microsoft 365 connection of `org` (inactive ones
    too: they are reported as disconnected, never as healthy)."""
    from integrations.models import M365Connection
    now = now or timezone.now()
    out = []
    for c in M365Connection.objects.filter(organization=org).order_by('-is_active', 'name')[:5]:
        data = c.cached_data or {}
        failed = (c.last_sync_status or '').lower() in ('error', 'failed')
        users = [u for u in _dicts(data.get('users')) if u.get('userPrincipalName')]
        guests = [u for u in users if '#ext#' in str(u['userPrincipalName']).lower()]
        members = [u for u in users if u not in guests and u.get('accountEnabled', True) is not False]
        roles = _dicts(data.get('roles'))
        admins = sorted({str(m.get('userPrincipalName') or '').lower()
                         for r in roles if str(r.get('displayName') or '').lower().endswith(PRIVILEGED_SUFFIX)
                         for m in _dicts(r.get('members')) if m.get('userPrincipalName')})
        score = data.get('secure_score') if isinstance(data.get('secure_score'), dict) else {}
        from ..inventory.m365_refresh import security_synced_at
        out.append(TenantData(
            connection=c, name=c.name, synced_at=security_synced_at(c),
            connected=bool(c.is_active and not failed and c.last_sync_at is not None),
            users=users, members=members, guests=guests, admins=admins, roles=roles,
            policies=_dicts(data.get('conditional_access_policies')), devices=_dicts(data.get('devices')),
            secure_score=score, defender_alerts=_dicts(data.get('defender_alerts')),
            shared_mailboxes=_dicts(data.get('shared_mailboxes'))))
    return out


# --- conditional access policy reading ------------------------------------------------------

def _grant(policy):
    g = policy.get('grantControls') or {}
    return g if isinstance(g, dict) else {}


def _builtin(policy):
    return {str(c).lower() for c in (_grant(policy).get('builtInControls') or [])}


def _users_cond(policy):
    u = (policy.get('conditions') or {}).get('users') or {}
    return u if isinstance(u, dict) else {}


def requires_mfa(policy):
    return 'mfa' in _builtin(policy) or bool(_grant(policy).get('authenticationStrength'))


def phishing_resistant(policy):
    strength = _grant(policy).get('authenticationStrength') or {}
    name = str(strength.get('displayName') or '') if isinstance(strength, dict) else ''
    return 'phishing' in name.lower()


def targets_all_users(policy):
    return 'all' in [str(x).lower() for x in (_users_cond(policy).get('includeUsers') or [])]


def targets_roles(policy):
    return bool(_users_cond(policy).get('includeRoles'))


def exclusions(policy):
    u = _users_cond(policy)
    return {'users': len(u.get('excludeUsers') or []), 'groups': len(u.get('excludeGroups') or []),
            'roles': len(u.get('excludeRoles') or []), 'guests': bool(u.get('excludeGuestsOrExternalUsers'))}


def enabled(policies):
    return [p for p in policies if p.get('state') == 'enabled']


def report_only(policies):
    return [p for p in policies if p.get('state') == REPORT_ONLY]


def blocks_legacy_auth(policy):
    apps = [str(a).lower() for a in ((policy.get('conditions') or {}).get('clientAppTypes') or [])]
    return 'block' in _builtin(policy) and ('exchangeactivesync' in apps or 'other' in apps)


def requires_compliant_device(policy):
    return bool(_builtin(policy) & {'compliantdevice', 'domainjoineddevice'})


def uses_risk(policy):
    cond = policy.get('conditions') or {}
    return bool(cond.get('signInRiskLevels') or cond.get('userRiskLevels'))


def uses_locations(policy):
    loc = (policy.get('conditions') or {}).get('locations') or {}
    return bool(isinstance(loc, dict) and (loc.get('includeLocations') or loc.get('excludeLocations'))
                and (set(str(x).lower() for x in (loc.get('includeLocations') or [])) - {'all'}
                     or loc.get('excludeLocations')))


def mfa_coverage(tenant):
    """How the stored policies cover MFA for all members and for
    administrators: {'all': (numerator, denominator, enforcement, state,
    note) | None, 'admins': (...) | None}. None means the data cannot say."""
    on = enabled(tenant.policies)
    reporting = report_only(tenant.policies)
    total, admins = len(tenant.members), len(tenant.admins)
    result = {'all': None, 'admins': None}
    all_mfa = [p for p in on if requires_mfa(p) and targets_all_users(p)]
    if total:
        if all_mfa:
            best = min(all_mfa, key=lambda p: (exclusions(p)['groups'] + exclusions(p)['roles'],
                                               exclusions(p)['users']))
            ex = exclusions(best)
            name = str(best.get('displayName') or 'policy')[:80]
            if ex['groups'] or ex['roles']:
                result['all'] = (None, total, 'enforced', 'partially_implemented',
                                 f'Policy "{name}" requires MFA for all users but excludes groups or roles; '
                                 'how many people that leaves out is not in the sync.')
            else:
                covered = max(0, total - ex['users'])
                state = 'enabled_unverified' if covered >= total else 'partially_implemented'
                result['all'] = (covered, total, 'enforced', state,
                                 f'Policy "{name}" requires MFA for all users'
                                 + (f' except {ex["users"]} excluded account(s).' if ex['users'] else '.'))
        elif any(requires_mfa(p) and targets_all_users(p) for p in reporting):
            result['all'] = (0, total, '', 'monitoring_only',
                             'An MFA policy for all users is in report-only mode: it is not enforced.')
    if admins:
        if all_mfa and not any(exclusions(p)['users'] or exclusions(p)['groups'] or exclusions(p)['roles']
                               for p in all_mfa):
            result['admins'] = (admins, admins, 'enforced', 'enabled_unverified',
                                'An enabled policy without exclusions requires MFA for every user, including '
                                f'the {admins} administrator(s).')
        elif any(requires_mfa(p) and targets_roles(p) for p in on):
            result['admins'] = (None, admins, 'enforced', 'partially_implemented',
                                'A role-targeted policy requires MFA; which administrator roles it covers is not '
                                'in the sync.')
    return result
