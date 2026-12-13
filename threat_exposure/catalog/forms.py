"""119.3 Forms of the catalog administration pages."""
from __future__ import annotations

from django import forms

from threat_exposure.models import Manufacturer, Product
from threat_exposure.models.catalog import ALIAS_PATTERN_KINDS, IDENTIFIER_KINDS

_SM = {'class': 'form-control form-control-sm'}
_SEL = {'class': 'form-select form-select-sm'}
_DATE = {'class': 'form-control form-control-sm', 'type': 'date'}


class ManufacturerForm(forms.ModelForm):
    class Meta:
        model = Manufacturer
        fields = ['name', 'website', 'is_active', 'note']
        widgets = {'name': forms.TextInput(attrs=_SM), 'website': forms.URLInput(attrs=_SM),
                   'note': forms.Textarea(attrs={**_SM, 'rows': 2})}


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ['manufacturer', 'name', 'family', 'parent', 'kind', 'version_scheme', 'vendor_scheme',
                  'backports_fixes', 'released_on', 'end_of_mainstream_support', 'end_of_security_support',
                  'end_of_life', 'lifecycle_source', 'is_active', 'note']
        widgets = {'manufacturer': forms.Select(attrs=_SEL), 'name': forms.TextInput(attrs=_SM),
                   'family': forms.TextInput(attrs=_SM), 'parent': forms.Select(attrs=_SEL),
                   'kind': forms.Select(attrs=_SEL), 'version_scheme': forms.Select(attrs=_SEL),
                   'vendor_scheme': forms.Select(attrs=_SEL), 'released_on': forms.DateInput(attrs=_DATE),
                   'end_of_mainstream_support': forms.DateInput(attrs=_DATE),
                   'end_of_security_support': forms.DateInput(attrs=_DATE),
                   'end_of_life': forms.DateInput(attrs=_DATE), 'lifecycle_source': forms.TextInput(attrs=_SM),
                   'note': forms.Textarea(attrs={**_SM, 'rows': 2})}
        labels = {'parent': 'Family product', 'family': 'Family name'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['manufacturer'].queryset = Manufacturer.objects.filter(is_active=True).order_by('name')
        parents = Product.objects.select_related('manufacturer').order_by('manufacturer__name', 'name')
        if self.instance.pk:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields['parent'].queryset = parents
        self.fields['parent'].label_from_instance = lambda p: f'{p.manufacturer.name} · {p.name}'


class AliasForm(forms.Form):
    pattern = forms.CharField(max_length=300, widget=forms.TextInput(attrs=_SM), label='Alias text')
    pattern_kind = forms.ChoiceField(choices=ALIAS_PATTERN_KINDS, initial='normalized', label='Kind',
                                     widget=forms.Select(attrs=_SEL))
    priority = forms.IntegerField(min_value=-100, max_value=100, initial=0, required=False,
                                  widget=forms.NumberInput(attrs=_SM))
    limit_to_manufacturer = forms.BooleanField(required=False, label='Only when the reported vendor is this '
                                                                     'manufacturer')


class ManufacturerAliasForm(forms.Form):
    alias = forms.CharField(max_length=160, widget=forms.TextInput(attrs=_SM), label='Alias')


class IdentifierForm(forms.Form):
    kind = forms.ChoiceField(choices=IDENTIFIER_KINDS, widget=forms.Select(attrs=_SEL))
    value = forms.CharField(max_length=500, widget=forms.TextInput(attrs=_SM),
                            help_text='CPE 2.3 or package URL; a version in it is dropped.')


class EditionForm(forms.Form):
    name = forms.CharField(max_length=120, widget=forms.TextInput(attrs=_SM), label='Edition')


class SupersedenceForm(forms.Form):
    update_id = forms.CharField(max_length=80, widget=forms.TextInput(attrs=_SM), label='Update (newer)')
    supersedes_id = forms.CharField(max_length=80, widget=forms.TextInput(attrs=_SM), label='Supersedes (older)')
    released_on = forms.DateField(required=False, widget=forms.DateInput(attrs=_DATE))
    note = forms.CharField(max_length=300, required=False, widget=forms.TextInput(attrs=_SM))


class ResolveTestForm(forms.Form):
    vendor = forms.CharField(max_length=200, required=False, widget=forms.TextInput(attrs=_SM))
    product = forms.CharField(max_length=300, required=False, widget=forms.TextInput(attrs=_SM))
    version = forms.CharField(max_length=120, required=False, widget=forms.TextInput(attrs=_SM))


class VersionTestForm(forms.Form):
    version = forms.CharField(max_length=120, required=False, widget=forms.TextInput(attrs=_SM))
    ranges = forms.CharField(max_length=500, required=False, widget=forms.TextInput(attrs=_SM),
                             label='Affected range', help_text='e.g. >=1.2, <1.5; =1.9 or * for every version')
    fixed = forms.CharField(max_length=120, required=False, widget=forms.TextInput(attrs=_SM),
                            label='Fixed version')
    fixed_builds = forms.CharField(max_length=500, required=False, widget=forms.TextInput(attrs=_SM),
                                   label='Fixed builds (backports)', help_text='Separated by spaces or commas.')
