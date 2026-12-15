"""Forms of the 119.16-119.28 workflow pages."""
from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from ..models import IntelAlertChannel, IntelAlertRule, RemediationCampaign
from ..models.campaigns import CAMPAIGN_PRIORITIES
from . import alerting, channels


def _recipients(text):
    out = []
    for part in (text or '').replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        if part == 'on_call' or part.isdigit():
            out.append(part if part == 'on_call' else int(part))
        else:
            raise ValidationError(f'"{part}": use user ids or on_call.')
    return out


class AlertRuleForm(forms.ModelForm):
    condition_key = forms.ChoiceField(choices=[(k, v[0]) for k, v in alerting.CONDITIONS.items()],
                                      label='Condition')
    channels = forms.MultipleChoiceField(choices=(), required=False, widget=forms.CheckboxSelectMultiple)
    recipients_text = forms.CharField(required=False, label='Recipients',
                                      help_text='User ids and / or on_call, separated by commas. Only recipients '
                                                'who may see the customer are notified.')
    escalate_to_text = forms.CharField(required=False, label='Escalate to',
                                       help_text='User ids and / or on_call (default: on_call).')
    min_customers = forms.IntegerField(required=False, min_value=2, max_value=1000,
                                       help_text='Several customers rule only.')
    min_failures = forms.IntegerField(required=False, min_value=1, max_value=100,
                                      help_text='Source unavailable rule only.')

    class Meta:
        model = IntelAlertRule
        fields = ['name', 'condition_key', 'organization', 'min_severity', 'channels', 'cooldown_minutes',
                  'quiet_hours_start', 'quiet_hours_end', 'maintenance_window', 'emergency_override',
                  'escalate_after_minutes', 'max_alerts_per_run', 'enabled']
        widgets = {'quiet_hours_start': forms.TimeInput(attrs={'type': 'time'}),
                   'quiet_hours_end': forms.TimeInput(attrs={'type': 'time'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['channels'].choices = channels.channel_choices()
        self.fields['organization'].label = 'Customer (empty = every customer)'
        self.fields['organization'].label_from_instance = lambda o: o.name
        self.fields['maintenance_window'].label_from_instance = lambda w: str(w)
        inst = self.instance
        if inst and inst.pk:
            self.fields['recipients_text'].initial = ', '.join(str(x) for x in inst.recipients or [])
            self.fields['escalate_to_text'].initial = ', '.join(str(x) for x in inst.escalate_to or [])
            self.fields['min_customers'].initial = (inst.parameters or {}).get('min_customers')
            self.fields['min_failures'].initial = (inst.parameters or {}).get('min_failures')
        for name, f in self.fields.items():
            if not isinstance(f.widget, (forms.CheckboxSelectMultiple, forms.CheckboxInput)):
                f.widget.attrs.setdefault('class', 'form-select form-select-sm' if isinstance(
                    f.widget, forms.Select) else 'form-control form-control-sm')

    def clean(self):
        data = super().clean()
        data['recipients'] = _recipients(data.get('recipients_text'))
        data['escalate_to'] = _recipients(data.get('escalate_to_text'))
        if data.get('condition_key') in alerting.MSP_WIDE_CONDITIONS and data.get('organization'):
            raise ValidationError('This condition is MSP-wide: leave the customer empty.')
        if data.get('enabled') and not data.get('channels'):
            raise ValidationError('An enabled rule needs at least one channel.')
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.recipients = self.cleaned_data['recipients']
        obj.escalate_to = self.cleaned_data['escalate_to']
        params = {}
        for k in ('min_customers', 'min_failures'):
            if self.cleaned_data.get(k):
                params[k] = self.cleaned_data[k]
        obj.parameters = params
        obj.channels = list(self.cleaned_data.get('channels') or [])
        if commit:
            obj.save()
        return obj


class ChannelForm(forms.ModelForm):
    url = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                          help_text='Incoming-webhook URL. Stored encrypted; leave empty to keep the stored one.')
    signing_secret = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                                     help_text='Signed JSON webhook only; leave empty to keep the stored one.')

    class Meta:
        model = IntelAlertChannel
        fields = ['name', 'kind', 'enabled']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            if not isinstance(f.widget, forms.CheckboxInput):
                f.widget.attrs.setdefault('class', 'form-select form-select-sm' if isinstance(
                    f.widget, forms.Select) else 'form-control form-control-sm')

    def clean_url(self):
        url = (self.cleaned_data.get('url') or '').strip()
        if not url:
            if not self.instance.pk:
                raise ValidationError('Enter the webhook URL.')
            return ''
        from core.safe_http import PUBLIC_WEB, UnsafeURLError, validate_url
        if not url.lower().startswith('https://'):
            raise ValidationError('Use an https:// URL.')
        try:
            validate_url(url, PUBLIC_WEB)
        except (UnsafeURLError, ValueError):
            raise ValidationError('This URL is not allowed (private, local or invalid address).')
        return url[:1000]

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.cleaned_data.get('url'):
            obj.url = self.cleaned_data['url']
        if self.cleaned_data.get('signing_secret'):
            obj.signing_secret = self.cleaned_data['signing_secret'][:500]
        if commit:
            obj.save()
        return obj


class CampaignForm(forms.ModelForm):
    threat_key = forms.CharField(max_length=80, label='Threat',
                                 help_text='CVE id or threat key, e.g. CVE-2026-1234.')
    checklist_text = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 4}),
                                     label='Verification checklist', help_text='One item per line.')

    class Meta:
        model = RemediationCampaign
        fields = ['title', 'priority', 'deadline', 'instructions', 'communication_draft']
        widgets = {'deadline': forms.DateInput(attrs={'type': 'date'}),
                   'instructions': forms.Textarea(attrs={'rows': 4}),
                   'communication_draft': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['title'].required = False
        self.fields['priority'].choices = CAMPAIGN_PRIORITIES
        self.fields['communication_draft'].label = 'Customer communication draft'
        self.fields['communication_draft'].help_text = 'A draft only: nothing is sent to customers automatically.'
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select form-select-sm' if isinstance(
                f.widget, forms.Select) else 'form-control form-control-sm')

    def clean_threat_key(self):
        from ..models import Threat
        key = (self.cleaned_data.get('threat_key') or '').strip()
        t = Threat.objects.filter(canonical_key__iexact=key).first()
        if t is None:
            raise ValidationError('No threat with this key is recorded.')
        if t.rejected or t.withdrawn:
            raise ValidationError('This threat was rejected or withdrawn.')
        self.threat = t
        return key

    @property
    def checklist(self):
        return [line.strip() for line in (self.cleaned_data.get('checklist_text') or '').splitlines()
                if line.strip()][:50]


