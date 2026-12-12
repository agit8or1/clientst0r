"""The assessment wizard inside customer onboarding (118.15, owner
direction 2). Three steps registered after the backup monitoring step, so
the RMM and backup records exist to pre-fill from:

1. ``threat_profile`` - business profile and data classification;
2. ``threat_external`` - internet-facing applications (skipped after the
   technician confirms there are none);
3. ``threat_controls`` - the key customer-wide controls of every section the
   conditions show (Microsoft 365 only with a tenant, remote access only when
   it exists, regulated-data requirements only with a regulated data class).

Each step writes through the wizard answer path into the same records the
category pages edit (owner direction 3), is audited and queues a
recalculation. A step is available only while the module and its "Assessment
wizard" switch are on; otherwise the registry shows "Available once Threat &
Exposure Assessment is enabled" and the step can be skipped. Every answer is
saved per step, so the session can be finished later, and the full wizard
(/threat-exposure/<customer>/wizard/) continues where the steps stop.
"""
from __future__ import annotations

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError

from onboarding.models import OnboardingSession as S
from onboarding.registry import Step, StepError, StepForm, register_step

from . import access
from .forms_wizard import ONBOARDING_STATES, ExternalConfirmForm, WizardProfileForm

EDIT_PERM = 'threat_edit_assessments'
KEY_WEIGHT = 3


class _ThreatStep(Step):
    feature_name = 'Threat & Exposure Assessment'

    def extra_available(self):
        return access.feature_enabled('wizard_enabled')

    def permission_denial(self, user, session):
        if session.client_id and access.has_perm(user, session.client, EDIT_PERM):
            return ''
        return 'You need the "Edit assessments" Threat & Exposure permission at this customer.'

    def _assessment(self, session, user, request):
        from .wizard import service
        if access.has_perm(user, session.client, service.CREATE_PERM):
            return service.start(user, session.client, source='onboarding', request=request)
        return service.current(session.client)


class ProfileStepForm(WizardProfileForm):
    def __init__(self, *args, can_verify=False, **kwargs):
        super().__init__(*args, parts=('profile', 'data'), can_verify=can_verify, **kwargs)


class ThreatProfileStep(_ThreatStep):
    key = 'threat_profile'
    title = 'Threat & exposure: business profile and data'
    summary = ('How the business runs, what downtime costs and which kinds of information it holds. Values already '
               'known to Clientst0r are filled in; Unknown is always a valid answer.')
    form_class = ProfileStepForm

    def initial(self, session):
        return WizardProfileForm.initial_for(session.client) if session.client_id else {}

    def form_kwargs(self, session, user):
        from .wizard.service import APPROVE_PERM
        return {'can_verify': bool(session.client_id and access.has_perm(user, session.client, APPROVE_PERM))}

    def context(self, session, user=None):
        return {'note': 'Answers are written to the customer\'s Threat & Exposure profile and stay editable there '
                        'at any time.'}

    def apply(self, session, cleaned, user, request=None):
        from .wizard import answers
        org = session.client
        self._assessment(session, user, request)
        form = ProfileStepForm(data=None)
        form.cleaned_data = cleaned
        prov = 'technician_verified' if cleaned.get('verified') else 'manual'
        try:
            _p, written = answers.save_profile(user, org, form.profile_values(), provenance=prov, request=request)
            classes = [answers.save_classification(user, org, key, present, provenance=prov, request=request)
                       for key, present in form.class_values().items()]
        except (PermissionDenied, ValidationError) as exc:
            raise StepError(' '.join(getattr(exc, 'messages', None) or [str(exc)]))
        n = sum(1 for r in classes if r is not None)
        return f'Business profile saved ({len(written)} field(s) changed, {n} data class(es) recorded)'


class ExternalStepForm(ExternalConfirmForm, StepForm):
    pass


class ThreatExternalStep(_ThreatStep):
    key = 'threat_external'
    title = 'Threat & exposure: internet-facing applications'
    summary = ('Applications and services reachable from the internet. With none on record, confirm whether there '
               'are any; the external application questions are skipped once you confirm there are none.')
    form_class = ExternalStepForm

    def context(self, session, user=None):
        from .models import ExternalService
        if not session.client_id:
            return {}
        names = list(ExternalService.objects.filter(organization=session.client, is_archived=False)
                     .values_list('name', flat=True)[:20])
        if names:
            return {'note': 'On record: ' + ', '.join(names) + '. Add or edit them in the External exposure '
                            'inventory; their safeguards are asked there.'}
        return {'note': 'No internet-facing service is on record for this customer yet.'}

    def apply(self, session, cleaned, user, request=None):
        from .wizard import service
        a = self._assessment(session, user, request)
        answer = cleaned.get('has_external') or ''
        if a is None:
            return 'No open assessment to record the answer on'
        try:
            service.set_gate(user, a, 'external', answer, justification=cleaned.get('justification', ''),
                             request=request)
        except (PermissionDenied, ValidationError) as exc:
            raise StepError(' '.join(getattr(exc, 'messages', None) or [str(exc)]))
        return {'no': 'Confirmed: no internet-facing applications', 'yes': 'Internet-facing applications exist'}.get(
            answer, 'Internet-facing applications: unknown')


