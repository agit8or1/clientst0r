"""116.5 customer vendor account form.

Every choice list is limited to the customer being edited: contacts, assets
and services of that customer, its own and shared locations, and the vault
entries the editing user may see there. A choice outside those lists fails
validation, so a crafted POST cannot link another customer's records.
"""
from django import forms
from django.db.models import Q

from customer360.models import CustomerVendorAccount
from customer360.validators import validate_web_url
from customer360 import vendor_accounts as va


class CustomerVendorAccountForm(forms.ModelForm):
    class Meta:
        model = CustomerVendorAccount
        fields = [
            'vendor', 'services_provided', 'account_number', 'is_active',
            'primary_contact', 'technical_contact', 'authorized_contacts',
            'vendor_primary_contact', 'vendor_technical_contact',
            'support_phone', 'support_email', 'portal_url', 'sla', 'escalation_procedure',
            'billing_responsibility', 'billing_party',
            'contract_start', 'contract_end', 'renewal_terms', 'auto_renew', 'renewal_notice_days',
            'locations', 'assets', 'services', 'credential', 'notes',
        ]
        labels = {
            'services_provided': 'Services provided',
            'is_active': 'Customer currently uses this vendor',
            'primary_contact': 'Primary contact (customer)',
            'technical_contact': 'Technical contact (customer)',
            'authorized_contacts': 'Authorized support contacts (customer)',
            'vendor_primary_contact': "Vendor's primary contact",
            'vendor_technical_contact': "Vendor's technical contact",
            'support_email': 'Support e-mail',
            'portal_url': 'Portal URL',
            'sla': 'SLA',
            'contract_end': 'Contract expiry',
            'auto_renew': 'Renews automatically',
            'renewal_notice_days': 'Renewal warning (days)',
            'credential': 'Credential (vault entry)',
        }
        widgets = {
            'vendor': forms.Select(attrs={'class': 'form-select'}),
            'services_provided': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'account_number': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'primary_contact': forms.Select(attrs={'class': 'form-select'}),
            'technical_contact': forms.Select(attrs={'class': 'form-select'}),
            'authorized_contacts': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 5}),
            'vendor_primary_contact': forms.TextInput(attrs={'class': 'form-control'}),
            'vendor_technical_contact': forms.TextInput(attrs={'class': 'form-control'}),
            'support_phone': forms.TextInput(attrs={'class': 'form-control', 'type': 'tel'}),
            'support_email': forms.EmailInput(attrs={'class': 'form-control'}),
            'portal_url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://'}),
            'sla': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'escalation_procedure': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'billing_responsibility': forms.Select(attrs={'class': 'form-select'}),
            'billing_party': forms.TextInput(attrs={'class': 'form-control'}),
            'contract_start': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d'),
            'contract_end': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d'),
            'renewal_terms': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'auto_renew': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'renewal_notice_days': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 365}),
            'locations': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 5}),
            'assets': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 6}),
            'services': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 5}),
            'credential': forms.Select(attrs={'class': 'form-select'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.user = user
        from assets.models import Asset, Contact, Service, Vendor
        from locations.models import Location

        vendors = Vendor.objects.filter(is_active=True)
        if self.instance.pk and self.instance.vendor_id:
            vendors = Vendor.objects.filter(Q(is_active=True) | Q(pk=self.instance.vendor_id))
        self.fields['vendor'].queryset = vendors.order_by('name')
        self.fields['vendor'].label_from_instance = (
            lambda v: f'{v.name} — {v.get_category_display()}' if v.category else v.name)

        contacts = Contact.objects.filter(organization=organization).order_by('last_name', 'first_name')
        for name in ('primary_contact', 'technical_contact', 'authorized_contacts'):
            self.fields[name].queryset = contacts
        self.fields['locations'].queryset = (
            Location.objects.filter(Q(organization=organization) | Q(associated_organizations=organization))
            .distinct().order_by('name'))
        self.fields['assets'].queryset = Asset.objects.filter(organization=organization).order_by('name')
        self.fields['services'].queryset = Service.objects.filter(organization=organization).order_by('name')

        # Credential: only vault entries this user may see. When the account
        # already references one they may not see, the field is left out
        # altogether, so saving the form keeps the reference untouched (and
        # nothing about the entry is disclosed).
        choices = va.credential_choices(user, organization)
        current = self.instance.credential_id if self.instance.pk else None
        if current and not choices.filter(pk=current).exists():
            del self.fields['credential']
            self.credential_hidden = True
        else:
            self.fields['credential'].queryset = choices
            self.fields['credential'].label_from_instance = lambda p: p.title
            self.credential_hidden = False

    def clean_portal_url(self):
        return validate_web_url(self.cleaned_data.get('portal_url'))

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get('contract_start'), cleaned.get('contract_end')
        if start and end and end < start:
            self.add_error('contract_end', 'The contract cannot end before it starts.')
        if (cleaned.get('billing_responsibility') == CustomerVendorAccount.BILLING_THIRD_PARTY
                and not (cleaned.get('billing_party') or '').strip()):
            self.add_error('billing_party', 'Name the third party that pays the vendor.')
        return cleaned
