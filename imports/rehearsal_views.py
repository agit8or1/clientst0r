"""Views for the one-customer IT Glue / Hudu migration rehearsal and the
per-customer inventory export.

Rehearsal views are superuser-only, like the Data Import tab and the legacy
import screens (`imports.views.is_import_admin`), and only reach plans whose
target customer the request may access. The per-customer inventory export
stays open to MSP staff (its sections are gated by each permission). Apply and
rollback are POST-only and audit-logged.
"""
from __future__ import annotations

import json
import logging
from urllib.parse import urlparse

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.models import Organization
from core.tenancy import accessible_org_ids
from .models import ImportJob, MigrationPlan, PlanItem
from .migration import planner
from .migration.planner import PlanChanged, PlanError
from .migration.targets import SPECS, current
from audit.guard import audited_export

logger = logging.getLogger('imports')


def is_msp_staff(user):
    """Superusers and MSP staff (profile user type Staff). Customer
    (portal) users never reach the migration tools."""
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    return bool(profile is not None and getattr(profile, 'is_staff_user', lambda: False)())


staff_required = user_passes_test(is_msp_staff)


def is_rehearsal_admin(user):
    """Who may use the migration rehearsal: superusers only, the same rule
    as the Data Import tab and the legacy import screens."""
    from .views import is_import_admin
    return is_import_admin(user) and user.is_active


superuser_required = user_passes_test(is_rehearsal_admin)


def _orgs(request):
    allowed = accessible_org_ids(request)
    qs = Organization.objects.filter(is_active=True).order_by('name')
    return qs if allowed is None else qs.filter(pk__in=allowed)


def _plans(request):
    allowed = accessible_org_ids(request)
    qs = MigrationPlan.objects.select_related('import_job', 'import_job__target_organization')
    return qs if allowed is None else qs.filter(import_job__target_organization_id__in=allowed)


def _plan(request, pk):
    return get_object_or_404(_plans(request), pk=pk)


def _audit(request, action, plan_or_org, description, extra=None, success=True):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    if isinstance(plan_or_org, MigrationPlan):
        org, obj_type, obj_id, rep = (plan_or_org.organization, 'migration_rehearsal', plan_or_org.pk,
                                      str(plan_or_org)[:255])
    else:
        org, obj_type, obj_id, rep = plan_or_org, 'organization', plan_or_org.pk, plan_or_org.name[:255]
    AuditLog.log(user=request.user, action=action, organization=org, object_type=obj_type,
                 object_id=obj_id, object_repr=rep, description=description,
                 ip_address=get_client_ip(request), user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                 path=request.path, extra_data=extra or {}, success=success)


