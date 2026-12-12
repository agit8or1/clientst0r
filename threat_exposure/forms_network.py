"""Forms of the internal network (118.6) and remote access (118.9) pages."""
from __future__ import annotations

from django import forms
from django.db.models import Q

from . import vocab
from .models import ApprovedRemoteTool, NetworkScopeDetail, RemoteAccessMethod, WebCategoryPolicy
from .models.remote import DETECTION_STATUSES


def _style(form):
    for field in form.fields.values():
        w = field.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, (forms.Select, forms.SelectMultiple)):
            w.attrs.setdefault('class', 'form-select form-select-sm')
        else:
            w.attrs.setdefault('class', 'form-control form-control-sm')


class ControlAnswerForm(forms.Form):
    """One control answer. Unknown is always available; not applicable needs
    a justification; "verified" needs the verify permission (checked on save)."""
    state = forms.ChoiceField(choices=vocab.TECHNICAL_STATES, initial='unknown')
    coverage_numerator = forms.IntegerField(min_value=0, required=False, label='Covered')
    coverage_denominator = forms.IntegerField(min_value=0, required=False, label='Total')
    evidence_summary = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}),
                                       label='Configuration and evidence')
    justification = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                    label='Justification (required for not applicable)')
    compensating = forms.BooleanField(required=False, label='A documented compensating control applies')
    verified = forms.BooleanField(required=False, label='I verified this myself (technician verified)')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean(self):
        data = super().clean()
        num, den = data.get('coverage_numerator'), data.get('coverage_denominator')
        if (num is None) != (den is None):
            self.add_error('coverage_denominator', 'Give both the covered and the total count, or neither.')
        elif num is not None and num > den:
            self.add_error('coverage_numerator', 'Covered cannot exceed the total.')
        if data.get('state') == 'not_applicable' and not (data.get('justification') or '').strip():
            self.add_error('justification', 'Not applicable needs a documented justification.')
        return data

    @classmethod
    def initial_for(cls, row):
        if row is None:
            return {'state': 'unknown'}
        return {'state': row.state, 'coverage_numerator': row.coverage_numerator,
                'coverage_denominator': row.coverage_denominator, 'evidence_summary': row.evidence_summary,
                'justification': row.justification, 'compensating': row.compensating, 'notes': row.notes,
                'verified': row.provenance == 'technician_verified'}


