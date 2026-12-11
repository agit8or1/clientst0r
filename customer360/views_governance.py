"""116.28 import / bulk edit and 116.29 history, deleted records, change rules
and change requests — the customer's Customer 360 data pages.

Every view: customer360.access.get_org_or_404 (customer users and customers
outside reach get 404), the record kind's own read flags for what is listed
(a section the user may not read is left out), its edit permission for any
change, and an AuditLog entry for every change.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import access, change_requests as cr, data_ops, history, record_types
from core.client_ip import get_client_ip


def _audit(request, action, org, object_type, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path[:500],
                 extra_data={'event': f'customer360_{object_type}_{action}', **extra})


def _back(org):
    return reverse('accounts:organization_detail', args=[org.pk])


def _style(form):
    from django import forms
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            css = 'form-check-input'
        elif isinstance(w, forms.Select):
            css = 'form-select'
        else:
            css = 'form-control'
        w.attrs.setdefault('class', css)


# -- display helpers -------------------------------------------------------------------

def _field_label(model, name):
    if model is None:
        return name.replace('_', ' ').capitalize()
    try:
        return str(model._meta.get_field(name).verbose_name).capitalize()
    except Exception:  # noqa: BLE001
        return name.replace('_', ' ').capitalize()


def _is_vault(model, name):
    try:
        f = model._meta.get_field(name)
    except Exception:  # noqa: BLE001
        return False
    return bool(f.is_relation and f.related_model and f.related_model._meta.label_lower == 'vault.password')


def _show(value):
    if value in (None, '', []):
        return '—'
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return str(value)


def change_rows(key, changes):
    model = cr.model_for_key(key)
    rows = []
    for name, pair in sorted((changes or {}).items()):
        before, after = (pair + [None, None])[:2] if isinstance(pair, list) else (None, pair)
        if model is not None and _is_vault(model, name):
            before = after = None
            rows.append({'field': _field_label(model, name), 'before': '(vault entry)',
                         'after': '(vault entry changed)'})
            continue
        rows.append({'field': _field_label(model, name), 'before': _show(before), 'after': _show(after)})
    return rows


# -- 116.29 history ------------------------------------------------------------------------

@login_required
def history_list(request, org_id):
    from .models import RecordChange
    org = access.get_org_or_404(request, org_id)
    qs = RecordChange.objects.filter(organization_id=org.pk).select_related('user')
    keys = set(qs.values_list('record_key', flat=True).distinct())
    allowed = cr.readable_keys(request, org, keys)
    qs = qs.filter(record_key__in=allowed)
    record_key = request.GET.get('record', '')
    record_id = request.GET.get('id', '')
    record = None
    if record_key and record_id.isdigit():
        if record_key not in allowed:
            raise Http404
        qs = qs.filter(record_key=record_key, record_id=int(record_id))
        record = cr.get_record(org, record_key, int(record_id))
    page = Paginator(qs.order_by('-created_at', '-pk'), 50).get_page(request.GET.get('page'))
    rows = [{'change': c, 'rows': change_rows(c.record_key, c.changes)} for c in page]
    can_request = bool(record is not None and access.can_edit(request, org, cr.edit_perm_for_key(record_key)))
    return render(request, 'customer360/governance/history.html', {
        'organization': org, 'page': page, 'rows': rows, 'record': record, 'record_key': record_key,
        'record_id': record_id, 'can_request': can_request, 'back': _back(org),
    })


@login_required
def deleted_list(request, org_id):
    from .models import DeletedRecord
    org = access.get_org_or_404(request, org_id)
    qs = DeletedRecord.objects.filter(organization_id=org.pk).select_related('deleted_by', 'restored_by')
    allowed = cr.readable_keys(request, org, set(qs.values_list('record_key', flat=True).distinct()))
    show_restored = request.GET.get('restored') == '1'
    qs = qs.filter(record_key__in=allowed)
    if not show_restored:
        qs = qs.filter(restored_at__isnull=True)
    page = Paginator(qs, 50).get_page(request.GET.get('page'))
    rows = [{'d': d, 'can_restore': (not d.is_restored
                                     and access.can_edit(request, org, cr.edit_perm_for_key(d.record_key)))}
            for d in page]
    return render(request, 'customer360/governance/deleted.html', {
        'organization': org, 'page': page, 'rows': rows, 'show_restored': show_restored, 'back': _back(org)})


@login_required
@require_POST
def restore_record(request, org_id, pk):
    from .models import DeletedRecord
    org = access.get_org_or_404(request, org_id)
    deleted = get_object_or_404(DeletedRecord, pk=pk, organization_id=org.pk)
    if not cr.may_read_key(request, org, deleted.record_key):
        raise Http404
    access.require_edit(request, org, cr.edit_perm_for_key(deleted.record_key))
    try:
        obj = history.restore(deleted, request.user, request)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('customer360:deleted_records', org.pk)
    _audit(request, 'restore', org, 'record', obj, f'{deleted.record_label} restored.',
           record=deleted.record_key, record_id=deleted.record_id)
    messages.success(request, f'{deleted.record_label} restored.')
    return redirect('customer360:deleted_records', org.pk)


# -- 116.29 change rules ------------------------------------------------------------------

@login_required
def change_rules(request, org_id):
    from django import forms
    from .models import CustomerGovernance
    org = access.get_org_or_404(request, org_id)
    if not cr.may_manage_rules(request, org):
        raise PermissionDenied('Changing these rules needs the Manage customer settings permission.')
    gov = CustomerGovernance.objects.filter(organization=org).first() or CustomerGovernance(organization=org)
    form_class = forms.modelform_factory(CustomerGovernance, fields=[
        'require_change_approval', 'approver_perm', 'protect_financial', 'financial_perm', 'protect_security',
        'security_perm'])
    if request.method == 'POST':
        form = form_class(request.POST, instance=gov)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.organization = org
            obj.updated_by = request.user
            obj.save()
            _audit(request, 'update', org, 'change_rules', obj, f'Customer 360 change rules of {org.name} saved.',
                   fields=sorted(form.changed_data), **{k: form.cleaned_data[k] for k in form.cleaned_data})
            messages.success(request, 'Change rules saved.')
            return redirect('customer360:change_rules', org.pk)
    else:
        form = form_class(instance=gov)
    _style(form)
    return render(request, 'customer360/governance/rules.html', {
        'organization': org, 'form': form, 'back': _back(org)})


# -- 116.29 change requests ---------------------------------------------------------------

@login_required
def change_request_list(request, org_id):
    from .models import PendingChange
    org = access.get_org_or_404(request, org_id)
    qs = PendingChange.objects.filter(organization=org).select_related('requested_by', 'decided_by')
    allowed = cr.readable_keys(request, org, set(qs.values_list('record_key', flat=True).distinct()))
    status = request.GET.get('status', 'pending')
    qs = qs.filter(record_key__in=allowed)
    if status in dict(PendingChange.STATUS_CHOICES):
        qs = qs.filter(status=status)
    approver = cr.is_approver(request, org)
    rows = [{'p': p, 'rows': change_rows(p.record_key, p.changes),
             'can_decide': approver and p.is_pending and (p.requested_by_id != request.user.pk
                                                          or request.user.is_superuser),
             'can_withdraw': p.is_pending and p.requested_by_id == request.user.pk} for p in qs[:200]]
    return render(request, 'customer360/governance/change_requests.html', {
        'organization': org, 'rows': rows, 'status': status, 'statuses': PendingChange.STATUS_CHOICES,
        'back': _back(org)})


@login_required
def change_request_new(request, org_id, key, pk):
    org = access.get_org_or_404(request, org_id)
    if not cr.may_read_key(request, org, key):
        raise Http404
    obj = cr.get_record(org, key, pk)
    if obj is None:
        raise Http404
    access.require_edit(request, org, cr.edit_perm_for_key(key))
    form_class = cr.change_form_class(type(obj))
    if request.method == 'POST':
        form = cr.scope_form(form_class(request.POST, instance=type(obj)._default_manager.get(pk=obj.pk)), org)
        if form.is_valid():
            try:
                pending = cr.request_change(request, org, obj, form, request.POST.get('reason', ''))
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f'Change requested (#{pending.pk}). An approver will review it.')
                return redirect('customer360:change_requests', org.pk)
    else:
        form = cr.scope_form(form_class(instance=obj), org)
    _style(form)
    return render(request, 'customer360/governance/change_request_form.html', {
        'organization': org, 'form': form, 'record': obj, 'record_label': history.record_label(obj),
        'cancel_url': reverse('customer360:history', args=[org.pk]) + f'?record={key}&id={obj.pk}'})


@login_required
@require_POST
def change_request_decide(request, org_id, pk):
    from .models import PendingChange
    org = access.get_org_or_404(request, org_id)
    pending = get_object_or_404(PendingChange, pk=pk, organization=org)
    if not cr.may_read_key(request, org, pending.record_key):
        raise Http404
    decision = request.POST.get('decision')
    if decision not in ('approve', 'reject'):
        messages.error(request, 'Choose approve or reject.')
        return redirect('customer360:change_requests', org.pk)
    try:
        cr.decide(request, pending, decision == 'approve', request.POST.get('note', ''))
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        if pending.status == PendingChange.STATUS_FAILED:
            messages.warning(request, f'Approved, but the change could not be applied: {pending.decision_note}')
        else:
            messages.success(request, f'Change request #{pending.pk} {pending.get_status_display().lower()}.')
    return redirect('customer360:change_requests', org.pk)


@login_required
@require_POST
def change_request_withdraw(request, org_id, pk):
    from .models import PendingChange
    org = access.get_org_or_404(request, org_id)
    pending = get_object_or_404(PendingChange, pk=pk, organization=org)
    try:
        cr.withdraw(request, pending)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Change request withdrawn.')
    return redirect('customer360:change_requests', org.pk)


# -- 116.28 import -----------------------------------------------------------------------

def _rt_or_404(request, org, segment, edit=True):
    rt = record_types.get(segment)
    if rt is None:
        raise Http404
    if not all(access.can_edit(request, org, p) for p in rt.view_perms):
        raise Http404
    if edit:
        access.require_edit(request, org, rt.edit_perm)
    return rt


def _editable_types(request, org):
    return [rt for rt in record_types.writable()
            if all(access.can_edit(request, org, p) for p in rt.view_perms)
            and access.can_edit(request, org, rt.edit_perm)]


@login_required
def import_start(request, org_id):
    from .models import ImportBatch
    org = access.get_org_or_404(request, org_id)
    types = _editable_types(request, org)
    if not types:
        raise PermissionDenied('Your role may not change Customer 360 records of this customer.')
    if request.method == 'POST':
        rt = _rt_or_404(request, org, request.POST.get('record_type', ''))
        upload = request.FILES.get('file')
        if upload is None:
            messages.error(request, 'Choose a CSV file.')
        else:
            try:
                batch = data_ops.stage(rt, org, request.user, upload.name, upload.read(),
                                       skip_duplicates=request.POST.get('skip_duplicates', '1') == '1')
            except data_ops.ImportError_ as exc:
                messages.error(request, str(exc))
            else:
                _audit(request, 'create', org, 'import', batch, f'{rt.label} import staged ({len(batch.rows)} rows).',
                       record_type=rt.segment, counts=batch.counts())
                return redirect('customer360:import_preview', org.pk, batch.pk)
    allowed = {rt.segment for rt in types}
    batches = [b for b in ImportBatch.objects.filter(organization=org).select_related('created_by')[:30]
               if b.record_type in allowed]
    return render(request, 'customer360/governance/import_start.html', {
        'organization': org, 'types': types, 'batches': batches, 'back': _back(org),
        'max_rows': data_ops.MAX_ROWS})


@login_required
def import_template(request, org_id, segment):
    org = access.get_org_or_404(request, org_id)
    rt = _rt_or_404(request, org, segment)
    response = HttpResponse(data_ops.template_csv(rt, org, request.user), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="customer360-{segment}-template.csv"'
    return response


@login_required
def import_preview(request, org_id, pk):
    from .models import ImportBatch
    org = access.get_org_or_404(request, org_id)
    batch = get_object_or_404(ImportBatch, pk=pk, organization=org)
    rt = _rt_or_404(request, org, batch.record_type)
    blank = record_types.form_for(rt, org, request.user)
    fields = [(n, str(blank.fields[n].label or n)) for n in record_types.importable_fields(blank)]
    if request.method == 'POST' and batch.status == ImportBatch.STATUS_STAGED:
        mapping = {c: request.POST.get(f'map_{i}', '') for i, c in enumerate(batch.columns) if c}
        data_ops.remap(batch, rt, request.user, mapping)
        messages.success(request, 'Column mapping saved and the rows checked again.')
        return redirect('customer360:import_preview', org.pk, batch.pk)
    rows = []
    for entry, row in zip(batch.results, batch.rows):
        rows.append({'entry': entry, 'values': [row.get(c, '') for c in batch.columns if c]})
    return render(request, 'customer360/governance/import_preview.html', {
        'organization': org, 'batch': batch, 'rt': rt, 'fields': fields, 'rows': rows,
        'columns': [(i, c, batch.mapping.get(c, '')) for i, c in enumerate(batch.columns) if c],
        'counts': batch.counts(), 'back': _back(org)})


@login_required
@require_POST
def import_commit(request, org_id, pk):
    from .models import ImportBatch
    org = access.get_org_or_404(request, org_id)
    batch = get_object_or_404(ImportBatch, pk=pk, organization=org)
    rt = _rt_or_404(request, org, batch.record_type)
    try:
        data_ops.commit(batch, rt, request.user, request)
    except (ValueError, PermissionDenied) as exc:
        messages.error(request, str(exc))
        return redirect('customer360:import_preview', org.pk, batch.pk)
    _audit(request, 'create', org, 'import', batch, f'{rt.label} import ran: {len(batch.created_ids)} created.',
           record_type=rt.segment, created=len(batch.created_ids), counts=batch.counts())
    messages.success(request, f'{len(batch.created_ids)} {rt.label.lower()} imported.')
    return redirect('customer360:import_preview', org.pk, batch.pk)


@login_required
@require_POST
def import_rollback(request, org_id, pk):
    from .models import ImportBatch
    org = access.get_org_or_404(request, org_id)
    batch = get_object_or_404(ImportBatch, pk=pk, organization=org)
    rt = _rt_or_404(request, org, batch.record_type)
    try:
        removed = data_ops.rollback(batch, rt, request.user, request)
    except (ValueError, PermissionDenied) as exc:
        messages.error(request, str(exc))
        return redirect('customer360:import_preview', org.pk, batch.pk)
    _audit(request, 'delete', org, 'import', batch, f'{rt.label} import rolled back: {removed} removed.',
           record_type=rt.segment, removed=removed)
    messages.success(request, f'Import rolled back: {removed} records removed (restorable under Deleted records).')
    return redirect('customer360:import_preview', org.pk, batch.pk)


# -- 116.28 bulk edit -----------------------------------------------------------------------

@login_required
def bulk_edit(request, org_id, segment):
    org = access.get_org_or_404(request, org_id)
    rt = _rt_or_404(request, org, segment)
    blank = record_types.form_for(rt, org, request.user)
    fields = record_types.bulk_fields(blank)
    if request.method == 'POST':
        ids = request.POST.getlist('ids')
        op = request.POST.get('op', '')
        field = request.POST.get('field') or None
        if not ids:
            messages.error(request, 'Choose at least one record.')
        else:
            try:
                changed, failures = data_ops.bulk_apply(rt, org, request.user, ids, op, field,
                                                        request.POST.get('value', ''), request)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                _audit(request, 'update', org, 'bulk_edit', org, f'{rt.label}: bulk {op} on {changed} records.',
                       record_type=rt.segment, op=op, field=field, ids=[int(i) for i in ids if i.isdigit()],
                       failed=len(failures))
                if changed:
                    messages.success(request, f'{changed} {rt.label.lower()} changed.')
                for obj, msg in failures[:10]:
                    messages.error(request, f'{record_types.title_of(rt, obj)}: {msg}')
                if not changed and not failures:
                    messages.info(request, 'Nothing needed changing.')
            return redirect('customer360:bulk_edit', org.pk, segment)
    qs = rt.queryset(org)
    show_archived = request.GET.get('archived') == '1'
    if rt.archive_field and not show_archived:
        qs = qs.filter(**{rt.archive_field: False})
    if segment == 'business-applications':
        qs = qs.select_related('service')
    rows = [{'obj': o, 'title': record_types.title_of(rt, o),
             'archived': bool(getattr(o, rt.archive_field, False)) if rt.archive_field else False}
            for o in qs.order_by('pk')[:500]]
    return render(request, 'customer360/governance/bulk_edit.html', {
        'organization': org, 'rt': rt, 'rows': rows, 'fields': fields, 'show_archived': show_archived,
        'types': _editable_types(request, org), 'back': _back(org)})
