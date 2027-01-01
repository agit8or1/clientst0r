from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db.models import Q
from django.utils import timezone

from assets.models import Asset
from core.models import Organization
from customer360.sites import customer_locations
from psa.visibility import msp_staff_q
from threat_exposure.connectors.files import MAX_BYTES

from . import access, vocab
from .engine import risk
from .models import (
    FEATURE_SWITCHES,
    AlertSubscription,
    BusinessContext,
    CollectionAuthorization,
    CryptoException,
    CryptoReport,
    CryptoSecuritySettings,
    CustomerRequest,
    Estimate,
    Finding,
    MigrationPlan,
    ReportSchedule,
    ReportTemplate,
    ScopeSwitch,
    VendorProduct,
)
from .reporting.base import DATASETS, MAX_ROWS
from .reporting.catalog import REPORTS

CATEGORY_HELP = 'Only these kinds of records may be read under this authorization.'


class _Styled:
    """Bootstrap classes on every widget."""

    def style(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
                css = 'form-check-input'
            else:
                css = 'form-select' if isinstance(widget, forms.Select) else 'form-control'
            widget.attrs.setdefault('class', css)


class SettingsForm(_Styled, forms.ModelForm):
    disabled_categories = forms.MultipleChoiceField(
        choices=vocab.COLLECTION_CATEGORIES, required=False, widget=forms.CheckboxSelectMultiple,
        label='Categories switched off for every customer')

    class Meta:
        model = CryptoSecuritySettings
        fields = (*[f for f, _l in FEATURE_SWITCHES], 'disabled_categories', 'two_person_approval',
                  'max_authorization_days', 'max_exception_days', 'auto_ticket_level',
                  'digest_hour', 'quiet_from', 'quiet_until', 'escalate_days', 'escalate_to')

    def __init__(self, *args, locked=(), **kwargs):
        super().__init__(*args, **kwargs)
        for key, label in FEATURE_SWITCHES:
            self.fields[key].label = label
        for key in locked:      # a disabled field ignores what was posted
            self.fields[key].disabled = True
        self.fields['two_person_approval'].label = 'A second person approves collection authorizations'
        self.fields['max_authorization_days'].label = 'Longest authorization, in days'
        self.fields['max_exception_days'].label = 'Longest exception, in days'
        self.fields['escalate_to'].queryset = get_user_model().objects.filter(msp_staff_q(), is_active=True).order_by('username')
        for name in ('digest_hour', 'quiet_from', 'quiet_until'):
            self.fields[name].validators.append(MaxValueValidator(23))
        self.style()

    def _days(self, name):
        days = self.cleaned_data[name]
        if not 1 <= days <= 1095:
            raise forms.ValidationError('Choose between 1 and 1095 days.')
        return days

    def clean_max_authorization_days(self):
        return self._days('max_authorization_days')

    def clean_max_exception_days(self):
        return self._days('max_exception_days')

    def clean(self):
        data = super().clean()
        if (data.get('quiet_from') is None) != (data.get('quiet_until') is None):
            self.add_error('quiet_until', 'Fill in both hours, or neither.')
        if data.get('escalate_days') and not data.get('escalate_to'):
            self.add_error('escalate_to', 'Choose a person.')
        return data

    @property
    def loosens(self):
        """True when a safeguard gets weaker: that needs the password."""
        old, new = self.initial, self.cleaned_data
        return bool(old['two_person_approval'] and not new['two_person_approval']) or any(
            new[name] > old[name] for name in ('max_authorization_days', 'max_exception_days'))

    @property
    def alert_fields(self):
        return [self[name] for name in ('digest_hour', 'quiet_from', 'quiet_until', 'escalate_days', 'escalate_to')]

    @property
    def switch_fields(self):
        return [self[key] for key, _label in FEATURE_SWITCHES]


class ImportForm(_Styled, forms.Form):
    file = forms.FileField(label='File', help_text='CSV, Excel (.xlsx), JSON or CycloneDX, at most 10 MB.')
    category = forms.ChoiceField(choices=vocab.COLLECTION_CATEGORIES, initial='software', required=False,
                                 label='Category, for a CycloneDX file')
    asset = forms.ModelChoiceField(Asset.objects.none(), required=False, label='Asset, for a CycloneDX file')
    component = forms.CharField(max_length=200, required=False, label='Application or service, for a CycloneDX file')

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['asset'].queryset = Asset.objects.filter(organization=organization).order_by('name', 'pk')
        self.style()

    def clean_file(self):
        upload = self.cleaned_data['file']
        if upload.size > MAX_BYTES:
            raise forms.ValidationError('The file is larger than 10 MB.')
        return upload


class AuthorizationForm(_Styled, forms.ModelForm):
    categories = forms.MultipleChoiceField(choices=vocab.COLLECTION_CATEGORIES, help_text=CATEGORY_HELP,
                                           widget=forms.CheckboxSelectMultiple, label='What may be collected')
    data_classes = forms.MultipleChoiceField(choices=vocab.DATA_CLASSES, required=False,
                                             widget=forms.CheckboxSelectMultiple, label='Allowed data classifications')

    class Meta:
        model = CollectionAuthorization
        fields = ('source', 'location', 'all_assets', 'assets', 'excluded_assets', 'categories', 'data_classes',
                  'justification', 'document_ref', 'effective_from', 'expires_at', 'min_interval_minutes',
                  'retention_days')
        widgets = {
            'justification': forms.Textarea(attrs={'rows': 3}),
            'effective_from': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
            'expires_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
        }
        labels = {'location': 'Site', 'all_assets': 'Every managed asset, including ones added later',
                  'assets': 'Only these assets', 'excluded_assets': 'Never these assets',
                  'justification': 'Why is this needed?', 'document_ref': 'Contract or authorization document',
                  'effective_from': 'Starts', 'expires_at': 'Ends', 'min_interval_minutes': 'Minutes between collections',
                  'retention_days': 'Keep evidence for, in days'}

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.organization = organization
        # Nothing takes in these two kinds yet, so there is nothing to authorize.
        self.fields['source'].choices = [c for c in self.fields['source'].choices if c[0] not in ('vendor', 'manual')]
        assets = Asset.objects.filter(organization=organization).order_by('name', 'pk')
        self.fields['assets'].queryset = self.fields['excluded_assets'].queryset = assets
        self.fields['location'].queryset = customer_locations(organization)
        now = timezone.localtime()
        self.fields['effective_from'].initial = now
        self.fields['expires_at'].initial = now + timedelta(days=CryptoSecuritySettings.get().max_authorization_days - 1)
        self.style()

    def clean(self):
        data = super().clean()
        if not data.get('all_assets') and not data.get('assets'):
            self.add_error('assets', 'Choose the assets, or tick "Every managed asset".')
        return data


class ContextForm(_Styled, forms.ModelForm):
    class Meta:
        model = BusinessContext
        fields = ('exposure', 'criticality', 'data_class', 'lifetime', 'trust', 'no_fix', 'business_owner',
                  'storage_location', 'backup_retention', 'note')
        labels = {'exposure': 'Reachable from', 'criticality': 'Business importance', 'data_class': 'Data classification',
                  'lifetime': 'How long the data must stay confidential',
                  'trust': 'Other systems rely on it for trust or sign-in', 'no_fix': 'No supported fix is known',
                  'storage_location': 'Where the data is stored', 'backup_retention': 'How long backups are kept'}
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class WeightsForm(_Styled, forms.Form):
    note = forms.CharField(max_length=300, label='Why are you changing this?')

    def __init__(self, *args, weights, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label, _points in risk.FACTORS:
            self.fields[key] = forms.IntegerField(min_value=0, max_value=risk.MAX_WEIGHT, label=label,
                                                  initial=weights[key])
        self.order_fields([*risk.DEFAULT_WEIGHTS, 'note'])
        self.style()

    def weights(self):
        return {key: self.cleaned_data[key] for key in risk.DEFAULT_WEIGHTS}


class ExceptionForm(_Styled, forms.Form):
    justification = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 3}), label='Why is it needed?')
    risk_description = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 3}), label='What is the risk?')
    compensating_controls = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                            label='What protects it meanwhile?')
    business_impact = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}),
                                      label='Business impact')
    responsible_owner = forms.CharField(max_length=200, label='Responsible person')
    document_ref = forms.CharField(max_length=200, required=False, label='Contract or customer approval')
    expires_on = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), label='Ends on')
    review_on = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}), label='Review on')
    target_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}), label='Fixed by')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class VendorForm(_Styled, forms.ModelForm):
    class Meta:
        model = VendorProduct
        fields = ('vendor', 'product', 'family', 'status', 'post_quantum', 'hybrid', 'supported_versions', 'available_on',
                  'documentation_url', 'source', 'verified_on', 'confidence', 'required_firmware', 'required_software',
                  'required_licensing', 'required_hardware', 'limitations', 'roadmap', 'end_of_support', 'end_of_life',
                  'open_questions', 'owner')
        widgets = {name: forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
                   for name in ('available_on', 'verified_on', 'end_of_support', 'end_of_life')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from psa.visibility import msp_staff_q
        self.fields['owner'].queryset = self.fields['owner'].queryset.filter(
            msp_staff_q(), is_active=True).order_by('username')
        for name in ('limitations', 'roadmap', 'open_questions'):
            self.fields[name].widget.attrs['rows'] = 3
        self.fields['open_questions'].help_text = 'One per line. They are added to the text you can copy.'
        self.style()


def _drop(form, names):
    for name in names:
        form.fields.pop(name, None)


class EstimateForm(_Styled, forms.ModelForm):
    MONEY = ('cost', 'monthly', 'price_kind', 'actual_cost')

    class Meta:
        model = Estimate
        fields = ('category', 'hours', 'cost', 'monthly', 'price_kind', 'downtime_minutes', 'refresh_on', 'wanted_on',
                  'needs', 'impact', 'compatibility', 'validation', 'rollback', 'actual_hours', 'actual_cost')
        widgets = {name: forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
                   for name in ('refresh_on', 'wanted_on')}

    def __init__(self, *args, finding, money, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['needs'].queryset = Finding.objects.filter(organization=finding.organization).exclude(
            pk=finding.pk).exclude(status__in=Finding.CLOSED).order_by('number')
        for name in ('impact', 'compatibility', 'validation', 'rollback'):
            self.fields[name].widget.attrs['rows'] = 2
        if not money:
            _drop(self, self.MONEY)
        self.style()


class PlanForm(_Styled, forms.ModelForm):
    MONEY = ('budget', 'hourly_rate')

    class Meta:
        model = MigrationPlan
        fields = ('name', 'location', 'scenario', 'budget', 'hourly_rate', 'note')

    def __init__(self, *args, money, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['location'].queryset = customer_locations(self.instance.organization)
        self.fields['note'].widget.attrs['rows'] = 2
        if not money:
            _drop(self, self.MONEY)
        self.style()


class ReportForm(_Styled, forms.Form):
    location = forms.ModelChoiceField(None, required=False, label='Only this site', empty_label='The whole customer')
    start = forms.DateField(required=False, label='Period from', widget=forms.DateInput(attrs={'type': 'date'}))
    end = forms.DateField(required=False, label='Until', widget=forms.DateInput(attrs={'type': 'date'}))
    audience = forms.ChoiceField(choices=CryptoReport.AUDIENCES, initial='internal', label='For', help_text=(
        'A report for the customer leaves out internal notes and names. The customer sees it only after you publish it.'))
    branding = forms.ChoiceField(choices=CryptoReport.BRANDS, initial='msp', label='Branding')

    def __init__(self, *args, organization, for_customer, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['start'].help_text = 'The period applies to events, such as resolved findings. The inventory is always as of today.'
        if organization is None:
            _drop(self, ('location',))
        else:
            self.fields['location'].queryset = customer_locations(organization)
        if not for_customer:
            self.fields['audience'].choices = CryptoReport.AUDIENCES[:1]
        self.style()

    def clean(self):
        data = super().clean()
        if data.get('start') and data.get('end') and data['end'] < data['start']:
            self.add_error('end', 'The end is before the start.')
        return data


class TemplateForm(_Styled, forms.ModelForm):
    """The report builder: datasets, their columns and the number of rows."""
    class Meta:
        model = ReportTemplate
        fields = ('name', 'intro', 'disclaimer')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        chosen = {block['dataset']: block for block in self.instance.blocks}
        self.parts = []
        for key, found in DATASETS.items():
            block = chosen.get(key, {})
            names = (f'use_{key}', f'columns_{key}', f'limit_{key}')
            self.fields[names[0]] = forms.BooleanField(required=False, label=found.title, initial=bool(block))
            self.fields[names[1]] = forms.MultipleChoiceField(
                required=False, label='Columns', choices=[(c, c) for c in found.columns],
                initial=block.get('columns') or list(found.columns), widget=forms.CheckboxSelectMultiple)
            self.fields[names[2]] = forms.IntegerField(required=False, label='At most this many rows', min_value=1,
                                                       max_value=MAX_ROWS, initial=block.get('limit') or None)
            self.parts.append(names)
        for name in ('intro', 'disclaimer'):
            self.fields[name].widget.attrs['rows'] = 3
        self.style()

    @property
    def bound_parts(self):
        return [[self[name] for name in names] for names in self.parts]

    def _blocks(self):
        for key in DATASETS:
            if self.cleaned_data.get(f'use_{key}'):
                yield {'dataset': key, 'columns': self.cleaned_data.get(f'columns_{key}') or [],
                       'limit': self.cleaned_data.get(f'limit_{key}') or 0}

    def clean(self):
        data = super().clean()
        if not self.errors and not list(self._blocks()):
            raise forms.ValidationError('Choose at least one table.')
        return data

    def store(self, user):
        row = self.instance
        row.blocks, row.updated_by = list(self._blocks()), user
        row.version += 1 if row.pk else 0
        return self.save()


def _receivers(organization):
    """Staff who may read these reports, and the people of this customer who may see it in the portal."""
    from .portal import VIEW
    users = get_user_model().objects.filter(is_active=True).exclude(email='').filter(
        Q(is_superuser=True) | msp_staff_q() | Q(memberships__organization=organization)).distinct()
    if organization is None:
        return users.filter(pk__in=[u.pk for u in users if access.is_staff(u)])
    return users.filter(pk__in=[u.pk for u in users if access.has_perm(
        u, organization, 'crypto_view_findings' if access.is_staff(u) else VIEW)])


class ScheduleForm(_Styled, forms.ModelForm):
    source_key = forms.ChoiceField(label='Report')

    class Meta:
        model = ReportSchedule
        fields = ('source_key', 'every', 'next_on', 'audience', 'publish', 'recipients')
        help_texts = {'recipients': 'They get an e-mail with a link that needs a sign-in, if they can open the report then.'}
        widgets = {'next_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.organization, self.instance.owner = organization, user
        self.user = user
        own = ReportTemplate.objects.filter(Q(organization=None) | Q(organization=organization))
        self.fields['source_key'].choices = [
            *((f't{row.pk}', row.name) for row in own),
            *((r.key, f'{r.number}. {r.title}') for r in REPORTS.values()
              if not r.unavailable and (organization is None or not r.portfolio))]
        self.fields['next_on'].initial = timezone.localdate() + timedelta(days=1)
        self.fields['recipients'].queryset = _receivers(organization)
        self.fields['recipients'].label_from_instance = lambda user: user.get_full_name() or user.username
        self.style()

    def clean_next_on(self):
        if self.cleaned_data['next_on'] < timezone.localdate():
            raise forms.ValidationError('Choose today or later.')
        return self.cleaned_data['next_on']

    def _customer_error(self, data):
        org, key = self.instance.organization, data.get('source_key', '')
        if org is None or (key in REPORTS and not REPORTS[key].customer):
            return 'This report is for your own team only.'
        if data.get('publish') and not access.has_perm(self.user, org, 'crypto_publish_reports'):
            return 'Publishing needs its own permission.'
        return ''

    def clean(self):
        data = super().clean()
        error = self._customer_error(data) if data.get('audience') == 'customer' else ''
        if error:
            self.add_error('audience', error)
        if data.get('publish') and data.get('audience') != 'customer':
            self.add_error('publish', 'Only a report for the customer can be published.')
        return data


class RequestForm(_Styled, forms.ModelForm):
    with_costs = forms.BooleanField(required=False, label='Show prices of the plan')

    class Meta:
        model = CustomerRequest
        fields = ('kind', 'title', 'text', 'exception', 'plan', 'with_costs', 'due_on')
        labels = {'kind': 'What do you ask?', 'title': 'Title', 'exception': 'Exception', 'plan': 'Approved plan'}
        widgets = {'due_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
                   'text': forms.Textarea(attrs={'rows': 6})}
        help_texts = {'text': 'Write it in plain words. The customer reads exactly this.'}

    def __init__(self, *args, organization, costs, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['exception'].queryset = CryptoException.objects.filter(
            organization=organization, status=CryptoException.PENDING).select_related('finding')
        self.fields['exception'].label_from_instance = lambda row: f'{row.finding}, until {row.expires_on}'
        self.fields['plan'].queryset = MigrationPlan.objects.filter(organization=organization, status=MigrationPlan.APPROVED)
        if not costs:
            _drop(self, ('with_costs',))
        self.style()

    def clean(self):
        data = super().clean()
        for name in ('exception', 'plan'):
            if data.get('kind') == name and not data.get(name):
                self.add_error(name, 'Choose one.')
            elif data.get('kind') != name:
                data[name] = None
        return data


class SubscriptionForm(_Styled, forms.ModelForm):
    class Meta:
        model = AlertSubscription
        fields = ('organization', 'every', 'urgent_only', 'push')
        labels = {'organization': 'Customer'}

    def __init__(self, *args, ids, **kwargs):
        super().__init__(*args, **kwargs)
        rows = Organization.objects.filter(pk__in=ScopeSwitch.objects.filter(site_key=0, enabled=True).values('organization_id'))
        field = self.fields['organization']
        field.queryset = (rows if ids is None else rows.filter(pk__in=ids)).order_by('name')
        field.empty_label = 'Every customer I may see'
        self.style()

    def clean(self):
        data = super().clean()
        org = data.get('organization')
        twins = AlertSubscription.objects.filter(user=self.instance.user, org_key=org.pk if org else 0).exclude(pk=self.instance.pk)
        if not self.errors and twins.exists():
            self.add_error('organization', 'You already receive alerts for this. Change that entry instead.')
        return data


class RetentionForm(_Styled, forms.ModelForm):
    class Meta:
        model = CryptoSecuritySettings
        fields = ('cleanup_enabled', 'keep_snapshots_days', 'keep_findings_days', 'keep_reports_days', 'keep_imports_days')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.fields:
            if name.startswith('keep_'):
                self.fields[name].validators.extend([MinValueValidator(30), MaxValueValidator(3650)])
                self.fields[name].help_text = 'From 30 to 3650 days.'
        self.style()
