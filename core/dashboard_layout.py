"""Dashboard layout schema v2 (Phase 152.1).

One user's dashboard layouts live in UserProfile.dashboard_layout_v2:

    {"version": 2,
     "views": {"org":    VIEW,      # the dashboard with a customer selected
               "global": VIEW}}     # Global View (no customer selected)

    VIEW = {"widgets": [{"key": str, "x": int, "y": int, "w": int, "h": int,
                         "visible": bool, "settings": {...}}, ...],
            "kpis": [figure keys shown, in order],
            "hidden_kpis": [figure keys the user removed],
            "toolbar": [toolbar keys shown (the quick actions row)],
            "responsive": {"phone_order": [widget keys]},
            "widget_settings": {key: {...}}}

on a 24-column grid (x + w <= 24). A view without "widgets" is not a
personal layout: the role default or the recommended layout applies, and
only its "widget_settings" (options changed outside edit mode, such as the
map's remembered position) are the user's. Widget settings are validated
against each widget's `settings_schema`; positions and sizes against its
minimum size and the grid; overlapping widgets are pushed down.

Version 1 layouts ({"order", "hidden", "sizes"} in dashboard_layout and
dashboard_global_layout, sizes 1-3 of a three-column grid) are upgraded in
memory by `upgrade_v1` each time they are read, until the user saves: the
v1 columns are never rewritten, so a downgrade still finds them. The
upgrade keeps the order, the visibility and the widths (1 -> 8, 2 -> 16,
3 -> 24 columns) and lays panels out row by row as the three-column grid
did; keys of panels that are gone are reported in "upgraded_from", and the
two keys that changed name map onto their successors (ALIASES: the Global
View's 'g_attention' is now the one 'attention' panel, and 'g_map', the
retired client locations panel, is the 'map' widget again).

Nothing here grants anything: every widget's own gate runs on every render
and on every fetch (core.dashboard_widgets).
"""
from __future__ import annotations

import math

LAYOUT_VERSION = 2
GRID_COLUMNS = 24
MAX_GRID_ROWS = 120
MAX_WIDGET_H = 30
MAX_WIDGETS = 64
VIEWS = ('org', 'global')
# Old key -> the widget that replaced it.
ALIASES = {'g_attention': 'attention', 'g_map': 'map'}
SIZE_TO_W = {1: 8, 2: 16, 3: 24}
# The first panel of a v1 layout at full width (Needs attention) was the
# "lead" panel that took the rest of the window: about eight grid rows.
V1_LEAD_H = 8


def _dw():
    from core import dashboard_widgets as dw
    return dw


def canonical(key):
    return ALIASES.get(key, key) if isinstance(key, str) else key


def _int(value, lo, hi, default=None):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return min(max(n, lo), hi)


def _float(value, lo, hi):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < lo or f > hi:
        return None
    return round(f, 5)


def in_view(widget, view):
    if widget.scope == 'both':
        return True
    return widget.scope == ('global' if view == 'global' else 'client')


# ---------------------------------------------------------------------------
# Widget settings
# ---------------------------------------------------------------------------

def clean_settings(widget, raw):
    """Only options the widget declares, with allowed values. Spec forms:
    a tuple of allowed values, 'bool', 'lat', 'lng', 'zoom' (1-19) or
    'int:LO:HI'."""
    if widget is None or not isinstance(raw, dict):
        return {}
    schema = widget.schema
    out = {}
    for name, value in list(raw.items())[:32]:
        spec = schema.get(name)
        if spec is None:
            continue
        if isinstance(spec, (tuple, list)):
            if isinstance(value, str) and value in spec:
                out[name] = value
        elif spec == 'bool':
            if isinstance(value, bool):
                out[name] = value
        elif spec == 'lat':
            f = _float(value, -90, 90)
            if f is not None:
                out[name] = f
        elif spec == 'lng':
            f = _float(value, -180, 180)
            if f is not None:
                out[name] = f
        elif spec == 'zoom':
            if isinstance(value, int) and not isinstance(value, bool):
                out[name] = min(max(value, 1), 19)
        elif isinstance(spec, str) and spec.startswith('int:'):
            try:
                _p, lo, hi = spec.split(':')
                lo, hi = int(lo), int(hi)
            except ValueError:
                continue
            if isinstance(value, int) and not isinstance(value, bool):
                out[name] = min(max(value, lo), hi)
    return out


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def bounds(widget):
    """(min_w, min_h, default_w, default_h) of a grid widget."""
    min_w = min(max(int(widget.min_w or 4), 1), GRID_COLUMNS)
    min_h = min(max(int(widget.min_h or 3), 1), MAX_WIDGET_H)
    dw_ = widget.default_w or SIZE_TO_W.get(int(widget.size or 1), 8)
    dh = widget.default_h or 5
    return min_w, min_h, max(min_w, min(dw_, GRID_COLUMNS)), max(min_h, min(dh, MAX_WIDGET_H))


