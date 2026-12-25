from django import forms
from django.utils import timezone

from vault.secret_fields import SECRET_PLACEHOLDER

from core.credential_destination import DestinationBoundSecretsMixin
from integrations.forms import ProviderScreenMixin

from .models import (BackupAlertPolicy, BackupConnection, ProtectedSystem, RestoreRequest, RestoreTest)
from .providers import is_push_provider


class BackupConnectionForm(ProviderScreenMixin, DestinationBoundSecretsMixin, forms.ModelForm):
    provider_field = 'provider'
    # 51.149: a changed server address needs the stored secret entered again.
    DESTINATION_FIELDS = ('base_url',)

    def destination_secret_fields(self, cleaned_data):
        from .providers import CREDENTIAL_FIELDS
        needed = CREDENTIAL_FIELDS.get(cleaned_data.get('provider'), ('api_token',))
        return {f: f for f in needed if f in self.fields and f != 'username'}

    api_token = forms.CharField(
        required=False, widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}),
        label='API token',
        help_text='Proxmox Backup Server: user@realm!tokenname:secret. Stored encrypted; never shown again.')
    username = forms.CharField(
        required=False, max_length=200, label='User name', widget=forms.TextInput(attrs={'autocomplete': 'off'}),
        help_text='Comet / Veeam: a dedicated read-only account (Comet: administrator restricted to read-only; '
                  'Veeam: Backup Viewer role).')
    password = forms.CharField(
        required=False, label='Password', widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}),
        help_text='Stored encrypted; never shown again. Leave empty to keep the stored one.')

    class Meta:
        model = BackupConnection
        fields = ['name', 'provider', 'organization', 'customer', 'base_url', 'console_url', 'verify_tls',
                  'allow_private_address', 'active']

    def __init__(self, *args, orgs=None, msp_wide=False, can_allow_private=False, **kwargs):
        spec, args, kwargs = self._pop_provider_spec(args, kwargs)
        super().__init__(*args, **kwargs)
        self.msp_wide = msp_wide
        # SR-02: only MSP staff who manage every customer may point a
        # connection at a private address; for others the field is shown
        # read-only and a posted value is ignored (disabled field).
        if not can_allow_private:
            self.fields['allow_private_address'].disabled = True
        if orgs is not None:
            self.fields['organization'].queryset = orgs
            self.fields['customer'].queryset = orgs
        # Empty owner = MSP-wide connection (one server, many customers):
        # only users who reach every customer may create one.
        self.fields['organization'].required = not msp_wide
        self.fields['organization'].empty_label = 'MSP-wide (all customers)' if msp_wide else None
        self.fields['customer'].required = False
        if self.instance.pk and self.instance.credentials:
            self.fields['api_token'].widget.attrs['placeholder'] = SECRET_PLACEHOLDER
            self.fields['password'].widget.attrs['placeholder'] = SECRET_PLACEHOLDER
            if not self.is_bound:
                self.fields['username'].initial = (self.instance.get_credentials() or {}).get('username', '')
        # One source's own screen: only its inputs (owner request 2026-12-09).
        # A model field left off keeps its stored value.
        self._apply_provider_spec(spec)
        if spec is not None:
            from .provider_screens import COMMON
            self.restrict_to_provider(COMMON)

    def clean(self):
        data = super().clean()
        if not data.get('organization') and not self.msp_wide:
            self.add_error('organization', 'Choose a customer.')
        provider = data.get('provider')
        if provider and not is_push_provider(provider):
            url = data.get('base_url') or ''
            if not url.lower().startswith('https://'):
                self.add_error('base_url', 'An https:// URL is required for this provider.')
            elif url:
                from core.safe_http import OutboundPolicy, UnsafeURLError, configured_service_policy, validate_url
                base = configured_service_policy()
                policy = (OutboundPolicy(allow_lan=True, allow_local=base.allow_local, allowed_ports=None)
                          if data.get('allow_private_address') else base)
                try:
                    validate_url(url, policy)
                except UnsafeURLError as exc:
                    hint = (' Tick "Server is on a private network" for a LAN address.'
                            if not data.get('allow_private_address') and 'allow_private_address' in self.fields
                            and not self.fields['allow_private_address'].disabled
                            else '')
                    self.add_error('base_url', f'This address is not allowed ({exc}).{hint}')
            self._refuse_stored_secrets_at_new_destination(data)
            from .providers import CREDENTIAL_FIELDS
            needed = CREDENTIAL_FIELDS.get(provider, ('api_token',))
            stored = (self.instance.get_credentials() or {}) if self.instance.pk else {}
            same_provider = self.instance.pk and self.instance.provider == provider
            for field in needed:
                if not (data.get(field) or '').strip() and not (same_provider and stored.get(field)):
                    self.add_error(field, f'{self.fields[field].label} is required for this provider.')
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        from .providers import CREDENTIAL_FIELDS
        needed = CREDENTIAL_FIELDS.get(obj.provider, ())
        if needed:
            current = (obj.get_credentials() or {}) if obj.pk else {}
            new = {f: (self.cleaned_data.get(f) or '').strip() for f in needed}
            if any(new.values()):
                obj.set_credentials({f: new[f] or current.get(f, '') for f in needed})
        created = obj.pk is None
        if obj.is_push and (created or not obj.ingest_secret):
            obj.issue_ingest_secret()
        if commit:
            obj.save()
        return obj


