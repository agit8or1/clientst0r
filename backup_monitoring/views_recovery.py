"""Recovery points, restore requests and restore test evidence (74.11).

Every page is customer-scoped through backup_monitoring.access; nothing here
calls a backup provider.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permission_utils import require_perm_any_org, user_has_org_perm

from . import restore_requests as rr_service
from .access import MANAGE, VIEW, allowed_orgs, visible
from .forms import RestoreRequestForm
from .models import (
    RR_OPEN,
    BackupAlertPolicy,
    ProtectedSystem,
    RecoveryPoint,
    RestoreRequest,
    RestoreTest,
)
from .recovery import last_verified_restore, points_summary
from .views import _ctx


def _points_in(orgs):
    return RecoveryPoint.objects.filter(Q(system__customer__in=orgs) | Q(job__system__customer__in=orgs)) \
        .select_related('job')


@login_required
@require_perm_any_org(VIEW)
def system_detail(request, pk):
    """One protected system: recovery points with as-of time and retention
    compliance, restore tests (verified restores) and restore requests."""
    system = get_object_or_404(ProtectedSystem.objects.filter(visible(request.user, VIEW, 'customer'))
                               .select_related('connection', 'customer', 'asset'), pk=pk)
    policy = BackupAlertPolicy.for_org(system.customer)
    summary = points_summary(system, policy)
    tests = RestoreTest.objects.filter(system=system).select_related('verified_by')[:50]
    requests_ = RestoreRequest.objects.filter(system=system, organization=system.customer)[:50] \
        if system.customer_id else []
    return render(request, 'backup_monitoring/system_detail.html', _ctx(
        request, system=system, summary=summary, points=summary['points'][:200], tests=tests,
        requests=requests_, policy=policy,
        last_verified=last_verified_restore(system.customer, system) if system.customer_id else None,
        can_request=bool(system.customer_id)))


@login_required
@require_perm_any_org(VIEW)
def restore_request_list(request):
    qs = RestoreRequest.objects.filter(organization__in=allowed_orgs(request.user)) \
        .select_related('organization', 'requested_by', 'ticket')
    show = request.GET.get('show', 'open')
    if show == 'open':
        qs = qs.filter(status__in=RR_OPEN)
    return render(request, 'backup_monitoring/restore_request_list.html', _ctx(
        request, rows=qs[:300], show=show))


@login_required
@require_perm_any_org(VIEW)
def restore_request_create(request):
    orgs = allowed_orgs(request.user)
    systems = ProtectedSystem.objects.filter(customer__in=orgs).select_related('customer')
    initial = {}
    wanted = request.GET.get('system') or ''
    if wanted.isdigit() and systems.filter(pk=int(wanted)).exists():
        initial['system'] = int(wanted)
    points = points_for_form(request, _points_in(orgs), initial.get('system'))
    form = RestoreRequestForm(request.POST or None, systems=systems, points=points, initial=initial)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        try:
            rr, problem = rr_service.create_request(
                org=d['system'].customer, system=d['system'], point=d['recovery_point'], scope=d['scope'],
                target=d['target'], details=d['details'], user=request.user, via='staff')
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Restore request recorded and sent for approval.')
            if problem:
                messages.warning(request, f'No ticket was opened: {problem}')
            return redirect('backup_monitoring:restore_request_detail', pk=rr.pk)
    return render(request, 'backup_monitoring/restore_request_form.html', _ctx(
        request, form=form, systems=systems.select_related('asset')[:500], chosen=initial.get('system')))


def points_for_form(request, points, preselected=None):
    """Recovery points offered for the chosen system only (never every point
    of every customer in one list). Without a system there is nothing to
    choose but "newest"; the page reloads with ?system= to offer the points."""
    wanted = request.POST.get('system') if request.method == 'POST' else preselected
    if not str(wanted or '').isdigit():
        return points.none()
    return points.filter(Q(system_id=int(wanted)) | Q(job__system_id=int(wanted)))


def _request_for(request, pk, perm=VIEW):
    return get_object_or_404(RestoreRequest.objects.filter(organization__in=allowed_orgs(request.user, perm))
                             .select_related('organization', 'system', 'recovery_point', 'approval', 'ticket',
                                             'requested_by', 'decided_by', 'performed_by'), pk=pk)


@login_required
@require_perm_any_org(VIEW)
def restore_request_detail(request, pk):
    rr = _request_for(request, pk)
    return render(request, 'backup_monitoring/restore_request_detail.html', _ctx(
        request, rr=rr, decide_problem=rr_service.can_decide(request.user, rr),
        can_progress=user_has_org_perm(request.user, rr.organization_id, MANAGE),
        tests=rr.restore_tests.all()))


def _step_up(request) -> str:
    """'' when the user confirmed their identity recently or with this POST."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    password = request.POST.get('confirm_password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('confirm_otp', ''))
        if err:
            return err
    if not has_fresh_auth(request):
        return 'Confirm your password (and authenticator code) to approve or deny a restore.'
    return ''


