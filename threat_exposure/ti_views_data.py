"""Read side of the Threat Intelligence pages (119.13 / 119.14 / 119.15 / 119.19).

Every number the pages show comes from stored rows only (Threat,
AdvisoryMatch, NewsItem, IntelSource, Finding, ThreatTriage); nothing is
correlated or scored while a page renders. Impact is read from the
`AdvisoryMatch` rows the correlation writes (118.25 today, the 119.10 engine
once it lands). The functions marked ADAPTER are the only places that know
how a match explains itself or how impact is aggregated, so switching to a
richer engine API at merge time is a change here only.

Scoping (PROGRAM section 6, aggregate rule): `org_ids` is the set of
customers the viewer may see impact for (None = every customer, empty set =
none). Every customer, asset and count is limited to it; public threat data
(titles, CVSS, KEV, news) is not customer data.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Max, Q
from django.utils import timezone

from .intel import AFFECTED, OPEN_STATUSES, RMM_STALE_DAYS
from .scoring import constants as C

NEW_DAYS = 7
UNCERTAIN = (C.INTEL_VERSION_UNKNOWN, C.INTEL_PATCH_STATUS_UNKNOWN, C.INTEL_REQUIRES_VERIFICATION)
SEVERITY_ORDER = ('critical', 'high', 'medium', 'low')
SEVERITY_TONE = {'critical': 'danger', 'high': 'danger', 'medium': 'warning', 'low': 'info', '': 'neutral'}
OPEN_FINDING_EXCLUDE = ('remediated', 'false_positive')


def scoped_matches(org_ids, *, current=True):
    """Current matches of active advisories, limited to `org_ids`."""
    from .models import AdvisoryMatch
    qs = AdvisoryMatch.objects.all()
    if current:
        qs = qs.filter(is_current=True)
    if org_ids is None:
        return qs
    return qs.filter(organization_id__in=org_ids)


def exploited_q(prefix=''):
    return Q(**{f'{prefix}kev_listed': True}) | Q(**{f'{prefix}exploitation_status': 'active'})


# --- ADAPTER: impact per threat ------------------------------------------------------------------

def impact_by_threat(threat_ids, org_ids):
    """{threat id: impact counts} for the given threats, one query.

    potential / confirmed are customers, assets are distinct inventory items
    with an affected status, unverified are items whose version or patch state
    is unknown or needs verification, remediated are remediated items."""
    threat_ids = list(threat_ids)
    if not threat_ids or (org_ids is not None and not org_ids):
        return {}
    rows = (scoped_matches(org_ids).filter(threat_id__in=threat_ids).order_by().values('threat_id').annotate(
        potential=Count('organization', distinct=True,
                        filter=Q(status__in=(C.INTEL_POTENTIALLY_AFFECTED,) + UNCERTAIN)),
        confirmed=Count('organization', distinct=True, filter=Q(status=C.INTEL_CONFIRMED_AFFECTED)),
        assets=Count('pk', filter=Q(status__in=AFFECTED)),
        unverified=Count('pk', filter=Q(status__in=UNCERTAIN)),
        remediated=Count('pk', filter=Q(status__in=(C.INTEL_REMEDIATED, C.INTEL_MITIGATED))),
        total=Count('pk', filter=Q(status__in=OPEN_STATUSES + (C.INTEL_REMEDIATED,))),
        internet=Count('pk', filter=Q(status__in=AFFECTED, exposure='internet_facing')),
    ))
    out = {}
    for r in rows:
        tid = r.pop('threat_id')
        done = r['remediated']
        r['progress'] = round(100 * done / r['total']) if r['total'] else None
        out[tid] = r
    return out


def match_explanation(match):
    """ADAPTER: the human-readable lines saying why `match` was flagged and
    what to verify. Uses the engine's stored `explanation` when present
    (119.10), else builds the lines from the 118.25 fields."""
    lines = []
    for item in (match.explanation or []):
        if isinstance(item, dict):
            text = item.get('text') or item.get('line') or ''
            if text:
                lines.append({'text': str(text)[:500], 'kind': str(item.get('kind') or 'reason')[:20]})
        elif item:
            lines.append({'text': str(item)[:500], 'kind': 'reason'})
    if lines:
        return lines
    basis = match.get_match_basis_display() if match.match_basis else 'product name and version range'
    lines.append({'kind': 'reason', 'text': f'Matched on {basis}: "{match.product_seen or match.inventory_label}"'
                  + (f' version {match.detected_version}' if match.detected_version else ' (version not known)')})
    if match.evidence:
        lines.append({'kind': 'evidence', 'text': match.evidence[:500]})
    if match.status in UNCERTAIN:
        lines.append({'kind': 'verify', 'text': 'Verify the installed version and patch level on the item.'})
    if match.match_basis in ('fuzzy', 'ai_suggested'):
        lines.append({'kind': 'verify', 'text': 'Suggested match only: confirm the product before acting.'})
    if match.evidence_state in ('insufficient', 'conflicting', 'stale'):
        lines.append({'kind': 'verify', 'text': f'{match.get_evidence_state_display()}: refresh or document the '
                                                'inventory record.'})
    if match.manual_status:
        lines.append({'kind': 'manual', 'text': f'Recorded by a technician as {match.get_manual_status_display()}'
                      + (f': {match.manual_note[:200]}' if match.manual_note else '')})
    return lines


# --- overview KPIs -------------------------------------------------------------------------------

def relevant_threat_ids_q(org_ids):
    """Q on Threat: has a current open match at one of `org_ids`."""
    sub = scoped_matches(org_ids).filter(status__in=OPEN_STATUSES).values('threat_id')
    return Q(pk__in=sub)


def threats_qs(scope, org_ids):
    from .models import Threat
    qs = Threat.objects.filter(merged_into__isnull=True)
    if scope != 'all':
        if org_ids is not None and not org_ids:
            return qs.none()
        qs = qs.filter(relevant_threat_ids_q(org_ids))
    return qs


def overview_kpis(org_ids, *, scope='relevant', now=None):
    """The KPI cards of the overview (spec 12.16-12.29). Four queries."""
    from .models import IntelSource
    now = now or timezone.now()
    since = now - timedelta(days=NEW_DAYS)
    t = threats_qs(scope, org_ids).aggregate(
        new_critical=Count('pk', filter=Q(severity='critical', first_seen_at__gte=since)),
        new_high=Count('pk', filter=Q(severity='high', first_seen_at__gte=since)),
        exploited=Count('pk', filter=exploited_q()),
    )
    if org_ids is not None and not org_ids:
        m = {k: 0 for k in ('potential_customers', 'confirmed_customers', 'assets', 'internet', 'missing_patches',
                            'unverified', 'overdue', 'remediated', 'insufficient_customers', 'stale_customers')}
    else:
        stale_before = now - timedelta(days=RMM_STALE_DAYS)
        today = timezone.localdate(now)
        m = scoped_matches(org_ids).aggregate(
            potential_customers=Count('organization', distinct=True,
                                      filter=Q(status__in=(C.INTEL_POTENTIALLY_AFFECTED,) + UNCERTAIN)),
            confirmed_customers=Count('organization', distinct=True, filter=Q(status=C.INTEL_CONFIRMED_AFFECTED)),
            assets=Count('pk', filter=Q(status__in=AFFECTED)),
            internet=Count('pk', filter=Q(status__in=AFFECTED, exposure='internet_facing')),
            missing_patches=Count('pk', filter=Q(status__in=AFFECTED, threat__severity='critical',
                                                 threat__patch_available=True)),
            unverified=Count('pk', filter=Q(status__in=UNCERTAIN)),
            overdue=Count('pk', filter=Q(status__in=OPEN_STATUSES) & (
                Q(finding__target_date__lt=today) & ~Q(finding__status__in=OPEN_FINDING_EXCLUDE)
                | Q(threat__kev_due_date__lt=today, status__in=AFFECTED))),
            remediated=Count('threat', distinct=True, filter=Q(status=C.INTEL_REMEDIATED)),
            insufficient_customers=Count('organization', distinct=True,
                                         filter=Q(evidence_state='insufficient') | Q(status=C.INTEL_VERSION_UNKNOWN)),
            stale_customers=Count('organization', distinct=True,
                                  filter=Q(source_connected=False) | Q(source_synced_at__lt=stale_before)),
        )
    s = IntelSource.objects.filter(enabled=True).aggregate(
        failed=Count('pk', filter=Q(consecutive_failures__gt=0)), enabled=Count('pk'),
        last_success=Max('last_success_at'))
    return {**t, **m, 'failed_feeds': s['failed'], 'enabled_feeds': s['enabled'], 'last_feed': s['last_success']}


def severity_distribution(scope, org_ids):
    rows = dict(threats_qs(scope, org_ids).order_by().values_list('severity').annotate(n=Count('pk')))
    total = sum(rows.values()) or 0
    out, offset = [], 0
    for sev in SEVERITY_ORDER + ('',):
        n = rows.get(sev, 0)
        pct = round(100 * n / total) if total else 0
        out.append({'key': sev or 'unknown', 'label': sev.title() if sev else 'Not rated', 'count': n,
                    'pct': pct, 'offset': offset})
        offset += pct
    return out, total


def status_distribution(org_ids):
    from .models.intel import INTEL_STATUS_CHOICES
    if org_ids is not None and not org_ids:
        return [], 0
    rows = dict(scoped_matches(org_ids).order_by().values_list('status').annotate(n=Count('pk')))
    total = sum(rows.values())
    return [{'key': k, 'label': lbl, 'count': rows.get(k, 0), 'pct': round(100 * rows.get(k, 0) / total)
             if total else 0} for k, lbl in INTEL_STATUS_CHOICES if rows.get(k)], total


def top_products(org_ids, limit=8):
    """Products with the most affected items in the viewer's customers."""
    if org_ids is not None and not org_ids:
        return []
    return list(scoped_matches(org_ids).filter(status__in=OPEN_STATUSES).exclude(product_seen='')
                .order_by().values('product_seen')
                .annotate(items=Count('pk'), customers=Count('organization', distinct=True),
                          threats=Count('threat', distinct=True))
                .order_by('-customers', '-items', 'product_seen')[:limit])


