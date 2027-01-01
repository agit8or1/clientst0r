"""152.13 Dashboard integration status strip.

A compact row of per-connection health indicators next to the dashboard's
daily summary. Everything comes from integration health as it is stored
(`health_overview.collect`: IntegrationSyncHealth rows, the connections' own
last-sync fields, STATUS_LABELS and each source's stale threshold) plus the
unfinished "Retry sync" rows (59.24). Nothing here calls a provider: not
on the dashboard render and not on the 60-second refresh.

Contract with the dashboard host (core.dashboard_*):

* ``gate_strip(request) -> bool``  — may this user see the strip at all;
* ``build_strip(request) -> dict`` — context for
  ``templates/core/dashboard/_integration_strip.html`` (key ``strip``);
* ``integrations:status_strip`` — GET, JSON ``{html, count, problems,
  refresh_seconds}`` for the refresh (the same fragment, re-rendered);
* ``integrations:status_strip_prefs`` — POST (CSRF), the user's preferences.

Colours (tone): healthy = the last sync succeeded and is within the source's
stale threshold; warning = partial or stale; critical = the latest attempt
failed; unknown = never synced / not used yet; syncing = a retry is running
now, or queued (IntegrationRetry). A connection that is turned off, and a type
with nothing configured, is not shown; with nothing to show the strip is not
drawn at all. A past successful sync is worded as "Last sync succeeded …",
never as "connected".

``all_items(request)`` is the same list with turned-off connections kept
(state 'off') and a ``configured`` flag per connection; the Connected services
widget (152.17, integrations.dashboard_services) drops both the turned-off and
the never-configured ones (152.80); the dashboard leaves the strip out while
that widget is on the grid.
"""
from __future__ import annotations

import re
from typing import Any

from django.core.cache import cache
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.timesince import timesince

from . import health, health_overview as ho, portal_links, retry_queue

REFRESH_SECONDS = 60
MAX_VISIBLE = 6
CACHE_SECONDS = 20
MAX_PREF_KEYS = 200
KEY_RE = re.compile(r'^[a-z0-9_]{1,30}:\d{1,12}$')

TONES = {
    'failing': 'critical',
    'stale': 'warning',
    'partial': 'warning',
    'syncing': 'syncing',
    'never': 'unknown',
    'ok': 'healthy',
    'off': 'off',
    'configured': 'unknown',
}
SEVERITY = {'failing': 0, 'stale': 1, 'partial': 2, 'syncing': 3, 'never': 4, 'configured': 5, 'ok': 6, 'off': 7}
PROBLEM_STATES = ('failing', 'stale', 'partial')

LOOKUP_SOURCES = ('warranty', 'tax', 'payment')

GROUP_ICONS = {
    'RMM': 'fa-desktop',
    'PSA': 'fa-ticket',
    'MDM': 'fa-mobile-screen',
    'Backup': 'fa-database',
    'Security vendor': 'fa-shield-halved',
    'Accounting': 'fa-file-invoice-dollar',
    'Distributor': 'fa-truck',
    'Network': 'fa-network-wired',
    'Microsoft 365': 'fa-cloud',
    'Warranty lookup': 'fa-certificate',
    'Tax lookup': 'fa-percent',
    'Payments': 'fa-credit-card',
    'E-mail intake': 'fa-envelope',
    'Connected application': 'fa-link',
}

ABBREVIATIONS = {
    'Microsoft 365': 'M365',
    'QuickBooks Online': 'QBO',
    'ConnectWise Manage': 'CW Manage',
    'ConnectWise Automate': 'CW Automate',
    'Microsoft Defender for Endpoint': 'Defender',
    'SentinelOne Singularity': 'SentinelOne',
    'CrowdStrike Falcon': 'CrowdStrike',
    'Bitdefender GravityZone': 'Bitdefender',
    'Fortinet FortiGate': 'FortiGate',
    'Cisco Meraki MX': 'Meraki',
    'Microsoft Intune': 'Intune',
    'Apple Business Manager': 'ABM',
    'Android Enterprise': 'Android',
    'Proxmox Backup Server': 'PBS',
    'Sage Business Cloud': 'Sage',
}

