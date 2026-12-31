from datetime import timedelta

from django import forms
from django.utils import timezone

from assets.models import Asset
from customer360.sites import customer_locations
from threat_exposure.connectors.files import MAX_BYTES

from . import vocab
from .models import FEATURE_SWITCHES, CollectionAuthorization, CryptoSecuritySettings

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
                  'max_authorization_days')

    def __init__(self, *args, may_ai=False, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label in FEATURE_SWITCHES:
            self.fields[key].label = label
        self.fields['ai_enabled'].disabled = not may_ai
        self.fields['two_person_approval'].label = 'A second person approves collection authorizations'
        self.fields['max_authorization_days'].label = 'Longest authorization, in days'
        self.fields['max_authorization_days'].min_value = 1
        self.style()

    def clean_max_authorization_days(self):
        days = self.cleaned_data['max_authorization_days']
        if not 1 <= days <= 1095:
            raise forms.ValidationError('Choose between 1 and 1095 days.')
        return days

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
