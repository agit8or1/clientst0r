"""Forms of the business risk profile (118.4) and the external exposure
inventory (118.5). Every related-record choice is limited to the customer."""
from __future__ import annotations

import ipaddress

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q

from . import vocab
from .inputs import COUNT_KEYS, customer_locations
from .models import BusinessProcess, BusinessProfile, DataClassificationRecord, ExternalService, IndustryTemplate


class ListField(forms.CharField):
    """A JSON list edited as comma-separated text."""

    def __init__(self, *args, item_validator=None, upper=False, **kwargs):
        kwargs.setdefault('required', False)
        super().__init__(*args, **kwargs)
        self.item_validator = item_validator
        self.upper = upper

    def prepare_value(self, value):
        if isinstance(value, (list, tuple)):
            return ', '.join(str(v) for v in value)
        return value

    def to_python(self, value):
        if isinstance(value, (list, tuple)):
            items = [str(v) for v in value]
        else:
            items = [p.strip() for p in (value or '').replace('\n', ',').split(',')]
        items = [i.upper() if self.upper else i for i in items if i]
        out = []
        for i in items:
            if self.item_validator:
                i = self.item_validator(i)
            if i not in out:
                out.append(i)
        return out


def country_code(value):
    from core.iso3166 import is_valid_code
    if value == '*' or is_valid_code(value):
        return value
    raise ValidationError(f'"{value}" is not an ISO 3166 two-letter country code (or * for worldwide).')


def ip_or_network(value):
    try:
        return str(ipaddress.ip_network(value, strict=False)) if '/' in value else str(ipaddress.ip_address(value))
    except ValueError:
        raise ValidationError(f'"{value}" is not an IP address or network.')


def port_spec(value):
    proto, _sep, port = value.lower().partition('/')
    if not port:
        proto, port = 'tcp', proto
    if proto not in ('tcp', 'udp') or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValidationError(f'"{value}" is not a port such as tcp/443.')
    return f'{proto}/{int(port)}'


def _style(form):
    for name, field in form.fields.items():
        w = field.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, (forms.Select, forms.NullBooleanSelect)) and not isinstance(w, forms.SelectMultiple):
            w.attrs.setdefault('class', 'form-select')
        elif isinstance(w, forms.SelectMultiple):
            w.attrs.setdefault('class', 'form-select')
            w.attrs.setdefault('size', '5')
        else:
            w.attrs.setdefault('class', 'form-control')


class TriStateField(forms.NullBooleanField):
    widget = forms.Select(choices=[('unknown', 'Unknown'), ('true', 'Yes'), ('false', 'No')])

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('required', False)
        super().__init__(*args, widget=forms.Select(choices=[('unknown', 'Unknown'), ('true', 'Yes'),
                                                             ('false', 'No')]), **kwargs)

    def prepare_value(self, value):
        return {True: 'true', False: 'false'}.get(value, 'unknown')

    def to_python(self, value):
        return {'true': True, 'false': False, True: True, False: False}.get(value)