SETTINGS_URLS = {
    'rmm': 'integrations:rmm_edit',
    'psa': 'integrations:integration_edit',
    'mdm': 'mdm:connection_edit',
    'backup': 'backup_monitoring:connection_edit',
    'security': 'security_alerts:connection_edit',
    'accounting': 'integrations:accounting_edit',
    'distributor': 'integrations:distributor_edit',
    'unifi': 'integrations:unifi_edit',
    'omada': 'integrations:omada_edit',
    'grandstream': 'integrations:grandstream_edit',
    'm365': 'integrations:m365_edit',
    'warranty': 'integrations:warranty_edit',
    'tax': 'integrations:portal_link_edit',      # no settings page of its own
    'payment': 'payments:connection_edit',
    'email': 'psa:email_config_edit',
    'connect': 'connect:detail',
}

# Connection types whose own pages are reached through integration_access.
_ACCESS_MODELS = {'rmm': 'RMMConnection', 'psa': 'PSAConnection', 'unifi': 'UnifiConnection',
                  'omada': 'OmadaConnection', 'grandstream': 'GrandstreamConnection', 'm365': 'M365Connection'}
# Platform settings pages (can_manage_platform).
_PLATFORM_SOURCES = ('accounting', 'distributor', 'warranty', 'tax', 'payment')


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

def _is_staff(user):
    from psa.visibility import is_msp_staff
    return bool(user.is_superuser or is_msp_staff(user))


def gate_strip(request) -> bool:
    """MSP staff only (as the integration health page). Inside a customer the
    user also needs an integration permission for that customer; which
    connections appear is decided per source by health_overview (customer
    scope, platform scope for narrowed technicians, MDM / backup / security
    visibility)."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if not _is_staff(user):
        return False
    org = getattr(request, 'current_organization', None)
    if org is not None and not user.is_superuser:
        from accounts.permission_utils import has_perm_for_org
        if not any(has_perm_for_org(user, org, flag) for flag in ho_read_flags()):
            return False
    return True


def ho_read_flags():
    from .ownership import LEVEL_FLAGS
    return LEVEL_FLAGS['read']


def can_manage(request, source_key, conn) -> bool:
    """May this user change the connection's settings (and its portal link)?
    The same rule the connection's own settings page enforces."""
    user = request.user
    if not user.is_authenticated or not user.is_active:
        return False
    try:
        if source_key in _ACCESS_MODELS:
            from . import models as m
            from .ownership import ORG_FLAGS, _org_flag_allowed, connection_queryset
            org = getattr(request, 'current_organization', None)
            if org is not None and not _org_flag_allowed(user, org, ORG_FLAGS['admin']):
                return False
            model = getattr(m, _ACCESS_MODELS[source_key])
            return connection_queryset(request, model, 'admin').filter(pk=conn.pk).exists()
        if source_key in _PLATFORM_SOURCES:
            from .ownership import can_manage_platform
            return can_manage_platform(user)
        if source_key == 'mdm':
            from mdm.access import MANAGE, can_act_on
            return can_act_on(user, conn.organization_id, MANAGE)
        if source_key == 'backup':
            from backup_monitoring.access import MANAGE, can_act_on
            return can_act_on(user, conn.organization_id, MANAGE)
        if source_key == 'security':
            return ho._security_can_retry(request, conn)
        if source_key == 'email':
            from accounts.permission_utils import filter_by_org_perm
            return filter_by_org_perm(type(conn).objects.filter(pk=conn.pk), user,
                                      'integrations_configure').exists()
        if source_key == 'connect':
            from accounts.permission_utils import user_has_perm
            return bool(user.is_superuser or user_has_perm(user, 'manage_app_connections'))
    except Exception:
        return False
    return False


# ---------------------------------------------------------------------------
# Sanitising
# ---------------------------------------------------------------------------

_USERINFO = re.compile(r'(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s@]+@')
_LONG_TOKEN = re.compile(r'[A-Za-z0-9+/_\-]{32,}={0,2}')
_QUERY = re.compile(r'(?i)(https?://[^\s?#]+)\?[^\s#]*')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]+')