class SuppressionForm(forms.Form):
    """119.17: a suppression rule (an empty criterion matches anything; reason and end required)."""
    name = forms.CharField(max_length=160)
    rule = forms.ModelChoiceField(queryset=IntelAlertRule.objects.all(), required=False,
                                  label='Rule (empty = every rule)')
    condition_key = forms.ChoiceField(required=False, label='Condition',
                                      choices=[('', 'Every condition')] + [(k, v[0])
                                                                           for k, v in alerting.CONDITIONS.items()])
    organization = forms.ModelChoiceField(queryset=None, required=False, label='Customer (empty = every customer)')
    threat_key = forms.CharField(required=False, max_length=120, label='Threat (empty = every threat)',
                                 help_text='A CVE or threat identifier, e.g. CVE-2026-1234.')
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 3}),
                             help_text='Why these alerts are not needed until the end date (kept in the audit log).')
    expires_at = forms.DateTimeField(label='Ends at', widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}),
                                     input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'],
                                     help_text=f'At most {alerting.MAX_SUPPRESSION_DAYS} days ahead.')

    def __init__(self, *args, **kwargs):
        from core.models import Organization
        super().__init__(*args, **kwargs)
        self.fields['organization'].queryset = Organization.objects.filter(is_active=True).order_by('name')
        self.fields['organization'].label_from_instance = lambda o: o.name
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select form-select-sm' if isinstance(
                f.widget, forms.Select) else 'form-control form-control-sm')

    def clean_threat_key(self):
        key = (self.cleaned_data.get('threat_key') or '').strip()
        if not key:
            return None
        from ..models import Threat
        t = Threat.objects.filter(canonical_key__iexact=key).first()
        if t is None:
            raise ValidationError('No threat with this identifier.')
        return t
