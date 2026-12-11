"""Domains & DNS section on the customer page (116.8 / 116.9), and domains as
verifiable records (116.41).

Verifying a domain needs the domain register's own rule: Customer 360 view of
the customer plus ``monitoring_edit`` (the verify view's checks), and
``domain_access.can_edit`` for the record (monitoring scope of the customer).
"""
from .sections import register_section
from .verification import register_verifiable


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


def _may_edit_domain(request, domain):
    from . import domain_access
    return domain_access.can_edit(request, domain.organization)


def _register():
    from . import domain_access
    from .models import CustomerDomain
    register_verifiable(CustomerDomain, lambda d: d.organization, 'Domain', edit_perm=domain_access.EDIT_PERM,
                        default_frequency_days=365, object_check=_may_edit_domain)


_register()
