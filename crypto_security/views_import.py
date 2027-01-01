"""Import and export pages of Cryptographic Security (158)."""
from __future__ import annotations

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from audit.guard import audited_export
from core import csv_safe

from . import access, audit, exporting, importing
from .forms import ImportForm
from .models import ImportRun


@access.require_org_perm('crypto_import')
def upload(request, org_id):
    form = ImportForm(request.POST or None, request.FILES or None, organization=request.crypto_org)
    if request.method == 'POST' and form.is_valid():
        file = form.cleaned_data['file']
        try:
            run = importing.begin(request.crypto_org, request.user, file.name, file.read(),
                                  importing.options_from(form.cleaned_data))
        except importing.FileRefused as exc:
            form.add_error('file', str(exc))
        else:
            audit.record(request, 'create', run, 'Inventory file uploaded', event='crypto_import_uploaded')
            return redirect('crypto_security:import_run', org_id=org_id, pk=run.pk)
    return render(request, 'crypto_security/import.html', {
        'org': request.crypto_org, 'form': form,
        'runs': ImportRun.objects.filter(organization=request.crypto_org).select_related('created_by')[:20]})


@access.require_org_perm('crypto_import')
@require_GET
def template(request, org_id):
    response = HttpResponse(importing.template_csv(), content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="cryptographic-inventory.csv"'
    return response


def _decide(request, run):
    """Import or discard a waiting run."""
    if run.status != ImportRun.PREVIEW:
        messages.info(request, 'This file was already handled.')
    elif request.POST.get('action') == 'import':
        importing.confirm(run)
        audit.record(request, 'update', run, 'Inventory file import confirmed', event='crypto_import_confirmed')
    elif importing.drop(run, ImportRun.DISCARDED):
        audit.record(request, 'update', run, 'Inventory file discarded', event='crypto_import_discarded')
    return redirect('crypto_security:import_run', org_id=run.organization_id, pk=run.pk)


@access.require_org_perm('crypto_import')
def run_detail(request, org_id, pk):
    run = get_object_or_404(ImportRun, organization=request.crypto_org, pk=pk)
    if request.method == 'POST':
        return _decide(request, run)
    shown = None
    if run.status == ImportRun.PREVIEW:
        parsed = importing.reopen(run)
        if parsed is None:
            importing.drop(run, ImportRun.FAILED, 'The uploaded file has expired. Upload it again.')
        else:
            shown = importing.preview(request.crypto_org, parsed, run.source)
    refused = [(importing.PROBLEMS.get(k, k.replace('_', ' ').capitalize()), n)
               for k, n in (run.counts.get('refused') or {}).items()]
    return render(request, 'crypto_security/import_run.html', {
        'org': request.crypto_org, 'run': run, 'shown': shown, 'refused': refused})


@access.require_org_perm('crypto_export')
@require_GET
@audited_export('crypto_inventory_export', object_type='crypto_security.Organization', own_entry=True)
def export(request, org_id):
    kind = request.GET.get('format', 'csv')
    if kind not in ('csv', 'cbom'):
        raise Http404('Unknown format.')
    org = request.crypto_org
    audit.record(request, 'export', org, f'Cryptographic inventory exported ({kind})',
                 event='crypto_inventory_exported', organization=org)
    if kind == 'csv':
        return csv_safe.streaming_response(exporting.table_rows(org), 'cryptographic-inventory.csv')
    response = JsonResponse(exporting.cbom(org, timezone.now()), json_dumps_params={'indent': 1})
    response['Content-Disposition'] = 'attachment; filename="cryptographic-inventory.cdx.json"'
    return response