def _overlap(a, b):
    return (a['x'] < b['x'] + b['w'] and b['x'] < a['x'] + a['w']
            and a['y'] < b['y'] + b['h'] and b['y'] < a['y'] + a['h'])


def resolve_collisions(items):
    """Visible widgets never overlap: in reading order, each one that
    overlaps one already placed moves down until it doesn't. Hidden ones
    keep their geometry (they are not on the grid)."""
    placed = []
    for it in sorted((i for i in items if i['visible']), key=lambda i: (i['y'], i['x'])):
        while any(_overlap(it, p) for p in placed) and it['y'] < MAX_GRID_ROWS:
            it['y'] += 1
        placed.append(it)
    return items


def flow_pack(entries, start_y=0):
    """Lay entries [{'w', 'h', ...}] out left to right in rows of 24
    columns, as the old three-column CSS grid did. Sets x and y."""
    x, y, row_h = 0, start_y, 0
    for e in entries:
        if x + e['w'] > GRID_COLUMNS:
            x, y, row_h = 0, y + row_h, 0
        e['x'], e['y'] = x, y
        x += e['w']
        row_h = max(row_h, e['h'])
    return y + row_h


def rows_used(widgets):
    return max([w['y'] + w['h'] for w in widgets if w.get('visible', True)] or [0])


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _clean_keys(value, name, errors, ok):
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append(f'"{name}" must be a list.')
        return []
    out = []
    for k in value[:MAX_WIDGETS * 2]:
        k = canonical(k)
        if isinstance(k, str) and ok(k) and k not in out:
            out.append(k)
    return out[:MAX_WIDGETS * 2]


def clean_view(raw, view):
    """Validate one view of a v2 layout (posted or stored). Returns
    (doc, errors). Unknown or out-of-view keys are dropped, positions
    clamped to the grid and the widget's minimum size, overlaps resolved,
    settings filtered by the widget's schema. "widgets" is in the result
    only when it was in the input (a personal layout)."""
    dw = _dw()
    errors = []
    doc = {'version': LAYOUT_VERSION}
    if not isinstance(raw, dict):
        return doc, ['Layout must be an object.']
    if view not in VIEWS:
        return doc, ['Unknown dashboard view.']

    def grid_ok(k):
        w = dw.BY_KEY.get(k)
        return w is not None and w.zone == 'grid' and in_view(w, view)

    def kpi_ok(k):
        w = dw.BY_KEY.get(k)
        return w is not None and w.zone == 'kpi' and in_view(w, view)

    def toolbar_ok(k):
        w = dw.BY_KEY.get(k)
        return w is not None and w.zone == 'toolbar' and in_view(w, view)

    if 'widgets' in raw:
        items = raw.get('widgets')
        if not isinstance(items, list):
            errors.append('"widgets" must be a list.')
            items = []
        out, seen = [], set()
        for it in items[:MAX_WIDGETS * 2]:
            if not isinstance(it, dict):
                continue
            key = canonical(it.get('key'))
            if not isinstance(key, str) or key in seen or not grid_ok(key):
                continue
            w = dw.BY_KEY[key]
            min_w, min_h, def_w, def_h = bounds(w)
            ww = _int(it.get('w'), min_w, GRID_COLUMNS, def_w)
            hh = _int(it.get('h'), min_h, MAX_WIDGET_H, def_h)
            x = _int(it.get('x'), 0, GRID_COLUMNS - 1, 0)
            y = _int(it.get('y'), 0, MAX_GRID_ROWS, 0)
            if x + ww > GRID_COLUMNS:
                x = GRID_COLUMNS - ww
            visible = it.get('visible', True)
            seen.add(key)
            out.append({'key': key, 'x': x, 'y': y, 'w': ww, 'h': hh,
                        'visible': visible if isinstance(visible, bool) else True,
                        'settings': clean_settings(w, it.get('settings') or {})})
            if len(out) >= MAX_WIDGETS:
                break
        doc['widgets'] = resolve_collisions(out)
    if 'kpis' in raw or 'hidden_kpis' in raw:
        doc['kpis'] = _clean_keys(raw.get('kpis'), 'kpis', errors, kpi_ok)
        doc['hidden_kpis'] = [k for k in _clean_keys(raw.get('hidden_kpis'), 'hidden_kpis', errors, kpi_ok)
                              if k not in doc['kpis']]
    if 'toolbar' in raw:
        doc['toolbar'] = _clean_keys(raw.get('toolbar'), 'toolbar', errors, toolbar_ok)
    resp = raw.get('responsive')
    if resp is not None:
        if not isinstance(resp, dict):
            errors.append('"responsive" must be an object.')
        else:
            clean = {}
            if 'phone_order' in resp:
                clean['phone_order'] = _clean_keys(resp.get('phone_order'), 'phone_order', errors, grid_ok)
            doc['responsive'] = clean
    ws = raw.get('widget_settings')
    if ws is not None:
        if not isinstance(ws, dict):
            errors.append('"widget_settings" must be an object.')
        else:
            clean = {}
            for k, v in list(ws.items())[:MAX_WIDGETS]:
                k = canonical(k)
                if isinstance(k, str) and grid_ok(k):
                    s = clean_settings(dw.BY_KEY[k], v)
                    if s:
                        clean[k] = s
            doc['widget_settings'] = clean
    up = raw.get('upgraded_from')
    if isinstance(up, dict) and up.get('version') == 1:
        doc['upgraded_from'] = {'version': 1,
                                'retired': [k for k in up.get('retired', []) if isinstance(k, str)][:32]}
    return doc, errors


