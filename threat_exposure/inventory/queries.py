"""119.5 Reads behind the inventory pages. Every function takes the customer
(or the viewer's customer ids) and runs a fixed number of queries whatever
the inventory size. Stale means `fresh_until` has passed: stale rows are
counted and labelled, never shown as current."""
from __future__ import annotations

from django.db.models import Count, Max, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

NETWORK_TYPES = ('firewall', 'gateway', 'router', 'switch', 'access_point', 'wireless_ap', 'wireless_controller',
                 'load_balancer', 'modem', 'bridge', 'vpn', 'vpn_concentrator', 'nas', 'nvr')
STATES = (('stale', 'Stale'), ('conflicting', 'Conflicting'), ('unidentified', 'Not identified'),
          ('manual', 'Added by a technician'))


def stale_q(now):
    return Q(fresh_until__isnull=False, fresh_until__lte=now)


def counts(now):
    stale = stale_q(now)
    return dict(total=Count('pk'), identified=Count('pk', filter=Q(product__isnull=False)),
                unidentified=Count('pk', filter=Q(product__isnull=True)), stale=Count('pk', filter=stale),
                conflicting=Count('pk', filter=Q(verification='conflicting')),
                verified=Count('pk', filter=Q(verification='technician_verified')),
                manual=Count('pk', filter=Q(adapter_key='')))


def sources(org_id):
    """Source health lines of the customer's writers (last run)."""
    from ..models import AdapterRun
    from . import collectors
    out = []
    runs = {r.adapter_key: r for r in AdapterRun.objects.filter(organization_id=org_id,
                                                                adapter_key__startswith='inventory.')}
    for w in collectors.WRITERS:
        run = runs.get(collectors.setting_key(w.key))
        lines = []
        for line in (run.sources if run else None) or []:
            at = parse_datetime(line['at']) if line.get('at') else None
            lines.append(dict(line, at=at))
        out.append({'writer': w, 'run': run, 'lines': lines,
                    'disconnected': sum(1 for x in lines if not x.get('connected')),
                    'stale': sum(1 for x in lines if x.get('stale'))})
    return out


def customer_summary(org_id, now=None):
    from assets.models import Asset

    from ..models import AssetIdentity, InventoryObservation as IO, VerificationTask
    from .conflicts import RULE
    now = now or timezone.now()
    cur = IO.objects.filter(organization_id=org_id, is_current=True)
    summary = cur.aggregate(**counts(now), last=Max('observed_at'))
    by_kind = dict(cur.order_by().values_list('kind').annotate(n=Count('pk')))
    ids = dict(AssetIdentity.objects.filter(organization_id=org_id).order_by().values_list('status')
               .annotate(n=Count('pk')))
    multi = (AssetIdentity.objects.filter(organization_id=org_id).exclude(status='retired')
             .annotate(n=Count('links', filter=Q(links__is_active=True))).filter(n__gt=1).count())
    with_fw = cur.filter(kind='firmware', asset__isnull=False).exclude(normalized_version='').values('asset_id')
    no_fw = (Asset.objects.filter(organization_id=org_id, asset_type__in=NETWORK_TYPES)
             .exclude(pk__in=with_fw).count())
    with_patch = (cur.filter(kind__in=('patch_installed', 'patch_missing'), asset_identity__isnull=False)
                  .values('asset_identity_id'))
    no_patch = (AssetIdentity.objects.filter(organization_id=org_id, status__in=('active', 'needs_review'))
                .exclude(pk__in=with_patch).count())
    tasks = list(VerificationTask.objects.filter(organization_id=org_id, rule_key=RULE,
                                                 status__in=('open', 'in_progress')).order_by('-created_at')[:10])
    return dict(summary, by_kind=by_kind, identities=sum(n for s, n in ids.items() if s != 'retired'),
                identities_review=ids.get('needs_review', 0), multi_source=multi, missing_firmware=no_fw,
                missing_patch=no_patch, conflict_tasks=tasks)


def filtered(org_id, *, kind='', source='', state='', q='', now=None):
    from ..models import InventoryObservation as IO
    now = now or timezone.now()
    qs = IO.objects.filter(organization_id=org_id, is_current=True)
    if kind:
        qs = qs.filter(kind=kind)
    if source == 'manual':
        qs = qs.filter(adapter_key='')
    elif source:
        qs = qs.filter(adapter_key=source)
    if state == 'stale':
        qs = qs.filter(stale_q(now))
    elif state == 'conflicting':
        qs = qs.filter(verification='conflicting')
    elif state == 'unidentified':
        qs = qs.filter(product__isnull=True)
    elif state == 'manual':
        qs = qs.filter(adapter_key='')
    if q:
        qs = qs.filter(Q(product_reported__icontains=q) | Q(vendor_reported__icontains=q)
                       | Q(product__name__icontains=q) | Q(subject_label__icontains=q))
    return qs


def product_rows(qs, now):
    """Identified products: one row each with asset, version and source counts."""
    stale = stale_q(now)
    return (qs.filter(product__isnull=False).order_by().values('product', 'product__name',
                                                                'product__manufacturer__name', 'product__kind')
            .annotate(n=Count('pk'), assets=Count('asset_identity', distinct=True),
                      versions=Count('normalized_version', distinct=True), stale=Count('pk', filter=stale),
                      conflicting=Count('pk', filter=Q(verification='conflicting')),
                      sources=Count('adapter_key', distinct=True), last=Max('observed_at'))
            .order_by('product__name', 'product'))


def unidentified_rows(qs, limit=50):
    return list(qs.filter(product__isnull=True).order_by().values('vendor_reported', 'product_reported', 'kind',
                                                                  'match_basis')
                .annotate(n=Count('pk'), last=Max('observed_at')).order_by('-n', 'product_reported')[:limit])


def overview(org_ids, now=None):
    """Per customer: counts and the worst source state (MSP-wide page)."""
    from core.models import Organization

    from ..models import AdapterRun, InventoryObservation as IO
    now = now or timezone.now()
    qs = IO.objects.filter(is_current=True)
    orgs = Organization.objects.all()
    runs = AdapterRun.objects.filter(adapter_key__startswith='inventory.')
    if org_ids is not None:
        qs, orgs, runs = (qs.filter(organization_id__in=org_ids), orgs.filter(pk__in=org_ids),
                          runs.filter(organization_id__in=org_ids))
    agg = {r.pop('organization'): r for r in qs.order_by().values('organization').annotate(**counts(now),
                                                                                           last=Max('observed_at'))}
    health = {}
    for org_id, ok, lines, ran in runs.values_list('organization_id', 'ok', 'sources', 'ran_at'):
        h = health.setdefault(org_id, {'errors': 0, 'disconnected': 0, 'stale': 0, 'ran': None})
        h['errors'] += not ok
        h['disconnected'] += sum(1 for x in lines or [] if not x.get('connected'))
        h['stale'] += sum(1 for x in lines or [] if x.get('stale'))
        h['ran'] = max(filter(None, (h['ran'], ran)), default=None)
    names = dict(orgs.filter(pk__in=set(agg) | set(health)).values_list('pk', 'name'))
    rows = []
    for org_id, name in sorted(names.items(), key=lambda kv: (kv[1].lower(), kv[0])):
        rows.append(dict(agg.get(org_id, {'total': 0, 'identified': 0, 'unidentified': 0, 'stale': 0,
                                          'conflicting': 0, 'verified': 0, 'manual': 0, 'last': None}),
                         org_id=org_id, name=name,
                         health=health.get(org_id, {'errors': 0, 'disconnected': 0, 'stale': 0, 'ran': None})))
    return rows
