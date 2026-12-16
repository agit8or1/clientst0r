"""152.17 Connected services dashboard widget.

One compact tile per configured connection the viewer may see (RMM, PSA,
MDM, backup, security alert sources, accounting, distributors, network
controllers, Microsoft 365, lookups, e-mail intake mailboxes, connected
applications): provider icon and name, a status dot, the last successful sync
(relative, absolute in the tooltip), the failed-record count of the last
attempt and a stale marker.

Data: integrations.status_strip.all_items, i.e. the stored integration
health that health_overview.collect reads (IntegrationSyncHealth rows, the
connections' own last-sync fields, STATUS_LABELS and each source's stale
threshold). There is no second health algorithm here, and nothing calls a
provider: not on render, not on the widget refresh.

Colours: green only for a current successful sync; red when the latest
attempt failed; amber for partial or stale; blue while a retry runs; grey for
never synced; grey "Off" for a connection that is turned off. A type with
nothing configured is not shown at all. Scope: the strip's rules (MSP staff;
inside a customer the integration permission for that customer, and per
source the connections health_overview lets the viewer see).

Widget contract (core.dashboard_widgets.contract_widgets): gate_services,
build_services(request, org, size, settings), default_services (the
recommended layout gives the widget its cell only when something is
configured; an administrator who adds it by hand sees a one-line empty state
with the way to Administration -> Integrations).
"""
from __future__ import annotations

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import status_strip

SETTINGS_SCHEMA = (('show', ('all', 'problems')),)
DEFAULT_ROWS = 3
MAX_TILES = 60

# Short labels for the tile (the full sentence is in the tooltip).
SHORT = {
    'ok': 'OK',
    'failing': 'Failing',
    'stale': 'Stale',
    'partial': 'Partial',
    'syncing': 'Retrying',
    'never': 'Never synced',
    'off': 'Off',
}
# The dot / text colour of each state (status_strip.TONES), as the widget's
# CSS names them.
TONE_CLASS = {
    'healthy': 'healthy',
    'warning': 'warning',
    'critical': 'critical',
    'syncing': 'syncing',
    'unknown': 'unknown',
    'off': 'off',
}


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _items(request):
    return status_strip.all_items(request)


def _can_configure(request):
    from .ownership import can_manage_platform
    return bool(can_manage_platform(request.user))


def gate_services(request) -> bool:
    """The strip's gate (MSP staff; inside a customer an integration
    permission there). With nothing configured the widget is offered only to
    those who can configure integrations (for its one-line empty state);
    everybody else is not shown an empty panel."""
    try:
        if not status_strip.gate_strip(request):
            return False
        return bool(_items(request)) or _can_configure(request)
    except Exception:
        return False


def default_services(request) -> bool:
    """Built-in and role layouts place the widget only when at least one
    connection is configured (standalone installs: no empty panel, no nag)."""
    try:
        return status_strip.gate_strip(request) and bool(_items(request))
    except Exception:
        return False


def _short_age(when, now):
    if when is None:
        return ''
    mins = max(0, int((now - when).total_seconds() // 60))
    if mins >= 2880:
        return f'{mins // 1440} days ago'
    if mins >= 1440:
        return '1 day ago'
    if mins >= 120:
        return f'{mins // 60} h ago'
    if mins >= 60:
        return '1 h ago'
    if mins < 1:
        return 'just now'
    return f'{mins} min ago'


def _tile(i, now, health_url):
    state = i['state']
    failed = 0
    try:
        failed = int((i.get('stats') or {}).get('failed') or 0)
    except (TypeError, ValueError):
        failed = 0
    if i.get('portal_url'):
        href, external = i['portal_url'], True
    else:
        href, external = i.get('detail_url') or health_url, False
    if state == 'off':
        line = 'Turned off'
    elif state == 'syncing':
        line = 'Retry running'
    elif state == 'failing' and (i.get('last_failure_at') or i['last_attempt_at']):
        line = 'Failed ' + _short_age(i.get('last_failure_at') or i['last_attempt_at'], now)
    elif i['last_success_at']:
        line = 'Synced ' + _short_age(i['last_success_at'], now)
        if status_strip._verb(i['source']) == 'check':
            line = 'Checked ' + _short_age(i['last_success_at'], now)
        elif status_strip._verb(i['source']) == 'use':
            line = 'Used ' + _short_age(i['last_success_at'], now)
    else:
        line = 'No successful sync' if status_strip._verb(i['source']) == 'sync' else status_strip.status_text(
            i['source'], 'never')
    return {
        'key': i['key'],
        'name': i['name'],
        'provider': i['provider'],
        'abbr': i['abbr'],
        'group': i['group'],
        'owner': i['owner'],
        'icon': i['icon'],
        'state': state,
        'tone': TONE_CLASS.get(i['tone'], 'unknown'),
        'label': SHORT.get(state, state),
        'status': i['status'],
        'line': line,
        'stale': state == 'stale',
        'failed': failed,
        'error': i.get('error') or '',
        'last_success_at': i['last_success_at'],
        'last_attempt_at': i['last_attempt_at'],
        'href': href,
        'external': external,
        'retry_url': i.get('retry_url') if i.get('can_retry') and state in ('failing', 'stale', 'partial',
                                                                             'never') else '',
    }


def columns_for(w):
    """Tile columns a cell `w` grid columns wide shows (8 -> 2, 12 -> 3,
    16 and wider -> 4; static/css/dashboard_services.css)."""
    try:
        w = int(w)
    except (TypeError, ValueError):
        w = 8
    return max(1, min(4, w // 4))


def build_services(request, org, size=None, settings=None):
    """Context for core/dashboard/_w_services.html (as `w`)."""
    now = timezone.now()
    settings = settings or {}
    health_url = _url('integrations:health')
    if not status_strip.gate_strip(request):
        # Defence in depth: the host checks the gate before building.
        return {'mode': 'empty', 'tiles': [], 'total': 0, 'configure_url': ''}
    items = _items(request)
    if not items:
        return {'mode': 'empty', 'tiles': [], 'total': 0,
                'configure_url': _url('integrations:integration_list') if _can_configure(request) else ''}
    severity = status_strip.SEVERITY
    items = sorted(items, key=lambda i: (severity.get(i['state'], 9), i['group'], i['name'].lower()))
    counts = {
        'total': len(items),
        'critical': sum(1 for i in items if i['tone'] == 'critical'),
        'warning': sum(1 for i in items if i['tone'] == 'warning'),
        'off': sum(1 for i in items if i['state'] == 'off'),
        'healthy': sum(1 for i in items if i['tone'] == 'healthy'),
    }
    problems_only = settings.get('show') == 'problems'
    pool = [i for i in items if i['problem'] or i['state'] == 'syncing'] if problems_only else items
    size = size if isinstance(size, dict) else {}
    rows = size.get('rows') if isinstance(size.get('rows'), int) and size.get('rows') > 0 else DEFAULT_ROWS
    cols = columns_for(size.get('w', 8))
    limit = max(1, min(MAX_TILES, cols * rows))
    tiles = [_tile(i, now, health_url) for i in pool[:limit]]
    return {
        'mode': 'tiles',
        'tiles': tiles,
        'total': counts['total'],
        'counts': counts,
        'shown': len(tiles),
        'more': max(0, len(pool) - len(tiles)),
        'problems_only': problems_only,
        'health_url': health_url,
        'global_view': org is None,
    }