class NetworkScopeDetailForm(forms.ModelForm):
    class Meta:
        model = NetworkScopeDetail
        fields = ['firewall_asset', 'firewall_manufacturer', 'firewall_model', 'firmware_version', 'firmware_status',
                  'firmware_support_ends', 'support_status', 'subscription_status', 'subscription_expires',
                  'threat_feeds', 'threat_feeds_updated_at', 'ids_ips', 'default_inbound', 'default_outbound',
                  'rules_reviewed_on', 'logging', 'centralized_management', 'config_backups', 'change_monitoring',
                  'high_availability', 'internet_redundancy', 'filtering_provider', 'filtering_policy_owner',
                  'filtering_reviewed_on', 'filtering_exceptions', 'management_address', 'rule_notes', 'notes']
        widgets = {
            'firmware_support_ends': forms.DateInput(attrs={'type': 'date'}),
            'subscription_expires': forms.DateInput(attrs={'type': 'date'}),
            'rules_reviewed_on': forms.DateInput(attrs={'type': 'date'}),
            'filtering_reviewed_on': forms.DateInput(attrs={'type': 'date'}),
            'threat_feeds_updated_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'threat_feeds': forms.Textarea(attrs={'rows': 2}),
            'filtering_exceptions': forms.Textarea(attrs={'rows': 2}),
            'rule_notes': forms.Textarea(attrs={'rows': 3}),
            'notes': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, organization=None, show_sensitive=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset
        self.fields['firewall_asset'].queryset = Asset.objects.filter(organization=organization).order_by('name')
        if not show_sensitive:
            for name in NetworkScopeDetail.SENSITIVE_FIELDS:
                self.fields.pop(name, None)
        _style(self)

    INFRA = ('firewall_asset', 'firewall_manufacturer', 'firewall_model', 'firmware_version', 'firmware_status',
             'firmware_support_ends', 'support_status', 'subscription_status', 'subscription_expires',
             'threat_feeds', 'threat_feeds_updated_at', 'ids_ips', 'default_inbound', 'default_outbound',
             'rules_reviewed_on', 'logging', 'centralized_management', 'config_backups', 'change_monitoring',
             'high_availability', 'internet_redundancy')
    FILTERING = ('filtering_provider', 'filtering_policy_owner', 'filtering_reviewed_on', 'filtering_exceptions')

    def infra_fields(self):
        return [self[f] for f in self.INFRA if f in self.fields]

    def filtering_fields(self):
        return [self[f] for f in self.FILTERING if f in self.fields]

    def other_fields(self):
        return [self[f] for f in self.fields if f not in self.INFRA + self.FILTERING]


class WebCategoryPolicyForm(forms.ModelForm):
    class Meta:
        model = WebCategoryPolicy
        fields = ['category', 'custom_name', 'custom_kind', 'policy', 'business_justification', 'restricted_groups',
                  'schedule', 'exceptions', 'notes']
        labels = {'custom_kind': 'Evaluate an administrator-defined category as'}
        widgets = {'business_justification': forms.Textarea(attrs={'rows': 2}),
                   'exceptions': forms.Textarea(attrs={'rows': 2}), 'notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class RemoteAccessMethodForm(forms.ModelForm):
    class Meta:
        model = RemoteAccessMethod
        fields = ['name', 'method_type', 'product', 'status', 'authorization', 'business_purpose',
                  'authorized_users', 'authorized_groups', 'authorized_devices', 'authorized_vendors',
                  'vendor_accounts', 'systems_accessible', 'systems', 'access_privileges', 'public_accessibility',
                  'mfa', 'device_trust', 'geo_restrictions', 'geo_detail', 'source_restrictions', 'source_detail',
                  'time_restrictions', 'time_detail', 'approval_required', 'approval_detail', 'session_logging',
                  'session_recording', 'access_expiration', 'access_expires_on', 'last_access_review',
                  'responsible_owner', 'responsible_owner_name', 'exceptions', 'external_service',
                  'vpn_connection', 'rmm_connection', 'notes']
        widgets = {
            'access_expires_on': forms.DateInput(attrs={'type': 'date'}),
            'last_access_review': forms.DateInput(attrs={'type': 'date'}),
            **{f: forms.Textarea(attrs={'rows': 2}) for f in (
                'business_purpose', 'authorized_users', 'authorized_groups', 'authorized_devices',
                'authorized_vendors', 'systems_accessible', 'access_privileges', 'source_detail', 'notes')},
        }

    GROUPS = (
        ('Method', ('name', 'method_type', 'product', 'status', 'authorization', 'business_purpose')),
        ('Who and what', ('authorized_users', 'authorized_groups', 'authorized_devices', 'authorized_vendors',
                          'vendor_accounts', 'systems_accessible', 'systems', 'access_privileges')),
        ('Safeguards', ('public_accessibility', 'mfa', 'device_trust', 'geo_restrictions', 'geo_detail',
                        'source_restrictions', 'source_detail', 'time_restrictions', 'time_detail',
                        'approval_required', 'approval_detail', 'session_logging', 'session_recording')),
        ('Lifecycle and ownership', ('access_expiration', 'access_expires_on', 'last_access_review',
                                     'responsible_owner', 'responsible_owner_name', 'exceptions')),
        ('Linked records', ('external_service', 'vpn_connection', 'rmm_connection', 'notes')),
    )

    def __init__(self, *args, organization=None, show_sensitive=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Contact
        from customer360.models import CustomerVendorAccount, VPNConnection
        from integrations.models import RMMConnection

        from .models import ExternalService, RiskException
        org = organization
        self.fields['vendor_accounts'].queryset = CustomerVendorAccount.objects.filter(organization=org)
        self.fields['systems'].queryset = Asset.objects.filter(organization=org).order_by('name')
        self.fields['responsible_owner'].queryset = Contact.objects.filter(organization=org)
        self.fields['exceptions'].queryset = RiskException.objects.filter(organization=org)
        self.fields['external_service'].queryset = ExternalService.objects.filter(organization=org,
                                                                                   is_archived=False)
        self.fields['vpn_connection'].queryset = VPNConnection.objects.filter(organization=org)
        self.fields['rmm_connection'].queryset = RMMConnection.objects.filter(
            Q(organization=org) | Q(organization__isnull=True, devices__organization=org)).distinct()
        if not show_sensitive:
            for name in RemoteAccessMethod.SENSITIVE_FIELDS:
                self.fields.pop(name, None)
        _style(self)

    def grouped(self):
        return [(title, [self[f] for f in names if f in self.fields]) for title, names in self.GROUPS]


class ApprovedRemoteToolForm(forms.ModelForm):
    class Meta:
        model = ApprovedRemoteTool
        fields = ['name', 'pattern', 'status', 'method_type', 'business_purpose', 'approved_by', 'approved_on',
                  'review_on', 'notes', 'is_active']
        labels = {'pattern': 'Software name contains', 'is_active': 'Active'}
        widgets = {'approved_on': forms.DateInput(attrs={'type': 'date'}),
                   'review_on': forms.DateInput(attrs={'type': 'date'}),
                   'notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class DetectionReviewForm(forms.Form):
    status = forms.ChoiceField(choices=[c for c in DETECTION_STATUSES if c[0] != 'resolved'])
    method = forms.ModelChoiceField(queryset=RemoteAccessMethod.objects.none(), required=False,
                                    label='Documented method')
    review_note = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}), label='Note')

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['method'].queryset = RemoteAccessMethod.objects.filter(organization=organization)
        _style(self)

    def clean(self):
        data = super().clean()
        if data.get('status') == 'dismissed' and not (data.get('review_note') or '').strip():
            self.add_error('review_note', 'Say why it is dismissed.')
        if data.get('status') == 'documented' and not data.get('method'):
            self.add_error('method', 'Pick the documented method.')
        return data
