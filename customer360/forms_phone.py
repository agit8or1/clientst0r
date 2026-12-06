"""116.38 forms.

Every choice list is limited to the customer being edited: its vendor
accounts, locations (own and shared), assets, WAN links and phone systems,
plus the vault entries the editing user may see there. A choice outside those
lists fails validation, so a crafted POST cannot link another customer's
records. A vault reference the editing user may not see is left out of the
form and kept unchanged on save.
"""
from django import forms
from django.db.models import Q

from customer360 import phone
from customer360.models import CustomerVendorAccount, PhoneNumber, PhoneSystem, PhoneTrunk
from customer360.models.phone import number_digits
from customer360.validators import validate_web_url

_TEXTAREA = {'rows': 3}
ENDPOINT_TYPES = ('phone', 'video_conferencing', 'paging_system', 'voip_gateway')


def _style(form):
    for name, f in form.fields.items():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, forms.SelectMultiple):
            w.attrs.setdefault('class', 'form-select')
            w.attrs.setdefault('size', 6)
        elif isinstance(w, forms.Select):
            w.attrs.setdefault('class', 'form-select')
        else:
            w.attrs.setdefault('class', 'form-control')
        if f.help_text:
            w.attrs.setdefault('aria-describedby', f'id_{name}_help')


def _vendor_accounts(org, current_ids=()):
    qs = CustomerVendorAccount.objects.filter(organization=org).filter(
        Q(archived=False) | Q(pk__in=[i for i in current_ids if i]))
    return qs.select_related('vendor').order_by('vendor__name', 'account_number')


def _locations(org):
    from locations.models import Location
    return (Location.objects.filter(Q(organization=org) | Q(associated_organizations=org))
            .distinct().order_by('name'))


def _systems(org, current_id=None):
    return PhoneSystem.objects.filter(organization=org).filter(
        Q(archived=False) | Q(pk=current_id or 0)).order_by('name')


class _VaultFieldMixin:
    """Single vault FK fields: offer only entries this user may see; a linked
    entry they may not see removes the field (kept unchanged on save)."""
    vault_fields = ()

    def _setup_vault(self, user, organization):
        choices = phone.credential_choices(user, organization)
        self.hidden_vault_fields = []
        for name in self.vault_fields:
            current = getattr(self.instance, f'{name}_id') if self.instance.pk else None
            if current and not choices.filter(pk=current).exists():
                del self.fields[name]
                self.hidden_vault_fields.append(name)
            else:
                self.fields[name].queryset = choices
                self.fields[name].label_from_instance = lambda p: p.title


