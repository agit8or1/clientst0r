"""MSP-wide Threat & Exposure dashboard pages (118.19, section 23).

    /threat-exposure/dashboard/                     widgets and the named queries
    /threat-exposure/dashboard/customers/           the sortable, paginated customer table;
                                                    ?query=<key> opens a named query
    /threat-exposure/dashboard/customers/export.csv the table as CSV (threat_export, audited first)

Access: login, the module switch, the "MSP risk dashboard" switch and
threat_view_global_dashboard at one customer or more. Every count, list and
export covers only the customers where the viewer holds that permission
(threat_exposure.dashboard). Saved filters are core.SavedView rows on the
`threat_dashboard` list (core.workspace.SAVED_VIEW_LISTS).
"""
from __future__ import annotations

from functools import wraps
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from core import csv_safe
from . import access
from . import dashboard as D
from . import dashboard_queries as Q

try:  # release 893 (117.50): the audit entry is written before the file leaves
    from audit.guard import audited_export
except ImportError:  # pragma: no cover
    audited_export = None

PAGE_SIZE = 50
FILTER_PARAMS = ('q', 'band', 'industry', 'tech', 'assessed', 'change', 'query', 'sort')
EXPORT_COLUMNS = ('Customer', 'Industry', 'Overall risk', 'Risk band', 'External risk', 'Internal risk',
                  'Identity risk', 'Endpoint risk', 'Remote access risk', 'Critical findings',
                  'Assessment completeness (%)', 'Confidence (%)', '30-day change', 'Change kind',
                  'Last assessment', 'Assigned technician')


def require_dashboard(view):
    """Login, module on, dashboard switch on and the dashboard permission at
    one customer or more; the view gets `request.threat_allowed`."""
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not access.module_enabled() or not access.feature_enabled('msp_dashboard_enabled'):
            raise Http404('The Threat & Exposure dashboard is turned off.')
        allowed = D.allowed_orgs(request.user)
        if allowed is not None and not allowed:
            raise PermissionDenied('This needs the threat_view_global_dashboard permission.')
        request.threat_allowed = allowed
        return view(request, *args, **kwargs)
    return wrapped


def _params(request):
    return {k: request.GET.get(k, '') for k in FILTER_PARAMS if request.GET.get(k)}


def _query(request):
    key = request.GET.get('query') or ''
    if key and key not in Q.QUERIES:
        raise Http404('No such query.')
    return Q.QUERIES.get(key)


def _table(request, allowed, now):
    params = _params(request)
    query = _query(request)
    matched = Q.customer_ids(query, allowed, now) if query is not None else None
    rows = D.customer_rows(allowed, now)
    filtered = D.filter_rows(rows, params, matched)
    filtered, sort = D.sort_rows(filtered, params.get('sort'))
    return rows, filtered, sort, params, query, matched


def _export_allowed(user, allowed):
    exp = access.org_ids(user, D.EXPORT_PERM)
    if exp is None:
        return allowed
    return exp if allowed is None else (exp & allowed)


@require_dashboard
def dashboard_home(request):
    now = timezone.now()
    allowed = request.threat_allowed
    data = D.dashboard_data(allowed, now)
    export_scope = _export_allowed(request.user, allowed)
    return render(request, 'threat_exposure/dashboard/home.html', {
        'd': data, 'queries': Q.QUERY_LIST, 'band_labels': D.BAND_LABELS, 'now': now,
        'scope_all': allowed is None, 'scope_count': data['total'],
        'can_export': export_scope is None or bool(export_scope),
    })


@require_dashboard
def dashboard_customers(request):
    now = timezone.now()
    allowed = request.threat_allowed
    rows, filtered, sort, params, query, matched = _table(request, allowed, now)
    page = Paginator(filtered, PAGE_SIZE).get_page(request.GET.get('page'))
    records = []
    if query is not None:
        records = Q.records(query, allowed, now=now, org_ids={r.org_id for r in filtered})
    base = {k: v for k, v in params.items() if k != 'sort'}
    export_scope = _export_allowed(request.user, allowed)
    industries = sorted({r.industry for r in rows if r.industry}, key=str.lower)
    return render(request, 'threat_exposure/dashboard/customers.html', {
        'page': page, 'rows': page.object_list, 'total': len(filtered), 'all_total': len(rows),
        'sort': sort, 'params': params, 'base_query': urlencode(base), 'full_query': urlencode(params),
        'query': query, 'queries': Q.QUERY_LIST, 'records': records, 'columns': D.CATEGORY_COLUMNS,
        'bands': [(b, D.BAND_LABELS[b]) for b in D.BAND_ORDER], 'industries': industries,
        'can_export': export_scope is None or bool(export_scope), 'window_days': D.CHANGE_WINDOW_DAYS,
        'matched_count': len(matched) if matched is not None else None,
    })


def _fmt(v):
    return '' if v is None else v


def _export_csv(request):
    now = timezone.now()
    allowed = _export_allowed(request.user, request.threat_allowed)
    _rows, filtered, _sort, _params_, _query_, _m = _table(request, allowed, now)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="threat-exposure-customers-{now:%Y%m%d}.csv"'
    w = csv_safe.writer(response)  # customer names and labels are user-entered: neutralise formulas
    w.writerow(EXPORT_COLUMNS)
    for r in filtered:
        cats = [c[3] if c[3] is not None else c[5] for c in r.categories]
        w.writerow([r.name, r.industry, _fmt(r.score) if r.scored else r.band_label, r.band_label, *cats,
                    r.critical_findings,
                    '' if r.completeness is None else round(r.completeness),
                    '' if r.confidence is None else round(r.confidence),
                    '' if r.change is None else f'{r.change:+d}', r.change_kind,
                    r.last_assessment.strftime('%Y-%m-%d') if r.last_assessment else '', r.technician])
    return response


_guarded_export = (audited_export('threat_exposure_export', object_type='threat_exposure.dashboard')(_export_csv)
                   if audited_export is not None else _export_csv)


@require_dashboard
def dashboard_export(request):
    """The filtered customer table as CSV: threat_export (at the customers
    exported) is required, and the audit entry is written before the file
    leaves; when it cannot be written nothing is sent (117.50)."""
    scope = _export_allowed(request.user, request.threat_allowed)
    if scope is not None and not scope:
        raise PermissionDenied('Exporting needs the threat_export permission.')
    return _guarded_export(request)
