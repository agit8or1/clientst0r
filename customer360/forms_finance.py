"""116.19 budget line and 116.20 roadmap item forms.

Every choice list is limited to the customer being edited (quotes and
requisitions for that customer, its own roadmap items and assets), so a
crafted POST cannot link another customer's records.
"""
from django import forms
from django.db.models import Q

from .models import TechnologyBudgetLine, TechnologyRoadmapItem

_TEXT = {'class': 'form-control'}
_SELECT = {'class': 'form-select'}


def _date():
    return forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d')


def _customer_quotes(org):
    from psa.models import Quote
    return Quote.objects.filter(Q(organization=org) | Q(client_org=org)).only(
        'id', 'quote_number', 'title').order_by('-created_at')


def _customer_requisitions(org):
    from psa.models import PurchaseRequisition
    return PurchaseRequisition.objects.filter(Q(organization=org) | Q(client_org=org)).only(
        'id', 'pr_number', 'title').order_by('-requested_at')


class BudgetLineForm(forms.ModelForm):
    class Meta:
        model = TechnologyBudgetLine
        fields = ['title', 'kind', 'category', 'amount', 'fiscal_year', 'fiscal_quarter', 'status',
                  'quote', 'requisition', 'roadmap_item', 'notes']
        labels = {
            'kind': 'Line type',
            'fiscal_year': 'Fiscal year',
            'fiscal_quarter': 'Fiscal quarter',
            'quote': 'Linked quote',
            'requisition': 'Linked purchase requisition',
            'roadmap_item': 'Linked roadmap item',
        }
        widgets = {
            'title': forms.TextInput(attrs=_TEXT),
            'kind': forms.Select(attrs=_SELECT),
            'category': forms.Select(attrs=_SELECT),
            'amount': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0'}),
            'fiscal_year': forms.NumberInput(attrs={'class': 'form-control', 'min': 2000, 'max': 2100}),
            'fiscal_quarter': forms.Select(attrs=_SELECT),
            'status': forms.Select(attrs=_SELECT),
            'quote': forms.Select(attrs=_SELECT),
            'requisition': forms.Select(attrs=_SELECT),
            'roadmap_item': forms.Select(attrs=_SELECT),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields['fiscal_quarter'].required = False
        self.fields['quote'].queryset = _customer_quotes(organization)
        self.fields['quote'].label_from_instance = lambda q: f'{q.quote_number} {q.title}'.strip()
        self.fields['requisition'].queryset = _customer_requisitions(organization)
        self.fields['requisition'].label_from_instance = lambda r: f'{r.pr_number} {r.title}'.strip()
        self.fields['roadmap_item'].queryset = TechnologyRoadmapItem.objects.filter(
            organization=organization, archived=False).order_by('title')


class RoadmapItemForm(forms.ModelForm):
    class Meta:
        model = TechnologyRoadmapItem
        fields = ['title', 'description', 'category', 'priority', 'status', 'target_year', 'target_quarter',
                  'target_date', 'estimated_cost', 'assets', 'source_finding', 'source_asset']
        labels = {
            'target_year': 'Target year',
            'target_quarter': 'Target quarter',
            'target_date': 'Target date',
            'estimated_cost': 'Estimated cost',
            'assets': 'Linked assets',
            'source_finding': 'Raised from lifecycle finding',
            'source_asset': 'Asset of that finding',
        }
        widgets = {
            'title': forms.TextInput(attrs=_TEXT),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'category': forms.Select(attrs=_SELECT),
            'priority': forms.Select(attrs=_SELECT),
            'status': forms.Select(attrs=_SELECT),
            'target_year': forms.NumberInput(attrs={'class': 'form-control', 'min': 2000, 'max': 2100}),
            'target_quarter': forms.Select(attrs=_SELECT),
            'target_date': _date(),
            'estimated_cost': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0'}),
            'assets': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 6}),
            'source_finding': forms.Select(attrs=_SELECT),
            'source_asset': forms.Select(attrs=_SELECT),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields['target_quarter'].required = False
        from assets.models import Asset
        assets = Asset.objects.filter(organization=organization).only('id', 'name').order_by('name')
        self.fields['assets'].queryset = assets
        self.fields['source_asset'].queryset = assets

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('target_quarter') and not cleaned.get('target_year'):
            self.add_error('target_year', 'Give the year of the target quarter.')
        if cleaned.get('source_finding') and not cleaned.get('source_asset'):
            self.add_error('source_asset', 'Pick the asset the finding is about.')
        if cleaned.get('source_asset') and not cleaned.get('source_finding'):
            self.add_error('source_finding', 'Pick the kind of finding, or clear the asset.')
        return cleaned
