"""Assessment wizard pages (118.15): /threat-exposure/<customer>/wizard/.

The same wizard the onboarding steps start, reachable for existing customers.
Every view goes through threat_exposure.access and needs the module and the
"Assessment wizard" switch; the rules live in threat_exposure.wizard.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, provenance as prov_service, vocab
from .inputs import customer_locations
from .forms_wizard import ExternalConfirmForm, WizardProfileForm
from .models import (Assessment, BusinessProfile, ControlAssessment, ControlDefinition, DataClassificationRecord,
                     ExternalService, Questionnaire, ReusableAnswerSet, WizardComment)
from .wizard import answers, questionnaire, sections as S, service

VIEW = service.VIEW_PERM
EDIT = service.EDIT_PERM
TEMPLATES_PERM = 'threat_manage_templates'
STATE_CHOICES = [(k, label) for k, label in vocab.TECHNICAL_STATES if k != 'stale']
TONES = {'verified_effective': 'done', 'enabled_unverified': 'info', 'partially_implemented': 'warn',
         'compensating_control': 'warn', 'monitoring_only': 'warn', 'missing': 'danger', 'misconfigured': 'danger',
         'failed': 'danger', 'unknown': 'neutral', 'not_applicable': 'neutral', 'stale': 'warn'}


def _require_wizard():
    if not access.feature_enabled('wizard_enabled'):
        raise Http404('The assessment wizard is turned off.')


def _errors(exc):
    return ' '.join(getattr(exc, 'messages', None) or [str(exc)])


def _perms(user, org):
    from .ai import core as ai_core
    return {'can_edit': access.has_perm(user, org, EDIT),
            'can_create': access.has_perm(user, org, service.CREATE_PERM),
            'can_verify': access.has_perm(user, org, service.APPROVE_PERM),
            'can_evidence': access.has_perm(user, org, service.EVIDENCE_PERM),
            'can_confirm': access.has_perm(user, org, prov_service.CONFIRM_PERM),
            'ai_draft_available': ai_core.available(user, org, drafting=True),
            'ai_available': ai_core.available(user, org),
            'questionnaires_on': questionnaire.enabled()}


def _technicians(org):
    """Users who may edit assessments here (for assignment), bounded."""
    User = get_user_model()
    out = []
    from django.db.models import Q

    from accounts.models import UserType
    staff = Q(is_superuser=True) | Q(profile__user_type=UserType.STAFF)
    for u in User.objects.filter(staff, is_active=True).select_related('profile').order_by('username')[:100]:
        if access.is_msp_staff(u) and access.has_perm(u, org, EDIT):
            out.append(u)
    return out


@access.require_org_perm(VIEW)
def wizard_home(request, org_id):
    _require_wizard()
    org = request.threat_org
    a = service.current(org)
    ctx = dict(_perms(request.user, org), org=org, assessment=a, last=service.latest(org))
    if a is not None:
        states = service.section_states(a)
        rows, percent, facts = service.progress(org, a, states=states)
        ctx.update(rows=rows, percent=percent, technicians=_technicians(org) if ctx['can_create'] else [],
                   questionnaires=Questionnaire.objects.filter(organization=org).select_related('recipient')[:20],
                   answer_sets=ReusableAnswerSet.objects.filter(is_active=True),
                   locations=list(customer_locations(org).order_by('name')[:200]),
                   portal_users=_portal_users(org) if ctx['questionnaires_on'] else [],
                   customer_sections=[S.SECTIONS[k] for k in S.CUSTOMER_SECTIONS],
                   unconfirmed=_unconfirmed_count(org))
    return render(request, 'threat_exposure/wizard/home.html', ctx)


def _portal_users(org):
    from accounts.models import Membership
    return [m.user for m in Membership.objects.filter(organization=org, is_active=True).select_related('user')
            .order_by('user__username')[:200] if not access.is_msp_staff(m.user)]


def _unconfirmed_count(org):
    pv = vocab.UNCONFIRMED_PROVENANCE
    return (ControlAssessment.objects.filter(organization=org, provenance__in=pv).count()
            + DataClassificationRecord.objects.filter(organization=org, provenance__in=pv).count()
            + BusinessProfile.objects.filter(organization=org, provenance__in=pv).count()
            + ExternalService.objects.filter(organization=org, provenance__in=pv).count())


@require_POST
@access.require_org_perm(service.CREATE_PERM)
def wizard_start(request, org_id):
    _require_wizard()
    org = request.threat_org
    try:
        service.start(request.user, org, request=request)
        messages.success(request, 'Assessment started. Values already known to Clientst0r were pre-filled.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard', org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def wizard_prefill(request, org_id):
    _require_wizard()
    org = request.threat_org
    out = service.run_prefill(request.user, org, request=request)
    messages.success(request, 'Pre-filled from existing records: ' + '; '.join(f'{k}: {v}' for k, v in out.items()))
    return redirect('threat_exposure:wizard', org_id=org.pk)


def _open_assessment(org):
    a = service.current(org)
    if a is None:
        raise Http404('No open assessment.')
    return a


@require_POST
@access.require_org_perm(service.CREATE_PERM)
def wizard_assign(request, org_id):
    _require_wizard()
    org = request.threat_org
    a = _open_assessment(org)
    pk = request.POST.get('assignee') or ''
    assignee = get_object_or_404(get_user_model(), pk=pk, is_active=True) if pk else None
    try:
        service.assign(request.user, a, request.POST.get('section', ''), assignee, request=request)
        messages.success(request, 'Section assigned.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard', org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def wizard_status(request, org_id):
    _require_wizard()
    org = request.threat_org
    action = request.POST.get('action')
    try:
        if action in ('approve', 'return'):
            a = get_object_or_404(Assessment, organization=org, status='in_review')
            service.approve(request.user, a, action, request.POST.get('note', ''), request=request)
            messages.success(request, 'Assessment approved.' if action == 'approve' else 'Sent back for changes.')
        elif action == 'submit':
            service.submit_for_review(request.user, _open_assessment(org), request=request)
            messages.success(request, 'Submitted for review.')
        elif action in ('done', 'in_progress', 'skipped'):
            service.mark_section(request.user, _open_assessment(org), request.POST.get('section', ''), action,
                                 reason=request.POST.get('reason', ''), request=request)
            messages.success(request, 'Section updated.')
        else:
            raise Http404('Unknown action.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard', org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def wizard_gate(request, org_id, section):
    _require_wizard()
    org = request.threat_org
    if section not in ('external', 'remote'):
        raise Http404('No gating question.')
    try:
        service.set_gate(request.user, _open_assessment(org), section, request.POST.get('answer', ''),
                         justification=request.POST.get('justification', ''), request=request)
        messages.success(request, 'Answer recorded.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard_section', org_id=org.pk, section=section)


def _int(v):
    try:
        return None if v in (None, '') else max(0, int(v))
    except (TypeError, ValueError):
        return None


@access.require_org_perm(VIEW)
def wizard_section(request, org_id, section):
    _require_wizard()
    org = request.threat_org
    sec = S.get(section)
    if sec is None:
        raise Http404('Unknown section.')
    a = _open_assessment(org)
    states = service.section_states(a)
    facts = S.load_facts(org, service.gates(states))
    cond, reason = S.condition(sec, facts)
    perms = _perms(request.user, org)
    ctx = dict(perms, org=org, assessment=a, section=sec, state=states[section], condition=cond, reason=reason,
               comments=WizardComment.objects.filter(assessment=a, section=section, control__isnull=True)
               .select_related('created_by', 'attachment'),
               sections=list(S.SECTIONS.values()), state_choices=STATE_CHOICES)
    if sec.kind in ('profile', 'classification'):
        parts = ('profile',) if sec.kind == 'profile' else ('data',)
        if request.method == 'POST':
            if not perms['can_edit']:
                raise PermissionDenied('Editing needs the "Edit assessments" permission.')
            form = WizardProfileForm(request.POST, parts=parts, can_verify=perms['can_verify'])
            if form.is_valid():
                p = 'technician_verified' if form.cleaned_data.get('verified') else 'manual'
                try:
                    if sec.kind == 'profile':
                        answers.save_profile(request.user, org, form.profile_values(), provenance=p, request=request)
                    else:
                        for key, present in form.class_values().items():
                            answers.save_classification(request.user, org, key, present, provenance=p,
                                                        request=request)
                    service.mark_section(request.user, a, section,
                                         'done' if request.POST.get('done') else 'in_progress', request=request)
                    messages.success(request, 'Saved. You can leave and resume at any time.')
                    return _after_save(request, org, section)
                except (PermissionDenied, ValidationError) as exc:
                    form.add_error(None, _errors(exc))
        else:
            form = WizardProfileForm(initial=WizardProfileForm.initial_for(org), parts=parts,
                                     can_verify=perms['can_verify'])
        ctx['form'] = form
        if sec.kind == 'profile':
            ctx['profile'] = BusinessProfile.objects.filter(organization=org).first()
        else:
            ctx['class_records'] = {r.classification: r for r in DataClassificationRecord.objects.filter(
                organization=org)}
    elif sec.kind == 'external':
        ctx['services'] = ExternalService.objects.filter(organization=org, is_archived=False).order_by('name')
        ctx['gate_form'] = ExternalConfirmForm(initial={'has_external': service.gates(states).get('external', '')})
    else:
        rows = service.section_rows(org, sec, facts) if cond == S.SHOW else []
        if request.method == 'POST' and cond == S.SHOW:
            if not perms['can_edit']:
                raise PermissionDenied('Editing needs the "Edit assessments" permission.')
            items = []
            for control, row in rows:
                state = request.POST.get(f'ctl-{control.key}')
                if state is None:
                    continue
                values = {'state': state, 'justification': request.POST.get(f'just-{control.key}', ''),
                          'coverage_numerator': _int(request.POST.get(f'num-{control.key}')),
                          'coverage_denominator': _int(request.POST.get(f'den-{control.key}'))}
                verify = bool(request.POST.get(f'ver-{control.key}'))
                if row is not None and not verify and row.state == state and \
                        row.justification == values['justification'].strip() and \
                        row.coverage_numerator == values['coverage_numerator'] and \
                        row.coverage_denominator == values['coverage_denominator']:
                    continue  # unchanged: keep its provenance (pre-filled, AI, customer)
                if row is None and state == 'unknown' and not verify:
                    continue
                items.append((control, values, verify))
            saved, errors = service.save_section(request.user, org, a, section, items, request=request)
            if request.POST.get('done') and not errors:
                service.mark_section(request.user, a, section, 'done', request=request)
            for key, msg in errors.items():
                messages.error(request, f'{key}: {msg}')
            messages.success(request, f'{len(saved)} answer(s) saved. You can leave and resume at any time.')
            if not errors:
                return _after_save(request, org, section)
            rows = service.section_rows(org, sec, facts)
        groups = {}
        for control, row in rows:
            groups.setdefault(control.group or vocab.CATEGORY_LABELS.get(control.category, ''), []).append({
                'control': control, 'row': row, 'state': row.state if row else 'unknown',
                'tone': TONES.get(row.display_state if row else 'unknown', 'neutral'),
                'display': vocab.CONTROL_STATE_LABELS.get(row.display_state if row else 'unknown', ''),
                'provenance': row.get_provenance_display() if row else 'Not recorded',
                'unconfirmed': bool(row and row.is_unconfirmed)})
        ctx['groups'] = list(groups.items())
        if sec.key == 'remote':
            from .models import RemoteAccessMethod
            ctx['methods'] = RemoteAccessMethod.objects.filter(organization=org).order_by('name')[:50]
    return render(request, 'threat_exposure/wizard/section.html', ctx)


def _after_save(request, org, section):
    if request.POST.get('save_and_exit'):
        return redirect('threat_exposure:wizard', org_id=org.pk)
    keys = list(S.SECTION_KEYS)
    nxt = keys[keys.index(section) + 1] if section in keys and keys.index(section) + 1 < len(keys) else None
    if request.POST.get('next') and nxt:
        return redirect('threat_exposure:wizard_section', org_id=org.pk, section=nxt)
    return redirect('threat_exposure:wizard_section', org_id=org.pk, section=section)


@require_POST
@access.require_org_perm(EDIT)
def wizard_bulk(request, org_id, section):
    _require_wizard()
    org = request.threat_org
    sec = S.get(section)
    if sec is None or sec.kind != 'controls':
        raise Http404('Unknown section.')
    a = _open_assessment(org)
    keys = request.POST.getlist('selected')
    allowed = {c.key: c for c in S.controls_for(sec)}
    controls = [allowed[k] for k in keys if k in allowed]
    if not controls:
        messages.error(request, 'Select at least one control.')
        return redirect('threat_exposure:wizard_section', org_id=org.pk, section=section)
    action = request.POST.get('bulk_action', 'state')
    try:
        if action == 'confirm':
            rows = list(ControlAssessment.objects.filter(organization=org, control__in=controls, scope_kind='customer',
                                                         provenance__in=vocab.UNCONFIRMED_PROVENANCE))
            done = prov_service.confirm(request.user, rows, note='Bulk confirmation in the wizard', request=request)
            messages.success(request, f'{len(done)} value(s) confirmed.')
        else:
            saved, errors = service.bulk_update(request.user, org, a, controls, request.POST.get('bulk_state', ''),
                                                justification=request.POST.get('bulk_justification', ''),
                                                verify=bool(request.POST.get('bulk_verify')), request=request)
            for key, msg in errors.items():
                messages.error(request, f'{key}: {msg}')
            messages.success(request, f'{len(saved)} control(s) updated.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard_section', org_id=org.pk, section=section)


@access.require_org_perm(VIEW)
def wizard_question(request, org_id, section, control_key):
    _require_wizard()
    org = request.threat_org
    sec = S.get(section)
    if sec is None:
        raise Http404('Unknown section.')
    a = _open_assessment(org)
    control = get_object_or_404(ControlDefinition, key=control_key, is_active=True,
                                category__in=sec.categories or ['-'])
    if request.method == 'POST':
        try:
            service.add_comment(request.user, a, section, request.POST.get('body', ''), control=control,
                                upload=request.FILES.get('evidence'), request=request)
            messages.success(request, 'Comment added.')
            return redirect('threat_exposure:wizard_question', org_id=org.pk, section=section,
                            control_key=control.key)
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, _errors(exc))
    from .models import Observation
    row = ControlAssessment.objects.filter(organization=org, control=control, scope_kind='customer').first()
    return render(request, 'threat_exposure/wizard/question.html', dict(
        _perms(request.user, org), org=org, assessment=a, section=sec, control=control, row=row,
        comments=WizardComment.objects.filter(assessment__organization=org, control=control)
        .select_related('created_by', 'attachment'),
        observations=Observation.objects.filter(organization=org, control=control).order_by('-observed_at')[:20]))


@require_POST
@access.require_org_perm(EDIT)
def wizard_apply_set(request, org_id):
    _require_wizard()
    org = request.threat_org
    a = _open_assessment(org)
    answer_set = get_object_or_404(ReusableAnswerSet, pk=request.POST.get('answer_set') or 0, is_active=True)
    location = None
    if answer_set.kind == 'location':
        from .inputs import customer_locations
        location = get_object_or_404(customer_locations(org), pk=request.POST.get('location') or 0)
    try:
        written, skipped = service.apply_answer_set(request.user, org, answer_set, location=location, assessment=a,
                                                    request=request)
        messages.success(request, f'"{answer_set.name}" applied: {len(written)} answer(s) written'
                                  + (f', {len(skipped)} skipped' if skipped else '') + '.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard', org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def wizard_questionnaire_send(request, org_id):
    _require_wizard()
    org = request.threat_org
    pk = request.POST.get('recipient') or 0
    recipient = get_user_model().objects.filter(pk=pk, is_active=True).first()
    try:
        from django.utils.dateparse import parse_date
        questionnaire.send(request.user, org, recipient, request.POST.getlist('sections'),
                           message=request.POST.get('message', ''),
                           due_on=parse_date(request.POST.get('due_on') or '') or None, request=request)
        messages.success(request, 'Questionnaire sent. The customer answers it in the portal.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _errors(exc))
    return redirect('threat_exposure:wizard', org_id=org.pk)


@access.require_org_perm(VIEW)
def wizard_questionnaire(request, org_id, pk):
    _require_wizard()
    org = request.threat_org
    q = get_object_or_404(Questionnaire.objects.select_related('recipient'), organization=org, pk=pk)
    if request.method == 'POST':
        try:
            questionnaire.close(request.user, q, request=request)
            messages.success(request, 'Questionnaire closed.')
        except PermissionDenied as exc:
            messages.error(request, _errors(exc))
        return redirect('threat_exposure:wizard_questionnaire', org_id=org.pk, pk=q.pk)
    controls = {c.key: c for c in ControlDefinition.objects.filter(key__in=list(q.responses or {}))}
    rows = []
    for key, val in (q.responses or {}).items():
        if isinstance(val, dict) and key in controls:
            rows.append({'label': controls[key].title, 'answer': dict(questionnaire.CUSTOMER_STATES).get(
                val.get('state'), val.get('state')), 'note': val.get('note', '')})
        elif key.startswith('class:'):
            rows.append({'label': dict(vocab.DATA_CLASSIFICATIONS).get(key[6:], key), 'answer': 'Yes' if val else 'No',
                         'note': ''})
        elif key == 'profile' and isinstance(val, dict):
            for f, v in val.items():
                rows.append({'label': f.replace('_', ' ').capitalize(), 'answer': v, 'note': ''})
    return render(request, 'threat_exposure/wizard/questionnaire.html', dict(
        _perms(request.user, org), org=org, q=q, rows=rows))


# --- confirming AI-suggested and customer self-reported values ----------------------------

@access.require_org_perm(VIEW)
def wizard_confirm(request, org_id):
    _require_wizard()
    org = request.threat_org
    pv = vocab.UNCONFIRMED_PROVENANCE
    models = {'control': ControlAssessment, 'classification': DataClassificationRecord, 'profile': BusinessProfile,
              'service': ExternalService}
    if request.method == 'POST':
        objs = []
        for token in request.POST.getlist('selected'):
            kind, _sep, pk = token.partition(':')
            model = models.get(kind)
            if model is None or not pk.isdigit():
                continue
            obj = model.objects.filter(organization=org, pk=int(pk), provenance__in=pv).first()
            if obj is not None:
                objs.append(obj)
        try:
            if request.POST.get('action') == 'reject':
                n = 0
                for obj in objs:
                    if isinstance(obj, ControlAssessment) and obj.provenance == 'ai_suggested':
                        answers.reject_ai_control(request.user, obj, request=request)
                        n += 1
                messages.success(request, f'{n} AI suggestion(s) rejected (back to Unknown).')
            else:
                done = prov_service.confirm(request.user, objs, note=request.POST.get('note', ''), request=request)
                messages.success(request, f'{len(done)} value(s) confirmed.')
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, _errors(exc))
        return redirect('threat_exposure:wizard_confirm', org_id=org.pk)
    items = []
    for r in ControlAssessment.objects.filter(organization=org, provenance__in=pv).select_related('control'):
        items.append({'token': f'control:{r.pk}', 'label': r.control.title, 'kind': 'Control',
                      'value': r.get_state_display(), 'provenance': r.get_provenance_display(),
                      'sources': r.provenance_sources, 'ai': r.provenance == 'ai_suggested'})
    for r in DataClassificationRecord.objects.filter(organization=org, provenance__in=pv):
        items.append({'token': f'classification:{r.pk}', 'label': str(r), 'kind': 'Data classification',
                      'value': {True: 'Held', False: 'Not held'}.get(r.present, 'Unknown'),
                      'provenance': r.get_provenance_display(), 'sources': r.provenance_sources, 'ai': False})
    for r in BusinessProfile.objects.filter(organization=org, provenance__in=pv):
        items.append({'token': f'profile:{r.pk}', 'label': 'Business risk profile', 'kind': 'Profile',
                      'value': '', 'provenance': r.get_provenance_display(), 'sources': r.provenance_sources,
                      'ai': False})
    for r in ExternalService.objects.filter(organization=org, provenance__in=pv):
        items.append({'token': f'service:{r.pk}', 'label': r.name, 'kind': 'External service',
                      'value': f'{r.get_exposure_display()}', 'provenance': r.get_provenance_display(),
                      'sources': r.provenance_sources, 'ai': False})
    return render(request, 'threat_exposure/wizard/confirm.html', dict(_perms(request.user, org), org=org,
                                                                        items=items))


# --- install-wide reusable location profiles and security standards ------------------------

@access.require_install_perm(TEMPLATES_PERM)
def answer_sets(request):
    _require_wizard()
    if request.method == 'POST':
        kind = request.POST.get('kind')
        name = (request.POST.get('name') or '').strip()
        if kind not in dict(ReusableAnswerSet.KINDS) or not name:
            messages.error(request, 'Choose a kind and a name.')
        elif ReusableAnswerSet.objects.filter(kind=kind, name=name).exists():
            messages.error(request, 'A set with this name exists.')
        else:
            s = ReusableAnswerSet.objects.create(kind=kind, name=name[:200], created_by=request.user,
                                                 updated_by=request.user)
            from . import audit
            audit.record(request.user, 'create', s, f'Reusable set "{s}" created', event='threat_answer_set_changed')
            return redirect('threat_exposure:answer_set_edit', pk=s.pk)
    return render(request, 'threat_exposure/wizard/answer_sets.html', {
        'sets': ReusableAnswerSet.objects.all(), 'kinds': ReusableAnswerSet.KINDS})


@access.require_install_perm(TEMPLATES_PERM)
def answer_set_edit(request, pk):
    _require_wizard()
    from . import audit
    s = get_object_or_404(ReusableAnswerSet, pk=pk)
    controls = service.answer_set_controls(s.kind)
    if request.method == 'POST':
        before = dict(s.answers or {})
        out = {}
        for c in controls:
            state = request.POST.get(f'ctl-{c.key}', '')
            if state and state != 'unknown' and state in dict(STATE_CHOICES):
                if state == 'verified_effective':
                    continue  # a reusable set never verifies anything
                just = (request.POST.get(f'just-{c.key}') or '').strip()
                if state == 'not_applicable' and not just:
                    messages.error(request, f'{c.title}: not applicable needs a justification.')
                    continue
                out[c.key] = {'state': state, 'justification': just[:1000]}
        s.answers = out
        s.description = (request.POST.get('description') or '')[:2000]
        s.is_active = bool(request.POST.get('is_active'))
        s.updated_by = request.user
        s.save()
        audit.record(request.user, 'update', s, f'Reusable set "{s}" saved', event='threat_answer_set_changed',
                     changes=audit.diff(before, out))
        messages.success(request, 'Saved.')
        return redirect('threat_exposure:answer_set_edit', pk=s.pk)
    rows = [{'control': c, 'value': (s.answers or {}).get(c.key, {})} for c in controls]
    return render(request, 'threat_exposure/wizard/answer_set_edit.html', {
        'set': s, 'rows': rows, 'state_choices': [(k, label) for k, label in STATE_CHOICES
                                                  if k != 'verified_effective']})
