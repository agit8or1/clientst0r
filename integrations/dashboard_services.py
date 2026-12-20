"""152.17 Connected services dashboard widget (compact since 152.80).

One small tile per configured service the viewer may see: an icon, the short
name and a status mark (a shape as well as a colour); the provider, the full
status, the last success and attempt, failed records and the latest
(sanitised) error are in the tile's tooltip and accessible name, and in the
widget's detail line on hover or keyboard focus. Dense grid: as many tiles
across as the cell holds.

What gets a tile (152.80):
* integration connections (RMM, among them Rem0te and MeshCentral, PSA, MDM,
  backup, security alert sources, accounting, distributors, network
  controllers, Microsoft 365, lookups, e-mail intake mailboxes, connected
  applications) from integrations.status_strip.all_items, i.e. the stored
  health health_overview.collect reads; a connection that is turned off, or
  was never configured (status_strip.is_configured), gets none;
* the configured install-wide services of integrations.dashboard_more (Office
  editor, OPTIONAL AI provider, SMTP, SMS, LDAP / Entra ID / OpenID Connect
  sign-in, website monitors, outbound webhooks, threat intelligence feeds and
  connectors, off-host backups, the external audit copy, Snyk), in Global
  View, per kind only for those who may open its settings.

There is no second health algorithm here, and nothing calls a provider: not
on render, not on the widget refresh.

Colours and marks: green check only for a current success; red cross when the
latest attempt failed; amber triangle for partial or stale; blue arrows while
a retry runs; grey question mark for never synced; grey dash for "configured"
(a service whose health this application does not track: never green).
Scope: the strip's rules (MSP staff; inside a customer the integration
permission for that customer, and per source the connections health_overview
lets the viewer see).

Widget contract (core.dashboard_widgets.contract_widgets): gate_services,
build_services(request, org, size, settings), default_services (the
recommended layout gives the widget its cell only when something is
configured; an administrator who adds it by hand sees a one-line empty state
with the way to Administration -> Integrations).
"""
from __future__ import annotations

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import dashboard_more, status_strip

SETTINGS_SCHEMA = (('show', ('all', 'problems')),)
DEFAULT_ROWS = 3
MAX_TILES = 96

# Short labels for the tile (the full sentence is in the tooltip).
SHORT = {
    'ok': 'OK',
    'failing': 'Failing',
    'stale': 'Stale',
    'partial': 'Partial',
    'syncing': 'Retrying',
    'never': 'Never synced',
    'configured': 'Configured',
}
# The status mark of each state: a shape as well as a colour (WCAG 1.4.1).
MARKS = {
    'ok': 'fa-circle-check',
    'failing': 'fa-circle-xmark',
    'stale': 'fa-triangle-exclamation',
    'partial': 'fa-triangle-exclamation',
    'syncing': 'fa-rotate',
    'never': 'fa-circle-question',
    'configured': 'fa-circle-minus',
}
# The dot / text colour of each state (status_strip.TONES), as the widget's
# CSS names them.
TONE_CLASS = {
    'healthy': 'healthy',
    'warning': 'warning',
    'critical': 'critical',
    'syncing': 'syncing',
    'unknown': 'unknown',
}


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _items(request):
    """Configured connections that are switched on, then the configured
    install-wide services (dashboard_more)."""
    conns = [i for i in status_strip.all_items(request)
             if i['state'] != 'off' and i.get('configured', True)]
    return conns + dashboard_more.items(request)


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


_VERB_WORD = {'sync': 'Synced', 'check': 'Checked', 'use': 'Used', 'deliver': 'Delivered'}


def _failed_count(i):
    try:
        return int((i.get('stats') or {}).get('failed') or 0)
    except (TypeError, ValueError):
        return 0


def _tile_link(i, health_url):
    """(href, external): the provider's portal when it has one, else its detail page or the health page."""
    if i.get('portal_url'):
        return i['portal_url'], True
    return i.get('detail_url') or health_url, False


def _tile_line(i, state, verb, now):
    """The tile's one-line summary; the first matching condition wins."""
    if state == 'syncing':
        return 'Retry running'
    if state == 'failing' and (i.get('last_failure_at') or i['last_attempt_at']):
        return 'Failed ' + _short_age(i.get('last_failure_at') or i['last_attempt_at'], now)
    if i['last_success_at']:
        return _VERB_WORD.get(verb, 'Synced') + ' ' + _short_age(i['last_success_at'], now)
    if state == 'configured':
        return 'Not tracked here'
    if i.get('extra'):
        return i['status']
    return 'No successful sync' if verb == 'sync' else status_strip.status_text(i['source'], 'never')


def _tile_detail(i, line, failed):
    return ' · '.join(x for x in (
        i['name'], i['provider'] if i['provider'] != i['name'] else '', i['status'], line if line != i['status']
        else '', i.get('detail') or '', f'{failed} failed' if failed else '') if x)


def _tile(i, now, health_url):
    state = i['state']
    failed = _failed_count(i)
    href, external = _tile_link(i, health_url)
    verb = i.get('verb') or status_strip._verb(i['source'])
    line = _tile_line(i, state, verb, now)
    label = SHORT.get(state, state)
    detail = _tile_detail(i, line, failed)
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
        'mark': MARKS.get(state, 'fa-circle-question'),
        'label': label,
        'status': i['status'],
        'line': line,
        'detail': detail,
        'extra_detail': i.get('detail') or '',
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
    """Compact tiles across a cell `w` grid columns wide (about one per 1.6
    grid columns: 8 -> 5, 12 -> 7, 24 -> 12; static/css/dashboard_services.css
    lays them out with auto-fill, so this only bounds what is sent)."""
    try:
        w = int(w)
    except (TypeError, ValueError):
        w = 8
    return max(1, min(12, (w * 5) // 8))


def rows_for(size):
    """Tile rows sent for a cell: two compact rows per grid row of height
    (at least the list rows the host asked for)."""
    h = size.get('h') if isinstance(size.get('h'), int) and size.get('h') > 0 else 4
    rows = size.get('rows') if isinstance(size.get('rows'), int) and size.get('rows') > 0 else DEFAULT_ROWS
    return max(rows, 2 * h)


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
    counts = status_strip.summary_counts(items)
    problems_only = settings.get('show') == 'problems'
    pool = [i for i in items if i['problem'] or i['state'] == 'syncing'] if problems_only else items
    size = size if isinstance(size, dict) else {}
    cols = columns_for(size.get('w', 8))
    limit = max(1, min(MAX_TILES, cols * rows_for(size)))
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
