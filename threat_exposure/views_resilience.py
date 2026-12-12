"""Shared pages of the backup, monitoring and governance areas (118.12-118.14):
editing one control answer, applying pre-fill and category-level not
applicable. Every view goes through threat_exposure.access; nothing reads an
outside service while a page renders."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, applicability, vocab
from .forms import CategoryNAForm
from .forms_resilience import ControlAnswerForm
from .models import CategoryApplicabilityDecision, ControlAssessment, ControlDefinition, Observation
from .resilience import capture

AREA_URLS = {'backup': 'threat_exposure:backup_home', 'monitoring': 'threat_exposure:monitoring_home',
             'governance': 'threat_exposure:governance_home'}


def suggestions_for(org, area):
    if area == 'backup':
        from .resilience import backup
        return backup.suggestions(org)
    if area == 'monitoring':
        from .resilience import monitoring
        return monitoring.suggestions(org)
    from .resilience import governance
    return governance.suggestions(org)


def facts_for(org):
    from .resilience.governance import _facts
    return _facts(org)


def area_context(request, org, area, suggestions):
    conf = capture.area_or_404(area)
    user = request.user
    sections = capture.area_rows(org, area, suggestions, facts=facts_for(org))
    decisions = applicability.open_decisions(org, conf['categories'])
    for sec in sections:
        sec['decision'] = decisions.get(sec['category'])
        sec['scored'] = sec['category'] in vocab.CATEGORY_KEYS
    return {
        'org': org, 'area': area, 'area_conf': conf, 'areas': capture.AREAS, 'sections': sections,
        'counts': capture.summary_counts(sections), 'suggestions': suggestions,
        'can_edit': access.has_perm(user, org, capture.EDIT_PERM),
        'can_verify': access.has_perm(user, org, capture.VERIFY_PERM),
        'can_approve_na': access.has_perm(user, org, applicability.APPROVE_PERM),
        'can_sensitive': access.has_perm(user, org, capture.SENSITIVE_PERM),
        'na_form': CategoryNAForm(),
    }


@access.require_org_perm(capture.VIEW_PERM)
def control_edit(request, org_id, area, key):
    org = request.threat_org
    conf = capture.area_or_404(area)
    control = get_object_or_404(ControlDefinition, key=key, is_active=True)
    if control.category not in conf['categories']:
        raise Http404('No such control on this page.')
    scope_kind, location = capture.parse_scope(org, request.GET.get('scope') or request.POST.get('scope'))
    from .models.controls import scope_key_for
    ca = ControlAssessment.objects.filter(organization=org, control=control, scope_key=scope_key_for(
        scope_kind, location_id=location.pk if location else None)).first()
    can_edit = access.has_perm(request.user, org, capture.EDIT_PERM)
    can_verify = access.has_perm(request.user, org, capture.VERIFY_PERM)
    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied('Editing an assessment needs threat_edit_assessments.')
        form = ControlAnswerForm(request.POST, control=control, can_verify=can_verify)
        if form.is_valid():
            try:
                capture.save_answer(request.user, org, control, scope_kind, location, form.cleaned_data,
                                    verify=bool(form.cleaned_data.get('verify')), request=request)
            except ValidationError as exc:
                for f, errs in exc.message_dict.items():
                    form.add_error(f if f in form.fields else None, errs)
            else:
                messages.success(request, f'{control.title} saved.')
                return redirect(AREA_URLS[area], org_id=org.pk)
    else:
        form = ControlAnswerForm(initial=ControlAnswerForm.initial_for(ca), control=control, can_verify=can_verify)
    history = []
    if ca is not None:
        history = list(Observation.objects.filter(organization=org, control_assessment=ca)
                       .order_by('-observed_at', '-pk')[:10])
    suggestion = next((s for s in suggestions_for(org, area) if s.control_key == control.key and
                       s.scope_key == scope_key_for(scope_kind, location_id=location.pk if location else None)),
                      None)
    return render(request, 'threat_exposure/resilience/control_edit.html', {
        'org': org, 'area': area, 'area_conf': conf, 'control': control, 'assessment': ca, 'form': form,
        'scope_label': location.name if location else 'Whole customer',
        'scope_param': capture.scope_param(scope_kind, location), 'can_edit': can_edit, 'history': history,
        'suggestion': suggestion, 'state_tone': capture.state_tone(ca.display_state if ca else 'unknown'),
        'inapplicable_reason': capture.inapplicable_reason(control, facts_for(org)),
    })


@require_POST
@access.require_org_perm(capture.EDIT_PERM)
def prefill_apply(request, org_id, area):
    org = request.threat_org
    capture.area_or_404(area)
    written, skipped = capture.apply_suggestions(request.user, org, suggestions_for(org, area), area=area,
                                                 request=request)
    msg = f'Pre-filled {len(written)} answers from existing records.'
    if skipped:
        msg += f' {len(skipped)} answers entered by a person were kept.'
    messages.success(request, msg)
    return redirect(AREA_URLS[area], org_id=org.pk)


@require_POST
@access.require_org_perm(capture.VIEW_PERM)
def category_na(request, org_id, area, category):
    org = request.threat_org
    conf = capture.area_or_404(area)
    if category not in conf['categories'] or category not in vocab.CATEGORY_KEYS:
        raise Http404('No such category on this page.')
    action = request.POST.get('action', 'request')
    try:
        if action == 'request':
            form = CategoryNAForm(request.POST)
            if not form.is_valid():
                messages.error(request, 'Not applicable needs a documented justification.')
            else:
                applicability.request_na(request.user, org, category, form.cleaned_data['justification'],
                                         request=request)
                messages.success(request, 'Not-applicable request recorded; it counts once another person '
                                          'approves it.')
        elif action in ('approve', 'reject', 'revoke'):
            row = get_object_or_404(CategoryApplicabilityDecision, organization=org, category=category,
                                    pk=request.POST.get('decision_id') or 0)
            row = applicability.decide(request.user, row, action, request.POST.get('note', ''), request=request)
            messages.success(request, f'{row}')
        else:
            raise Http404('Unknown action.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect(AREA_URLS[area], org_id=org.pk)
