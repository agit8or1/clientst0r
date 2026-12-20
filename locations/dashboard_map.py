"""152.6: the dashboard's client locations map widget.

Widget contract (core.dashboard_widgets registers these):

    gate_map(request)                       may this request see the map here?
    build_map(request, org, size, settings) context for core/dashboard/_w_map.html

The marker data is not in the fragment: static/js/dashboard_map.js fetches it
from map_data (locations:dashboard_map_data), which re-checks everything the
gate checks and reads only the customers this request reaches:

    inside a customer     that customer, when the viewer holds assets_view
                          there (locations follow the assets_* flags)
    Global View           MSP staff and superusers only, with the global map
                          switched on (global_locations_map_enabled); the
                          customers reached (core.tenancy) that also hold
                          assets_view (a scoped technician gets their scope)

Each status source is read only for the customers the viewer may read it in
(tickets_view for tickets, the RMM visibility scope for devices and alerts,
view_backup_status for backup alerts); a customer user gets the WAN source
only. The map position the user leaves is saved per user and per view
(locations.DashboardMapView) by map_view_save.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import site_status as ss

# Sites drawn at most (the endpoint says when it stopped there).
MAX_SITES = 5000
FILTERS = ('all', 'critical', 'warning', 'healthy', 'unknown', 'tickets', 'visits', 'customer')


def _dw():
    from core import dashboard_widgets as dw
    return dw


def _url(name, *args, query=''):
    try:
        u = reverse(name, args=args)
    except NoReverseMatch:
        return ''
    return f'{u}?{query}' if query else u


def _settings():
    from core.models import SystemSetting
    return SystemSetting.get_settings_for_request()


def _staff(request):
    return bool(request.user.is_superuser or _dw().is_staff(request))


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

class Scope:
    """What this request may draw: `orgs` is ss.ALL or a set of customer ids."""

    def __init__(self, org, orgs, staff, view_key):
        self.org, self.orgs, self.staff, self.view_key = org, orgs, staff, view_key


def _perm_orgs(request, org, perm):
    """ss.ALL / set of customer ids where `perm` holds and the request reaches."""
    dw = _dw()
    if org is not None:
        return {org.pk} if dw.org_perm(request, perm) else set()
    from core.dashboard_global import org_ids_for
    ids = org_ids_for(request, perm)
    return ss.ALL if ids is None else set(ids)


def _within(a, b):
    if a is ss.ALL:
        return b
    if b is ss.ALL:
        return a
    return set(a) & set(b)


def map_scope(request, view=None):
    """Scope for this request, or None when the map is not available.

    `view` None follows the dashboard (the selected customer, or Global View
    when none is selected); the location pages' older endpoints (152.30) ask
    for 'org' (the selected customer only) or 'global' (every customer in
    reach, also while a customer is selected) and get the same checks."""
    user = request.user
    if not user.is_authenticated:
        return None
    s = _settings()
    if not getattr(s, 'locations_map_enabled', True):
        return None
    dw = _dw()
    if not dw.path_ok(request, _url('locations:location_list') or '/locations/'):
        return None
    org = None if view == 'global' else dw.current_org(request)
    staff = _staff(request)
    if org is None:
        if view == 'org':
            return None
        if view == 'global':
            allowed = staff
        else:
            from core.dashboard_global import gate_global
            allowed = gate_global(request)
        if not (allowed and s.global_locations_map_enabled):
            return None
        orgs = _perm_orgs(request, None, 'assets_view')
        if orgs is not ss.ALL and not orgs:
            return None
        return Scope(None, orgs, staff, 'global')
    if not dw.org_perm(request, 'assets_view'):
        return None
    return Scope(org, {org.pk}, staff, f'org:{org.pk}')


def _mask_owner(scope, r):
    """A shared site reached through an associated customer: never name (or
    link to) an owner the viewer does not reach."""
    if scope.org is not None:
        if r['organization_id'] != scope.org.pk:
            r['organization_id'], r['organization__name'] = scope.org.pk, scope.org.name
    elif scope.orgs is not ss.ALL and r['organization_id'] not in scope.orgs:
        r['organization_id'], r['organization__name'] = None, ''


def _locations(scope):
    from .models import Location
    qs = Location.objects.exclude(status='closed')
    if scope.orgs is ss.ALL:
        return qs.filter(Q(organization__isnull=True) | Q(organization__is_active=True))
    ids = list(scope.orgs)
    return qs.filter(Q(organization_id__in=ids, organization__is_active=True)
                     | Q(is_shared=True, associated_organizations__id__in=ids)).distinct()


def _access(request, scope):
    if not scope.staff:
        return ss.Access(wan=scope.orgs)
    dw = _dw()
    org = scope.org
    tickets = None
    if dw.psa_on(request):
        tickets = _within(scope.orgs, _perm_orgs(request, org, 'tickets_view'))
    rmm = None
    from integrations.rmm_visibility import rmm_scope
    rs = rmm_scope(request.user)
    if not rs.empty:
        within = None if scope.orgs is ss.ALL else list(scope.orgs)
        rmm = rs.q('', within)
    from backup_monitoring.access import VIEW
    backups = _within(scope.orgs, _perm_orgs(request, org, VIEW))
    # 152.31: website monitors linked to a site, where monitoring_view holds.
    monitors = _within(scope.orgs, _perm_orgs(request, org, 'monitoring_view'))
    return ss.Access(wan=scope.orgs, tickets=_norm(tickets), rmm=rmm, backups=_norm(backups),
                     monitors=_norm(monitors))


def _norm(ids):
    """ss.ALL stays; an empty set or None means the source is off."""
    return ids if ids is ss.ALL else (set(ids) if ids else None)


# ---------------------------------------------------------------------------
# Widget contract
# ---------------------------------------------------------------------------

def gate_map(request):
    return _dw()._memo(request, 'loc_map_scope', lambda: map_scope(request)) is not None


def build_map(request, org, size=None, settings=None):
    scope = map_scope(request)
    if scope is None:
        return None
    s = _settings()
    settings = settings if isinstance(settings, dict) else {}
    flt = settings.get('filter') if settings.get('filter') in FILTERS else 'all'
    size = size if isinstance(size, dict) else {}
    return {
        'data_url': _url('locations:dashboard_map_data'),
        'view_url': _url('locations:dashboard_map_view'),
        'more_url': _url('locations:location_list'),
        'missing_url': _url('locations:location_list', query='coords=missing'),
        'default_zoom': s.map_default_zoom,
        'dragging': s.map_dragging_enabled,
        'filter': flt,
        'global_view': scope.org is None,
        'compact': int(size.get('h') or 0) and int(size.get('h') or 0) < 5,
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

# Popup links (audit 2026-12-16, 152.72): each site carries only the keys of
# the links its viewer may follow ("acts"); the URLs come once per response as
# templates ("actions": {site} / {org} / {lat} / {lng} filled in by
# static/js/dashboard_map.js). Reversing six URLs per site was half of the
# endpoint's time and the full URLs most of its size.
_SITE, _ORG = 2147480001, 2147480002
ACTION_LABELS = (
    ('c360', 'Client 360', False), ('assets', 'Site and assets', False), ('site', 'Site sheet', False),
    ('monitoring', 'Monitoring', False), ('tickets', 'Tickets', False), ('new_ticket', 'New ticket', False),
    ('directions', 'Directions', True),
)
DIRECTIONS_URL = 'https://www.openstreetmap.org/directions?to={lat}%2C{lng}'


def _template(url):
    return url.replace(str(_SITE), '{site}').replace(str(_ORG), '{org}')


def action_templates():
    """{key: URL template} for the popup links (only routes that exist)."""
    urls = {
        'c360': _url('accounts:organization_detail', _ORG),
        'assets': _url('locations:location_detail', _SITE),
        'site': _url('customer360:site_sheet', _ORG, _SITE),
        'monitoring': _url('locations:wan_list', _SITE),
        'tickets': _url('psa:ticket_list', query=f'site={_SITE}'),
        'new_ticket': _url('psa:ticket_create', query=f'client={_ORG}'),
    }
    out = {k: _template(u) for k, u in urls.items() if u}
    out['directions'] = DIRECTIONS_URL
    return out


def _actions(request, scope, access, row, st, templates):
    """Keys of the links the viewer may follow from the popup (every page
    re-checks), in display order."""
    org_id = row['org_id']
    acts = ['assets']
    if scope.staff and org_id:
        acts = ['c360', 'assets', 'site']
    if st.get('wans'):
        acts.append('monitoring')
    if org_id and _in(access.tickets, org_id):
        acts.append('tickets')
        if _in(_ticket_create_orgs(request, scope), org_id):
            acts.append('new_ticket')
    acts.append('directions')
    return [k for k in acts if k in templates]


def _in(ids, org_id):
    return ids is ss.ALL or (bool(ids) and org_id in ids)


def _ticket_create_orgs(request, scope):
    def compute():
        return _within(scope.orgs, _perm_orgs(request, scope.org, 'tickets_create'))
    return _dw()._memo(request, 'loc_map_tcreate', compute)


def _drawn_sites(mapped_qs, last):
    """Subquery of the mapped sites up to `last` (organization name, site
    name: the last site drawn) in the map's order, with the sites of no
    customer: every site drawn plus at most a few more (ties with the last
    one, sites without a customer wherever the database sorts them), whose
    rows site_status.compute ignores. A LIMIT in an IN subquery is not
    portable (MariaDB and MySQL refuse it); every site id bound into every
    source query cost more than the queries (152.78)."""
    org_name, name = last
    if org_name is None:
        return mapped_qs.order_by().values('id')
    return mapped_qs.filter(
        Q(organization__name__lt=org_name) | Q(organization__name=org_name, name__lte=name)
        | Q(organization__isnull=True)).order_by().values('id')


# The site signature's encoding (json.dumps(row, sort_keys=True, default=str)),
# made once instead of once per site.
_SIG_JSON = json.JSONEncoder(sort_keys=True, default=str).encode


@login_required
@require_GET
def map_data(request):
    """Sites with coordinates and their status, for the dashboard map."""
    scope = map_scope(request)
    if scope is None:
        return JsonResponse({'error': 'The client locations map is not available here.'}, status=403)
    qs = _locations(scope)
    mapped_qs = qs.filter(latitude__isnull=False, longitude__isnull=False)
    missing = qs.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True)).count()
    rows = list(mapped_qs.order_by('organization__name', 'name').values(
        'id', 'name', 'street_address', 'city', 'state', 'postal_code', 'latitude', 'longitude',
        'location_type', 'status', 'is_primary', 'organization_id', 'organization__name')[:MAX_SITES + 1])
    truncated = len(rows) > MAX_SITES
    rows = rows[:MAX_SITES]
    last = (rows[-1]['organization__name'], rows[-1]['name']) if rows else None
    for r in rows:
        _mask_owner(scope, r)
    access = _access(request, scope)
    templates = action_templates()
    now = timezone.now()
    # The source queries select the sites with a subquery instead of binding
    # every id (152.75); when the map stops at MAX_SITES, with the sites up to
    # the last one drawn in the map's order (152.78).
    within = _drawn_sites(mapped_qs, last) if truncated else mapped_qs.order_by().values('id')
    statuses = ss.compute([r['id'] for r in rows], access, now=now, within=within)
    sites, customers = [], {}
    for r in rows:
        st = statuses.get(r['id']) or {}
        if r['status'] in ('inactive', 'planned') and st.get('status') == ss.HEALTHY:
            # Monitoring that answers at a site recorded as not in use is
            # not a healthy site.
            st['status'], st['label'] = ss.UNKNOWN, ss.LABELS[ss.UNKNOWN]
            st['reason'] = f"Site is recorded as {r['status']}; {st.get('reason') or ''}".rstrip('; ')
        row = {
            'id': r['id'], 'name': r['name'],
            'lat': float(r['latitude']), 'lng': float(r['longitude']),
            'address': ', '.join(p for p in (r['street_address'], r['city'],
                                              f"{r['state']} {r['postal_code']}".strip()) if p),
            'org_id': r['organization_id'], 'org_name': r['organization__name'] or 'Shared site',
            'type': r['location_type'], 'site_status': r['status'], 'primary': r['is_primary'],
        }
        row.update({k: v for k, v in st.items() if k != 'wans'})
        row['acts'] = _actions(request, scope, access, row, st, templates)
        row['sig'] = hashlib.sha256(_SIG_JSON(row).encode()).hexdigest()[:16]
        sites.append(row)
        if row['org_id']:
            customers[row['org_id']] = row['org_name']
    view = None
    from .models import DashboardMapView
    v = DashboardMapView.objects.filter(user=request.user, view_key=scope.view_key).first()
    if v is not None:
        view = {'lat': float(v.latitude), 'lng': float(v.longitude), 'zoom': v.zoom}
    sources = [n for n, on in (('WAN monitoring', access.wan is not None),
                               ('website monitors', access.monitors is not None),
                               ('tickets', access.tickets is not None),
                               ('RMM devices and alerts', access.rmm is not None),
                               ('backup alerts', access.backups is not None)) if on]
    payload = {
        'mapped': len(sites), 'missing': missing, 'truncated': truncated,
        'missing_url': _url('locations:location_list', query='coords=missing') if missing else '',
        'customers': [{'id': k, 'name': n} for k, n in sorted(customers.items(), key=lambda kv: kv[1].lower())],
        'sources': sources, 'view': view,
        'actions': [{'key': k, 'label': lab, 'url': templates[k], 'external': ext}
                    for k, lab, ext in ACTION_LABELS if k in templates],
        'sites': sites,
    }
    # 152.74: the map refreshes every two minutes; when nothing it shows has
    # changed the answer is a 304 (the page sends the last ETag itself, the
    # request is not cached), so the browser neither downloads nor redraws
    # thousands of sites again. The ETag covers this user's own answer only.
    # 152.78: the ETag is the hash of everything but the sites plus each
    # site's own signature (which covers every field of the site), so an
    # unchanged map answers 304 without encoding thousands of sites.
    head = dict(payload, sites=None)
    digest = hashlib.sha256(json.dumps(head, separators=(',', ':'), sort_keys=True, default=str).encode())
    digest.update(','.join(r['sig'] for r in sites).encode())
    etag = '"dm-' + digest.hexdigest()[:32] + '"'
    if etag in [t.strip() for t in request.headers.get('If-None-Match', '').split(',')]:
        resp = HttpResponse(status=304)
    else:
        body = json.dumps(payload, separators=(',', ':'), sort_keys=True, default=str)
        resp = HttpResponse(body[:-1] + ',"generated_at":' + json.dumps(now.isoformat()) + '}',
                            content_type='application/json')
    resp['ETag'] = etag
    resp['Cache-Control'] = 'no-store'
    return resp


def location_geojson(request, view):
    """152.30: the location pages' older map endpoints
    (locations:location_map_data, view 'org'; locations:global_location_map_data,
    view 'global') on the dashboard map's scope (map_scope, _locations): the
    same switches, assets_view per customer, active customers only, closed
    sites left out, shared sites without an unreached owner's name, at most
    MAX_SITES sites. Their GeoJSON shape is unchanged."""
    scope = map_scope(request, view)
    if scope is None:
        if view == 'org' and _dw().current_org(request) is None:
            return JsonResponse({'error': 'No organization selected'}, status=400)
        return JsonResponse({'error': 'Permission denied'}, status=403)
    rows = list(_locations(scope).filter(latitude__isnull=False, longitude__isnull=False)
                .order_by('organization__name', 'name').values(
                    'id', 'name', 'street_address', 'city', 'state', 'postal_code', 'latitude',
                    'longitude', 'location_type', 'status', 'is_primary', 'organization_id',
                    'organization__name')[:MAX_SITES + 1])
    truncated = len(rows) > MAX_SITES
    detail = _url('locations:location_detail', _SITE)
    features = []
    for r in rows[:MAX_SITES]:
        _mask_owner(scope, r)
        props = {
            'id': r['id'], 'name': r['name'],
            'address': f"{r['street_address']}, {r['city']}, {r['state']} {r['postal_code']}",
            'location_type': r['location_type'], 'status': r['status'], 'is_primary': r['is_primary'],
            'url': detail.replace(str(_SITE), str(r['id'])) if detail else '',
        }
        if view == 'global':
            props['organization_id'] = r['organization_id']
            props['organization_name'] = r['organization__name'] or ''
        features.append({'type': 'Feature',
                         'geometry': {'type': 'Point',
                                      'coordinates': [float(r['longitude']), float(r['latitude'])]},
                         'properties': props})
    return JsonResponse({'type': 'FeatureCollection', 'features': features, 'truncated': truncated})


def _dec(value, lo, hi):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not d.is_finite() or d < lo or d > hi:
        return None
    return d.quantize(Decimal('0.000001'))


@login_required
@require_POST
def map_view_save(request):
    """Save (or with {"reset": true} forget) request.user's map position for
    the current dashboard view. Only ever writes the signed-in user's row."""
    scope = map_scope(request)
    if scope is None:
        return JsonResponse({'error': 'The client locations map is not available here.'}, status=403)
    from .models import DashboardMapView
    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return JsonResponse({'error': 'Send a JSON object.'}, status=400)
    if data.get('reset') is True:
        DashboardMapView.objects.filter(user=request.user, view_key=scope.view_key).delete()
        return HttpResponse(status=204)
    lat, lng = _dec(data.get('lat'), -90, 90), _dec(data.get('lng'), -180, 180)
    zoom = data.get('zoom')
    if lat is None or lng is None or not isinstance(zoom, int) or isinstance(zoom, bool) or not 1 <= zoom <= 19:
        return JsonResponse({'error': 'lat (-90..90), lng (-180..180) and zoom (1..19) are required.'}, status=400)
    DashboardMapView.objects.update_or_create(
        user=request.user, view_key=scope.view_key,
        defaults={'latitude': lat, 'longitude': lng, 'zoom': zoom})
    return HttpResponse(status=204)
