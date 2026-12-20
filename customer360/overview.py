"""Customer overview profile (116.3) and contact roles (116.4): what the two
sections show. Everything counted here is read from its own module at
render time — assets, locations, services, technician preferences, holidays
— and nothing is copied into Customer 360 tables.
"""
from __future__ import annotations


from django.db.models import Count, Q
from django.urls import reverse

from . import access
from django.utils import timezone

WORKSTATION_TYPES = ('desktop', 'laptop', 'workstation', 'thin_client')
SERVER_TYPES = ('server',)
CRITICAL_LEVELS = ('critical', 'high')
CONTACT_LIMIT = 200
HOLIDAY_LIMIT = 8


# -- visibility (cheap: runs on every customer page) ---------------------------

def profile_visible(request, org):
    if not access.can_view(request, org):
        return False
    if access.can_edit(request, org):
        return True
    from .models import CustomerProfile, CustomerTerm
    return (CustomerProfile.objects.filter(organization=org).exists()
            or CustomerTerm.objects.filter(organization=org).exists())


def roles_visible(request, org):
    if not access.can_view(request, org):
        return False
    from .models import ContactRole
    if access.can_edit(request, org):
        from assets.models import Contact
        return Contact.objects.filter(organization=org).exists()
    return ContactRole.objects.filter(organization=org).exists()


# -- overview --------------------------------------------------------------------

def computed_counts(org):
    """Workstations, servers and locations of this customer (its own records,
    not its branches'), counted now."""
    from assets.models import Asset
    from locations.models import Location
    assets = Asset.objects.filter(organization=org).aggregate(
        workstations=Count('id', filter=Q(asset_type__in=WORKSTATION_TYPES)),
        servers=Count('id', filter=Q(asset_type__in=SERVER_TYPES)))
    locations = (Location.objects.filter(Q(organization=org) | Q(associated_organizations=org))
                 .exclude(status='closed').values('pk').distinct().count())
    return {'workstations': assets['workstations'] or 0, 'servers': assets['servers'] or 0,
            'locations': locations}


def critical_services(org):
    from assets.models import Service
    rank = {'critical': 0, 'high': 1}
    rows = list(Service.objects.filter(organization=org, criticality__in=CRITICAL_LEVELS))
    return sorted(rows, key=lambda s: (rank.get(s.criticality, 9), s.name.lower()))


def assigned_technicians(org):
    """psa.CustomerTechnicianPreference rows: preferred first, then avoided."""
    from psa.models import CustomerTechnicianPreference as P
    rows = list(P.objects.filter(organization=org).select_related('technician'))
    return sorted(rows, key=lambda p: (p.kind != P.KIND_PREFERRED,
                                       (p.technician.get_full_name() or p.technician.username).lower()))


def business_hours(org, today=None):
    """What exists today: there is no customer-specific business-hours
    calendar, so the customer's own hours are reported as not configured.
    The MSP's support hours (ticket routing settings, install-wide) are
    shown when an administrator has saved them, and the customer's holidays
    (resourcing.Holiday, customer-specific and install-wide) when any exist."""
    today = today or timezone.localdate()
    out = {'customer_hours': None, 'msp_hours': None, 'holidays': []}
    try:
        from psa.routing.models import RoutingSettings
        row = RoutingSettings.objects.filter(pk=1).first()
    except Exception:  # noqa: BLE001
        row = None
    if row is not None:
        names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        days = row.business_days if isinstance(row.business_days, list) else []
        out['msp_hours'] = {
            'days': ', '.join(names[d] for d in sorted(days) if isinstance(d, int) and 0 <= d <= 6),
            'start': row.business_start, 'end': row.business_end,
            'timezone': row.business_timezone or 'server time zone',
        }
    try:
        from resourcing.models import Holiday
        rows = Holiday.objects.filter(Q(organization=org) | Q(organization__isnull=True), calendar__isnull=True)
        upcoming = []
        for h in rows:
            when = h.date
            if h.is_recurring_yearly:
                try:
                    when = h.date.replace(year=today.year)
                    if when < today:
                        when = h.date.replace(year=today.year + 1)
                except ValueError:   # 29 February
                    continue
            if when >= today:
                upcoming.append({'name': h.name, 'date': when, 'recurring': h.is_recurring_yearly,
                                 'customer_specific': h.organization_id is not None})
        out['holidays'] = sorted(upcoming, key=lambda r: r['date'])[:HOLIDAY_LIMIT]
    except Exception:  # noqa: BLE001 — resourcing is optional
        pass
    return out