def active_exploitation(scope, org_ids, limit=8):
    rows = list(threats_qs(scope, org_ids).filter(exploited_q())
                .order_by('-kev_date_added', '-last_material_change_at')[:limit])
    attach_impact(rows, org_ids)
    return rows


def attach_impact(threats, org_ids):
    impact = impact_by_threat([t.pk for t in threats], org_ids)
    empty = {'potential': 0, 'confirmed': 0, 'assets': 0, 'unverified': 0, 'remediated': 0, 'total': 0,
             'internet': 0, 'progress': None}
    for t in threats:
        t.impact = impact.get(t.pk, empty)
        t.tone = SEVERITY_TONE.get(t.severity or '', 'neutral')
        t.exploited = bool(t.kev_listed or t.exploitation_status == 'active')
    return threats


def assignees(threat_ids, org_ids):
    """{threat id: assignee display name} from the newest active assign
    triage the viewer may see (an install-wide one or at their customers)."""
    from .models import ThreatTriage
    if not threat_ids:
        return {}
    qs = ThreatTriage.objects.filter(threat_id__in=threat_ids, action='assign', is_active=True)
    if org_ids is not None:
        qs = qs.filter(Q(organization__isnull=True) | Q(organization_id__in=org_ids))
    out = {}
    for tid, first, last, username in qs.order_by('threat_id', '-created_at').values_list(
            'threat_id', 'assigned_to__first_name', 'assigned_to__last_name', 'assigned_to__username'):
        out.setdefault(tid, (f'{first} {last}'.strip() or username))
    return out


