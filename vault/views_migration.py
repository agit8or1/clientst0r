"""Vault -> Vault Migration (roadmap 151.18 / 151.21, vault/migration_tools.py).

Shows the migration state (counts, write switches, the latest preflight, dry run,
migration, verification and rollback, the migration jobs) and lets an install-wide
``vault_security_admin`` with a confirmed identity (step-up) run each step. Steps
that change how data is stored (switching writes on, starting the migration,
cancelling, rolling back, finalizing and reversing it) also need a typed
confirmation. The backup restore test runs from the console only
(``manage.py vault_migrate restore-test``): it restores a whole database copy. The request never runs
a migration batch: started jobs are advanced by the scheduler task
``vault_rotation_tick``. Counts, record ids and error classes only; no values.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters

from audit.guard import audited_change

from . import migration_tools as mt
from .crypto import jobs
from .policy_state import can_admin_vault_security, can_view_vault_security
from .views_keys import _fresh_auth, _scheduler_task_state

# action -> the word the administrator types to confirm (None: identity confirmation only)
TYPED_CONFIRMATION = {
    'preflight': None,
    'dry_run': None,
    'verify': None,
    'pause': None,
    'resume': None,
    'rollback_dry_run': None,
    'writes_on': 'ENABLE',
    'run': 'MIGRATE',
    'cancel': 'CANCEL',
    'rollback': 'ROLLBACK',
    'finalize': 'FINALIZE',
    'unfinalize': 'UNFINALIZE',
    'purge_dry_run': None,
    'purge': None,  # typed PURGE <count>, checked by migration_tools.purge_legacy_copies
}


def _scope(request):
    which = request.POST.get('scope', 'all')
    if which == 'records':
        return {'records': True, 'fields': False}
    if which == 'fields':
        return {'records': False, 'fields': True}
    return {'records': True, 'fields': True}


def _job_id(request):
    raw = request.POST.get('job', '').strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return -1


def _handle_post(request):
    action = request.POST.get('action', '')
    if action not in TYPED_CONFIRMATION:
        messages.error(request, 'Unknown action.')
        return
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return
    word = TYPED_CONFIRMATION[action]
    if word and request.POST.get('confirm_word', '').strip() != word:
        messages.error(request, f'Type {word} to confirm this step.')
        return
    user = request.user
    handler = _POST_ACTIONS.get(action)
    try:
        if handler is not None:
            handler(request, user, action)
    except (mt.MigrationRefused, jobs.RotationError) as e:
        messages.error(request, f'Refused: {e}')


# --- one handler per migration step (_handle_post dispatches; it already checked the action is known,
# the fresh identity confirmation and the typed word). mt.* refusals propagate to _handle_post.

def _post_preflight(request, user, action):
    run = mt.preflight(user=user, request=request)
    (messages.success if run.ok else messages.error)(
        request, f'Preflight #{run.pk} {"passed" if run.ok else "failed"}.')


def _post_dry_run(request, user, action):
    run = mt.start_dry_run(user=user, request=request)
    messages.success(request, f'Dry run #{run.pk} started; nothing is written. The scheduler runs it; '
                              f'reload this page to see the result.' if run.ok is None
                     else f'Dry run #{run.pk} finished.')


def _post_writes_on(request, user, action):
    mt.enable_writes(user=user, request=request, **_scope(request))
    messages.success(request, 'New writes now use the vault root key.')


def _post_run(request, user, action):
    run = mt.start_migration(user=user, request=request, **_scope(request))
    messages.success(request, f'Migration #{run.pk} started; the scheduler advances it every minute.')


def _post_job_control(request, user, action):
    job_id = _job_id(request)
    fn = {'pause': mt.pause, 'resume': mt.resume, 'cancel': mt.cancel}[action]
    done = fn(job_id=job_id, user=user, request=request)
    messages.success(request, f'{len(done)} job(s): {action} done.')


def _post_verify(request, user, action):
    run = mt.verify(user=user, request=request)
    (messages.success if run.ok else messages.error)(request, f'Verification #{run.pk}: {run.detail}')


def _post_finalize(request, user, action):
    run = mt.finalize(user=user, request=request)
    messages.success(request, f'Finalized (#{run.pk}): legacy-format values are refused from now on.')


def _post_unfinalize(request, user, action):
    run = mt.unfinalize(user=user, request=request)
    messages.success(request, f'Finalize reversed (#{run.pk}): legacy-format values are read again.')


def _post_purge_dry_run(request, user, action):
    run = mt.purge_dry_run(user=user, request=request)
    (messages.success if run.ok else messages.error)(request, f'Purge dry run #{run.pk}: {run.detail}.')


def _post_purge(request, user, action):
    run = mt.purge_legacy_copies(confirm=request.POST.get('confirm_word', ''), user=user, request=request)
    (messages.success if run.ok else messages.error)(request, f'Purge #{run.pk}: {run.detail}.')


def _post_rollback(request, user, action):
    run = mt.rollback(user=user, request=request, dry_run=action == 'rollback_dry_run', **_scope(request))
    (messages.success if run.ok else messages.warning)(request, f'Rollback #{run.pk}: {run.detail}')


_POST_ACTIONS = {
    'preflight': _post_preflight, 'dry_run': _post_dry_run, 'writes_on': _post_writes_on, 'run': _post_run,
    'pause': _post_job_control, 'resume': _post_job_control, 'cancel': _post_job_control,
    'verify': _post_verify, 'finalize': _post_finalize, 'unfinalize': _post_unfinalize,
    'purge_dry_run': _post_purge_dry_run, 'purge': _post_purge,
    'rollback': _post_rollback, 'rollback_dry_run': _post_rollback,
}


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
@audited_change('vault_migration_change')
def migration(request):
    if not can_view_vault_security(request.user, None):
        raise PermissionDenied("You don't have permission to view the vault migration.")
    can_admin = can_admin_vault_security(request.user, None)
    if request.method == 'POST':
        if not can_admin:
            raise PermissionDenied('Only an install-wide vault security administrator can run the vault migration.')
        _handle_post(request)
        return redirect(reverse('vault:migration'))
    st = mt.status()
    rows = [{'job': j, 'progress': jobs.progress(j), 'errors': (j.error_summary or [])[:20]}
            for j in st['active_jobs']]
    context = {
        'can_admin': can_admin,
        'st': st,
        'runs': st['runs'],
        'records': st['counts']['records'],
        'fields': st['counts']['fields'],
        'columns': sorted(st['counts']['columns'].items()),
        'rows': rows,
        'scheduler_state': _scheduler_task_state(),
        'legacy_copies': st['legacy_copies'],
        'purge_problems': st['purge_problems'],
        'purge_phrase': mt.purge_confirmation_phrase(st['legacy_copies']['total']),
    }
    return render(request, 'vault/security/migration.html', context)
