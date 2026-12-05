"""Hostnames (FQDNs) and hosting services (116.37): verifiable records.

They are shown in the Domains & DNS section (register_domains); verifying
needs the domain register's edit permission (``monitoring_edit``).
"""
from .verification import register_verifiable


def _register():
    from .models import CustomerHostname, HostingService
    register_verifiable(CustomerHostname, lambda h: h.organization, 'Host name',
                        edit_perm='monitoring_edit', default_frequency_days=365)
    register_verifiable(HostingService, lambda s: s.organization, 'Hosting service',
                        edit_perm='monitoring_edit', default_frequency_days=180)


_register()
