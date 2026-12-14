"""Vault -> Key rotation (roadmap 151.10, WP-05b).

Shows the key store state (key ids and statuses only, never key material),
every rotation job with its progress, rate, failures and longest write lock,
and lets an install-wide ``vault_security_admin`` with a confirmed identity
(step-up) create, start, pause and resume jobs. Starting a job here does not
run it inside the web request: the scheduler task ``vault_rotation_tick``
advances started jobs every minute. Root keys themselves are added only from
the server console (``manage.py vault_keys rotate-root``).
"""
from __future__ import annotations

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters

from audit.guard import audited_change
from core.models import Organization

from .crypto import jobs
from .models_envelope import VaultCustomerKey
from .models_keystore import VaultRootKeyRef
from .models_rotation import ACTIVE_STATUSES, VaultKeyRotationJob
from .policy_state import can_admin_vault_security, can_view_vault_security

JOB_LIMIT = 50


def _fresh_auth(request) -> str:
    """'' when the user confirmed their identity recently (or with this POST)."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    password = request.POST.get('confirm_password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('confirm_otp', ''))
        if err:
            return err
    if not has_fresh_auth(request):
        return 'Confirm your password (and authenticator code) to change key rotation jobs.'
    return ''


def _scheduler_task_state():
    try:
        from core.models import ScheduledTask
        task = ScheduledTask.objects.filter(task_type='vault_rotation_tick').first()
    except Exception:
        return 'unknown'
    if task is None:
        return 'missing'
    return 'enabled' if task.enabled else 'disabled'


def _job_rows():
    rows = []
    for job in (VaultKeyRotationJob.objects.select_related('organization', 'owner_user')
                .order_by('-pk')[:JOB_LIMIT]):
        rows.append({'job': job, 'progress': jobs.progress(job), 'errors': (job.error_summary or [])[:20],
                     'more_errors': max(0, len(job.error_summary or []) - 20)})
    return rows


def _handle_post(request):
    action = request.POST.get('action', '')
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return
    user = request.user
    try:
        if action in ('start', 'resume', 'pause'):
            try:
                job = VaultKeyRotationJob.objects.get(pk=int(request.POST.get('job', '')))
            except (ValueError, VaultKeyRotationJob.DoesNotExist):
                messages.error(request, 'That job does not exist.')
                return
            if action == 'pause':
                jobs.pause_job(job, user=user, request=request)
                messages.success(request, f'Job #{job.pk} paused at its next batch boundary.')
            else:
                jobs.start_job(job, user=user, request=request)
                messages.success(request, f'Job #{job.pk} started; the scheduler advances it every minute.')
            return
        if action == 'create_root':
            job = jobs.create_job('root_rewrap', user=user, request=request)
        elif action == 'create_customer':
            try:
                org = Organization.objects.get(pk=int(request.POST.get('org', '')))
            except (ValueError, Organization.DoesNotExist):
                messages.error(request, 'Choose a customer.')
                return
            job = jobs.create_job('customer_kek', organization=org, user=user, request=request)
        elif action == 'create_credential':
            try:
                rid = uuid.UUID(request.POST.get('record_uuid', '').strip())
            except ValueError:
                messages.error(request, 'Enter the entry\'s record id (a UUID).')
                return
            job = jobs.create_job('credential_dek', record_uuid=rid, user=user, request=request)
        else:
            messages.error(request, 'Unknown action.')
            return
        if request.POST.get('start_now') == 'on':
            try:
                jobs.start_job(job, user=user, request=request)
            except jobs.RotationError as e:
                messages.warning(request, f'Job #{job.pk} was created but not started: {e}')
                return
            messages.success(request, f'Job #{job.pk} created and started; the scheduler advances it every minute.')
        else:
            messages.success(request, f'Job #{job.pk} created. It runs once you start it.')
    except jobs.RotationError as e:
        messages.error(request, str(e))


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
@audited_change('vault_rotation_job_change')
def key_rotation(request):
    if not can_view_vault_security(request.user, None):
        raise PermissionDenied("You don't have permission to view vault key rotation.")
    can_admin = can_admin_vault_security(request.user, None)
    if request.method == 'POST':
        if not can_admin:
            raise PermissionDenied('Only an install-wide vault security administrator can change key rotation jobs.')
        _handle_post(request)
        return redirect(reverse('vault:key_rotation'))

    problems, st = jobs.key_store_problems()
    refs = list(VaultRootKeyRef.objects.order_by('created_at', 'kid'))
    kek_counts = dict(VaultCustomerKey.objects.values_list('status').annotate(n=Count('pk')))
    behind = (VaultCustomerKey.objects.exclude(root_kid=st['active_kid']).count() if st.get('active_kid') else 0)
    rows = _job_rows()
    customers = []
    if can_admin:
        with_keys = set(VaultCustomerKey.objects.filter(organization__isnull=False)
                        .values_list('organization_id', flat=True))
        customers = [o for o in Organization.objects.filter(pk__in=with_keys).order_by('name')]
    context = {
        'can_admin': can_admin,
        'store': st,
        'problems': problems,
        'refs': refs,
        'kek_counts': {k: kek_counts.get(k, 0) for k in ('active', 'decrypt_only', 'retired')},
        'behind': behind,
        'rows': rows,
        'any_active': any(r['job'].status in ACTIVE_STATUSES for r in rows),
        'customers': customers,
        'scheduler_state': _scheduler_task_state(),
    }
    return render(request, 'vault/security/keys.html', context)
