"""Generic JSON import (95.11): upload, choose the customer, then the shared
plan / mapping / apply / rollback / verify pages of the migration rehearsal.

Same access rule as the other migration tools (superusers, and only the
customers the request may access); every upload and refusal is audited.
The file is stored where export bundles are (never served) and deleted once
its records are staged.
"""
from __future__ import annotations

import hashlib

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .models import ImportJob, MigrationPlan
from .rehearsal_views import _audit, _busy, _enqueue, _orgs, _plan, superuser_required
from .services.json_import import JSONImportError, customers, max_bytes, parse


class JSONImportForm(forms.Form):
    file = forms.FileField(
        label='JSON file', widget=forms.ClearableFileInput(attrs={'class': 'form-control',
                                                                  'accept': '.json,application/json'}),
        help_text='A file in the Clientst0r import format (docs/importing-json.md).')
    source_account = forms.CharField(
        max_length=255, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'old-system'}),
        help_text='Names where the records come from. Later files from the same place must use the same name: '
                  'it is how records imported earlier are recognised.')


def _read(upload):
    """(content, data) of an uploaded file, or JSONImportError."""
    if upload.size > max_bytes():
        raise JSONImportError(f'the file is larger than the import limit ({max_bytes() // (1024 * 1024)} MB)')
    content = upload.read(max_bytes() + 1)
    return content, parse(content)


def _store(plan, upload):
    content, data = _read(upload)
    if plan.source_bundle:
        plan.source_bundle.delete(save=False)
    plan.source_bundle.save('import.json', ContentFile(content), save=False)
    plan.source_bundle_name = str(upload.name)[:255]
    plan.source_bundle_sha256 = hashlib.sha256(content).hexdigest()
    plan.save(update_fields=['source_bundle', 'source_bundle_name', 'source_bundle_sha256'])
    return data


@login_required
@superuser_required
def json_create(request):
    form = JSONImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        job = ImportJob.objects.create(source_type='json', started_by=request.user, dry_run=True,
                                       use_fuzzy_matching=False, skip_duplicates=True, import_contacts=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account=d['source_account'].strip().lower(),
                                            source_organization_id='')
        try:
            data = _store(plan, d['file'])
        except JSONImportError as exc:
            plan.delete()
            job.delete()
            form.add_error('file', str(exc))
            from audit.models import AuditLog
            AuditLog.log(user=request.user, action='import', object_type='migration_rehearsal',
                         description=f'JSON import refused: {str(exc)[:200]}', path=request.path, success=False)
        else:
            found = customers(data)
            job.add_log(f'JSON import file uploaded ({plan.source_bundle_name}, sha256 '
                        f'{plan.source_bundle_sha256[:12]}): {len(found)} customer(s)')
            _audit(request, 'import', plan, 'JSON import file uploaded',
                   extra={'sha256': plan.source_bundle_sha256, 'customers': len(found)})
            return redirect('imports:json_choose_customer', pk=plan.pk)
    return render(request, 'imports/json_form.html', {'form': form, 'max_mb': max_bytes() // (1024 * 1024)})


def _file_data(plan):
    with plan.source_bundle.open('rb') as fh:
        return parse(fh.read())


def _posted_choice(request, found, orgs):
    """(file customer, Clientst0r customer) from the POST; either is None when not chosen or not allowed.
    Only customers this request may access (`orgs`) are accepted."""
    cid = request.POST.get('source_customer', '')
    match = next((c for c in found if c[0] == cid), None)
    target = request.POST.get('target_organization') or ''
    org = orgs.filter(pk=target or 0).first() if target.isdigit() else None
    return match, org


def _save_customer_choice(plan, match, org):
    plan.source_organization_id = match[0]
    plan.source_organization_name = match[1]
    plan.save(update_fields=['source_organization_id', 'source_organization_name'])
    job = plan.import_job
    job.target_organization = org
    job.save(update_fields=['target_organization'])
    job.add_log(f'File customer {match[0]} ({match[1]}) -> customer {org.name}')


@login_required
@superuser_required
def json_choose_customer(request, pk):
    plan = _plan(request, pk)
    if plan.source_system != 'json' or plan.staged_at or plan.status not in plan.EDITABLE_STATUSES:
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        found = customers(_file_data(plan))
    except (JSONImportError, OSError, ValueError) as exc:
        messages.error(request, f'The uploaded file cannot be read: {exc}')
        return redirect('imports:rehearsal_detail', pk=pk)
    orgs = _orgs(request)
    error = ''
    if request.method == 'POST':
        # Only customers this request may access: anything else is refused.
        match, org = _posted_choice(request, found, orgs)
        if match is None or org is None:
            error = 'Choose the customer in the file and the Clientst0r customer it goes to.'
            _audit(request, 'import', plan, 'JSON import customer choice refused', success=False,
                   extra={'target_organization': (request.POST.get('target_organization') or '')[:20]})
        else:
            _save_customer_choice(plan, match, org)
            return _enqueue(request, plan, 'stage', 'Reading the file and building the plan')
    return render(request, 'imports/json_customer.html', {
        'plan': plan, 'customers': found, 'orgs': orgs, 'error': error,
    }, status=400 if error else 200)


@login_required
@superuser_required
@require_POST
def json_upload_again(request, pk):
    plan = _plan(request, pk)
    if plan.source_system != 'json' or plan.status not in plan.EDITABLE_STATUSES or _busy(request, plan):
        return redirect('imports:rehearsal_detail', pk=pk)
    upload = request.FILES.get('file')
    if upload is None:
        messages.error(request, 'Choose the JSON file to upload.')
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        data = _store(plan, upload)
    except JSONImportError as exc:
        messages.error(request, str(exc))
        _audit(request, 'import', plan, 'JSON import file refused', success=False, extra={'reason': str(exc)[:200]})
        return redirect('imports:rehearsal_detail', pk=pk)
    if plan.source_organization_id not in {c[0] for c in customers(data)}:
        plan.delete_bundle()
        messages.error(request, f'Customer {plan.source_organization_id} is not in this file.')
        return redirect('imports:rehearsal_detail', pk=pk)
    _audit(request, 'import', plan, 'JSON import file uploaded again', extra={'sha256': plan.source_bundle_sha256})
    return _enqueue(request, plan, 'stage', 'Reading the file again and rebuilding the plan')
