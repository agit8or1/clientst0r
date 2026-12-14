"""Forms for the Security (116.17) and Backup & DR (116.18) records.

Every choice list is limited to the customer being edited (its contacts,
assets, locations, documents, vendor accounts and backup connections), so a
crafted POST cannot link another customer's records: a value outside the list
fails validation.
"""
from django import forms
from django.db.models import Q
from django.utils import timezone

from .models import (BackupPlan, DisasterRecoveryPlan, RecoveryObjective, SecurityAssessment,
                     SecurityBaselineSuggestion, SecurityControl, SecurityException)

_T = {'class': 'form-control'}
_S = {'class': 'form-select'}


def _text(rows=3):
    return forms.Textarea(attrs={**_T, 'rows': rows})


def _date():
    return forms.DateInput(attrs={**_T, 'type': 'date'}, format='%Y-%m-%d')


def _documents(org):
    from docs.models import Document
    return Document.objects.filter(organization=org, is_archived=False, is_template=False).order_by('title')


def _contacts(org):
    from assets.models import Contact
    return Contact.objects.filter(organization=org).order_by('last_name', 'first_name')


def _assets(org):
    from assets.models import Asset
    return Asset.objects.filter(organization=org).order_by('name')


def _contact_label(c):
    return f'{c.first_name} {c.last_name}'.strip() or str(c)


class _OrgForm(forms.ModelForm):
    doc_fields = ()
    contact_fields = ()
    asset_fields = ()

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        for name in self.doc_fields:
            self.fields[name].queryset = _documents(organization)
            self.fields[name].required = False
        for name in self.contact_fields:
            self.fields[name].queryset = _contacts(organization)
            self.fields[name].label_from_instance = _contact_label
        for name in self.asset_fields:
            self.fields[name].queryset = _assets(organization)


# -- 116.17 ---------------------------------------------------------------------------

class SecurityControlForm(_OrgForm):
    """Required policy and documented / configured state. Verified compliance
    has its own form (ComplianceVerificationForm)."""
    class Meta:
        model = SecurityControl
        fields = ['requirement', 'required_level', 'requirement_source', 'policy_text',
                  'configured_state', 'configured_source', 'configured_detail', 'notes']
        labels = {
            'requirement': 'Required?',
            'required_level': 'Required level',
            'requirement_source': 'Requirement comes from',
            'policy_text': 'Policy',
            'configured_state': 'Documented / configured state',
            'configured_source': 'Source of the configured state',
            'configured_detail': 'What is configured',
        }
        widgets = {
            'requirement': forms.Select(attrs=_S), 'required_level': forms.TextInput(attrs=_T),
            'requirement_source': forms.Select(attrs=_S), 'policy_text': _text(3),
            'configured_state': forms.Select(attrs=_S), 'configured_source': forms.Select(attrs=_S),
            'configured_detail': _text(3), 'notes': _text(2),
        }

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get('configured_state') in (SecurityControl.CFG_CONFIGURED, SecurityControl.CFG_PARTIAL)
                and not cleaned.get('configured_source')):
            self.add_error('configured_source', 'Say where the configured state comes from.')
        return cleaned


class ComplianceVerificationForm(_OrgForm):
    doc_fields = ('evidence_document',)

    class Meta:
        model = SecurityControl
        fields = ['verification_result', 'verification_evidence', 'evidence_document', 'verification_valid_days']
        labels = {
            'verification_result': 'Result',
            'verification_evidence': 'Evidence',
            'evidence_document': 'Evidence document',
            'verification_valid_days': 'Valid for (days)',
        }
        widgets = {
            'verification_result': forms.Select(attrs=_S), 'verification_evidence': _text(4),
            'evidence_document': forms.Select(attrs=_S),
            'verification_valid_days': forms.NumberInput(attrs={**_T, 'min': 1, 'max': 1825}),
        }

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get('verification_result') not in (None, '', SecurityControl.VER_UNVERIFIED)
                and not (cleaned.get('verification_evidence') or '').strip() and not cleaned.get('evidence_document')):
            self.add_error('verification_evidence', 'A verification needs evidence: describe it or link a document.')
        return cleaned


