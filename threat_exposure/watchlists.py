"""Watchlists, suggested watchlists and briefings (119.19, spec section 21).

Matching works on the public advisory data (titles, vendors, products, CVE
ids, categories, industries), so a watched product is reported even where no
customer inventory mentions it yet (21.12). Customer and customer-group
entries match threats with a current open match at that customer and are only
ever evaluated for, and shown to, users who reach that customer.

    visible_watchlists(user) -> QuerySet
    may_edit(user, watchlist) -> bool
    threat_q(entries, org_ids) -> Q on Threat
    matching_threats(watchlist, user, since=None) -> QuerySet
    suggestions(org_ids) -> [dict]           from the viewer's own customers' inventory
    run_briefings(write, **options) -> str   the `ti_briefings` task (jobs.TI_RUNNERS)
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from . import access
from .intel import OPEN_STATUSES

log = logging.getLogger(__name__)

MANAGE_PERM = access.INTEL_MANAGE_WATCHLISTS_PERM
VALUE_KINDS = ('keyword', 'os', 'hardware', 'service', 'stack')
BRIEFING_LIMIT = 25
DUE = {'immediate': timedelta(0), 'daily': timedelta(hours=23), 'weekly': timedelta(days=6, hours=23)}
WINDOW = {'immediate': timedelta(days=1), 'daily': timedelta(days=1), 'weekly': timedelta(days=7)}


def team_ids(user):
    try:
        from tech_access.models import TechnicianGroup
        return set(TechnicianGroup.objects.filter(members=user).values_list('pk', flat=True))
    except Exception:  # noqa: BLE001 - no team model or relation: private and everyone lists only
        return set()


def visible_watchlists(user):
    from .models import Watchlist
    q = Q(owner=user) | Q(visibility='everyone', is_suggested=False)
    teams = team_ids(user)
    if teams:
        q |= Q(visibility='team', team_id__in=teams)
    return Watchlist.objects.filter(q)


def may_manage(user):
    return access.holds_anywhere(user, MANAGE_PERM)


def may_edit(user, watchlist):
    if not may_manage(user):
        return False
    if watchlist.owner_id == user.pk:
        return True
    # Team and everyone lists: the permission for every customer (an administrator).
    return access.can_manage_install(user, MANAGE_PERM)


def _text_q(term):
    term = term.strip()
    if not term:
        return Q(pk__in=[])
    return (Q(title__icontains=term) | Q(summary__icontains=term) | Q(advisories__vendor__icontains=term)
            | Q(advisories__product__icontains=term)
            | Q(advisories__affected_products__product_text__icontains=term)
            | Q(advisories__affected_products__vendor_text__icontains=term)
            | Q(advisories__affected_products__platform__icontains=term))


def _customer_q(org_id, org_ids, *, group=False):
    from core.models import Organization
    from .models import AdvisoryMatch
    ids = {org_id}
    if group:
        ids |= set(Organization.objects.filter(parent_id=org_id).values_list('pk', flat=True))
    if org_ids is not None:
        ids &= set(org_ids)
    if not ids:
        return Q(pk__in=[])
    return Q(pk__in=AdvisoryMatch.objects.filter(organization_id__in=ids, is_current=True,
                                                 status__in=OPEN_STATUSES).values('threat_id'))


def entry_q(entry, org_ids):
    k = entry.kind
    v = (entry.value or '').strip()
    if k == 'manufacturer':
        name = entry.manufacturer.name if entry.manufacturer_id else ''
        return (Q(advisories__affected_products__product__manufacturer_id=entry.manufacturer_id)
                | (Q(advisories__vendor__iexact=name) if name else Q(pk__in=[])))
    if k == 'product':
        q = Q(advisories__affected_products__product_id=entry.product_id) | Q(matches__product_id=entry.product_id)
        if entry.product_id and entry.product.name:
            q |= Q(advisories__product__iexact=entry.product.name)
        return q
    if k == 'cve':
        return Q(canonical_key__iexact=v) | Q(aliases__icontains=v)
    if k == 'threat':
        return Q(pk=entry.threat_id)
    if k == 'category':
        return Q(kind=v) | Q(news__tags__icontains=v)
    if k == 'industry':
        return Q(industries__icontains=v)
    if k in ('customer', 'customer_group'):
        return _customer_q(entry.organization_id, org_ids, group=(k == 'customer_group'))
    if k == 'stack':
        # A stack is several technologies separated by commas: any of them.
        q = Q(pk__in=[])
        for term in v.split(',')[:10]:
            q |= _text_q(term)
        return q
    return _text_q(v)        # keyword, os, hardware, service


def threat_q(entries, org_ids):
    q = Q(pk__in=[])
    for e in entries:
        q |= entry_q(e, org_ids)
    return q


def visible_entries(watchlist, org_ids):
    """The watchlist's entries the viewer may see (customer entries only at their customers)."""
    out = []
    for e in watchlist.entries.select_related('manufacturer', 'product', 'threat', 'organization'):
        if e.kind in ('customer', 'customer_group') and org_ids is not None and e.organization_id not in org_ids:
            continue
        out.append(e)
    return out


def matching_threats(watchlist, org_ids, since=None):
    from .models import Threat
    entries = visible_entries(watchlist, org_ids)
    if not entries:
        return Threat.objects.none()
    ids = Threat.objects.filter(merged_into__isnull=True).filter(threat_q(entries, org_ids)).values('pk')
    qs = Threat.objects.filter(pk__in=ids)
    if since is not None:
        qs = qs.filter(Q(last_material_change_at__gte=since) | Q(first_seen_at__gte=since))
    return qs.order_by('-last_material_change_at', '-first_seen_at', 'canonical_key')


