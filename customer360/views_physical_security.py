"""116.39 physical security records: add, edit, delete.

The records are listed on the customer page (Physical security tab) and, per
location, on the site sheet. Access rules: customer360.physical_security
(staff only, customer in reach, assets_view to read, assets_edit to change).
Every change writes an AuditLog entry; nothing is sent anywhere.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from customer360 import physical_security as P
from customer360 import sites
from customer360.forms_physical_security import (AccessControlSystemForm, AccessDoorForm, CameraForm,
                                                 IntrusionAlarmSystemForm, VideoSurveillanceSystemForm)
from customer360.models import (AccessControlSystem, AccessDoor, Camera, IntrusionAlarmSystem,
                                VideoSurveillanceSystem)
from customer360.views_sites import _audit

SECTION_KEY = 'physicalsecurity'

# kind (URL) -> (model, form, label, audit object_type)
RECORD_KINDS = {
    'access': (AccessControlSystem, AccessControlSystemForm, 'Access control system', 'c360_access_control'),
    'door': (AccessDoor, AccessDoorForm, 'Door / reader', 'c360_access_door'),
    'video': (VideoSurveillanceSystem, VideoSurveillanceSystemForm, 'Video surveillance system',
              'c360_video_system'),
    'camera': (Camera, CameraForm, 'Camera', 'c360_camera'),
    'alarm': (IntrusionAlarmSystem, IntrusionAlarmSystemForm, 'Intrusion alarm system', 'c360_alarm_system'),
}
# Children: the URL parameter that preselects their parent system.
_PARENT = {'door': 'system', 'camera': 'system'}


def _kind_or_404(kind):
    if kind not in RECORD_KINDS:
        raise Http404('Unknown record type.')
    return RECORD_KINDS[kind]


def _section_url(org):
    return reverse('accounts:organization_detail', args=[org.pk]) + f'?tab={SECTION_KEY}'


def _return_location(request, org):
    loc = request.POST.get('return_location') or request.GET.get('location') or ''
    if loc.isdigit():
        try:
            return sites.location_or_404(org, int(loc))
        except Http404:
            return None
    return None


def _done(request, org):
    loc = _return_location(request, org)
    if loc is not None:
        return redirect('customer360:site_sheet', org_id=org.pk, location_id=loc.pk)
    return redirect(_section_url(org))


@login_required
def record_edit(request, org_id, kind, pk=None):
    org = P.org_or_404(request, org_id)
    model, form_class, label, object_type = _kind_or_404(kind)
    P.require_edit(request, org)
    instance = sites.record_or_404(model, org, pk) if pk else model(organization=org)
    creating = pk is None
    if request.method == 'POST':
        form = form_class(request.POST, instance=instance, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                if creating:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                form.save_m2m()
                _audit(request, 'create' if creating else 'update', org, object_type, obj,
                       f'{label} {"added" if creating else "updated"}: {obj}', {'changed': sorted(form.changed_data)})
            messages.success(request, f'{label} "{obj}" saved.')
            return _done(request, org)
    else:
        initial = {}
        if creating:
            parent = request.GET.get(_PARENT.get(kind, '-')) or ''
            if parent.isdigit():
                initial['system'] = int(parent)
            loc = _return_location(request, org)
            if loc is not None:
                if 'locations' in form_class._meta.fields:
                    initial['locations'] = [loc.pk]
                elif 'location' in form_class._meta.fields:
                    initial['location'] = loc.pk
        form = form_class(instance=instance, organization=org, user=request.user, initial=initial)
    loc = _return_location(request, org)
    return render(request, 'customer360/physsec_form.html', {
        'organization': org, 'form': form, 'kind': kind, 'label': label,
        'record': None if creating else instance,
        'return_location': loc.pk if loc is not None else '',
        'cancel_url': (reverse('customer360:site_sheet', args=[org.pk, loc.pk]) if loc is not None
                       else _section_url(org)),
    })


@login_required
@require_POST
def record_delete(request, org_id, kind, pk):
    org = P.org_or_404(request, org_id)
    model, _form, label, object_type = _kind_or_404(kind)
    P.require_edit(request, org)
    obj = sites.record_or_404(model, org, pk)
    from django.contrib.contenttypes.models import ContentType
    from customer360.models import RecordVerification
    with transaction.atomic():
        _audit(request, 'delete', org, object_type, obj, f'{label} deleted: {obj}')
        RecordVerification.objects.filter(content_type=ContentType.objects.get_for_model(model),
                                          object_id=obj.pk).delete()
        obj.delete()
    messages.success(request, f'{label} deleted.')
    return _done(request, org)
