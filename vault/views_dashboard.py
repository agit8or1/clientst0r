"""Vault -> Vault Security dashboard (roadmap 151.20, WP-14).

One read-only page that summarises the state of the vault's security
controls: the 0-100 vault security score with every deduction explained
(vault.scoring; unknown checks deduct nothing and are shown as unknown),
legacy versus root-key mode and the recovery kit, the encryption format mix of
stored entries, password health (weak, expired, stale, breached, reused),
classifications, pending approvals, grants and checkouts, detection rules and
open incidents, lockdowns, hardware-key mode, multi-factor coverage, audit
chain verification and key rotation jobs.

Filters: ``customer`` (one customer in the viewer's scope; install-wide
sections are then left out) and ``classification`` (password health and the
drill-down lists). Drill-down: ``list=weak|expired|stale|compromised|reused|
legacy|host_proof`` lists the entries (title, customer, classification, dates;
never a value).

Counts, states, key id labels and timestamps only (vault.security_summary):
never a secret, ciphertext, key, fingerprint or anything derived from one.
Every change is made on the page each section links to, with that page's own
permission, confirmation, step-up and audit. The one action here,
``reuse_check`` (POST), needs ``vault_security_admin`` for every customer it
covers and runs through the server-use policy (vault.password_health).

Who: ``vault_security_view`` or ``_admin`` install-wide sees everything; MSP
staff holding it at some customers see those customers' figures only.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import password_health, scoring
from .security_summary import summary, viewer_scope


def _filters(request, scope):
    """(scope, customer, classification) after applying the GET filters. A
    customer outside the viewer's scope is ignored (never widens anything)."""
    from core.models import Organization

    from .models import Password
    customer = None
    raw = str(request.GET.get('customer') or '')
    if raw.isdigit():
        org_id = int(raw)
        if scope[0] == 'install' or org_id in scope[1]:
            customer = Organization.objects.filter(pk=org_id).first()
            if customer is not None:
                scope = ('customers', {customer.pk})
    classification = request.GET.get('classification', '')
    if classification not in {k for k, _ in Password._meta.get_field('classification').choices}:
        classification = ''
    return scope, customer, classification


def _customer_choices(base_scope):
    from core.models import Organization
    qs = Organization.objects.filter(is_active=True).order_by('name').only('pk', 'name')
    if base_scope[0] != 'install':
        qs = qs.filter(pk__in=base_scope[1])
    return list(qs[:500])


def _can_run_reuse(user, scope):
    from .policy_state import can_admin_vault_security
    if scope[0] == 'install':
        return can_admin_vault_security(user, None)
    return bool(scope[1]) and all(can_admin_vault_security(user, o) for o in scope[1])


@login_required
@never_cache
@require_GET
def security_dashboard(request):
    base_scope = viewer_scope(request.user)
    if base_scope is None:
        raise PermissionDenied("You don't have permission to view the Vault Security dashboard.")
    scope, customer, classification = _filters(request, base_scope)
    data = summary(request.user, scope)
    orgs = None if scope[0] == 'install' else scope[1]
    try:
        health = password_health.health_counts(orgs, classification)
    except Exception:  # noqa: BLE001 - shown as unknown, never as healthy
        import logging
        logging.getLogger(__name__).exception('vault security dashboard: password health failed')
        health = {'unknown': True}
    result = scoring.score(data, health)
    drill = request.GET.get('list', '')
    drill_rows, drill_total = ([], 0)
    if drill in password_health.LISTS:
        drill_rows, drill_total = password_health.list_entries(drill, orgs, classification)
    else:
        drill = ''
    from .models import Password
    return render(request, 'vault/security/dashboard.html', {
        's': data,
        'install': data['install'],
        'is_superuser': request.user.is_superuser,
        'score': result,
        'health': health,
        'customer': customer,
        'classification': classification,
        'customers': _customer_choices(base_scope),
        'classifications': Password._meta.get_field('classification').choices,
        'lists': password_health.LISTS,
        'drill': drill,
        'drill_label': password_health.LISTS.get(drill, ''),
        'drill_rows': drill_rows,
        'drill_total': drill_total,
        'drill_limit': password_health.LIST_LIMIT,
        'can_run_reuse': _can_run_reuse(request.user, scope),
        'stale_days': password_health.STALE_DAYS,
    })


@login_required
@require_POST
def reuse_check(request):
    base_scope = viewer_scope(request.user)
    if base_scope is None:
        raise PermissionDenied("You don't have permission to run a password reuse check.")
    scope = base_scope
    raw = str(request.POST.get('customer') or '')
    back = reverse('vault:security_dashboard')
    if raw.isdigit() and (base_scope[0] == 'install' or int(raw) in base_scope[1]):
        scope = ('customers', {int(raw)})
        back += f'?customer={int(raw)}'
    if not _can_run_reuse(request.user, scope):
        raise PermissionDenied('Running a reuse check needs the vault security administrator permission for every '
                               'customer it covers.')
    from .server_use import ServerUseAuditError
    try:
        check = password_health.run_reuse_check(user=request.user, scope_orgs=None if scope[0] == 'install'
                                                else scope[1], request=request)
    except ServerUseAuditError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    messages.success(request, _reuse_check_message(check))
    return redirect(back)


def _reuse_check_message(check):
    reused = sum(int(r.get('reused', 0)) for r in (check.results or {}).values())
    checked = sum(int(r.get('checked', 0)) for r in (check.results or {}).values())
    refused = sum((check.refused or {}).values())
    return (f'Reuse check done: {checked} entries compared, {reused} share a password with another '
            f'entry of the same customer'
            + (f', {refused} not read (lockdown, classification or high-security)' if refused else '')
            + (f', {check.unreadable} unreadable' if check.unreadable else '') + '.')
