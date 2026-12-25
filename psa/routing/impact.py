"""Outage impact and probable cause from the recorded dependency graph (88.2).

Reads only what is already in the app: `assets.Relationship` rows between
assets and services (Phase 16), assets' primary contacts and contact
relationships, and the open monitoring alerts the alert policy recorded
(AlertTicketLink). Nothing here discovers links on its own (no network
walks) and nothing here writes.

Edge meaning — "if X is down, Y is affected":

    Relationship(source=Y, target=X, 'depends')   Y depends on X
    Relationship(source=X, target=Y, 'parent')    X is the parent of Y
    Relationship(source=Y, target=X, 'child')     Y is a child of X

Every walk is

* customer-scoped: only Relationship rows of the outage's customer, and an
  endpoint is kept only when its asset or service belongs to that customer
  (a stray row pointing at another customer's object is ignored);
* bounded: at most `depth` steps (1..MAX_DEPTH) and MAX_NODES nodes; the
  result says when it was cut short;
* cycle-safe: a node is visited once;
* batched: one query per step, not per node.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from django.db.models import Q

WALK_TYPES = ('asset', 'service')
MAX_DEPTH = 10
DEFAULT_DEPTH = 4
MAX_NODES = 200
MAX_CONTACTS = 50
MAX_TICKETS = 25
MAX_CAUSE_CANDIDATES = 50
# Upstream alert categories that can take down what depends on the device.
AVAILABILITY_CATEGORIES = ('offline', 'network', 'service', 'site_outage', 'unresponsive_app', 'application')

Node = tuple[str, int]


def clamp_depth(depth) -> int:
    try:
        d = int(depth)
    except (TypeError, ValueError):
        d = DEFAULT_DEPTH
    return max(1, min(MAX_DEPTH, d))


@dataclass
class Walk:
    """Result of a walk: `parents[node]` is the node it was reached from
    (None for a root), `depth[node]` its distance."""
    roots: list[Node]
    parents: dict[Node, Node | None] = field(default_factory=dict)
    depth: dict[Node, int] = field(default_factory=dict)
    truncated: bool = False

    def reached(self) -> list[Node]:
        return [n for n in self.parents if self.parents[n] is not None]

    def path(self, node: Node) -> list[Node]:
        out = []
        cur: Node | None = node
        while cur is not None and len(out) <= MAX_DEPTH + 1:
            out.append(cur)
            cur = self.parents.get(cur)
        return list(reversed(out))


def _edges_q(frontier: Iterable[Node], reverse: bool) -> Q:
    """Rows linking `frontier` to what it affects (or, reverse, to what it
    needs). One Q per node type."""
    by_type: dict[str, set[int]] = {}
    for t, pk in frontier:
        by_type.setdefault(t, set()).add(pk)
    q = Q(pk__in=[])
    for t, ids in by_type.items():
        ids = sorted(ids)
        down_by_target = Q(target_type=t, target_id__in=ids, relation_type__in=('depends', 'child'))
        down_by_source = Q(source_type=t, source_id__in=ids, relation_type='parent')
        up_by_source = Q(source_type=t, source_id__in=ids, relation_type__in=('depends', 'child'))
        up_by_target = Q(target_type=t, target_id__in=ids, relation_type='parent')
        q |= (up_by_source | up_by_target) if reverse else (down_by_target | down_by_source)
    return q


def _pairs(rows, frontier_set: set[Node], reverse: bool):
    """(from_node, to_node) for each relationship row, in walk direction."""
    for st, sid, tt, tid, rel in rows:
        src, tgt = (st, sid), (tt, tid)
        affected_is_source = rel in ('depends', 'child')
        # Not reversed: from the down node to the affected one.
        down, affected = (tgt, src) if affected_is_source else (src, tgt)
        a, b = (affected, down) if reverse else (down, affected)
        if a in frontier_set:
            yield a, b


def _owned(org_id, nodes: set[Node]) -> set[Node]:
    """The nodes that belong to this customer."""
    from assets.models import Asset, Service
    assets = {pk for t, pk in nodes if t == 'asset'}
    services = {pk for t, pk in nodes if t == 'service'}
    out = set()
    if assets:
        out |= {('asset', pk) for pk in Asset.objects.filter(organization_id=org_id, pk__in=assets)
                .values_list('pk', flat=True)}
    if services:
        out |= {('service', pk) for pk in Service.objects.filter(organization_id=org_id, pk__in=services)
                .values_list('pk', flat=True)}
    return out


def _step(org_id, frontier: list[Node], walk: Walk, reverse: bool) -> list[Node]:
    from assets.models import Relationship
    rows = (Relationship.objects.filter(organization_id=org_id, source_type__in=WALK_TYPES,
                                        target_type__in=WALK_TYPES)
            .filter(_edges_q(frontier, reverse))
            .values_list('source_type', 'source_id', 'target_type', 'target_id', 'relation_type'))
    candidates = {}
    for a, b in _pairs(rows, set(frontier), reverse):
        if b not in walk.parents and b not in candidates:
            candidates[b] = a
    owned = _owned(org_id, set(candidates))
    nxt = []
    for b in sorted(candidates):
        if b not in owned:
            continue
        if len(walk.parents) >= MAX_NODES:
            walk.truncated = True
            break
        walk.parents[b] = candidates[b]
        walk.depth[b] = walk.depth[candidates[b]] + 1
        nxt.append(b)
    return nxt


def _roots(org_id, roots) -> list[Node]:
    wanted = {(t, int(pk)) for t, pk in roots if t in WALK_TYPES and pk}
    return sorted(_owned(org_id, wanted))


def walk(organization, roots: Iterable[Node], depth=DEFAULT_DEPTH, reverse=False) -> Walk:
    """Breadth-first walk from `roots`. Not reversed: what is affected when
    the roots are down. Reversed: what the roots need (upstream)."""
    org_id = getattr(organization, 'pk', organization)
    depth = clamp_depth(depth)
    w = Walk(roots=_roots(org_id, roots))
    for r in w.roots:
        w.parents[r] = None
        w.depth[r] = 0
    frontier = list(w.roots)
    level = 0
    while frontier and level < depth and not w.truncated:
        frontier = _step(org_id, frontier, w, reverse)
        level += 1
    if not w.truncated and frontier and _step_exists(org_id, frontier, w, reverse):
        w.truncated = True
    return w


def _step_exists(org_id, frontier, walk_, reverse) -> bool:
    """Is there anything beyond the depth limit? (Only to say "cut short".)"""
    from assets.models import Relationship
    rows = (Relationship.objects.filter(organization_id=org_id, source_type__in=WALK_TYPES,
                                        target_type__in=WALK_TYPES)
            .filter(_edges_q(frontier, reverse))
            .values_list('source_type', 'source_id', 'target_type', 'target_id', 'relation_type')[:200])
    return any(b not in walk_.parents for _a, b in _pairs(rows, set(frontier), reverse))


# ---------------------------------------------------------------------------
# Impact
# ---------------------------------------------------------------------------

def _names(nodes: set[Node]) -> dict[Node, dict]:
    from assets.models import Asset, Service
    out = {}
    a_ids = [pk for t, pk in nodes if t == 'asset']
    s_ids = [pk for t, pk in nodes if t == 'service']
    for a in Asset.objects.filter(pk__in=a_ids).only('id', 'name', 'asset_type', 'primary_contact_id'):
        out[('asset', a.pk)] = {'name': a.name, 'kind': a.get_asset_type_display(),
                                'contact_id': a.primary_contact_id}
    for s in Service.objects.filter(pk__in=s_ids).only('id', 'name', 'criticality', 'status'):
        out[('service', s.pk)] = {'name': s.name, 'kind': s.get_criticality_display(), 'status': s.status,
                                  'criticality': s.criticality}
    return out


def _contacts(org_id, asset_ids: list[int], primary_ids: set[int]):
    from assets.models import Contact, Relationship
    linked = set()
    if asset_ids:
        rows = Relationship.objects.filter(organization_id=org_id).filter(
            Q(source_type='asset', source_id__in=asset_ids, target_type='contact')
            | Q(target_type='asset', target_id__in=asset_ids, source_type='contact')
        ).values_list('source_type', 'source_id', 'target_id')[:500]
        for st, sid, tid in rows:
            linked.add(sid if st == 'contact' else tid)
    ids = linked | {i for i in primary_ids if i}
    qs = Contact.objects.filter(organization_id=org_id, pk__in=ids).order_by('last_name', 'first_name')
    total = qs.count()
    return [{'id': c.pk, 'name': f'{c.first_name} {c.last_name}'.strip() or c.email, 'email': c.email}
            for c in qs[:MAX_CONTACTS]], total


def _related_tickets(org_id, asset_ids: list[int]):
    from psa.models import Ticket
    if not asset_ids:
        return []
    qs = (Ticket.objects.filter(organization_id=org_id, related_asset_id__in=asset_ids)
          .exclude(status__is_terminal=True).order_by('-created_at')
          .values('pk', 'ticket_number', 'subject')[:MAX_TICKETS])
    return [{'id': t['pk'], 'number': t['ticket_number'], 'subject': t['subject'][:200]} for t in qs]


def _node_row(node, w: Walk, names):
    info = names.get(node, {})
    path = [names.get(p, {}).get('name') or f'{p[0]} {p[1]}' for p in w.path(node)]
    return {'type': node[0], 'id': node[1], 'name': info.get('name', ''), 'kind': info.get('kind', ''),
            'criticality': info.get('criticality', ''), 'depth': w.depth.get(node, 0), 'path': path}


def _split_rows(w: Walk, names):
    affected = sorted(w.reached(), key=lambda n: (w.depth[n], n))
    rows = [_node_row(n, w, names) for n in affected]
    return [r for r in rows if r['type'] == 'asset'], [r for r in rows if r['type'] == 'service']


def impact(organization, roots: Iterable[Node], depth=DEFAULT_DEPTH) -> dict:
    """What is affected when `roots` (assets/services of this customer) are
    down. JSON-safe (stored on AlertIncident.impact)."""
    org_id = getattr(organization, 'pk', organization)
    w = walk(org_id, roots, depth=depth)
    names = _names(set(w.parents))
    assets, services = _split_rows(w, names)
    all_asset_ids = sorted(pk for t, pk in w.parents if t == 'asset')
    primary = {names.get(('asset', pk), {}).get('contact_id') for pk in all_asset_ids}
    contacts, contact_total = _contacts(org_id, all_asset_ids, primary)
    return {
        'roots': [_node_row(r, w, names) for r in w.roots],
        'assets': assets,
        'services': services,
        'contacts': contacts,
        'contact_total': contact_total,
        'customers': [_customer(org_id)] if w.roots else [],
        'related_tickets': _related_tickets(org_id, all_asset_ids),
        'depth': clamp_depth(depth),
        'truncated': w.truncated,
    }


def _customer(org_id):
    from core.models import Organization
    o = Organization.objects.filter(pk=org_id).only('id', 'name').first()
    return {'id': org_id, 'name': o.name if o else ''}


# ---------------------------------------------------------------------------
# Probable cause
# ---------------------------------------------------------------------------

def probable_causes(organization, alerting: dict[int, str], depth=DEFAULT_DEPTH) -> dict:
    """Which of the alerting assets are probable causes of the others.

    `alerting`: {asset pk: category} of this customer's open alerts. An
    asset is a probable cause when an availability alert is open on it and
    another alerting asset depends on it (directly or through the graph),
    and nothing alerting is upstream of it in turn. Returns
    {'causes': [{asset_id, name, explains: [{asset_id, name, path}], why}],
     'effects': {downstream pk: cause pk}, 'circular': [pks]}."""
    org_id = getattr(organization, 'pk', organization)
    candidates = [pk for pk, category in sorted(alerting.items()) if category in AVAILABILITY_CATEGORIES]
    explains = {}
    for pk in candidates[:MAX_CAUSE_CANDIDATES]:
        rows = _alerting_downstream(org_id, pk, alerting, depth)
        if rows:
            explains[pk] = rows
    causes, circular = _rank(explains)
    out = _describe_causes(org_id, causes, explains, circular)
    out['truncated'] = len(candidates) > MAX_CAUSE_CANDIDATES
    return out


def _alerting_downstream(org_id, pk, alerting, depth) -> list[tuple[int, list[Node]]]:
    """[(alerting asset pk, path from `pk`)] for alerting assets that depend on `pk`."""
    w = walk(org_id, [('asset', pk)], depth=depth)
    hit = sorted((n for n in w.reached() if n[0] == 'asset' and n[1] in alerting), key=lambda n: (w.depth[n], n))
    return [(n[1], w.path(n)) for n in hit]


def _rank(explains):
    """(causes, circular): assets nothing alerting is upstream of, and assets
    upstream only of a loop."""
    downstream = {d for rows in explains.values() for d, _ in rows}
    causes = [pk for pk in explains if pk not in downstream]
    circular = sorted(pk for pk in explains if pk in downstream and _only_cyclic(pk, explains))
    return causes, circular


def _only_cyclic(pk, explains) -> bool:
    """True when every alerting asset upstream of `pk` is itself downstream of
    `pk` (a loop in the recorded graph, so no single cause can be named)."""
    ups = {c for c, rows in explains.items() if any(d == pk for d, _ in rows)}
    mine = {d for d, _ in explains.get(pk, [])}
    return bool(ups) and ups <= mine


def _describe_causes(org_id, causes, explains, circular) -> dict:
    nodes = {('asset', pk) for pk in causes} | {('asset', pk) for pk in circular}
    for pk in causes:
        for d, path in explains[pk]:
            nodes |= set(path) | {('asset', d)}
    names = _names(nodes)
    label = lambda n: names.get(n, {}).get('name') or f'{n[0]} {n[1]}'
    out, effects = [], {}
    for pk in sorted(causes, key=lambda p: label(('asset', p)).lower()):
        rows = []
        for d, path in explains[pk]:
            effects.setdefault(d, pk)
            rows.append({'asset_id': d, 'name': label(('asset', d)), 'path': [label(n) for n in path]})
        cause_name = label(('asset', pk))
        why = (f'{cause_name} is down and {len(rows)} alerting device(s) depend on it through recorded '
               'relationships; nothing it depends on is alerting.')
        out.append({'asset_id': pk, 'name': cause_name, 'explains': rows, 'why': why})
    return {'causes': out, 'effects': effects, 'circular': [{'asset_id': pk, 'name': label(('asset', pk))}
                                                            for pk in circular]}


def open_alerting_assets(organization, exclude_link_id=None) -> dict[int, str]:
    """{asset pk: category} for this customer's open alerts whose device is
    linked to one of its assets. Availability categories win over others."""
    from .models import DISP_UNMATCHED, AlertTicketLink
    qs = (AlertTicketLink.objects.filter(organization=organization, device__linked_asset__isnull=False,
                                         device__linked_asset__organization=organization)
          .exclude(state='resolved').exclude(disposition=DISP_UNMATCHED))
    if exclude_link_id:
        qs = qs.exclude(pk=exclude_link_id)
    out: dict[int, str] = {}
    for asset_id, category in qs.values_list('device__linked_asset_id', 'category')[:1000]:
        if out.get(asset_id) in AVAILABILITY_CATEGORIES:
            continue
        out[asset_id] = category
    return out


# ---------------------------------------------------------------------------
# For pages
# ---------------------------------------------------------------------------

def _cause_for(org_id, asset_id, depth) -> dict:
    """The probable cause of an alert on `asset_id`, when one is alerting upstream."""
    alerting = open_alerting_assets(org_id)
    if asset_id not in alerting:
        return {}
    found = probable_causes(org_id, alerting, depth=depth)
    cause_id = found['effects'].get(asset_id)
    if not cause_id:
        return {}
    return {'causes': [x for x in found['causes'] if x['asset_id'] == cause_id], 'circular': []}


def ticket_impact(ticket, depth=None) -> dict | None:
    """Impact and probable cause for a ticket's outage: the stored snapshot
    of its correlated outage, else computed from the ticket's own alert
    asset. None when there is nothing to show."""
    from .models import AlertIncident, AlertPolicySettings
    inc = (AlertIncident.objects.filter(ticket=ticket, organization_id=ticket.organization_id)
           .order_by('-opened_at').first())
    if inc is not None and inc.impact:
        return {'impact': inc.impact, 'cause': inc.probable_cause or {}, 'incident': inc, 'stored': True}
    asset_id = getattr(ticket, 'related_asset_id', None)
    if not asset_id or not ticket.organization_id:
        return None
    depth = depth or AlertPolicySettings.load().dependency_depth
    data = impact(ticket.organization_id, [('asset', asset_id)], depth=depth)
    cause = _cause_for(ticket.organization_id, asset_id, depth)
    if not (data['assets'] or data['services'] or cause):
        return None
    return {'impact': data, 'cause': cause, 'incident': inc, 'stored': False}