def roles_summary(org):
    """[(role key, label, [contacts])] for every role, in the fixed order."""
    from .models import ContactRole
    by_role = {}
    for r in ContactRole.objects.filter(organization=org).select_related('contact'):
        by_role.setdefault(r.role, []).append(r.contact)
    return [(k, label, by_role.get(k, [])) for k, label in ContactRole.ROLE_CHOICES]


def inline_profile_fields(org, profile):
    """One small form per simple profile field for in-place editing (116.27);
    the caller shows them only to users who may edit this customer."""
    from .forms import CustomerProfileForm
    from .views import INLINE_PROFILE_FIELDS, _field_value
    form = CustomerProfileForm(instance=profile, auto_id='c360i_%s')
    url = reverse('customer360:profile_field', args=[org.pk])
    out = {}
    for name in INLINE_PROFILE_FIELDS:
        bf = form[name]
        bf.field.widget.attrs['class'] = bf.field.widget.attrs.get('class', '').replace('form-control', 'form-control form-control-sm').replace('form-select', 'form-select form-select-sm')
        out[name] = {'name': name, 'label': bf.label, 'field': bf, 'url': url,
                     'expected': _field_value(profile, name)}
    return out


def profile_context(request, org):
    from .models import CustomerProfile, CustomerTerm
    from .verification import verification_for
    profile = CustomerProfile.objects.filter(organization=org).select_related('account_manager').first()
    can_edit = access.can_edit(request, org)
    return {
        'profile': profile,
        'verification': verification_for(profile) if profile is not None else None,
        'terms': list(CustomerTerm.objects.filter(organization=org)),
        'counts': computed_counts(org),
        'critical_services': critical_services(org),
        'technicians': assigned_technicians(org),
        'hours': business_hours(org),
        'roles': [r for r in roles_summary(org) if r[2]],
        'can_edit': can_edit,
        'inline': inline_profile_fields(org, profile) if can_edit and profile is not None else {},
        'edit_url': reverse('customer360:profile_edit', args=[org.pk]) if can_edit else '',
        'term_add_url': reverse('customer360:term_add', args=[org.pk]) if can_edit else '',
        'return_to': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=profile',
    }


# -- contact roles ------------------------------------------------------------------

def roles_context(request, org):
    from assets.models import Contact
    from .models import ContactPreference, ContactRole
    from .verification import verifications_for
    contacts = list(Contact.objects.filter(organization=org).order_by('last_name', 'first_name')[:CONTACT_LIMIT])
    total = Contact.objects.filter(organization=org).count() if len(contacts) == CONTACT_LIMIT else len(contacts)
    roles = list(ContactRole.objects.filter(organization=org).select_related('contact'))
    verif = verifications_for(roles)
    labels = dict(ContactRole.ROLE_CHOICES)
    per_contact = {}
    for r in roles:
        per_contact.setdefault(r.contact_id, []).append({'key': r.role, 'label': labels[r.role],
                                                         'v': verif.get(r.pk)})
    prefs = {p.contact_id: p for p in ContactPreference.objects.filter(organization=org)}
    can_edit = access.can_edit(request, org)
    rows = []
    for c in contacts:
        rows.append({'contact': c, 'roles': sorted(per_contact.get(c.pk, []), key=lambda x: x['label']),
                     'preference': prefs.get(c.pk),
                     'edit_url': reverse('customer360:contact_roles', args=[org.pk, c.pk]) if can_edit else ''})
    by_role = []
    for key, label in ContactRole.ROLE_CHOICES:
        holders = [{'contact': r.contact, 'v': verif.get(r.pk)} for r in roles if r.role == key]
        by_role.append({'key': key, 'label': label,
                        'holders': sorted(holders, key=lambda h: (h['contact'].last_name, h['contact'].first_name))})
    return {
        'rows': rows, 'total': total, 'shown': len(rows), 'by_role': by_role,
        'can_edit': can_edit,
        'return_to': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=roles',
    }