def is_v2(raw):
    return isinstance(raw, dict) and raw.get('version') == LAYOUT_VERSION


def view_doc(stored, view):
    """The stored v2 document's view, or None."""
    if not is_v2(stored):
        return None
    views = stored.get('views')
    if not isinstance(views, dict):
        return None
    v = views.get(view)
    return v if isinstance(v, dict) else None


def with_view(stored, view, doc):
    """A copy of the stored v2 document with `view` replaced (None removes it)."""
    out = {'version': LAYOUT_VERSION, 'views': {}}
    if is_v2(stored) and isinstance(stored.get('views'), dict):
        out['views'] = {k: v for k, v in stored['views'].items() if k in VIEWS and isinstance(v, dict)}
    if doc is None:
        out['views'].pop(view, None)
    else:
        out['views'][view] = doc
    return out


# ---------------------------------------------------------------------------
# Version 1 -> 2
# ---------------------------------------------------------------------------

def upgrade_v1(raw, view, preset):
    """The v2 view for a v1 layout {"order", "hidden", "sizes"} as the user
    last saw it: the order, visibility and widths are kept; widgets added to
    the product after it was saved stay hidden (the Add widget list offers
    them); Needs attention, when the old dashboard put it first, keeps that
    place at full width. Keys of retired panels are listed in
    doc['upgraded_from']['retired'] (the v1 column itself is not changed)."""
    dw = _dw()
    if not isinstance(raw, dict):
        raw = {}
    retired = []

    def canon_list(value):
        out = []
        for k in value if isinstance(value, list) else []:
            c = canonical(k)
            if not isinstance(c, str):
                continue
            if c not in dw.BY_KEY:
                if c not in retired:
                    retired.append(c)
                continue
            if c not in out:
                out.append(c)
        return out

    order = canon_list(raw.get('order'))
    hidden = set(canon_list(raw.get('hidden')))
    sizes = {}
    raw_sizes = raw.get('sizes') if isinstance(raw.get('sizes'), dict) else {}
    for k, v in raw_sizes.items():
        c = canonical(k)
        n = _int(v, 1, 3)
        if c in dw.BY_KEY and n:
            sizes[c] = n
    # The old merge (core.dashboard_widgets._merge_new_widgets, retired with
    # this upgrade): keys the layout didn't list came from the preset, as
    # the preset had them; a lead panel the preset shows went first.
    base = dw.preset_layout(dw.PRESET_GLOBAL if view == 'global' else preset)
    lead = []
    for k in base['order']:
        if k in order:
            continue
        if k in dw.V1_LEAD_KEYS and k not in base['hidden']:
            lead.append(k)
            continue
        order.append(k)
        if k in base['hidden']:
            hidden.add(k)
    order = lead + order
    for k, n in base.get('sizes', {}).items():
        sizes.setdefault(k, n)

    grid, kpis, hidden_kpis, toolbar = [], [], [], []
    for k in order:
        w = dw.BY_KEY[k]
        if not in_view(w, view):
            continue
        if w.zone == 'kpi':
            (hidden_kpis if (w.hideable and k in hidden) else kpis).append(k)
        elif w.zone == 'toolbar':
            if not (w.hideable and k in hidden):
                toolbar.append(k)
        elif w.zone == 'grid':
            grid.append(k)

    shown = [k for k in grid if k not in hidden]
    entries = []
    for i, k in enumerate(shown):
        w = dw.BY_KEY[k]
        min_w, min_h, _dw_, def_h = bounds(w)
        ww = max(min_w, SIZE_TO_W.get(sizes.get(k, int(w.size or 1)), 8))
        hh = V1_LEAD_H if (i == 0 and k in dw.V1_LEAD_KEYS and ww == GRID_COLUMNS) else def_h
        entries.append({'key': k, 'w': ww, 'h': max(min_h, hh), 'visible': True, 'settings': {}})
    bottom = flow_pack(entries)
    rest = []
    for k in grid:
        if k in shown:
            continue
        w = dw.BY_KEY[k]
        _mw, _mh, def_w, def_h = bounds(w)
        rest.append({'key': k, 'w': def_w, 'h': def_h, 'visible': False, 'settings': {}})
    flow_pack(rest, bottom)
    widgets = [{'key': e['key'], 'x': e['x'], 'y': e['y'], 'w': e['w'], 'h': e['h'],
                'visible': e['visible'], 'settings': {}} for e in entries + rest]
    doc = {'version': LAYOUT_VERSION, 'widgets': widgets, 'kpis': kpis, 'hidden_kpis': hidden_kpis,
           'toolbar': toolbar, 'responsive': {},
           'upgraded_from': {'version': 1, 'retired': retired}}
    # v1 preset fallbacks ({panel: hidden panel shown in its place when the
    # panel is not available}) keep working: core.dashboard_widgets.arrange
    # applies them with `fill`.
    raw_fb = raw.get('fallbacks') if isinstance(raw.get('fallbacks'), dict) else {}
    fallbacks = {canonical(k): [canonical(v)] for k, v in list(raw_fb.items())[:8]
                 if canonical(k) in dw.BY_KEY and canonical(v) in dw.BY_KEY}
    if fallbacks:
        doc['fallbacks'] = fallbacks
    return doc


