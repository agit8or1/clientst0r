"""Settings forms (Administration → Integrations → Phone system)."""
import re

import phonenumbers
from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from .adapters import ADAPTERS
from .adapters.twilio import ACCOUNT_SID_RE
from .models import PROVIDER_TWILIO, PROVIDERS, TelephonyConnection, TelephonyExtension
from .numbers import to_e164

ADDRESS_RE = re.compile(r'^[A-Za-z0-9:+@._\-]{1,120}$')


def _style(form):
    for field in form.fields.values():
        css = 'form-check-input' if isinstance(field.widget, forms.CheckboxInput) else 'form-control'
        if isinstance(field.widget, forms.Select):
            css = 'form-select'
        field.widget.attrs.setdefault('class', css)


class SettingsForm(forms.Form):
    enabled = forms.BooleanField(required=False, label='Phone system integration on')
    recording_links_enabled = forms.BooleanField(required=False, label='Keep links to provider-held recordings')
    recording_notice_acknowledged = forms.BooleanField(
        required=False, label='I confirm callers are told about recording where the law requires it, and that '
                              'the provider, not Clientst0r, stores recordings.')
    click_to_call_per_minute = forms.IntegerField(min_value=1, max_value=30, label='Click-to-call requests per '
                                                                                  'technician per minute')

    def __init__(self, *args, already_acknowledged=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.already_acknowledged = already_acknowledged

    def clean(self):
        data = super().clean()
        if data.get('recording_links_enabled') and not (data.get('recording_notice_acknowledged')
                                                         or self.already_acknowledged):
            self.add_error('recording_notice_acknowledged', 'Confirm the recording notice to turn recording links on.')
        return data


class ConnectionForm(forms.ModelForm):
    """Credentials are write-only: blank keeps the stored value."""

    class Meta:
        model = TelephonyConnection
        fields = ['name', 'provider', 'default_region', 'caller_id_e164', 'is_active', 'click_to_call_enabled']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['provider'].choices = PROVIDERS
        if self.instance.pk:
            self.fields['provider'].disabled = True
        provider = self.instance.provider or self.data.get('provider') or PROVIDER_TWILIO
        adapter = ADAPTERS.get(provider) or ADAPTERS[PROVIDER_TWILIO]
        self.credential_names = []
        for name, label, secret in adapter.credential_fields():
            widget = forms.PasswordInput(render_value=False) if secret else forms.TextInput()
            self.fields[f'cred_{name}'] = forms.CharField(required=False, label=label, widget=widget, max_length=200)
            self.credential_names.append(name)
        _style(self)

    def clean_default_region(self):
        region = (self.cleaned_data.get('default_region') or '').upper()
        if region not in phonenumbers.SUPPORTED_REGIONS:
            raise forms.ValidationError('Use a two-letter country code, e.g. US.')
        return region

    def clean_caller_id_e164(self):
        raw = self.cleaned_data.get('caller_id_e164') or ''
        if not raw:
            return ''
        e164 = to_e164(raw, self.data.get('default_region') or 'US')
        if not e164:
            raise forms.ValidationError('Not a valid phone number.')
        return e164

    def credentials(self):
        """Stored credentials updated with the non-blank posted values."""
        creds = self.instance.get_credentials() if self.instance.pk else {}
        for name in self.credential_names:
            value = (self.cleaned_data.get(f'cred_{name}') or '').strip()
            if value:
                creds[name] = value
        return creds

    def clean(self):
        data = super().clean()
        provider = self.instance.provider or data.get('provider')
        if provider == PROVIDER_TWILIO and not self.errors:
            self._clean_twilio(data)
        return data

    def _clean_twilio(self, data):
        creds = self.credentials()
        if not ACCOUNT_SID_RE.match(creds.get('account_sid', '')):
            self.add_error('cred_account_sid', 'An account SID starts with AC followed by 32 hex characters.')
        if not creds.get('auth_token'):
            self.add_error('cred_auth_token', 'The auth token is needed to verify webhook signatures.')
        if data.get('click_to_call_enabled') and not data.get('caller_id_e164'):
            self.add_error('caller_id_e164', 'Click-to-call needs a caller ID number on the account.')


def staff_users():
    from accounts.models import UserType
    return (get_user_model().objects.filter(is_active=True)
            .filter(Q(is_superuser=True) | Q(profile__user_type=UserType.STAFF)).order_by('username'))


class ExtensionForm(forms.ModelForm):
    class Meta:
        model = TelephonyExtension
        fields = ['user', 'address', 'label']

    def __init__(self, *args, connection=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = connection
        self.fields['user'].queryset = staff_users()

    def clean_address(self):
        raw = (self.cleaned_data.get('address') or '').strip()
        if not raw.lower().startswith(('sip:', 'client:')):
            e164 = to_e164(raw, self.connection.default_region)
            if e164:
                return e164
        if not ADDRESS_RE.match(raw):
            raise forms.ValidationError('A phone number, an extension, or letters, digits and : + @ . _ - only.')
        return raw

    def clean(self):
        data = super().clean()
        qs = TelephonyExtension.objects.filter(connection=self.connection).exclude(pk=self.instance.pk)
        if data.get('user') and qs.filter(user=data['user']).exists():
            self.add_error('user', 'This person already has an extension on this connection.')
        if data.get('address') and qs.filter(address=data['address']).exists():
            self.add_error('address', 'This address is already mapped.')
        return data
