"""
Phase 32 (v3.17.556) — network discovery views.

Two audiences: authenticated technicians generating and reviewing, and the
script itself, which arrives with nothing but a token.
"""
from __future__ import annotations

import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from accounts.permission_utils import has_perm_for_org
from core.models import Organization
from locations.models import Location

from .importer import import_payload
from .models import (
    DEFAULT_TOKEN_TTL_MINUTES,
    MAX_DEVICES_PER_UPLOAD,
    DiscoverySite,
    NetworkDiscoveryImport,
    NetworkDiscoveryToken,
    SwitchPortEntry,
    TopologyMove,
    normalise_mac,
    valid_ipv4,
)
from .script import render_discovery_script
from .switch import enabled as topology_enabled
from .switch import ensure_enabled
from .topology import topology_graph

logger = logging.getLogger(__name__)

# 8 MB. A sweep of five thousand devices is well under a megabyte of JSON; this
# is the point past which something is wrong rather than large.
MAX_UPLOAD_BYTES = 8 * 1024 * 1024

# Uploads per source IP per hour. A site re-running a failed sweep a few times
# is normal; twenty is somebody testing tokens.
UPLOAD_RATE_LIMIT = 20
UPLOAD_RATE_WINDOW_SECONDS = 3600

# Collector endpoints (51.87, SR-12): per client address and per key, counted
# before the key is looked up, so neither guessing keys nor replaying one key
# from many addresses goes unbounded. A collector fetches its config about
# once a minute and pushes results once per scan interval; several collectors
# may share one public address, hence the higher per-address limits.
COLLECTOR_RATES = {
    'collector_config': {'ip': '60/m', 'key': '20/m'},
    'collector_results': {'ip': '30/m', 'key': '10/m'},
}


def _client_ip(request):
    from core.client_ip import get_client_ip
    return get_client_ip(request)


def _audit(user, action, *, organization=None, description='', request=None,
           object_id=None, success=True):
    try:
        from audit.models import AuditLog
        AuditLog.log(
            user=user, action=action, organization=organization,
            object_type='network_discovery.NetworkDiscoveryToken',
            object_id=object_id, description=description[:1000],
            ip_address=_client_ip(request) if request else None,
            path=request.path if request else '', success=success,
        )
    except Exception:
        logger.exception('Could not write network discovery audit log')


def _scope(request, org_id, location_id):
    """The org and location for a management view, or 404.

    A location that does not belong to the organization in the URL is a 404
    rather than a redirect: the pairing is the whole scope of everything here,
    and a mismatched pair is not a request worth interpreting.
    """
    organization = get_object_or_404(Organization, pk=org_id)
    location = get_object_or_404(Location, pk=location_id)
    if location.organization_id and location.organization_id != organization.pk:
        raise Http404('That location does not belong to that organization')
    # The org comes from the URL and /network-discovery/ is outside the
    # section middleware: the user must hold assets_view in that customer
    # (imports and port maps are asset data).
    if not has_perm_for_org(request.user, organization, 'assets_view'):
        raise Http404('No such organization')
    return organization, location


def _may_generate(request, organization):
    """network_discovery_generate in this customer (it was read from any
    membership, so a flag held at one customer issued tokens for another)."""
    return has_perm_for_org(request.user, organization, 'network_discovery_generate')


# ---------------------------------------------------------------------------
# Management (authenticated)
# ---------------------------------------------------------------------------

@login_required
def discovery_home(request, org_id, location_id):
    """Tokens and import history for one org + location."""
    organization, location = _scope(request, org_id, location_id)

    tokens = NetworkDiscoveryToken.objects.filter(
        organization=organization, location=location
    ).select_related('created_by')[:25]
    imports = NetworkDiscoveryImport.objects.filter(
        organization=organization, location=location
    ).select_related('token')[:25]

    return render(request, 'network_discovery/home.html', {
        'organization': organization,
        'location': location,
        'tokens': tokens,
        'imports': imports,
        'can_generate': _may_generate(request, organization),
        'default_ttl': DEFAULT_TOKEN_TTL_MINUTES,
        # Shown once, immediately after generation, then gone from the session.
        'new_token': request.session.pop('nd_new_token', None),
        'new_token_id': request.session.pop('nd_new_token_id', None),
    })


