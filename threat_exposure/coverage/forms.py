"""Forms of the identity, endpoint, email and cloud pages."""
from __future__ import annotations

from django import forms

from .. import vocab

STATE_TONES = {
    'verified_effective': 'active', 'enabled_unverified': 'info', 'partially_implemented': 'warn',
    'monitoring_only': 'warn', 'missing': 'danger', 'misconfigured': 'danger', 'failed': 'danger',
    'unknown': 'neutral', 'stale': 'warn', 'not_applicable': 'neutral', 'compensating_control': 'info',
    'accepted_risk': 'danger',
}
DT_WIDGET = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')


def _style(form):
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, (forms.CheckboxInput, forms.CheckboxSelectMultiple, forms.Select)):
            continue
        w.attrs.setdefault('class', 'form-control')


class ControlAnswerForm(forms.Form):
    state = forms.ChoiceField(choices=vocab.TECHNICAL_STATES, label='State',
                              help_text='Unknown is always available. Not applicable needs a justification.')
    coverage_numerator = forms.IntegerField(min_value=0, required=False, label='Covered')
    coverage_denominator = forms.IntegerField(min_value=0, required=False, label='Total')
    enforcement = forms.ChoiceField(choices=[('', 'Not recorded')] + list(vocab.ENFORCEMENT_CHOICES), required=False,
                                    label='Enforcement',
                                    help_text='Enrollment without enforcement never earns full credit.')
    protection_states = forms.MultipleChoiceField(choices=vocab.PROTECTION_STATES, required=False,
                                                  widget=forms.CheckboxSelectMultiple, label='Protection states')
    evidence_source = forms.ChoiceField(choices=vocab.EVIDENCE_SOURCES, initial='technician', label='Evidence source')
    observed_at = forms.DateTimeField(required=False, widget=DT_WIDGET, label='Observed at',
                                      input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'])
    freshness_limit_days = forms.IntegerField(min_value=1, max_value=3650, required=False,
                                              label='Freshness limit (days)',
                                              help_text='Empty uses the limit for the evidence source.')
    compensating = forms.BooleanField(required=False, label='A documented compensating control applies')
    justification = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                    label='Justification (required for not applicable)')
    evidence_summary = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                       label='Evidence summary')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    verify = forms.BooleanField(required=False, label='I verified this myself (technician verified)')
    # identity detail (section 7: per application, platform, account type and population)
    application = forms.CharField(max_length=120, required=False)
    platform = forms.CharField(max_length=120, required=False)
    account_type = forms.CharField(max_length=120, required=False, label='Account type')

    def __init__(self, *args, control=None, identity=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.control = control
        if control is not None and not control.uses_protection_ladder:
            del self.fields['protection_states']
        if control is not None and not control.measures_coverage:
            self.fields['coverage_numerator'].required = False
        if not identity:
            for name in ('application', 'platform', 'account_type'):
                del self.fields[name]
        _style(self)

    def clean(self):
        data = super().clean()
        num, den = data.get('coverage_numerator'), data.get('coverage_denominator')
        if num is not None and den is None:
            self.add_error('coverage_denominator', 'Enter the total as well.')
        if num is not None and den is not None and num > den:
            self.add_error('coverage_numerator', 'Covered cannot exceed the total.')
        if data.get('state') == 'not_applicable' and not (data.get('justification') or '').strip():
            self.add_error('justification', 'Not applicable needs a documented justification.')
        return data

    def answer_values(self):
        d = self.cleaned_data
        out = {k: d.get(k) for k in ('state', 'coverage_numerator', 'coverage_denominator', 'evidence_source',
                                     'observed_at', 'freshness_limit_days', 'compensating')}
        out['enforcement'] = d.get('enforcement') or ''
        out['justification'] = (d.get('justification') or '').strip()
        out['evidence_summary'] = (d.get('evidence_summary') or '').strip()
        out['notes'] = (d.get('notes') or '').strip()
        if 'protection_states' in self.fields:
            chosen = set(d.get('protection_states') or [])
            out['protection_states'] = [k for k in vocab.PROTECTION_STATE_KEYS if k in chosen]
        return out

    def detail_values(self):
        return {k: (self.cleaned_data.get(k) or '').strip() for k in ('application', 'platform', 'account_type')
                if k in self.fields}


class NewCoverageRowForm(forms.Form):
    """Identity: add a coverage row for an application / platform /
    account type / population (e.g. "VPN MFA 22/22")."""
    control = forms.ChoiceField(label='Control')
    population = forms.CharField(max_length=80, label='Population',
                                 help_text='e.g. "Microsoft 365: all users", "VPN users", "Administrators".')

    def __init__(self, *args, controls=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['control'].choices = [(c.key, c.title) for c in controls]


class ProtectionStateForm(forms.Form):
    endpoint = forms.ChoiceField(label='Asset')
    product = forms.CharField(max_length=120)
    product_kind = forms.ChoiceField(choices=(('edr', 'EDR'), ('av', 'Antivirus'), ('other', 'Other security agent')),
                                     label='Kind')
    protection_states = forms.MultipleChoiceField(choices=vocab.PROTECTION_STATES, required=False,
                                                  widget=forms.CheckboxSelectMultiple, label='Protection states')
    agent_last_seen = forms.DateTimeField(required=False, widget=DT_WIDGET, label='Last agent check-in',
                                          input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'])
    definitions_updated_at = forms.DateTimeField(required=False, widget=DT_WIDGET, label='Definitions updated',
                                                 input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'])
    engine_updated_at = forms.DateTimeField(required=False, widget=DT_WIDGET, label='Engine updated',
                                            input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'])
    failed_updates = forms.IntegerField(min_value=0, required=False, label='Failed updates')
    stalled_updates = forms.NullBooleanField(required=False, label='Updates stalled')
    pending_reboot = forms.NullBooleanField(required=False, label='Restart pending')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    verify = forms.BooleanField(required=False, label='I verified this myself (technician verified)')

    def __init__(self, *args, assets=(), lock_endpoint=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['endpoint'].choices = [(str(a.pk), a.name) for a in assets]
        if lock_endpoint:
            self.fields['endpoint'].disabled = True
            self.fields['endpoint'].required = False
        _style(self)


class EmailProfileForm(forms.Form):
    email_provider = forms.CharField(max_length=200, required=False, label='E-mail provider')
    email_security_provider = forms.CharField(max_length=200, required=False, label='E-mail security provider')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))


class CategoryNAForm(forms.Form):
    category = forms.ChoiceField(choices=())
    justification = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, categories=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].choices = [(c, vocab.CATEGORY_LABELS.get(c, c)) for c in categories]


class FreshnessPolicyForm(forms.ModelForm):
    class Meta:
        from ..models import EndpointFreshnessPolicy
        model = EndpointFreshnessPolicy
        fields = ['workstation_checkin_hours', 'server_checkin_hours', 'definitions_max_age_days',
                  'engine_max_age_days', 'stalled_patch_days', 'pending_reboot_days', 'escalation_days',
                  'flag_workstations']