def sanitize_error(conn, text, limit=200) -> str:
    """A short error summary safe to show on the dashboard: the stored text
    redacted again (credential values of the connection, secret-looking
    parameters, tokens, user info and query strings of URLs, long opaque
    strings), single line, truncated."""
    out = health.redact_for(conn, text or '') if conn is not None else health.redact(text or '')
    out = _USERINFO.sub(r'\1***@', out)
    out = _QUERY.sub(r'\1?…', out)
    out = _LONG_TOKEN.sub('***', out)
    out = _CONTROL.sub(' ', out)
    out = re.sub(r'\s+', ' ', out).strip()
    if len(out) > limit:
        out = out[:limit - 1].rstrip() + '…'
    return out


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------

def abbreviate(provider: str) -> str:
    provider = (provider or '').strip()
    if provider in ABBREVIATIONS:
        return ABBREVIATIONS[provider]
    if len(provider) <= 12:
        return provider
    first = provider.split()[0]
    return first if len(first) <= 12 else provider[:11] + '…'


def _verb(source_key):
    if source_key == 'connect':
        return 'check'
    if source_key in LOOKUP_SOURCES:
        return 'use'
    return 'sync'


def status_text(source_key, state, since=''):
    verb = _verb(source_key)
    if state == 'ok':
        return f'Last {verb} succeeded' + (f' {since} ago' if since else '')
    if state == 'failing':
        return 'Connection failing' if source_key == 'connect' else f'Latest {verb} failed'
    if state == 'stale':
        return f'{ho.STATUS_LABELS["stale"][0]}: no successful {verb}' + (f' for {since}' if since else '')
    if state == 'partial':
        return f'{ho.STATUS_LABELS["partial"][0]} {verb}'
    if state == 'syncing':
        return 'Retry running now'
    if state == 'off':
        return ho.STATUS_LABELS['off'][0]
    if source_key in LOOKUP_SOURCES:
        return 'Not used yet'
    return 'Never checked' if source_key == 'connect' else ho.STATUS_LABELS['never'][0]


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _settings_url(request, row):
    name = SETTINGS_URLS.get(row.source)
    if not name or not can_manage(request, row.source, row.conn):
        return ''
    if name == 'integrations:portal_link_edit':
        return _url(name, row.source, row.pk)
    return _url(name, row.pk)


def _portal_edit_url(request, row, allowed):
    if portal_links.FIELD_BY_SOURCE.get(row.source) != 'management_portal_url' or not allowed:
        return ''
    return _url('integrations:portal_link_edit', row.source, row.pk)


# Sources whose connection needs an endpoint of its own (no provider default).
_ENDPOINT_FIELDS = {'rmm': 'base_url', 'psa': 'base_url', 'omada': 'host'}


def is_configured(row) -> bool:
    """152.80: was the connection ever set up? False for a row without the
    endpoint its type requires, or without stored credentials that has never
    been synced or used (credentials sealed from an empty set are stored as
    ''). Only the Connected services widget hides these; the integration
    pages list every row."""
    conn = row.conn
    if conn is None:
        return True
    field = _ENDPOINT_FIELDS.get(row.source)
    if field and not (getattr(conn, field, '') or '').strip():
        return False
    if hasattr(conn, 'encrypted_credentials') and not getattr(conn, 'encrypted_credentials', None) \
            and row.last_success_at is None and row.last_attempt_at is None:
        return False
    return True


