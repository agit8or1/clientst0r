"""Emergency vault lockdown pages (roadmap 151.14, WP-10).

* ``lockdown_overview``  - Vault -> Emergency Lockdown: active and past
  lockdowns, the recovery instructions, the activation form and the
  recovery-code status (vault_security_view to see; the forms need
  vault_security_admin).
* ``lockdown_activate``  - POST. vault_security_admin for the scope
  (install-wide, or at every customer the scope covers), a confirmed identity
  within the last 60 seconds (password + authenticator code in the same form)
  and the typed confirmation ``LOCK <scope>``.
* ``lockdown_detail``    - one lockdown: scope, the affected-credential review
  list and the rotation tasks.
* ``lockdown_review_rebuild`` - POST, recompute the review list (idempotent).
* ``rotation_task_update`` - POST, record a rotation task's outcome.
* ``recovery_code``      - POST, generate the lockdown recovery code (install-
  wide vault_security_admin, confirmed identity, typed confirmation); the
  code is shown once in that response and never again.
* ``hostproof_lock_state`` - the lock answer of GET /vault/hp/state/ (now
  vault.views_hostproof.state, 151.16). High-security pages poll it and wipe
  their keys when told ``locked``; it reflects lockdowns and ended vault
  session stamps.

* ``lockdown_recover_ui`` - POST, lift a one-user or selected-credentials
  lockdown on the web (151.14, ARCHITECTURE §7.4): only while the install
  setting is on (off by default), only by a vault security administrator
  other than the activator (never the locked user), with a confirmed
  identity within 60 seconds, the typed ``RECOVER <id>`` and a reason.
* ``lockdown_ui_recovery_setting`` - POST, switch that setting (install-wide
  vault_security_admin, confirmed identity, typed confirmation, audited).

Every other lockdown is lifted only on the server console with the recovery
code (manage.py vault_lockdown recover). Nothing here reads or shows a secret
value.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from core.models import Organization

from . import lockdown as ld
from .models import Password
from .models_lockdown import VaultRotationTask
from .models_security import VaultLockdown, VaultLockdownTarget
from .policy_state import can_admin_vault_security, can_view_vault_security

STEP_UP_SECONDS = 60
RECOVERY_CODE_CONFIRM = 'NEW CODE'
UI_RECOVERY_ON_CONFIRM = 'ALLOW WEB RECOVERY'
UI_RECOVERY_OFF_CONFIRM = 'CONSOLE ONLY'


def _fresh_auth(request) -> str:
    """'' when the user confirmed their identity within STEP_UP_SECONDS (or with this POST)."""
    from tech_access.protected import PASSKEY_REQUIRED, fresh_auth_age, reauthenticate
    password = request.POST.get('confirm_password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('confirm_otp', ''))
        if err:
            if err == PASSKEY_REQUIRED:
                return 'Confirm with your passkey first, then submit again within a minute.'
            return err
    age = fresh_auth_age(request)
    if age is None or age > STEP_UP_SECONDS:
        return 'Confirm your password (and authenticator code) to do this.'
    return ''


def _viewable_orgs(user):
    return [o for o in Organization.objects.filter(is_active=True).order_by('name')
            if can_view_vault_security(user, o)]


def _can_see(user, lockdown) -> bool:
    if can_view_vault_security(user, None):
        return True
    if lockdown.scope == 'customer':
        return can_view_vault_security(user, lockdown.organization_id)
    if lockdown.scope == 'credentials':
        orgs = set(Password.objects.filter(
            pk__in=VaultLockdownTarget.objects.filter(lockdown=lockdown).values('password_id'))
            .values_list('organization_id', flat=True))
        return bool(orgs) and all(can_view_vault_security(user, o) for o in orgs)
    return False


def _can_admin_lockdown(user, lockdown) -> bool:
    if can_admin_vault_security(user, None):
        return True
    if lockdown.scope == 'customer':
        return can_admin_vault_security(user, lockdown.organization_id)
    return False


def _require_viewer(request):
    user = request.user
    if not (can_view_vault_security(user, None) or _viewable_orgs(user)):
        raise PermissionDenied("You don't have permission to view vault lockdowns.")


def _overview_context(request):
    user = request.user
    install_viewer = can_view_vault_security(user, None)
    lockdowns = VaultLockdown.objects.all().select_related('organization', 'target_user', 'activated_by')[:200]
    visible = [x for x in lockdowns if install_viewer or _can_see(user, x)]
    admin_orgs = [o for o in Organization.objects.filter(is_active=True).order_by('name')
                  if can_admin_vault_security(user, o)]
    install_admin = can_admin_vault_security(user, None)
    from .models_lockdown import get_recovery_code_row
    code_row = get_recovery_code_row()
    User = get_user_model()
    scopes = [(k, label) for k, label in VaultLockdown.SCOPE_CHOICES
              if install_admin or k in ('customer', 'credentials')]
    return {
        'active': [x for x in visible if x.recovered_at is None],
        'past': [x for x in visible if x.recovered_at is not None][:50],
        'install_admin': install_admin,
        'can_activate': install_admin or bool(admin_orgs),
        'admin_orgs': admin_orgs,
        'scopes': scopes,
        'users': (User.objects.filter(is_active=True).order_by('username').only('pk', 'username')
                  if install_admin else []),
        'classifications': Password._meta.get_field('classification').choices,
        'code_row': code_row,
        'code_configured': bool(code_row and code_row.code_hash),
        'any_active': ld.any_active_lockdown(),
        'prefill_credentials': request.GET.get('credentials', '')[:500],
        'step_up_seconds': STEP_UP_SECONDS,
        'recovery_code_confirm': RECOVERY_CODE_CONFIRM,
        'ui_recovery': ld.ui_recovery_enabled(),
        'ui_recovery_confirm': UI_RECOVERY_OFF_CONFIRM if ld.ui_recovery_enabled() else UI_RECOVERY_ON_CONFIRM,
    }


@login_required
@never_cache
def lockdown_overview(request):
    _require_viewer(request)
    return render(request, 'vault/security/lockdown.html', _overview_context(request))


def _parse_ids(raw):
    ids = []
    for part in str(raw or '').replace(';', ',').replace(' ', ',').split(','):
        part = part.strip()
        if part:
            if not part.isdigit():
                raise ld.LockdownError('Credential IDs are whole numbers separated by commas.')
            ids.append(int(part))
    return ids


def _spec_from_post(post):
    scope = post.get('scope', '')
    spec = ld.ScopeSpec(scope=scope)
    if scope == 'customer':
        spec.organization = Organization.objects.filter(pk=post.get('organization') or 0).first() \
            if str(post.get('organization') or '').isdigit() else None
    elif scope == 'user':
        raw = str(post.get('target_user') or '')
        spec.target_user = get_user_model().objects.filter(pk=raw).first() if raw.isdigit() else None
    elif scope == 'classification':
        spec.classification = post.get('classification', '')
    elif scope == 'credentials':
        spec.password_ids = tuple(_parse_ids(post.get('password_ids')))
    return spec


@login_required
@require_POST
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def lockdown_activate(request):
    back = reverse('vault:lockdown_overview')
    try:
        spec = _spec_from_post(request.POST)
        spec = ld._validate_spec(spec)
    except ld.LockdownError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    if not ld.can_activate(request.user, spec):
        raise PermissionDenied('Activating this lockdown needs the vault security administrator permission '
                               'for everything it covers.')
    err = _fresh_auth(request)
    if not err and request.POST.get('confirm_text', '').strip() != ld.confirmation_phrase(spec.scope):
        err = f'Type "{ld.confirmation_phrase(spec.scope)}" exactly to activate the lockdown.'
    if err:
        messages.error(request, err)
        return redirect(back)
    from audit.guard import AuditUnavailable
    try:
        lockdown = ld.activate(spec, actor=request.user, reason=request.POST.get('reason', ''),
                               request=request, via='ui')
    except ld.LockdownError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    except AuditUnavailable:
        messages.error(request, 'The lockdown could not be recorded in the audit log, so it was not activated. '
                                'Use the server console (manage.py vault_lockdown activate) if this is urgent.')
        return redirect(back)
    messages.success(request, f'Emergency lockdown {lockdown.pk} is active. It can only be recovered on the '
                              'server console with the lockdown recovery code.')
    return redirect('vault:lockdown_detail', pk=lockdown.pk)


def _assignees(lockdown, tasks):
    """Who a rotation task may go to: MSP staff and the customer's own
    members; people the tasks already name stay."""
    from psa.visibility import people_for
    return people_for([lockdown.organization_id] if lockdown.organization_id else [],
                      keep=[t.assigned_to_id for t in tasks]).only('pk', 'username')


@login_required
@never_cache
def lockdown_detail(request, pk):
    lockdown = get_object_or_404(VaultLockdown.objects.select_related('organization', 'target_user',
                                                                      'activated_by'), pk=pk)
    if not _can_see(request.user, lockdown):
        raise PermissionDenied("You don't have permission to view this lockdown.")
    tasks = list(VaultRotationTask.objects.filter(lockdown=lockdown)
                 .select_related('assigned_to', 'completed_by')[:1000])
    review = {r['password_id']: r for r in ld.review_list(lockdown, limit=1000)}
    titles = dict(Password.objects.filter(pk__in=[t.password_id for t in tasks] + list(review))
                  .values_list('pk', 'title'))
    can_admin = _can_admin_lockdown(request.user, lockdown)
    rows = [{'task': t, 'title': titles.get(t.password_id, f'#{t.password_id} (deleted)'),
             'users': review.get(t.password_id, {}).get('users', [])[:10]} for t in tasks]
    since, until = ld.review_window(lockdown)
    targets = []
    if lockdown.scope == 'credentials':
        ids = list(VaultLockdownTarget.objects.filter(lockdown=lockdown).values_list('password_id', flat=True))
        target_titles = dict(Password.objects.filter(pk__in=ids).values_list('pk', 'title'))
        targets = [(i, target_titles.get(i, f'#{i} (deleted)')) for i in ids]
    ui_refusal = ld.ui_recovery_refusal(lockdown, request.user) if lockdown.recovered_at is None else ''
    return render(request, 'vault/security/lockdown_detail.html', {
        'ui_recovery_on': ld.ui_recovery_enabled(),
        'ui_recovery_scope': lockdown.scope in ld.UI_RECOVERY_SCOPES,
        'can_recover_ui': lockdown.recovered_at is None and not ui_refusal,
        'ui_recovery_refusal': ui_refusal,
        'recover_phrase': ld.recovery_confirmation_phrase(lockdown),
        'step_up_seconds': STEP_UP_SECONDS,
        'lockdown': lockdown,
        'rows': rows,
        'targets': targets,
        'can_admin': can_admin,
        'since': since,
        'until': until,
        'status_choices': VaultRotationTask.STATUS_CHOICES,
        'assignees': _assignees(lockdown, tasks) if can_admin else [],
    })


@login_required
@require_POST
@never_cache
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def lockdown_recover_ui(request, pk):
    lockdown = get_object_or_404(VaultLockdown, pk=pk)
    back = reverse('vault:lockdown_detail', args=[lockdown.pk])
    if not _can_see(request.user, lockdown):
        raise PermissionDenied("You don't have permission to recover this lockdown.")
    refusal = ld.ui_recovery_refusal(lockdown, request.user)
    if refusal:
        # recover_in_ui audits the refusal; nothing is changed.
        try:
            ld.recover_in_ui(lockdown.pk, actor=request.user, request=request, reason=request.POST.get('reason', ''))
        except ld.LockdownError as exc:
            raise PermissionDenied(str(exc))
    err = _fresh_auth(request)
    phrase = ld.recovery_confirmation_phrase(lockdown)
    if not err and request.POST.get('confirm_text', '').strip() != phrase:
        err = f'Type "{phrase}" exactly to lift the lockdown.'
    if err:
        messages.error(request, err)
        return redirect(back)
    from audit.guard import AuditUnavailable
    try:
        ld.recover_in_ui(lockdown.pk, actor=request.user, request=request, reason=request.POST.get('reason', ''))
    except ld.LockdownError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    except AuditUnavailable:
        messages.error(request, 'The recovery could not be recorded in the audit log, so the lockdown stays active.')
        return redirect(back)
    messages.success(request, f'Lockdown {lockdown.pk} was lifted. Revoked tokens, approvals and sessions were not '
                              'restored; the affected users sign in again.')
    return redirect(back)


@login_required
@require_POST
@never_cache
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def lockdown_ui_recovery_setting(request):
    back = reverse('vault:lockdown_overview')
    if not can_admin_vault_security(request.user, None):
        raise PermissionDenied('Only an install-wide vault security administrator can change how lockdowns are '
                               'recovered.')
    from .models_security import VaultSecuritySettings
    sec = VaultSecuritySettings.get_solo()
    turn_on = not sec.ui_recovery_narrow
    phrase = UI_RECOVERY_ON_CONFIRM if turn_on else UI_RECOVERY_OFF_CONFIRM
    err = _fresh_auth(request)
    if not err and request.POST.get('confirm_text', '').strip() != phrase:
        err = f'Type "{phrase}" exactly to change the setting.'
    if err:
        messages.error(request, err)
        return redirect(back)
    from audit.guard import AuditUnavailable
    from audit.vault_fields import require_security_audit
    try:
        with transaction.atomic():
            sec.ui_recovery_narrow = turn_on
            sec.updated_by = request.user
            sec.save()
            require_security_audit(
                'vault_lockdown_ui_recovery_setting', user=request.user, request=request,
                object_type='vault_security_settings', object_id=1, object_repr='Vault security settings',
                description=('Web recovery of user and selected-credential lockdowns by a second administrator '
                             + ('allowed' if turn_on else 'switched off (console only)')),
                extra={'ui_recovery_narrow': turn_on})
    except AuditUnavailable:
        messages.error(request, 'The change could not be recorded in the audit log, so nothing was changed.')
        return redirect(back)
    messages.success(request, 'Web recovery of narrow lockdowns is now '
                              + ('allowed for a second administrator.' if turn_on else 'off: console only.'))
    return redirect(back)


@login_required
@require_POST
def lockdown_review_rebuild(request, pk):
    lockdown = get_object_or_404(VaultLockdown, pk=pk)
    if not _can_admin_lockdown(request.user, lockdown):
        raise PermissionDenied("You don't have permission to change this lockdown's review.")
    created = ld.build_rotation_tasks(lockdown)
    messages.success(request, f'Review list refreshed ({created} new rotation task(s)).')
    return redirect('vault:lockdown_detail', pk=lockdown.pk)


@login_required
@require_POST
def rotation_task_update(request, pk):
    task = get_object_or_404(VaultRotationTask.objects.select_related('lockdown'), pk=pk)
    allowed = can_admin_vault_security(request.user, None) or (
        task.organization_id is not None and can_admin_vault_security(request.user, task.organization_id))
    if not allowed:
        raise PermissionDenied("You don't have permission to update this rotation task.")
    status = request.POST.get('status', task.status)
    if status not in dict(VaultRotationTask.STATUS_CHOICES):
        messages.error(request, 'Choose a valid status.')
        return redirect('vault:lockdown_detail', pk=task.lockdown_id)
    notes = (request.POST.get('notes') or '').strip()[:4000]
    if status == VaultRotationTask.STATUS_NOT_NEEDED and len(notes) < 10:
        messages.error(request, 'Say why rotation is not needed (at least 10 characters).')
        return redirect('vault:lockdown_detail', pk=task.lockdown_id)
    assignee_raw = str(request.POST.get('assigned_to') or '')
    from audit.guard import AuditUnavailable
    from audit.vault_fields import require_security_audit
    try:
        with transaction.atomic():
            old = task.status
            task.status = status
            if notes:
                task.notes = notes
            if assignee_raw.isdigit():
                task.assigned_to = _assignees(task.lockdown, [task]).filter(pk=assignee_raw).first()
            elif assignee_raw == '':
                pass
            if status == VaultRotationTask.STATUS_OPEN:
                task.completed_by, task.completed_at = None, None
            elif old != status:
                task.completed_by, task.completed_at = request.user, timezone.now()
            task.save()
            require_security_audit(
                'vault_rotation_task_update', user=request.user, request=request,
                object_type='vault_rotation_task', object_id=task.pk, object_repr=f'rotation task {task.pk}',
                description=f'Rotation task {task.pk} (lockdown {task.lockdown_id}, password '
                            f'{task.password_id}): {old} -> {status}',
                extra={'lockdown_id': task.lockdown_id, 'password_id': task.password_id, 'from': old,
                       'to': status})
    except AuditUnavailable:
        messages.error(request, 'The change could not be recorded in the audit log, so nothing was changed.')
        return redirect('vault:lockdown_detail', pk=task.lockdown_id)
    messages.success(request, 'Rotation task updated.')
    return redirect(reverse('vault:lockdown_detail', args=[task.lockdown_id]) + f'#task-{task.pk}')


@login_required
@require_POST
@never_cache
@sensitive_post_parameters('confirm_password', 'confirm_otp', 'current_code')
def recovery_code(request):
    back = reverse('vault:lockdown_overview')
    if not can_admin_vault_security(request.user, None):
        raise PermissionDenied('Only an install-wide vault security administrator can set the recovery code.')
    err = _fresh_auth(request)
    if not err and request.POST.get('confirm_text', '').strip() != RECOVERY_CODE_CONFIRM:
        err = f'Type "{RECOVERY_CODE_CONFIRM}" exactly to generate a recovery code.'
    if err:
        messages.error(request, err)
        return redirect(back)
    from audit.guard import AuditUnavailable
    try:
        code = ld.set_recovery_code(user=request.user, via='ui', request=request,
                                    current_code=request.POST.get('current_code') or None)
    except ld.LockdownError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    except AuditUnavailable:
        messages.error(request, 'The change could not be recorded in the audit log, so no code was set.')
        return redirect(back)
    response = render(request, 'vault/security/lockdown_code.html', {'code': code})
    response['Cache-Control'] = 'no-store'
    return response


def hostproof_lock_state(request):
    """(state, reason, policy_generation) for the high-security unlock: ``locked``
    when this session's vault stamp was ended by a lockdown or its recovery, or
    when an active lockdown covers the user on the web channel without regard to
    a credential (install, user scope). Customer, credential and classification
    scopes are decided per entry by decide() when the browser fetches
    ciphertext (vault.hostproof.fetch). Fails closed: unreadable state is
    ``locked``. The endpoint is vault.views_hostproof.state (151.16)."""
    from .generation import PolicyStateUnavailable
    from .policy_state import active_lockdowns_for, policy_generation
    try:
        generation = policy_generation(request)
        if not ld.session_stamp_ok(request, request.user):
            state, reason = 'locked', 'session_ended'
        elif active_lockdowns_for(user=request.user, channel='web', request=request):
            state, reason = 'locked', 'lockdown_active'
        else:
            state, reason = 'unlocked', ''
    except PolicyStateUnavailable:
        generation, state, reason = None, 'locked', 'policy_unavailable'
    return state, reason, generation
