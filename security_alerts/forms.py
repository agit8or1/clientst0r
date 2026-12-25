from django import forms

from integrations.forms import ProviderScreenMixin
from .models import (
    SecurityAlertRule,
    SecurityVendorConnection,
    SIEMWebhookEndpoint,
)


# Bootstrap 5 widget classes applied at form-class level so the templates
# don't need ad-hoc CSS overrides (the previous inline `<style>` block in
# rule_form.html / connection_form.html was working around this).
_TEXT = {'class': 'form-control'}
_SELECT = {'class': 'form-select'}
_CHECK = {'class': 'form-check-input'}
_NUMBER = {'class': 'form-control', 'inputmode': 'numeric'}
_URL = {'class': 'form-control', 'inputmode': 'url'}
_DATE = forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d')


class CustomerScopeMixin:
    """Customer and owner pickers limited to the customers the user may act
    for (51.91). Before, the customer picker listed every customer and a new
    record's owner was the first organization row when the user had no
    membership.

    `orgs` (an Organization queryset, the user's reach for the action) narrows
    the customer field(s); a new record also gets an `owner` field (the MSP
    tenant that owns it, which rules and alerts are matched by), defaulting
    to `owner_default`. An existing record keeps its owner and its current
    customer stays selectable."""
    customer_fields = ('client_org',)
    OWNER_HELP = ('The tenant that owns this record; alerts it receives and the rules that match them '
                  'belong to this tenant.')

    def _scope_customers(self, orgs, owner_default=None):
        self.owner_required = False
        if orgs is None:
            return
        from django.db.models import Q
        for name in self.customer_fields:
            field = self.fields.get(name)
            if field is None:
                continue
            current = getattr(self.instance, f'{name}_id', None) if self.instance.pk else None
            keep = Q(pk__in=orgs.values('pk'))
            if current:
                keep |= Q(pk=current)
            field.queryset = field.queryset.model._default_manager.filter(keep).order_by('name')
        if not self.instance.pk:
            self.owner_required = True
            self._owner_default = owner_default
            self.fields['owner'] = forms.ModelChoiceField(
                label='Owner', queryset=orgs.order_by('name'), required=False,
                initial=owner_default.pk if owner_default is not None else None,
                help_text=self.OWNER_HELP, widget=forms.Select(attrs=_SELECT))

    def clean_owner(self):
        """Blank means the offered default (the user's own membership, or the
        only customer they reach); with no default the user has to choose."""
        owner = self.cleaned_data.get('owner') or getattr(self, '_owner_default', None)
        if owner is None:
            raise forms.ValidationError('Choose the tenant that owns this record.')
        return owner


class SecurityVendorConnectionForm(CustomerScopeMixin, ProviderScreenMixin, forms.ModelForm):
    provider_field = 'provider'

    class Meta:
        model = SecurityVendorConnection
        fields = [
            'name', 'provider', 'category', 'client_org',
            'base_url', 'credentials_encrypted',
            'poll_interval_minutes', 'is_active', 'sync_enabled', 'api_polling_enabled', 'endpoint_actions_enabled',
            'require_signature', 'signature_required_from', 'notes',
        ]
        widgets = {
            'name': forms.TextInput(attrs=_TEXT),
            'provider': forms.Select(attrs=_SELECT),
            'category': forms.Select(attrs=_SELECT),
            'client_org': forms.Select(attrs=_SELECT),
            'base_url': forms.URLInput(attrs=_URL),
            'credentials_encrypted': forms.Textarea(attrs={**_TEXT, 'rows': 3,
                'placeholder': 'JSON or vendor-specific credential blob (encrypted at rest)'}),
            'poll_interval_minutes': forms.NumberInput(attrs={**_NUMBER, 'min': 1, 'max': 1440}),
            'is_active': forms.CheckboxInput(attrs=_CHECK),
            'sync_enabled': forms.CheckboxInput(attrs=_CHECK),
            'api_polling_enabled': forms.CheckboxInput(attrs=_CHECK),
            'endpoint_actions_enabled': forms.CheckboxInput(attrs=_CHECK),
            'require_signature': forms.CheckboxInput(attrs=_CHECK),
            'signature_required_from': _DATE,
            'notes': forms.Textarea(attrs={**_TEXT, 'rows': 3,
                'placeholder': 'Internal notes — e.g. who set this up, ticket links, vendor portal account.'}),
        }

    def __init__(self, *args, orgs=None, owner_default=None, **kwargs):
        spec, args, kwargs = self._pop_provider_spec(args, kwargs)
        super().__init__(*args, **kwargs)
        # Say which vendors only receive alerts by webhook, so the list never
        # implies an API integration that does not exist.
        from .capabilities import polls_api
        self.fields['provider'].choices = [
            (v, label if not v or polls_api(v) else f'{label} — webhook only (no API integration yet)')
            for v, label in self.fields['provider'].choices]
        # One vendor's own screen (owner request 2026-12-09): the category
        # follows the vendor and API fields appear only with a working adapter.
        self._apply_provider_spec(spec)
        if spec is not None:
            from .provider_screens import COMMON
            self.restrict_to_provider(COMMON)
        # After the provider screen trims fields, so the owner picker stays.
        self._scope_customers(orgs, owner_default)
        # 84.5: a vendor with an API adapter may still be used by webhook
        # only, so a blank poll interval keeps the default instead of
        # blocking the save.
        if 'poll_interval_minutes' in self.fields:
            self.fields['poll_interval_minutes'].required = False

    def clean_poll_interval_minutes(self):
        value = self.cleaned_data.get('poll_interval_minutes')
        if value in (None, ''):
            return self.instance.poll_interval_minutes or 5
        return value


