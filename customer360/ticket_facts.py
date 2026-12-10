"""116.40: Customer 360 facts in the ticket's side column.

A compact "Customer 360" card under the ticket's Site card: the facts a
technician most often needs while working a ticket — domains (registrar, DNS,
website and e-mail host), hosting, the customer's name and key contacts,
upcoming renewals, backup coverage and the Microsoft Secure Score — each with
where it came from, when it was last verified or synced and whether that is
still fresh. A value whose verification lapsed or whose sync is old is marked
Stale, never shown as current.

Loaded after the ticket page (customer360:ticket_facts, fetched by
static/js/customer360/ticket_facts.js), so the ticket page itself pays no
query for it. MSP staff only; each group obeys its own module's permission and
the customer scope, through the same helpers the customer page sections use.
A group the user may not see is left out (None); a visible group without data
shows a short "not collected" line, with a link only for people who may add it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from . import access

DOMAIN_LIMIT = 3
CONTACT_LIMIT = 4
RENEWAL_LIMIT = 5
RENEWAL_WINDOW = timedelta(days=120)
DISCOVERY_STALE = timedelta(days=3)
SECURE_SCORE_STALE = timedelta(days=8)


@dataclass
class Freshness:
    """Where a value came from and how current it is."""
    source: str
    at: object = None          # last verified / synced / observed
    stale: bool = False
    verified: bool = False
    note: str = ''

    @property
    def label(self):
        if self.stale:
            return 'Stale'
        if self.verified:
            return 'Verified'
        return 'Not verified' if self.at is None else 'Current'

    @property
    def tone(self):
        return 'warn' if self.stale else ('done' if self.verified else 'neutral')


def from_verification(info, *, documented_at=None):
    """Freshness of a Customer 360 record from its verification metadata
    (customer360.verification)."""
    if info is None:
        return Freshness(source='Documented', at=None, note='never verified')
    source = info.source_label or 'Documented'
    if info.status == 'verified':
        note = ''
        if info.stale and info.due_at:
            note = f'verification was due {info.due_at:%Y-%m-%d}'
        return Freshness(source=source, at=info.last_verified_at, stale=info.stale, verified=not info.stale, note=note)
    note = 'never verified'
    if documented_at:
        note += f', last edited {timezone.localtime(documented_at):%Y-%m-%d}'
    return Freshness(source=source, at=None, note=note)


def _org_perm(user, org, perm):
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    return bool(has_perm_for_org(user, org, perm))


# -- groups ---------------------------------------------------------------------------

def _domains(request, org, now):
    from . import domain_access
    if not domain_access.can_view(request, org):
        return None
    from .models import CustomerDomain
    rows = list(CustomerDomain.objects.filter(organization=org, is_archived=False, internal_name=False)
                .order_by('name')[:DOMAIN_LIMIT + 1])
    out = {'rows': [], 'more': len(rows) > DOMAIN_LIMIT,
           'list_url': reverse('customer360:domain_list', args=[org.pk]),
           'add_url': reverse('customer360:domain_create', args=[org.pk])
           if domain_access.can_edit(request, org) else ''}
    for d in rows[:DOMAIN_LIMIT]:
        documented = Freshness(source='Documented', at=None,
                               note=f'last edited {timezone.localtime(d.updated_at):%Y-%m-%d}'
                               if getattr(d, 'updated_at', None) else 'never verified')
        discovered = None
        if d.discovery_enabled:
            if d.last_discovery_ok_at:
                discovered = Freshness(source='Discovered (RDAP / public DNS)', at=d.last_discovery_ok_at,
                                       stale=now - d.last_discovery_ok_at > DISCOVERY_STALE,
                                       note='' if not d.last_discovery_at or d.last_discovery_at <= d.last_discovery_ok_at
                                       else 'the latest check failed')
            else:
                discovered = Freshness(source='Discovered (RDAP / public DNS)', at=None, stale=True,
                                       note='discovery is on but has not answered yet')
        out['rows'].append({
            'domain': d, 'url': reverse('customer360:domain_detail', args=[d.pk]),
            'registrar': d.registrar, 'dns_host': d.dns_host, 'website_host': d.website_host,
            'email_host': d.email_host, 'expires_on': d.expires_on, 'auto_renew': d.auto_renew,
            'documented': documented, 'discovered': discovered,
        })
    return out


def _hosting(request, org):
    from . import domain_access
    if not domain_access.can_view(request, org):
        return None
    from .models import HostingService
    from .verification import verifications_for
    rows = list(HostingService.objects.filter(organization=org, is_archived=False)
                .select_related('vendor_account__vendor').order_by('name')[:4])
    infos = verifications_for(rows) if rows else {}
    return {
        'rows': [{'service': s, 'url': reverse('customer360:hosting_detail', args=[s.pk]),
                  'provider': s.vendor_account.vendor.name if s.vendor_account_id and s.vendor_account.vendor_id
                  else '', 'fresh': from_verification(infos.get(s.pk), documented_at=s.updated_at)}
                 for s in rows[:3]],
        'more': len(rows) > 3,
        'list_url': reverse('customer360:hosting_list', args=[org.pk]),
        'add_url': reverse('customer360:hosting_create', args=[org.pk])
        if domain_access.can_edit(request, org) else '',
    }


def _brand(request, org):
    """Name as the customer uses it and the contacts to call."""
    from .models import ContactRole, CustomerProfile
    from .verification import verification_for, verifications_for
    profile = CustomerProfile.objects.filter(organization=org).first()
    roles = list(ContactRole.objects.filter(organization=org, role__in=(
        ContactRole.DECISION_MAKER, ContactRole.EMERGENCY, ContactRole.AUTHORIZED_REQUESTOR,
        ContactRole.TECHNICAL, ContactRole.AFTER_HOURS)).select_related('contact')
        .order_by('role', 'contact__last_name')[:CONTACT_LIMIT + 1])
    infos = verifications_for(roles[:CONTACT_LIMIT]) if roles else {}
    return {
        'profile': profile,
        'profile_fresh': from_verification(verification_for(profile), documented_at=profile.updated_at)
        if profile else None,
        'contacts': [{'role': r, 'fresh': from_verification(infos.get(r.pk))} for r in roles[:CONTACT_LIMIT]],
        'more': len(roles) > CONTACT_LIMIT,
        'url': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=roles',
        'profile_url': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=profile',
        'can_edit': access.can_edit(request, org),
    }


def _renewals(request, org, today):
    """Documented renewal and expiry dates within RENEWAL_WINDOW (and any
    already past), from domains, hosting and vendor accounts."""
    from . import domain_access
    from . import vendor_accounts as va
    horizon = today + RENEWAL_WINDOW
    items = []
    if domain_access.can_view(request, org):
        from .models import CustomerDomain, HostingService
        for d in CustomerDomain.objects.filter(organization=org, is_archived=False, expires_on__isnull=False,
                                               expires_on__lte=horizon).order_by('expires_on')[:RENEWAL_LIMIT]:
            items.append({'what': f'Domain {d.name}', 'date': d.expires_on, 'auto_renew': d.auto_renew,
                          'url': reverse('customer360:domain_detail', args=[d.pk]),
                          'source': 'Discovered (RDAP)' if d.discovery_enabled and d.last_discovery_ok_at
                          else 'Documented'})
        for s in HostingService.objects.filter(organization=org, is_archived=False, renewal_date__isnull=False,
                                               renewal_date__lte=horizon).order_by('renewal_date')[:RENEWAL_LIMIT]:
            items.append({'what': f'Hosting {s.name}', 'date': s.renewal_date, 'auto_renew': s.auto_renew,
                          'url': reverse('customer360:hosting_detail', args=[s.pk]), 'source': 'Documented'})
    if va.can_view(request, org):
        from .models import CustomerVendorAccount
        for a in (CustomerVendorAccount.objects.filter(organization=org, archived=False, contract_end__isnull=False,
                                                       contract_end__lte=horizon)
                  .select_related('vendor').order_by('contract_end')[:RENEWAL_LIMIT]):
            items.append({'what': f'{a.vendor.name} contract', 'date': a.contract_end, 'auto_renew': None,
                          'url': va.detail_path(a), 'source': 'Documented'})
    if not items and not (domain_access.can_view(request, org) or va.can_view(request, org)):
        return None
    items.sort(key=lambda i: i['date'])
    for i in items:
        i['past'] = i['date'] < today
        i['days'] = (i['date'] - today).days
    return {'rows': items[:RENEWAL_LIMIT], 'more': len(items) > RENEWAL_LIMIT}


def _backup(request, org):
    from . import secbak_access
    if not secbak_access.can_view_backup(request, org):
        return None
    from .backup_coverage import coverage
    rows, truncated = coverage(org)
    covered = sum(1 for r in rows if r.covered)
    stale = sum(1 for r in rows if r.state == 'stale')
    failed = sum(1 for r in rows if r.state == 'failed')
    newest = max((r.last_success_at for r in rows if r.last_success_at), default=None)
    url = reverse('accounts:organization_detail', args=[org.pk]) + '?tab=backup'
    return {
        'candidates': len(rows), 'covered': covered, 'gaps': len(rows) - covered, 'stale': stale,
        'failed': failed, 'truncated': truncated, 'url': url,
        'fresh': Freshness(source='Backup plans and backup monitoring', at=newest, stale=stale > 0,
                           verified=False),
        'add_url': reverse('customer360:backup_plan_create', args=[org.pk])
        if secbak_access.can_edit_backup(request, org) else '',
    }


def _secure_score(request, org, now):
    from . import secbak_access
    if not secbak_access.can_view_security(request, org):
        return None
    from integrations.models import M365Connection
    conns = list(M365Connection.objects.filter(organization=org, is_active=True).order_by('-last_sync_at')[:3])
    can_configure = _org_perm(request.user, org, 'integrations_configure')
    out = {'rows': [], 'add_url': reverse('integrations:m365_create') if can_configure else ''}
    for c in conns:
        score = (c.cached_data or {}).get('secure_score') or {}
        if not score:
            continue
        try:
            current = float(score.get('currentScore') or 0)
            maximum = float(score.get('maxScore') or 0)
        except (TypeError, ValueError):
            continue
        pct = round(current / maximum * 100, 1) if maximum else None
        failed = (c.last_sync_status or '').lower() not in ('', 'ok', 'success')
        stale = c.last_sync_at is None or now - c.last_sync_at > SECURE_SCORE_STALE or failed
        out['rows'].append({
            'connection': c, 'current': current, 'max': maximum, 'pct': pct,
            'score_date': (score.get('createdDateTime') or '')[:10],
            'fresh': Freshness(source=f'Synced from Microsoft 365 ({c.name})', at=c.last_sync_at, stale=stale,
                               note='the latest sync failed' if failed else ''),
            'url': reverse('integrations:m365_detail', args=[c.pk]),
        })
    out['connected'] = bool(conns)
    return out


def build(request, ticket, now=None):
    org = ticket.organization
    if org is None or not access.can_view(request, org):
        return {'denied': True}
    now = now or timezone.now()
    today = timezone.localdate(now)
    return {
        'denied': False,
        'organization': org,
        'profile_url': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=profile',
        'domains': _domains(request, org, now),
        'hosting': _hosting(request, org),
        'brand': _brand(request, org),
        'renewals': _renewals(request, org, today),
        'backup': _backup(request, org),
        'secure_score': _secure_score(request, org, now),
    }
