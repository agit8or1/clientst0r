"""119.20 Import builder pages: upload a CSV, XLSX, JSON or XML export from a
tool Clientst0r has no adapter for, map its columns to Clientst0r fields with
safe predefined transforms, check the dry run, then commit to the technology
inventory.

| Page | URL |
|---|---|
| Imports (sources, history) | /threat-exposure/intel/imports/ |
| New import (upload) | .../intel/imports/new/ |
| Field mapping wizard (sample, suggestions, customers, assets) | .../intel/imports/<run>/map/ |
| Dry run result / import result, errors | .../intel/imports/<run>/ |
| Error report (CSV, formula-safe, audited) | .../intel/imports/<run>/errors.csv |
| Mapping templates | .../intel/imports/templates/ |

Every page: login, module on, "Threat intelligence" and "Integration
adapters" on (404 otherwise, data kept), and "Manage integration adapters"
(`threat_manage_integrations`) at one customer or more. A technician only
maps rows to customers where they hold it, and only sees runs whose
customers are all theirs. Uploads, dry runs, commits, template and source
changes are audited; nothing calls out (a file import has no connection).
"""
from __future__ import annotations

from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from audit.guard import audited_change, audited_export

from . import access, audit
from .connectors import files as F
from .connectors import mapping as M
from .connectors import transforms as T
from .models import ConnectorDefinition, ImportRowError, ImportRun, MappingTemplate

PERM = 'threat_manage_integrations'
SWITCH = 'integration_adapters_enabled'
AUDIT_OP = 'threat_intel_import'
TRANSFORM_SLOTS = 3
RUNS_PER_PAGE = 25
STALE_STAGE_HOURS = 24

imports_perm = access.require_intel_perm(PERM, SWITCH)


def _orgs(allowed):
    from core.models import Organization
    qs = Organization.objects.order_by('name').only('pk', 'name')
    return list(qs if allowed is None else qs.filter(pk__in=allowed))


def _run_orgs(run):
    return [int(x) for x in (run.checkpoint or {}).get('org_ids', [])]


def _visible(run, request):
    """A run is visible when all its customers are the viewer's; a staged
    (not committed) dry run only to the person who uploaded it."""
    allowed = request.threat_org_ids
    orgs = _run_orgs(run)
    if run.dry_run and not (run.checkpoint or {}).get('committed_run'):
        return run.user_id == request.user.pk or request.user.is_superuser
    if not orgs:
        return run.user_id == request.user.pk or allowed is None
    return allowed is None or set(orgs) <= set(allowed)


def _run_or_404(request, pk):
    run = get_object_or_404(ImportRun.objects.select_related('connector', 'template', 'user'), pk=pk, kind='file')
    if not _visible(run, request):
        raise Http404('No such import.')
    return run


def _sources():
    return list(ConnectorDefinition.objects.filter(kind='file').select_related('owner').order_by('name'))


def _purge_stale(now):
    """Drop staged files of dry runs nobody committed within a day (the import
    retention job removes unreferenced staging files as well)."""
    cutoff = now - timedelta(hours=STALE_STAGE_HOURS)
    for run in ImportRun.objects.filter(kind='file', dry_run=True, created_at__lt=cutoff,
                                        checkpoint__has_key='stage')[:50]:
        F.discard(run.checkpoint.get('stage'))
        cp = dict(run.checkpoint)
        cp.pop('stage', None)
        cp['expired'] = True
        ImportRun.objects.filter(pk=run.pk).update(checkpoint=cp)


# --- list ---------------------------------------------------------------------------------------------

@imports_perm
def import_list(request):
    runs = [r for r in ImportRun.objects.filter(kind='file').select_related('connector', 'user')
            .order_by('-created_at', '-pk')[:500] if _visible(r, request)]
    page = Paginator(runs, RUNS_PER_PAGE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/connectors/list.html', {
        'tab': 'history', 'page': page, 'rows': page.object_list, 'sources': _sources(),
        'can_manage_sources': access.can_manage_install(request.user, PERM),
        'template_count': MappingTemplate.objects.filter(kind='file').count(),
    })


