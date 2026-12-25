"""Graph reads for the tenant inventory (GET only, read connection).

Each section is read on its own and answers a `Section`: the value, or why it
is not available. A refused permission reads "not available (permission X
missing)", never as an empty list, and never stops the other sections.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_PAGES = 50
MAX_MEMBER_GROUPS = 300
MAX_MEMBER_PAGES = 10
MAX_ISSUES = 100

USER_SELECT = ('id,userPrincipalName,displayName,mail,userType,accountEnabled,jobTitle,department,'
               'createdDateTime,assignedLicenses')
GROUP_SELECT = ('id,displayName,mail,groupTypes,securityEnabled,mailEnabled,resourceProvisioningOptions,'
                'membershipRule')

# Section -> (label, application permission it needs).
PERMISSIONS = {
    'users': ('Users and guests', 'User.Read.All'),
    'sign_in': ('Last sign-in', 'AuditLog.Read.All (and an Entra ID P1 licence)'),
    'groups': ('Groups', 'Group.Read.All'),
    'members': ('Group membership', 'GroupMember.Read.All'),
    'mfa': ('MFA registration', 'AuditLog.Read.All (and an Entra ID P1 licence)'),
    'ca_policies': ('Conditional Access', 'Policy.Read.All'),
    'security_defaults': ('Security defaults', 'Policy.Read.All'),
    'secure_score': ('Secure Score', 'SecurityEvents.Read.All'),
    'service_health': ('Service health', 'ServiceHealth.Read.All'),
    'licences': ('Licences', 'Organization.Read.All'),
}


@dataclass
class Section:
    ok: bool
    value: Any = None
    state: str = 'ok'          # ok | unavailable | error
    detail: str = ''
    extra: dict = field(default_factory=dict)


def _status(exc):
    resp = getattr(exc, 'response', None)
    return getattr(resp, 'status_code', None)


def failure(key, exc) -> Section:
    """A refused read as a Section: 401/403 -> the missing permission; other
    errors by HTTP status or exception name (never a payload or secret)."""
    code = _status(exc)
    if code in (401, 403):
        return Section(False, state='unavailable',
                       detail=f'not available (permission {PERMISSIONS[key][1]} missing)')
    if code == 404:
        return Section(False, state='unavailable', detail='not available for this tenant (HTTP 404)')
    return Section(False, state='error', detail=f'read failed (HTTP {code})' if code else
                   f'read failed ({type(exc).__name__})')


def read(key, fn) -> Section:
    try:
        return Section(True, fn())
    except Exception as exc:   # noqa: BLE001 - recorded per section; other sections still run
        return failure(key, exc)


def users(provider):
    """(users Section, sign-in Section). signInActivity needs more than
    User.Read.All: when it is refused, users are read again without it."""
    base = {'$select': USER_SELECT + ',signInActivity', '$top': '999'}
    try:
        rows = provider.get_pages_checked('/users', base, max_pages=MAX_PAGES)
        return Section(True, rows), Section(True, True)
    except Exception as exc:   # noqa: BLE001
        if _status(exc) not in (400, 401, 403):
            return failure('users', exc), failure('sign_in', exc)
        sign_in = failure('sign_in', exc)
    section = read('users', lambda: provider.get_pages_checked(
        '/users', {'$select': USER_SELECT, '$top': '999'}, max_pages=MAX_PAGES))
    return section, sign_in


def groups(provider):
    return read('groups', lambda: provider.get_pages_checked(
        '/groups', {'$select': GROUP_SELECT, '$top': '999'}, max_pages=MAX_PAGES))


def members(provider, group_id):
    from urllib.parse import quote
    return read('members', lambda: provider.get_pages_checked(
        f'/groups/{quote(str(group_id), safe="")}/members',
        {'$select': 'id,displayName,userPrincipalName', '$top': '999'}, max_pages=MAX_MEMBER_PAGES))


def mfa(provider):
    return read('mfa', lambda: provider.get_pages_checked(
        '/reports/authenticationMethods/userRegistrationDetails',
        {'$select': 'id,userPrincipalName,isMfaRegistered,methodsRegistered,isAdmin'}, max_pages=MAX_PAGES))


def ca_policies(provider):
    return read('ca_policies', lambda: provider.get_pages_checked(
        '/identity/conditionalAccess/policies', {'$select': 'id,displayName,state,modifiedDateTime'},
        max_pages=MAX_PAGES))


def security_defaults(provider):
    return read('security_defaults', lambda: provider._get(
        '/policies/identitySecurityDefaultsEnforcementPolicy', {'$select': 'isEnabled'}).get('isEnabled'))


def secure_score(provider):
    def fn():
        rows = provider._get('/security/secureScores', {
            '$top': '1', '$select': 'currentScore,maxScore,createdDateTime'}).get('value') or []
        row = rows[0] if rows else {}
        return {'current': row.get('currentScore'), 'max': row.get('maxScore'), 'at': row.get('createdDateTime')}
    return read('secure_score', fn)


def service_health(provider):
    def fn():
        issues = provider.get_pages_checked('/admin/serviceAnnouncement/issues', {
            '$filter': 'isResolved eq false',
            '$select': 'id,title,service,status,classification,startDateTime,lastModifiedDateTime,impactDescription',
        }, max_pages=5)[:MAX_ISSUES]
        overviews = provider.get_pages_checked('/admin/serviceAnnouncement/healthOverviews',
                                               {'$select': 'id,service,status'}, max_pages=5)
        return {'issues': issues, 'overviews': overviews}
    return read('service_health', fn)


def everything(provider):
    """{section: Section} for every tenant-wide section (members are read
    per group by the sync)."""
    out = {}
    out['users'], out['sign_in'] = users(provider)
    for key, fn in (('groups', groups), ('mfa', mfa), ('ca_policies', ca_policies),
                    ('security_defaults', security_defaults), ('secure_score', secure_score),
                    ('service_health', service_health)):
        out[key] = fn(provider)
    return out