def user_flags(user, threat_ids):
    """{threat id: set of the viewer's own active actions} (follow, bookmark, ...)."""
    from .models import ThreatTriage
    out = {}
    if not threat_ids:
        return out
    for tid, action in ThreatTriage.objects.filter(threat_id__in=threat_ids, user=user, is_active=True) \
            .values_list('threat_id', 'action'):
        out.setdefault(tid, set()).add(action)
    return out


# --- customer summary (119.15) -------------------------------------------------------------------

def customer_summary(org, *, now=None):
    """The compact Threat Intelligence summary of one customer (spec 14.03-14.18).
    The caller has checked threat_view_details at `org`."""
    from .models import DocumentationGap, Finding, ScoreResult
    now = now or timezone.now()
    today = timezone.localdate(now)
    since = now - timedelta(days=30)
    base = scoped_matches({org.pk})
    agg = base.aggregate(
        new_threats=Count('threat', distinct=True, filter=Q(first_seen_at__gte=since, status__in=OPEN_STATUSES)),
        confirmed=Count('threat', distinct=True, filter=Q(status=C.INTEL_CONFIRMED_AFFECTED)),
        potential=Count('threat', distinct=True, filter=Q(status__in=(C.INTEL_POTENTIALLY_AFFECTED,) + UNCERTAIN)),
        exploited=Count('threat', distinct=True, filter=Q(status__in=OPEN_STATUSES) & exploited_q('threat__')),
        services=Count('external_service', distinct=True, filter=Q(status__in=AFFECTED)),
        assets=Count('asset', distinct=True, filter=Q(status__in=AFFECTED)),
        software=Count('pk', filter=Q(status__in=AFFECTED, inventory_kind='software')),
        missing_patches=Count('pk', filter=Q(status__in=AFFECTED, threat__severity='critical',
                                             threat__patch_available=True)),
        unknown=Count('pk', filter=Q(status__in=UNCERTAIN)),
        items=Count('pk'),
        sufficient=Count('pk', filter=Q(evidence_state='sufficient') | Q(confidence='high')),
        last_correlated=Max('last_correlated_at'),
        last_synced=Max('source_synced_at'),
    )
    # Findings raised from this customer's matches (intel.raise_finding links them on the match).
    findings = Finding.objects.filter(organization=org, pk__in=base.exclude(finding__isnull=True)
                                      .values('finding_id')) \
        .exclude(status__in=OPEN_FINDING_EXCLUDE).aggregate(
            open_tickets=Count('ticket', distinct=True), open=Count('pk'),
            overdue=Count('pk', filter=Q(target_date__lt=today)))
    gaps = DocumentationGap.objects.filter(organization=org, status='open').count()
    results = list(ScoreResult.objects.filter(organization=org).order_by('-computed_at')
                   .values('final_score', 'band', 'computed_at', 'insufficient_data')[:2])
    current = results[0] if results else None
    previous = results[1] if len(results) > 1 else None
    trend = None
    if current and previous and current['final_score'] is not None and previous['final_score'] is not None:
        trend = current['final_score'] - previous['final_score']
    coverage = round(100 * agg['sufficient'] / agg['items']) if agg['items'] else None
    return {
        **agg, **{f'findings_{k}': v for k, v in findings.items()}, 'gaps': gaps,
        'missing_inventory': gaps + agg['unknown'], 'coverage': coverage,
        'current': current, 'previous': previous, 'trend': trend,
        'freshness': agg['last_synced'] or agg['last_correlated'],
        'stale': bool((agg['last_synced'] or agg['last_correlated'])
                      and (agg['last_synced'] or agg['last_correlated']) < now - timedelta(days=RMM_STALE_DAYS)),
    }


