"""Threat & Exposure pages in the customer portal (routed from portal/urls.py
behind portal_required):

* the customer risk summary (118.16);
* customer questionnaires (118.15).

118.16: the customer's own risk summary in the portal.

Shown only while the module, the "Customer risk dashboard" and the
"Customer-facing risk visibility" switches are on and the portal user holds
threat_view_scores at the active customer (threat_exposure.access enforces the
customer rules). Customers see the FINAL score only: no engine score, no AI
adjustment line, no conservative estimate, no internal notes, no scopes,
addresses or other sensitive infrastructure detail, and no links to staff pages.

Customer questionnaires in the portal (118.15, section 26).

Routed from portal/urls.py behind portal_required. 404 unless the module
and its "Customer questionnaires" switch are on. A portal user sees only the
questionnaires addressed to them at their active customer; every answer is
stored as customer self-reported (threat_exposure.wizard.questionnaire).
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from . import access, overview, vocab
from .wizard import questionnaire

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
    # 118.23: link to the released customer reports.
    from .views_reports import portal_reports_visible
    ctx['reports_visible'] = portal_reports_visible(request)
    # 119.28: the customer's current threats (off by default).
    from .views_ti_workflows import portal_intel_visible
    ctx['intel_visible'] = portal_intel_visible(request)
    response = render(request, 'threat_exposure/overview/portal.html', ctx)
    response['Cache-Control'] = 'no-store, private'
    return response


# --- Customer questionnaires (118.15) ---

def _org(request):
    if not questionnaire.enabled():
        raise Http404('Not available')
    return request.portal_membership.organization


def portal_questionnaires_visible(request):
    """The portal menu link: questionnaires switched on and at least one
    addressed to this portal user at the active customer (memoized)."""
    m = getattr(request, 'portal_membership', None)
    if m is None:
        return False
    memo = getattr(request, '_te_portal_questionnaires', None)
    if memo is None:
        memo = bool(questionnaire.enabled()
                    and questionnaire.for_portal_user(request.user, m.organization).exists())
        try:
            request._te_portal_questionnaires = memo
        except AttributeError:
            pass
    return memo


def portal_questionnaires(request):
    org = _org(request)
    response = render(request, 'threat_exposure/wizard/portal_list.html', {
        'organization': org, 'current': 'threat_questionnaires',
        'questionnaires': questionnaire.for_portal_user(request.user, org)})
    response['Cache-Control'] = 'no-store, private'
    return response


def portal_questionnaire(request, pk):
    org = _org(request)
    q = get_object_or_404(questionnaire.for_portal_user(request.user, org), pk=pk)
    if request.method == 'POST':
        try:
            written, kept = questionnaire.submit(q, request.user, request.POST, final=bool(request.POST.get('submit')),
                                                 request=request)
            messages.success(request, 'Thank you. Your answers were saved' + (' and sent.' if q.status == 'submitted'
                                                                              else '; you can finish later.'))
            return redirect('portal:threat_questionnaire', pk=q.pk)
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, ' '.join(getattr(exc, 'messages', None) or [str(exc)]))
    from .models import BusinessProfile
    response = render(request, 'threat_exposure/wizard/portal_form.html', {
        'organization': org, 'q': q, 'current': 'threat_questionnaires', 'sections': questionnaire.questions(q), 'responses': q.responses or {},
        'states': questionnaire.CUSTOMER_STATES, 'classes': vocab.DATA_CLASSIFICATIONS,
        'revenue_choices': [c for c in BusinessProfile.REVENUE_DEPENDENCY if c[0] != 'unknown']})
    response['Cache-Control'] = 'no-store, private'
    return response


# --- Risk decision acknowledgements (118.22) ---
# 404 unless the module and its "Electronic acknowledgement" switch are on. A
# portal user sees only the decisions addressed to them at their active
# customer (threat_exposure.acceptance.for_portal_user), with the exact text
# staff reviewed and sent; nothing else of the record.

def portal_decisions_visible(request):
    m = getattr(request, 'portal_membership', None)
    if m is None:
        return False
    memo = getattr(request, '_te_portal_decisions', None)
    if memo is None:
        from . import acceptance
        memo = bool(acceptance.ack_enabled() and acceptance.for_portal_user(request.user, m.organization).exists())
        try:
            request._te_portal_decisions = memo
        except AttributeError:
            pass
    return memo


def _decisions_org(request):
    from . import acceptance
    if not acceptance.ack_enabled():
        raise Http404('Not available')
    return request.portal_membership.organization


def portal_decisions(request):
    from . import acceptance
    org = _decisions_org(request)
    response = render(request, 'threat_exposure/acceptance/portal_list.html', {
        'organization': org, 'current': 'threat_decisions', 'rows': acceptance.for_portal_user(request.user, org)})
    response['Cache-Control'] = 'no-store, private'
    return response


def portal_decision(request, pk):
    from . import acceptance
    org = _decisions_org(request)
    exc = get_object_or_404(acceptance.for_portal_user(request.user, org), pk=pk)
    if request.method == 'POST':
        try:
            acceptance.respond(request.user, exc, accept=request.POST.get('answer') == 'acknowledge',
                               name=request.POST.get('name', ''), shown_hash=request.POST.get('text_hash', ''),
                               note=request.POST.get('note', ''), http_request=request)
            messages.success(request, 'Thank you. Your answer was recorded.')
            return redirect('portal:threat_decision', pk=exc.pk)
        except (PermissionDenied, ValidationError, acceptance.AcceptanceUnavailable) as e:
            messages.error(request, ' '.join(getattr(e, 'messages', None) or [str(e)]))
    response = render(request, 'threat_exposure/acceptance/portal_detail.html', {
        'organization': org, 'current': 'threat_decisions', 'e': exc, 'disclaimer': acceptance.DISCLAIMER,
        'open': exc.ack_status == 'requested' and exc.in_force})
    response['Cache-Control'] = 'no-store, private'
    return response
