"""Remote access inventory pages (118.9): the methods with every section 9
field, the organization-specific approved software list, tool detections
from the locally held RMM software inventory and the derived remote access
controls. Every view goes through threat_exposure.access; every save is
audited. Detections are never acted on automatically."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit, network, remote_access
from .forms_network import ApprovedRemoteToolForm, DetectionReviewForm, RemoteAccessMethodForm
from .models import (ApprovedRemoteTool, ControlAssessment, ControlDefinition, RemoteAccessMethod,
                     RemoteToolDetection)

VIEW = network.VIEW_PERM
EDIT = network.EDIT_PERM


def _require_edit(request, org):
    if not access.has_perm(request.user, org, EDIT):
        raise PermissionDenied('Editing assessments needs the "Edit assessments" permission.')


def _can_see_devices(user, org):
    try:
        from integrations.rmm_visibility import can_see_rmm_data
        return bool(can_see_rmm_data(user, org))
    except Exception:  # pragma: no cover - fail closed
        return False


def _snapshot(obj, fields):
    out = {}
    for f in fields:
        field = obj._meta.get_field(f)
        if field.many_to_many:
            out[f] = sorted(obj.pk and getattr(obj, f).values_list('pk', flat=True) or [])
        else:
            out[f] = str(getattr(obj, f + '_id' if field.is_relation else f) or '')
    return out


@access.require_org_perm(VIEW)
def remote_list(request, org_id):
    org = request.threat_org
    methods = list(RemoteAccessMethod.objects.filter(organization=org).select_related('responsible_owner'))
    detections = list(RemoteToolDetection.objects.filter(organization=org).select_related('method', 'approved_tool')
                      .order_by('status', 'classification', 'tool_name'))
    rows = {r.control_id: r for r in ControlAssessment.objects.filter(
        organization=org, control__category=remote_access.CATEGORY, scope_key='customer')}
    controls = []
    for c in ControlDefinition.objects.filter(category=remote_access.CATEGORY, is_active=True).order_by('sort_order',
                                                                                                      'pk'):
        row = rows.get(c.pk)
        state = network.cell_state(row)
        controls.append({'control': c, 'row': row, 'state': state, 'label': network.CELL_LABELS[state],
                         'badge': network.CELL_BADGE[state], 'icon': network.CELL_ICON[state],
                         'override': c.critical_override,
                         'url': reverse('threat_exposure:network_cell', args=[org.pk, c.pk, 'customer'])})
    connected, last_sync = remote_access.rmm_source(org)
    return render(request, 'threat_exposure/remote/list.html', {
        'org': org, 'methods': methods, 'detections': detections, 'controls': controls,
        'counts': remote_access.detection_counts(org),
        'approved': ApprovedRemoteTool.objects.filter(organization=org),
        'rmm_connected': connected, 'rmm_last_sync': last_sync,
        'show_devices': _can_see_devices(request.user, org),
        'review_form': DetectionReviewForm(organization=org),
        'can_edit': access.has_perm(request.user, org, EDIT), 'active': 'remote',
    })


@access.require_org_perm(VIEW)
def remote_method_edit(request, org_id, pk=None):
    org = request.threat_org
    method = get_object_or_404(RemoteAccessMethod, organization=org, pk=pk) if pk else None
    show_sensitive = network.sensitive_allowed(request.user, org)
    can_edit = access.has_perm(request.user, org, EDIT)
    fields = [f for f in RemoteAccessMethodForm.Meta.fields
              if show_sensitive or f not in RemoteAccessMethod.SENSITIVE_FIELDS]
    if request.method == 'POST':
        _require_edit(request, org)
        before = _snapshot(method, fields) if method else {}
        obj = method or RemoteAccessMethod(organization=org, created_by=request.user)
        form = RemoteAccessMethodForm(request.POST, instance=obj, organization=org, show_sensitive=show_sensitive)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.set_provenance('manual', [{'type': 'user', 'id': request.user.pk,
                                               'label': request.user.get_username()}])
                obj.updated_by = request.user
                obj.full_clean()
                obj.save()
                form.save_m2m()
                changes = audit.diff(before, _snapshot(obj, fields))
                for f in RemoteAccessMethod.SENSITIVE_FIELDS:
                    if f in changes:
                        changes[f] = {'from': '(sensitive)', 'to': '(sensitive)'}
                audit.record(request.user, 'update' if before else 'create', obj,
                             f'Remote access method "{obj.name}" saved', event='threat_remote_method_saved',
                             organization=org, request=request, changes=changes)
            remote_access.derive_controls(org, user=request.user)
            messages.success(request, f'"{obj.name}" saved. The remote access controls were updated from the '
                                      f'inventory where nobody answered them by hand.')
            return redirect('threat_exposure:remote_list', org_id=org.pk)
    else:
        form = RemoteAccessMethodForm(instance=method, organization=org, show_sensitive=show_sensitive)
    return render(request, 'threat_exposure/remote/method_form.html', {
        'org': org, 'method': method, 'form': form, 'can_edit': can_edit, 'active': 'remote',
        'page_title': method.name if method else 'New remote access method',
        'detections': method.detections.all() if method else [],
    })


@access.require_org_perm(VIEW)
def remote_approved(request, org_id):
    """The customer's approved (or prohibited) remote access software list."""
    org = request.threat_org
    can_edit = access.has_perm(request.user, org, EDIT)
    edit_id = request.POST.get('id') or request.GET.get('edit')
    instance = None
    if edit_id and str(edit_id).isdigit():
        instance = ApprovedRemoteTool.objects.filter(organization=org, pk=int(edit_id)).first()
    if request.method == 'POST':
        _require_edit(request, org)
        fields = ApprovedRemoteToolForm.Meta.fields
        before = {f: str(getattr(instance, f)) for f in fields} if instance else {}
        obj = instance or ApprovedRemoteTool(organization=org, created_by=request.user)
        form = ApprovedRemoteToolForm(request.POST, instance=obj)
        if form.is_valid():
            pattern = form.cleaned_data['pattern'].strip().lower()
            dup = ApprovedRemoteTool.objects.filter(organization=org, pattern=pattern).exclude(pk=obj.pk).exists()
            if dup:
                form.add_error('pattern', 'This name is already on the list.')
            else:
                with transaction.atomic():
                    obj = form.save(commit=False)
                    obj.updated_by = request.user
                    obj.save()
                    audit.record(request.user, 'update' if before else 'create', obj,
                                 f'Approved remote access software "{obj.name}" ({obj.get_status_display()}) saved',
                                 event='threat_remote_tool_list_saved', organization=org, request=request,
                                 changes=audit.diff(before, {f: str(getattr(obj, f)) for f in fields}))
                remote_access.derive_controls(org, user=request.user)
                messages.success(request, f'"{obj.name}" saved. Run detection again to re-check the inventory.')
                return redirect('threat_exposure:remote_approved', org_id=org.pk)
    else:
        form = ApprovedRemoteToolForm(instance=instance)
    return render(request, 'threat_exposure/remote/approved.html', {
        'org': org, 'tools': ApprovedRemoteTool.objects.filter(organization=org), 'form': form,
        'editing': instance, 'can_edit': can_edit, 'catalog': remote_access.TOOL_CATALOG, 'active': 'remote',
    })


