"""118.12 Backup and disaster recovery pages: the critical systems table
(backup jobs and restore tests kept apart, with source and freshness), the
documented recovery gaps, and the backup controls."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render

from . import access, audit
from .forms_resilience import BackupSystemForm
from .models import BackupSystemRecord
from .resilience import backup, capture
from .views_resilience import area_context


@access.require_org_perm(capture.VIEW_PERM)
def backup_home(request, org_id):
    org = request.threat_org
    rows, truncated = backup.system_rows(org)
    ctx = area_context(request, org, 'backup', backup.suggestions(org, rows))
    ctx.update({'systems': rows, 'truncated': truncated, 'gaps': backup.gaps(rows)})
    return render(request, 'threat_exposure/backup/home.html', ctx)


def _snapshot(obj):
    data = {}
    for f in BackupSystemForm.Meta.fields:
        v = getattr(obj, f'{f}_id', None) if f in ('asset', 'application', 'backup_plan', 'protected_system',
                                                   'procedure_document') else getattr(obj, f)
        data[f] = v.isoformat() if hasattr(v, 'isoformat') else v
    return data


@access.require_org_perm(capture.VIEW_PERM)
def backup_system_edit(request, org_id, pk=None):
    org = request.threat_org
    obj = None
    if pk is not None:
        obj = access.get_object_or_404(BackupSystemRecord.objects.filter(organization=org), request.user,
                                       capture.VIEW_PERM, pk=pk)
    can_edit = access.has_perm(request.user, org, capture.EDIT_PERM)
    initial = {}
    if obj is None:
        for f in ('asset', 'application'):
            if (request.GET.get(f) or '').isdigit():
                initial[f] = int(request.GET[f])
    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied('Editing an assessment needs threat_edit_assessments.')
        form = BackupSystemForm(request.POST, instance=obj, organization=org)
        if form.is_valid():
            with transaction.atomic():
                before = {} if obj is None else _snapshot(BackupSystemRecord.objects.get(pk=obj.pk))
                rec = form.save(commit=False)
                rec.organization = org
                if obj is None:
                    rec.created_by = request.user
                rec.updated_by = request.user
                rec.set_provenance('manual')
                rec.save()
                changes = audit.diff(before, _snapshot(rec))
                audit.record(request.user, 'create' if obj is None else 'update', rec,
                             f'Backup and recovery of {rec.label}', event='threat_backup_system_saved',
                             organization=org, request=request, changes=changes)
            messages.success(request, f'Backup and recovery of {rec.label} saved.')
            return redirect('threat_exposure:backup_home', org_id=org.pk)
    else:
        form = BackupSystemForm(instance=obj, organization=org, initial=initial)
    return render(request, 'threat_exposure/backup/system_form.html', {
        'org': org, 'form': form, 'record': obj, 'can_edit': can_edit, 'area_conf': capture.AREAS['backup'],
    })