@login_required
@require_POST
def generate(request, org_id, location_id):
    """Issue a token and show its plaintext once."""
    organization, location = _scope(request, org_id, location_id)

    if not _may_generate(request, organization):
        _audit(request.user, 'error', organization=organization, request=request,
               description='Denied: no network_discovery_generate permission',
               success=False)
        messages.error(
            request,
            "You don't have permission to generate network discovery scripts.")
        return redirect('network_discovery:home', org_id=org_id,
                        location_id=location_id)

    try:
        ttl = int(request.POST.get('ttl_minutes') or DEFAULT_TOKEN_TTL_MINUTES)
    except (TypeError, ValueError):
        ttl = DEFAULT_TOKEN_TTL_MINUTES
    # Capped at a day. A token that lives for a week is a standing credential,
    # which is the thing this feature exists not to create.
    ttl = max(1, min(ttl, 1440))

    token, plaintext = NetworkDiscoveryToken.issue(
        organization=organization, location=location,
        created_by=request.user, ttl_minutes=ttl,
        notes=(request.POST.get('notes') or '').strip()[:255],
    )

    # Through the session rather than the URL or a message: it must not end up
    # in a browser history entry, a log line or a shared link.
    request.session['nd_new_token'] = plaintext
    request.session['nd_new_token_id'] = token.pk

    _audit(request.user, 'create', organization=organization, request=request,
           object_id=token.pk,
           description=f'Generated discovery token for location {location.pk}, '
                       f'valid {ttl} minute(s)')

    messages.success(
        request,
        'Token generated. It is shown once below — copy the script now, '
        'because it cannot be recovered afterwards.')
    return redirect('network_discovery:home', org_id=org_id,
                    location_id=location_id)


@login_required
def download_script(request, org_id, location_id, token_id):
    """Re-download the script for a token whose plaintext is still in session.

    The roadmap asks for a re-download that keeps the token hidden. That is only
    honestly possible while the plaintext is still in the generating user's
    session — the server holds a hash and cannot reconstruct it. Once the
    session is gone, so is the script, and the answer is a new token.
    """
    organization, location = _scope(request, org_id, location_id)
    token = get_object_or_404(
        NetworkDiscoveryToken, pk=token_id,
        organization=organization, location=location)

    plaintext = request.session.get('nd_new_token')
    if not plaintext or request.session.get('nd_new_token_id') != token.pk:
        messages.error(
            request,
            'That script is no longer available — the token is stored hashed '
            'and cannot be rebuilt. Generate a new one.')
        return redirect('network_discovery:home', org_id=org_id,
                        location_id=location_id)

    body = render_discovery_script(
        request, organization=organization, location=location,
        token_plaintext=plaintext, expires_at=token.expires_at)

    _audit(request.user, 'view', organization=organization, request=request,
           object_id=token.pk, description='Downloaded discovery script')

    response = HttpResponse(body, content_type='text/plain; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="clientst0r-discovery-{location.pk}.ps1"')
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_POST
def revoke(request, org_id, location_id, token_id):
    organization, location = _scope(request, org_id, location_id)
    token = get_object_or_404(
        NetworkDiscoveryToken, pk=token_id,
        organization=organization, location=location)

    if not _may_generate(request, organization):
        messages.error(request, "You don't have permission to revoke tokens.")
        return redirect('network_discovery:home', org_id=org_id,
                        location_id=location_id)

    token.revoke()
    _audit(request.user, 'update', organization=organization, request=request,
           object_id=token.pk, description='Revoked discovery token')
    messages.success(request, 'Token revoked. Any script holding it now fails.')
    return redirect('network_discovery:home', org_id=org_id,
                    location_id=location_id)


@login_required
def import_detail(request, org_id, location_id, import_id):
    organization, location = _scope(request, org_id, location_id)
    discovery_import = get_object_or_404(
        NetworkDiscoveryImport, pk=import_id,
        organization=organization, location=location)
    return render(request, 'network_discovery/import_detail.html', {
        'organization': organization,
        'location': location,
        'discovery_import': discovery_import,
        'results': discovery_import.results.select_related('asset')[:1000],
    })


