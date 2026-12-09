"""116.28: single-record forms for the Customer 360 records whose web pages
edit them in another shape (the profile page, a security control per area URL,
a technology standard per category URL, products added one at a time to a
standard). Each one subclasses the page's own form, so validation is the
page's, and adds only what the page takes from its URL (the area, the
category) plus the page's side effects (when the configured state changed and
by whom; a customer standard starts as a copy of the install default).

Used by customer360.record_types for the REST API writes, CSV import and bulk
edit; every save is recorded, protected and announced by customer360.history.
"""
from __future__ import annotations

from django import forms
from django.db import transaction
from django.utils import timezone

from .forms import CustomerProfileForm
from .models import (CustomerProfile, SecurityControl, StandardEntry, TechnologyCategory,
                     TechnologyStandard)
from .secbak_forms import SecurityControlForm
from .standards_forms import StandardEntryForm, TechnologyStandardForm


class ProfileRecordForm(CustomerProfileForm):
    """The profile page's form; a customer has one profile."""

    def __init__(self, *args, organization, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization

    def clean(self):
        cleaned = super().clean()
        clash = CustomerProfile.objects.filter(organization=self.organization)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('This customer already has a profile; update that one.')
        return cleaned


class SecurityControlRecordForm(SecurityControlForm):
    """The control's policy and documented state plus its area (the page takes
    the area from its URL). Verified compliance is not set here: it needs
    evidence and is recorded on the control's Verify page."""

    class Meta(SecurityControlForm.Meta):
        fields = ['area'] + list(SecurityControlForm.Meta.fields)

    CONFIG_FIELDS = ('configured_state', 'configured_source', 'configured_detail')

    def __init__(self, *args, organization, user=None, **kwargs):
        super().__init__(*args, organization=organization, **kwargs)
        self.user = user

    def clean_area(self):
        area = self.cleaned_data.get('area')
        if area:
            clash = SecurityControl.objects.filter(organization=self.organization, area=area)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise forms.ValidationError('This customer already has a control for that area; update it.')
        return area

    def save(self, commit=True):
        control = super().save(commit=False)
        if control.pk is None or any(f in self.changed_data for f in self.CONFIG_FIELDS):
            control.configured_at = timezone.now()
            control.configured_by = self.user if getattr(self.user, 'pk', None) else None
        if commit:
            control.save()
        return control


# -- technology standards (116.6) ---------------------------------------------------------

_COPY_FIELDS = ('minimum_specifications', 'min_cpu_cores', 'min_ram_gb', 'min_storage_gb',
                'standard_configuration_id', 'budget_amount', 'budget_currency', 'budget_unit',
                'warranty_years', 'warranty_type', 'replacement_months', 'approval_requirement', 'notes')
_ENTRY_COPY = ('kind', 'manufacturer_id', 'hardware_model_id', 'equipment_model_id', 'price_book_item_id',
               'manufacturer_name', 'product_name', 'reason', 'expires_on', 'sort_order')


def copy_default_entries(std, user, distributors=True):
    """Give a new customer standard the install default's product list (and
    distributors), as the web page's "Customize" does."""
    default = TechnologyStandard.objects.filter(category_id=std.category_id, organization__isnull=True).first()
    if default is None:
        return None
    if distributors:
        std.approved_distributors.set(default.approved_distributors.all())
    StandardEntry.objects.bulk_create([
        StandardEntry(standard=std, created_by=user if getattr(user, 'pk', None) else None,
                      **{f: getattr(e, f) for f in _ENTRY_COPY})
        for e in default.entries.all()])
    return default


def start_customer_standard(org, category, user):
    """The customer's own standard for `category`, started as a copy of the
    install default (or blank) when it has none yet. Returns (standard, created)."""
    with transaction.atomic():
        existing = TechnologyStandard.objects.filter(category=category, organization=org).first()
        if existing is not None:
            return existing, False
        default = TechnologyStandard.objects.filter(category=category, organization__isnull=True).first()
        who = user if getattr(user, 'pk', None) else None
        std = TechnologyStandard(category=category, organization=org, created_by=who, updated_by=who)
        if default is not None:
            for f in _COPY_FIELDS:
                setattr(std, f, getattr(default, f))
        std.save()
        copy_default_entries(std, user)
    return std, True


def _categories():
    return TechnologyCategory.objects.filter(is_active=True).order_by('sort_order', 'name')


class StandardRecordForm(TechnologyStandardForm):
    """A customer's own standard for one category (the page takes the category
    from its URL). A new one gets the install default's product list, and its
    distributors when none are given, like "Customize" on the page."""

    class Meta(TechnologyStandardForm.Meta):
        fields = ['category'] + list(TechnologyStandardForm.Meta.fields)

    def __init__(self, *args, organization, user=None, **kwargs):
        super().__init__(*args, organization=organization, **kwargs)
        self.organization = organization
        self.user = user
        self.fields['category'].queryset = _categories()
        self.fields['category'].widget.attrs.setdefault('class', 'form-select form-select-sm')

    def clean_category(self):
        category = self.cleaned_data.get('category')
        if category is not None:
            clash = TechnologyStandard.objects.filter(organization=self.organization, category=category)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise forms.ValidationError('This customer already has its own standard for that category; '
                                            'update it.')
        return category

    def save(self, commit=True):
        std = super().save(commit=False)
        std.organization = self.organization
        self._starting = std.pk is None
        if commit:
            std.save()
            self.save_m2m()
        return std

    def _save_m2m(self):
        super()._save_m2m()
        if getattr(self, '_starting', False):
            given = bool(self.cleaned_data.get('approved_distributors'))
            copy_default_entries(self.instance, self.user, distributors=not given)


class StandardEntryRecordForm(StandardEntryForm):
    """One product of a customer's standard, named by its category. When the
    customer still follows the install default for that category, its own
    standard is started first (a copy of the default), as on the page."""

    category = forms.ModelChoiceField(queryset=TechnologyCategory.objects.none(), label='Category')

    field_order = ['category']

    def __init__(self, *args, organization, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.user = user
        self.fields['category'].queryset = _categories()
        self.fields['category'].widget.attrs.setdefault('class', 'form-select form-select-sm')
        if self.instance.pk and self.instance.standard_id:
            self.initial.setdefault('category', self.instance.standard.category_id)

    def save(self, commit=True):
        entry = super().save(commit=False)
        category = self.cleaned_data['category']
        if not entry.standard_id or entry.standard.category_id != category.pk:
            entry.standard, _created = start_customer_standard(self.organization, category, self.user)
        if commit:
            entry.save()
        return entry