class SecurityExceptionForm(_OrgForm):
    contact_fields = ('approver_contact',)

    class Meta:
        model = SecurityException
        fields = ['area', 'title', 'reason', 'scope', 'compensating_controls', 'approver_contact', 'approver_name',
                  'approved_on', 'expires_on']
        labels = {'area': 'Control area', 'approver_contact': 'Approved by (customer contact)',
                  'approver_name': 'Approved by (other)', 'approved_on': 'Approved on', 'expires_on': 'Expires on'}
        widgets = {
            'area': forms.Select(attrs=_S), 'title': forms.TextInput(attrs=_T), 'reason': _text(3),
            'scope': _text(2), 'compensating_controls': _text(2), 'approver_contact': forms.Select(attrs=_S),
            'approver_name': forms.TextInput(attrs=_T), 'approved_on': _date(), 'expires_on': _date(),
        }

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('approver_contact') and not (cleaned.get('approver_name') or '').strip():
            self.add_error('approver_name', 'Name who approved the exception.')
        approved, expires = cleaned.get('approved_on'), cleaned.get('expires_on')
        if approved and expires and expires <= approved:
            self.add_error('expires_on', 'The exception must expire after it was approved.')
        if expires and expires < timezone.localdate():
            self.add_error('expires_on', 'This expiry date has passed; an expired exception cannot be recorded.')
        if approved and approved > timezone.localdate():
            self.add_error('approved_on', 'The approval date cannot be in the future.')
        return cleaned


class SecurityAssessmentForm(_OrgForm):
    doc_fields = ('document',)

    class Meta:
        model = SecurityAssessment
        fields = ['assessed_on', 'kind', 'assessor', 'summary', 'result', 'document', 'next_due']
        labels = {'assessed_on': 'Assessment date', 'kind': 'Kind', 'document': 'Report document',
                  'next_due': 'Next assessment due'}
        widgets = {
            'assessed_on': _date(), 'kind': forms.Select(attrs=_S), 'assessor': forms.TextInput(attrs=_T),
            'summary': _text(4), 'result': forms.TextInput(attrs=_T), 'document': forms.Select(attrs=_S),
            'next_due': _date(),
        }

    def clean_assessed_on(self):
        value = self.cleaned_data.get('assessed_on')
        if value and value > timezone.localdate():
            raise forms.ValidationError('The assessment date cannot be in the future.')
        return value


# -- 116.18 ---------------------------------------------------------------------------

def _tri(attrs=None):
    return forms.NullBooleanSelect(attrs={**_S, **(attrs or {})})


class BackupPlanForm(_OrgForm):
    asset_fields = ('protected_assets',)

    class Meta:
        model = BackupPlan
        fields = ['name', 'vendor_account', 'backup_connection', 'provider_name', 'protected_assets', 'schedule',
                  'expected_frequency_hours', 'retention', 'offsite', 'offsite_location', 'immutable',
                  'encrypted', 'replication', 'replication_target', 'notes', 'is_active']
        labels = {
            'vendor_account': 'Provider (vendor account)', 'backup_connection': 'Backup monitoring source',
            'provider_name': 'Provider / product', 'protected_assets': 'Protected systems',
            'expected_frequency_hours': 'Expected frequency (hours)', 'offsite': 'Offsite copy',
            'immutable': 'Immutable', 'encrypted': 'Encrypted', 'replication': 'Replicated',
            'is_active': 'Plan is in use',
        }
        widgets = {
            'name': forms.TextInput(attrs=_T), 'vendor_account': forms.Select(attrs=_S),
            'backup_connection': forms.Select(attrs=_S), 'provider_name': forms.TextInput(attrs=_T),
            'protected_assets': forms.SelectMultiple(attrs={**_S, 'size': 8}),
            'schedule': forms.TextInput(attrs=_T),
            'expected_frequency_hours': forms.NumberInput(attrs={**_T, 'min': 1, 'max': 24 * 366}),
            'retention': forms.TextInput(attrs=_T), 'offsite': _tri(), 'offsite_location': forms.TextInput(attrs=_T),
            'immutable': _tri(), 'encrypted': _tri(), 'replication': _tri(),
            'replication_target': forms.TextInput(attrs=_T), 'notes': _text(3),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, organization=organization, **kwargs)
        from backup_monitoring.models import BackupConnection
        from .models import CustomerVendorAccount
        self.fields['vendor_account'].queryset = (CustomerVendorAccount.objects
                                                  .filter(organization=organization, archived=False)
                                                  .select_related('vendor').order_by('vendor__name'))
        # The customer's own connections, ones pinned to it, and MSP-wide ones
        # (which belong to no customer). Never another customer's connection.
        self.fields['backup_connection'].queryset = BackupConnection.objects.filter(
            Q(organization=organization) | Q(customer=organization)
            | Q(organization__isnull=True, customer__isnull=True)).order_by('name')
        for name in ('offsite', 'immutable', 'encrypted', 'replication'):
            self.fields[name].help_text = (self.fields[name].help_text or '') + ' (Unknown until somebody records it.)'

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get('vendor_account') or cleaned.get('backup_connection')
                or (cleaned.get('provider_name') or '').strip()):
            self.add_error('provider_name', 'Name the provider: pick a vendor account, a monitoring source, or type it.')
        return cleaned


