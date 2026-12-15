"""Template tags of Threat & Exposure (118.16).

    {% threat_risk_summary organization %}   compact risk summary on the Customer 360
                                              overview (MSP staff with threat_view_scores)
    request|te_portal_risk                    True when the portal shows "Security risk"
    request|te_portal_decisions               True when the portal shows "Risk decisions" (118.22)
"""
from django import template
from django.urls import reverse

register = template.Library()


@register.inclusion_tag('threat_exposure/overview/_summary_tag.html', takes_context=True)
def threat_risk_summary(context, organization):
    """Reads the latest stored score only; nothing is computed while the page renders."""
    from threat_exposure import access, overview
    from threat_exposure.views_overview import section_visible, workspace_url
    request = context.get('request')
    if request is None or organization is None or not section_visible(request, organization):
        return {'show': False}
    s = overview.risk_summary(organization, staff=True)
    from threat_exposure.models import ScoringConfig
    thresholds = ScoringConfig.get().band_thresholds if s.get('score') is not None else None
    can_details = access.has_perm(request.user, organization, 'threat_view_details')
    return {
        'show': True, 's': s, 'staff': True, 'g': overview.gauge(s.get('score'), thresholds, s.get('uncertainty')),
        'section_url': workspace_url(organization), 'can_details': can_details,
        'why_url': reverse('threat_exposure:overview_why', args=[organization.pk]) if can_details else '',
    }


@register.filter
def te_portal_questionnaires(request):
    from threat_exposure.portal_views import portal_questionnaires_visible
    try:
        return portal_questionnaires_visible(request)
    except Exception:  # noqa: BLE001 - a portal link never breaks the page
        return False


@register.filter
def te_portal_risk(request):
    from threat_exposure.portal_views import portal_risk_visible
    try:
        return portal_risk_visible(request)
    except Exception:  # noqa: BLE001 - a portal link never breaks the page
        return False


@register.filter
def te_portal_decisions(request):
    """118.22: True when risk decisions await or were addressed to this portal user."""
    from threat_exposure.portal_views import portal_decisions_visible
    try:
        return portal_decisions_visible(request)
    except Exception:  # noqa: BLE001 - a portal link never breaks the page
        return False


def _ti_visible(request, org_id):
    """119.15: MSP staff with threat_view_details at the customer, the module
    and "Threat intelligence" on. Fails closed."""
    from threat_exposure import access
    try:
        if request is None or org_id is None or not access.intel_feature_enabled():
            return False
        user = request.user
        return access.is_msp_staff(user) and access.has_perm(user, org_id, access.INTEL_IMPACT_PERM)
    except Exception:  # noqa: BLE001 - a panel never breaks the page
        return False


@register.inclusion_tag('threat_exposure/ti/_c360_card.html', takes_context=True)
def threat_intel_summary(context, organization):
    """119.15: compact Threat Intelligence summary on the Customer 360
    overview, from stored matches and scores only."""
    request = context.get('request')
    if organization is None or not _ti_visible(request, organization.pk):
        return {'show': False}
    from threat_exposure import ti_views_data as data
    return {'show': True, 'org': organization, 's': data.customer_summary(organization)}


@register.inclusion_tag('threat_exposure/ti/_record_panel.html', takes_context=True)
def threat_intel_record_panel(context, record, kind='asset'):
    """119.15: threats matched with one asset, external service or business
    application (kind 'application': a customer360 BusinessApplication)."""
    request = context.get('request')
    if record is None:
        return {'show': False}
    org_id = (getattr(getattr(record, 'service', None), 'organization_id', None) if kind == 'application'
              else getattr(record, 'organization_id', None))
    if not _ti_visible(request, org_id):
        return {'show': False}
    from threat_exposure import intel
    from threat_exposure import ti_views_data as data
    key = {'service': 'service', 'application': 'application'}.get(kind, 'asset')
    rows = data.record_matches(**{key: record})
    for m in rows:
        m.tone = intel.STATUS_TONE.get(m.status, 'neutral')
        m.why = data.match_explanation(m)
    return {'show': True, 'rows': rows, 'record': record, 'org_id': org_id, 'kind': key}
