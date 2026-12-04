"""116.13 / 116.14 forms.

Every choice list is limited to the customer being edited (its contacts,
assets, locations, subnets, vendor accounts, and the vault entries the
editing user may see there). A choice outside those lists fails validation,
so a crafted POST cannot link another customer's records. Vault references
the editing user may not see are not offered and are kept unchanged on save.
"""
from django import forms

from customer360 import sites
from customer360.models import DHCPScope, DirectoryEnvironment, HAGroup, LocationFacility, VPNConnection
from customer360.validators import validate_web_url


def _style(form):
    for name, field in form.fields.items():
        w = field.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, (forms.Select, forms.SelectMultiple)):
            w.attrs.setdefault('class', 'form-select')
            if isinstance(w, forms.SelectMultiple):
                w.attrs.setdefault('size', 5)
        else:
            w.attrs.setdefault('class', 'form-control')
        if isinstance(w, forms.Textarea):
            w.attrs.setdefault('rows', 3)
        if field.help_text:
            w.attrs.setdefault('aria-describedby', f'id_{name}_help')


def _contact_label(c):
    label = f'{c.first_name} {c.last_name}'.strip()
    return f'{label} — {c.title}' if c.title else label


def _asset_label(a):
    return f'{a.name} ({a.get_asset_type_display()})'


class _OrgForm(forms.ModelForm):
    """Base: limits Asset / Location / Contact querysets to the customer."""

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.user = user
        self._scope_fields()
        _style(self)

    def _assets(self):
        from assets.models import Asset
        return Asset.objects.filter(organization=self.organization).order_by('name')

    def _scope_fields(self):
        from assets.models import Asset, Contact
        from locations.models import Location
        for name, field in self.fields.items():
            qs = getattr(field, 'queryset', None)
            if qs is None:
                continue
            if qs.model is Asset:
                field.queryset = self._assets()
                field.label_from_instance = _asset_label
            elif qs.model is Location:
                field.queryset = sites.customer_locations(self.organization)
                field.label_from_instance = lambda loc: loc.name
            elif qs.model is Contact:
                field.queryset = Contact.objects.filter(organization=self.organization).order_by(
                    'last_name', 'first_name')
                field.label_from_instance = _contact_label


class LocationFacilityForm(_OrgForm):
    class Meta:
        model = LocationFacility
        fields = ['office_hours', 'building_access', 'parking', 'shipping_address', 'onsite_contacts',
                  'server_room', 'network_closets', 'demarc', 'wireless_notes', 'emergency_procedures',
                  'access_codes', 'notes']
        labels = {
            'onsite_contacts': 'Onsite contacts',
            'access_codes': 'Access codes (vault entries)',
            'network_closets': 'Network closets',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        visible = sites.credential_choices(self.user, self.organization)
        self.fields['access_codes'].queryset = visible
        self.fields['access_codes'].label_from_instance = lambda p: p.title
        # References to entries this user may not see stay as they are.
        self.hidden_access_code_ids = []
        if self.instance.pk:
            current = set(self.instance.access_codes.values_list('pk', flat=True))
            shown = set(visible.filter(pk__in=current).values_list('pk', flat=True))
            self.hidden_access_code_ids = sorted(current - shown)

    def _save_m2m(self):
        super()._save_m2m()
        if self.hidden_access_code_ids:
            self.instance.access_codes.add(*self.hidden_access_code_ids)


class DirectoryEnvironmentForm(_OrgForm):
    class Meta:
        model = DirectoryEnvironment
        fields = ['kind', 'name', 'primary_domain', 'functional_level', 'tenant_id', 'admin_portal_url',
                  'domain_controllers', 'locations', 'notes']
        labels = {'admin_portal_url': 'Admin portal URL', 'tenant_id': 'Tenant ID',
                  'primary_domain': 'NetBIOS name / primary domain'}

    def clean_admin_portal_url(self):
        return validate_web_url(self.cleaned_data.get('admin_portal_url'))


class VPNConnectionForm(_OrgForm):
    class Meta:
        model = VPNConnection
        fields = ['name', 'vpn_type', 'protocol', 'local_endpoint', 'remote_endpoint', 'gateway_asset',
                  'locations', 'vendor_account', 'credential', 'notes']
        labels = {'gateway_asset': 'Gateway / firewall', 'vendor_account': 'Provider account',
                  'credential': 'Credential (vault entry)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from customer360.models import CustomerVendorAccount
        self.fields['vendor_account'].queryset = (CustomerVendorAccount.objects
                                                  .filter(organization=self.organization, archived=False)
                                                  .select_related('vendor'))
        choices = sites.credential_choices(self.user, self.organization)
        current = self.instance.credential_id if self.instance.pk else None
        if current and not choices.filter(pk=current).exists():
            del self.fields['credential']
            self.credential_hidden = True
        else:
            self.fields['credential'].queryset = choices
            self.fields['credential'].label_from_instance = lambda p: p.title
            self.credential_hidden = False


class DHCPScopeForm(_OrgForm):
    class Meta:
        model = DHCPScope
        fields = ['name', 'server', 'location', 'subnet', 'range_start', 'range_end', 'lease_time', 'failover',
                  'notes']
        labels = {'range_start': 'Range start', 'range_end': 'Range end', 'subnet': 'Subnet (IPAM)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from monitoring.models import Subnet
        self.fields['subnet'].queryset = Subnet.objects.filter(organization=self.organization).order_by('network')


class HAGroupForm(_OrgForm):
    class Meta:
        model = HAGroup
        fields = ['name', 'kind', 'members', 'location', 'virtual_address', 'failover_notes', 'notes']
        labels = {'virtual_address': 'Virtual address / cluster name', 'members': 'Member assets'}

    def clean_members(self):
        members = self.cleaned_data.get('members')
        if members is not None and len(members) < 2:
            raise forms.ValidationError('An HA group has at least two member assets.')
        return members