# --- upload -------------------------------------------------------------------------------------------

def _unique_key(name):
    base = (slugify(name) or 'import')[:48]
    key, n = base, 2
    while ConnectorDefinition.objects.filter(key=key).exists():
        key = f'{base}-{n}'
        n += 1
    return key


@imports_perm
@audited_change(AUDIT_OP)
def import_new(request):
    sources = [s for s in _sources() if s.enabled]
    templates = list(MappingTemplate.objects.filter(kind='file').order_by('-is_builtin', 'name'))
    ctx = {'tab': 'new', 'sources': sources, 'templates': templates, 'formats': F.FORMATS,
           'max_mb': F.MAX_BYTES // (1024 * 1024), 'max_rows': F.MAX_ROWS, 'values': request.POST}
    if request.method != 'POST':
        return render(request, 'threat_exposure/connectors/new.html', ctx)
    now = timezone.now()
    _purge_stale(now)
    upload = request.FILES.get('file')
    error = ''
    source = None
    template = None
    if upload is None:
        error = 'Choose the file to import.'
    elif upload.size > F.MAX_BYTES:
        error = f'The file is larger than {F.MAX_BYTES // (1024 * 1024)} MB. Split the export.'
    if not error:
        sid = request.POST.get('source') or ''
        new_name = ' '.join((request.POST.get('new_source') or '').split())[:160]
        if sid:
            source = next((s for s in sources if str(s.pk) == sid), None)
            if source is None:
                error = 'Choose an enabled import source.'
        elif not new_name:
            error = 'Choose the import source or name a new one (for example the tool the export comes from).'
        tid = request.POST.get('template') or ''
        if tid:
            template = next((t for t in templates if str(t.pk) == tid), None)
    options = {'records_path': (request.POST.get('records_path') or '').strip()[:200],
               'record_element': (request.POST.get('record_element') or '').strip()[:100]}
    if not error:
        data = upload.read(F.MAX_BYTES + 1)
        try:
            parsed = F.read_upload(upload.name, data, options, getattr(upload, 'content_type', ''))
        except F.FileRefused as exc:
            error = str(exc)
    if error:
        messages.error(request, error)
        return render(request, 'threat_exposure/connectors/new.html', ctx, status=400)
    if source is None:
        source = ConnectorDefinition.objects.create(
            key=_unique_key(new_name), name=new_name, kind='file', target='inventory', enabled=True,
            owner=request.user, mapping_template=template)
        audit.record(request.user, 'create', source, f'Import source {source.name} added',
                     event='threat_intel_import_source_added', request=request)
    staged = F.stage(data)
    run = ImportRun.objects.create(
        connector=source, template=template or source.mapping_template, kind='file',
        file_name=upload.name[:255], file_sha256=parsed.sha256, dry_run=True, status='pending', user=request.user,
        rows_total=len(parsed.rows),
        checkpoint={'stage': staged, 'format': parsed.format, 'options': options, 'step': 'uploaded',
                    'columns': len(parsed.headers), 'warnings': parsed.warnings})
    audit.record(request.user, 'create', run, f'Import file uploaded for {source.name}: {run.file_name}',
                 event='threat_intel_import_uploaded', request=request,
                 extra={'format': parsed.format, 'rows': len(parsed.rows), 'sha256': parsed.sha256,
                        'source': source.key})
    return redirect('threat_exposure:ti_import_map', run.pk)


# --- mapping wizard -----------------------------------------------------------------------------------

def _staged(run):
    """(parsed, None) or (None, message)."""
    cp = run.checkpoint or {}
    if not run.dry_run or cp.get('committed_run'):
        return None, 'This import is already committed.'
    data = F.load_staged(cp.get('stage'))
    if data is None:
        return None, 'The uploaded file has expired. Upload it again.'
    try:
        return F.read_upload(run.file_name, data, cp.get('options') or {}), None
    except F.FileRefused as exc:
        return None, str(exc)


def _initial_mapping(run, parsed):
    cp = run.checkpoint or {}
    for candidate in (cp.get('mapping'), run.connector.mapping if run.connector else None,
                      run.template.mapping if run.template else None):
        if candidate and candidate.get('fields'):
            fields = {t: s for t, s in candidate['fields'].items()
                      if t in M.TARGETS and s.get('source') in parsed.headers}
            if fields:
                return {'fields': fields, 'options': dict(candidate.get('options') or {})}, False
    return {'fields': {t: {'source': c, 'transforms': [{'op': 'trim'}]} for t, c in M.suggest(parsed.headers).items()},
            'options': {}}, True


def _initial_rules(run, allowed):
    cp = run.checkpoint or {}
    rules = cp.get('customer_rules') or (run.connector.customer_mapping if run.connector else None) or {}
    ok = (lambda pk: allowed is None or pk in allowed)
    if rules.get('mode') == 'fixed':
        return rules if ok(rules.get('organization_id')) else {'mode': 'fixed'}
    if rules.get('mode') == 'column':
        return {'mode': 'column', 'values': {k: v for k, v in (rules.get('values') or {}).items() if ok(v)}}
    return {'mode': 'fixed'}


def _arg_list(op, raw):
    raw = (raw or '').strip()
    if not raw:
        return []
    if op == 'replace':
        a, _sep, b = raw.partition('=>')
        return [a, b]
    return [raw]


def _mapping_from_post(post):
    fields = {}
    for target in M.TARGETS:
        source = (post.get(f'src_{target}') or '').strip()
        if not source:
            continue
        chain = []
        for n in range(TRANSFORM_SLOTS):
            op = post.get(f'op_{target}_{n}') or ''
            if op:
                args = _arg_list(op, post.get(f'arg_{target}_{n}'))
                chain.append({'op': op, 'args': args} if args else {'op': op})
        fields[target] = {'source': source, 'transforms': chain}
    return {'fields': fields, 'options': {'fresh_days': post.get('fresh_days') or 30}}


def _rules_from_post(post):
    if post.get('customer_mode') == 'column':
        values = {}
        for n in range(M.MAX_CUSTOMER_VALUES):
            key = post.get(f'custv_{n}')
            if key is None:
                break
            values[key] = post.get(f'cust_{n}') or ''
        return {'mode': 'column', 'values': values}
    return {'mode': 'fixed', 'organization_id': post.get('customer_fixed') or ''}


def _field_rows(mapping):
    out = []
    for target, (label, help_text, _a) in M.TARGETS.items():
        spec = mapping['fields'].get(target) or {}
        chain = list(spec.get('transforms') or [])
        slots = []
        for n in range(TRANSFORM_SLOTS):
            step = chain[n] if n < len(chain) else {}
            args = step.get('args') or []
            slots.append({'n': n, 'op': step.get('op', ''),
                          'arg': '=>'.join(args) if step.get('op') == 'replace' else (args[0] if args else '')})
        out.append({'key': target, 'label': label, 'help': help_text, 'source': spec.get('source', ''),
                    'slots': slots})
    return out


def _sample(parsed, mapping, n=5):
    """Rows of mapped values in `M.TARGETS` order (only mapped targets)."""
    targets = [t for t in M.TARGETS if t in mapping['fields']]
    rows = []
    for raw in parsed.rows[:n]:
        out = []
        for target in targets:
            spec = mapping['fields'][target]
            try:
                v = T.apply_chain(raw.get(spec.get('source'), ''), T.validate_chain(spec.get('transforms')))
            except ValidationError:
                v = '(invalid transform)'
            out.append(', '.join(v) if isinstance(v, list) else v)
        rows.append(out)
    return rows


@imports_perm
@audited_change(AUDIT_OP)
def import_map(request, pk):
    run = _run_or_404(request, pk)
    if run.user_id != request.user.pk:
        raise Http404('No such import.')
    parsed, problem = _staged(run)
    if problem:
        messages.error(request, problem)
        return redirect('threat_exposure:ti_import_run', run.pk)
    allowed = request.threat_org_ids
    errors = []
    if request.method == 'POST':
        mapping_in = _mapping_from_post(request.POST)
        rules_in = _rules_from_post(request.POST)
        asset_rule = request.POST.get('asset_rule') if request.POST.get('asset_rule') in dict(M.ASSET_RULES) \
            else 'none'
        if request.POST.get('action') == 'preview':
            try:
                mapping = M.validate(dict(mapping_in, options=dict((run.checkpoint or {}).get('options') or {},
                                                                   **mapping_in['options'])), parsed.headers)
                rules = M.validate_customer_rules(rules_in, allowed)
            except ValidationError as exc:
                errors = exc.messages
            else:
                return _preview(request, run, parsed, mapping, rules, asset_rule)
        suggested = False
        mapping_show = mapping_in
        rules_show = rules_in
    else:
        mapping_show, suggested = _initial_mapping(run, parsed)
        rules_show = _initial_rules(run, allowed)
        asset_rule = (run.checkpoint or {}).get('asset_rule') or \
            ((run.connector.asset_mapping or {}).get('match') if run.connector else None) or 'hostname_or_serial'
    customer_values = M.distinct_customer_values(parsed, {'fields': {
        k: dict(v, transforms=_safe_chain(v.get('transforms'))) for k, v in mapping_show['fields'].items()}})
    by_key = (rules_show.get('values') or {})
    orgs = _orgs(allowed)
    return render(request, 'threat_exposure/connectors/map.html', {
        'tab': 'new', 'run': run, 'headers': parsed.headers, 'fields': _field_rows(mapping_show),
        'suggested': suggested, 'ops': T.CHOICES, 'slots': range(TRANSFORM_SLOTS),
        'sample_raw': [[', '.join(v) if isinstance(v, list) else v for v in (r.get(h, '') for h in parsed.headers)]
                       for r in parsed.rows[:5]], 'sample_mapped': _sample(parsed, mapping_show),
        'mapped_targets': [(t, M.TARGETS[t][0]) for t in M.TARGETS if t in mapping_show['fields']],
        'orgs': orgs, 'customer_mode': rules_show.get('mode', 'fixed'),
        'customer_fixed': str(rules_show.get('organization_id') or ''),
        'customer_values': [{'n': n, 'value': v, 'org': str(by_key.get(M.customer_key(v), by_key.get(v, '')) or '')}
                            for n, v in enumerate(customer_values)],
        'asset_rules': M.ASSET_RULES, 'asset_rule': asset_rule,
        'fresh_days': (mapping_show.get('options') or {}).get('fresh_days') or 30,
        'errors': errors, 'warnings': parsed.warnings, 'rows_total': len(parsed.rows),
    }, status=400 if errors else 200)


def _safe_chain(chain):
    try:
        return T.validate_chain(chain)
    except ValidationError:
        return []


def _store_errors(run, ev):
    ImportRowError.objects.filter(run=run).delete()
    ImportRowError.objects.bulk_create([
        ImportRowError(run=run, row_number=e.row, field=e.field[:120], message=e.message[:500],
                       raw_excerpt=_redact(e.excerpt)[:500]) for e in ev.errors], batch_size=500)


def _redact(text):
    from .http import redact
    text = ' '.join(str(text or '').split())
    return redact(text) if ('=' in text or ':' in text) else text


def _preview(request, run, parsed, mapping, rules, asset_rule):
    ev = M.evaluate(parsed, mapping, rules, asset_rule, request.threat_org_ids)
    previous = ImportRun.objects.filter(kind='file', dry_run=False, connector=run.connector,
                                        file_sha256=run.file_sha256, status__in=('succeeded', 'partial')) \
        .order_by('-created_at').values_list('pk', 'created_at').first()
    cp = dict(run.checkpoint or {})
    cp.update({'mapping': mapping, 'customer_rules': rules, 'asset_rule': asset_rule, 'step': 'previewed',
               'summary': ev.summary(), 'preview': ev.preview, 'org_ids': sorted(ev.facts_by_org),
               'previous_commit': previous[0] if previous else None})
    run.checkpoint = cp
    run.rows_total, run.rows_failed, run.rows_duplicate, run.rows_skipped = (
        ev.rows_total, ev.rows_failed, ev.rows_duplicate, ev.rows_skipped)
    run.rows_created = sum(len(v) for v in ev.facts_by_org.values())
    run.rows_updated = 0
    run.status = 'succeeded' if not ev.error_count else ('partial' if ev.rows_ok else 'failed')
    run.started_at = run.started_at or timezone.now()
    run.finished_at = timezone.now()
    run.save()
    _store_errors(run, ev)
    tpl_name = ' '.join((request.POST.get('template_name') or '').split())[:160]
    if request.POST.get('save_template') and tpl_name:
        tpl = MappingTemplate.objects.create(
            key=_unique_template_key(tpl_name), name=tpl_name, kind='file', target='inventory',
            file_format=parsed.format, mapping=mapping, created_by=request.user,
            description=f'Saved from the import of {run.file_name}'[:500])
        audit.record(request.user, 'create', tpl, f'Import mapping template {tpl.name} saved',
                     event='threat_intel_import_template_saved', request=request)
    audit.record(request.user, 'update', run, f'Import dry run for {run.connector}: {ev.rows_ok} of '
                 f'{ev.rows_total} rows ready', event='threat_intel_import_dry_run', request=request,
                 extra=dict(ev.summary(), dry_run=True))
    return redirect('threat_exposure:ti_import_run', run.pk)


def _unique_template_key(name):
    base = (slugify(name) or 'template')[:50]
    key, n = base, 2
    while MappingTemplate.objects.filter(key=key).exists():
        key = f'{base}-{n}'
        n += 1
    return key


# --- result and commit --------------------------------------------------------------------------------

@imports_perm
def import_run(request, pk):
    run = _run_or_404(request, pk)
    cp = run.checkpoint or {}
    allowed = request.threat_org_ids
    names = {o.pk: o.name for o in _orgs(allowed)}
    summary = cp.get('summary') or {}
    per_org = [{'name': names.get(int(k), 'Customer'), **v} for k, v in (summary.get('per_org') or {}).items()
               if allowed is None or int(k) in allowed]
    preview = [dict(p, customer=names.get(p['organization_id'], '')) for p in (cp.get('preview') or [])]
    can_commit = (run.dry_run and run.user_id == request.user.pk and cp.get('step') == 'previewed'
                  and not cp.get('committed_run') and bool(cp.get('stage')) and run.rows_created > 0
                  and run.connector is not None and run.connector.enabled)
    errors = list(ImportRowError.objects.filter(run=run).order_by('row_number', 'pk')[:100])
    commit_run = ImportRun.objects.filter(pk=cp.get('committed_run')).only('pk', 'status').first() \
        if cp.get('committed_run') else None
    return render(request, 'threat_exposure/connectors/run.html', {
        'tab': 'history', 'run': run, 'cp': cp, 'summary': summary, 'per_org': per_org, 'preview': preview,
        'errors': errors, 'error_total': ImportRowError.objects.filter(run=run).count(),
        'can_commit': can_commit, 'commit_run': commit_run, 'previous_commit': cp.get('previous_commit'),
        'can_continue': run.dry_run and run.user_id == request.user.pk and not cp.get('committed_run')
        and bool(cp.get('stage')),
        'kinds': dict(_kind_labels()), 'writer': cp.get('writer') or {},
    })


def _kind_labels():
    from .models.inventory import OBSERVATION_KINDS
    return OBSERVATION_KINDS


@require_POST
@imports_perm
@audited_change(AUDIT_OP)
def import_commit(request, pk):
    run = _run_or_404(request, pk)
    cp = dict(run.checkpoint or {})
    if run.user_id != request.user.pk or cp.get('step') != 'previewed' or cp.get('committed_run'):
        raise Http404('No such import.')
    connector = run.connector
    if connector is None or not connector.enabled:
        messages.error(request, 'This import source is disabled; enable it before importing.')
        return redirect('threat_exposure:ti_import_run', run.pk)
    if cp.get('previous_commit') and request.POST.get('again') != '1':
        messages.error(request, 'This exact file was imported before. Confirm that you want to import it again.')
        return redirect('threat_exposure:ti_import_run', run.pk)
    parsed, problem = _staged(run)
    if problem:
        messages.error(request, problem)
        return redirect('threat_exposure:ti_import_run', run.pk)
    allowed = request.threat_org_ids
    try:
        mapping = M.validate(cp.get('mapping') or {}, parsed.headers)
        rules = M.validate_customer_rules(cp.get('customer_rules') or {}, allowed)
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        return redirect('threat_exposure:ti_import_map', run.pk)
    now = timezone.now()
    ev = M.evaluate(parsed, mapping, rules, cp.get('asset_rule') or 'none', allowed, now=now, with_catalog=False)
    if not ev.facts_by_org:
        messages.error(request, 'No row is ready to import. Fix the mapping and run the dry run again.')
        return redirect('threat_exposure:ti_import_map', run.pk)
    result = ImportRun.objects.create(
        connector=connector, template=run.template, kind='file', file_name=run.file_name,
        file_sha256=run.file_sha256, dry_run=False, status='running', started_at=now, user=request.user,
        organization_id=next(iter(ev.facts_by_org)) if len(ev.facts_by_org) == 1 else None,
        rows_total=ev.rows_total, rows_failed=ev.rows_failed, rows_duplicate=ev.rows_duplicate,
        rows_skipped=ev.rows_skipped,
        checkpoint={'preview_run': run.pk, 'org_ids': sorted(ev.facts_by_org), 'mapping': mapping,
                    'summary': ev.summary(), 'asset_rule': cp.get('asset_rule') or 'none'})
    label = f'Import: {connector.name}'[:200]
    try:
        with transaction.atomic():
            written = F.commit_inventory(connector, ev.facts_by_org, now, label=label)
    except F.InventoryUnavailable as exc:
        written, failure = None, str(exc)
    except Exception as exc:   # noqa: BLE001 - recorded on the run (redacted), nothing half-written
        written, failure = None, _redact(f'{type(exc).__name__}: {exc}')[:500]
    if written is None:
        result.status, result.error, result.finished_at = 'failed', failure, timezone.now()
        result.save()
        connector.last_run_at, connector.last_error = now, failure
        connector.save(update_fields=['last_run_at', 'last_error', 'updated_at'])
        audit.record(request.user, 'update', result, f'Import into the technology inventory failed: {failure}',
                     event='threat_intel_import_failed', request=request, extra={'preview_run': run.pk})
        messages.error(request, f'Nothing was imported: {failure}')
        return redirect('threat_exposure:ti_import_run', result.pk)
    totals = {k: sum(int(s.get(k, 0)) for s in written.values())
              for k in ('created', 'superseded', 'refreshed', 'unchanged', 'retired', 'unmatched')}
    result.rows_created = totals['created']
    result.rows_updated = totals['superseded'] + totals['refreshed']
    result.status = 'partial' if ev.error_count else 'succeeded'
    result.finished_at = timezone.now()
    result.checkpoint = dict(result.checkpoint, writer=totals)
    result.save()
    _store_errors(result, ev)
    connector.mapping = mapping
    connector.asset_mapping = {'match': cp.get('asset_rule') or 'none'}
    connector.customer_mapping = _merged_rules(connector.customer_mapping or {}, rules, allowed)
    connector.last_run_at = connector.last_success_at = now
    connector.last_error = ''
    connector.save()
    F.discard(cp.pop('stage', None))
    cp['committed_run'] = result.pk
    run.checkpoint = cp
    run.save(update_fields=['checkpoint'])
    for org_id, s in written.items():
        audit.record(request.user, 'create', result,
                     f'Technology inventory imported from {connector.name}: {s.get("created", 0)} new, '
                     f'{s.get("superseded", 0)} changed, {s.get("retired", 0)} no longer reported',
                     event='threat_intel_import_committed', request=request, organization=_org(org_id),
                     extra={'file_sha256': run.file_sha256, 'writer_key': F.writer_key(connector), **s})
    messages.success(request, f'Imported {result.rows_created} new and {result.rows_updated} updated facts.')
    return redirect('threat_exposure:ti_import_run', result.pk)


def _org(pk):
    from core.models import Organization
    return Organization.objects.filter(pk=pk).first()


def _merged_rules(stored, rules, allowed):
    """Keep the column values a scoped technician cannot see; replace theirs."""
    if rules.get('mode') != 'column' or stored.get('mode') != 'column' or allowed is None:
        return rules
    kept = {k: v for k, v in (stored.get('values') or {}).items() if v not in allowed}
    return {'mode': 'column', 'values': dict(kept, **rules['values'])}


@imports_perm
@audited_export('threat_intel_import_errors')
def import_errors_csv(request, pk):
    from core import csv_safe
    run = _run_or_404(request, pk)
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="import-{run.pk}-errors.csv"'
    w = csv_safe.writer(resp)
    w.writerow(['Row', 'Field', 'Problem', 'Value'])
    for e in ImportRowError.objects.filter(run=run).order_by('row_number', 'pk').iterator():
        w.writerow([e.row_number, e.field, e.message, e.raw_excerpt])
    return resp


# --- templates and sources ----------------------------------------------------------------------------

@imports_perm
def template_list(request):
    rows = list(MappingTemplate.objects.filter(kind='file').select_related('created_by').order_by('-is_builtin', 'name'))
    manage_all = access.can_manage_install(request.user, PERM)
    for t in rows:
        t.can_delete = not t.is_builtin and (manage_all or t.created_by_id == request.user.pk)
        t.targets = [M.TARGETS[k][0] for k in (t.mapping or {}).get('fields', {}) if k in M.TARGETS]
    return render(request, 'threat_exposure/connectors/templates.html', {'tab': 'templates', 'rows': rows})


@require_POST
@imports_perm
@audited_change(AUDIT_OP)
def template_delete(request, pk):
    tpl = get_object_or_404(MappingTemplate, pk=pk, kind='file')
    if tpl.is_builtin or not (access.can_manage_install(request.user, PERM) or tpl.created_by_id == request.user.pk):
        raise Http404('No such template.')
    audit.record(request.user, 'delete', tpl, f'Import mapping template {tpl.name} deleted',
                 event='threat_intel_import_template_deleted', request=request)
    tpl.delete()
    messages.success(request, 'Template deleted. Import sources that used it keep their own mapping.')
    return redirect('threat_exposure:ti_import_templates')


@require_POST
@imports_perm
@audited_change(AUDIT_OP)
def source_toggle(request, pk):
    if not access.can_manage_install(request.user, PERM):
        raise Http404('No such import source.')
    src = get_object_or_404(ConnectorDefinition, pk=pk, kind='file')
    enable = request.POST.get('enabled') == '1'
    if src.enabled != enable:
        src.enabled = enable
        src.save(update_fields=['enabled', 'updated_at'])
        audit.record(request.user, 'update', src, f'Import source {src.name} {"enabled" if enable else "disabled"}',
                     event='threat_intel_import_source_toggled', request=request,
                     changes={'enabled': {'from': not enable, 'to': enable}})
    messages.success(request, f'{src.name} is {"enabled" if enable else "disabled"}. '
                              f'Imported facts are kept either way and age into stale.')
    return redirect('threat_exposure:ti_imports')