def _item(request, row, now):
    since = timesince(row.last_success_at, now).split(',')[0] if row.last_success_at else ''
    portal = portal_links.resolve(row.source, row.conn)
    settings_url = _settings_url(request, row)
    error = ''
    if row.last_failure_error:
        error = sanitize_error(row.conn, row.last_failure_error)
    provider = row.provider or row.group
    return {
        'key': row.retry_key,
        'source': row.source,
        'pk': row.pk,
        'name': row.name,
        'provider': provider,
        'abbr': abbreviate(provider),
        'group': row.group,
        'owner': row.owner,
        'icon': GROUP_ICONS.get(row.group, 'fa-plug'),
        'state': row.state,
        'last_success_at': row.last_success_at,
        'last_attempt_at': row.last_attempt_at,
        'last_failure_at': row.last_failure_at,
        'since_success': since,
        'error': error,
        'stats': dict(row.stats or {}),
        'detail_url': row.detail_url,
        'portal_url': portal['url'],
        'portal_kind': portal['kind'],
        'settings_url': settings_url,
        'portal_edit_url': _portal_edit_url(request, row, bool(settings_url)),
        'can_retry': row.can_retry,
        'retry_url': _url('integrations:health_retry', row.source, row.pk) if row.can_retry else '',
        'retry_note': row.retry_note,
        'configured': is_configured(row),
    }


def summary_counts(items) -> dict:
    """Counts behind the strip's and the Connected services widget's
    summary line (152.63). ``all_clear`` (the "no problems" wording) is True
    only when at least one connection has a current successful sync and
    every connection that is not turned off has one: a never-synced (grey)
    or retrying connection is not reported as healthy. ``never`` counts the
    connections without a successful sync or use yet, ``active`` the ones
    not turned off, ``configured`` the services shown as configured whose
    health is not tracked (left out of ``all_clear``, which then speaks only
    for the tracked ones; the widget names them as "not tracked")."""
    items = list(items)
    active = [i for i in items if i['state'] != 'off']
    ok = sum(1 for i in active if i['state'] == 'ok')
    # 152.80: a configured service whose health is not tracked here (SMTP,
    # SMS, LDAP, ...) is counted on its own: never healthy, never a problem.
    configured = sum(1 for i in active if i['state'] == 'configured')
    return {
        'total': len(items),
        'active': len(active),
        'problems': sum(1 for i in items if i['problem']),
        'critical': sum(1 for i in items if i['tone'] == 'critical'),
        'warning': sum(1 for i in items if i['tone'] == 'warning'),
        'never': sum(1 for i in active if i['state'] == 'never'),
        'syncing': sum(1 for i in active if i['state'] == 'syncing'),
        'off': len(items) - len(active),
        'configured': configured,
        'healthy': ok,
        'all_clear': ok > 0 and ok == len(active) - configured,
    }


def _cache_key(request):
    org = getattr(request, 'current_organization', None)
    from accounts import authz_cache
    try:
        gen = authz_cache.local_generation()
    except Exception:
        gen = 0
    # The shared generation carries an access change made in another worker
    # process (read once per request; None when unreadable) (153.80).
    shared = authz_cache.shared_generation(request)
    return f'integration-strip:v3:{request.user.pk}:{getattr(org, "pk", "g")}:{gen}:{shared}'


def stored_items(request, now=None):
    """Every connection the user may see, turned-off ones included (with
    state 'off'; the strip and the Connected services widget leave them out),
    from stored health. Kept for CACHE_SECONDS per user and view; without the
    retry state, so enough for "is anything configured"."""
    key = _cache_key(request)
    items = cache.get(key)
    if items is None:
        now = now or timezone.now()
        rows = ho.collect(request, now=now, counts=False, history=False)
        items = [_item(request, r, now) for r in rows]
        cache.set(key, items, CACHE_SECONDS)
    return items


def all_items(request, now=None):
    """stored_items with the retry state, read fresh on every call, and what
    is shown for it."""
    items = stored_items(request, now)
    retries = retry_queue.active_states() if items else {}
    out = []
    for i in items:
        i = dict(i)
        retry = retries.get(i['key']) if i['state'] != 'off' else None
        if retry:
            i['state'] = 'syncing'
        i['retry_queued'] = retry == 'queued'
        i['tone'] = TONES.get(i['state'], 'unknown')
        i['status'] = ('Retry queued' if i['retry_queued'] else
                       status_text(i['source'], i['state'], i['since_success']))
        i['problem'] = i['state'] in PROBLEM_STATES
        out.append(i)
    return out


def _items(request, now=None):
    """The strip's connections: every shown one, turned-off ones left out."""
    return [i for i in all_items(request, now) if i['state'] != 'off']


def invalidate(request):
    cache.delete(_cache_key(request))


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