class RestoreTestForm(forms.ModelForm):
    evidence = forms.FileField(
        required=False, label='Evidence file',
        help_text='Optional: a screenshot, log or report of the restore (PDF, image, text, office file; 25 MB max). '
                  'Notes or a file are required.')

    class Meta:
        model = RestoreTest
        fields = ['organization', 'system', 'system_name', 'tested_on', 'result', 'verified_by_name', 'notes']
        widgets = {'tested_on': forms.DateInput(attrs={'type': 'date'}), 'notes': forms.Textarea(attrs={'rows': 4})}
        labels = {'notes': 'Evidence notes (what was restored, where, and how it was checked)'}

    def __init__(self, *args, orgs=None, systems=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['organization'].queryset = orgs
        self.fields['system'].queryset = systems
        self.fields['system'].required = False
        self.fields['tested_on'].initial = timezone.localdate()

    def clean(self):
        data = super().clean()
        system, org = data.get('system'), data.get('organization')
        if system and org and system.customer_id != org.pk:
            self.add_error('system', 'That system belongs to a different customer.')
        if not system and not (data.get('system_name') or '').strip():
            self.add_error('system', 'Choose a monitored system or type its name.')
        if data.get('tested_on') and data['tested_on'] > timezone.localdate():
            self.add_error('tested_on', 'A restore test cannot be dated in the future.')
        self._clean_evidence(data)
        return data

    def _clean_evidence(self, data):
        upload = data.get('evidence')
        if not (data.get('notes') or '').strip() and not upload:
            self.add_error('notes', 'Record the evidence: notes, a file, or both.')
        if upload:
            from files.upload_rules import check_file
            content = upload.read()
            upload.seek(0)
            why = check_file(upload.name or 'evidence', content, getattr(upload, 'content_type', '') or '')
            if why:
                self.add_error('evidence', f'The file was refused: {why}.')


class RestoreRequestForm(forms.Form):
    system = forms.ModelChoiceField(queryset=None, label='System to restore')
    recovery_point = forms.ModelChoiceField(
        queryset=None, required=False, label='Recovery point',
        empty_label='Newest good point at the time of the restore')
    scope = forms.ChoiceField(choices=RestoreRequest.SCOPE_CHOICES)
    target = forms.ChoiceField(choices=RestoreRequest.TARGET_CHOICES, initial='alternate')
    details = forms.CharField(widget=forms.Textarea(attrs={'rows': 4}), max_length=8000,
                              label='What to restore, and where',
                              help_text='e.g. the folder path, mailbox or database, and the date you need it from.')

    def __init__(self, *args, systems=None, points=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['system'].queryset = systems
        self.fields['recovery_point'].queryset = points
        self.fields['recovery_point'].label_from_instance = (
            lambda p: f'{p.point_at:%Y-%m-%d %H:%M} UTC  {p.label or ""}'.strip())

    def clean(self):
        data = super().clean()
        system, point = data.get('system'), data.get('recovery_point')
        if system and point:
            owner = point.system_id or (point.job.system_id if point.job_id else None)
            if owner != system.pk:
                self.add_error('recovery_point', 'That recovery point belongs to a different system.')
        return data


class AssetCoverageForm(forms.Form):
    decision = forms.ChoiceField(choices=[('', 'No decision (unknown)')] + [
        ('not_protected', 'Confirmed: no backup covers it'), ('not_required', 'Backup not required')], required=False)
    note = forms.CharField(max_length=500, required=False)


class GroupMappingForm(forms.Form):
    group_name = forms.CharField(max_length=255)
    customer = forms.ModelChoiceField(queryset=None)

    def __init__(self, *args, orgs=None, groups=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['customer'].queryset = orgs
        self.groups = set(groups)

    def clean_group_name(self):
        v = self.cleaned_data['group_name'].strip()
        if self.groups and v not in self.groups:
            raise forms.ValidationError('That account is not reported by this connection.')
        return v


class BackupAlertPolicyForm(forms.ModelForm):
    class Meta:
        model = BackupAlertPolicy
        exclude = ['organization']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Added in 74.10; an older form post without it keeps the default.
        self.fields['replication_lag_hours'].required = False

    def clean_replication_lag_hours(self):
        value = self.cleaned_data.get('replication_lag_hours')
        return value if value else BackupAlertPolicy.DEFAULTS['replication_lag_hours']


class ProtectedSystemForm(forms.ModelForm):
    class Meta:
        model = ProtectedSystem
        fields = ['name', 'customer', 'asset']

    def __init__(self, *args, orgs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['customer'].queryset = orgs
        self.fields['customer'].required = True
        from assets.models import Asset
        self.fields['asset'].required = False
        self.fields['asset'].queryset = Asset.objects.filter(organization__in=orgs).order_by('name')

    def clean(self):
        data = super().clean()
        asset, customer = data.get('asset'), data.get('customer')
        if asset and customer and asset.organization_id != customer.pk:
            self.add_error('asset', "That asset belongs to a different customer.")
        return data


class ManualSystemForm(ProtectedSystemForm):
    class Meta(ProtectedSystemForm.Meta):
        fields = ['connection', 'name', 'customer', 'asset']

    def __init__(self, *args, connections=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['connection'].queryset = connections