def customer_timeline(org, limit=25):
    """Newest intelligence events of one customer: items flagged, statuses
    recorded, triage, and material changes of the threats affecting it."""
    from .models import AdvisoryRevision, ThreatTriage
    events = []
    base = scoped_matches({org.pk}, current=False)
    for m in base.select_related('threat').order_by('-first_seen_at')[:limit]:
        events.append({'at': m.first_seen_at, 'kind': 'flagged', 'threat': m.threat,
                       'text': f'{m.inventory_label}: {m.get_status_display()}'})
    for m in base.exclude(manual_at__isnull=True).select_related('threat', 'manual_by').order_by('-manual_at')[:limit]:
        who = m.manual_by.get_username() if m.manual_by else 'a technician'
        events.append({'at': m.manual_at, 'kind': 'status', 'threat': m.threat,
                       'text': f'{m.inventory_label}: recorded {m.get_manual_status_display()} by {who}'})
    for t in ThreatTriage.objects.filter(organization=org).select_related('threat', 'user').order_by(
            '-created_at')[:limit]:
        events.append({'at': t.created_at, 'kind': 'triage', 'threat': t.threat,
                       'text': f'{t.get_action_display()} by {t.user.get_username() if t.user else "a team"}'})
    threat_ids = base.values('threat_id')
    for r in AdvisoryRevision.objects.filter(advisory__threat_id__in=threat_ids, is_material=True) \
            .select_related('advisory__threat').order_by('-at')[:limit]:
        events.append({'at': r.at, 'kind': 'revision', 'threat': r.advisory.threat,
                       'text': f'{r.advisory.key} revised: {", ".join(sorted(r.changes))[:120] or "material change"}'})
    events.sort(key=lambda e: e['at'] or timezone.now(), reverse=True)
    return events[:limit]


