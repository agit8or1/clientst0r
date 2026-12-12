"""Forms of the assessment wizard (118.15), shared by the wizard pages and
the customer onboarding steps."""
from __future__ import annotations

from django import forms

from . import vocab
from .forms_profile import ListField, TriStateField, _style
from .models import BusinessProfile, IndustryTemplate

CLASS_PREFIX = 'cls_'


class WizardProfileForm(forms.Form):
    """The key business profile questions and/or data class presence."""
    industry_template = forms.ModelChoiceField(queryset=IndustryTemplate.objects.none(), required=False,
                                               label='Industry template',
                                               help_text='A starting point for weights; never a compliance claim.')
    remote_employee_count = forms.IntegerField(required=False, min_value=0, label='Remote employees')
    operating_hours = forms.CharField(required=False, max_length=255, label='Business operating hours')
    revenue_dependency = forms.ChoiceField(choices=BusinessProfile.REVENUE_DEPENDENCY, required=False,
                                           label='Revenue dependency on technology')
    max_tolerable_downtime_hours = forms.IntegerField(required=False, min_value=0,
                                                      label='Maximum tolerable downtime (hours)')
    downtime_cost_per_hour = forms.DecimalField(required=False, min_value=0, max_digits=12, decimal_places=2,
                                                label='Estimated downtime cost per hour')
    has_cyber_insurance = TriStateField(label='Cyber insurance')
    cyber_insurance_carrier = forms.CharField(required=False, max_length=200, label='Cyber insurance carrier')
    cyber_insurance_renewal = forms.DateField(required=False, label='Cyber insurance renewal',
                                              widget=forms.DateInput(attrs={'type': 'date'}))
    regulatory_requirements = ListField(label='Regulatory requirements',
                                        help_text='As the customer reports them; recording one is not a compliance '
                                                  'claim.')
    internal_it_resources = forms.CharField(required=False, label='Internal IT resources',
                                            widget=forms.Textarea(attrs={'rows': 2}))
    continuity_requirements = forms.CharField(required=False, label='Business continuity requirements',
                                              widget=forms.Textarea(attrs={'rows': 2}))
    PROFILE_NAMES = ('industry_template', 'remote_employee_count', 'operating_hours', 'revenue_dependency',
                     'max_tolerable_downtime_hours', 'downtime_cost_per_hour', 'has_cyber_insurance',
                     'cyber_insurance_carrier', 'cyber_insurance_renewal', 'regulatory_requirements',
                     'internal_it_resources', 'continuity_requirements')

    def __init__(self, *args, parts=('profile', 'data'), can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.parts = parts
        self.fields['industry_template'].queryset = IndustryTemplate.objects.filter(is_active=True)
        if 'profile' not in parts:
            for n in self.PROFILE_NAMES:
                del self.fields[n]
        if 'data' in parts:
            for key, label in vocab.DATA_CLASSIFICATIONS:
                self.fields[CLASS_PREFIX + key] = TriStateField(label=f'Holds {label.lower()}')
        if can_verify:
            self.fields['verified'] = forms.BooleanField(
                required=False, label='I verified these answers with the customer or records')
        _style(self)

    @classmethod
    def initial_for(cls, org):
        from .models import DataClassificationRecord
        p = BusinessProfile.objects.filter(organization=org).first()
        out = {}
        if p is not None:
            for n in cls.PROFILE_NAMES:
                v = getattr(p, n)
                out[n] = v.pk if hasattr(v, 'pk') else v
        for r in DataClassificationRecord.objects.filter(organization=org):
            out[CLASS_PREFIX + r.classification] = r.present
        return out

    def profile_values(self):
        cd = self.cleaned_data
        out = {}
        for n in self.PROFILE_NAMES:
            if n not in cd:
                continue
            v = cd[n]
            if n == 'revenue_dependency' and not v:
                v = 'unknown'
            if n in ('operating_hours', 'cyber_insurance_carrier', 'internal_it_resources',
                     'continuity_requirements') and v is None:
                v = ''
            if n == 'regulatory_requirements' and v is None:
                v = []
            out[n] = v
        return out

    def class_values(self):
        return {k[len(CLASS_PREFIX):]: v for k, v in self.cleaned_data.items() if k.startswith(CLASS_PREFIX)}


class ExternalConfirmForm(forms.Form):
    has_external = forms.ChoiceField(
        label='Does the customer have internet-facing applications or services?',
        choices=[('', 'Unknown'), ('yes', 'Yes'), ('no', 'No, none')], required=False)
    justification = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={'rows': 2}),
                                    label='How you confirmed it (required for "none")')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean(self):
        data = super().clean()
        if data.get('has_external') == 'no' and not (data.get('justification') or '').strip():
            self.add_error('justification', 'Say how you confirmed there are none.')
        return data


ONBOARDING_STATES = [(k, label) for k, label in vocab.TECHNICAL_STATES
                     if k not in ('verified_effective', 'not_applicable', 'stale')]
