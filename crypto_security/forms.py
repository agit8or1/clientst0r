from datetime import timedelta

from django import forms
from django.utils import timezone

from assets.models import Asset
from customer360.sites import customer_locations
from threat_exposure.connectors.files import MAX_BYTES

from . import vocab
from .engine import risk
from .models import (
    FEATURE_SWITCHES,
    BusinessContext,
    CollectionAuthorization,
    CryptoSecuritySettings,
    Estimate,
    Finding,
    MigrationPlan,
    VendorProduct,
)

CATEGORY_HELP = 'Only these kinds of records may be read under this authorization.'


class _Styled:
    """Bootstrap classes on every widget."""

    def style(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
                css = 'form-check-input'
            else:
                css = 'form-select' if isinstance(widget, forms.Select) else 'form-control'
            widget.attrs.setdefault('class', css)


class SettingsForm(_Styled, forms.ModelForm):
    disabled_categories = forms.MultipleChoiceField(
        choices=vocab.COLLECTION_CATEGORIES, required=False, widget=forms.CheckboxSelectMultiple,
        label='Categories switched off for every customer')

    class Meta:
        model = CryptoSecuritySettings
        fields = (*[f for f, _l in FEATURE_SWITCHES], 'disabled_categories', 'two_person_approval',
                  'max_authorization_days', 'max_exception_days', 'auto_ticket_level')

    def __init__(self, *args, may_ai=False, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label in FEATURE_SWITCHES:
            self.fields[key].label = label
        self.fields['ai_enabled'].disabled = not may_ai
        self.fields['two_person_approval'].label = 'A second person approves collection authorizations'
        self.fields['max_authorization_days'].label = 'Longest authorization, in days'
        self.fields['max_exception_days'].label = 'Longest exception, in days'
        self.style()

    def _days(self, name):
        days = self.cleaned_data[name]
        if not 1 <= days <= 1095:
            raise forms.ValidationError('Choose between 1 and 1095 days.')
        return days

    def clean_max_authorization_days(self):
        return self._days('max_authorization_days')

    def clean_max_exception_days(self):
        return self._days('max_exception_days')

    @property
    def switch_fields(self):
        return [self[key] for key, _label in FEATURE_SWITCHES]


class ImportForm(_Styled, forms.Form):
    file = forms.FileField(label='File', help_text='CSV, Excel (.xlsx), JSON or CycloneDX, at most 10 MB.')
    category = forms.ChoiceField(choices=vocab.COLLECTION_CATEGORIES, initial='software', required=False,
                                 label='Category, for a CycloneDX file')
    asset = forms.ModelChoiceField(Asset.objects.none(), required=False, label='Asset, for a CycloneDX file')
    component = forms.CharField(max_length=200, required=False, label='Application or service, for a CycloneDX file')

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['asset'].queryset = Asset.objects.filter(organization=organization).order_by('name', 'pk')
        self.style()

    def clean_file(self):
        upload = self.cleaned_data['file']
        if upload.size > MAX_BYTES:
            raise forms.ValidationError('The file is larger than 10 MB.')
        return upload


class AuthorizationForm(_Styled, forms.ModelForm):
    categories = forms.MultipleChoiceField(choices=vocab.COLLECTION_CATEGORIES, help_text=CATEGORY_HELP,
                                           widget=forms.CheckboxSelectMultiple, label='What may be collected')
    data_classes = forms.MultipleChoiceField(choices=vocab.DATA_CLASSES, required=False,
                                             widget=forms.CheckboxSelectMultiple, label='Allowed data classifications')

    class Meta:
        model = CollectionAuthorization
        fields = ('source', 'location', 'all_assets', 'assets', 'excluded_assets', 'categories', 'data_classes',
                  'justification', 'document_ref', 'effective_from', 'expires_at', 'min_interval_minutes',
                  'retention_days')
        widgets = {
            'justification': forms.Textarea(attrs={'rows': 3}),
            'effective_from': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
            'expires_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
        }
        labels = {'location': 'Site', 'all_assets': 'Every managed asset, including ones added later',
                  'assets': 'Only these assets', 'excluded_assets': 'Never these assets',
                  'justification': 'Why is this needed?', 'document_ref': 'Contract or authorization document',
                  'effective_from': 'Starts', 'expires_at': 'Ends', 'min_interval_minutes': 'Minutes between collections',
                  'retention_days': 'Keep evidence for, in days'}

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.organization = organization
        assets = Asset.objects.filter(organization=organization).order_by('name', 'pk')
        self.fields['assets'].queryset = self.fields['excluded_assets'].queryset = assets
        self.fields['location'].queryset = customer_locations(organization)
        now = timezone.localtime()
        self.fields['effective_from'].initial = now
        self.fields['expires_at'].initial = now + timedelta(days=CryptoSecuritySettings.get().max_authorization_days - 1)
        self.style()

    def clean(self):
        data = super().clean()
        if not data.get('all_assets') and not data.get('assets'):
            self.add_error('assets', 'Choose the assets, or tick "Every managed asset".')
        return data


class ContextForm(_Styled, forms.ModelForm):
    class Meta:
        model = BusinessContext
        fields = ('exposure', 'criticality', 'data_class', 'lifetime', 'trust', 'no_fix', 'business_owner',
                  'storage_location', 'backup_retention', 'note')
        labels = {'exposure': 'Reachable from', 'criticality': 'Business importance', 'data_class': 'Data classification',
                  'lifetime': 'How long the data must stay confidential',
                  'trust': 'Other systems rely on it for trust or sign-in', 'no_fix': 'No supported fix is known',
                  'storage_location': 'Where the data is stored', 'backup_retention': 'How long backups are kept'}
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class WeightsForm(_Styled, forms.Form):
    note = forms.CharField(max_length=300, label='Why are you changing this?')

    def __init__(self, *args, weights, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label, _points in risk.FACTORS:
            self.fields[key] = forms.IntegerField(min_value=0, max_value=risk.MAX_WEIGHT, label=label,
                                                  initial=weights[key])
        self.order_fields([*risk.DEFAULT_WEIGHTS, 'note'])
        self.style()

    def weights(self):
        return {key: self.cleaned_data[key] for key in risk.DEFAULT_WEIGHTS}


class ExceptionForm(_Styled, forms.Form):
    justification = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 3}), label='Why is it needed?')
    risk_description = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 3}), label='What is the risk?')
    compensating_controls = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                            label='What protects it meanwhile?')
    business_impact = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                      label='Business impact')
    responsible_owner = forms.CharField(max_length=200, label='Responsible person')
    document_ref = forms.CharField(max_length=200, required=False, label='Contract or customer approval')
    expires_on = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), label='Ends on')
    review_on = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}), label='Review on')
    target_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}), label='Fixed by')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class VendorForm(_Styled, forms.ModelForm):
    class Meta:
        model = VendorProduct
        fields = ('vendor', 'product', 'family', 'status', 'post_quantum', 'hybrid', 'supported_versions', 'available_on',
                  'documentation_url', 'source', 'verified_on', 'confidence', 'required_firmware', 'required_software',
                  'required_licensing', 'required_hardware', 'limitations', 'roadmap', 'end_of_support', 'end_of_life',
                  'open_questions', 'owner')
        widgets = {name: forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
                   for name in ('available_on', 'verified_on', 'end_of_support', 'end_of_life')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from psa.visibility import msp_staff_q
        self.fields['owner'].queryset = self.fields['owner'].queryset.filter(
            msp_staff_q(), is_active=True).order_by('username')
        for name in ('limitations', 'roadmap', 'open_questions'):
            self.fields[name].widget.attrs['rows'] = 3
        self.fields['open_questions'].help_text = 'One per line. They are added to the text you can copy.'
        self.style()


def _drop(form, names):
    for name in names:
        form.fields.pop(name, None)


class EstimateForm(_Styled, forms.ModelForm):
    MONEY = ('cost', 'monthly', 'price_kind', 'actual_cost')

    class Meta:
        model = Estimate
        fields = ('category', 'hours', 'cost', 'monthly', 'price_kind', 'downtime_minutes', 'refresh_on', 'wanted_on',
                  'needs', 'impact', 'compatibility', 'validation', 'rollback', 'actual_hours', 'actual_cost')
        widgets = {name: forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
                   for name in ('refresh_on', 'wanted_on')}

    def __init__(self, *args, finding, money, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['needs'].queryset = Finding.objects.filter(organization=finding.organization).exclude(
            pk=finding.pk).exclude(status__in=Finding.CLOSED).order_by('number')
        for name in ('impact', 'compatibility', 'validation', 'rollback'):
            self.fields[name].widget.attrs['rows'] = 2
        if not money:
            _drop(self, self.MONEY)
        self.style()


class PlanForm(_Styled, forms.ModelForm):
    MONEY = ('budget', 'hourly_rate')

    class Meta:
        model = MigrationPlan
        fields = ('name', 'location', 'scenario', 'budget', 'hourly_rate', 'note')

    def __init__(self, *args, money, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['location'].queryset = customer_locations(self.instance.organization)
        self.fields['note'].widget.attrs['rows'] = 2
        if not money:
            _drop(self, self.MONEY)
        self.style()
