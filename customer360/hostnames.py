"""116.37 hostnames (FQDNs) and hosting services: shared helpers.

* ``matching_domain(org, fqdn)`` — the customer's registered domain a host
  name sits under (longest match wins: shop.example.com before example.com).
* ``monitors_by_host(org)`` — the customer's existing website monitors keyed by
  the host name of their URL, read in one query. A hostname shows the monitor's
  status and certificate expiry instead of running checks of its own.
* ``tls_badge`` / ``renewal_badge`` — the same badges, states and warning
  windows as the domain register (customer360.domain_views.badge /
  expiry_windows).
* ``check_hostname`` — the opt-in "Check" action: A, AAAA and CNAME through the
  bounded resolver of 116.9 (customer360.domain_discovery.DnsClient / Budget).
  Only from an explicit POST, never while a page renders; the result is a dated
  HostnameObservation beside the documented "points to", never over it.
"""
from urllib.parse import urlsplit

from django.utils import timezone

KEEP_OBSERVATIONS = 20
CHECK_COOLDOWN = 60
RECORD_TYPES = ('A', 'AAAA', 'CNAME')


def covers(domain_name, host):
    return bool(host) and (host == domain_name or host.endswith('.' + domain_name))


def matching_domain(org, fqdn):
    from customer360.models import CustomerDomain
    best = None
    for d in CustomerDomain.objects.filter(organization=org, is_archived=False).only('id', 'name'):
        if covers(d.name, fqdn) and (best is None or len(d.name) > len(best.name)):
            best = d
    return best


def url_host(url):
    try:
        return (urlsplit(url or '').hostname or '').lower().rstrip('.')
    except ValueError:
        return ''


def monitors_by_host(org, hosts=None):
    """{host: [WebsiteMonitor]} for the customer's monitors (one query)."""
    from monitoring.models import WebsiteMonitor
    out = {}
    wanted = set(hosts) if hosts is not None else None
    for m in WebsiteMonitor.objects.filter(organization=org).order_by('name'):
        h = url_host(m.url)
        if h and (wanted is None or h in wanted):
            out.setdefault(h, []).append(m)
    return out


def effective_tls_expiry(hostname, monitors):
    """(datetime, source): a website monitor's live reading first, then the
    documented date."""
    from customer360.domain_findings import _aware
    for m in monitors or []:
        if m.ssl_expires_at:
            return m.ssl_expires_at, 'monitor'
    if hostname.tls_expires_on:
        return _aware(hostname.tls_expires_on), 'documented'
    return None, ''


def tls_badge(hostname, monitors, cert_days):
    from customer360.domain_views import badge
    when, source = effective_tls_expiry(hostname, monitors)
    return badge(when, source, cert_days)


def renewal_badge(service, soon_days):
    from customer360.domain_findings import _aware
    from customer360.domain_views import badge
    if not service.renewal_date:
        return badge(None)
    return badge(_aware(service.renewal_date), 'documented', soon_days)


def renewal_label(service):
    label = f'{service.name} hosting renewal'
    if service.vendor_account_id and service.vendor_account:
        label = f'{service.name} hosting renewal ({service.vendor_account.vendor.name})'
    return label[:255]


