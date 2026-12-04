"""Forms for technology standards (116.6) and standards overrides (116.7)."""
from django import forms
from django.db.models import Q

from .models import StandardEntry, StandardOverride, TechnologyCategory, TechnologyStandard

_INPUT = {'class': 'form-control form-control-sm'}
_SELECT = {'class': 'form-select form-select-sm'}


class TechnologyStandardForm(forms.ModelForm):
    class Meta:
        model = TechnologyStandard
        fields = [
            'minimum_specifications', 'min_cpu_cores', 'min_ram_gb', 'min_storage_gb',
            'standard_configuration', 'budget_amount', 'budget_currency', 'budget_unit',
            'warranty_years', 'warranty_type', 'replacement_months', 'approved_distributors',
            'approval_requirement', 'notes',
        ]
        labels = {
            'min_cpu_cores': 'Minimum CPU cores',
            'min_ram_gb': 'Minimum RAM (GB)',
            'min_storage_gb': 'Minimum storage (GB)',
            'budget_amount': 'Budget guideline',
            'budget_currency': 'Currency',
            'budget_unit': 'Per',
            'warranty_years': 'Warranty (years)',
            'replacement_months': 'Replacement lifecycle (months)',
        }
        widgets = {
            'minimum_specifications': forms.Textarea(attrs={**_INPUT, 'rows': 3}),
            'notes': forms.Textarea(attrs={**_INPUT, 'rows': 2}),
            'min_cpu_cores': forms.NumberInput(attrs=_INPUT),
            'min_ram_gb': forms.NumberInput(attrs=_INPUT),
            'min_storage_gb': forms.NumberInput(attrs=_INPUT),
            'budget_amount': forms.NumberInput(attrs={**_INPUT, 'step': '0.01', 'min': '0'}),
            'budget_currency': forms.TextInput(attrs={**_INPUT, 'maxlength': 3, 'placeholder': 'USD'}),
            'budget_unit': forms.TextInput(attrs={**_INPUT, 'placeholder': 'per device'}),
            'warranty_years': forms.NumberInput(attrs=_INPUT),
            'warranty_type': forms.Select(attrs=_SELECT),
            'replacement_months': forms.NumberInput(attrs=_INPUT),
            'approval_requirement': forms.Select(attrs=_SELECT),
            'standard_configuration': forms.Select(attrs=_SELECT),
            'approved_distributors': forms.SelectMultiple(attrs={**_SELECT, 'size': 6}),
        }

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Vendor
        from docs.models import Document
        docs = Document.objects.filter(is_archived=False)
        # Defaults may point at a global document only; a customer standard
        # at that customer's documents or a global one.
        scope = Q(organization__isnull=True)
        if organization is not None:
            scope |= Q(organization=organization)
        self.fields['standard_configuration'].queryset = docs.filter(scope).order_by('title')
        self.fields['standard_configuration'].required = False
        self.fields['approved_distributors'].queryset = Vendor.objects.order_by('name')
        self.fields['approved_distributors'].required = False

    def clean_budget_currency(self):
        value = (self.cleaned_data.get('budget_currency') or '').strip().upper()
        if value and (len(value) != 3 or not value.isalpha()):
            raise forms.ValidationError('Use a three-letter currency code, e.g. USD.')
        return value


class StandardEntryForm(forms.ModelForm):
    class Meta:
        model = StandardEntry
        fields = ['kind', 'manufacturer_name', 'product_name', 'price_book_item', 'equipment_model',
                  'reason', 'expires_on']
        labels = {
            'manufacturer_name': 'Manufacturer',
            'product_name': 'Model or product (optional)',
            'price_book_item': 'Price book item (optional)',
            'equipment_model': 'Equipment catalog model (optional)',
            'expires_on': 'Exception expires on',
        }
        widgets = {
            'kind': forms.Select(attrs=_SELECT),
            'manufacturer_name': forms.TextInput(attrs=_INPUT),
            'product_name': forms.TextInput(attrs=_INPUT),
            'price_book_item': forms.Select(attrs=_SELECT),
            'equipment_model': forms.Select(attrs=_SELECT),
            'reason': forms.TextInput(attrs=_INPUT),
            'expires_on': forms.DateInput(attrs={**_INPUT, 'type': 'date'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import EquipmentModel
        from pricing.models import PriceBookItem
        self.fields['price_book_item'].queryset = (
            PriceBookItem.objects.filter(is_active=True, item_type__in=('hardware', 'software_license'))
            .order_by('name'))
        self.fields['equipment_model'].queryset = (
            EquipmentModel.objects.filter(is_active=True).select_related('vendor')
            .order_by('vendor__name', 'model_name'))
        self.fields['price_book_item'].required = False
        self.fields['equipment_model'].required = False

    def clean(self):
        data = super().clean()
        if not any(data.get(k) for k in ('manufacturer_name', 'product_name', 'price_book_item',
                                         'equipment_model')):
            raise forms.ValidationError('Name a manufacturer or a product.')
        if data.get('kind') == StandardEntry.KIND_EXCEPTION and not (data.get('reason') or '').strip():
            self.add_error('reason', 'An exception needs a reason.')
        return data

    def save(self, commit=True):
        """Link the typed names to existing catalog rows where they match."""
        from assets.models import EquipmentModel
        from hardware.models import HardwareModel, Manufacturer
        entry = super().save(commit=False)
        maker = (entry.manufacturer_name or '').strip()
        product = (entry.product_name or '').strip()
        if maker and not entry.manufacturer_id:
            entry.manufacturer = Manufacturer.objects.filter(name__iexact=maker).first()
        if entry.manufacturer_id and product and not entry.hardware_model_id:
            entry.hardware_model = HardwareModel.objects.filter(
                manufacturer_id=entry.manufacturer_id, model__iexact=product).first()
        if maker and product and not entry.equipment_model_id:
            entry.equipment_model = EquipmentModel.objects.filter(
                vendor__name__iexact=maker, model_name__iexact=product).first()
        if commit:
            entry.save()
        return entry


class TechnologyCategoryForm(forms.ModelForm):
    class Meta:
        model = TechnologyCategory
        fields = ['name', 'slug', 'group', 'match_keywords', 'equipment_types']
        widgets = {
            'name': forms.TextInput(attrs=_INPUT),
            'slug': forms.TextInput(attrs=_INPUT),
            'group': forms.Select(attrs=_SELECT),
            'match_keywords': forms.TextInput(attrs=_INPUT),
            'equipment_types': forms.TextInput(attrs=_INPUT),
        }

    RESERVED = {'check', 'override', 'categories'}

    def clean_slug(self):
        slug = self.cleaned_data['slug']
        if slug in self.RESERVED:
            raise forms.ValidationError('That slug is reserved; choose another.')
        return slug


class StandardOverrideForm(forms.Form):
    subject_type = forms.ChoiceField(choices=StandardOverride.SUBJECT_CHOICES)
    subject_id = forms.IntegerField(min_value=1)
    product_key = forms.CharField(max_length=300)
    finding_kind = forms.ChoiceField(choices=StandardOverride.FINDING_CHOICES)
    category_id = forms.IntegerField(required=False)
    justification = forms.CharField(max_length=2000, min_length=10)
    customer_approval_reference = forms.CharField(max_length=255, required=False)