DEFAULT_PREFS: dict[str, Any] = {'visible': True, 'icons_only': False, 'problems_only': False,
                 'pinned': [], 'order': [], 'hidden': []}


def _clean_keys(value):
    out: list[str] = []
    if not isinstance(value, (list, tuple)):
        return out
    for k in value:
        if isinstance(k, str) and KEY_RE.match(k) and k not in out:
            out.append(k)
        if len(out) >= MAX_PREF_KEYS:
            break
    return out


def clean_prefs(data) -> dict:
    """Validated preferences from untrusted input (missing keys: defaults)."""
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULT_PREFS)
    for flag in ('visible', 'icons_only', 'problems_only'):
        if flag in data:
            out[flag] = data[flag] is True or data[flag] in ('1', 'true', 'on')
    for lst in ('pinned', 'order', 'hidden'):
        out[lst] = _clean_keys(data.get(lst, []))
    out['pinned'] = [k for k in out['pinned'] if k not in out['hidden']]
    return out


def get_prefs(user) -> dict:
    from .models import IntegrationStripPreference
    row = IntegrationStripPreference.objects.filter(user=user).first()
    if row is None:
        return dict(DEFAULT_PREFS)
    return clean_prefs({'visible': row.visible, 'icons_only': row.icons_only,
                        'problems_only': row.problems_only, 'pinned': row.pinned,
                        'order': row.order, 'hidden': row.hidden})


def save_prefs(user, data) -> dict:
    from .models import IntegrationStripPreference
    current = get_prefs(user)
    merged = dict(current)
    merged.update({k: v for k, v in (data or {}).items() if k in DEFAULT_PREFS})
    prefs = clean_prefs(merged)
    IntegrationStripPreference.objects.update_or_create(user=user, defaults=prefs)
    return prefs


def arrange(items, prefs):
    """(shown, overflow, hidden_by_user): pinned first in the user's order,
    then problems first (failing, stale, partial, syncing, never, healthy),
    then the user's order, then name."""
    hidden = set(prefs['hidden'])
    pinned = [k for k in prefs['pinned'] if k not in hidden]
    order = {k: n for n, k in enumerate(prefs['order'])}
    visible = [i for i in items if i['key'] not in hidden]
    if prefs['problems_only']:
        visible = [i for i in visible if i['problem'] or i['state'] == 'syncing' or i['key'] in pinned]
    pin_pos = {k: n for n, k in enumerate(pinned)}
    for i in items:
        i['pinned'] = i['key'] in pin_pos
        i['hidden'] = i['key'] in hidden
    visible.sort(key=lambda i: (0 if i['key'] in pin_pos else 1, pin_pos.get(i['key'], 0),
                                SEVERITY.get(i['state'], 9), order.get(i['key'], 10 ** 6), i['name'].lower()))
    return visible[:MAX_VISIBLE], visible[MAX_VISIBLE:], [i for i in items if i['key'] in hidden]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def build_strip(request) -> dict:
    """Context for core/dashboard/_integration_strip.html: {'strip': {...}}.
    strip.items empty = nothing configured that the user may see (the
    template draws nothing)."""
    if not gate_strip(request):
        return {'strip': {'enabled': False, 'items': []}}
    items = _items(request)
    if not items:
        # Nothing configured that this user may see: the strip is not drawn
        # (and the preference row is not read).
        return {'strip': {'enabled': True, 'items': []}}
    prefs = get_prefs(request.user)
    shown, overflow, hidden = arrange(items, prefs)
    counts = summary_counts(items)
    all_sorted = sorted(items, key=lambda i: (SEVERITY.get(i['state'], 9), i['name'].lower()))
    return {'strip': {
        'enabled': True,
        'items': items,
        'shown': shown,
        'overflow': overflow,
        'hidden': hidden,
        'all': all_sorted,
        'prefs': prefs,
        'counts': counts,
        'refresh_seconds': REFRESH_SECONDS,
        'json_url': _url('integrations:status_strip'),
        'prefs_url': _url('integrations:status_strip_prefs'),
        'health_url': _url('integrations:health'),
    }}
