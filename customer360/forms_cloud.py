"""116.15 / 116.16 forms.

Every choice list is limited to the customer being edited: its contacts,
assets, locations, vendor accounts, licence subscriptions, documents, cloud
services and applications, plus the vault entries the editing user may see
there. A choice outside those lists fails validation, so a crafted POST
cannot link another customer's records. Vault references the editing user
may not see are left out of the form and kept unchanged on save.
"""
from django import forms
from django.db.models import Q

from customer360 import cloud
from customer360.models import BusinessApplication, CloudService, CustomerVendorAccount
from customer360.validators import validate_web_url

_TEXTAREA = {'rows': 3}


def _style(form):
    for name, f in form.fields.items():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, forms.SelectMultiple):
            w.attrs.setdefault('class', 'form-select')
            w.attrs.setdefault('size', 5)
        elif isinstance(w, forms.Select):
            w.attrs.setdefault('class', 'form-select')
        else:
            w.attrs.setdefault('class', 'form-control')
        if f.help_text:
            w.attrs.setdefault('aria-describedby', f'id_{name}_help')


def _contact_label(c):
    return f'{c.first_name} {c.last_name}'.strip() or str(c)


def _vendor_accounts(org, current_ids=()):
    qs = CustomerVendorAccount.objects.filter(organization=org).filter(
        Q(archived=False) | Q(pk__in=[i for i in current_ids if i]))
    return qs.select_related('vendor').order_by('vendor__name', 'account_number')


def _documents(org):
    from docs.models import Document
    return Document.objects.filter(organization=org, is_archived=False, is_template=False).order_by('title')


def _kb_articles():
    from docs.models import Document
    return Document.objects.filter(is_global=True, is_archived=False, is_template=False).order_by('title')


def _subscriptions(org):
    from licensing.models import LicenseSubscription
    return (LicenseSubscription.objects.filter(organization=org).select_related('product')
            .order_by('product__vendor', 'product__name'))


def _sub_label(s):
    return f'{s.product} — {s.quantity_purchased} purchased ({s.get_status_display()})'


class _CredentialMixin:
    """Single vault FK `credential`, as in the vendor account form."""

    def _setup_credential(self, user, organization):
        choices = cloud.credential_choices(user, organization)
        current = self.instance.credential_id if self.instance.pk else None
        if current and not choices.filter(pk=current).exists():
            del self.fields['credential']
            self.credential_hidden = True
        else:
            self.fields['credential'].queryset = choices
            self.fields['credential'].label_from_instance = lambda p: p.title
            self.credential_hidden = False


