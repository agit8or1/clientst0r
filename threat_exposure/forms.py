"""Forms of the Threat & Exposure settings and template pages (118.2)."""
from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from . import vocab
from .models import CriticalOverrideRule, IndustryTemplate, ThreatExposureSettings
from .models.config import FEATURE_SWITCHES, INTEL_SWITCHES, validate_band_thresholds, validate_category_weights

SWITCH_FIELDS = [f for f, _l, _d in FEATURE_SWITCHES]
# 119.2: "Threat intelligence" leads its group, then the Phase 119 switches.
INTEL_GROUP = ('threat_intel_enabled',) + INTEL_SWITCHES


class SettingsForm(forms.ModelForm):
    """Feature switches, the OPTIONAL AI score adjustment and the data
    sufficiency thresholds."""
    ai_adjustment_max_points = forms.IntegerField(
        min_value=0, max_value=vocab.MAX_ADJUSTMENT_POINTS, label='Largest AI adjustment (points either way)')
    # 119.29 performance settings: optional in the post (an omitted value keeps the stored one).
    intel_dashboard_cache_seconds = forms.IntegerField(
        min_value=0, max_value=3600, required=False, label='Threat intelligence dashboard cache (seconds, 0 = off)',
        help_text='Dashboard results are cached per viewer scope for at most this long; any intelligence ingest or '
                  'correlation drops them at once.')
    intel_job_concurrency = forms.IntegerField(
        min_value=1, max_value=8, required=False, label='Threat intelligence jobs running at once',
        help_text='At most this many threat intelligence background jobs run at the same time (one of each kind).')

    def clean_intel_dashboard_cache_seconds(self):
        v = self.cleaned_data.get('intel_dashboard_cache_seconds')
        return self.instance.intel_dashboard_cache_seconds if v is None else v

    def clean_intel_job_concurrency(self):
        v = self.cleaned_data.get('intel_job_concurrency')
        return self.instance.intel_job_concurrency if v is None else v

    class Meta:
        model = ThreatExposureSettings
        fields = SWITCH_FIELDS + [
            'intel_dashboard_cache_seconds', 'intel_job_concurrency',   # 119.29 performance
            'ai_adjustment_mode', 'ai_adjustment_max_points', 'unknown_treatment',
            'insufficient_completeness', 'insufficient_confidence', 'provisional_completeness',
            'provisional_confidence', 'default_freshness_days', 'reassessment_interval_days',
            'evidence_retention_days',
            # 119.29 intelligence retention (threat_exposure.ti_retention)
            'intel_fetch_run_retention_days', 'intel_revision_retention_days', 'intel_news_retention_days',
            'intel_import_run_retention_days',
        ]
        labels = {f: label for f, label, _d in FEATURE_SWITCHES}
        labels.update({
            'intel_dashboard_cache_seconds': 'Threat intelligence dashboard cache (seconds, 0 = off)',
            'intel_job_concurrency': 'Threat intelligence jobs running at once',
            'ai_adjustment_mode': 'AI score adjustment',
            'unknown_treatment': 'Unknown answers',
            'insufficient_completeness': 'Insufficient data below completeness (%)',
            'insufficient_confidence': 'Insufficient data below confidence (%)',
            'provisional_completeness': 'Provisional below completeness (%)',
            'provisional_confidence': 'Provisional below confidence (%)',
            'default_freshness_days': 'Evidence freshness (days)',
            'reassessment_interval_days': 'Reassessment interval (days)',
            'evidence_retention_days': 'Evidence retention (days)',
            'intel_fetch_run_retention_days': 'Intelligence fetch run retention (days)',
            'intel_revision_retention_days': 'Superseded advisory revision retention (days)',
            'intel_news_retention_days': 'News item retention (days)',
            'intel_import_run_retention_days': 'Import run retention (days)',
        })

    def switch_fields(self):
        # 119.2: the threat intelligence switches have their own group (intel_switch_fields).
        return [self[f] for f in SWITCH_FIELDS if f not in INTEL_GROUP]

    def intel_switch_fields(self):
        return [self[f] for f in INTEL_GROUP]

    def other_fields(self):
        return [self[f] for f in self.Meta.fields if f not in SWITCH_FIELDS]


