"""Forms for hostnames (FQDNs) and hosting services (116.37).

Every choice list is limited to the customer's own records; a foreign id
posted from another customer is refused by the form as an invalid choice.
"""
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from customer360.domain_names import is_internal_name, normalize_domain
from customer360.models import CustomerHostname, HostingService

TEXTAREA_ROWS = 2


def _style(form):
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault('class', 'form-check-input')
        elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
            widget.attrs.setdefault('class', 'form-select')
        else:
            widget.attrs.setdefault('class', 'form-control')
        if isinstance(widget, forms.Textarea):
            widget.attrs['rows'] = TEXTAREA_ROWS


def _current_or(qs, archived_field, current_pk):
    """Live rows plus the one already linked (so an edit never silently drops it)."""
    q = Q(**{archived_field: False})
    if current_pk:
        q |= Q(pk=current_pk)
    return qs.filter(q)


def _credential_field(form, user, organization):
    from customer360.vendor_accounts import credential_choices
    creds = credential_choices(user, organization)
    current = form.instance.credential_id if form.instance and form.instance.pk else None
    if current and not creds.filter(pk=current).exists():
        # The editor may not see the linked entry: keep it as it is rather
        # than show (or silently clear) a reference they cannot read.
        del form.fields['credential']
    else:
        form.fields['credential'].queryset = creds
        form.fields['credential'].label_from_instance = lambda p: p.title


def _grouped(form, groups):
    out = []
    for title, names in groups:
        fields = [form[n] for n in names if n in form.fields]
        if fields:
            out.append((title, fields))
    return out


class _ContactChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.first_name} {obj.last_name}'.strip()


class _ContactMultiChoice(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.first_name} {obj.last_name}'.strip()


HOSTNAME_GROUPS = [
    ('Host name', ['fqdn', 'is_internal', 'purpose', 'points_to']),
    ('Served by', ['asset', 'hosting_service', 'cloud_service', 'application']),
    ('Certificate', ['tls_provider', 'tls_expires_on']),
    ('People and notes', ['owner_contact', 'responsible', 'notes']),
]


class HostnameForm(forms.ModelForm):
    owner_contact = _ContactChoice(queryset=None, required=False, label='Owner (customer contact)')

    class Meta:
        model = CustomerHostname
        fields = [f for _g, names in HOSTNAME_GROUPS for f in names]
        labels = {
            'fqdn': 'Host name (FQDN)', 'is_internal': 'Internal only (not on the public internet)',
            'points_to': 'Points to (IP addresses or CNAME target)', 'asset': 'Asset',
            'hosting_service': 'Hosting service', 'cloud_service': 'Cloud service',
            'application': 'Line-of-business application', 'tls_provider': 'TLS certificate provider',
            'tls_expires_on': 'Certificate expires', 'responsible': 'Responsible',
        }
        widgets = {'tls_expires_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from assets.models import Asset, Contact
        from customer360.models import BusinessApplication, CloudService
        inst = self.instance if self.instance and self.instance.pk else None
        self.fields['asset'].queryset = Asset.objects.filter(organization=organization).order_by('name')
        self.fields['hosting_service'].queryset = _current_or(
            HostingService.objects.filter(organization=organization), 'is_archived',
            inst.hosting_service_id if inst else None).order_by('name')
        self.fields['cloud_service'].queryset = _current_or(
            CloudService.objects.filter(organization=organization), 'archived',
            inst.cloud_service_id if inst else None).order_by('name')
        self.fields['application'].queryset = _current_or(
            BusinessApplication.objects.filter(service__organization=organization).select_related('service'),
            'archived', inst.application_id if inst else None).order_by('service__name')
        self.fields['owner_contact'].queryset = Contact.objects.filter(
            organization=organization).order_by('last_name', 'first_name')
        if inst:
            self.initial['fqdn'] = inst.display_name
        _style(self)

    def clean(self):
        cleaned = super().clean()
        raw = self.data.get(self.add_prefix('fqdn'), '')
        if raw:
            try:
                name = normalize_domain(raw, allow_internal=True)
            except ValidationError as e:
                self.add_error('fqdn', e)
                return cleaned
            cleaned['fqdn'] = name
            if is_internal_name(name):
                cleaned['is_internal'] = True
            clash = CustomerHostname.objects.filter(organization=self.organization, fqdn=name)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error('fqdn', 'This customer already has this host name recorded.')
        return cleaned

    def _post_clean(self):
        self.instance.organization = self.organization
        super()._post_clean()

    def grouped(self):
        return _grouped(self, HOSTNAME_GROUPS)


HOSTING_GROUPS = [
    ('Service', ['name', 'service_type', 'vendor_account', 'plan', 'account_id', 'control_panel_url', 'credential']),
    ('Server', ['server', 'region']),
    ('Renewal', ['renewal_date', 'auto_renew', 'renewal_notice_days']),
    ('Backups', ['backup_responsibility', 'backup_details', 'backup_plans']),
    ('Linked domains and people', ['domains', 'contacts', 'provider_support']),
    ('Notes', ['notes']),
]


class HostingServiceForm(forms.ModelForm):
    auto_renew = forms.NullBooleanField(
        required=False, label='Auto-renew', widget=forms.NullBooleanSelect(attrs={'class': 'form-select'}))
    contacts = _ContactMultiChoice(queryset=None, required=False, label='Customer contacts')
    renewal_notice_days = forms.IntegerField(
        required=False, min_value=0, max_value=365, initial=30, label='Renewal warning (days)',
        help_text='Days before the renewal date to e-mail and flag it (empty: 30)')

    def clean_renewal_notice_days(self):
        value = self.cleaned_data.get('renewal_notice_days')
        return 30 if value is None else value

    class Meta:
        model = HostingService
        fields = [f for _g, names in HOSTING_GROUPS for f in names]
        labels = {
            'service_type': 'Type', 'vendor_account': 'Provider (vendor account)', 'plan': 'Plan / product',
            'account_id': 'Account id', 'control_panel_url': 'Control panel URL',
            'credential': 'Admin credential (vault entry)', 'server': 'Server / IP', 'region': 'Data center / region',
            'backup_responsibility': 'Who backs it up', 'backup_details': 'How it is backed up',
            'backup_plans': 'Backup plans', 'domains': 'Domains hosted here',
            'provider_support': 'Provider support contact', 'renewal_notice_days': 'Renewal warning (days)',
        }
        widgets = {'renewal_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from assets.models import Contact
        from customer360.models import BackupPlan, CustomerDomain, CustomerVendorAccount
        inst = self.instance if self.instance and self.instance.pk else None
        self.fields['vendor_account'].queryset = _current_or(
            CustomerVendorAccount.objects.filter(organization=organization).select_related('vendor'), 'archived',
            inst.vendor_account_id if inst else None)
        self.fields['backup_plans'].queryset = BackupPlan.objects.filter(organization=organization).order_by('name')
        self.fields['domains'].queryset = CustomerDomain.objects.filter(
            organization=organization).order_by('name')
        self.fields['domains'].label_from_instance = lambda d: d.display_name
        self.fields['contacts'].queryset = Contact.objects.filter(
            organization=organization).order_by('last_name', 'first_name')
        _credential_field(self, user, organization)
        _style(self)

    def _post_clean(self):
        self.instance.organization = self.organization
        super()._post_clean()

    def grouped(self):
        return _grouped(self, HOSTING_GROUPS)