def role_doc(raw, view, preset):
    """A role default (DashboardRoleDefault.layout): v2 view or v1 layout."""
    if not raw or not isinstance(raw, dict):
        return None
    if raw.get('version') == LAYOUT_VERSION:
        doc = clean_view(raw, view)[0]
        return doc if 'widgets' in doc else None
    return upgrade_v1(raw, view, preset)


def shown_keys(doc):
    """Keys shown by a view: figures, then visible widgets in reading order."""
    widgets = sorted((w for w in doc.get('widgets', []) if w.get('visible', True)),
                     key=lambda w: (w['y'], w['x']))
    return list(doc.get('kpis', [])) + list(doc.get('toolbar', [])) + [w['key'] for w in widgets]


# ---------------------------------------------------------------------------
# Recommended layouts (2026-12 redesign)
# ---------------------------------------------------------------------------

# Service desk (every MSP technician preset and Global View): client
# locations | needs attention on the first two thirds, client health |
# today's schedule | connected services (152.17) below. `fallbacks`: when a
# widget is not available to the viewer (no permission, module off, feature
# not installed), the first available candidate takes its cell; with none,
# its row neighbours widen. Connected services takes its cell only with a
# configured connection (Widget.default_gate); otherwise its neighbours share
# the row (12 | 12).
_SERVICE_GRID = (
    ('map', 0, 0, 14, 8),
    ('attention', 14, 0, 10, 8),
    ('health', 0, 8, 8, 4),
    ('schedule', 8, 8, 8, 4),
    ('services', 16, 8, 8, 4),
)
_FALLBACKS = {
    'org': {'map': ['ticket_status'], 'health': ['monitors', 'sla_overview'],
            'schedule': ['tasks', 'my_queue']},
    'global': {'map': ['g_top_clients'], 'health': ['g_monitors_down'],
               'schedule': ['g_top_clients', 'system_status']},
    # Customer users (152.9): Today's schedule holds the cell; where it is not
    # available (PSA off for the customer, no ticket access) Upcoming tasks
    # takes it, as before. Upcoming tasks stays addable either way.
    'customer': {'schedule': ['tasks']},
}
SERVICE_KPIS = {
    'org': ('kpi_tickets', 'kpi_unassigned', 'kpi_critical', 'kpi_overdue', 'kpi_monitors_down'),
    'global': ('g_kpi_open', 'g_kpi_unassigned', 'g_kpi_critical', 'g_kpi_breached', 'g_kpi_monitors_down'),
}
_GRIDS = {
    # Customer users: their tickets and locations, then schedule and service health.
    'customer': (('ticket_status', 0, 0, 12, 7), ('map', 12, 0, 12, 7),
                 ('schedule', 0, 7, 12, 5), ('monitors', 12, 7, 12, 5)),
    'sales': (('crm_pipeline', 0, 0, 8, 6), ('quotes', 8, 0, 8, 6), ('contract_docs', 16, 0, 8, 6),
              ('crm_closing', 0, 6, 8, 6), ('contract_renewals', 8, 6, 8, 6), ('crm_activity', 16, 6, 8, 6)),
}