# ---------------------------------------------------------------------------
# Upload (token-only)
# ---------------------------------------------------------------------------

def _rate_limited(source_ip) -> bool:
    """True when this source IP has uploaded too often lately.

    Counted from the import rows themselves rather than a cache, so the limit
    survives a restart and cannot be cleared by bouncing the process.
    """
    if not source_ip:
        return False
    since = timezone.now() - timezone.timedelta(seconds=UPLOAD_RATE_WINDOW_SECONDS)
    recent = NetworkDiscoveryImport.objects.filter(
        source_ip=source_ip, created_at__gte=since).count()
    return recent >= UPLOAD_RATE_LIMIT


@csrf_exempt
@require_POST
def upload(request):
    """Accept a discovery payload. Token-only auth, write-only, no session.

    CSRF-exempt because the caller is a PowerShell script with no cookie and no
    session — there is no ambient authority for a cross-site request to ride on.
    The token in the body is the only thing that authorises anything, and it can
    only add device records to the one location it was issued for.

    Every failure returns the same shape and says as little as possible: an
    anonymous caller must not learn whether a token exists, has expired, or was
    revoked.
    """
    source_ip = _client_ip(request)

    if len(request.body or b'') > MAX_UPLOAD_BYTES:
        return JsonResponse({'ok': False, 'error': 'payload too large'}, status=413)

    try:
        payload = json.loads((request.body or b'{}').decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'invalid JSON'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'invalid payload'}, status=400)

    token = NetworkDiscoveryToken.find_usable(payload.get('token') or '')
    if token is None:
        # Deliberately indistinguishable from expired, revoked, spent and
        # never-existed.
        return JsonResponse({'ok': False, 'error': 'invalid token'}, status=403)

    if _rate_limited(source_ip):
        return JsonResponse(
            {'ok': False, 'error': 'too many uploads'}, status=429)

    devices = payload.get('devices')
    if not isinstance(devices, list):
        return JsonResponse(
            {'ok': False, 'error': 'devices must be a list'}, status=400)
    if len(devices) > MAX_DEVICES_PER_UPLOAD:
        return JsonResponse(
            {'ok': False, 'error': 'too many devices'}, status=413)

    dry_run = bool(payload.get('dry_run'))

    discovery_import = NetworkDiscoveryImport.objects.create(
        organization=token.organization,
        location=token.location,
        token=token,
        uploaded_by_user=token.created_by,
        source_ip=source_ip,
        is_dry_run=dry_run,
        raw_payload={
            'device_count': len(devices),
            'script_version': str(payload.get('script_version') or '')[:40],
            'hostname': str(payload.get('scanner_hostname') or '')[:120],
            'subnets': [str(s)[:40] for s in (payload.get('subnets') or [])[:20]]
                       if isinstance(payload.get('subnets'), list) else [],
            'dry_run': dry_run,
        },
    )

    counts = import_payload(discovery_import, devices, dry_run=dry_run)

    # Spend the token only once the work is done. Spending it first and then
    # failing would leave the technician holding a dead token and no import.
    token.record_use(
        source_ip=source_ip,
        user_agent=request.META.get('HTTP_USER_AGENT', ''))

    _audit(token.created_by, 'create', organization=token.organization,
           request=request, object_id=token.pk,
           description=(
               f'Discovery upload for location {token.location_id}: '
               f'{counts["device"]} device(s), {counts["imported"]} created, '
               f'{counts["updated"]} updated, {counts["skipped"]} skipped, '
               f'{counts["error"]} error(s)'
               + (' [dry run]' if dry_run else '')))

    return JsonResponse({
        'ok': True,
        'import_id': discovery_import.pk,
        'dry_run': dry_run,
        'devices': counts['device'],
        'created': counts['imported'],
        'updated': counts['updated'],
        'skipped': counts['skipped'],
        'errors': counts['error'],
    })


# ---------------------------------------------------------------------------
# Phase 33 (v3.17.557–558) — persistent site collectors
# ---------------------------------------------------------------------------

