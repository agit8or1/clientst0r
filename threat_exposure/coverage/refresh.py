"""Run the pre-fill of one area: read local records, write proposals
(capture.apply_proposals) and the area's own detail (endpoint protection
states, the e-mail profile, Secure Score). Reads only Clientst0r's database."""
from __future__ import annotations

from django.utils import timezone

from . import capture, prefill_cloud, prefill_email, prefill_endpoint, prefill_identity


def _for_area(area, proposals):
    from ..models import ControlDefinition
    cats = dict(ControlDefinition.objects.filter(key__in={p.control_key for p in proposals})
                .values_list('key', 'category'))
    return [p for p in proposals if cats.get(p.control_key) in area.categories]


def _refresh_service_hosts(org, user, request=None):
    """118.5: carry the refreshed host protection ladders onto the external
    services those hosts run (the service's "Endpoint protection on the host"
    safeguard; never over a person's answer)."""
    from .. import prefill
    from ..models import ExternalService
    written = []
    for svc in ExternalService.objects.filter(organization=org, is_archived=False,
                                              assets__isnull=False).distinct().prefetch_related('assets'):
        if prefill.host_protection_answer(svc) is None:
            continue
        written += [k for k in prefill.prefill_service(svc, user, request) if k == prefill.HOST_PROTECTION_KEY]
    return written


def run(area_slug, org, user, request=None, now=None):
    """Returns a summary dict for the message shown after a refresh."""
    area = capture.get_area(area_slug)
    now = now or timezone.now()
    extra = {}
    if area.slug == 'identity':
        props, _s = prefill_identity.proposals(org, now)
        adapter = prefill_identity.ADAPTER
    elif area.slug == 'endpoint':
        refreshed = prefill_endpoint.refresh_states(org, user, now, request=request)
        extra = dict(refreshed[2])
        extra['services'] = len(_refresh_service_hosts(org, user, request))
        props, _s = prefill_endpoint.proposals(org, now, refreshed=refreshed)
        adapter = prefill_endpoint.ADAPTER
    elif area.slug == 'email':
        props, _s = prefill_email.proposals(org, now)
        _prof, changed = prefill_email.apply_profile(org, user, request=request)
        extra = {'profile_fields': len(changed)}
        adapter = prefill_email.ADAPTER
    else:
        extra = {'secure_scores': len(prefill_cloud.sync_secure_scores(org, now))}
        props, _s = prefill_cloud.proposals(org, now)
        props += prefill_identity.proposals(org, now)[0]
        adapter = prefill_cloud.ADAPTER
    summary = capture.apply_proposals(org, user, _for_area(area, props), adapter, request=request, now=now)
    summary.update(extra)
    return summary


def sources(area_slug, org, now=None):
    now = now or timezone.now()
    if area_slug == 'identity':
        return prefill_identity.proposals(org, now)[1]
    if area_slug == 'endpoint':
        return prefill_endpoint.sources(org, now)
    if area_slug == 'email':
        return prefill_email.sources(org, now)
    return prefill_cloud.sources(org, now)