def application_match_q(app):
    """ADAPTER (119.15): matches of one Customer 360 business application: the
    application's own inventory observations (source record business-app:<pk>,
    written by the 119.5 business application writer) and the server assets
    it runs on, of its customer only."""
    org_id = app.service.organization_id
    server_ids = [pk for pk, oid in app.server_assets.values_list('pk', 'organization_id') if oid == org_id]
    q = Q(inventory_observations__source_record_id=f'business-app:{app.pk}',
          inventory_observations__organization_id=org_id)
    if server_ids:
        q |= Q(asset_id__in=server_ids)
    return Q(organization_id=org_id) & q


def location_match_q(location):
    """ADAPTER (119.15): matches at one location of its customer: external
    services documented at the location, and the business applications used
    there (their own observations and server assets)."""
    from customer360.models import BusinessApplication
    org_id = location.organization_id
    q = Q(external_service__location=location)
    apps = list(BusinessApplication.objects.filter(locations=location, service__organization_id=org_id)
                .values_list('pk', flat=True)[:500])
    if apps:
        q |= Q(inventory_observations__source_record_id__in=[f'business-app:{pk}' for pk in apps],
               inventory_observations__organization_id=org_id)
        from assets.models import Asset
        servers = Asset.objects.filter(organization_id=org_id, hosted_applications__in=apps).values('pk')
        q |= Q(asset_id__in=servers)
    return Q(organization_id=org_id) & q


def location_summary(org, limit=50):
    """119.15 drill-down by location: per location of the customer, the
    threats and items currently matched there (stored rows only; a fixed
    number of queries whatever the number of locations)."""
    from customer360.models import BusinessApplication
    from locations.models import Location
    from .models import AdvisoryMatch
    locs = list(Location.objects.filter(organization=org).order_by('name')[:limit])
    if not locs:
        return []
    loc_ids = {loc.pk for loc in locs}
    app_locs = {}
    for app_id, loc_id in BusinessApplication.locations.through.objects.filter(
            location_id__in=loc_ids, businessapplication__service__organization=org).values_list(
            'businessapplication_id', 'location_id'):
        app_locs.setdefault(app_id, set()).add(loc_id)
    server_locs = {}
    for app_id, asset_id in BusinessApplication.server_assets.through.objects.filter(
            businessapplication_id__in=list(app_locs), asset__organization=org).values_list(
            'businessapplication_id', 'asset_id'):
        server_locs.setdefault(asset_id, set()).update(app_locs[app_id])
    rows = list(scoped_matches({org.pk}).filter(status__in=OPEN_STATUSES).values_list(
        'pk', 'status', 'threat_id', 'external_service__location_id', 'asset_id'))
    obs_locs = {}
    if app_locs:
        through = AdvisoryMatch.inventory_observations.through
        recs = {f'business-app:{pk}': pk for pk in app_locs}
        for mid, rec in through.objects.filter(
                advisorymatch__organization=org, advisorymatch__is_current=True,
                inventoryobservation__organization=org,
                inventoryobservation__source_record_id__in=list(recs)).values_list(
                'advisorymatch_id', 'inventoryobservation__source_record_id'):
            obs_locs.setdefault(mid, set()).update(app_locs[recs[rec]])
    per = {pk: {'threats': set(), 'items': 0, 'affected': 0} for pk in loc_ids}
    for mid, status, threat_id, svc_loc, asset_id in rows:
        at = set(obs_locs.get(mid, ())) | set(server_locs.get(asset_id, ()))
        if svc_loc in loc_ids:
            at.add(svc_loc)
        for loc_id in at:
            d = per[loc_id]
            d['threats'].add(threat_id)
            d['items'] += 1
            d['affected'] += status in AFFECTED
    return [{'location': loc, 'threats': len(per[loc.pk]['threats']), 'items': per[loc.pk]['items'],
             'affected': per[loc.pk]['affected']} for loc in locs]


def record_matches(*, asset=None, service=None, application=None, limit=20):
    """Current matches on one asset, external service or business application (record panels)."""
    qs = scoped_matches(None)
    if asset is not None:
        qs = qs.filter(asset=asset)
    elif service is not None:
        qs = qs.filter(external_service=service)
    elif application is not None:
        ids = qs.filter(application_match_q(application)).values('pk')
        qs = scoped_matches(None).filter(pk__in=ids)
    else:
        return []
    return list(qs.select_related('threat', 'advisory').order_by('status', '-threat__kev_listed',
                                                                  '-threat__cvss_score')[:limit])