@login_required
def sites(request, org_id, location_id):
    """Collectors registered for one org + location."""
    organization, location = _scope(request, org_id, location_id)
    return render(request, 'network_discovery/sites.html', {
        'organization': organization,
        'location': location,
        'sites': DiscoverySite.objects.filter(
            organization=organization, location=location
        ).select_related('created_by'),
        'can_generate': _may_generate(request, organization),
        'new_key': request.session.pop('nd_new_site_key', None),
        'new_key_site': request.session.pop('nd_new_site_id', None),
    })


@login_required
@require_POST
def site_register(request, org_id, location_id):
    organization, location = _scope(request, org_id, location_id)

    if not _may_generate(request, organization):
        messages.error(request, "You don't have permission to register collectors.")
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    name = (request.POST.get('name') or '').strip()[:120]
    if not name:
        messages.error(request, 'Give the collector a name.')
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    if DiscoverySite.objects.filter(
            organization=organization, location=location, name=name).exists():
        messages.error(request, 'A collector with that name already exists here.')
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    site, raw = DiscoverySite.register(
        organization=organization, location=location, name=name,
        created_by=request.user)

    request.session['nd_new_site_key'] = raw
    request.session['nd_new_site_id'] = site.pk

    _audit(request.user, 'create', organization=organization, request=request,
           object_id=site.pk,
           description=f'Registered discovery collector "{name}" at '
                       f'location {location.pk}')
    messages.success(
        request,
        'Collector registered. Its key is shown once below — copy it now.')
    return redirect('network_discovery:sites', org_id=org_id,
                    location_id=location_id)


@login_required
@require_POST
def site_rotate(request, org_id, location_id, site_id):
    organization, location = _scope(request, org_id, location_id)
    site = get_object_or_404(DiscoverySite, pk=site_id,
                             organization=organization, location=location)

    if not _may_generate(request, organization):
        messages.error(request, "You don't have permission to rotate keys.")
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    raw = site.rotate_key()
    request.session['nd_new_site_key'] = raw
    request.session['nd_new_site_id'] = site.pk

    _audit(request.user, 'update', organization=organization, request=request,
           object_id=site.pk, description='Rotated collector key')
    messages.warning(
        request,
        'Key rotated. The collector stops working until you give it the new '
        'one — the old key stopped being valid the moment you clicked.')
    return redirect('network_discovery:sites', org_id=org_id,
                    location_id=location_id)


@login_required
@require_POST
def site_revoke(request, org_id, location_id, site_id):
    organization, location = _scope(request, org_id, location_id)
    site = get_object_or_404(DiscoverySite, pk=site_id,
                             organization=organization, location=location)

    if not _may_generate(request, organization):
        messages.error(request, "You don't have permission to revoke collectors.")
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    site.revoke()
    _audit(request.user, 'update', organization=organization, request=request,
           object_id=site.pk, description='Revoked collector')
    messages.success(request, 'Collector revoked. Its key no longer works.')
    return redirect('network_discovery:sites', org_id=org_id,
                    location_id=location_id)


# --- collector-facing endpoints (key-only) ---------------------------------

def _collector_throttled(request, endpoint, raw_key='', check_ip=True):
    """True when this address or this key has called ``endpoint`` too often.

    Same buckets as core.public_throttle (per real client address, then per
    hashed credential), with the collector's own rates.
    """
    from django_ratelimit.core import is_ratelimited

    from core.public_throttle import METHODS, _token_key
    rates = COLLECTOR_RATES[endpoint]
    group = f'network_discovery.{endpoint}'
    if check_ip and is_ratelimited(request, group=f'{group}.ip', key='ip', rate=rates['ip'],
                                   method=METHODS, increment=True):
        return True
    if raw_key:
        hashed = _token_key(raw_key)
        return is_ratelimited(request, group=f'{group}.key', key=lambda g, r: hashed,
                              rate=rates['key'], method=METHODS, increment=True)
    return False


def _collector_too_many():
    resp = JsonResponse({'ok': False, 'error': 'too many requests'}, status=429)
    resp['Retry-After'] = '60'
    resp['Cache-Control'] = 'no-store'
    return resp


def _collector_key(request, payload=None) -> str:
    raw = request.headers.get('X-Discovery-Key') or ''
    if not raw and isinstance(payload, dict):
        raw = payload.get('key') or ''
    return raw if isinstance(raw, str) else ''


