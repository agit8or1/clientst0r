"""119.3 Product lifecycle and patch supersedence.

    lifecycle_state(product, on=None) -> 'supported' | 'mainstream_ended' | 'security_ended'
                                         | 'end_of_life' | 'unknown'
    fix_installed(required, installed, product=None) -> True | False
        True when an installed update is the required one or supersedes it,
        directly or through a chain (PatchSupersedence rows; one query).
"""
from __future__ import annotations

from collections import defaultdict

from .normalize import normalize_update_id
from django.utils import timezone

LIFECYCLE_STATES = (('supported', 'Supported'), ('mainstream_ended', 'Mainstream support ended'),
                    ('security_ended', 'Security updates ended'), ('end_of_life', 'End of life'),
                    ('unknown', 'Lifecycle unknown'))
LIFECYCLE_LABELS = dict(LIFECYCLE_STATES)


def lifecycle_state(product, on=None):
    """Unknown when no lifecycle date is recorded (never "supported" by default)."""
    on = on or timezone.localdate()
    eol = getattr(product, 'end_of_life', None)
    eos = getattr(product, 'end_of_security_support', None)
    eom = getattr(product, 'end_of_mainstream_support', None)
    if eol and on >= eol:
        return 'end_of_life'
    if eos and on >= eos:
        return 'security_ended'
    if eom and on >= eom:
        return 'mainstream_ended'
    if eol or eos or eom:
        return 'supported'
    return 'unknown'


def supersedence_graph(product=None):
    """{update id: {update ids it is superseded by}} (normalized ids). With a
    product: its rows and the rows without a product."""
    from django.db.models import Q

    from threat_exposure.models import PatchSupersedence
    qs = PatchSupersedence.objects.all()
    if product is not None:
        qs = qs.filter(Q(product=product) | Q(product__isnull=True))
    graph = defaultdict(set)
    for newer, older in qs.values_list('update_id', 'supersedes_id'):
        graph[normalize_update_id(older)].add(normalize_update_id(newer))
    return graph


def superseding(required, graph):
    """Every update that supersedes `required`, transitively (cycle-safe)."""
    start = normalize_update_id(required)
    seen, stack = set(), [start]
    while stack:
        cur = stack.pop()
        for nxt in graph.get(cur, ()):
            if nxt not in seen and nxt != start:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def fix_installed(required, installed, product=None, graph=None):
    req = normalize_update_id(required)
    have = {normalize_update_id(u) for u in installed or () if str(u or '').strip()}
    if not req or not have:
        return False
    if req in have:
        return True
    graph = graph if graph is not None else supersedence_graph(product)
    return bool(superseding(req, graph) & have)