def sync_renewal(service):
    """Keep exactly one monitoring.Expiration row (type "contract") for a
    hosting service that is not archived and has a renewal date; remove it
    otherwise. The Expirations page, dashboard panel and expiry e-mails
    (monitoring.expiry_notifications.check_hosting_renewals) read it, under the
    service's own warning window. Changing the date re-arms the e-mail through
    the notification key (it contains the expiry)."""
    from datetime import datetime, time
    from django.urls import reverse
    from django.utils import timezone
    from monitoring.models import Expiration

    current = Expiration.objects.filter(pk=service.expiration_id).first() if service.expiration_id else None
    if not (service.renewal_date and not service.is_archived):
        if current is not None:
            current.delete()
        if service.expiration_id:
            service.expiration = None
            type(service).objects.filter(pk=service.pk).update(expiration=None)
        return None

    path = reverse('customer360:hosting_detail', args=[service.pk])
    values = {
        'organization_id': service.organization_id,
        'name': renewal_label(service),
        'expiration_type': 'contract',
        'expires_at': timezone.make_aware(datetime.combine(service.renewal_date, time.min)),
        'warning_days': service.renewal_notice_days,
        'auto_renew': bool(service.auto_renew),
        'notes': f'Hosting service from Customer 360 ({path}). Edit the hosting service to change it.',
    }
    if current is None:
        current = Expiration.objects.create(**values)
        service.expiration = current
        type(service).objects.filter(pk=service.pk).update(expiration=current)
    else:
        changed = [k for k, v in values.items() if getattr(current, k) != v]
        if changed:
            for k in changed:
                setattr(current, k, values[k])
            current.save(update_fields=changed + ['updated_at'])
    return current


# -- discovery (opt-in "Check") ---------------------------------------------------------

def _clean(records):
    return sorted({r.rstrip('.').lower() for r in records or []})


def check_hostname(hostname, *, budget_seconds=None, triggered_by='check_now', dns_client=None):
    """Resolve A / AAAA / CNAME once and store one HostnameObservation."""
    from customer360 import domain_discovery as dd
    from customer360.models import HostnameObservation

    budget = dd.Budget(dd.CHECK_NOW_BUDGET if budget_seconds is None else budget_seconds)
    parsed, errors, status = {}, [], 'ok'
    try:
        client = dns_client or dd.DnsClient(budget)
        for rdtype in RECORD_TYPES:
            answer = client.query(hostname.fqdn, rdtype)
            if answer['records'] is None:
                errors.append(f'{rdtype}: {answer.get("error") or "no answer"}')
                parsed[rdtype.lower()] = None
            else:
                parsed[rdtype.lower()] = _clean(answer['records'])
                if answer.get('rcode') == 'NXDOMAIN':
                    parsed['nxdomain'] = True
        if errors:
            status = 'failed' if len(errors) == len(RECORD_TYPES) else 'ok'
    except dd.LibraryMissing as e:
        status, errors = 'unavailable', [str(e)]
    except dd.BudgetExhausted as e:
        status, errors = 'unavailable', [str(e)]
    now = timezone.now()
    obs = HostnameObservation.objects.create(
        hostname=hostname, status=status, observed_at=now, parsed=parsed,
        error='; '.join(errors)[:500], triggered_by=triggered_by)
    type(hostname).objects.filter(pk=hostname.pk).update(last_check_at=now)
    hostname.last_check_at = now
    keep = list(HostnameObservation.objects.filter(hostname=hostname)
                .order_by('-observed_at', '-id').values_list('pk', flat=True)[:KEEP_OBSERVATIONS])
    HostnameObservation.objects.filter(hostname=hostname).exclude(pk__in=keep).delete()
    return obs


def discovered_targets(obs):
    """The answer of an observation as one sorted list (CNAME, then addresses)."""
    if obs is None or obs.status != 'ok':
        return None
    p = obs.parsed or {}
    out = []
    for key in ('cname', 'a', 'aaaa'):
        out.extend(p.get(key) or [])
    return out


def documented_targets(points_to):
    import re
    return sorted({t.rstrip('.').lower() for t in re.split(r'[\s,;]+', points_to or '') if t})


def differs(points_to, obs):
    """True when both sides have values and they are not the same set."""
    found = discovered_targets(obs)
    documented = documented_targets(points_to)
    if not found or not documented:
        return False
    return set(documented) != set(found)


# -- audit -------------------------------------------------------------------------------

def audit(request, action, obj, description, extra=None):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    try:
        ip = get_client_ip(request)
    except Exception:
        ip = None
    AuditLog.log(user=request.user, action=action, organization=obj.organization,
                 object_type=f'customer360.{type(obj).__name__}', object_id=obj.pk,
                 object_repr=str(obj)[:255], description=description,
                 ip_address=ip, user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                 path=request.path[:500], extra_data=extra or {})
