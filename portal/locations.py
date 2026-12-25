"""Location permissions for portal users and co-managed IT users (roadmap 77.3).

A portal member may be limited to one or more of the customer's locations
(portal.PortalLocationScope, set on Roles -> Portal access). Rules:

  * Not limited (no row, or no location selected): nothing changes, every
    record of the customer is visible as before.
  * Limited: a record is visible only when it belongs to one of the member's
    locations. Tickets use their site (psa.Ticket.site); assets, which have
    no location column, use the placement the location pages use
    (customer360.sites.site_asset_ids: hardware at the site, devices in a
    rack there, asset <-> location relationships).
  * Safe default: a record with no location is visible ONLY to members who
    are not limited, except the member's own tickets, which stay visible
    whatever their site (owner decision 2026-12-24). A limited member never
    sees other people's "unplaced" tickets, unplaced assets or customer
    documents; the MSP assigns a site to widen what they see.
    Documents have no location at all, so a limited member gets no
    customer-specific documents (the shared knowledge base is not a customer
    record and stays available).
  * Locations are validated against the customer: its own locations and the
    shared ones it is associated with. A location that stops being the
    customer's grants nothing.
"""
from __future__ import annotations

from django.db.models import Q


def _locations_of(org):
    from locations.models import Location
    return Location.objects.filter(Q(organization=org) | Q(associated_organizations=org)).distinct()


def allowed_location_ids(membership):
    """None when the member sees every location; else the set of location
    ids (possibly empty after a location was removed from the customer)."""
    if membership is None:
        return None
    cached = getattr(membership, '_portal_location_ids', False)
    if cached is not False:
        return cached
    from .models import PortalLocationScope
    scope = PortalLocationScope.objects.filter(membership=membership).first()
    ids = None
    if scope is not None:
        chosen = set(scope.locations.values_list('pk', flat=True))
        if chosen:
            valid = set(_locations_of(membership.organization).filter(pk__in=chosen).values_list('pk', flat=True))
            ids = valid
    membership._portal_location_ids = ids
    return ids


def is_restricted(membership) -> bool:
    return allowed_location_ids(membership) is not None


def restrict_tickets(qs, membership):
    """Tickets of `qs` the member may see by location. The member's own
    tickets (psa.visibility.own_tickets_q) stay visible whatever their site:
    a location limit narrows the customer's other tickets, never the
    requester's view of what they opened (owner decision 2026-12-24)."""
    ids = allowed_location_ids(membership)
    if ids is None:
        return qs
    from psa.visibility import own_tickets_q
    return qs.filter(Q(site_id__in=ids) | own_tickets_q(membership.user))


def visible_asset_ids(membership):
    """None (every asset) or the set of asset ids at the member's locations."""
    ids = allowed_location_ids(membership)
    if ids is None:
        return None
    from customer360.sites import site_asset_ids
    org = membership.organization
    out = set()
    for loc in _locations_of(org).filter(pk__in=ids):
        out.update(site_asset_ids(org, loc).keys())
    return out


def restrict_assets(qs, membership):
    asset_ids = visible_asset_ids(membership)
    return qs if asset_ids is None else qs.filter(pk__in=asset_ids)


def restrict_documents(qs, membership):
    """Customer documents have no location: a limited member gets none."""
    return qs.none() if is_restricted(membership) else qs


def choices_for(org):
    """Locations an admin may pick for a member of `org`."""
    return _locations_of(org).order_by('-is_primary', 'name')
