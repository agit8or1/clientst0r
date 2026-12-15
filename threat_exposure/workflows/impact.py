"""The one read of customer impact used by the 119.16 / 119.17 / 119.18 /
119.28 workflows.

Today it reads the stored `AdvisoryMatch` rows (118.25 correlation, keyed by
threat since 119.2). When the 119.10-119.12 correlation and scoring engine
lands, `current_matches` is the only function to switch: every workflow builds
on its queryset (campaign targets, alert conditions, gap rules, reports).

    current_matches(org_ids=None, *, threat_ids=None, statuses=OPEN) -> QuerySet[AdvisoryMatch]
    affected(org_ids=None, **kw)          confirmed or potentially affected only
    threat_link(threat) -> str            the threat's detail page (119.14 when present,
                                          else the 118.25 affected-customers report)
"""
from __future__ import annotations

from django.urls import NoReverseMatch, reverse

from ..intel import AFFECTED, OPEN_STATUSES

OPEN = OPEN_STATUSES
AFFECTED_STATUSES = AFFECTED
VERIFY_STATUSES = ('requires_verification', 'version_unknown', 'patch_status_unknown')
# Detail page names the 119.14 threat page may use; the first that resolves wins.
THREAT_DETAIL_NAMES = ('threat_exposure:ti_threat_detail', 'threat_exposure:ti_threat', 'threat_exposure:threat_detail')


def current_matches(org_ids=None, *, threat_ids=None, statuses=OPEN):
    """Current, undismissed matches of active advisories of live threats.
    `org_ids` None = every customer (callers pass the viewer's scope)."""
    from ..models import AdvisoryMatch
    qs = AdvisoryMatch.objects.filter(is_current=True, dismissed_at__isnull=True, advisory__is_active=True,
                                      threat__rejected=False, threat__withdrawn=False)
    if statuses is not None:
        qs = qs.filter(status__in=tuple(statuses))
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    if threat_ids is not None:
        qs = qs.filter(threat_id__in=threat_ids)
    return qs


def affected(org_ids=None, **kw):
    return current_matches(org_ids, statuses=AFFECTED_STATUSES, **kw)


def is_internet_facing(match):
    if match.exposure == 'internet_facing':
        return True
    svc = match.external_service if match.external_service_id else None
    return bool(svc is not None and svc.exposure == 'internet_facing')


def is_exploited(threat, advisory=None):
    return bool(threat.kev_listed or threat.exploitation_status in ('active', 'widespread')
                or (advisory is not None and advisory.exploited))


def threat_link(threat):
    for name in THREAT_DETAIL_NAMES:
        try:
            return reverse(name, args=[threat.pk])
        except NoReverseMatch:
            continue
    key = threat.canonical_key if not threat.canonical_key.startswith('TI-') else ''
    if not key:
        adv = threat.advisories.order_by('pk').values_list('key', flat=True).first()
        key = adv or ''
    from urllib.parse import urlencode
    return reverse('threat_exposure:intel_affected') + ('?' + urlencode({'advisory': key, 'status': 'all'})
                                                        if key else '')