@login_required
@require_perm_any_org(VIEW)
@require_POST
def restore_request_decide(request, pk):
    rr = _request_for(request, pk)
    why = rr_service.can_decide(request.user, rr)
    if why:
        raise PermissionDenied(why)
    decision = request.POST.get('decision')
    if decision not in ('approve', 'deny'):
        messages.error(request, 'Choose approve or deny.')
        return redirect('backup_monitoring:restore_request_detail', pk=rr.pk)
    err = _step_up(request)
    if err:
        messages.error(request, err)
        return redirect('backup_monitoring:restore_request_detail', pk=rr.pk)
    rr_service.decide(rr, request.user, decision == 'approve', request.POST.get('note', ''))
    messages.success(request, 'Restore request approved.' if decision == 'approve' else 'Restore request denied.')
    return redirect('backup_monitoring:restore_request_detail', pk=rr.pk)


@login_required
@require_perm_any_org(VIEW)
@require_POST
def restore_request_advance(request, pk):
    rr = _request_for(request, pk)
    action = request.POST.get('action') or ''
    may_manage = user_has_org_perm(request.user, rr.organization_id, MANAGE)
    if not (may_manage or (action == 'cancel' and rr.requested_by_id == request.user.pk)):
        raise PermissionDenied('Recording restore progress needs "manage backup integrations" for this customer.')
    try:
        rr_service.advance(rr, request.user, action, request.POST.get('notes', ''))
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, f'Restore request: {rr.get_status_display()}.')
    return redirect('backup_monitoring:restore_request_detail', pk=rr.pk)


@login_required
@require_perm_any_org(VIEW)
def restore_test_evidence(request, pk, attachment_id):
    """Download an evidence file of a restore test of a customer the user reaches."""
    from core.media_views import resolve_under_media_root, stream_file
    test = get_object_or_404(RestoreTest.objects.filter(organization__in=allowed_orgs(request.user)), pk=pk)
    att = get_object_or_404(test.evidence_files(), pk=attachment_id)
    if not att.file:
        raise Http404('File not found')
    full_path = resolve_under_media_root(att.file.name)
    return stream_file(request, full_path, att.file.name, att.original_filename)


def store_evidence(user, test, upload):
    """Keep an evidence file as a private files.Attachment of the test
    (checked by files.upload_rules in RestoreTestForm.clean)."""
    from files.models import Attachment
    from files.upload_rules import content_type_for
    name = (getattr(upload, 'name', '') or 'evidence')[:200]
    return Attachment.objects.create(
        organization=test.organization, entity_type=RestoreTest.EVIDENCE_ENTITY, entity_id=test.pk, file=upload,
        original_filename=name, file_size=upload.size, content_type=content_type_for(name), uploaded_by=user,
        description=f'Restore test evidence ({test.tested_on})')