class PhoneSystemForm(_VaultFieldMixin, forms.ModelForm):
    vault_fields = ('credential',)

    class Meta:
        model = PhoneSystem
        fields = [
            'name', 'platform', 'product', 'version', 'is_active', 'vendor_account', 'admin_portal_url',
            'credential', 'locations', 'default_emergency_location', 'hardware_assets', 'endpoint_assets', 'endpoint_count',
            'business_hours_routing', 'after_hours_routing', 'holiday_routing', 'auto_attendant', 'ring_groups',
            'voicemail', 'notes',
        ]
        labels = {
            'product': 'Product / version name',
            'is_active': 'Customer currently uses this system',
            'vendor_account': 'Provider (vendor account)',
            'admin_portal_url': 'Admin portal URL',
            'credential': 'Admin credential (vault entry)',
            'locations': 'Locations served',
            'default_emergency_location': 'Default E911 / emergency address (location)',
            'hardware_assets': 'PBX / gateway hardware (assets)',
            'endpoint_assets': 'Handsets and endpoints (assets)',
            'endpoint_count': 'Other endpoints (count)',
            'business_hours_routing': 'Business-hours routing',
            'after_hours_routing': 'After-hours routing',
            'holiday_routing': 'Holiday routing',
            'auto_attendant': 'Auto attendant / IVR menu',
            'ring_groups': 'Ring groups and queues',
            'voicemail': 'Voicemail and voicemail-to-email',
        }
        widgets = {
            'admin_portal_url': forms.URLInput(attrs={'placeholder': 'https://'}),
            'endpoint_count': forms.NumberInput(attrs={'min': 0}),
            **{f: forms.Textarea(attrs=_TEXTAREA) for f in (
                'business_hours_routing', 'after_hours_routing', 'holiday_routing', 'auto_attendant',
                'ring_groups', 'voicemail', 'notes')},
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from assets.models import Asset
        inst = self.instance
        self.fields['vendor_account'].queryset = _vendor_accounts(organization, (inst.vendor_account_id,))
        self.fields['locations'].queryset = _locations(organization)
        self.fields['default_emergency_location'].queryset = _locations(organization)
        assets = Asset.objects.filter(organization=organization).order_by('name')
        self.fields['hardware_assets'].queryset = assets
        current_endpoints = list(inst.endpoint_assets.values_list('pk', flat=True)) if inst.pk else []
        self.fields['endpoint_assets'].queryset = assets.filter(
            Q(asset_type__in=ENDPOINT_TYPES) | Q(pk__in=current_endpoints))
        self._setup_vault(user, organization)
        _style(self)

    def clean_admin_portal_url(self):
        return validate_web_url(self.cleaned_data.get('admin_portal_url'))


class PhoneNumberForm(_VaultFieldMixin, forms.ModelForm):
    vault_fields = ('porting_pin',)

    class Meta:
        model = PhoneNumber
        fields = ['number', 'number_type', 'phone_system', 'assigned_to', 'carrier', 'emergency_location',
                  'porting_status', 'porting_date', 'porting_pin', 'notes']
        labels = {
            'number_type': 'Type',
            'phone_system': 'Phone system',
            'carrier': 'Carrier (vendor account)',
            'emergency_location': 'E911 / emergency address (location)',
            'porting_pin': 'Porting PIN (vault entry)',
        }
        widgets = {
            'porting_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'notes': forms.Textarea(attrs=_TEXTAREA),
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        inst = self.instance
        self.fields['phone_system'].queryset = _systems(organization, inst.phone_system_id)
        self.fields['carrier'].queryset = _vendor_accounts(organization, (inst.carrier_id,))
        self.fields['emergency_location'].queryset = _locations(organization)
        self._setup_vault(user, organization)
        _style(self)

    def clean_number(self):
        value = (self.cleaned_data.get('number') or '').strip()
        digits = number_digits(value)
        if len(digits) < 3:
            raise forms.ValidationError('Enter a phone number with at least three digits.')
        clash = PhoneNumber.objects.filter(organization=self.organization, archived=False, digits=digits)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('This customer already has this number recorded.')
        return value


class PhoneTrunkForm(forms.ModelForm):
    class Meta:
        model = PhoneTrunk
        fields = ['name', 'trunk_type', 'phone_system', 'carrier', 'channels', 'location', 'circuit_id',
                  'wan_connection', 'notes']
        labels = {
            'trunk_type': 'Type',
            'phone_system': 'Phone system',
            'carrier': 'Carrier (vendor account)',
            'channels': 'Channels / lines',
            'circuit_id': 'Circuit id',
            'wan_connection': 'WAN / internet link',
        }
        widgets = {
            'channels': forms.NumberInput(attrs={'min': 0}),
            'notes': forms.Textarea(attrs=_TEXTAREA),
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.hidden_vault_fields = []
        from locations.models import WAN
        inst = self.instance
        self.fields['phone_system'].queryset = _systems(organization, inst.phone_system_id)
        self.fields['carrier'].queryset = _vendor_accounts(organization, (inst.carrier_id,))
        self.fields['location'].queryset = _locations(organization)
        self.fields['wan_connection'].queryset = (WAN.objects.filter(organization=organization)
                                                  .select_related('location').order_by('name'))
        self.fields['wan_connection'].label_from_instance = lambda w: f'{w.name} ({w.location.name})'
        _style(self)