class RehearsalForm(forms.Form):
    source_type = forms.ChoiceField(choices=[('itglue', 'IT Glue'), ('hudu', 'Hudu'), ('atera', 'Atera'),
                                             ('superops', 'SuperOps'), ('connectwise', 'ConnectWise PSA'),
                                             ('autotask', 'Autotask PSA'), ('halo', 'HaloPSA'),
                                             ('syncro', 'Syncro')],
                                    widget=forms.Select(attrs={'class': 'form-select'}))
    source_url = forms.URLField(required=False, widget=forms.URLInput(attrs={
        'class': 'form-control', 'placeholder': 'https://api.itglue.com or https://yourco.huducloud.com'}),
        help_text='Required for IT Glue and Hudu. Atera defaults to https://app.atera.com, SuperOps to '
                  'https://api.superops.ai (use https://euapi.superops.ai for an EU account).')
    source_api_key = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}),
                                     help_text='Stored encrypted; never shown again or written to logs.')
    customer_subdomain = forms.CharField(
        required=False, max_length=100, widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='SuperOps only: the subdomain of your SuperOps account (yourco in yourco.superops.ai).')
    client_id = forms.CharField(
        required=False, max_length=100, widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='ConnectWise PSA only: the clientId of your integration (not a secret).')
    integration_code = forms.CharField(
        required=False, max_length=100, widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='Autotask only: the API integration code (tracking identifier) of the API user.')
    source_account = forms.CharField(
        required=False, max_length=255, widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='Optional. Distinguishes two accounts on the same host; defaults to the API host.')
    source_organization_id = forms.CharField(
        max_length=100, widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='IT Glue organization ID or Hudu company ID of the ONE customer to rehearse.')
    target_organization = forms.ModelChoiceField(
        queryset=Organization.objects.none(), widget=forms.Select(attrs={'class': 'form-select'}),
        help_text='The Clientst0r customer the records go to.')

    DEFAULT_URLS = {'atera': 'https://app.atera.com', 'superops': 'https://api.superops.ai',
                    'connectwise': 'https://api-na.myconnectwise.net/v4_6_release/apis/3.0'}
    # Extra non-secret setting each source needs, stored with the job (95.3).
    EXTRA_SETTINGS = {'connectwise': ('client_id', 'Enter the clientId of the ConnectWise integration.'),
                      'autotask': ('integration_code', 'Enter the Autotask API integration code.')}

    def __init__(self, *args, orgs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['target_organization'].queryset = orgs

    def clean(self):
        d = super().clean()
        source = d.get('source_type')
        if not d.get('source_url'):
            if source in self.DEFAULT_URLS:
                d['source_url'] = self.DEFAULT_URLS[source]
            else:
                self.add_error('source_url', 'Enter the API URL of the source.')
        sub = (d.get('customer_subdomain') or '').strip().lower()
        if source == 'superops':
            import re
            if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', sub):
                self.add_error('customer_subdomain', 'Enter the SuperOps account subdomain (letters, digits, -).')
        d['customer_subdomain'] = sub if source == 'superops' else ''
        extra = self.EXTRA_SETTINGS.get(source)
        if extra and not (d.get(extra[0]) or '').strip():
            self.add_error(extra[0], extra[1])
        for name, _msg in self.EXTRA_SETTINGS.values():
            d[name] = (d.get(name) or '').strip() if extra and extra[0] == name else ''
        return d


@login_required
@superuser_required
def rehearsal_list(request):
    return render(request, 'imports/rehearsal_list.html', {'plans': _plans(request)})


@login_required
@superuser_required
def rehearsal_create(request):
    form = RehearsalForm(request.POST or None, orgs=_orgs(request))
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        account = (d['source_account'] or d['customer_subdomain'] or urlparse(d['source_url']).hostname
                   or '').strip().lower()
        job = ImportJob.objects.create(
            source_type=d['source_type'], source_url=d['source_url'], source_api_key=d['source_api_key'],
            target_organization=d['target_organization'], started_by=request.user, dry_run=True,
            use_fuzzy_matching=False, skip_duplicates=True,
            field_mappings={k: d[k] for k in ('customer_subdomain', 'client_id', 'integration_code') if d[k]},
            import_contacts=True, import_locations=True, import_networks=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account=account,
                                            source_organization_id=d['source_organization_id'].strip())
        job.add_log(f'Migration rehearsal created for source organization {plan.source_organization_id}')
        messages.success(request, 'Rehearsal created. Fetch the source data to build the plan.')
        return redirect('imports:rehearsal_detail', pk=plan.pk)
    return render(request, 'imports/rehearsal_form.html', {'form': form})


def _type_choices(plan):
    """Source layouts / flexible asset types seen in the staging, for the
    type-mapping corrections."""
    from .migration.normalize import (ALL_PROCEDURES, FLEXIBLE_KINDS, PROCEDURE_KINDS, hudu_layout_kind,
                                      hudu_procedure_kind, itglue_flexible_kind)
    out = []
    overrides = plan.type_overrides or {}
    if plan.source_system not in ('itglue', 'hudu'):
        return []  # value mappings live on the mapping page
    if plan.source_system == 'hudu':
        seen = sorted({(r.raw.get('asset_layout_name') or r.raw.get('asset_type') or '')
                       for r in plan.staged.filter(source_type='asset')})
        for name in seen:
            out.append({'group': 'hudu_layouts', 'name': name, 'kind': hudu_layout_kind(name, overrides),
                        'choices': ['asset', 'contact', 'location', 'skip']})
        if plan.staged.filter(source_type='procedure').exists():
            out.append({'group': 'hudu_procedures', 'name': ALL_PROCEDURES,
                        'kind': hudu_procedure_kind(overrides), 'choices': list(PROCEDURE_KINDS)})
    else:
        seen = sorted({r.raw.get('_type_name') or '' for r in plan.staged.filter(source_type='flexible_asset')})
        for name in seen:
            out.append({'group': 'itglue_flexible_types', 'name': name,
                        'kind': itglue_flexible_kind(name, overrides), 'choices': list(FLEXIBLE_KINDS)})
    return out


@login_required
@superuser_required
def rehearsal_detail(request, pk):
    plan = _plan(request, pk)
    summary = planner.summary(plan) if plan.planned_at else None
    report = None
    if plan.status in ('applied', 'partially_applied', 'applying', 'rolled_back', 'partially_rolled_back'):
        from .migration.report import build_report
        report = build_report(plan)
    return render(request, 'imports/rehearsal_detail.html', {
        'plan': plan, 'job': plan.import_job, 'summary': summary, 'report': report,
        'type_choices': _type_choices(plan) if plan.staged_at else [],
        'can_edit': plan.status in plan.EDITABLE_STATUSES,
        'categories': planner.CATEGORIES,
        'task_active': plan.task_state in ('queued', 'running'),
        'has_value_mapping': plan.source_system in VALUE_MAPPING_SYSTEMS,
        'file_source': plan.source_system in FILE_SOURCES,
    })


# Sources with a value-mapping page, and sources read from an uploaded file.
VALUE_MAPPING_SYSTEMS = ('itflow', 'atera', 'superops', 'json', 'connectwise', 'autotask', 'halo', 'syncro')
FILE_SOURCES = ('itflow', 'json')


def _enqueue(request, plan, action, label):
    """Queue background work; the scheduler runs it within about a minute."""
    from .migration.tasks import enqueue
    if enqueue(plan, action, request.user):
        _audit(request, 'update', plan, f'Queued: {label}', extra={'action': action})
        messages.success(request, f'{label} queued. It runs in the background; this page refreshes '
                                  'until it finishes.')
    else:
        messages.warning(request, f'Rehearsal work is already {plan.task_state} '
                                  f'({plan.get_task_action_display()}); nothing new was queued.')
    return redirect('imports:rehearsal_detail', pk=plan.pk)


def _busy(request, plan):
    from .migration.tasks import ACTIVE_STATES
    if plan.task_state in ACTIVE_STATES:
        messages.error(request, 'Background work is queued or running for this rehearsal; wait for it to finish.')
        return True
    return False


@login_required
@superuser_required
@require_POST
def rehearsal_stage(request, pk):
    plan = _plan(request, pk)
    if plan.status not in plan.EDITABLE_STATUSES:
        messages.error(request, 'This rehearsal has been applied; start a new one to fetch again.')
        return redirect('imports:rehearsal_detail', pk=pk)
    return _enqueue(request, plan, 'stage', 'Fetching the source data and building the plan')


@login_required
@superuser_required
@require_POST
def rehearsal_build(request, pk):
    plan = _plan(request, pk)
    if plan.status not in plan.EDITABLE_STATUSES or not plan.staged_at:
        messages.error(request, 'Nothing staged to build a plan from.')
        return redirect('imports:rehearsal_detail', pk=pk)
    return _enqueue(request, plan, 'build', 'Rebuilding the plan')


@login_required
@superuser_required
@require_POST
def rehearsal_type_override(request, pk):
    plan = _plan(request, pk)
    try:
        if _busy(request, plan):
            return redirect('imports:rehearsal_detail', pk=pk)
        planner.set_type_override(plan, request.POST.get('group', ''), request.POST.get('name', ''),
                                  request.POST.get('kind', ''))
        _audit(request, 'update', plan, 'Mapping changed', extra={
            'group': request.POST.get('group', '')[:64], 'value': request.POST.get('name', '')[:255],
            'target': request.POST.get('kind', '')[:64]})
    except PlanError as exc:
        messages.error(request, str(exc))
        if request.POST.get('next') == 'mapping':
            return redirect('imports:rehearsal_mapping', pk=pk)
        return redirect('imports:rehearsal_detail', pk=pk)
    response = _enqueue(request, plan, 'build', 'Type mapping changed; rebuilding the plan')
    if request.POST.get('next') == 'mapping':
        return redirect('imports:rehearsal_mapping', pk=pk)
    return response


@login_required
@superuser_required
def rehearsal_items(request, pk):
    plan = _plan(request, pk)
    kind = request.GET.get('kind') or ''
    category = request.GET.get('category') or ''
    show_all = request.GET.get('all') == '1'
    if show_all:
        qs = plan.items.all()
        if kind:
            qs = qs.filter(target_kind=kind)
        if category:
            qs = qs.filter(category=category)
        page = Paginator(qs, 100).get_page(request.GET.get('page'))
        items = list(page.object_list)
    else:
        page = None
        items = planner.samples(plan, kind=kind or None, category=category or None)
    return render(request, 'imports/rehearsal_items.html', {
        'plan': plan, 'items': items, 'page': page, 'kind': kind, 'category': category,
        'show_all': show_all, 'kinds': list(SPECS), 'categories': planner.CATEGORIES,
    })


@login_required
@superuser_required
def rehearsal_item(request, pk, item_id):
    plan = _plan(request, pk)
    item = get_object_or_404(PlanItem, plan=plan, pk=item_id)
    spec = SPECS[item.target_kind]
    if request.method == 'POST' and _busy(request, plan):
        return redirect('imports:rehearsal_item', pk=pk, item_id=item.pk)
    if request.method == 'POST':
        overrides = {name: request.POST.get(f'field_{name}') for name in spec.editable
                     if request.POST.get(f'field_{name}') not in (None, '')
                     and request.POST.get(f'field_{name}') != str(item.proposed.get(name, ''))}
        target_id = request.POST.get('target_id') or None
        try:
            planner.apply_correction(item, request.POST.get('action', ''),
                                     int(target_id) if target_id else None, overrides,
                                     request.POST.get('note', ''), request.user)
            messages.success(request, 'Correction saved on the plan. Review again before applying.')
        except (PlanError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect('imports:rehearsal_item', pk=pk, item_id=item.pk)
    target = spec.get(plan.organization, item.target_id) if item.target_id else None
    target_values = {}
    if target is not None:
        for name in spec.fields:
            if name in ('password',):
                continue
            target_values[name] = current(target, name)
    rows = []
    hidden = {'notes'} if item.target_kind == 'password' else set()
    for name in sorted(set(item.proposed) | set(target_values)):
        if name in hidden:
            rows.append({'name': name, 'proposed': '[hidden]' if item.proposed.get(name) else '',
                         'current': '[hidden]' if target_values.get(name) else '', 'override': '',
                         'editable': False, 'changed': name in (item.changed_fields or [])})
            continue
        rows.append({'name': name, 'proposed': item.proposed.get(name, ''),
                     'current': target_values.get(name, ''),
                     'override': (item.field_overrides or {}).get(name, ''),
                     'editable': name in spec.editable,
                     'changed': name in (item.changed_fields or [])})
    return render(request, 'imports/rehearsal_item.html', {
        'plan': plan, 'item': item, 'spec': spec, 'rows': rows,
        'source_json': json.dumps(planner.source_view(item), indent=2, sort_keys=True, default=str),
        'target': target, 'actions': PlanItem.ACTION_CHOICES,
        'can_edit': plan.status in plan.EDITABLE_STATUSES,
    })


@login_required
@superuser_required
@require_POST
def rehearsal_freeze(request, pk):
    plan = _plan(request, pk)
    if _busy(request, plan):
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        planner.freeze(plan, request.user)
        plan.import_job.add_log(f'Plan reviewed and frozen by {request.user.username} '
                                f'(plan {plan.reviewed_plan_hash[:12]}, staging {plan.reviewed_staging_hash[:12]})')
        messages.success(request, 'Plan frozen. Apply writes exactly this plan.')
    except PlanError as exc:
        messages.error(request, str(exc))
    return redirect('imports:rehearsal_detail', pk=pk)


def _check_apply_permissions(request, plan):
    from accounts.permission_utils import user_has_org_perm
    org = plan.organization
    needs = {'password': 'vault_create', 'document': 'docs_create', 'attachment': 'files_upload'}
    for kind, perm in needs.items():
        if plan.items.filter(target_kind=kind).exclude(action='skip').exists() and not (
                request.user.is_superuser or user_has_org_perm(request.user, org, perm)):
            raise PermissionDenied(f'You need the "{perm}" permission in {org.name} to apply this plan.')


def _confirm_page(request, plan, action, error=''):
    from .migration import safety
    summary = planner.summary(plan) if plan.planned_at else None
    kept_preview = []
    if action == 'rollback':
        kept_preview = _rollback_preview(plan)
    return render(request, 'imports/rehearsal_confirm.html', {
        'plan': plan, 'job': plan.import_job, 'action': action, 'summary': summary,
        'word': safety.CONFIRM_WORDS[action], 'backup': safety.recent_verified_backup(), 'error': error,
        'kept_preview': kept_preview,
    }, status=400 if error else 200)


def _rollback_preview(plan, limit=50):
    """Records the rollback would keep because they were edited after the
    import (read-only preview; the rollback itself re-checks everything)."""
    from .migration.targets import current
    from .models import resolve_target_model
    out = []
    for c in plan.changes.filter(rolled_back=False, op='create').select_related('item').order_by('-id'):
        Model = resolve_target_model(c.target_model)
        obj = Model._base_manager.filter(pk=c.target_id).first() if Model else None
        if obj is None:
            continue
        try:
            edited = [n for n, v in (c.after or {}).items() if current(obj, n) != v]
        except Exception:  # noqa: BLE001
            edited = []
        if edited:
            out.append(f'{c.target_model} #{c.target_id}: edited after the import ({", ".join(edited)})')
            if len(out) >= limit:
                break
    return out


@login_required
@superuser_required
def rehearsal_apply(request, pk):
    plan = _plan(request, pk)
    _check_apply_permissions(request, plan)
    from .migration import safety
    from .migration.applier import APPLY_STATUSES, verify_frozen
    if plan.status not in APPLY_STATUSES:
        messages.error(request, f'A plan in status "{plan.get_status_display()}" cannot be applied.')
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        verify_frozen(plan)  # refuse early; the worker checks again before writing
    except PlanChanged as exc:
        _audit(request, 'import', plan, f'Apply refused: {exc}', success=False)
        messages.error(request, f'Apply refused: {exc}')
        return redirect('imports:rehearsal_detail', pk=pk)
    except PlanError as exc:
        messages.error(request, str(exc))
        return redirect('imports:rehearsal_detail', pk=pk)
    if request.method != 'POST':
        return _confirm_page(request, plan, 'apply')
    ok, error, backup = safety.check('apply', request.POST)
    if not ok:
        _audit(request, 'import', plan, f'Apply refused: {error}', success=False)
        return _confirm_page(request, plan, 'apply', error)
    _audit(request, 'import', plan, 'Apply confirmed', extra={'backup': backup['detail']})
    return _enqueue(request, plan, 'apply', 'Applying the reviewed plan')


@login_required
@superuser_required
def rehearsal_rollback(request, pk):
    plan = _plan(request, pk)
    from .migration import safety
    if not plan.import_job.can_rollback():
        messages.error(request, 'This rehearsal cannot be rolled back.')
        return redirect('imports:rehearsal_detail', pk=pk)
    if request.method != 'POST':
        return _confirm_page(request, plan, 'rollback')
    ok, error, backup = safety.check('rollback', request.POST)
    if not ok:
        _audit(request, 'delete', plan, f'Rollback refused: {error}', success=False)
        return _confirm_page(request, plan, 'rollback', error)
    _audit(request, 'delete', plan, 'Rollback confirmed', extra={'backup': backup['detail']})
    return _enqueue(request, plan, 'rollback', 'Rolling back the rehearsal')


@login_required
@superuser_required
@audited_export('import_report_export', object_type='imports.report')
def rehearsal_report(request, pk):
    plan = _plan(request, pk)
    from .migration.report import build_report, records_csv, summary_csv
    fmt = request.GET.get('format', 'json')
    report = build_report(plan)
    _audit(request, 'export', plan, f'Downloaded reconciliation report ({fmt})')
    name = f'rehearsal-{plan.pk}-reconciliation'
    if fmt == 'csv':
        resp = HttpResponse(records_csv(report), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="{name}.csv"'
    elif fmt == 'summary.csv':
        resp = HttpResponse(summary_csv(report), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="{name}-summary.csv"'
    elif fmt == 'errors.csv':
        from .migration.report import errors_csv
        resp = HttpResponse(errors_csv(report), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="{name}-errors.csv"'
    elif fmt == 'totals.csv':
        from .migration.report import totals_csv
        resp = HttpResponse(totals_csv(report), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="{name}-totals.csv"'
    else:
        resp = HttpResponse(json.dumps(report, indent=2, default=str), content_type='application/json')
        resp['Content-Disposition'] = f'attachment; filename="{name}.json"'
    resp['Cache-Control'] = 'no-store'
    return resp


@login_required
@staff_required
@audited_export('import_inventory_export', object_type='imports.inventory')
def inventory_export(request, org_id):
    """Per-customer inventory (metadata only), sections gated by permission."""
    from .migration.inventory import export_inventory, inventory_csv
    allowed = accessible_org_ids(request)
    if allowed is not None and org_id not in allowed:
        raise Http404
    org = get_object_or_404(Organization, pk=org_id)
    export = export_inventory(request.user, org)
    if not export['sections']:
        _audit(request, 'export', org, 'Inventory export refused: no view permission', success=False)
        raise PermissionDenied('You have no view permission for this customer.')
    fmt = request.GET.get('format', 'csv')
    _audit(request, 'export', org, f'Exported customer inventory ({fmt}): ' + ', '.join(export['sections']),
           extra={'counts': export['counts'], 'omitted': export['omitted_sections']})
    if fmt == 'json':
        resp = HttpResponse(json.dumps(export, indent=2, default=str), content_type='application/json')
        resp['Content-Disposition'] = f'attachment; filename="inventory-{org.pk}.json"'
    else:
        resp = HttpResponse(inventory_csv(export), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="inventory-{org.pk}.csv"'
    resp['Cache-Control'] = 'no-store'
    return resp


# ---------------------------------------------------------------------------
# PSA migration from an export bundle (Phase 95)
# ---------------------------------------------------------------------------

class PSAMigrationForm(forms.Form):
    bundle = forms.FileField(
        label='Export bundle (.zip)', widget=forms.ClearableFileInput(attrs={'class': 'form-control',
                                                                           'accept': '.zip'}),
        help_text='The tables and uploads exported from ITFlow (see the migration guide for how to make it).')
    source_account = forms.CharField(
        max_length=255, widget=forms.TextInput(attrs={'class': 'form-control',
                                                      'placeholder': 'itflow.example.com'}),
        help_text='Names the source installation. Re-imports from the same installation must use the same '
                  'name: it is how records imported earlier are recognised.')


def _store_bundle(plan, upload):
    import hashlib
    from django.core.files.base import File
    from .migration.psa_bundle import Bundle, BundleError, max_bundle_bytes
    if upload.size > max_bundle_bytes():
        raise BundleError('the bundle is larger than the import limit')
    sha = hashlib.sha256()
    for chunk in upload.chunks():
        sha.update(chunk)
    upload.seek(0)
    with Bundle(upload) as bundle:
        clients = bundle.clients()
        if not clients:
            raise BundleError('the bundle has no clients table, or it is empty')
        counts = bundle.counts()
    upload.seek(0)
    if plan.source_bundle:
        plan.source_bundle.delete(save=False)
    plan.source_bundle.save('bundle.zip', File(upload), save=False)
    plan.source_bundle_name = str(upload.name)[:255]
    plan.source_bundle_sha256 = sha.hexdigest()
    plan.save(update_fields=['source_bundle', 'source_bundle_name', 'source_bundle_sha256'])
    return clients, counts


@login_required
@superuser_required
def psa_create(request):
    from .migration.psa_bundle import BundleError
    form = PSAMigrationForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        account = d['source_account'].strip().lower()
        job = ImportJob.objects.create(source_type='itflow', started_by=request.user, dry_run=True,
                                       use_fuzzy_matching=False, skip_duplicates=True,
                                       import_contacts=True, import_locations=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account=account, source_organization_id='')
        try:
            clients, counts = _store_bundle(plan, d['bundle'])
        except BundleError as exc:
            plan.delete()
            job.delete()
            form.add_error('bundle', str(exc))
        else:
            job.add_log(f'PSA export bundle uploaded ({plan.source_bundle_name}, sha256 '
                        f'{plan.source_bundle_sha256[:12]}): {len(clients)} client(s); tables: '
                        + ', '.join(f'{t} {n}' for t, n in counts.items()))
            _audit(request, 'import', plan, 'PSA export bundle uploaded',
                   extra={'sha256': plan.source_bundle_sha256, 'clients': len(clients), 'tables': counts})
            return redirect('imports:psa_choose_client', pk=plan.pk)
    return render(request, 'imports/psa_form.html', {'form': form})


@login_required
@superuser_required
def psa_choose_client(request, pk):
    from .migration.psa_bundle import BundleError, open_bundle
    plan = _plan(request, pk)
    if plan.source_system != 'itflow' or plan.staged_at or plan.status not in plan.EDITABLE_STATUSES:
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        with open_bundle(plan.source_bundle) as bundle:
            clients = bundle.clients()
            counts = bundle.counts()
            manifest = bundle.manifest
    except BundleError as exc:
        messages.error(request, str(exc))
        return redirect('imports:rehearsal_detail', pk=pk)
    orgs = _orgs(request)
    error = ''
    if request.method == 'POST':
        cid = request.POST.get('source_client', '')
        match = next((c for c in clients if c[0] == cid), None)
        org = orgs.filter(pk=request.POST.get('target_organization') or 0).first()
        if match is None or org is None:
            error = 'Choose the source client and the Clientst0r customer it goes to.'
        else:
            plan.source_organization_id = match[0]
            plan.source_organization_name = match[1][:255]
            plan.save(update_fields=['source_organization_id', 'source_organization_name'])
            job = plan.import_job
            job.target_organization = org
            job.save(update_fields=['target_organization'])
            job.add_log(f'Source client {match[0]} ({match[1]}) -> customer {org.name}')
            return _enqueue(request, plan, 'stage', 'Reading the export and building the plan')
    return render(request, 'imports/psa_client.html', {
        'plan': plan, 'clients': clients, 'counts': counts, 'orgs': orgs, 'error': error,
        'credentials_plaintext': str((manifest or {}).get('credentials', '')).lower() == 'plaintext',
    }, status=400 if error else 200)


@login_required
@superuser_required
@require_POST
def psa_upload_again(request, pk):
    from .migration.psa_bundle import BundleError
    plan = _plan(request, pk)
    if plan.source_system != 'itflow' or plan.status not in plan.EDITABLE_STATUSES or _busy(request, plan):
        return redirect('imports:rehearsal_detail', pk=pk)
    upload = request.FILES.get('bundle')
    if upload is None:
        messages.error(request, 'Choose the export bundle to upload.')
        return redirect('imports:rehearsal_detail', pk=pk)
    try:
        clients, _counts = _store_bundle(plan, upload)
    except BundleError as exc:
        messages.error(request, str(exc))
        return redirect('imports:rehearsal_detail', pk=pk)
    if plan.source_organization_id not in {c[0] for c in clients}:
        plan.delete_bundle()
        messages.error(request, f'Client {plan.source_organization_id} is not in this bundle.')
        return redirect('imports:rehearsal_detail', pk=pk)
    _audit(request, 'import', plan, 'PSA export bundle uploaded again', extra={'sha256': plan.source_bundle_sha256})
    return _enqueue(request, plan, 'stage', 'Reading the export again and rebuilding the plan')


@login_required
@superuser_required
def rehearsal_mapping(request, pk):
    from .migration.mapping import mapping_rows
    plan = _plan(request, pk)
    rows = mapping_rows(plan)
    groups = []
    for row in rows:
        if not groups or groups[-1]['group'] != row['group']:
            groups.append({'group': row['group'], 'label': row['group_label'], 'rows': []})
        groups[-1]['rows'].append(row)
    field_map = FIELD_MAP if plan.source_system == 'itflow' else []
    return render(request, 'imports/rehearsal_mapping.html', {
        'plan': plan, 'job': plan.import_job, 'groups': groups, 'field_map': field_map,
        'can_edit': plan.status in plan.EDITABLE_STATUSES and plan.task_state not in ('queued', 'running'),
        'task_active': plan.task_state in ('queued', 'running'),
    })


# Source field -> Clientst0r field, shown on the mapping page.
FIELD_MAP = [
    ('Clients', [('client_name', 'the customer you choose (not changed)')]),
    ('Locations', [('location_name, address, city, state, zip, country, phone', 'Location'),
                   ('location_primary', 'primary location (only if the customer has none)')]),
    ('Contacts', [('contact_name', 'first and last name'), ('contact_email, contact_phone (or mobile), '
                                                            'contact_title, contact_notes', 'Contact'),
                  ('contact_location_id', 'contact location')]),
    ('Assets', [('asset_name, asset_type, asset_make, asset_model, asset_serial, asset_os, notes', 'Asset'),
                ('asset_contact_id / asset_location_id', 'primary contact / location relationship'),
                ('asset_status, purchase and warranty dates', 'asset custom fields')]),
    ('Credentials', [('credential_name, username, uri, note', 'Vault entry'),
                     ('credential_password, credential_otp_secret', 'encrypted vault secret (plain-text '
                                                                    'export only)'),
                     ('credential_asset_id / credential_contact_id', 'vault entry links')]),
    ('Documents', [('document_name, document_content', 'Document (HTML)')]),
    ('Contracts', [('contract_name, type, dates, rates, monthly hours, net terms, notice days', 'Agreement '
                    '(draft, expired or cancelled; never active)'),
                   ('contract_status, details, notes', 'agreement notes')]),
    ('Tickets', [('ticket_prefix + ticket_number', 'kept as the source reference; a new ticket number is '
                  'assigned'),
                 ('ticket_subject, ticket_details', 'subject, description (HTML converted to text)'),
                 ('ticket_status, ticket_priority, ticket_category', 'status, priority, type (mapped below)'),
                 ('ticket_contact_id, ticket_asset_id, ticket_location_id', 'contact, asset, site'),
                 ('created, resolved, closed, first response times', 'kept')]),
    ('Ticket replies', [('ticket_reply, ticket_reply_type', 'comment; Internal replies stay internal'),
                        ('ticket_reply_time_worked, work start / end', 'time entry, excluded from billing '
                         '(it was billed in the source)')]),
    ('Ticket attachments', [('ticket_attachments / files with a ticket + the uploads folder',
                             'ticket attachment (same checks as an upload)')]),
    ('Invoices and payments', [('invoices, payments', 'not imported; amounts reconciled in the totals')]),
]


@login_required
@superuser_required
@audited_export('import_report_export', object_type='imports.plan')
def rehearsal_verify(request, pk):
    from .migration.verification import verify
    plan = _plan(request, pk)
    data = verify(plan)
    if request.GET.get('format') == 'csv':
        from core import csv_safe
        import io
        buf = io.StringIO()
        cols = ['source_type', 'source_id', 'name', 'kind', 'category', 'outcome', 'reason']
        writer = csv_safe.DictWriter(buf, fieldnames=cols)
        writer.writeheader()
        for row in data['not_imported']:
            writer.writerow({k: row[k] for k in cols})
        _audit(request, 'export', plan, 'Downloaded the not-imported list')
        resp = HttpResponse(buf.getvalue(), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="migration-{plan.pk}-not-imported.csv"'
        resp['Cache-Control'] = 'no-store'
        return resp
    page = Paginator(data['not_imported'], 100).get_page(request.GET.get('page'))
    _audit(request, 'read', plan, 'Viewed the migration verification report')
    return render(request, 'imports/rehearsal_verify.html', {
        'plan': plan, 'job': plan.import_job, 'data': data, 'page': page,
    })