def recommended(preset, view):
    """The recommended layout for a preset in a view (a v2 view document
    with 'fallbacks')."""
    dw = _dw()
    if view == 'global':
        grid, kpis, fallbacks = _SERVICE_GRID, SERVICE_KPIS['global'], _FALLBACKS['global']
    elif preset == dw.PRESET_CUSTOMER:
        grid, kpis, fallbacks = _GRIDS['customer'], dw._PRESETS[dw.PRESET_CUSTOMER][:5], _FALLBACKS['customer']
    elif preset == dw.PRESET_SALES:
        grid = _GRIDS['sales']
        kpis = tuple(k for k in dw._PRESETS[dw.PRESET_SALES] if k in dw.BY_KEY and dw.BY_KEY[k].zone == 'kpi')
        fallbacks = {}
    else:
        grid, kpis, fallbacks = _SERVICE_GRID, SERVICE_KPIS['org'], _FALLBACKS['org']
    widgets = []
    for key, x, y, w, h in grid:
        widget = dw.BY_KEY.get(key)
        if widget is None or widget.zone != 'grid' or not in_view(widget, view):
            # Not installed (a feature package not present): its fallback
            # candidates still apply at render time.
            widgets.append({'key': key, 'x': x, 'y': y, 'w': w, 'h': h, 'visible': True,
                            'settings': {}, 'missing': True})
            continue
        widgets.append({'key': key, 'x': x, 'y': y, 'w': w, 'h': h, 'visible': True, 'settings': {}})
    return {'version': LAYOUT_VERSION, 'widgets': widgets,
            'kpis': [k for k in kpis if k in dw.BY_KEY and in_view(dw.BY_KEY[k], view)],
            'hidden_kpis': [], 'toolbar': [], 'responsive': {},
            'fallbacks': {k: list(v) for k, v in fallbacks.items()}}


def fill(widgets, available, fallbacks):
    """Render-time adjustment of a built-in or role layout for one viewer:
    an unavailable widget's cell goes to its first available fallback not
    already shown; a cell nobody can take is closed by widening the other
    widgets of the same row. `available(key)` is the widget's gate. Returns
    new widget dicts (the stored layout is not changed)."""
    out = []
    used = {w['key'] for w in widgets if w.get('visible', True) and not w.get('missing') and available(w['key'])}
    gaps = []
    for w in widgets:
        w = dict(w)
        if not w.get('visible', True):
            out.append(w)
            continue
        if not w.get('missing') and available(w['key']):
            out.append(w)
            continue
        for alt in fallbacks.get(w['key'], []):
            if alt not in used and available(alt):
                used.add(alt)
                w.update(key=alt, settings={})
                w.pop('missing', None)
                out.append(w)
                break
        else:
            gaps.append(w)
    shown = [w for w in out if w.get('visible', True)]
    for gap in gaps:
        row = sorted((w for w in shown if w['y'] == gap['y'] and w['h'] == gap['h']), key=lambda w: w['x'])
        if not row:
            continue
        total = sum(w['w'] for w in row) + gap['w']
        x = row[0]['x'] if row[0]['x'] < gap['x'] else gap['x']
        remaining = total
        for i, w in enumerate(row):
            share = remaining if i == len(row) - 1 else round(total * w['w'] / (total - gap['w']))
            share = min(share, remaining)
            w['x'], w['w'] = x, share
            x += share
            remaining -= share
    return out
