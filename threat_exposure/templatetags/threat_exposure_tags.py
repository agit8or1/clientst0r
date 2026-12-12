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