class SecurityAlertRuleForm(CustomerScopeMixin, forms.ModelForm):
    customer_fields = ('match_client_org',)

    class Meta:
        model = SecurityAlertRule
        fields = [
            'name', 'is_active', 'priority',
            'match_provider', 'match_category', 'match_severity_min',
            'match_client_org',
            'action', 'ticket_queue_id', 'ticket_priority_code', 'ticket_assignee',
            'suppress_start_hour', 'suppress_end_hour',
            'notes',
        ]
        widgets = {
            'name': forms.TextInput(attrs=_TEXT),
            'is_active': forms.CheckboxInput(attrs=_CHECK),
            'priority': forms.NumberInput(attrs={**_NUMBER, 'min': 0, 'max': 9999}),
            'match_provider': forms.TextInput(attrs={**_TEXT,
                'placeholder': 'e.g. security_defender (blank = any provider)'}),
            'match_category': forms.TextInput(attrs={**_TEXT,
                'placeholder': 'e.g. security_edr (blank = any category)'}),
            'match_severity_min': forms.Select(attrs=_SELECT),
            'match_client_org': forms.Select(attrs=_SELECT),
            'action': forms.TextInput(attrs={**_TEXT, 'placeholder': 'create_ticket'}),
            'ticket_queue_id': forms.NumberInput(attrs=_NUMBER),
            'ticket_priority_code': forms.TextInput(attrs={**_TEXT, 'placeholder': 'P1 / P2 / P3 / P4'}),
            'ticket_assignee': forms.Select(attrs=_SELECT),
            'suppress_start_hour': forms.NumberInput(attrs={**_NUMBER, 'min': 0, 'max': 23,
                'placeholder': '0-23'}),
            'suppress_end_hour': forms.NumberInput(attrs={**_NUMBER, 'min': 0, 'max': 23,
                'placeholder': '0-23'}),
            'notes': forms.Textarea(attrs={**_TEXT, 'rows': 3,
                'placeholder': 'Why this rule exists; who owns it.'}),
        }

    def __init__(self, *args, orgs=None, owner_default=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._scope_customers(orgs, owner_default)


class SIEMWebhookEndpointForm(CustomerScopeMixin, forms.ModelForm):
    """Phase 23 v3.17.337 — generic SIEM/Syslog/CEF inbound endpoint."""

    class Meta:
        model = SIEMWebhookEndpoint
        fields = [
            'name', 'expected_format', 'client_org',
            'require_hmac', 'signature_required_from', 'default_severity',
            'is_active', 'notes',
        ]
        widgets = {
            'name': forms.TextInput(attrs=_TEXT),
            'expected_format': forms.Select(attrs=_SELECT),
            'client_org': forms.Select(attrs=_SELECT),
            'require_hmac': forms.CheckboxInput(attrs=_CHECK),
            'signature_required_from': _DATE,
            'default_severity': forms.Select(attrs=_SELECT),
            'is_active': forms.CheckboxInput(attrs=_CHECK),
            'notes': forms.Textarea(attrs={**_TEXT, 'rows': 3,
                'placeholder': 'Source SIEM, who configured it, intended use case.'}),
        }

    def __init__(self, *args, orgs=None, owner_default=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._scope_customers(orgs, owner_default)
