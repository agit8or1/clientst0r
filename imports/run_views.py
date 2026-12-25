"""Whole-MSP migration run screens (95.9): list the source's customers, map
them to Clientst0r customers, build one dry run report, review, apply and
reconcile. Superuser-only like every other migration screen; every state
change is audited and POST-only; apply and rollback need the typed
confirmation and a verified backup (the same gate as the one-customer flow)."""
from __future__ import annotations

import logging
from urllib.parse import urlparse

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .migration import run as runs
from .migration import safety
from .migration.planner import PlanError
from .migration.tasks import enqueue
from .models import MigrationRun, MigrationRunCustomer
from .rehearsal_views import RehearsalForm, _orgs, superuser_required

logger = logging.getLogger('imports')


def _audit(request, action, run, description, success=True, extra=None):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(user=request.user, action=action, organization=None, object_type='migration_run',
                 object_id=run.pk, object_repr=str(run)[:255], description=description,
                 ip_address=get_client_ip(request), user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                 path=request.path, extra_data=extra or {}, success=success)


class RunForm(RehearsalForm):
    """The source settings of RehearsalForm, without a single customer."""
    name = forms.CharField(max_length=200, widget=forms.TextInput(attrs={'class': 'form-control'}))
    create_missing_customers = forms.BooleanField(
        required=False, help_text='Allow creating a Clientst0r customer for a source customer you choose to create.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('source_organization_id', 'target_organization'):
            self.fields.pop(name)
        self.fields['source_type'].choices = [(k, v) for k, v in self.fields['source_type'].choices
                                              if k in runs.RUN_SOURCES]


def _run(pk):
    return get_object_or_404(MigrationRun, pk=pk)


@login_required
@superuser_required
def run_list(request):
    return render(request, 'imports/run_list.html', {'runs': MigrationRun.objects.all()})


@login_required
@superuser_required
def run_create(request):
    form = RunForm(request.POST or None, orgs=_orgs(request))
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        account = (d['source_account'] or urlparse(d['source_url']).hostname or '').strip().lower()
        run = MigrationRun.objects.create(
            name=d['name'], source_type=d['source_type'], source_url=d['source_url'],
            source_api_key=d['source_api_key'], source_account=account, created_by=request.user,
            create_missing_customers=d['create_missing_customers'],
            settings={k: d[k] for k in ('client_id', 'integration_code') if d[k]})
        _audit(request, 'create', run, 'Whole-MSP migration run created')
        return redirect('imports:run_detail', pk=run.pk)
    return render(request, 'imports/rehearsal_form.html', {'form': form})


@login_required
@superuser_required
def run_detail(request, pk):
    run = _run(pk)
    customers = list(run.customers.select_related('target_organization', 'suggestion', 'plan'))
    report = runs.dry_run_report(run) if any(c.plan_id and c.plan.planned_at for c in customers) else None
    return render(request, 'imports/run_detail.html', {
        'run': run, 'customers': customers, 'report': report, 'orgs': _orgs(request),
        'reconciliation': runs.reconciliation(run) if run.status in ('applying', 'applied', 'partially_applied')
        else None})


def _back(run):
    return redirect('imports:run_detail', pk=run.pk)


@login_required
@superuser_required
@require_POST
def run_discover(request, pk):
    run = _run(pk)
    try:
        runs.discover(run)
    except Exception as exc:  # noqa: BLE001 - shown to the operator, key redacted
        from .migration.redact import redact_text
        messages.error(request, redact_text(f'Could not list the source customers: {exc}', [run.source_api_key]))
        _audit(request, 'update', run, 'Customer listing failed', success=False)
        return _back(run)
    _audit(request, 'update', run, 'Source customers listed', extra={'count': run.customers.count()})
    messages.success(request, f'{run.customers.count()} source customers listed.')
    return _back(run)


@login_required
@superuser_required
@require_POST
def run_customer(request, pk, customer_id):
    """Map a source customer (existing customer or create), or select / unselect it."""
    run = _run(pk)
    rc = get_object_or_404(MigrationRunCustomer, run=run, pk=customer_id)
    action = request.POST.get('action', '')
    try:
        if action == 'map':
            org = get_object_or_404(_orgs(request), pk=request.POST.get('organization') or 0)
            runs.map_customer(rc, org=org)
        elif action == 'create':
            runs.map_customer(rc, create=True)
        elif action in ('select', 'unselect'):
            runs.select(rc, action == 'select')
        else:
            raise runs.RunError('unknown action')
    except runs.RunError as exc:
        messages.error(request, str(exc))
        return _back(run)
    _audit(request, 'update', run, f'Customer {action}: {rc.source_name}', extra={
        'source_id': rc.source_id, 'basis': rc.match_basis,
        'target': rc.target_organization_id})
    return _back(run)


@login_required
@superuser_required
@require_POST
def run_stage(request, pk):
    """Create the plans and queue each customer's fetch + plan in the background."""
    run = _run(pk)
    try:
        runs.prepare_plans(run)
    except runs.RunError as exc:
        messages.error(request, str(exc))
        return _back(run)
    queued = sum(bool(enqueue(rc.plan, 'stage', request.user)) for rc in runs._selected(run)
                 if not rc.plan.staged_at or request.POST.get('force') == '1')
    _audit(request, 'update', run, 'Dry run queued', extra={'queued': queued})
    messages.success(request, f'Dry run queued for {queued} customers; this page shows the report when it is ready.')
    return _back(run)


@login_required
@superuser_required
@require_POST
def run_freeze(request, pk):
    run = _run(pk)
    try:
        runs.freeze_all(run, request.user)
    except (runs.RunError, PlanError) as exc:
        messages.error(request, str(exc))
        return _back(run)
    _audit(request, 'update', run, 'Run reviewed (every plan frozen)')
    return _back(run)


def _confirm(request, run, action, error=''):
    return render(request, 'imports/run_confirm.html', {
        'run': run, 'action': action, 'word': safety.CONFIRM_WORDS[action],
        'backup': safety.recent_verified_backup(), 'error': error}, status=400 if error else 200)


ELIGIBLE = {'apply': ('reviewed', 'applying', 'partially_applied'),
            'rollback': ('applied', 'partially_applied', 'applying')}


def _gated(request, pk, action, verb):
    run = _run(pk)
    if request.method != 'POST':
        return _confirm(request, run, action)
    ok, error, backup = safety.check(action, request.POST)
    if not ok:
        _audit(request, 'import', run, f'{verb} refused: {error}', success=False)
        return _confirm(request, run, action, error)
    _audit(request, 'import', run, f'{verb} confirmed', extra={'backup': backup['detail']})
    eligible = ELIGIBLE[action]
    queued = sum(bool(enqueue(rc.plan, action, request.user)) for rc in runs._selected(run)
                 if rc.plan and rc.plan.status in eligible)
    messages.success(request, f'{verb} queued for {queued} customers. Run it again to resume unfinished ones.')
    return _back(run)


@login_required
@superuser_required
def run_apply(request, pk):
    return _gated(request, pk, 'apply', 'Apply')


@login_required
@superuser_required
def run_rollback(request, pk):
    return _gated(request, pk, 'rollback', 'Rollback')