class BusinessProfileForm(forms.ModelForm):
    operating_regions = ListField(label='Geographic operating regions')
    application_access_countries = ListField(label='Countries requiring application access', upper=True,
                                             item_validator=country_code, help_text='ISO codes, e.g. US, CA.')
    employee_access_countries = ListField(label='Countries requiring employee access', upper=True,
                                          item_validator=country_code)
    regulatory_requirements = ListField(label='Regulatory requirements',
                                        help_text='As the customer reports them. Recording a requirement is not a '
                                                  'compliance claim.')
    has_cyber_insurance = TriStateField(label='Cyber insurance')
    verified = forms.BooleanField(required=False, label='I verified these answers with the customer or records')

    class Meta:
        model = BusinessProfile
        fields = ['industry_template', 'remote_employee_count', 'operating_hours', 'after_hours_requirements',
                  'operating_regions', 'application_access_countries', 'employee_access_countries',
                  'international_travel', 'customer_facing_technology', 'revenue_dependency',
                  'continuity_requirements', 'max_tolerable_downtime_hours', 'downtime_cost_per_hour',
                  'seasonal_requirements', 'internal_it_resources', 'msp_responsibilities',
                  'customer_responsibilities', 'shared_responsibilities', 'annual_security_budget',
                  'has_cyber_insurance', 'cyber_insurance_carrier', 'cyber_insurance_coverage',
                  'cyber_insurance_renewal', 'regulatory_requirements', 'notes']
        labels = {'industry_template': 'Industry template', 'remote_employee_count': 'Remote employees',
                  'operating_hours': 'Business operating hours', 'international_travel': 'International travel',
                  'revenue_dependency': 'Revenue dependency on technology',
                  'continuity_requirements': 'Business continuity requirements',
                  'max_tolerable_downtime_hours': 'Maximum tolerable downtime (hours)',
                  'downtime_cost_per_hour': 'Estimated downtime cost per hour',
                  'seasonal_requirements': 'Seasonal business requirements',
                  'annual_security_budget': 'Annual security budget',
                  'cyber_insurance_coverage': 'Cyber insurance coverage amount',
                  'cyber_insurance_renewal': 'Cyber insurance renewal'}
        widgets = {f: forms.Textarea(attrs={'rows': 2}) for f in (
            'after_hours_requirements', 'international_travel', 'customer_facing_technology',
            'continuity_requirements', 'seasonal_requirements', 'internal_it_resources', 'msp_responsibilities',
            'customer_responsibilities', 'shared_responsibilities', 'notes')}
        widgets['cyber_insurance_renewal'] = forms.DateInput(attrs={'type': 'date'})

    def __init__(self, *args, record_counts=None, can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['industry_template'].queryset = IndustryTemplate.objects.filter(is_active=True)
        self.fields['industry_template'].help_text = ('A starting point for weights and control emphasis. It never '
                                                      'claims compliance.')
        counts = record_counts or {}
        overrides = (self.instance.count_overrides or {}) if self.instance else {}
        for key, label in COUNT_KEYS:
            rec = counts.get(key)
            self.fields[f'count_{key}'] = forms.IntegerField(
                required=False, min_value=0, label=f'{label} (override)', initial=overrides.get(key),
                help_text=f'From records: {rec if rec is not None else "not recorded"}. Leave empty to use it.')
        if not can_verify:
            del self.fields['verified']
        _style(self)

    def count_fields(self):
        return [self[f'count_{k}'] for k, _l in COUNT_KEYS]

    def other_fields(self):
        skip = {f'count_{k}' for k, _l in COUNT_KEYS} | {'verified'}
        return [self[n] for n in self.fields if n not in skip]

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.count_overrides = {k: self.cleaned_data[f'count_{k}'] for k, _l in COUNT_KEYS
                               if self.cleaned_data.get(f'count_{k}') is not None}
        if commit:
            obj.save()
        return obj


class DataClassificationForm(forms.ModelForm):
    present = TriStateField(label='Held by the customer')
    verified = forms.BooleanField(required=False, label='I verified this classification')

    class Meta:
        model = DataClassificationRecord
        fields = ['present', 'residence', 'applications', 'systems', 'backup_locations', 'access_description',
                  'external_sharing', 'encryption', 'retention_requirement', 'impact_disclosure',
                  'impact_destruction', 'impact_unavailability', 'notes']
        labels = {'residence': 'Where it resides', 'applications': 'Applications that process it',
                  'systems': 'Systems that hold it', 'backup_locations': 'Where it is backed up',
                  'access_description': 'Who has access', 'retention_requirement': 'Retention requirements',
                  'impact_disclosure': 'Business impact of disclosure',
                  'impact_destruction': 'Business impact of destruction',
                  'impact_unavailability': 'Business impact of unavailability'}
        widgets = {f: forms.Textarea(attrs={'rows': 2}) for f in (
            'residence', 'backup_locations', 'access_description', 'external_sharing', 'notes')}

    def __init__(self, *args, org=None, can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Service
        self.fields['applications'].queryset = Service.objects.filter(organization=org).order_by('name')
        self.fields['systems'].queryset = Asset.objects.filter(organization=org).order_by('name')
        if not can_verify:
            del self.fields['verified']
        _style(self)


class BusinessProcessForm(forms.ModelForm):
    class Meta:
        model = BusinessProcess
        fields = ['name', 'description', 'max_tolerable_downtime_hours', 'services', 'assets', 'locations',
                  'vendor_accounts']
        labels = {'max_tolerable_downtime_hours': 'Maximum tolerable downtime (hours)',
                  'services': 'Applications and services it depends on', 'assets': 'Systems it depends on',
                  'locations': 'Locations it depends on', 'vendor_accounts': 'Vendors it depends on'}
        widgets = {'description': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, org=None, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Service
        from customer360.models import CustomerVendorAccount
        self.org = org
        self.fields['services'].queryset = Service.objects.filter(organization=org).order_by('name')
        self.fields['assets'].queryset = Asset.objects.filter(organization=org).order_by('name')
        self.fields['locations'].queryset = customer_locations(org).order_by('name')
        self.fields['vendor_accounts'].queryset = CustomerVendorAccount.objects.filter(
            organization=org, archived=False).select_related('vendor')
        _style(self)

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        qs = BusinessProcess.objects.filter(organization=self.org, name__iexact=name)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError('This customer already has a process with this name.')
        return name


# -- external services ------------------------------------------------------------------------

GENERAL_FIELDS = ['name', 'description', 'business_purpose', 'app_type', 'app_type_other', 'business_owner',
                  'technical_owner', 'responsible_vendor', 'responsible_technician', 'criticality',
                  'data_classifications', 'user_count', 'exposure', 'public_access_purpose',
                  'public_access_required', 'public_access_reason', 'private_alternative_available',
                  'exposure_approved_by', 'exposure_approved_on', 'last_justification_review']
HOSTING_FIELDS = ['hosting_type', 'location', 'hosting_service', 'cloud_service', 'business_application', 'service',
                  'assets', 'hosting_provider', 'hosting_region', 'virtualization_platform', 'os_name', 'os_version',
                  'app_version', 'support_status', 'end_of_life', 'patch_responsibility', 'backup_responsibility',
                  'security_responsibility']
NETWORK_FIELDS = ['domains', 'hostnames', 'website_monitors', 'reverse_proxy', 'load_balancer', 'waf',
                  'network_segment', 'required_countries', 'permitted_countries', 'approved_user_groups',
                  'approved_devices', 'access_schedule', 'vendor_access_requirements', 'last_rule_review']
# Infrastructure detail shown and edited only with threat_view_sensitive.
SENSITIVE_FIELDS = ['public_ips', 'internal_destination', 'ports', 'firewall_asset', 'firewall_rules',
                    'nat_rules', 'approved_source_networks']


class ExternalServiceForm(forms.ModelForm):
    data_classifications = forms.MultipleChoiceField(
        choices=vocab.DATA_CLASSIFICATIONS, required=False, label='Data classifications',
        widget=forms.SelectMultiple(attrs={'size': '6'}))
    public_access_required = TriStateField(label='Public access required')
    private_alternative_available = TriStateField(label='Private access alternative available')
    required_countries = ListField(label='Required access countries', upper=True, item_validator=country_code,
                                   help_text='ISO codes; * means worldwide.')
    permitted_countries = ListField(label='Permitted access countries', upper=True, item_validator=country_code)
    public_ips = ListField(label='Public IP addresses', item_validator=ip_or_network)
    ports = ListField(label='Protocols and ports', item_validator=port_spec, help_text='e.g. tcp/443, udp/1194')
    approved_source_networks = ListField(label='Approved source networks', item_validator=ip_or_network)

    class Meta:
        model = ExternalService
        fields = GENERAL_FIELDS + HOSTING_FIELDS + NETWORK_FIELDS + SENSITIVE_FIELDS
        labels = {'app_type': 'Application type', 'app_type_other': 'Other type (name)',
                  'responsible_vendor': 'Responsible vendor', 'criticality': 'Business criticality',
                  'user_count': 'Number of users', 'exposure': 'Exposure type',
                  'public_access_purpose': 'Intended audience',
                  'public_access_reason': 'Reason public access is required',
                  'exposure_approved_by': 'External exposure approved by',
                  'exposure_approved_on': 'Approved on', 'last_justification_review': 'Last business justification review',
                  'hosting_type': 'Hosting', 'location': 'Customer location',
                  'hosting_service': 'Hosting service (Customer 360)', 'cloud_service': 'Cloud service (Customer 360)',
                  'business_application': 'Business application (Customer 360)',
                  'service': 'Service record', 'assets': 'Associated servers or appliances',
                  'os_name': 'Operating system', 'os_version': 'Operating system version',
                  'app_version': 'Application version', 'end_of_life': 'End-of-life date',
                  'domains': 'Associated domains', 'hostnames': 'Associated DNS records',
                  'website_monitors': 'Certificate / uptime monitors', 'waf': 'Web application firewall',
                  'network_segment': 'Network segment', 'firewall_asset': 'Associated firewall',
                  'firewall_rules': 'Associated firewall rules', 'nat_rules': 'Associated NAT rules',
                  'internal_destination': 'Internal destination', 'last_rule_review': 'Last rule review',
                  'approved_user_groups': 'Approved user groups', 'approved_devices': 'Approved devices',
                  'access_schedule': 'Access schedule', 'vendor_access_requirements': 'Vendor access requirements'}
        widgets = {f: forms.Textarea(attrs={'rows': 2}) for f in (
            'description', 'business_purpose', 'public_access_reason', 'internal_destination', 'firewall_rules',
            'nat_rules', 'approved_user_groups', 'approved_devices', 'vendor_access_requirements')}
        for f in ('exposure_approved_on', 'last_justification_review', 'end_of_life', 'last_rule_review'):
            widgets[f] = forms.DateInput(attrs={'type': 'date'})

    def __init__(self, *args, org=None, sensitive=False, can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Contact, Service
        from customer360.models import (BusinessApplication, CloudService, CustomerDomain, CustomerHostname,
                                        CustomerVendorAccount, HostingService)
        from monitoring.models import VLAN, WebsiteMonitor
        self.org = org
        self.sensitive = sensitive
        f = self.fields
        f['business_owner'].queryset = Contact.objects.filter(organization=org)
        f['technical_owner'].queryset = Contact.objects.filter(organization=org)
        f['responsible_vendor'].queryset = CustomerVendorAccount.objects.filter(
            organization=org, archived=False).select_related('vendor')
        User = get_user_model()
        f['responsible_technician'].queryset = User.objects.filter(is_active=True).filter(
            Q(is_superuser=True) | Q(profile__user_type='staff')).order_by('username')
        f['location'].queryset = customer_locations(org).order_by('name')
        f['hosting_service'].queryset = HostingService.objects.filter(organization=org, is_archived=False)
        f['cloud_service'].queryset = CloudService.objects.filter(organization=org)
        f['business_application'].queryset = BusinessApplication.objects.filter(service__organization=org)
        f['service'].queryset = Service.objects.filter(organization=org)
        f['assets'].queryset = Asset.objects.filter(organization=org).order_by('name')
        f['domains'].queryset = CustomerDomain.objects.filter(organization=org, is_archived=False)
        f['hostnames'].queryset = CustomerHostname.objects.filter(organization=org, is_archived=False)
        f['website_monitors'].queryset = WebsiteMonitor.objects.filter(organization=org)
        f['network_segment'].queryset = VLAN.objects.filter(organization=org)
        f['firewall_asset'].queryset = Asset.objects.filter(organization=org).order_by('name')
        f['public_access_purpose'].help_text = ('Drives context-aware scoring: a worldwide public website is not '
                                                'penalised for having no geographic restriction.')
        if not sensitive:
            for name in SENSITIVE_FIELDS:
                del f[name]
        if can_verify:
            f['verified'] = forms.BooleanField(required=False, label='I verified this service record')
        _style(self)

    def group(self, names):
        return [self[n] for n in names if n in self.fields]

    def general(self):
        return self.group(GENERAL_FIELDS)

    def hosting(self):
        return self.group(HOSTING_FIELDS)

    def network(self):
        return self.group(NETWORK_FIELDS)

    def sensitive_fields(self):
        return self.group(SENSITIVE_FIELDS)

    def clean(self):
        data = super().clean()
        if data.get('app_type') == 'other' and not (data.get('app_type_other') or '').strip():
            self.add_error('app_type_other', 'Name the application type.')
        return data


SAFEGUARD_STATES = [(k, label) for k, label in vocab.TECHNICAL_STATES]