def suggestions(org_ids, limit=12):
    """Suggested watch entries from the viewer's own customers' inventory
    (catalog products seen in the technology inventory and in matches),
    most widespread first. Never names a customer."""
    from .models import AdvisoryMatch, InventoryObservation
    if org_ids is not None and not org_ids:
        return []
    obs = InventoryObservation.objects.filter(product__isnull=False, superseded_by__isnull=True)
    matches = AdvisoryMatch.objects.filter(product__isnull=False, is_current=True)
    if org_ids is not None:
        obs = obs.filter(organization_id__in=org_ids)
        matches = matches.filter(organization_id__in=org_ids)
    counts = {}
    for qs in (obs, matches):
        for pid, name, maker, kind, n in (qs.order_by().values_list(
                'product_id', 'product__name', 'product__manufacturer__name', 'product__kind')
                .annotate(n=Count('organization', distinct=True)).order_by('-n')[:limit * 2]):
            row = counts.setdefault(pid, {'product_id': pid, 'name': name, 'manufacturer': maker, 'kind': kind,
                                          'customers': 0})
            row['customers'] = max(row['customers'], n)
    rows = sorted(counts.values(), key=lambda r: (-r['customers'], r['name'] or ''))[:limit]
    for r in rows:
        r.pop('customers')   # widespread-first order only; no customer counts on the page
    return rows


# --- briefings -----------------------------------------------------------------------------------

def _due(sub, now):
    if sub.last_sent_at is None:
        return True
    return now - sub.last_sent_at >= DUE.get(sub.frequency, DUE['daily'])


def build_briefing(sub, now=None):
    """(title, items) for one subscription, limited to what its user may see;
    None when the user lost access or nothing is new."""
    from . import ti_views_data as data
    from .models import Threat
    now = now or timezone.now()
    user = sub.user
    if not access.intel_feature_enabled('intel_watchlists_enabled') or not access.holds_anywhere(
            user, access.INTEL_VIEW_PERM):
        return None
    org_ids = access.org_ids(user, access.INTEL_IMPACT_PERM)
    since = sub.last_sent_at or (now - WINDOW.get(sub.frequency, WINDOW['daily']))
    if sub.watchlist_id:
        if not visible_watchlists(user).filter(pk=sub.watchlist_id).exists():
            return None
        qs = matching_threats(sub.watchlist, org_ids, since=since)
        title = f'Threat briefing: {sub.watchlist.name}'
    else:
        qs = data.threats_qs('relevant', org_ids).filter(
            Q(last_material_change_at__gte=since) | Q(first_seen_at__gte=since)) | Threat.objects.filter(
            Q(kev_date_added__gte=since.date()) & data.exploited_q())
        qs = qs.distinct().order_by('-last_material_change_at', 'canonical_key')
        title = 'Threat briefing: your customers'
    rows = list(qs[:BRIEFING_LIMIT])
    if not rows:
        return None
    data.attach_impact(rows, org_ids)
    items = [{'key': t.canonical_key, 'pk': t.pk, 'title': (t.title or '')[:200], 'severity': t.severity or '',
              'exploited': t.exploited, 'potential': t.impact['potential'], 'confirmed': t.impact['confirmed']}
             for t in rows]
    return f'{title} ({sub.get_frequency_display().split(" (")[0].lower()})', items


def _body(title, items):
    from django.urls import reverse
    from .acceptance import _absolute
    lines = [title, '']
    for i in items:
        flag = ' [known exploited]' if i['exploited'] else ''
        sev = f" ({i['severity']})" if i['severity'] else ''
        impact = ''
        if i['confirmed'] or i['potential']:
            impact = f" - {i['confirmed']} confirmed, {i['potential']} potentially affected customer(s)"
        lines.append(f"* {i['key']}{sev}{flag}: {i['title']}{impact}")
        lines.append('  ' + _absolute(reverse('threat_exposure:ti_threat', args=[i['pk']])))
    lines += ['', 'Counts cover only the customers you can access.']
    return '\n'.join(lines)


def deliver(sub, title, items):
    from .acceptance import _notify
    from .models import ThreatBriefing
    ThreatBriefing.objects.create(user=sub.user, subscription=sub, frequency=sub.frequency, channel=sub.channel,
                                  title=title[:200], items=items,
                                  read_at=None if sub.channel == 'bell' else timezone.now())
    if sub.channel == 'email':
        _notify(sub.user, title[:200], _body(title, items))


def run_briefings(write, **options):
    from .models import BriefingSubscription
    now = timezone.now()
    sent = skipped = 0
    for sub in BriefingSubscription.objects.filter(enabled=True, user__is_active=True).select_related(
            'user', 'watchlist'):
        if not _due(sub, now):
            continue
        try:
            built = build_briefing(sub, now)
        except Exception as exc:  # noqa: BLE001 - one subscription never stops the run
            log.warning('briefing %s failed: %s', sub.pk, exc)
            skipped += 1
            continue
        if built is None:
            if sub.frequency != 'immediate':
                sub.last_sent_at = now
                sub.save(update_fields=['last_sent_at'])
            continue
        deliver(sub, *built)
        sub.last_sent_at = now
        sub.save(update_fields=['last_sent_at'])
        sent += 1
    msg = f'briefings: {sent} sent, {skipped} failed.'
    write(msg)
    return msg
