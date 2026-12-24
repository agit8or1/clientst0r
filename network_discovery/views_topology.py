"""Topology from supplied data: upload, review queue, approval, module switch.

Everything here answers 404 while the module switch is off, except the
switch page itself. No view collects anything: data is uploaded or pushed to
the API, staged as proposals, and applied only on a technician's approval.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts.permission_utils import has_perm_for_org

from . import topology_feeds as feeds
from . import topology_review as review
from .models import TopologyFeed, TopologyMove, TopologyProposal
from .switch import enabled, ensure_enabled
from .views import _client_ip, _scope

logger = logging.getLogger(__name__)

SAMPLE_DIR = 'docs/examples/topology'


def audit(request, organization, description, object_id=None, extra=None):
    try:
        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='update', organization=organization,
            object_type='network_discovery.TopologyFeed', object_id=object_id,
            description=description[:1000], ip_address=_client_ip(request),
            path=request.path, success=True, extra_data=extra or {})
    except Exception:
        logger.exception('Could not write topology audit log')


def _may_edit(request, organization):
    return has_perm_for_org(request.user, organization, 'assets_edit')


def _urls(organization, location):
    return {'org_id': organization.pk, 'location_id': location.pk}


@login_required
def data_home(request, org_id, location_id):
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)
    return render(request, 'network_discovery/topology_data.html', {
        'organization': organization, 'location': location,
        'feeds': TopologyFeed.objects.filter(organization=organization, location=location)[:25],
        'pending': TopologyProposal.objects.filter(
            organization=organization, location=location, status='pending').count(),
        'moves': TopologyMove.objects.filter(organization=organization, location=location)
        .select_related('device_asset', 'from_switch', 'to_switch')[:25],
        'may_edit': _may_edit(request, organization),
        'limits': {'file_mb': feeds.MAX_FILE_BYTES // (1024 * 1024), 'rows': feeds.MAX_ROWS},
        'columns': feeds.COLUMNS,
    })


@login_required
@require_POST
def upload_feed(request, org_id, location_id):
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)
    if not _may_edit(request, organization):
        messages.error(request, 'Your role does not allow supplying topology data here.')
        return redirect('network_discovery:topology_data', **_urls(organization, location))
    kind = request.POST.get('kind')
    upload = request.FILES.get('file')
    if kind not in feeds.COLUMNS or upload is None:
        messages.error(request, 'Choose the kind of data and a file.')
        return redirect('network_discovery:topology_data', **_urls(organization, location))
    try:
        if upload.size > feeds.MAX_FILE_BYTES:
            raise feeds.FeedRefused(f'The file is larger than {feeds.MAX_FILE_BYTES // (1024 * 1024)} MB.')
        rows, file_as_of = feeds.parse_upload(kind, upload.name, upload.read())
        as_of = feeds.parse_as_of(request.POST.get('as_of') or file_as_of)
        feed = feeds.stage(organization=organization, location=location, kind=kind, rows=rows,
                           source_kind='upload', source_label=upload.name[:200], as_of=as_of,
                           user=request.user)
    except feeds.FeedRefused as exc:
        messages.error(request, str(exc))
        return redirect('network_discovery:topology_data', **_urls(organization, location))
    audit(request, organization, f'Topology file staged: {feed.accepted_count} of {feed.row_count} rows',
          object_id=feed.pk)
    level = messages.WARNING if feed.errors else messages.SUCCESS
    messages.add_message(
        request, level,
        f'{feed.accepted_count} of {feed.row_count} rows staged for review'
        + (f'; {len(feed.errors)} row(s) refused (see the feed list).' if feed.errors else '.')
        + ' Nothing is applied until you approve it.')
    return redirect('network_discovery:topology_review', **_urls(organization, location))


@login_required
def review_queue(request, org_id, location_id):
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)
    return render(request, 'network_discovery/topology_review.html', {
        'organization': organization, 'location': location,
        'rows': review.preview(review.pending_for(organization, location)[:500], confirm_weak=True),
        'may_edit': _may_edit(request, organization), 'preview': False,
    })


@login_required
@require_POST
def review_decide(request, org_id, location_id):
    ensure_enabled()
    organization, location = _scope(request, org_id, location_id)
    back = redirect('network_discovery:topology_review', **_urls(organization, location))
    if not _may_edit(request, organization):
        messages.error(request, 'Your role does not allow approving topology data here.')
        return back
    ids = [int(i) for i in request.POST.getlist('ids') if i.isdigit()][:500]
    chosen = list(review.pending_for(organization, location).filter(pk__in=ids))
    if not chosen:
        messages.error(request, 'Select at least one pending row.')
        return back
    action = request.POST.get('action')
    confirm_weak = request.POST.get('confirm_weak') == 'on'
    if action == 'preview':
        return render(request, 'network_discovery/topology_review.html', {
            'organization': organization, 'location': location,
            'rows': review.preview(chosen, confirm_weak=confirm_weak),
            'may_edit': True, 'preview': True, 'confirm_weak': confirm_weak,
        })
    if action == 'approve':
        counts = review.approve(chosen, request.user, confirm_weak=confirm_weak)
        audit(request, organization, f'Topology rows approved: {counts}', extra=counts)
        messages.success(request, f'Approved {counts["approved"]} row(s), {counts["moves"]} move(s) recorded, '
                                  f'{counts["skipped"]} skipped.')
    elif action == 'reject':
        n = review.reject(chosen, request.user, (request.POST.get('note') or '').strip())
        audit(request, organization, f'Topology rows rejected: {n}', extra={'rejected': n})
        messages.success(request, f'Rejected {n} row(s).')
    return back


def _sample(filename):
    from django.conf import settings
    return FileResponse(open(settings.BASE_DIR / SAMPLE_DIR / filename, 'rb'), as_attachment=True,
                        filename=filename, content_type='text/csv')


@login_required
def sample_neighbours(request):
    ensure_enabled()
    return _sample('topology_neighbours_sample.csv')


@login_required
def sample_ports(request):
    ensure_enabled()
    return _sample('topology_ports_sample.csv')


def _is_superuser(user):
    return bool(user.is_active and user.is_superuser)


@login_required
@user_passes_test(_is_superuser)
def settings_view(request):
    """Settings -> Integrations -> Network topology data (install-wide switch)."""
    from core.models import SystemSetting
    s = SystemSetting.get_settings()
    if request.method == 'POST':
        wanted = request.POST.get('enabled') == 'on'
        if wanted != bool(s.topology_ingest_enabled):
            s.topology_ingest_enabled = wanted
            s.save(update_fields=['topology_ingest_enabled', 'updated_at'])
            SystemSetting.forget_request_copy()
            from audit.models import AuditLog
            AuditLog.objects.create(
                action='update', object_type='topology_ingest_settings', object_repr='Network topology data',
                description=f"Network topology data turned {'on' if wanted else 'off'}",
                user=request.user, username=request.user.get_username(), path=request.path[:500])
            messages.success(request, 'Network topology data is on.' if wanted else
                             'Network topology data is off. Stored records are kept.')
        else:
            messages.info(request, 'Nothing changed.')
        return redirect('network_discovery:topology_settings')
    return render(request, 'network_discovery/topology_settings.html', {'enabled': enabled()})
