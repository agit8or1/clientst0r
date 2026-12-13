from django import forms

from vault.secret_fields import SECRET_PLACEHOLDER

from integrations.credential_destination import DestinationBoundSecretsMixin
from integrations.forms import ProviderScreenMixin

from .models import MdmConnection, MdmCustomerMapping, MdmPolicy
from .providers import PROVIDER_FIELDS, UNAVAILABLE

def style(form):
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, forms.Select):
            w.attrs.setdefault('class', 'form-select form-select-sm')
        else:
            w.attrs.setdefault('class', 'form-control form-control-sm')


SECRET_LABELS = {
    'client_id': 'Client / application ID',
    'client_secret': 'Client secret',
    'api_token': 'API token',
    'key_id': 'Key ID',
    'private_key': 'Private key (PEM)',
    'service_account_json': 'Service account key (JSON)',
}
# Not secrets in themselves, but replaced together with the secret.
TEXTAREA = {'private_key', 'service_account_json'}


class MdmConnectionForm(ProviderScreenMixin, DestinationBoundSecretsMixin, forms.ModelForm):
    provider_field = 'provider'
    # 51.149: the fields that decide where the credentials are sent (Jamf
    # URL, Intune tenant, Kandji subdomain and region, Android enterprise).
    DESTINATION_FIELDS = ('base_url', 'region', 'account_ref')

    def destination_secret_fields(self, cleaned_data):
        spec = PROVIDER_FIELDS.get(cleaned_data.get('provider')) or {}
        return {k: k for k in spec.get('secrets', ()) if k in self.fields and k not in ('client_id', 'key_id')}

    client_id = forms.CharField(required=False, label=SECRET_LABELS['client_id'])
    client_secret = forms.CharField(required=False, label=SECRET_LABELS['client_secret'],
                                    widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}))
    api_token = forms.CharField(required=False, label=SECRET_LABELS['api_token'],
                                widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}))
    key_id = forms.CharField(required=False, label=SECRET_LABELS['key_id'])
    private_key = forms.CharField(required=False, label=SECRET_LABELS['private_key'],
                                  widget=forms.Textarea(attrs={'rows': 4, 'autocomplete': 'off'}))
    service_account_json = forms.CharField(required=False, label=SECRET_LABELS['service_account_json'],
                                           widget=forms.Textarea(attrs={'rows': 4, 'autocomplete': 'off'}))

    class Meta:
        model = MdmConnection
        fields = ['name', 'provider', 'organization', 'account_ref', 'region', 'base_url', 'allow_private_address',
                  'credentials_expire_on', 'sync_interval_minutes', 'active']
        widgets = {'credentials_expire_on': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *args, orgs=None, msp_wide=False, can_allow_private=False, **kwargs):
        spec, args, kwargs = self._pop_provider_spec(args, kwargs)
        super().__init__(*args, **kwargs)
        self.msp_wide = msp_wide
        self.fields['provider'].choices = [c for c in self.fields['provider'].choices if c[0] not in UNAVAILABLE]
        if not can_allow_private:
            self.fields['allow_private_address'].disabled = True
        if orgs is not None:
            self.fields['organization'].queryset = orgs
        self.fields['organization'].required = not msp_wide
        self.fields['organization'].empty_label = 'MSP-wide (map devices to customers)' if msp_wide else None
        self.fields['sync_interval_minutes'].min_value = 60
        self.has_secret = bool(self.instance.pk and self.instance.credentials)
        if self.has_secret:
            for f in ('client_secret', 'api_token'):
                self.fields[f].widget.attrs['placeholder'] = SECRET_PLACEHOLDER
            for f in TEXTAREA:
                self.fields[f].widget.attrs['placeholder'] = 'Stored encrypted. Paste a new one to rotate it.'
            self.fields['client_id'].initial = self.instance.get_credentials().get('client_id', '')
            self.fields['key_id'].initial = self.instance.get_credentials().get('key_id', '')
        style(self)
        # One provider's own screen: only that provider's inputs (owner request
        # 2026-12-09). A model field left off keeps its stored value.
        self._apply_provider_spec(spec)
        if spec is not None:
            from .provider_screens import COMMON
            self.restrict_to_provider(COMMON)

    def clean_sync_interval_minutes(self):
        v = self.cleaned_data.get('sync_interval_minutes') or 240
        return max(60, min(v, 24 * 60))

    def clean(self):
        data = super().clean()
        provider = data.get('provider')
        if not data.get('organization') and not self.msp_wide:
            self.add_error('organization', 'Choose a customer.')
        if provider not in PROVIDER_FIELDS:
            return data
        spec = PROVIDER_FIELDS[provider]
        if 'account_ref' in spec and not (data.get('account_ref') or '').strip():
            self.add_error('account_ref', f"{spec['account_ref']} is required for this provider.")
        if provider == 'jamf':
            url = data.get('base_url') or ''
            if not url.lower().startswith('https://'):
                self.add_error('base_url', 'An https:// Jamf Pro URL is required.')
            else:
                from core.safe_http import OutboundPolicy, UnsafeURLError, configured_service_policy, validate_url
                base = configured_service_policy()
                policy = (OutboundPolicy(allow_lan=True, allow_local=base.allow_local, allowed_ports=None)
                          if data.get('allow_private_address') else base)
                try:
                    validate_url(url, policy)
                except UnsafeURLError as exc:
                    self.add_error('base_url', f'This address is not allowed ({exc}).')
        elif data.get('allow_private_address'):
            data['allow_private_address'] = False   # cloud providers only
        if provider != 'android' and data.get('organization') is None and self.msp_wide:
            self.add_error('organization', 'This provider has one account (tenant) per customer: choose the '
                                           'customer. MSP-wide connections are for Android Enterprise projects.')
        self._refuse_stored_secrets_at_new_destination(data)
        current = self.instance.get_credentials() if self.instance.pk else {}
        if self.instance.pk and self.instance.provider != provider:
            current = {}
        entered = {k: (data.get(k) or '').strip() for k in spec['secrets']}
        if any(v and v != current.get(k, '') for k, v in entered.items()):
            merged = {k: entered[k] or (current.get(k, '') if k in ('client_id', 'key_id') else '') for k in spec['secrets']}
            missing = [SECRET_LABELS[k] for k, v in merged.items() if not v]
            if missing:
                self.add_error(None, 'To set or rotate the credentials enter all of: ' + ', '.join(missing) + '.')
            elif provider == 'android':
                from .providers.android import service_account
                from .providers.base import ProviderError
                try:
                    service_account(merged['service_account_json'])
                except ProviderError as exc:
                    self.add_error('service_account_json', exc.public_message)
            self.new_credentials = merged
        else:
            self.new_credentials = None
            if not current:
                self.add_error(None, 'Enter the credentials for this provider.')
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.new_credentials:
            obj.set_credentials(self.new_credentials)
        if commit:
            obj.save()
        return obj


class MdmPolicyForm(forms.ModelForm):
    class Meta:
        model = MdmPolicy
        exclude = ['organization']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class MappingForm(forms.ModelForm):
    class Meta:
        model = MdmCustomerMapping
        fields = ['organization']

    def __init__(self, *args, orgs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['organization'].queryset = orgs
        self.fields['organization'].required = False
        self.fields['organization'].empty_label = 'Not mapped'


class LifecycleForm(forms.Form):
    kind = forms.ChoiceField(choices=[('leaver', 'Leaver (offboarding)'), ('joiner', 'Joiner (onboarding)')])
    email = forms.EmailField(label="Person's email address (as the MDM reports the assigned user)")
    name = forms.CharField(required=False, max_length=255)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)
