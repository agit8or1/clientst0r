"""Customer questionnaires in the portal (118.15, section 26).

Routed from portal/urls.py behind portal_required. 404 unless the module
and its "Customer questionnaires" switch are on. A portal user sees only the
questionnaires addressed to them at their active customer; every answer is
stored as customer self-reported (threat_exposure.wizard.questionnaire).
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from . import vocab
from .wizard import questionnaire


def _org(request):
    if not questionnaire.enabled():
        raise Http404('Not available')
    return request.portal_membership.organization


def portal_questionnaires(request):
    org = _org(request)
    response = render(request, 'threat_exposure/wizard/portal_list.html', {
        'organization': org, 'questionnaires': questionnaire.for_portal_user(request.user, org)})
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
        'organization': org, 'q': q, 'sections': questionnaire.questions(q), 'responses': q.responses or {},
        'states': questionnaire.CUSTOMER_STATES, 'classes': vocab.DATA_CLASSIFICATIONS,
        'revenue_choices': [c for c in BusinessProfile.REVENUE_DEPENDENCY if c[0] != 'unknown']})
    response['Cache-Control'] = 'no-store, private'
    return response
