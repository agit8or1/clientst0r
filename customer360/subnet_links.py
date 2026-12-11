"""116.14: link IPAM subnets to client sites (``monitoring.Subnet.site``).

``Subnet.location`` is free text and stays as entered. Linking is explicit —
an admin action or the customer's "Link subnets to sites" page, both with a
preview first — and never runs during migrate. A subnet is proposed for a
site only on an exact match: its location text equals the name of exactly
one location of the subnet's own customer (case and surrounding spaces
ignored). Anything else is listed with the reason it was not matched, so
nothing is guessed.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from core.client_ip import get_client_ip

REASON_MATCH = 'match'
REASON_LINKED = 'already_linked'
REASON_NO_TEXT = 'no_text'
REASON_NO_MATCH = 'no_match'
REASON_AMBIGUOUS = 'ambiguous'

REASON_LABELS = {
    REASON_MATCH: 'Will be linked',
    REASON_LINKED: 'Already linked to a site',
    REASON_NO_TEXT: 'No location text',
    REASON_NO_MATCH: 'No location of this customer has that name',
    REASON_AMBIGUOUS: 'More than one location has that name',
}


@dataclass
class Proposal:
    subnet: object
    location: object = None
    reason: str = REASON_NO_MATCH

    @property
    def reason_label(self):
        return REASON_LABELS[self.reason]

    @property
    def will_link(self):
        return self.reason == REASON_MATCH


def _norm(text):
    return ' '.join((text or '').split()).casefold()


def preview(subnets):
    """[Proposal] for each subnet in `subnets` (a queryset or list)."""
    from locations.models import Location
    subnets = list(subnets)
    org_ids = {s.organization_id for s in subnets}
    by_org = defaultdict(lambda: defaultdict(list))
    if org_ids:
        for loc in (Location.objects.filter(Q(organization_id__in=org_ids)
                                            | Q(associated_organizations__in=org_ids))
                    .distinct().prefetch_related('associated_organizations')):
            owners = {loc.organization_id} if loc.organization_id else set()
            owners |= {o.pk for o in loc.associated_organizations.all()}
            for oid in owners & org_ids:
                by_org[oid][_norm(loc.name)].append(loc)
    out = []
    for s in subnets:
        if s.site_id:
            out.append(Proposal(s, s.site, REASON_LINKED))
            continue
        key = _norm(s.location)
        if not key:
            out.append(Proposal(s, None, REASON_NO_TEXT))
            continue
        found = by_org[s.organization_id].get(key, [])
        if len(found) == 1:
            out.append(Proposal(s, found[0], REASON_MATCH))
        elif found:
            out.append(Proposal(s, None, REASON_AMBIGUOUS))
        else:
            out.append(Proposal(s, None, REASON_NO_MATCH))
    return out


def apply(subnets, user=None, request=None):
    """Link every subnet the preview proposes; returns the linked proposals.
    The preview is recomputed here, so a subnet changed since the preview is
    judged on its current state. One AuditLog entry per linked subnet."""
    from audit.models import AuditLog
    from monitoring.models import Subnet
    linked = []
    with transaction.atomic():
        for p in preview(subnets):
            if not p.will_link:
                continue
            n = Subnet.objects.filter(pk=p.subnet.pk, site__isnull=True).update(site=p.location)
            if not n:
                continue
            p.subnet.site = p.location
            linked.append(p)
            AuditLog.log(
                user=user, action='update', organization=p.subnet.organization,
                object_type='subnet', object_id=p.subnet.pk, object_repr=str(p.subnet)[:255],
                description=f'Subnet {p.subnet.network} linked to site {p.location.name} '
                            f'(location text "{p.subnet.location}")',
                ip_address=(get_client_ip(request) or None) if request else None,
                user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500] if request else '',
                path=request.path[:500] if request else '',
                extra_data={'site_id': p.location.pk, 'matched_text': p.subnet.location},
            )
    return linked
