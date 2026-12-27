"""119.24 Scheduled Microsoft 365 security refresh (opt-in).

The full Microsoft 365 sync (Integrations, "Sync now") stores users,
licences, sites, usage and the security data in
`integrations.M365Connection.cached_data` and regenerates the documentation.
It runs only when a person asks. This refresh keeps the security part
current without a person: while "Scheduled Microsoft 365 security refresh"
(`intel_m365_refresh_enabled`, off by default) is on, the `ti_inventory`
task refreshes, at most once per REFRESH_HOURS per connection, only

    secure_score, conditional_access_policies, devices, defender_alerts, roles

with the connection's existing app registration (no new credential, no new
permission: the full sync reads the same endpoints). Safety rules:

* read-only Graph GETs on https://graph.microsoft.com only: a paging link to
  any other host is refused before the token is sent; at most MAX_PAGES pages
  per endpoint; the provider's bounded timeouts;
* per endpoint: a failure (HTTP error, timeout, unreadable answer) keeps the
  data the last sync stored and is recorded, never replaced by an empty
  list, so a refused permission never reads as "no policies" or "no alerts";
* nothing else in `cached_data` changes, `last_sync_at` stays the time of the
  last full sync and no documentation is written; the refresh writes
  `cached_data['security_refresh'] = {'at', 'ok': [...], 'failed': {key:
  reason}}` (reasons are HTTP status codes or exception names, never a
  secret or a payload);
* at most MAX_CONNECTIONS connections per run; one connection failing never
  stops the others; inactive connections and connections without stored
  credentials are skipped; the customer is queued for reassessment after a
  successful refresh.

Readers (`coverage.m365.tenants`, the Entra devices inventory writer) take
the refresh time as the freshness of the security data only when every
endpoint succeeded.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

log = logging.getLogger(__name__)

SWITCH = 'intel_m365_refresh_enabled'
REFRESH_HOURS = 24
MAX_CONNECTIONS = 25
MAX_PAGES = 20
MAX_ROLES = 100
GRAPH_HOST = 'graph.microsoft.com'
KEYS = ('secure_score', 'conditional_access_policies', 'devices', 'defender_alerts', 'roles')


class RefreshError(Exception):
    pass


def _reason(exc):
    resp = getattr(exc, 'response', None)
    code = getattr(resp, 'status_code', None)
    return f'HTTP {code}' if code else type(exc).__name__


def _pages(provider, path, params):
    """Every `value` row of a Graph list, at most MAX_PAGES pages, every
    paging link on GRAPH_HOST (checked before the request carries the token)."""
    rows, data, n = [], provider._get(path, params), 1
    rows.extend(data.get('value') or [])
    while data.get('@odata.nextLink'):
        link = str(data['@odata.nextLink'])
        # urlsplit strips some controls. Reject ambiguous input before parsing,
        # then match the whole authority so credentials and other ports fail.
        if (not link.startswith('https://') or '\\' in link or '#' in link
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in link)):
            raise RefreshError('invalid Graph paging link')
        try:
            parts = urlsplit(link)
        except ValueError:
            raise RefreshError('invalid Graph paging link') from None
        if parts.netloc.lower() not in (GRAPH_HOST, f'{GRAPH_HOST}:443'):
            raise RefreshError('a paging link left graph.microsoft.com')
        if n >= MAX_PAGES:
            raise RefreshError(f'more than {MAX_PAGES} pages')
        data = provider._get(link)
        rows.extend(data.get('value') or [])
        n += 1
    return rows


def fetch(provider):
    """{key: value} of the endpoints that answered, {key: reason} of those
    that did not. Mirrors the endpoints of integrations.providers.m365 (same
    selects) without swallowing errors."""
    calls = {
        'secure_score': lambda: (provider._get('/security/secureScores', {
            '$top': '1', '$select': 'currentScore,maxScore,percentageScore,createdDateTime,controlScores'})
            .get('value') or [{}])[0],
        'conditional_access_policies': lambda: _pages(provider, '/identity/conditionalAccess/policies', {
            '$select': 'displayName,state,createdDateTime,modifiedDateTime,conditions,grantControls'}),
        'devices': lambda: _pages(provider, '/devices', {
            '$select': 'displayName,operatingSystem,operatingSystemVersion,trustType,approximateLastSignInDateTime,'
                       'isCompliant,isManaged', '$top': '999'}),
        'defender_alerts': lambda: _pages(provider, '/security/alerts_v2', {
            '$select': 'id,title,severity,status,createdDateTime,serviceSource,category,description,assignedTo',
            '$top': '100'}),
        'roles': lambda: _roles(provider),
    }
    ok, failed = {}, {}
    for key in KEYS:
        try:
            value = calls[key]()
        except Exception as exc:   # noqa: BLE001 - recorded per endpoint; the stored data stays
            failed[key] = _reason(exc)
            continue
        if key == 'secure_score' and not isinstance(value, dict):
            failed[key] = 'unreadable answer'
            continue
        if key != 'secure_score' and not isinstance(value, list):
            failed[key] = 'unreadable answer'
            continue
        ok[key] = value
    return ok, failed


def _roles(provider):
    roles = _pages(provider, '/directoryRoles', {'$select': 'id,displayName,description'})
    out = []
    for role in roles[:MAX_ROLES]:
        if not isinstance(role, dict) or not role.get('id'):
            continue
        members = _pages(provider, f"/directoryRoles/{role['id']}/members",
                         {'$select': 'displayName,userPrincipalName'})
        if members:
            role['members'] = members
            out.append(role)
    return out


def _provider_for(conn):
    from integrations.providers.m365 import M365Provider
    creds = conn.get_credentials() or {}
    if not (conn.tenant_id and creds.get('client_id') and creds.get('client_secret')):
        return None
    return M365Provider(conn.tenant_id, creds['client_id'], creds['client_secret'])


def last_refresh(conn):
    meta = (conn.cached_data or {}).get('security_refresh')
    return meta if isinstance(meta, dict) else {}


def security_synced_at(conn):
    """When the security data was last read in full: the refresh time when
    every endpoint answered, else the last full sync."""
    from django.utils.dateparse import parse_datetime
    meta = last_refresh(conn)
    at = parse_datetime(meta.get('at') or '') if isinstance(meta.get('at'), str) else None
    if at and not meta.get('failed') and (conn.last_sync_at is None or at > conn.last_sync_at):
        return at
    return conn.last_sync_at


def due(conn, now):
    from django.utils.dateparse import parse_datetime
    at = last_refresh(conn).get('at')
    at = parse_datetime(at) if isinstance(at, str) else None
    return at is None or at <= now - timedelta(hours=REFRESH_HOURS)


def refresh_connection(conn, now=None, provider=None):
    """Refresh one connection. Returns (ok keys, failed {key: reason})."""
    now = now or timezone.now()
    provider = provider or _provider_for(conn)
    if provider is None:
        raise RefreshError('no stored app registration')
    ok, failed = fetch(provider)
    from integrations.models import M365Connection
    data = dict(conn.cached_data or {})
    data.update(ok)
    data['security_refresh'] = {'at': now.isoformat(), 'ok': sorted(ok), 'failed': failed}
    conn.cached_data = data
    M365Connection.objects.filter(pk=conn.pk).update(cached_data=data)
    if ok:
        from .. import ti_reassess
        ti_reassess.request_customer(conn.organization_id, 'Microsoft 365 security refresh')
    return sorted(ok), failed


def _refresh_one(conn, now, provider_factory):
    """'done', 'failed' or 'skipped' for one connection; it never raises."""
    try:
        provider = provider_factory(conn) if provider_factory else _provider_for(conn)
        if provider is None:
            return 'skipped'
        ok, bad = refresh_connection(conn, now=now, provider=provider)
    except Exception as exc:   # noqa: BLE001 - one connection never stops the others
        log.warning('Microsoft 365 security refresh of connection %s failed: %s', conn.pk, _reason(exc))
        return 'failed'
    if bad:
        log.info('Microsoft 365 security refresh of connection %s: kept the stored %s (%s)', conn.pk,
                 ', '.join(sorted(bad)), ', '.join(sorted(set(bad.values()))))
    return 'done' if ok else 'failed'


def refresh_due(write=print, now=None, provider_factory=None):
    """The opt-in step of the ti_inventory task (see the module docstring)."""
    from .. import access
    if not access.intel_feature_enabled(SWITCH):
        return 'Microsoft 365 security refresh: off'
    from integrations.models import M365Connection
    now = now or timezone.now()
    done = failed = skipped = 0
    for conn in M365Connection.objects.filter(is_active=True).order_by('pk'):
        if done + failed >= MAX_CONNECTIONS:
            break
        if not due(conn, now):
            skipped += 1
            continue
        outcome = _refresh_one(conn, now, provider_factory)
        if outcome == 'skipped':
            skipped += 1
        elif outcome == 'done':
            done += 1
        else:
            failed += 1
    msg = f'Microsoft 365 security refresh: {done} refreshed, {failed} failed, {skipped} not due or not configured'
    write(msg)
    return msg
