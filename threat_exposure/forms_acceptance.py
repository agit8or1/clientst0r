"""Forms of the risk acceptance and customer decision pages (118.22)."""
from django import forms
from django.utils import timezone

from . import acceptance


def _style(form):
    for field in form.fields.values():
        if isinstance(field.widget, (forms.CheckboxInput,)):
            field.widget.attrs.setdefault('class', 'form-check-input')
            continue
        css = 'form-select' if isinstance(field.widget, (forms.Select, forms.SelectMultiple)) else 'form-control'
        field.widget.attrs.setdefault('class', css + ' form-control-sm' if css == 'form-control' else css)


def _future(value):
    if value and value <= timezone.localdate():
        raise forms.ValidationError('The date must be in the future.')
    return value


class DecisionRequestForm(forms.Form):
    requested_decision = forms.ChoiceField(label='Decision requested', choices=acceptance.REQUESTABLE)
    identified_risk = forms.CharField(label='Identified risk', max_length=255, required=False,
                                      help_text='Filled from the finding or control when left empty.')
    justification = forms.CharField(label='Justification', widget=forms.Textarea(attrs={'rows': 3}),
                                    help_text='Why this decision; for Declined, the customer\'s reason.')
    compensating_controls = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    business_impact = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    recommended_remediation = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    estimated_cost = forms.DecimalField(required=False, max_digits=12, decimal_places=2, min_value=0)
    expires_on = forms.DateField(label='Expires on', widget=forms.DateInput(attrs={'type': 'date'}),
                                 help_text='Required: every decision expires and is reviewed again.')
    next_review_on = forms.DateField(label='Next review', required=False,
                                     widget=forms.DateInput(attrs={'type': 'date'}))
    business_owner = forms.CharField(label='Business owner', max_length=200, required=False)
    customer_representative = forms.ModelChoiceField(label='Customer representative (contact)', required=False,
                                                     queryset=None)
    customer_representative_name = forms.CharField(label='Customer representative (name)', max_length=200,
                                                   required=False)
    transferred_to = forms.CharField(label='Transferred to (insurer or third party)', max_length=200,
                                     required=False)
    external_service = forms.ModelChoiceField(label='External service', required=False, queryset=None,
                                              help_text='Filled from the finding or control when left empty.')
    affected_assets = forms.ModelMultipleChoiceField(required=False, queryset=None)
    supporting_documents = forms.ModelMultipleChoiceField(required=False, queryset=None)
    correspondence = forms.CharField(label='Associated correspondence', required=False,
                                     widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, organization=None, show_costs=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Contact
        from docs.models import Document
        self.fields['customer_representative'].queryset = Contact.objects.filter(
            organization=organization).order_by('last_name', 'first_name')
        self.fields['affected_assets'].queryset = Asset.objects.filter(organization=organization).order_by('name')
        from .models import ExternalService
        self.fields['external_service'].queryset = ExternalService.objects.filter(
            organization=organization, is_archived=False).order_by('name')
        self.fields['supporting_documents'].queryset = Document.objects.filter(
            organization=organization).order_by('title')
        if not show_costs:
            self.fields.pop('estimated_cost')
        _style(self)

    def clean_expires_on(self):
        return _future(self.cleaned_data['expires_on'])

    def clean(self):
        data = super().clean()
        exp, rev = data.get('expires_on'), data.get('next_review_on')
        if exp and rev and rev > exp:
            self.add_error('next_review_on', 'The next review must be on or before the expiry date.')
        if data.get('requested_decision') == 'transferred' and not (data.get('transferred_to') or '').strip():
            self.add_error('transferred_to', 'Name the insurer or third party.')
        return data


class ApproveForm(forms.Form):
    expires_on = forms.DateField(label='Expires on', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    next_review_on = forms.DateField(label='Next review', required=False,
                                     widget=forms.DateInput(attrs={'type': 'date'}))
    note = forms.CharField(label='Approval note', required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean_expires_on(self):
        return _future(self.cleaned_data.get('expires_on'))


class ReviewForm(forms.Form):
    expires_on = forms.DateField(label='New expiry', widget=forms.DateInput(attrs={'type': 'date'}))
    next_review_on = forms.DateField(label='Next review', required=False,
                                     widget=forms.DateInput(attrs={'type': 'date'}))
    note = forms.CharField(label='Review outcome', widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean_expires_on(self):
        return _future(self.cleaned_data['expires_on'])