class DisasterRecoveryPlanForm(_OrgForm):
    doc_fields = ('procedure_document', 'bcp_document')
    contact_fields = ('emergency_contacts',)

    class Meta:
        model = DisasterRecoveryPlan
        fields = ['name', 'dr_location', 'dr_site', 'activation_criteria', 'procedure_document', 'bcp_document',
                  'emergency_contacts', 'notes', 'is_active']
        labels = {'dr_location': 'DR location', 'dr_site': 'DR site (documented location)',
                  'procedure_document': 'DR procedure document', 'bcp_document': 'Business continuity plan',
                  'is_active': 'Plan is in use'}
        widgets = {
            'name': forms.TextInput(attrs=_T), 'dr_location': forms.TextInput(attrs=_T),
            'dr_site': forms.Select(attrs=_S), 'activation_criteria': _text(3),
            'procedure_document': forms.Select(attrs=_S), 'bcp_document': forms.Select(attrs=_S),
            'emergency_contacts': forms.SelectMultiple(attrs={**_S, 'size': 6}), 'notes': _text(3),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, organization=organization, **kwargs)
        from locations.models import Location
        self.fields['dr_site'].queryset = (Location.objects.filter(Q(organization=organization)
                                                                   | Q(associated_organizations=organization))
                                           .distinct().order_by('name'))


class RecoveryObjectiveForm(_OrgForm):
    doc_fields = ('procedure_document',)
    asset_fields = ('asset',)

    class Meta:
        model = RecoveryObjective
        fields = ['asset', 'recovery_order', 'rto_minutes', 'rpo_minutes', 'procedure_document', 'notes']
        labels = {'asset': 'System', 'rto_minutes': 'RTO (minutes)', 'rpo_minutes': 'RPO (minutes)',
                  'procedure_document': 'Recovery procedure'}
        widgets = {
            'asset': forms.Select(attrs=_S), 'recovery_order': forms.NumberInput(attrs={**_T, 'min': 0}),
            'rto_minutes': forms.NumberInput(attrs={**_T, 'min': 0}),
            'rpo_minutes': forms.NumberInput(attrs={**_T, 'min': 0}),
            'procedure_document': forms.Select(attrs=_S), 'notes': _text(2),
        }

    def __init__(self, *args, plan, **kwargs):
        super().__init__(*args, organization=plan.organization, **kwargs)
        self.plan = plan

    def clean_asset(self):
        asset = self.cleaned_data.get('asset')
        if asset and RecoveryObjective.objects.filter(plan=self.plan, asset=asset).exclude(
                pk=self.instance.pk or 0).exists():
            raise forms.ValidationError('This system is already in the plan.')
        return asset


class RestoreTestForm(forms.Form):
    """Writes a backup_monitoring.RestoreTest plus its Customer 360 details."""
    RESULT_CHOICES = [('passed', 'Passed'), ('partial', 'Partial'), ('failed', 'Failed')]

    asset = forms.ModelChoiceField(queryset=None, label='System', widget=forms.Select(attrs=_S))
    backup_plan = forms.ModelChoiceField(queryset=None, required=False, label='Backup plan tested',
                                         widget=forms.Select(attrs=_S))
    tested_on = forms.DateField(label='Test date', widget=_date())
    result = forms.ChoiceField(choices=RESULT_CHOICES, widget=forms.Select(attrs=_S))
    duration_minutes = forms.IntegerField(label='Duration (minutes)', required=False, min_value=0,
                                          widget=forms.NumberInput(attrs={**_T, 'min': 0}))
    tester_name = forms.CharField(label='Tested by', max_length=150, required=False,
                                  help_text='Leave empty to record yourself.',
                                  widget=forms.TextInput(attrs=_T))
    notes = forms.CharField(required=False, widget=_text(3))
    evidence_document = forms.ModelChoiceField(queryset=None, required=False, label='Evidence document',
                                               widget=forms.Select(attrs=_S))

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields['asset'].queryset = _assets(organization)
        self.fields['backup_plan'].queryset = BackupPlan.objects.filter(organization=organization).order_by('name')
        self.fields['evidence_document'].queryset = _documents(organization)

    def clean_tested_on(self):
        value = self.cleaned_data.get('tested_on')
        if value and value > timezone.localdate():
            raise forms.ValidationError('The test date cannot be in the future.')
        return value


# -- 116.42 ---------------------------------------------------------------------------

class SecurityBaselineForm(forms.ModelForm):
    """One area of the MSP-wide suggested security checklist (install-wide)."""
    class Meta:
        model = SecurityBaselineSuggestion
        fields = ['suggested', 'level', 'guidance']
        labels = {'suggested': 'Suggest this control for every customer', 'level': 'Suggested level',
                  'guidance': 'Guidance'}
        widgets = {'suggested': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
                   'level': forms.Select(attrs=_S), 'guidance': forms.TextInput(attrs=_T)}

    def clean_guidance(self):
        return (self.cleaned_data.get('guidance') or '').strip()
