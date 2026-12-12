"""Roadmap 78.6 — the customer's own health summary in the portal.

Off unless an administrator turns on Settings → Portal → Health summary (and
Customer health is on). Customers see only the technical, security, backup and
service-delivery dimensions, each recomputed without billing or profitability
signals, with the overall figure taken from those alone so nothing hidden can be
inferred. Signal names and the records behind a score are never shown."""
from datetime import timedelta

from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from core.models import SystemSetting

from . import presentation_labels, registry, scoring
from .models import CustomerHealthSnapshot, HealthScoreConfig
from .present import restrict

PORTAL_DIMENSIONS = ('technical', 'security', 'backup', 'service_delivery')
CUSTOMER_HIDDEN = {'billing', 'profitability', 'threat'}  # 118.27: never in the portal
STALE_AFTER = timedelta(days=2)


def portal_summary(client):
    """The customer-safe summary for `client`, or None when there is no snapshot."""
    snap = CustomerHealthSnapshot.objects.filter(client=client).order_by('-date', '-computed_at').first()
    if snap is None:
        return None
    config = HealthScoreConfig.for_client(client)
    dims = {k: v for k, v in (snap.dimensions or {}).items() if k in PORTAL_DIMENSIONS}
    dims = restrict(dims, config, CUSTOMER_HIDDEN)
    overall, status, known, total = scoring.overall_from(dims, config)
    stale = snap.computed_at < timezone.now() - STALE_AFTER
    rows = []
    for key in registry.DIMENSION_KEYS:
        if key not in dims or (dims[key].get('weight') or 0) <= 0:
            continue
        d = dims[key]
        st = d.get('status', 'unknown')
        rows.append({'label': registry.DIMENSION_LABELS[key], 'value': d.get('value'), 'status': st,
                     'badge': presentation_labels.BADGE.get(st, 'secondary'),
                     'status_label': presentation_labels.LABEL.get(st, st)})
    return {'overall': overall, 'status': status, 'known': known, 'total': total,
            'badge': presentation_labels.BADGE.get(status, 'secondary'),
            'status_label': presentation_labels.LABEL.get(status, status),
            'rows': rows, 'computed_at': snap.computed_at, 'stale': stale}


def portal_health(request):
    ss = SystemSetting.get_settings()
    if not (getattr(ss, 'client_health_enabled', False) and getattr(ss, 'portal_health_enabled', False)):
        raise Http404('Not available')
    org = request.portal_membership.organization
    response = render(request, 'health_score/portal_health.html', {
        'organization': org, 'summary': portal_summary(org)})
    response['Cache-Control'] = 'no-store, private'
    return response
