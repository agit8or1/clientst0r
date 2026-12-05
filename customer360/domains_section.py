"""Customer 360 section hand-off for domains (116.8).

``section_context(request, organization)`` is cheap: a handful of database
queries, no network, no discovery. It returns ``{'c360_domains': {...}}`` for
``templates/customer360/_section_domains.html``; ``visible`` is False when the
user may not see this customer's domains (customer users, other customers),
and the template then renders nothing.
"""
from django.db.models import Count, Q
from django.urls import reverse

PANEL_LIMIT = 5


def section_context(request, organization):
    from customer360.domain_access import can_edit, can_view
    if organization is None or not can_view(request, organization):
        return {'c360_domains': {'visible': False}}
    from customer360 import domain_findings as dfind
    from customer360.domain_views import badge, expiry_windows
    from customer360.models import CustomerDomain, DomainFinding

    domains = list(CustomerDomain.objects.filter(organization=organization, is_archived=False)
                   .select_related('domain_expiration', 'certificate_expiration')
                   .prefetch_related('website_monitors')
                   .annotate(open_findings=Count('findings', filter=Q(findings__status='open'))))
    rows = []
    dom_days, cert_days = expiry_windows()
    for d in domains:
        # Documented and linked dates only: the panel never reads observations
        # (the domain page shows discovered values with their timestamps).
        exp, src = dfind.effective_domain_expiry(d, obs_map={})
        cert, csrc, _ = dfind.effective_cert_expiry(d, obs_map={})
        rows.append({'domain': d, 'domain_badge': badge(exp, src, dom_days), 'cert_badge': badge(cert, csrc, cert_days),
                     'url': reverse('customer360:domain_detail', args=[d.pk])})
    order = {'expired': 0, 'soon': 1, 'ok': 2, 'unknown': 3}
    rows.sort(key=lambda r: (min(order[r['domain_badge']['state']], order[r['cert_badge']['state']]),
                             -r['domain'].open_findings, r['domain'].name))
    findings = dict(DomainFinding.objects.filter(organization=organization, status='open',
                                                 domain__is_archived=False)
                    .values_list('severity').annotate(n=Count('id')))
    attention = sum(1 for r in rows if 'expired' in (r['domain_badge']['state'], r['cert_badge']['state'])
                    or 'soon' in (r['domain_badge']['state'], r['cert_badge']['state']))
    # 116.37: hostnames and hosting services (two queries, no lookups).
    from customer360.hostnames import renewal_badge
    from customer360.models import CustomerHostname, HostingService
    hostname_count = CustomerHostname.objects.filter(organization=organization, is_archived=False).count()
    hosting = [{'service': s, 'renewal_badge': renewal_badge(s, dom_days),
                'url': reverse('customer360:hosting_detail', args=[s.pk])}
               for s in HostingService.objects.filter(organization=organization, is_archived=False)
               .only('id', 'name', 'service_type', 'renewal_date').order_by('name')]
    hosting_attention = sum(1 for h in hosting if h['renewal_badge']['state'] in ('expired', 'soon'))
    hosting.sort(key=lambda h: (order[h['renewal_badge']['state']], h['service'].name))
    return {'c360_domains': {
        'visible': True,
        'hostname_count': hostname_count,
        'hostnames_url': reverse('customer360:hostname_list', args=[organization.pk]),
        'hosting_count': len(hosting),
        'hosting_rows': hosting[:PANEL_LIMIT],
        'hosting_expiring': hosting_attention,
        'hosting_url': reverse('customer360:hosting_list', args=[organization.pk]),
        'count': len(rows),
        'rows': rows[:PANEL_LIMIT],
        'expiring': attention,
        'findings_critical': findings.get('critical', 0),
        'findings_warning': findings.get('warning', 0),
        'list_url': reverse('customer360:domain_list', args=[organization.pk]),
        'create_url': reverse('customer360:domain_create', args=[organization.pk]),
        'can_edit': can_edit(request, organization),
    }}
