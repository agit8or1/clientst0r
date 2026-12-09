"""116.28: the Customer 360 record types that can be written outside their own
pages — REST API writes, CSV import and bulk edit.

Every write goes through the record's own web form class (the same
validation, customer scoping of related records and vault rules as its page)
and needs the record's own edit permission at the customer. Records saved here
are recorded, protected and announced by customer360.history like any other
change.

    get(segment)                       a RecordType or None
    writable()                         all of them
    form_for(rt, org, user, instance=None, data=None)
    instance_data(form)                POST-like data reproducing a bound record
    save(rt, form, org, user)          the saved record
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field  # noqa: F401
from typing import Callable, Optional

from django import forms


@dataclass(frozen=True)
class RecordType:
    segment: str
    label: str
    model_path: str                      # "module:Class"
    form_path: str                       # "module:Class"
    edit_perm: str
    view_perms: tuple
    dup_fields: tuple                    # import duplicate detection (case-insensitive)
    archive_field: str = ''
    org_field: str = 'organization'
    form_takes_user: bool = True
    title_field: str = ''
    dup_lookup: Optional[Callable] = None
    exclude_fields: tuple = field(default=())

    @property
    def model(self):
        mod, name = self.model_path.split(':')
        return getattr(importlib.import_module(mod), name)

    @property
    def form_class(self):
        mod, name = self.form_path.split(':')
        return getattr(importlib.import_module(mod), name)

    def queryset(self, org):
        return self.model._default_manager.filter(**{f'{self.org_field}_id': org.pk})


def _entry_dup(org, data):
    """A product already on the customer's standard for that category — or,
    when the customer still follows the install default, on the default (it is
    copied when the customer's own standard is started)."""
    from .models import StandardEntry, TechnologyStandard
    cat = data.get('category')
    if cat in (None, '') or not str(cat).isdigit():
        return None
    std = (TechnologyStandard.objects.filter(organization=org, category_id=int(cat)).first()
           or TechnologyStandard.objects.filter(organization__isnull=True, category_id=int(cat)).first())
    if std is None:
        return None
    qs = StandardEntry.objects.filter(standard=std, kind=data.get('kind') or '',
                                      manufacturer_name__iexact=(data.get('manufacturer_name') or '').strip(),
                                      product_name__iexact=(data.get('product_name') or '').strip())
    hit = qs.first()
    if hit is not None and std.organization_id is None:
        return _InheritedEntry(hit)
    return hit


class _InheritedEntry:
    """An install-default entry reported as the duplicate (no customer id)."""
    def __init__(self, entry):
        self.entry = entry
        self.pk = None


def _app_dup(rt, org, data):
    from .models import BusinessApplication
    name = (data.get('name') or '').strip()
    if not name:
        return None
    return BusinessApplication.objects.filter(service__organization=org, service__name__iexact=name).first()


_TYPES = (
    RecordType('domains', 'Domains', 'customer360.models:CustomerDomain', 'customer360.domain_forms:CustomerDomainForm',
               'monitoring_edit', ('monitoring_view',), ('name',), archive_field='is_archived', title_field='name'),
    RecordType('hostnames', 'Host names', 'customer360.models:CustomerHostname',
               'customer360.hosting_forms:HostnameForm', 'monitoring_edit', ('monitoring_view',), ('fqdn',),
               archive_field='is_archived', title_field='fqdn'),
    RecordType('hosting-services', 'Hosting services', 'customer360.models:HostingService',
               'customer360.hosting_forms:HostingServiceForm', 'monitoring_edit', ('monitoring_view',), ('name',),
               archive_field='is_archived', title_field='name'),
    RecordType('vendor-accounts', 'Vendor accounts', 'customer360.models:CustomerVendorAccount',
               'customer360.forms_vendors:CustomerVendorAccountForm', 'assets_edit', ('assets_view',),
               ('vendor', 'account_number'), archive_field='archived', title_field='account_number'),
    RecordType('cloud-services', 'Cloud services', 'customer360.models:CloudService',
               'customer360.forms_cloud:CloudServiceForm', 'assets_edit', ('assets_view',), ('platform', 'name'),
               archive_field='archived', title_field='name'),
    RecordType('business-applications', 'Applications', 'customer360.models:BusinessApplication',
               'customer360.forms_cloud:BusinessApplicationForm', 'assets_edit', ('assets_view',), ('name',),
               archive_field='archived', org_field='service__organization', dup_lookup=_app_dup),
    RecordType('phone-systems', 'Phone systems', 'customer360.models:PhoneSystem',
               'customer360.forms_phone:PhoneSystemForm', 'assets_edit', ('assets_view',), ('name',),
               archive_field='archived', title_field='name'),
    RecordType('phone-numbers', 'Phone numbers', 'customer360.models:PhoneNumber',
               'customer360.forms_phone:PhoneNumberForm', 'assets_edit', ('assets_view',), ('number',),
               archive_field='archived', title_field='number'),
    RecordType('phone-trunks', 'Phone trunks', 'customer360.models:PhoneTrunk',
               'customer360.forms_phone:PhoneTrunkForm', 'assets_edit', ('assets_view',), ('name',),
               archive_field='archived', title_field='name'),
    RecordType('roadmap-items', 'Roadmap items', 'customer360.models:TechnologyRoadmapItem',
               'customer360.forms_finance:RoadmapItemForm', 'assets_edit', ('assets_view',), ('title',),
               archive_field='archived', form_takes_user=False, title_field='title'),
    RecordType('contact-roles', 'Contact roles', 'customer360.models:ContactRole',
               'customer360.record_types:ContactRoleRecordForm', 'assets_edit', ('assets_view',),
               ('contact', 'role'), title_field='role'),
    RecordType('locations', 'Location facilities', 'customer360.models:LocationFacility',
               'customer360.record_types:LocationFacilityRecordForm', 'assets_edit', ('assets_view',),
               ('location',)),
    # Profile (116.3): one per customer, so any existing profile is the duplicate.
    RecordType('profiles', 'Customer profile', 'customer360.models:CustomerProfile',
               'customer360.record_forms:ProfileRecordForm', 'assets_edit', ('assets_view',), ()),
    # Security (116.17): policy and documented state, one control per area.
    # Verified compliance keeps its own evidence form on the web page.
    RecordType('security-controls', 'Security controls', 'customer360.models:SecurityControl',
               'customer360.record_forms:SecurityControlRecordForm', 'assets_edit',
               ('assets_view', 'security_alerts_view'), ('area',)),
    # Backup & DR (116.18): the backup module's own flags.
    RecordType('backup-plans', 'Backup plans', 'customer360.models:BackupPlan',
               'customer360.secbak_forms:BackupPlanForm', 'manage_backup_integrations',
               ('view_backup_status',), ('name',), form_takes_user=False, title_field='name'),
    RecordType('dr-plans', 'Disaster recovery plans', 'customer360.models:DisasterRecoveryPlan',
               'customer360.secbak_forms:DisasterRecoveryPlanForm', 'manage_backup_integrations',
               ('view_backup_status',), ('name',), form_takes_user=False, title_field='name'),
    # Physical security (116.39).
    RecordType('access-control-systems', 'Access control systems', 'customer360.models:AccessControlSystem',
               'customer360.forms_physical_security:AccessControlSystemForm', 'assets_edit', ('assets_view',),
               ('name',), title_field='name'),
    RecordType('access-doors', 'Doors', 'customer360.models:AccessDoor',
               'customer360.forms_physical_security:AccessDoorForm', 'assets_edit', ('assets_view',),
               ('system', 'name'), title_field='name'),
    RecordType('video-systems', 'Video surveillance systems', 'customer360.models:VideoSurveillanceSystem',
               'customer360.forms_physical_security:VideoSurveillanceSystemForm', 'assets_edit', ('assets_view',),
               ('name',), title_field='name'),
    RecordType('cameras', 'Cameras', 'customer360.models:Camera', 'customer360.forms_physical_security:CameraForm',
               'assets_edit', ('assets_view',), ('system', 'name'), title_field='name'),
    RecordType('alarm-systems', 'Intrusion alarm systems', 'customer360.models:IntrusionAlarmSystem',
               'customer360.forms_physical_security:IntrusionAlarmSystemForm', 'assets_edit', ('assets_view',),
               ('name',), title_field='name'),
    # Technology standards (116.6): the customer's own standard per category and
    # its product list. Install defaults are not customer records and stay on
    # their own administration page.
    RecordType('standards', 'Technology standards', 'customer360.models:TechnologyStandard',
               'customer360.record_forms:StandardRecordForm', 'assets_edit', ('assets_view',), ('category',)),
    RecordType('standard-entries', 'Standard products', 'customer360.models:StandardEntry',
               'customer360.record_forms:StandardEntryRecordForm', 'assets_edit', ('assets_view',),
               ('category', 'kind', 'manufacturer_name', 'product_name'), org_field='standard__organization',
               dup_lookup=lambda rt, org, data: _entry_dup(org, data)),
)
_BY_SEGMENT = {rt.segment: rt for rt in _TYPES}


def get(segment) -> Optional[RecordType]:
    return _BY_SEGMENT.get(segment)


def writable():
    return list(_TYPES)


def for_model(model) -> Optional[RecordType]:
    for rt in _TYPES:
        if rt.model is model:
            return rt
    return None


# -- forms for records without a single-record form of their own ------------------------

class ContactRoleRecordForm(forms.ModelForm):
    """One contact role (the page edits all roles of a contact at once)."""

    class Meta:
        from .models import ContactRole
        model = ContactRole
        fields = ['contact', 'role']

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Contact
        self.organization = organization
        self.fields['contact'].queryset = Contact.objects.filter(organization=organization)

    def clean(self):
        cleaned = super().clean()
        from .models import ContactRole
        contact, role = cleaned.get('contact'), cleaned.get('role')
        if contact and role:
            clash = ContactRole.objects.filter(contact=contact, role=role)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise forms.ValidationError('This contact already has that role.')
        return cleaned


def _build_location_form():
    from .forms_sites import LocationFacilityForm
    from .models import LocationFacility

    class LocationFacilityRecordForm(LocationFacilityForm):
        """The site sheet form plus the location it describes."""
        class Meta(LocationFacilityForm.Meta):
            model = LocationFacility
            fields = ['location'] + list(LocationFacilityForm.Meta.fields)

        def clean_location(self):
            loc = self.cleaned_data.get('location')
            if loc is not None:
                clash = LocationFacility.objects.filter(organization=self.organization, location=loc)
                if self.instance.pk:
                    clash = clash.exclude(pk=self.instance.pk)
                if clash.exists():
                    raise forms.ValidationError('This location already has a site sheet.')
            return loc

    return LocationFacilityRecordForm


def __getattr__(name):
    if name == 'LocationFacilityRecordForm':
        cls = _build_location_form()
        globals()[name] = cls
        return cls
    raise AttributeError(name)


# -- form plumbing ----------------------------------------------------------------------

def form_for(rt, org, user, instance=None, data=None):
    kwargs = {'organization': org}
    if rt.form_takes_user:
        kwargs['user'] = user
    if instance is not None:
        kwargs['instance'] = instance
    return rt.form_class(data, **kwargs)


def _plain(value):
    if isinstance(value, (list, tuple, set)) or hasattr(value, 'all'):
        items = value.all() if hasattr(value, 'all') else value
        return [getattr(v, 'pk', v) for v in items]
    return getattr(value, 'pk', value)


def instance_data(form):
    """POST-like data holding the record's current values for every field of
    the (unbound) form, so a partial change validates like the full form."""
    data = {}
    for name, f in form.fields.items():
        value = form.initial.get(name, f.initial)
        if callable(value):
            value = value()
        value = _plain(value)
        if isinstance(f, forms.JSONField):
            import json
            value = '' if value is None else json.dumps(value)
        if value is None:
            value = [] if isinstance(f, forms.MultipleChoiceField) else ''
        data[name] = value
    return data


def defaults_data(rt, org, user):
    """POST-like data holding a new record's default values (choices with a
    model default, booleans that default to on...), the base of a create."""
    return instance_data(form_for(rt, org, user, instance=rt.model()))


TRUE_WORDS = {'1', 'true', 'yes', 'y', 'on', 'x'}


def coerce(form, name, value):
    """A CSV / JSON value as the form field expects it."""
    f = form.fields[name]
    if isinstance(f, forms.JSONField):
        import json
        return value if isinstance(value, str) else json.dumps(value)
    if isinstance(f, forms.BooleanField) or isinstance(f, forms.NullBooleanField):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in TRUE_WORDS
    if isinstance(f, forms.ModelMultipleChoiceField):
        if isinstance(value, str):
            value = [v.strip() for v in value.replace(';', ',').split(',') if v.strip()]
        return [resolve_choice(f, v) for v in (value or [])]
    if isinstance(f, forms.ModelChoiceField):
        return resolve_choice(f, value)
    if isinstance(f, forms.MultipleChoiceField) and isinstance(value, str):
        return [v.strip() for v in value.replace(';', ',').split(',') if v.strip()]
    if isinstance(f, forms.ChoiceField) and isinstance(value, str):
        wanted = value.strip()
        for key, label in f.choices:
            if wanted.lower() in (str(key).lower(), str(label).lower()):
                return key
        return wanted
    return value


NAME_FIELDS = ('name', 'title', 'fqdn', 'number', 'account_number', 'email', 'slug')


def resolve_choice(f, value):
    """A related record named by id or by name (only within the field's own
    queryset, which the form limits to this customer)."""
    if value in (None, ''):
        return ''
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        return int(value)
    text = str(value).strip()
    qs = f.queryset
    model = qs.model
    names = {fl.name for fl in model._meta.get_fields()}
    for attr in NAME_FIELDS:
        if attr in names:
            hits = list(qs.filter(**{f'{attr}__iexact': text}).values_list('pk', flat=True)[:2])
            if len(hits) == 1:
                return hits[0]
    if {'first_name', 'last_name'} <= names and ' ' in text:
        first, last = text.split(' ', 1)
        hits = list(qs.filter(first_name__iexact=first, last_name__iexact=last).values_list('pk', flat=True)[:2])
        if len(hits) == 1:
            return hits[0]
    return text  # left for the form to reject as an invalid choice


def importable_fields(form):
    """Form fields a CSV may fill: everything except vault references (a CSV
    never carries or names a credential)."""
    out = []
    for name, f in form.fields.items():
        qs = getattr(f, 'queryset', None)
        if qs is not None and qs.model._meta.label_lower == 'vault.password':
            continue
        out.append(name)
    return out


def bulk_fields(form):
    """Simple fields offered by bulk edit: yes/no, choices, dates, numbers and
    short text — not related records, long text or vault references."""
    out = []
    for name, f in form.fields.items():
        if isinstance(f, (forms.ModelChoiceField, forms.ModelMultipleChoiceField, forms.MultipleChoiceField)):
            continue
        if isinstance(f.widget, forms.Textarea):
            continue
        out.append((name, str(f.label or name.replace('_', ' ').capitalize())))
    return out


def save(rt, form, org, user):
    if hasattr(form, 'save_application'):
        from django.db import transaction
        with transaction.atomic():
            return form.save_application(user)
    obj = form.save(commit=False)
    if rt.org_field == 'organization' and not getattr(obj, 'organization_id', None):
        obj.organization = org
    if obj.pk is None and hasattr(obj, 'created_by_id'):
        obj.created_by = user
    if hasattr(obj, 'updated_by_id'):
        obj.updated_by = user
    obj.save()
    form.save_m2m()
    return obj


def archive(rt, obj, user, archived=True):
    from django.utils import timezone
    if not rt.archive_field:
        raise ValueError(f'{rt.label} cannot be archived.')
    setattr(obj, rt.archive_field, archived)
    fields = [rt.archive_field]
    if hasattr(obj, 'archived_at'):
        obj.archived_at = timezone.now() if archived else None
        fields.append('archived_at')
    if hasattr(obj, 'archived_by_id'):
        obj.archived_by = user if archived else None
        fields.append('archived_by')
    if hasattr(obj, 'updated_by_id'):
        obj.updated_by = user
        fields.append('updated_by')
    if hasattr(obj, 'updated_at'):
        fields.append('updated_at')
    obj.save(update_fields=fields)
    return obj


def title_of(rt, obj):
    if rt.segment == 'business-applications':
        return obj.service.name
    return str(obj)