class CloudServiceForm(_CredentialMixin, forms.ModelForm):
    class Meta:
        model = CloudService
        fields = [
            'platform', 'name', 'is_active', 'tenant_identifier', 'admin_portal_url', 'vendor_account', 'reseller',
            'm365_connection', 'admin_contacts', 'admin_users', 'auth_method', 'depends_on',
            'backup_coverage', 'backup_provider', 'data_residency',
            'renewal_date', 'billing_cycle', 'auto_renew', 'renewal_notice_days',
            'license_subscriptions', 'documents', 'credential', 'notes',
        ]
        labels = {
            'is_active': 'Customer currently uses this service',
            'tenant_identifier': 'Tenant / organization id',
            'admin_portal_url': 'Admin portal URL',
            'vendor_account': 'Provider account',
            'm365_connection': 'Microsoft 365 connection',
            'admin_contacts': 'Responsible administrators (customer)',
            'admin_users': 'Responsible administrators (MSP staff)',
            'auth_method': 'Authentication',
            'depends_on': 'Depends on (cloud services)',
            'backup_provider': 'Backup provider and scope',
            'renewal_notice_days': 'Renewal warning (days)',
            'auto_renew': 'Renews automatically',
            'license_subscriptions': 'License subscriptions',
            'credential': 'Credential (vault entry)',
        }
        widgets = {
            'renewal_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'admin_portal_url': forms.URLInput(attrs={'placeholder': 'https://'}),
            'notes': forms.Textarea(attrs=_TEXTAREA),
            'renewal_notice_days': forms.NumberInput(attrs={'min': 0, 'max': 365}),
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from assets.models import Contact
        from integrations.models import M365Connection
        from psa.visibility import msp_technicians

        inst = self.instance
        accounts = _vendor_accounts(organization, (inst.vendor_account_id, inst.reseller_id))
        for name in ('vendor_account', 'reseller'):
            self.fields[name].queryset = accounts
        self.fields['m365_connection'].queryset = M365Connection.objects.filter(
            organization=organization).order_by('name')
        self.fields['m365_connection'].label_from_instance = lambda c: f'{c.name} ({c.tenant_id})'
        contacts = Contact.objects.filter(organization=organization).order_by('last_name', 'first_name')
        self.fields['admin_contacts'].queryset = contacts
        self.fields['admin_contacts'].label_from_instance = _contact_label
        staff = msp_technicians()
        if inst.pk:
            from django.contrib.auth import get_user_model
            keep = list(inst.admin_users.values_list('pk', flat=True))
            staff = get_user_model().objects.filter(
                pk__in=list(staff.values_list('pk', flat=True)) + keep).order_by('username')
        self.fields['admin_users'].queryset = staff
        self.fields['admin_users'].label_from_instance = lambda u: u.get_full_name() or u.username
        others = CloudService.objects.filter(organization=organization, archived=False)
        if inst.pk:
            others = others.exclude(pk=inst.pk)
        self.fields['depends_on'].queryset = others.order_by('name')
        self.fields['license_subscriptions'].queryset = _subscriptions(organization)
        self.fields['license_subscriptions'].label_from_instance = _sub_label
        self.fields['documents'].queryset = _documents(organization)
        self._setup_credential(user, organization)
        _style(self)

    def clean_admin_portal_url(self):
        return validate_web_url(self.cleaned_data.get('admin_portal_url'))


class BusinessApplicationForm(forms.ModelForm):
    """The application profile plus the fields its assets.Service carries
    (name, purpose, criticality, technical owner), edited in one form."""
    existing_service = forms.ModelChoiceField(
        queryset=None, required=False, label='Profile an existing service',
        help_text='Optional: attach this profile to a service already recorded for the customer.')
    name = forms.CharField(max_length=200, required=False)
    purpose = forms.CharField(widget=forms.Textarea(attrs=_TEXTAREA), required=False)
    criticality = forms.ChoiceField(choices=())
    technical_owner = forms.ModelChoiceField(queryset=None, required=False, label='Technical owner (MSP)')

    class Meta:
        model = BusinessApplication
        fields = [
            'version', 'vendor_account', 'department', 'business_owner', 'hosting', 'cloud_service',
            'server_assets', 'database_assets', 'depends_on', 'locations', 'license_subscription',
            'support_contacts', 'documents', 'kb_articles', 'recovery_procedure', 'credentials',
            'update_requirements', 'compatibility_restrictions', 'backup_requirements', 'known_issues', 'notes',
        ]
        labels = {
            'vendor_account': 'Vendor account',
            'business_owner': 'Business owner (customer)',
            'cloud_service': 'Cloud service / SaaS',
            'server_assets': 'Servers',
            'database_assets': 'Database servers',
            'depends_on': 'Depends on (applications)',
            'locations': 'Used at sites',
            'license_subscription': 'License subscription',
            'support_contacts': 'Support contacts (customer)',
            'documents': 'Install and configuration documents',
            'kb_articles': 'KB articles',
            'recovery_procedure': 'Recovery procedure (document)',
            'credentials': 'Credentials (vault entries)',
        }
        widgets = {f: forms.Textarea(attrs=_TEXTAREA) for f in (
            'update_requirements', 'compatibility_restrictions', 'backup_requirements', 'known_issues', 'notes')}

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from assets.models import Asset, Contact, Service
        from locations.models import Location
        from psa.visibility import msp_technicians

        inst = self.instance
        service = inst.service if inst.pk else None
        self.fields['criticality'].choices = Service.CRITICALITY_CHOICES
        staff = msp_technicians()
        if service and service.owner_id:
            from django.contrib.auth import get_user_model
            staff = get_user_model().objects.filter(
                pk__in=list(staff.values_list('pk', flat=True)) + [service.owner_id]).order_by('username')
        self.fields['technical_owner'].queryset = staff
        self.fields['technical_owner'].label_from_instance = lambda u: u.get_full_name() or u.username
        if service is not None:
            del self.fields['existing_service']
            self.fields['name'].required = True
            self.initial.update({'name': service.name, 'purpose': service.description,
                                 'criticality': service.criticality, 'technical_owner': service.owner_id})
        else:
            self.fields['existing_service'].queryset = Service.objects.filter(
                organization=organization, business_application__isnull=True).order_by('name')
            self.fields['existing_service'].label_from_instance = lambda s: s.name
            self.initial.setdefault('criticality', 'medium')

        self.fields['vendor_account'].queryset = _vendor_accounts(organization, (inst.vendor_account_id,))
        contacts = Contact.objects.filter(organization=organization).order_by('last_name', 'first_name')
        for name in ('business_owner', 'support_contacts'):
            self.fields[name].queryset = contacts
            self.fields[name].label_from_instance = _contact_label
        self.fields['cloud_service'].queryset = CloudService.objects.filter(
            organization=organization).filter(Q(archived=False) | Q(pk=inst.cloud_service_id or 0)).order_by('name')
        assets = Asset.objects.filter(organization=organization).order_by('name')
        self.fields['server_assets'].queryset = assets
        self.fields['database_assets'].queryset = assets
        others = BusinessApplication.objects.filter(service__organization=organization, archived=False)
        if inst.pk:
            others = others.exclude(pk=inst.pk)
        self.fields['depends_on'].queryset = others.select_related('service').order_by('service__name')
        self.fields['depends_on'].label_from_instance = lambda a: a.service.name
        self.fields['locations'].queryset = (
            Location.objects.filter(Q(organization=organization) | Q(associated_organizations=organization))
            .distinct().order_by('name'))
        self.fields['license_subscription'].queryset = _subscriptions(organization)
        self.fields['license_subscription'].label_from_instance = _sub_label
        docs = _documents(organization)
        self.fields['documents'].queryset = docs
        self.fields['kb_articles'].queryset = _kb_articles()
        from docs.models import Document
        self.fields['recovery_procedure'].queryset = Document.objects.filter(
            Q(organization=organization) | Q(is_global=True), is_archived=False, is_template=False).order_by('title')

        # Credentials: offer only vault entries this user may see; linked
        # entries they may not see are kept on save and never named.
        visible = cloud.credential_choices(user, organization)
        self.fields['credentials'].queryset = visible
        self.fields['credentials'].label_from_instance = lambda p: p.title
        self.hidden_credential_ids = []
        if inst.pk:
            linked = set(inst.credentials.values_list('pk', flat=True))
            seen = set(visible.filter(pk__in=linked).values_list('pk', flat=True))
            self.hidden_credential_ids = sorted(linked - seen)
            self.initial['credentials'] = sorted(seen)
        order = ['existing_service', 'name', 'purpose', 'criticality', 'technical_owner']
        self.order_fields([f for f in order if f in self.fields] + list(self.Meta.fields))
        _style(self)

    def clean(self):
        cleaned = super().clean()
        from assets.models import Service
        existing = cleaned.get('existing_service')
        name = (cleaned.get('name') or '').strip()
        if not name and existing is None:
            self.add_error('name', 'Name the application.')
        target = existing or (self.instance.service if self.instance.pk else None)
        if name:
            clash = Service.objects.filter(organization=self.organization, name__iexact=name)
            if target is not None:
                clash = clash.exclude(pk=target.pk)
            if clash.exists():
                self.add_error('name', 'This customer already has a service with that name; '
                                       'choose it under "Profile an existing service" instead.')
        cleaned['name'] = name
        return cleaned

    def save_application(self, user):
        """Create or update the service and its profile (call inside a
        transaction). Returns the profile."""
        from assets.models import Service
        data = self.cleaned_data
        app = self.instance
        if app.pk:
            service = app.service
        else:
            service = data.get('existing_service') or Service(organization=self.organization)
        if data['name']:
            service.name = data['name']
        if app.pk or data['purpose'] or not service.pk:
            service.description = data['purpose']
        service.criticality = data['criticality']
        service.owner = data.get('technical_owner')
        service.save()
        app = self.save(commit=False)
        app.service = service
        if not app.pk:
            app.created_by = user
        app.updated_by = user
        app.save()
        self.save_m2m()
        if self.hidden_credential_ids:
            app.credentials.add(*self.hidden_credential_ids)
        return app
