"""Forms of the findings pages (118.17)."""
from django import forms

from . import vocab
from .models import Finding

COST_FIELDS = ('estimated_labor_hours', 'estimated_one_time_cost', 'estimated_monthly_cost')


class FindingForm(forms.ModelForm):
    """Create a finding by hand or edit one. Cost fields only for holders of
    threat_view_costs (`show_costs`). Status, verification and links are set
    by the actions, never here."""

    class Meta:
        model = Finding
        fields = ('title', 'description', 'category', 'severity', 'business_impact', 'evidence',
                  'responsible_party', 'recommended_remediation', 'estimated_labor_hours',
                  'estimated_one_time_cost', 'estimated_monthly_cost', 'target_date', 'affected_assets')
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            'business_impact': forms.Textarea(attrs={'rows': 2}),
            'evidence': forms.Textarea(attrs={'rows': 3}),
            'recommended_remediation': forms.Textarea(attrs={'rows': 3}),
            'target_date': forms.DateInput(attrs={'type': 'date'}),
            'affected_assets': forms.SelectMultiple(attrs={'size': 6}),
        }
        labels = {'affected_assets': 'Affected systems', 'estimated_labor_hours': 'Estimated labor (hours)',
                  'estimated_monthly_cost': 'Estimated recurring cost (monthly)',
                  'target_date': 'Target completion date'}

    def __init__(self, *args, organization=None, show_costs=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset
        self.fields['affected_assets'].queryset = Asset.objects.filter(organization=organization).order_by('name')
        self.fields['affected_assets'].required = False
        self.fields['category'].choices = vocab.CATEGORY_CHOICES
        if not show_costs:
            for f in COST_FIELDS:
                self.fields.pop(f)
        for name, field in self.fields.items():
            css = 'form-select' if isinstance(field.widget, (forms.Select, forms.SelectMultiple)) else 'form-control'
            field.widget.attrs.setdefault('class', css)


class AcceptRiskForm(forms.Form):
    note = forms.CharField(label='Why the risk is accepted', widget=forms.Textarea(attrs={'rows': 2}))
    expires_on = forms.DateField(label='Expires on', widget=forms.DateInput(attrs={'type': 'date'}))
    next_review_on = forms.DateField(label='Next review', required=False,
                                     widget=forms.DateInput(attrs={'type': 'date'}))
    compensating_controls = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    customer_representative_name = forms.CharField(label='Customer representative', required=False,
                                                   max_length=200)

    def clean_expires_on(self):
        from django.utils import timezone
        value = self.cleaned_data['expires_on']
        if value <= timezone.localdate():
            raise forms.ValidationError('The expiry must be in the future.')
        return value


class ExceptionForm(forms.Form):
    note = forms.CharField(label='Exception', widget=forms.Textarea(attrs={'rows': 2}))
    compensating_controls = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    # 118.22: every decision expires, so the proposed expiry is required.
    expires_on = forms.DateField(label='Proposed expiry',
                                 widget=forms.DateInput(attrs={'type': 'date'}))