@require_POST
@access.require_org_perm(VIEW)
def remote_detect(request, org_id):
    org = request.threat_org
    _require_edit(request, org)
    summary = remote_access.detect(org, user=request.user, request=request)
    if summary['connected'] is None:
        messages.info(request, 'No RMM software inventory is held for this customer, so nothing could be detected.')
    else:
        msg = (f'{summary["tools"]} remote access tool(s) in the RMM inventory: {summary["unauthorized"]} '
               f'unauthorized, {summary["redundant"]} redundant, {summary["abandoned"]} abandoned, '
               f'{summary["undocumented"]} undocumented.')
        if summary['connected'] is False:
            msg += ' The RMM data is stale or the connection is down, so these results are marked stale.'
        messages.success(request, msg)
    return redirect('threat_exposure:remote_list', org_id=org.pk)


@require_POST
@access.require_org_perm(VIEW)
def remote_detection_review(request, org_id, pk):
    org = request.threat_org
    _require_edit(request, org)
    detection = access.get_object_or_404(RemoteToolDetection.objects.filter(organization=org), request.user, EDIT,
                                         pk=pk)
    form = DetectionReviewForm(request.POST, organization=org)
    if not form.is_valid():
        messages.error(request, 'Not saved: ' + '; '.join(e for errs in form.errors.values() for e in errs))
        return redirect('threat_exposure:remote_list', org_id=org.pk)
    before = {'status': detection.status, 'method': detection.method_id, 'review_note': detection.review_note}
    detection.status = form.cleaned_data['status']
    detection.method = form.cleaned_data.get('method') or detection.method
    detection.review_note = (form.cleaned_data.get('review_note') or '').strip()
    detection.reviewed_by = request.user
    detection.reviewed_at = timezone.now()
    detection.updated_by = request.user
    detection.full_clean()
    detection.save()
    audit.record(request.user, 'update', detection, f'Remote access detection "{detection.tool_name}" reviewed: '
                 f'{detection.get_status_display()}', event='threat_remote_detection_reviewed', organization=org,
                 request=request, changes=audit.diff(before, {'status': detection.status,
                                                              'method': detection.method_id,
                                                              'review_note': detection.review_note}))
    remote_access.derive_controls(org, user=request.user)
    messages.success(request, f'"{detection.tool_name}": {detection.get_status_display()}.')
    return redirect('threat_exposure:remote_list', org_id=org.pk)
