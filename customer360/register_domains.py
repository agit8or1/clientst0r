"""Domains & DNS section on the customer page (116.8 / 116.9)."""
from .sections import register_section


def _visible(request, org):
    from . import domain_access
    if not domain_access.can_view(request, org):
        return False
    if domain_access.can_edit(request, org):
        return True
    from django.db.models import Q
    from core.models import Organization
    # Domains, hostnames or hosting services (116.37) — one query.
    return Organization.objects.filter(pk=org.pk).filter(
        Q(c360_domains__isnull=False) | Q(c360_hostnames__isnull=False)
        | Q(c360_hosting_services__isnull=False)).exists()


def _context(request, org):
    from .domains_section import section_context
    return section_context(request, org)


register_section('domains', 'Domains & DNS', 'fa-globe', 'customer360/_section_domains.html', order=75,
                 visible=_visible, context=_context, group='environment')