def _collector_site(request, payload=None):
    """The site for the key on this request, or None.

    The key is read from a header rather than the body so a config *fetch*,
    which has no body, can carry it the same way a results push does.
    """
    return DiscoverySite.find_usable(_collector_key(request, payload))


@csrf_exempt
def collector_config(request):
    """What a collector should scan.

    The only read this credential can perform, and it returns nothing but the
    site's own scan settings — no assets, no credentials, no other site.
    """
    if _collector_throttled(request, 'collector_config', _collector_key(request)):
        return _collector_too_many()
    site = _collector_site(request)
    if site is None:
        return JsonResponse({'ok': False, 'error': 'invalid key'}, status=403)

    site.note_checkin(
        source_ip=_client_ip(request),
        version=request.headers.get('X-Collector-Version', ''))

    config = site.scan_config()
    # Cleared as it is handed over: the request has been delivered, and leaving
    # it set would make the collector scan on every fetch forever.
    if site.scan_pending:
        site.scan_requested_at = None
        site.save(update_fields=['scan_requested_at', 'updated_at'])

    return JsonResponse({'ok': True, 'config': config})


@csrf_exempt
@require_POST
def collector_results(request):
    """A scheduled scan's results: devices, neighbours and bridge tables.

    Reuses the Phase 32 import for devices rather than growing a second import
    path — two importers would drift, and the dedup rules are the part that
    must not.
    """
    # Counted before the body is parsed or the key looked up; a key sent in
    # the body instead of the header is counted once the body is parsed.
    header_key = _collector_key(request)
    if _collector_throttled(request, 'collector_results', header_key):
        return _collector_too_many()
    if len(request.body or b'') > MAX_UPLOAD_BYTES:
        return JsonResponse({'ok': False, 'error': 'payload too large'}, status=413)

    try:
        payload = json.loads((request.body or b'{}').decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'invalid JSON'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'invalid payload'}, status=400)
    if not header_key and _collector_throttled(request, 'collector_results',
                                               _collector_key(request, payload), check_ip=False):
        return _collector_too_many()

    site = _collector_site(request, payload)
    if site is None:
        return JsonResponse({'ok': False, 'error': 'invalid key'}, status=403)

    source_ip = _client_ip(request)
    if _rate_limited(source_ip):
        return JsonResponse({'ok': False, 'error': 'too many uploads'}, status=429)

    devices = payload.get('devices')
    if devices is not None and not isinstance(devices, list):
        return JsonResponse(
            {'ok': False, 'error': 'devices must be a list'}, status=400)
    devices = devices or []
    if len(devices) > MAX_DEVICES_PER_UPLOAD:
        return JsonResponse({'ok': False, 'error': 'too many devices'}, status=413)

    dry_run = bool(payload.get('dry_run'))

    discovery_import = NetworkDiscoveryImport.objects.create(
        organization=site.organization,
        location=site.location,
        uploaded_by_user=site.created_by,
        source_ip=source_ip,
        is_dry_run=dry_run,
        raw_payload={
            'device_count': len(devices),
            'collector_site_id': site.pk,
            'collector_version': str(payload.get('collector_version') or '')[:40],
            'dry_run': dry_run,
        },
    )
    counts = import_payload(discovery_import, devices, dry_run=dry_run)

    # Topology is not written on a dry run either — a preview that quietly
    # rewired the map would not be a preview.
    if dry_run:
        link_counts = port_counts = {'created': 0, 'updated': 0, 'skipped': 0}
    else:
        link_counts, port_counts = _stage_collector_topology(site, payload)

    site.last_scan_at = timezone.now()
    site.save(update_fields=['last_scan_at', 'updated_at'])

    _audit(site.created_by, 'create', organization=site.organization,
           request=request, object_id=site.pk,
           description=(
               f'Collector scan from site {site.pk}: {counts["device"]} device(s), '
               f'{link_counts["created"]} new link(s), '
               f'{port_counts["created"]} new port entr(ies)'
               + (' [dry run]' if dry_run else '')))

    return JsonResponse({
        'ok': True,
        'import_id': discovery_import.pk,
        'dry_run': dry_run,
        'devices': counts['device'],
        'created': counts['imported'],
        'updated': counts['updated'],
        'skipped': counts['skipped'],
        'errors': counts['error'],
        'links': link_counts,
        'switch_ports': port_counts,
    })


