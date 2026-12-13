"""Audit log → Integrity (roadmap 151.8, WP-11).

Shows the tamper-evident chain's state: which key seals new entries (the
vault root key file's audit key, or the install key derived from
APP_MASTER_KEY), the last verification (when, result, the first broken
sequence number, per-key counts), entries still waiting to be sealed, the
external copies, and the retention policies.

Access: viewing needs `vault_security_view` (or `vault_security_admin`)
install-wide — superusers, or MSP staff holding it for every customer; the
chain covers every customer, so a per-customer grant is not enough. Running
a verification and changing retention need `vault_security_admin`
install-wide. Shortening a retention period weakens the evidence: it needs a
fresh identity confirmation, is written durably to the audit log (refused
when that fails) and is announced to the other administrators. No key
material is ever shown.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from . import chain, retention
from .models import AuditChainState, AuditLog, AuditRetentionPolicy, AuditShipTarget


def _can_view(user):
    from vault.policy_state import can_view_vault_security
    return bool(user.is_active and can_view_vault_security(user, None))


def _can_admin(user):
    from vault.policy_state import can_admin_vault_security
    return bool(user.is_active and can_admin_vault_security(user, None))


def _key_status():
    """(label of the key new entries are sealed with, problem or '')."""
    try:
        kid, _key = chain.current_key()
    except chain.AuditKeyUnavailable as e:
        return '', str(e)
    return chain.key_source(kid), ''


@login_required
@require_http_methods(['GET', 'POST'])
@ratelimit(key='user', rate='20/h', method='POST', block=False)
def integrity(request):
    if not _can_view(request.user):
        return HttpResponseForbidden('You need the Vault security permission for every customer to see the '
                                     'audit log integrity.')
    if request.method == 'POST':
        if not _can_admin(request.user):
            return HttpResponseForbidden('Only vault security administrators can do this.')
        if getattr(request, 'limited', False):
            messages.error(request, 'Too many requests. Try again later.')
            return redirect('audit:integrity')
        action = request.POST.get('action', '')
        if action == 'verify':
            return _verify_now(request)
        if action == 'retention':
            return _save_retention(request)
        messages.error(request, 'Unknown action.')
        return redirect('audit:integrity')

    state = AuditChainState.get()
    key_label, key_problem = _key_status()
    summary = state.verify_summary or {}
    kids = [{'label': chain.key_source(k), 'kid': k, 'count': n}
            for k, n in sorted((summary.get('kids') or {}).items())]
    problems = [p for p in (state.verify_detail or '').split('\n') if p]
    unsealed = AuditLog.objects.filter(chain_seq__isnull=True).count()
    targets = list(AuditShipTarget.objects.filter(enabled=True).values('name', 'shipped_through_seq'))
    return render(request, 'audit/integrity.html', {
        'state': state, 'key_label': key_label, 'key_problem': key_problem, 'kids': kids,
        'problems': problems, 'unsealed': unsealed, 'targets': targets,
        'retention_rows': retention.rows(), 'min_days': retention.MIN_DAYS, 'max_days': retention.MAX_DAYS,
        'can_admin': _can_admin(request.user), 'root_in_use': state.root_key_required,
    })


def _verify_now(request):
    try:
        sealed = chain.seal()
    except chain.AuditKeyUnavailable as e:
        sealed = 0
        messages.warning(request, f'New entries could not be sealed: {e}')
    ok, problems = chain.verify()
    from .guard import audit_or_report
    audit_or_report('audit_chain_verify', request=request, user=request.user, action='read',
                    object_type='audit_log', description='Verified the audit log chain on the Integrity page',
                    extra_data={'event': 'audit_chain_verify', 'ok': ok, 'sealed': sealed,
                                'first_broken_seq': AuditChainState.get().first_broken_seq},
                    success=ok)
    if ok:
        messages.success(request, 'The audit log verifies: every sealed entry matches its seal.')
    else:
        messages.error(request, 'The audit log does not verify: ' + problems[0])
    return redirect('audit:integrity')


def _parse_days(value):
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return days if retention.MIN_DAYS <= days <= retention.MAX_DAYS else None


def _save_retention(request):
    current = retention.keep_days()
    wanted = {}
    for key, (label, _default, _d) in retention.CLASSES.items():
        days = _parse_days(request.POST.get(f'days_{key}', current[key]))
        if days is None:
            messages.error(request, f'{label}: enter a number of days from {retention.MIN_DAYS} to '
                                    f'{retention.MAX_DAYS}.')
            return redirect('audit:integrity')
        wanted[key] = days
    changes = {k: (current[k], v) for k, v in wanted.items() if v != current[k]}
    if not changes:
        messages.info(request, 'Nothing changed.')
        return redirect('audit:integrity')
    shortened = {k: c for k, c in changes.items() if c[1] < c[0]}
    if shortened:
        from tech_access.protected import PASSKEY_REQUIRED, has_fresh_auth, reauthenticate
        if not has_fresh_auth(request):
            err = reauthenticate(request, request.POST.get('password', ''), request.POST.get('otp', ''))
            if err:
                if err == PASSKEY_REQUIRED:
                    err = 'Confirm with your passkey first, then save again.'
                messages.error(request, 'Shortening a retention period needs you to confirm your identity: ' + err)
                return redirect('audit:integrity')
    from .guard import AuditUnavailable, require_audit
    text = '; '.join(f'{retention.CLASSES[k][0]}: {a} → {b} days' for k, (a, b) in changes.items())
    try:
        with transaction.atomic():
            for key, (_old, new) in changes.items():
                AuditRetentionPolicy.objects.update_or_create(
                    action_class=key, defaults={'keep_days': new, 'updated_by': request.user})
            require_audit('audit_retention_change', request=request, user=request.user, action='update',
                          object_type='audit_retention_policy',
                          description=f'Changed audit retention ({text})',
                          extra_data={'event': 'audit_retention_change', 'event_class': 'vault',
                                      'changes': {k: {'from': a, 'to': b} for k, (a, b) in changes.items()},
                                      'shortened': sorted(shortened)})
    except AuditUnavailable:
        messages.error(request, 'The change could not be recorded in the audit log, so nothing was changed.')
        return redirect('audit:integrity')
    if shortened:
        from .external_copy_views import _announce
        _announce(request, 'Audit retention shortened',
                  f'{request.user.get_username()} shortened how long audit log entries are kept ({text}). '
                  'Entries older than the new period can now be removed by a retention clean-up.')
    messages.success(request, f'Retention saved ({text}).')
    return redirect(reverse('audit:integrity') + '#retention')