def _key_controls(org):
    """[(section, [controls])] of the shown control sections: the key
    controls (weight >= 3 or a critical override) only."""
    from .wizard import sections as WS, service
    a = service.current(org)
    gates = service.gates(service.section_states(a)) if a is not None else {}
    facts = WS.load_facts(org, gates)
    out = []
    for sec in WS.SECTIONS.values():
        if sec.kind != 'controls':
            continue
        cond, _r = WS.condition(sec, facts)
        if cond != WS.SHOW:
            continue
        cs = [c for c in WS.controls_for(sec, facts.facts) if c.weight >= KEY_WEIGHT or c.critical_override]
        if cs:
            out.append((sec, cs))
    return out, facts


class ControlsStepForm(StepForm):
    def __init__(self, *args, org=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.groups = []
        if org is None:
            return
        from .models import ControlAssessment
        from .wizard import sections as WS
        groups, facts = _key_controls(org)
        current = {r.control_id: r for r in ControlAssessment.objects.filter(organization=org, scope_kind='customer')}
        if WS.condition(WS.SECTIONS['remote'], facts)[0] == WS.GATE:
            self.fields['remote_access'] = forms.ChoiceField(
                label='Does the customer have any remote access (VPN, remote desktop, remote support tools)?',
                choices=[('', 'Unknown'), ('yes', 'Yes'), ('no', 'No')], required=False)
            self.fields['remote_justification'] = forms.CharField(
                required=False, max_length=2000, label='How you confirmed it (required for "No")',
                widget=forms.Textarea(attrs={'rows': 2}))
        for sec, controls in groups:
            names = []
            for c in controls:
                name = f'ctl__{c.key}'
                row = current.get(c.pk)
                label = f'{sec.title}: {c.title}'
                if row is not None and row.provenance not in ('unknown', 'manual', 'technician_verified'):
                    label += f' ({row.get_provenance_display()})'
                self.fields[name] = forms.ChoiceField(choices=ONBOARDING_STATES, required=False, label=label,
                                                      initial=row.state if row is not None else 'unknown')
                names.append(name)
            self.groups.append((sec, names))
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select')

    def clean(self):
        data = super().clean()
        if data.get('remote_access') == 'no' and not (data.get('remote_justification') or '').strip():
            self.add_error('remote_justification', 'Say how you confirmed there is no remote access.')
        return data


class ThreatControlsStep(_ThreatStep):
    key = 'threat_controls'
    title = 'Threat & exposure: key security questions'
    summary = ('The key controls of each area that applies to this customer. Microsoft 365 questions appear only '
               'with a linked tenant, remote access questions only when remote access exists, and regulated-data '
               'requirements only when the customer holds regulated data. The full wizard asks the rest, with '
               'not applicable, comments and evidence.')
    form_class = ControlsStepForm

    def form_kwargs(self, session, user):
        return {'org': session.client if session.client_id else None}

    def initial(self, session):
        return {}

    def context(self, session, user=None):
        return {'note': 'Values pre-filled from synced records or suggested by AI are marked; saving a different '
                        'answer records it as yours.'}

    def apply(self, session, cleaned, user, request=None):
        from .models import ControlAssessment, ControlDefinition
        from .wizard import answers, service
        org = session.client
        a = self._assessment(session, user, request)
        if cleaned.get('remote_access') and a is not None:
            service.set_gate(user, a, 'remote', cleaned['remote_access'],
                             justification=cleaned.get('remote_justification', ''), request=request)
        keys = [k[5:] for k in cleaned if k.startswith('ctl__')]
        controls = {c.key: c for c in ControlDefinition.objects.filter(key__in=keys)}
        current = {r.control.key: r for r in ControlAssessment.objects.filter(
            organization=org, scope_kind='customer', control__key__in=keys).select_related('control')}
        n = 0
        for key in keys:
            state = cleaned.get(f'ctl__{key}') or 'unknown'
            row = current.get(key)
            if (row is None and state == 'unknown') or (row is not None and row.state == state):
                continue
            try:
                answers.save_control(user, org, controls[key], {'state': state}, assessment=a, request=request)
                n += 1
            except (PermissionDenied, ValidationError) as exc:
                raise StepError(f'{controls[key].title}: ' + ' '.join(getattr(exc, 'messages', None) or [str(exc)]))
        return f'{n} security answer(s) recorded'

    def saved_data(self, session, cleaned):
        from onboarding.engine import jsonable
        return jsonable({k: v for k, v in cleaned.items() if v not in (None, '', 'unknown')})


STEPS = (ThreatProfileStep, ThreatExternalStep, ThreatControlsStep)


def register():
    import onboarding.steps  # noqa: F401  (the built-in order must exist first)
    after = 'backup_monitoring'
    for cls in STEPS:
        register_step(cls, kinds=(S.NEW_CUSTOMER,), after=after)
        after = cls.key
