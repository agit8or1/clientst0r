"""Customer 360 section hand-off: Technology Standards (116.6).

``section_context(request, organization)`` is cheap: two count queries and no
rows. It returns ``{'standards_section': {...}}`` for
templates/customer360/_section_standards.html, or ``{'standards_section':
None}`` when the user may not see the customer's standards (not MSP staff,
the customer outside their reach, or no ``assets_view`` there) — the section
registry should then hide the section.
"""
from django.urls import reverse

SECTION_KEY = 'standards'
SECTION_LABEL = 'Technology Standards'
SECTION_ICON = 'fa-ruler-combined'


def visible(request, organization):
    from accounts.permission_utils import has_perm_for_org
    from core.tenancy import accessible_org_ids
    from psa.visibility import is_msp_staff
    if organization is None or not is_msp_staff(request.user):
        return False
    allowed = accessible_org_ids(request, perm='assets_view')
    if allowed is not None and organization.pk not in allowed:
        return False
    return has_perm_for_org(request.user, organization, 'assets_view')


def section_context(request, organization):
    from .models import TechnologyCategory, TechnologyStandard
    from .standards_views import can_edit_customer
    if not visible(request, organization):
        return {'standards_section': None}
    customer = set(TechnologyStandard.objects.filter(organization=organization, category__is_active=True)
                   .values_list('category_id', flat=True))
    defaults = set(TechnologyStandard.objects.filter(organization__isnull=True, category__is_active=True)
                   .values_list('category_id', flat=True))
    return {'standards_section': {
        'customer_count': len(customer),
        'default_count': len(defaults - customer),
        'covered_count': len(customer | defaults),
        'category_count': TechnologyCategory.objects.filter(is_active=True).count(),
        'url': reverse('customer360:customer_standards', args=[organization.pk]),
        'defaults_url': reverse('customer360:standards_defaults'),
        'can_edit': can_edit_customer(request.user, organization),
    }}