def _stage_collector_topology(site, payload):
    """Neighbour and port rows from a site collector are staged for review,
    never applied; while the module switch is off they are ignored."""
    from . import topology_feeds as feeds
    empty = {'created': 0, 'updated': 0, 'skipped': 0}
    if not topology_enabled():
        return dict(empty), dict(empty)
    out = []
    for kind, key in (('link', 'neighbours'), ('port', 'switch_ports')):
        rows = payload.get(key) or []
        if not isinstance(rows, list) or not rows:
            out.append(dict(empty))
            continue
        rows = rows[:feeds.MAX_ROWS[kind]]
        feed = feeds.stage(
            organization=site.organization, location=site.location, kind=kind,
            rows=[_collector_row(feeds, kind, r) for r in rows], source_kind='collector',
            source_label=site.name, as_of=timezone.now())
        out.append({'created': feed.accepted_count, 'updated': 0,
                    'skipped': feed.row_count - feed.accepted_count})
    return out[0], out[1]


def _collector_row(feeds, kind, raw):
    """Collector rows use the legacy key names; map them to the documented columns."""
    if not isinstance(raw, dict):
        return raw
    legacy = {'link': {'source': 'protocol'},
              'port': {'mac_address': 'mac', 'port_name': 'port'}}[kind]
    return {legacy.get(k, k): v for k, v in raw.items() if legacy.get(k, k) in feeds.COLUMNS[kind]}


# --- topology views --------------------------------------------------------

@login_required
def topology(request, org_id, location_id):
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)
    graph = topology_graph(organization, location)
    return render(request, 'network_discovery/topology.html', {
        'organization': organization,
        'location': location,
        'nodes': graph['nodes'],
        'edges': graph['edges'],
        'moves': TopologyMove.objects.filter(organization=organization, location=location)
        .select_related('device_asset', 'from_switch', 'to_switch')[:15],
        'graph_json': json.dumps({
            'nodes': graph['nodes'],
            'edges': [
                {k: (v.isoformat() if hasattr(v, 'isoformat') else v)
                 for k, v in edge.items()}
                for edge in graph['edges']
            ],
        }),
    })


@login_required
def port_map(request, org_id, location_id):
    """Switch port / MAC / IP correlation — "which port is this device on"."""
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)

    entries = SwitchPortEntry.objects.filter(
        organization=organization, location=location
    ).select_related('switch_asset', 'device_asset')

    query = (request.GET.get('q') or '').strip()
    if query:
        from django.db.models import Q
        normalised = normalise_mac(query)
        filters = (Q(mac_address__icontains=query)
                   | Q(port_name__icontains=query)
                   | Q(switch_asset__name__icontains=query)
                   | Q(device_asset__name__icontains=query))
        if normalised:
            filters = filters | Q(mac_address=normalised)
        if valid_ipv4(query):
            filters = filters | Q(ip_address=query)
        entries = entries.filter(filters)

    return render(request, 'network_discovery/port_map.html', {
        'organization': organization,
        'location': location,
        'entries': entries[:500],
        'query': query,
    })


@login_required
@require_POST
def site_scan_now(request, org_id, location_id, site_id):
    """Phase 33.4 (v3.17.558): ask a collector to scan on its next check-in."""
    organization, location = _scope(request, org_id, location_id)
    site = get_object_or_404(DiscoverySite, pk=site_id,
                             organization=organization, location=location)
    if not _may_generate(request, organization):
        messages.error(request, 'Your role does not allow running collectors here.')
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    if not site.is_usable:
        messages.error(request, 'That collector is revoked or disabled.')
        return redirect('network_discovery:sites', org_id=org_id,
                        location_id=location_id)

    site.request_scan()
    _audit(request.user, 'update', organization=organization, request=request,
           object_id=site.pk, description='Requested an on-demand scan')
    messages.success(
        request,
        'Scan requested. The collector picks it up on its next check-in — it '
        'polls us, we never connect into the client network.')
    return redirect('network_discovery:sites', org_id=org_id,
                    location_id=location_id)
