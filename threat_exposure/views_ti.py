"""Threat Intelligence area (119.13 / 119.14 / 119.19).

    /threat-exposure/intel/overview/                 KPI cards, charts, active exploitation (119.13)
    /threat-exposure/intel/news/                     live newsfeed: threats by recency with impact (119.13)
    /threat-exposure/intel/explorer/                 CVE explorer: filters, sorting, saved views (119.13)
    /threat-exposure/intel/explorer/export.csv       the explorer as CSV (threat_export; audited first)
    /threat-exposure/intel/threats/<pk>/?tab=...     advisory detail with tabs (119.14)
    /threat-exposure/intel/threats/<pk>/triage/      follow, bookmark, acknowledge, investigate, assign, dismiss
    /threat-exposure/intel/dismissals/               dismissals to review, reviewed and reopened
    /threat-exposure/intel/watchlists/...            watchlists, suggestions, briefings (119.19)

Access: login, the module, "Threat intelligence" (404 while off) and
threat_view_intel at one customer or more (403). Public threat data is shown
to every such viewer; every customer, asset and count comes from the customers
where the viewer holds threat_view_details (ti_views_data, scoped). Pages read
stored rows only.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import csv_safe
from audit.guard import audited_change, audited_export

from . import access, triage
from . import ti_views_data as data
from . import watchlists as W
from .intel import OPEN_STATUSES
from .models import (Advisory, AdvisoryMatch, AdvisoryRevision, BriefingSubscription, IntelSource, NewsItem,
                     RemediationCampaign, Threat, ThreatBriefing, ThreatTriage, Watchlist, WatchlistEntry)
from .models.intel import CONFIDENCE_CHOICES, EXPOSURE_CHOICES, INTEL_STATUS_CHOICES, THREAT_KINDS
from .models.watch import BRIEFING_CHANNELS, BRIEFING_FREQUENCIES, WATCH_ENTRY_KINDS, WATCH_VISIBILITY

PAGE_SIZE = 50
FEED_PAGE_SIZE = 25
EXPORT_LIMIT = 5000
EXPORT_PERM = 'threat_export'
TABS = (('overview', 'Overview'), ('impact', 'Customer impact'), ('assets', 'Affected assets'),
        ('exposure', 'Exposure and safeguards'), ('remediation', 'Remediation'), ('tickets', 'Tickets'),
        ('timeline', 'Timeline'), ('evidence', 'Evidence'), ('sources', 'Sources'))
IMPACT_TABS = frozenset({'impact', 'assets', 'exposure', 'tickets', 'evidence'})
EXPLORER_PARAMS = ('q', 'scope', 'severity', 'exploited', 'cvss', 'epss', 'vendor', 'product', 'kind', 'customer',
                   'industry', 'exposure', 'confidence', 'tech', 'sla', 'published', 'status', 'source', 'origin', 'sort',
                   'location')
SORTS = {'-changed': ('-last_material_change_at', '-first_seen_at'), '-first_seen': ('-first_seen_at',),
         '-cvss': ('-cvss_score', '-first_seen_at'), '-epss': ('-epss_probability', '-first_seen_at'),
         '-kev': ('-kev_date_added', '-first_seen_at'), 'key': ('canonical_key',)}
SORT_LABELS = (('-changed', 'Last change'), ('-first_seen', 'First seen'), ('-cvss', 'CVSS'), ('-epss', 'EPSS'),
               ('-kev', 'Added to known exploited'), ('key', 'Identifier'))
WATCH_SWITCH = 'intel_watchlists_enabled'

view_gate = access.require_intel_perm(access.INTEL_VIEW_PERM)
watch_gate = access.require_intel_perm(access.INTEL_VIEW_PERM, WATCH_SWITCH)


def _impact_orgs(request):
    """Customers whose impact the viewer may see (threat_view_details)."""
    if not hasattr(request, '_ti_impact_orgs'):
        request._ti_impact_orgs = access.org_ids(request.user, access.INTEL_IMPACT_PERM)
    return request._ti_impact_orgs


def _has_impact(org_ids):
    return org_ids is None or bool(org_ids)


def _scope(request):
    return 'all' if request.GET.get('scope') == 'all' else 'relevant'


def _query_string(request, drop=('page',)):
    params = request.GET.copy()
    for k in drop:
        params.pop(k, None)
    return params.urlencode()


def _org_names(org_ids):
    from core.models import Organization
    qs = Organization.objects.all()
    if org_ids is not None:
        qs = qs.filter(pk__in=org_ids)
    return list(qs.order_by('name').values_list('pk', 'name')[:500])


def _common(request, active, **ctx):
    ctx.update({'active': active, 'impact_visible': _has_impact(_impact_orgs(request)),
                'watch_on': access.intel_feature_enabled(WATCH_SWITCH)})
    return ctx


# --- 119.13 overview ------------------------------------------------------------------------------

@view_gate
def overview(request):
    org_ids = _impact_orgs(request)
    scope = _scope(request)
    now = timezone.now()
    from . import ti_cache   # 119.29: per viewer scope, bounded TTL, dropped on every ingest
    kpis = ti_cache.cached('kpis', org_ids, lambda: data.overview_kpis(org_ids, scope=scope, now=now), scope)
    sev, sev_total = ti_cache.cached('severity', org_ids, lambda: data.severity_distribution(scope, org_ids), scope)
    statuses, status_total = ti_cache.cached('status', org_ids, lambda: data.status_distribution(org_ids))
    latest = list(data.threats_qs(scope, org_ids).order_by('-last_material_change_at', '-first_seen_at')[:8])
    data.attach_impact(latest, org_ids)
    followed = list(Threat.objects.filter(triage__user=request.user, triage__action__in=triage.PERSONAL,
                                          triage__is_active=True).distinct().order_by('-last_material_change_at')[:6])
    user = request.user
    admin_links = [
        (label, url) for label, url, ok in (
            ('Intelligence sources', 'threat_exposure:ti_sources',
             lambda: access.can_manage_install(user, access.INTEL_MANAGE_SOURCES_PERM)),
            ('Technology catalog', 'threat_exposure:catalog_list',
             lambda: access.can_manage_install(user, access.INTEL_MANAGE_CATALOG_PERM)),
            ('Technology inventory', 'threat_exposure:ti_inventory',
             lambda: access.intel_feature_enabled('intel_impact_enabled') and _has_impact(org_ids)),
            ('Capability registry', 'threat_exposure:ti_capabilities',
             lambda: access.can_manage_install(user, access.INTEL_MANAGE_SOURCES_PERM)),
            ('Module settings', 'threat_exposure:settings',
             lambda: access.can_manage_install(user, 'threat_manage_scoring')),
        ) if ok()]
    return render(request, 'threat_exposure/ti/overview.html', _common(request, 'overview', **{
        'k': kpis, 'scope': scope, 'sev': sev, 'sev_total': sev_total, 'statuses': statuses,
        'status_total': status_total, 'latest': latest,
        'exploited': ti_cache.cached('exploited', org_ids, lambda: data.active_exploitation(scope, org_ids), scope),
        'products': ti_cache.cached('products', org_ids, lambda: data.top_products(org_ids)), 'followed': followed, 'now': now, 'new_days': data.NEW_DAYS,
        'admin_links': admin_links, 'can_sources': any(u == 'threat_exposure:ti_sources' for _l, u in admin_links),
        'all_customers': org_ids is None,
        'customer_count': None if org_ids is None else len(org_ids),
    }))


# --- 119.13 newsfeed ------------------------------------------------------------------------------

@view_gate
def newsfeed(request):
    org_ids = _impact_orgs(request)
    scope = _scope(request)
    view = 'news' if request.GET.get('view') == 'news' else 'threats'
    q = (request.GET.get('q') or '').strip()[:200]
    if view == 'news':
        qs = NewsItem.objects.filter(is_hidden=False).select_related('source', 'threat')
        if q:
            qs = qs.filter(Q(headline__icontains=q) | Q(summary__icontains=q) | Q(cve_ids__icontains=q))
        page = Paginator(qs.order_by('-published_at', '-fetched_at'), FEED_PAGE_SIZE).get_page(request.GET.get('page'))
        rows = list(page.object_list)
    else:
        qs = data.threats_qs(scope, org_ids)
        sev = request.GET.get('severity') or ''
        if sev in data.SEVERITY_ORDER:
            qs = qs.filter(severity=sev)
        if request.GET.get('exploited') == '1':
            qs = qs.filter(data.exploited_q())
        if q:
            qs = qs.filter(Q(canonical_key__icontains=q) | Q(title__icontains=q))
        qs = qs.order_by('-last_material_change_at', '-first_seen_at').prefetch_related(
            Prefetch('news', queryset=NewsItem.objects.filter(is_hidden=False).select_related('source')
                     .order_by('-published_at')),
            Prefetch('advisories', queryset=Advisory.objects.select_related('intel_source').order_by('pk')))
        page = Paginator(qs, FEED_PAGE_SIZE).get_page(request.GET.get('page'))
        rows = list(page.object_list)
        data.attach_impact(rows, org_ids)
        who = data.assignees([t.pk for t in rows], org_ids)
        mine = data.user_flags(request.user, [t.pk for t in rows])
        for t in rows:
            advs = list(t.advisories.all())
            t.products = sorted({f'{a.vendor} {a.product}'.strip() for a in advs if a.product})[:4]
            t.sources = sorted({a.intel_source.label if a.intel_source_id else a.get_source_display()
                                for a in advs})[:4]
            t.headlines = list(t.news.all())[:3]
            t.assignee = who.get(t.pk)
            t.mine = mine.get(t.pk, set())
    return render(request, 'threat_exposure/ti/newsfeed.html', _common(request, 'news', **{
        'page': page, 'rows': rows, 'view': view, 'scope': scope, 'q': q, 'query': _query_string(request),
        'severity': request.GET.get('severity') or '', 'exploited_only': request.GET.get('exploited') == '1',
        'now': timezone.now(), 'severities': data.SEVERITY_ORDER,
    }))


# --- 119.13 CVE explorer --------------------------------------------------------------------------

def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def explorer_queryset(request, org_ids):
    """(queryset, cleaned params) of the explorer; also used by the export."""
    g = request.GET
    p = {k: (g.get(k) or '').strip()[:200] for k in EXPLORER_PARAMS if (g.get(k) or '').strip()}
    scope = 'all' if p.get('scope') == 'all' else 'relevant'
    qs = data.threats_qs(scope, org_ids)
    if p.get('q'):
        t = p['q']
        qs = qs.filter(Q(canonical_key__icontains=t) | Q(title__icontains=t) | Q(aliases__icontains=t)
                       | Q(summary__icontains=t))
    if p.get('severity') in data.SEVERITY_ORDER:
        qs = qs.filter(severity=p['severity'])
    if p.get('exploited') == 'yes':
        qs = qs.filter(data.exploited_q())
    elif p.get('exploited') == 'ransomware':
        qs = qs.filter(kev_ransomware='known')
    elif p.get('exploited') == 'no':
        qs = qs.exclude(data.exploited_q())
    if _float(p.get('cvss')) is not None:
        qs = qs.filter(cvss_score__gte=_float(p['cvss']))
    if _float(p.get('epss')) is not None:
        qs = qs.filter(epss_probability__gte=_float(p['epss']) / 100 if _float(p['epss']) > 1 else _float(p['epss']))
    if p.get('vendor'):
        qs = qs.filter(Q(advisories__vendor__icontains=p['vendor'])
                       | Q(advisories__affected_products__vendor_text__icontains=p['vendor']))
    if p.get('product'):
        qs = qs.filter(Q(advisories__product__icontains=p['product'])
                       | Q(advisories__affected_products__product_text__icontains=p['product']))
    if p.get('industry'):
        qs = qs.filter(industries__icontains=p['industry'])
    if p.get('source'):
        qs = qs.filter(advisories__intel_source__key=p['source'])
    if p.get('published', '').isdigit():
        qs = qs.filter(first_seen_at__gte=timezone.now() - timedelta(days=int(p['published'])))
    # Filters on customer impact: only within the viewer's customers.
    m = data.scoped_matches(org_ids)
    impact_filter = False
    if p.get('customer', '').isdigit():
        cid = int(p['customer'])
        m = m.filter(organization_id=cid) if (org_ids is None or cid in org_ids) else m.none()
        impact_filter = True
    if p.get('location', '').isdigit():
        # 119.15 drill-down by location: only a location of a customer the viewer may see.
        from locations.models import Location
        loc = Location.objects.filter(pk=int(p['location']), organization__isnull=False).first()
        if loc is not None and (org_ids is None or loc.organization_id in org_ids):
            m = m.filter(pk__in=data.scoped_matches({loc.organization_id}).filter(
                data.location_match_q(loc)).values('pk'))
        else:
            m = m.none()
        impact_filter = True
    if p.get('kind') in ('asset', 'software', 'service'):
        m, impact_filter = m.filter(inventory_kind=p['kind']), True
    if p.get('exposure') in dict(EXPOSURE_CHOICES):
        m, impact_filter = m.filter(exposure=p['exposure']), True
    if p.get('confidence') in dict(CONFIDENCE_CHOICES):
        m, impact_filter = m.filter(confidence=p['confidence']), True
    if p.get('origin') in ('documentation', 'rmm'):
        m, impact_filter = m.filter(source=p['origin']), True      # where the inventory evidence came from
    if p.get('status') in dict(INTEL_STATUS_CHOICES):
        m, impact_filter = m.filter(status=p['status']), True
    if p.get('sla') == 'overdue':
        today = timezone.localdate()
        m = m.filter(status__in=OPEN_STATUSES).filter(
            Q(finding__target_date__lt=today) & ~Q(finding__status__in=data.OPEN_FINDING_EXCLUDE)
            | Q(threat__kev_due_date__lt=today))
        impact_filter = True
    if impact_filter:
        qs = qs.filter(pk__in=m.values('threat_id')) if _has_impact(org_ids) else qs.none()
    if p.get('tech') == 'me' or p.get('tech', '').isdigit():
        tech_id = request.user.pk if p['tech'] == 'me' else int(p['tech'])
        tq = ThreatTriage.objects.filter(action='assign', is_active=True, assigned_to_id=tech_id).filter(
            triage.visible_q(org_ids))
        qs = qs.filter(pk__in=tq.values('threat_id'))
    qs = qs.distinct().order_by(*SORTS.get(p.get('sort'), SORTS['-changed']), 'pk')
    return qs, p


@view_gate
def explorer(request):
    org_ids = _impact_orgs(request)
    qs, p = explorer_queryset(request, org_ids)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    rows = list(page.object_list)
    data.attach_impact(rows, org_ids)
    who = data.assignees([t.pk for t in rows], org_ids)
    for t in rows:
        t.assignee = who.get(t.pk)
    return render(request, 'threat_exposure/ti/explorer.html', _common(request, 'explorer', **{
        'page': page, 'rows': rows, 'p': p, 'query': _query_string(request), 'sorts': SORT_LABELS,
        'severities': data.SEVERITY_ORDER, 'statuses': INTEL_STATUS_CHOICES, 'exposures': EXPOSURE_CHOICES,
        'confidences': CONFIDENCE_CHOICES, 'customers': _org_names(org_ids) if _has_impact(org_ids) else [],
        'sources': list(IntelSource.objects.order_by('label').values_list('key', 'label')),
        'can_export': access.holds_anywhere(request.user, EXPORT_PERM),
        'export_query': _query_string(request, drop=('page',)),
    }))


EXPORT_COLUMNS = ('Identifier', 'Title', 'Kind', 'Severity', 'CVSS', 'EPSS (%)', 'Known exploited',
                  'Ransomware use', 'Exploitation', 'Patch available', 'First seen', 'Last material change',
                  'Potentially affected customers', 'Confirmed affected customers', 'Affected items',
                  'Items to verify', 'Remediation progress (%)')


@view_gate
@audited_export('threat_intel_explorer_export')
def explorer_export(request):
    if not access.holds_anywhere(request.user, EXPORT_PERM):
        raise PermissionDenied('This needs the threat_export permission.')
    org_ids = _impact_orgs(request)
    qs, _p = explorer_queryset(request, org_ids)
    rows = list(qs[:EXPORT_LIMIT])
    data.attach_impact(rows, org_ids)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="threat-intelligence.csv"'
    w = csv_safe.writer(response)
    w.writerow(EXPORT_COLUMNS)
    for t in rows:
        i = t.impact
        w.writerow([t.canonical_key, t.title, t.get_kind_display(), t.severity, t.cvss_score or '',
                    round(t.epss_probability * 100, 2) if t.epss_probability is not None else '',
                    'yes' if t.kev_listed else 'no', t.get_kev_ransomware_display() if t.kev_ransomware else '',
                    t.get_exploitation_status_display(),
                    {True: 'yes', False: 'no'}.get(t.patch_available, 'unknown'),
                    t.first_seen_at.date().isoformat() if t.first_seen_at else '',
                    t.last_material_change_at.date().isoformat() if t.last_material_change_at else '',
                    i['potential'], i['confirmed'], i['assets'], i['unverified'],
                    '' if i['progress'] is None else i['progress']])
    return response


# --- 119.14 advisory detail -----------------------------------------------------------------------

def _threat(pk):
    t = get_object_or_404(Threat, pk=pk)
    if t.merged_into_id:
        return t, redirect('threat_exposure:ti_threat', pk=t.merged_into_id)
    return t, None


def _staff_users():
    User = get_user_model()
    return list(User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(profile__user_type='staff')).order_by('first_name', 'last_name', 'username')
        .only('pk', 'username', 'first_name', 'last_name')[:300])


@view_gate
def threat_detail(request, pk):
    t, moved = _threat(pk)
    if moved:
        return moved
    tab = request.GET.get('tab') or 'overview'
    if tab not in dict(TABS):
        raise Http404('No such tab.')
    org_ids = _impact_orgs(request)
    impact_ok = _has_impact(org_ids)
    data.attach_impact([t], org_ids)
    ctx = _common(request, 'explorer', t=t, tab=tab, tabs=TABS, impact_ok=impact_ok,
                  impact_tabs=IMPACT_TABS)
    matches = data.scoped_matches(org_ids).filter(threat=t) if impact_ok else AdvisoryMatch.objects.none()
    if tab == 'overview':
        ctx['news'] = list(t.news.filter(is_hidden=False).select_related('source').order_by('-published_at')[:8])
        ctx['mine'] = data.user_flags(request.user, [t.pk]).get(t.pk, set())
        ctx['triage_rows'] = list(ThreatTriage.objects.filter(threat=t).filter(triage.visible_q(org_ids))
                                  .exclude(action__in=triage.PERSONAL)
                                  .select_related('user', 'assigned_to', 'organization', 'reviewed_by')[:20])
        ctx['reopened'] = any(r.reopened_at for r in ctx['triage_rows'])
        affected_orgs = []
        if impact_ok:
            affected_orgs = list(matches.filter(status__in=OPEN_STATUSES).order_by('organization__name')
                                 .values_list('organization_id', 'organization__name').distinct()[:200])
        user = request.user
        manage_ids = access.org_ids(user, triage.MANAGE_PERM)
        dismiss_ids = access.org_ids(user, triage.DISMISS_PERM)
        ctx['workflow_orgs'] = [(oid, name) for oid, name in affected_orgs
                                if manage_ids is None or oid in manage_ids]
        ctx['dismiss_orgs'] = [(oid, name) for oid, name in affected_orgs
                               if dismiss_ids is None or oid in dismiss_ids]
        ctx['workflow_all'] = access.can_manage_install(user, triage.MANAGE_PERM)
        ctx['dismiss_all'] = access.can_manage_install(user, triage.DISMISS_PERM)
        ctx['assignees'] = _staff_users() if (ctx['workflow_orgs'] or ctx['workflow_all']) else []
        ctx['providers'] = sorted((t.provenance or {}).get('sources', []) if isinstance(t.provenance, dict)
                                  else [], key=str)[:10]
    elif tab == 'impact' and impact_ok:
        from .ai import intel_assists   # 119.27 OPTIONAL AI: link only while an intelligence AI switch is on
        ctx['ti_ai_on'] = intel_assists.any_on()
        ctx['impact_rows'] = list(matches.order_by().values('organization_id', 'organization__name').annotate(
            confirmed=Count('pk', filter=Q(status='confirmed_affected')),
            potential=Count('pk', filter=Q(status='potentially_affected')),
            unverified=Count('pk', filter=Q(status__in=data.UNCERTAIN)),
            done=Count('pk', filter=Q(status__in=('remediated', 'mitigated', 'not_affected'))),
            internet=Count('pk', filter=Q(exposure='internet_facing', status__in=OPEN_STATUSES)),
        ).order_by('-confirmed', '-potential', 'organization__name')[:200])
    elif tab in ('assets', 'evidence', 'exposure') and impact_ok:
        qs = matches.select_related('organization', 'asset', 'external_service', 'manual_by').order_by(
            'organization__name', 'status', 'inventory_label')
        if tab == 'exposure':
            ctx['exposure_counts'] = list(matches.filter(status__in=OPEN_STATUSES).order_by().values('exposure')
                                          .annotate(n=Count('pk')).order_by('-n'))
            qs = qs.filter(status__in=OPEN_STATUSES)
        if tab == 'evidence':
            qs = qs.prefetch_related('inventory_observations')
        page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
        rows = list(page.object_list)
        sensitive = access.org_ids(request.user, access.INTEL_SENSITIVE_PERM)
        from .views_intel import _decorate
        _decorate(rows)
        for m in rows:
            m.why = data.match_explanation(m)
            m.show_raw = sensitive is None or m.organization_id in sensitive
            m.needs_info = m.status in data.UNCERTAIN
        ctx.update(page=page, rows=rows, query=f'tab={tab}')
    elif tab == 'remediation':
        advs = list(t.advisories.prefetch_related('affected_products').order_by('pk'))
        ctx['advisories'] = advs
        ctx['fixed'] = sorted({str(v) for a in advs for ap in a.affected_products.all()
                               for v in (ap.fixed_versions or [])} | {a.fixed_version for a in advs if a.fixed_version})
        ctx['campaigns'] = list(RemediationCampaign.objects.filter(threat=t).order_by('-created_at')[:10])
    elif tab == 'tickets' and impact_ok:
        ctx['finding_rows'] = list(matches.exclude(finding__isnull=True).select_related(
            'organization', 'finding__ticket', 'finding__responsible_technician').order_by(
            'organization__name')[:200])
    elif tab == 'timeline':
        ctx['events'] = _threat_timeline(t, org_ids, matches)
    elif tab == 'sources':
        ctx['advisories'] = list(t.advisories.select_related('intel_source').order_by('pk'))
        ctx['linked'] = list(t.linked_advisories.select_related('intel_source').exclude(threat=t).order_by('pk')[:50])
    # 119.6: NVD's terms ask for its notice wherever its data is shown.
    if any(str(src).startswith('nvd') for src in ((t.provenance or {}).get('sources') or ())):
        from .sources.builtin import NVD_NOTICE
        ctx['nvd_notice'] = NVD_NOTICE
    return render(request, 'threat_exposure/ti/threat.html', ctx)


def _threat_timeline(t, org_ids, matches):
    ev = [{'at': t.first_seen_at, 'text': 'First seen in the advisory store'}]
    if t.kev_date_added:
        ev.append({'at': t.kev_date_added, 'text': 'Added to the known exploited vulnerabilities catalog'})
    if t.exploitation_at:
        ev.append({'at': t.exploitation_at, 'text': 'Exploitation reported'})
    for r in AdvisoryRevision.objects.filter(advisory__threat=t).select_related('advisory').order_by('-at')[:30]:
        ev.append({'at': r.at, 'text': f'{r.advisory.key} revised ({", ".join(sorted(r.changes)) or "minor"})'})
    for r in ThreatTriage.objects.filter(threat=t).filter(triage.visible_q(org_ids)).exclude(
            action__in=triage.PERSONAL).select_related('user', 'organization')[:30]:
        where = r.organization.name if r.organization_id else 'every customer'
        ev.append({'at': r.created_at, 'text': f'{r.get_action_display()} for {where} by '
                                               f'{r.user.get_username() if r.user else "a team"}'})
        if r.reopened_at:
            ev.append({'at': r.reopened_at, 'text': f'{r.get_action_display()} reopened: {r.reopen_reason}'})
    for m in matches.order_by('first_seen_at').values('organization__name', 'first_seen_at', 'inventory_label')[:30]:
        ev.append({'at': m['first_seen_at'], 'text': f'{m["organization__name"]}: {m["inventory_label"]} flagged'})
    def key(e):
        at = e['at']
        if isinstance(at, date) and not isinstance(at, datetime):
            at = timezone.make_aware(datetime.combine(at, time.min))
        return at
    return sorted(ev, key=key, reverse=True)


@view_gate
@require_POST
@audited_change('threat_intel_triage')
def threat_triage(request, pk):
    t, _moved = _threat(pk)
    action = request.POST.get('action') or ''
    org = None
    org_id = request.POST.get('org') or ''
    if org_id and org_id != 'all':
        from core.models import Organization
        if not org_id.isdigit():
            raise Http404()
        org = get_object_or_404(Organization, pk=int(org_id))
    assignee = None
    if action == 'assign' and (request.POST.get('assignee') or '').isdigit():
        assignee = get_user_model().objects.filter(pk=int(request.POST['assignee']), is_active=True).first()
    try:
        row, created = triage.act(request.user, t, action, org=org, reason=request.POST.get('reason', ''),
                                  assignee=assignee, request=request)
        label = dict(ThreatTriage._meta.get_field('action').choices).get(action, action)
        messages.success(request, f'{t.canonical_key}: {label} {"recorded" if created else "removed"}.')
    except PermissionDenied:
        raise
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    nxt = request.POST.get('next') or ''
    if nxt in ('news', 'explorer', 'overview'):
        return redirect(f'threat_exposure:ti_{nxt}')
    return redirect('threat_exposure:ti_threat', pk=t.pk)


@view_gate
def dismissals(request):
    org_ids = access.org_ids(request.user, triage.DISMISS_PERM)
    state = request.GET.get('state') or 'review'
    qs = ThreatTriage.objects.filter(action='dismiss').filter(triage.visible_q(org_ids))
    if state == 'review':
        qs = qs.filter(is_active=True, reviewed_at__isnull=True)
    elif state == 'reviewed':
        qs = qs.filter(is_active=True, reviewed_at__isnull=False)
    elif state == 'reopened':
        qs = qs.filter(reopened_at__isnull=False)
    elif state != 'all':
        state = 'review'
        qs = qs.filter(is_active=True, reviewed_at__isnull=True)
    page = Paginator(qs.select_related('threat', 'organization', 'user', 'reviewed_by').order_by('-created_at'),
                     PAGE_SIZE).get_page(request.GET.get('page'))
    rows = list(page.object_list)
    everywhere = access.can_manage_install(request.user, triage.DISMISS_PERM)
    for r in rows:
        allowed = everywhere if r.organization_id is None else (org_ids is None or r.organization_id in org_ids)
        r.can_review = r.is_active and not r.reviewed_at and r.user_id != request.user.pk and allowed
        r.can_withdraw = r.is_active and (r.user_id == request.user.pk or allowed)
    return render(request, 'threat_exposure/ti/dismissals.html', _common(request, 'dismissals', **{
        'page': page, 'rows': rows, 'state': state, 'query': f'state={state}',
    }))


@view_gate
@require_POST
@audited_change('threat_intel_triage')
def triage_row_action(request, pk, action):
    org_ids = access.org_ids(request.user, triage.DISMISS_PERM) if action == 'review' else _impact_orgs(request)
    qs = ThreatTriage.objects.filter(triage.visible_q(org_ids)).select_related('threat', 'organization')
    row = get_object_or_404(qs, pk=pk)
    try:
        if action == 'review':
            triage.review(request.user, row, request=request)
            messages.success(request, f'{row.threat.canonical_key}: dismissal reviewed.')
        elif action == 'withdraw':
            triage.revoke(request.user, row, request=request)
            messages.success(request, f'{row.threat.canonical_key}: {row.get_action_display()} withdrawn.')
        else:
            raise Http404()
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    if request.POST.get('next') == 'threat':
        return redirect('threat_exposure:ti_threat', pk=row.threat_id)
    return redirect('threat_exposure:ti_dismissals')


# --- 119.19 watchlists and briefings --------------------------------------------------------------

def _watchlist(request, pk):
    return get_object_or_404(W.visible_watchlists(request.user), pk=pk)


@watch_gate
def watchlist_list(request):
    org_ids = _impact_orgs(request)
    lists = list(W.visible_watchlists(request.user).select_related('owner', 'team')
                 .annotate(n=Count('entries')).order_by('name'))
    subs = list(BriefingSubscription.objects.filter(user=request.user).select_related('watchlist'))
    return render(request, 'threat_exposure/ti/watchlists.html', _common(request, 'watchlists', **{
        'lists': lists, 'subs': subs, 'suggestions': W.suggestions(org_ids),
        'can_manage': W.may_manage(request.user), 'frequencies': BRIEFING_FREQUENCIES, 'channels': BRIEFING_CHANNELS,
        'visibilities': WATCH_VISIBILITY, 'can_share': access.can_manage_install(request.user, W.MANAGE_PERM),
        'teams': _teams(request.user),
    }))


def _teams(user):
    try:
        from tech_access.models import TechnicianGroup
    except Exception:  # noqa: BLE001
        return []
    qs = TechnicianGroup.objects.all() if user.is_superuser else TechnicianGroup.objects.filter(members=user)
    return list(qs.order_by('name').values_list('pk', 'name')[:100])


def _save_watchlist(request, wl=None):
    name = (request.POST.get('name') or '').strip()[:160]
    if not name:
        raise ValidationError('Enter a name.')
    visibility = request.POST.get('visibility') or 'private'
    if visibility not in dict(WATCH_VISIBILITY):
        raise ValidationError('Choose who sees the watchlist.')
    if visibility != 'private' and not access.can_manage_install(request.user, W.MANAGE_PERM):
        raise PermissionDenied('Sharing a watchlist needs the permission for every customer.')
    team_id = None
    if visibility == 'team':
        tid = request.POST.get('team') or ''
        if not tid.isdigit() or int(tid) not in {pk for pk, _n in _teams(request.user)}:
            raise ValidationError('Choose a team you belong to.')
        team_id = int(tid)
    created = wl is None
    if created:
        wl = Watchlist(owner=request.user)
    wl.name = name
    wl.description = (request.POST.get('description') or '').strip()[:2000]
    wl.visibility = visibility
    wl.team_id = team_id
    wl.save()
    from . import audit
    audit.record(request.user, 'create' if created else 'update', wl, f'Watchlist "{wl.name}" saved',
                 event='threat_intel_watchlist', organization=None, request=request)
    return wl


@watch_gate
@require_POST
@audited_change('threat_intel_watchlist')
def watchlist_new(request):
    if not W.may_manage(request.user):
        raise PermissionDenied('This needs the threat_manage_watchlists permission.')
    try:
        wl = _save_watchlist(request)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('threat_exposure:ti_watchlists')
    messages.success(request, f'Watchlist "{wl.name}" created. Add what it watches.')
    return redirect('threat_exposure:ti_watchlist', pk=wl.pk)


@watch_gate
def watchlist_detail(request, pk):
    wl = _watchlist(request, pk)
    org_ids = _impact_orgs(request)
    entries = W.visible_entries(wl, org_ids)
    page = Paginator(W.matching_threats(wl, org_ids), FEED_PAGE_SIZE).get_page(request.GET.get('page'))
    rows = list(page.object_list)
    data.attach_impact(rows, org_ids)
    can_edit = W.may_edit(request.user, wl)
    from .models import Manufacturer, Product
    return render(request, 'threat_exposure/ti/watchlist.html', _common(request, 'watchlists', **{
        'wl': wl, 'entries': entries, 'page': page, 'rows': rows, 'can_edit': can_edit, 'kinds': WATCH_ENTRY_KINDS,
        'visibilities': WATCH_VISIBILITY, 'teams': _teams(request.user),
        'can_share': access.can_manage_install(request.user, W.MANAGE_PERM),
        'customers': _org_names(org_ids) if (can_edit and _has_impact(org_ids)) else [],
        'manufacturers': list(Manufacturer.objects.filter(is_active=True).order_by('name')
                              .values_list('pk', 'name')[:500]) if can_edit else [],
        'products': list(Product.objects.select_related('manufacturer').order_by('manufacturer__name', 'name')
                         .values_list('pk', 'manufacturer__name', 'name')[:1000]) if can_edit else [],
        'subscribed': BriefingSubscription.objects.filter(user=request.user, watchlist=wl).exists(),
        'frequencies': BRIEFING_FREQUENCIES, 'channels': BRIEFING_CHANNELS,
    }))


@watch_gate
@require_POST
@audited_change('threat_intel_watchlist')
def watchlist_edit(request, pk):
    wl = _watchlist(request, pk)
    if not W.may_edit(request.user, wl):
        raise PermissionDenied('You may not change this watchlist.')
    if request.POST.get('delete') == '1':
        from . import audit
        audit.record(request.user, 'delete', wl, f'Watchlist "{wl.name}" deleted', event='threat_intel_watchlist',
                     organization=None, request=request)
        wl.delete()
        messages.success(request, 'Watchlist deleted.')
        return redirect('threat_exposure:ti_watchlists')
    try:
        _save_watchlist(request, wl)
        messages.success(request, 'Watchlist saved.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('threat_exposure:ti_watchlist', pk=wl.pk)


@watch_gate
@require_POST
@audited_change('threat_intel_watchlist')
def watchlist_entry(request, pk):
    wl = _watchlist(request, pk)
    if not W.may_edit(request.user, wl):
        raise PermissionDenied('You may not change this watchlist.')
    from . import audit
    remove = request.POST.get('remove') or ''
    if remove.isdigit():
        entry = get_object_or_404(WatchlistEntry, pk=int(remove), watchlist=wl)
        audit.record(request.user, 'delete', wl, f'Watchlist "{wl.name}": {entry} removed',
                     event='threat_intel_watchlist', organization=None, request=request)
        entry.delete()
        return redirect('threat_exposure:ti_watchlist', pk=wl.pk)
    kind = request.POST.get('kind') or ''
    if kind not in dict(WATCH_ENTRY_KINDS):
        messages.error(request, 'Choose what to watch.')
        return redirect('threat_exposure:ti_watchlist', pk=wl.pk)
    entry = WatchlistEntry(watchlist=wl, kind=kind, value=(request.POST.get('value') or '').strip()[:200])
    ref = request.POST.get('ref') or ''
    try:
        if kind in ('customer', 'customer_group'):
            org_ids = _impact_orgs(request)
            if not ref.isdigit() or (org_ids is not None and int(ref) not in org_ids):
                raise ValidationError('Choose one of your customers.')
            entry.organization_id = int(ref)
            if wl.visibility != 'private':
                raise ValidationError('Customer entries are only allowed on private watchlists.')
        elif kind == 'manufacturer':
            if not ref.isdigit():
                raise ValidationError('Choose a manufacturer.')
            from .models import Manufacturer
            entry.manufacturer = get_object_or_404(Manufacturer, pk=int(ref))
        elif kind == 'product':
            if not ref.isdigit():
                raise ValidationError('Choose a product.')
            from .models import Product
            entry.product = get_object_or_404(Product, pk=int(ref))
        elif kind == 'threat':
            entry.threat = Threat.objects.filter(canonical_key__iexact=entry.value).first()
        elif kind == 'cve':
            entry.value = entry.value.upper()
            from .models.intel import CVE_RE
            if not CVE_RE.match(entry.value):
                raise ValidationError('Enter a CVE id such as CVE-2026-12345.')
        elif kind == 'category' and entry.value not in dict(THREAT_KINDS):
            raise ValidationError('Choose a threat category.')
        entry.full_clean()
        entry.save()
        audit.record(request.user, 'update', wl, f'Watchlist "{wl.name}": {entry} added',
                     event='threat_intel_watchlist', organization=None, request=request)
        messages.success(request, 'Added to the watchlist.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('threat_exposure:ti_watchlist', pk=wl.pk)


@watch_gate
@require_POST
@audited_change('threat_intel_watchlist')
def watchlist_adopt(request):
    """Create a private watchlist from the chosen suggestions (products only,
    and only products of the viewer's own customers' inventory)."""
    if not W.may_manage(request.user):
        raise PermissionDenied('This needs the threat_manage_watchlists permission.')
    allowed = {r['product_id'] for r in W.suggestions(_impact_orgs(request), limit=50)}
    chosen = [int(v) for v in request.POST.getlist('product') if v.isdigit() and int(v) in allowed]
    if not chosen:
        messages.error(request, 'Choose at least one suggested product.')
        return redirect('threat_exposure:ti_watchlists')
    wl = Watchlist.objects.create(name=(request.POST.get('name') or 'Products in my customers\' inventory')[:160],
                                  owner=request.user, visibility='private',
                                  description='Created from suggested watchlists (current customer inventory).')
    WatchlistEntry.objects.bulk_create([WatchlistEntry(watchlist=wl, kind='product', product_id=p) for p in chosen])
    from . import audit
    audit.record(request.user, 'create', wl, f'Watchlist "{wl.name}" created from {len(chosen)} suggestion(s)',
                 event='threat_intel_watchlist', organization=None, request=request)
    messages.success(request, f'Watchlist "{wl.name}" created with {len(chosen)} product(s).')
    return redirect('threat_exposure:ti_watchlist', pk=wl.pk)


@watch_gate
@require_POST
@audited_change('threat_intel_briefing')
def briefing_subscribe(request):
    from . import audit
    remove = request.POST.get('remove') or ''
    if remove.isdigit():
        sub = get_object_or_404(BriefingSubscription, pk=int(remove), user=request.user)
        audit.record(request.user, 'delete', sub, 'Briefing subscription removed', event='threat_intel_briefing',
                     organization=None, request=request)
        sub.delete()
        messages.success(request, 'Briefing removed.')
        return redirect('threat_exposure:ti_watchlists')
    freq = request.POST.get('frequency') or 'daily'
    channel = request.POST.get('channel') or 'email'
    if freq not in dict(BRIEFING_FREQUENCIES) or channel not in dict(BRIEFING_CHANNELS):
        messages.error(request, 'Choose how often and how.')
        return redirect('threat_exposure:ti_watchlists')
    wl = None
    wid = request.POST.get('watchlist') or ''
    if wid.isdigit():
        wl = _watchlist(request, int(wid))
    sub, created = BriefingSubscription.objects.get_or_create(user=request.user, watchlist=wl, frequency=freq,
                                                              channel=channel)
    audit.record(request.user, 'create', sub, f'Briefing subscription: {freq} by {channel}'
                 + (f' for "{wl.name}"' if wl else ''), event='threat_intel_briefing', organization=None,
                 request=request)
    messages.success(request, 'Briefing subscribed.' if created else 'You already receive that briefing.')
    if wl is not None and request.POST.get('next') == 'watchlist':
        return redirect('threat_exposure:ti_watchlist', pk=wl.pk)
    return redirect('threat_exposure:ti_watchlists')


@watch_gate
def briefings(request):
    page = Paginator(ThreatBriefing.objects.filter(user=request.user).order_by('-created_at'), 20) \
        .get_page(request.GET.get('page'))
    rows = list(page.object_list)
    unread = [b.pk for b in rows if b.read_at is None]
    if unread:
        ThreatBriefing.objects.filter(pk__in=unread, user=request.user).update(read_at=timezone.now())
    return render(request, 'threat_exposure/ti/briefings.html', _common(request, 'briefings', **{
        'page': page, 'rows': rows, 'unread': set(unread),
    }))
