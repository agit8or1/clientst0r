from django import forms

from assets.models import Asset, Contact

from .models import (ExternalCustomerMap, GoogleWorkspaceConnection, LicenseAssignment, LicenseSubscription,
                     SoftwareProduct)


class SubscriptionForm(forms.ModelForm):
    product_vendor = forms.CharField(max_length=120, label='Vendor')
    product_name = forms.CharField(max_length=255, label='Product')
    product_sku = forms.CharField(max_length=120, required=False, label='Vendor SKU')
    license_type = forms.ChoiceField(choices=SoftwareProduct.TYPE_CHOICES, label='License type')

    class Meta:
        model = LicenseSubscription
        fields = ['vendor_subscription_id', 'quantity_purchased', 'unit_cost', 'unit_price', 'currency',
                  'billing_frequency', 'term_start', 'renewal_date', 'auto_renew', 'status',
                  'price_book_item_ref', 'notes']
        widgets = {'term_start': forms.DateInput(attrs={'type': 'date'}),
                   'renewal_date': forms.DateInput(attrs={'type': 'date'}),
                   'notes': forms.Textarea(attrs={'rows': 3})}

    ORDER = ['product_vendor', 'product_name', 'product_sku', 'license_type']

    def __init__(self, *args, organization, can_see_cost=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if not can_see_cost:
            # Never accepted, never echoed: an edit keeps the stored value.
            del self.fields['unit_cost']
        inst = self.instance
        if inst.pk:
            p = inst.product
            self.initial.update(product_vendor=p.vendor, product_name=p.name, product_sku=p.vendor_sku,
                                license_type=p.license_type)
        if inst.pk and inst.source != 'manual':
            # The vendor owns these; a sync would overwrite an edit.
            for name in ('vendor_subscription_id', 'quantity_purchased', 'status', 'product_vendor',
                         'product_name', 'product_sku', 'license_type'):
                # Google reports assignments, not purchased seats (73.1):
                # the purchased count stays the administrator's to edit.
                if name == 'quantity_purchased' and inst.source == 'google_workspace':
                    continue
                if name in self.fields:
                    self.fields[name].disabled = True
        self.order_fields(self.ORDER + [f for f in self.fields if f not in self.ORDER])

    def clean_currency(self):
        return (self.cleaned_data.get('currency') or 'USD').upper()

    def clean(self):
        data = super().clean()
        vid = (data.get('vendor_subscription_id') or '').strip()
        source = self.instance.source if self.instance.pk else 'manual'
        if vid:
            dup = LicenseSubscription.objects.filter(organization=self.organization, source=source,
                                                     vendor_subscription_id=vid)
            if self.instance.pk:
                dup = dup.exclude(pk=self.instance.pk)
            if dup.exists():
                self.add_error('vendor_subscription_id', 'Another subscription already has this id.')
        return data

    def save(self, commit=True):
        sub = super().save(commit=False)
        sub.organization = self.organization
        if not sub.pk:
            sub.source = 'manual'
        if sub.source == 'manual':
            d = self.cleaned_data
            sku = d.get('product_sku', '')
            if sku:
                product, _ = SoftwareProduct.objects.get_or_create(
                    vendor=d['product_vendor'], vendor_sku=sku,
                    defaults={'name': d['product_name'], 'license_type': d['license_type']})
            else:
                product, _ = SoftwareProduct.objects.get_or_create(
                    vendor=d['product_vendor'], name=d['product_name'], vendor_sku='',
                    defaults={'license_type': d['license_type']})
            sub.product = product
        if commit:
            sub.save()
        return sub


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = LicenseAssignment
        fields = ['assigned_to', 'contact', 'asset', 'assigned_at']
        widgets = {'assigned_at': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['contact'].queryset = Contact.objects.filter(organization=organization)
        self.fields['asset'].queryset = Asset.objects.filter(organization=organization)
        self.fields['assigned_to'].required = False

    def clean(self):
        data = super().clean()
        if not data.get('assigned_to'):
            if data.get('contact'):
                data['assigned_to'] = data['contact'].full_name
            elif data.get('asset'):
                data['assigned_to'] = data['asset'].name
            else:
                self.add_error('assigned_to', 'Say who or what holds the license.')
        return data


class CustomerMapForm(forms.ModelForm):
    class Meta:
        model = ExternalCustomerMap
        fields = ['source', 'external_id', 'external_name', 'organization']

    def __init__(self, *args, organizations, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['organization'].queryset = organizations
        self.fields['source'].choices = [c for c in LicenseSubscription.SOURCE_CHOICES if c[0] == 'pax8']


class GoogleWorkspaceConnectionForm(forms.ModelForm):
    """73.1. The service-account JSON is write-only: pasted once, stored
    sealed, never rendered back; leaving it blank on edit keeps it."""
    service_account_json = forms.CharField(
        required=False, label='Service account key (JSON)',
        widget=forms.Textarea(attrs={'rows': 4, 'autocomplete': 'off', 'spellcheck': 'false'}),
        help_text='The JSON key of a service account with domain-wide delegation for '
                  'https://www.googleapis.com/auth/apps.licensing. Stored encrypted; never shown again.')

    class Meta:
        model = GoogleWorkspaceConnection
        fields = ['name', 'customer_domain', 'delegated_admin', 'product_ids', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            css = 'form-check-input' if name == 'is_active' else 'form-control'
            field.widget.attrs.setdefault('class', css)

    def clean_service_account_json(self):
        raw = (self.cleaned_data.get('service_account_json') or '').strip()
        if not raw:
            if not (self.instance.pk and self.instance.service_account):
                raise forms.ValidationError('Paste the service account key.')
            return None
        import json
        try:
            data = json.loads(raw)
        except ValueError:
            raise forms.ValidationError('This is not valid JSON.')
        if not isinstance(data, dict) or data.get('type') != 'service_account' \
                or not data.get('client_email') or not data.get('private_key'):
            raise forms.ValidationError('This is not a service account key (type, client_email and '
                                        'private_key are required).')
        from .google_workspace import GoogleWorkspaceError, build_assertion
        try:
            build_assertion(data, 'check@example.com')
        except GoogleWorkspaceError as exc:
            raise forms.ValidationError(str(exc))
        keep = ('type', 'project_id', 'private_key_id', 'private_key', 'client_email', 'client_id')
        return {k: data[k] for k in keep if k in data}

    def clean_product_ids(self):
        import re
        value = (self.cleaned_data.get('product_ids') or '').strip()
        parts = [p.strip() for p in value.split(',') if p.strip()]
        if not parts:
            raise forms.ValidationError('Name at least one product id (e.g. Google-Apps).')
        for p in parts:
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,60}', p):
                raise forms.ValidationError(f'"{p[:60]}" is not a Google product id.')
        return ', '.join(parts)

    def save(self, commit=True):
        obj = super().save(commit=False)
        sa = self.cleaned_data.get('service_account_json')
        if sa:
            obj.set_service_account(sa)
        if commit:
            obj.save()
        return obj
