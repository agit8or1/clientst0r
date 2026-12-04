"""Forms for the domains register (116.8)."""
from django import forms
from django.core.exceptions import ValidationError

from customer360.domain_names import normalize_domain
from customer360.models import CustomerDomain

TEXTAREA_ROWS = 2

FIELD_GROUPS = [
    ('Domain', ['name', 'internal_name', 'ownership', 'responsible_parties']),
    ('Registration', ['registrar', 'registrar_account_id', 'registrar_portal_url', 'registered_on', 'expires_on',
                      'auto_renew', 'credential']),
    ('DNS', ['dns_host', 'dns_account_id', 'dns_portal_url', 'nameservers', 'dnssec']),
    ('Website', ['website_host', 'website_portal_url', 'website_developer', 'website_maintainer', 'cms',
                 'cms_version', 'cdn_proxy', 'tls_provider']),
    ('E-mail', ['email_host', 'email_portal_url', 'email_filtering', 'spf_record', 'dkim_selectors',
                'dmarc_record', 'mta_sts_mode']),
    ('Platforms', ['marketing_platforms', 'delivery_platforms', 'account_ids']),
    ('Monitoring links', ['website_monitors', 'domain_expiration', 'certificate_expiration']),
    ('Discovery', ['discovery_enabled']),
    ('Notes', ['notes']),
]


class CustomerDomainForm(forms.ModelForm):
    auto_renew = forms.NullBooleanField(
        required=False, label='Auto-renew',
        widget=forms.NullBooleanSelect(attrs={'class': 'form-select'}))

    class Meta:
        model = CustomerDomain
        fields = [f for _g, names in FIELD_GROUPS for f in names]
        labels = {
            'name': 'Domain name', 'internal_name': 'Internal name (not on the public internet)',
            'registrar_portal_url': 'Registrar portal URL', 'dns_portal_url': 'DNS portal URL',
            'website_portal_url': 'Hosting portal URL', 'email_portal_url': 'E-mail portal URL',
            'cms': 'CMS', 'cdn_proxy': 'CDN / reverse proxy', 'tls_provider': 'TLS certificate provider',
            'spf_record': 'SPF record', 'dkim_selectors': 'DKIM selectors', 'dmarc_record': 'DMARC record',
            'mta_sts_mode': 'MTA-STS mode', 'dnssec': 'DNSSEC', 'credential': 'Credential (vault entry)',
            'discovery_enabled': 'Include in scheduled public DNS / RDAP / certificate discovery',
            'website_monitors': 'Website monitors', 'domain_expiration': 'Domain expiration record',
            'certificate_expiration': 'Certificate expiration record',
        }
        widgets = {
            'registered_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'expires_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from monitoring.models import Expiration, WebsiteMonitor
        from vault.permissions import visible_passwords
        self.fields['website_monitors'].queryset = WebsiteMonitor.objects.filter(
            organization=organization).order_by('name')
        self.fields['domain_expiration'].queryset = Expiration.objects.filter(
            organization=organization, expiration_type='domain')
        self.fields['certificate_expiration'].queryset = Expiration.objects.filter(
            organization=organization, expiration_type='ssl_cert')
        creds = visible_passwords(user).filter(organization=organization, is_personal=False).order_by('title')
        current = self.instance.credential_id if self.instance and self.instance.pk else None
        if current and not creds.filter(pk=current).exists():
            # The editor may not see the linked entry: keep it as it is rather
            # than show (or silently clear) a reference they cannot read.
            del self.fields['credential']
        else:
            self.fields['credential'].queryset = creds
            self.fields['credential'].label_from_instance = lambda p: p.title
        if self.instance and self.instance.pk:
            self.fields['name'].initial = self.instance.display_name
            self.initial['name'] = self.instance.display_name
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault('class', 'form-check-input')
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault('class', 'form-select')
            else:
                widget.attrs.setdefault('class', 'form-control')
            if isinstance(widget, forms.Textarea):
                widget.attrs['rows'] = TEXTAREA_ROWS

    def clean(self):
        cleaned = super().clean()
        raw = self.data.get(self.add_prefix('name'), '')
        if raw:
            try:
                cleaned['name'] = normalize_domain(raw, allow_internal=bool(cleaned.get('internal_name')))
            except ValidationError as e:
                self.add_error('name', e)
                return cleaned
            clash = CustomerDomain.objects.filter(organization=self.organization, name=cleaned['name'])
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error('name', 'This customer already has this domain on the register.')
        return cleaned

    def _post_clean(self):
        # Normalise before the model's own validation and unique checks.
        if 'name' in self.cleaned_data:
            self.instance.organization = self.organization
        super()._post_clean()

    def grouped(self):
        out = []
        for title, names in FIELD_GROUPS:
            fields = [self[n] for n in names if n in self.fields]
            if fields:
                out.append((title, fields))
        return out
