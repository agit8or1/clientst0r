"""Release management."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render, get_object_or_404, redirect
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from core.safe_redirect import redirect_to_current_path
from audit.models import AuditLog
from django.contrib import messages
from django.utils import timezone
from ..visibility import people_for
from ._common import _client_ip, _require_org_perm
from .changes import _itil_org_choices, _itil_rows


# ---------------------------------------------------------------------------
# Phase 6.3 — Release management + Service-catalog governance
# ---------------------------------------------------------------------------


def _scoped_release_qs(request):
    """Tenant-scoped ReleaseWindow queryset."""
    from ..models import ReleaseWindow
    qs = ReleaseWindow.objects.select_related(
        'organization', 'release_manager', 'created_by',
    ).prefetch_related('changes')
    return _itil_rows(request, qs, 'release_view')


def _release_org_choices(request):
    """Orgs the requester is allowed to file a Release against."""
    return _itil_org_choices(request, 'release_manage')


@login_required
@require_psa_enabled
def release_list(request):
    """Staff queue of release windows, filterable by status."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    from ..models import ReleaseWindow
    qs = _scoped_release_qs(request)
    status = (request.GET.get('status') or '').strip()
    valid_statuses = {s for s, _ in ReleaseWindow.STATUS_CHOICES}
    if status in valid_statuses:
        qs = qs.filter(status=status)
    return render(request, 'psa/release_list.html', {
        'releases': qs[:300],
        'status_filter': status,
        'status_choices': ReleaseWindow.STATUS_CHOICES,
        'can_manage': user_has_perm(request.user, 'release_manage'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def release_form(request, pk=None):
    """Create or edit a ReleaseWindow."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from django.utils.dateparse import parse_datetime
    from ..models import ReleaseWindow

    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")

    is_edit = pk is not None
    release = None
    if is_edit:
        release = get_object_or_404(_scoped_release_qs(request), pk=pk)
        _require_org_perm(request, release.organization_id, 'release_manage')
        if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
            messages.error(request, f'Cannot edit — release is {release.get_status_display()}.')
            return redirect('psa:release_detail', pk=release.pk)

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        rollback_plan = (request.POST.get('rollback_plan') or '').strip()
        scheduled_start = (request.POST.get('scheduled_start') or '').strip()
        scheduled_end = (request.POST.get('scheduled_end') or '').strip()
        org_id = (request.POST.get('organization') or '').strip()
        manager_id = (request.POST.get('release_manager') or '').strip()

        if not title:
            messages.error(request, 'Title is required.')
            return redirect_to_current_path(request)

        start_dt = parse_datetime(scheduled_start) if scheduled_start else None
        end_dt = parse_datetime(scheduled_end) if scheduled_end else None
        if not start_dt or not end_dt:
            messages.error(request, 'Both scheduled start and scheduled end are required.')
            return redirect_to_current_path(request)

        if is_edit:
            release.title = title
            release.description = description
            release.rollback_plan = rollback_plan
            release.scheduled_start = start_dt
            release.scheduled_end = end_dt
            if manager_id.isdigit():
                manager = people_for([release.organization_id], keep=[release.release_manager_id]) \
                    .filter(pk=int(manager_id)).first()
                if manager is not None:
                    release.release_manager = manager
            elif manager_id == '':
                release.release_manager = None
            release.save()
            AuditLog.log(
                user=request.user, action='update',
                organization=release.organization,
                object_type='psa.ReleaseWindow', object_id=release.pk,
                object_repr=str(release),
                description=f'Edited release window {release.release_number}',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, 'Release saved.')
            return redirect('psa:release_detail', pk=release.pk)

        # CREATE branch
        org_choices = _release_org_choices(request)
        try:
            org = org_choices.get(pk=int(org_id)) if org_id.isdigit() else None
        except Exception:
            org = None
        if org is None:
            messages.error(request, 'Pick a client / organization for this release.')
            return redirect_to_current_path(request)

        manager = None
        if manager_id.isdigit():
            manager = people_for([org.pk]).filter(pk=int(manager_id)).first()

        release = ReleaseWindow.objects.create(
            organization=org,
            title=title,
            description=description,
            rollback_plan=rollback_plan,
            scheduled_start=start_dt,
            scheduled_end=end_dt,
            release_manager=manager,
            created_by=request.user,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.ReleaseWindow', object_id=release.pk,
            object_repr=str(release),
            description=f'Created release window {release.release_number}: {title[:120]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Release {release.release_number} created.')
        return redirect('psa:release_detail', pk=release.pk)

    # GET
    org_choices = _release_org_choices(request)
    candidate_users = people_for(
        [release.organization_id] if is_edit else org_choices.values_list('pk', flat=True),
        keep=[release.release_manager_id] if is_edit else ())[:500]
    return render(request, 'psa/release_form.html', {
        'release': release,
        'is_edit': is_edit,
        'org_choices': org_choices,
        'candidate_users': candidate_users,
    })


@login_required
@require_psa_enabled
def release_detail(request, pk):
    """Full release view with bundled changes + actions."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ChangeRequest
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_view')
    bundled_changes = release.changes.select_related(
        'organization', 'ticket', 'ticket__ticket_type', 'ticket__status',
    ).order_by('-created_at')
    # Candidate changes the user might add: same org, not already in this release.
    candidate_changes = ChangeRequest.objects.filter(
        organization=release.organization,
    ).exclude(release_windows=release).select_related('ticket')[:200]
    return render(request, 'psa/release_detail.html', {
        'release': release,
        'bundled_changes': bundled_changes,
        'candidate_changes': candidate_changes,
        'can_manage': user_has_perm(request.user, 'release_manage'),
        'can_freeze': user_has_perm(request.user, 'release_freeze'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_add_change(request, pk):
    """Add a ChangeRequest to this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ChangeRequest
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot add changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    change_id = (request.POST.get('change_id') or '').strip()
    if not change_id.isdigit():
        messages.error(request, 'Pick a change to bundle.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = ChangeRequest.objects.filter(
        pk=int(change_id), organization=release.organization,
    ).first()
    if not cr:
        messages.error(request, 'Change not found in this organization.')
        return redirect('psa:release_detail', pk=release.pk)
    # Validate: not already in another active (planned/frozen) release.
    other_active = cr.release_windows.exclude(pk=release.pk).filter(
        status__in=['planned', 'frozen']
    ).first()
    if other_active:
        messages.error(
            request,
            f'That change is already bundled into {other_active.release_number} '
            f'({other_active.get_status_display()}).',
        )
        return redirect('psa:release_detail', pk=release.pk)
    if release.changes.filter(pk=cr.pk).exists():
        messages.info(request, 'That change is already in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.add(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Bundled change {cr.ticket.ticket_number} into release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Bundled {cr.ticket.ticket_number} into {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_remove_change(request, pk, change_pk):
    """Remove a change from this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot remove changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = release.changes.filter(pk=change_pk).first()
    if not cr:
        messages.info(request, 'That change is not in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.remove(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Removed change {cr.ticket.ticket_number} from release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Removed {cr.ticket.ticket_number} from {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_freeze(request, pk):
    """Flip a release to frozen."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('frozen'):
        messages.error(
            request,
            'Cannot freeze: release needs at least one bundled change AND a rollback plan.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'frozen'
    release.is_frozen = True
    if not release.actual_start:
        release.actual_start = timezone.now()
    release.save(update_fields=['status', 'is_frozen', 'actual_start', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Froze release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} frozen.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_complete(request, pk):
    """Mark a release completed."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('completed'):
        messages.error(
            request,
            f'Cannot complete: release is {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'completed'
    release.actual_end = timezone.now()
    release.save(update_fields=['status', 'actual_end', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Completed release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked completed.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_rollback(request, pk):
    """Mark a release rolled-back with a reason."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(
            request,
            f'Cannot roll back: release is already {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    reason = (request.POST.get('rolled_back_reason') or '').strip()
    if not reason:
        messages.error(request, 'Rollback reason is required.')
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'rolled_back'
    release.rolled_back_at = timezone.now()
    release.rolled_back_reason = reason
    release.actual_end = release.actual_end or timezone.now()
    release.save(update_fields=[
        'status', 'rolled_back_at', 'rolled_back_reason', 'actual_end', 'updated_at',
    ])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Rolled back release {release.release_number}: {reason[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked rolled back.')
    return redirect('psa:release_detail', pk=release.pk)
