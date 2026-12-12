"""118.16: the customer's own risk summary in the portal.

Shown only while the module, the "Customer risk dashboard" and the
"Customer-facing risk visibility" switches are on and the portal user holds
threat_view_scores at the active customer (threat_exposure.access enforces the
customer rules). Customers see the FINAL score only: no engine score, no AI
adjustment line, no conservative estimate, no internal notes, no scopes,
addresses or other sensitive infrastructure detail, and no links to staff pages."""
from django.http import Http404
from django.shortcuts import render

from . import access, overview

PERM = 'threat_view_scores'


def portal_risk_visible(request):
    m = getattr(request, 'portal_membership', None)
    if m is None:
        return False
    memo = getattr(request, '_te_portal_risk', None)
    if memo is None:
        memo = bool(access.feature_enabled('customer_visibility_enabled')
                    and access.feature_enabled('customer_dashboard_enabled')
                    and access.has_perm(request.user, m.organization, PERM))
        try:
            request._te_portal_risk = memo
        except AttributeError:
            pass
    return memo


def _customer_categories(cats):
    """Category rows without control-level or scope detail."""
    keep = ('key', 'label', 'residual', 'band', 'applicable', 'completeness', 'direction', 'delta')
    return [{k: c.get(k) for k in keep} for c in cats]


def portal_risk(request):
    if not portal_risk_visible(request):
        raise Http404('Not available')
    org = request.portal_membership.organization
    d = overview.dashboard(org, staff=False)
    for c in d.get('contributors') or ():
        c['url'] = ''
    ctx = {'organization': org, 'current': 'te_risk', 's': d, 'g': d['gauge'], 'staff': False,
           'trend': d['trend'], 'categories': _customer_categories(d.get('categories') or []),
           'bands': d['bands']}
    response = render(request, 'threat_exposure/overview/portal.html', ctx)
    response['Cache-Control'] = 'no-store, private'
    return response
