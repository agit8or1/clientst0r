"""116.38 phone systems: access rules, vault references, E911 checks, the
customer-page section and the site-sheet block.

Access (every view, the section and the site sheet go through here):

* Customer 360 rules first (customer360.access): MSP staff only, the customer
  inside the user's reach. Customer users and customers outside reach get 404.
* Reading needs ``assets_view`` at the customer, changing needs
  ``assets_edit``: phone systems are customer documentation, like the
  locations, assets and vendor accounts they link to.
* Vault references show only the entry's title, and only to users the vault
  allows (vault.permissions.visible_passwords). No secret column is read.

Nothing here contacts a PBX or a carrier.
"""
from __future__ import annotations

from django.db.models import Count, Q
from django.http import Http404

from . import access
from core.client_ip import get_client_ip

VIEW_PERM = 'assets_view'
EDIT_PERM = 'assets_edit'

# vault.Password columns that carry no secret: the only ones read here.
PASSWORD_SAFE_FIELDS = ('id', 'title', 'organization_id', 'is_personal')

SECTION_ROWS = 10


# -- access ----------------------------------------------------------------------

def can_view(request, org) -> bool:
    return org is not None and access.can_view(request, org) and access.can_edit(request, org, VIEW_PERM)


def can_edit(request, org) -> bool:
    return can_view(request, org) and access.can_edit(request, org, EDIT_PERM)


def org_or_404(request, org_id):
    org = access.get_org_or_404(request, org_id)
    if not can_view(request, org):
        raise Http404('No such customer.')
    return org


def require_edit(request, org):
    access.require_edit(request, org, EDIT_PERM)


# -- vault references -----------------------------------------------------------------

def credential_choices(user, org):
    """Vault entries of `org` the user may see (non-secret columns only)."""
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(organization=org, is_personal=False)
    return visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).order_by('title')


def vault_reference(user, org, password_id):
    """None (no reference), {'restricted': True} (linked, not visible to this
    user) or {'restricted': False, 'pk', 'title'}. Never a username or secret."""
    if not password_id:
        return None
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(pk=password_id, organization=org, is_personal=False)
    row = visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).first()
    if row is None:
        return {'restricted': True}
    return {'restricted': False, 'pk': row.pk, 'title': row.title}


def vault_references(user, org, password_ids):
    """{password_id: reference} for many rows in one query."""
    ids = {i for i in password_ids if i}
    if not ids:
        return {}
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(pk__in=ids, organization=org, is_personal=False)
    visible = {p.pk: p.title for p in visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS)}
    return {i: ({'restricted': False, 'pk': i, 'title': visible[i]} if i in visible else {'restricted': True})
            for i in ids}


# -- E911 ----------------------------------------------------------------------------------

def missing_emergency_q():
    from .models import PhoneNumber
    # No address of its own and none from its phone system (also when it has no system).
    return (Q(archived=False, emergency_location__isnull=True,
              phone_system__default_emergency_location__isnull=True)
            & ~Q(number_type__in=PhoneNumber.NO_EMERGENCY_TYPES))


def numbers_missing_emergency(org):
    from .models import PhoneNumber
    return PhoneNumber.objects.filter(organization=org).filter(missing_emergency_q())


# -- audit -----------------------------------------------------------------------------------

def audit(request, action, org, object_type, obj, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action=action, organization=org, object_type=object_type,
        object_id=obj.pk, object_repr=str(obj)[:255], description=description,
        ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data={'event': f'customer360_{object_type}_{action}', **(extra or {})},
    )


# -- section ---------------------------------------------------------------------------------

def section_visible(request, org):
    """A permission check and at most one query."""
    if not can_view(request, org):
        return False
    if can_edit(request, org):
        return True
    from core.models import Organization
    return Organization.objects.filter(pk=org.pk).filter(
        Q(phone_systems__archived=False) | Q(phone_numbers__archived=False)
        | Q(phone_trunks__archived=False)).exists()


def section_context(request, org):
    if not can_view(request, org):
        return {}
    from .models import PhoneNumber, PhoneSystem, PhoneTrunk
    systems = list(PhoneSystem.objects.filter(organization=org, archived=False)
                   .select_related('vendor_account__vendor')
                   .annotate(location_count=Count('locations', distinct=True),
                             number_count=Count('numbers', filter=Q(numbers__archived=False), distinct=True))
                   .order_by('name')[:SECTION_ROWS + 1])
    main_numbers = list(PhoneNumber.objects.filter(organization=org, archived=False, number_type='main')
                        .select_related('emergency_location', 'phone_system__default_emergency_location')
                        .order_by('number')[:SECTION_ROWS])
    counts = PhoneNumber.objects.filter(organization=org, archived=False).aggregate(
        total=Count('id'), missing=Count('id', filter=missing_emergency_q()))
    return {
        'systems': systems[:SECTION_ROWS],
        'systems_more': len(systems) > SECTION_ROWS,
        'main_numbers': main_numbers,
        'number_count': counts['total'] or 0,
        'missing_emergency': counts['missing'] or 0,
        'trunk_count': PhoneTrunk.objects.filter(organization=org, archived=False).count(),
        'can_edit': can_edit(request, org),
    }


# -- site sheet (116.13) -------------------------------------------------------------------------

def site_phone(request, org, location):
    """Phone systems serving `location` (with their after-hours routing) and
    the main numbers that ring there or have it as emergency address.
    None when the user may not read phone records."""
    if not can_view(request, org):
        return None
    from .models import PhoneNumber, PhoneSystem
    systems = list(PhoneSystem.objects.filter(organization=org, archived=False, locations=location)
                   .only('id', 'organization_id', 'name', 'platform', 'after_hours_routing',
                         'business_hours_routing').order_by('name'))
    numbers = list(PhoneNumber.objects.filter(organization=org, archived=False, number_type='main')
                   .filter(Q(emergency_location=location) | Q(phone_system__in=[s.pk for s in systems])
                           | Q(emergency_location__isnull=True, phone_system__default_emergency_location=location))
                   .distinct().order_by('number'))
    return {'systems': systems, 'main_numbers': numbers}