def _weight_field(label):
    return forms.IntegerField(min_value=0, max_value=100, label=label,
                              widget=forms.NumberInput(attrs={'class': 'form-control form-control-sm',
                                                              'inputmode': 'numeric'}))


class WeightsForm(forms.Form):
    """Category weights (total exactly 100) and band lower bounds."""

    def __init__(self, *args, weights=None, bands=None, required=True, **kwargs):
        initial = kwargs.pop('initial', None) or {}
        for key, value in (weights or {}).items():
            initial.setdefault(f'w_{key}', value)
        for key, value in (bands or {}).items():
            initial.setdefault(f'b_{key}', value)
        super().__init__(*args, initial=initial, **kwargs)
        self.weights_required = required
        for key, label, _w in vocab.SCORED_CATEGORIES:
            self.fields[f'w_{key}'] = _weight_field(label)
            self.fields[f'w_{key}'].required = required
        for key, label, _lo in vocab.DEFAULT_BANDS:
            self.fields[f'b_{key}'] = _weight_field(label)
            self.fields[f'b_{key}'].required = required

    def weight_fields(self):
        return [self[f'w_{k}'] for k, _l, _w in vocab.SCORED_CATEGORIES]

    def band_fields(self):
        return [self[f'b_{k}'] for k, _l, _lo in vocab.DEFAULT_BANDS]

    def clean(self):
        data = super().clean()
        weights = {k: data.get(f'w_{k}') for k, _l, _w in vocab.SCORED_CATEGORIES}
        bands = {k: data.get(f'b_{k}') for k, _l, _lo in vocab.DEFAULT_BANDS}
        if not self.weights_required and all(v is None for v in weights.values()):
            weights = {}
        if not self.weights_required and all(v is None for v in bands.values()):
            bands = {}
        try:
            if weights or self.weights_required:
                if any(v is None for v in weights.values()):
                    raise ValidationError('Give every category a weight, or leave them all empty.')
                validate_category_weights(weights)
        except ValidationError as exc:
            self.add_error(None, exc)
        try:
            if bands or self.weights_required:
                if any(v is None for v in bands.values()):
                    raise ValidationError('Give every band a lower bound, or leave them all empty.')
                validate_band_thresholds(bands)
        except ValidationError as exc:
            self.add_error(None, exc)
        data['weights'] = weights
        data['bands'] = bands
        return data


class OverrideRuleForm(forms.ModelForm):
    class Meta:
        model = CriticalOverrideRule
        fields = ['floor', 'enabled']
        labels = {'floor': 'Minimum risk', 'enabled': 'Enabled'}
        widgets = {'floor': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': 0,
                                                     'max': 100})}


OverrideRuleFormSet = forms.modelformset_factory(CriticalOverrideRule, form=OverrideRuleForm, extra=0)


class TemplateForm(forms.ModelForm):
    class Meta:
        model = IndustryTemplate
        fields = ['name', 'description', 'review_interval_days', 'regulatory_notes', 'is_active']
        labels = {'review_interval_days': 'Review interval (days)', 'is_active': 'Offered in new assessments'}
        widgets = {'description': forms.Textarea(attrs={'rows': 3}),
                   'regulatory_notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'form-control')


class CategoryNAForm(forms.Form):
    """Request a whole category as not applicable (threat_exposure.applicability).
    With ``categories`` the form offers a choice; without, the category comes
    from the URL and only the justification is asked."""
    category = forms.ChoiceField(choices=())
    justification = forms.CharField(widget=forms.Textarea(attrs={'rows': 2, 'class': 'form-control'}),
                                    max_length=4000)

    def __init__(self, *args, categories=None, **kwargs):
        super().__init__(*args, **kwargs)
        if categories is None:
            del self.fields['category']
        else:
            self.fields['category'].choices = [(c, vocab.CATEGORY_LABELS.get(c, c)) for c in categories
                                               if c in vocab.CATEGORY_KEYS]
