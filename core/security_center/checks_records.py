"""Audit log, scheduler, approvals, reveal grants and vault incidents."""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .base import attention, critical, day, n, names, not_applicable, ok, unknown

RECENT = timedelta(days=30)
RETENTION_MIN_DAYS = 365


def scheduler():
    from core.readiness import _check_scheduler
    row = _check_scheduler()
    if row['ok']:
        return ok('Scheduled tasks are running.')
    return attention('No scheduled task has run recently.',
                     'Scans, backups, audit sealing and alerts depend on the scheduler.')


# --- audit log ---------------------------------------------------------------

def audit_chain():
    from audit.chain import AuditKeyUnavailable, current_key
    from vault.security_summary import _audit_chain
    state = _audit_chain()
    observed = f'{n(state["head_seq"], "sealed entry", "sealed entries")}; last full check {day(state["verified_at"])}.'
    if state['state'] == 'broken':
        return critical(observed, 'The last check found entries that were changed or removed outside Clientst0r.')
    try:
        current_key()
    except AuditKeyUnavailable:
        return critical(observed, 'New entries cannot be sealed because the audit key is not available.')
    if state['state'] == 'not_started':
        return unknown(observed, 'No entry has been sealed yet, so continuity cannot be judged.')
    if state['state'] != 'ok':
        return attention(observed, 'The log has not been checked for changes in the last two days.')
    return ok(observed, 'The sealed entries form an unbroken chain.')


def audit_writes():
    from audit.health import system_warnings
    rows = system_warnings()
    if not rows:
        return ok('No failed audit write in the last 24 hours.')
    build = critical if any(r['severity'] == 'critical' for r in rows) else attention
    return build('Audit entries could not be written in the last 24 hours.',
                 'What happened then may be missing from the log.', details=names(r['title'] for r in rows))


def audit_copy():
    from audit.models import AuditShipTarget
    from audit.shipping import system_warnings
    count = AuditShipTarget.objects.filter(enabled=True).count()
    if not count:
        return attention('The audit log exists on this server only.',
                         'Someone who controls the server or its database could remove it.')
    late = system_warnings()
    observed = f'{n(count, "external copy", "external copies")}, {len(late)} behind.'
    if late:
        return attention(observed, 'Recent entries exist on this server only.', details=names(r['title'] for r in late))
    return ok(observed)


def audit_retention():
    from audit.retention import rows
    policies = rows()
    observed = 'Kept at least: ' + ', '.join(f'{r["label"].lower()} {r["days"]} days' for r in policies) + '.'
    if any(r['days'] < RETENTION_MIN_DAYS for r in policies):
        return attention(observed, 'A clean-up could remove entries younger than a year. Nothing is removed on its own.')
    return ok(observed)


# --- vault -------------------------------------------------------------------

def reveal_grants():
    from vault.models_approvals import VaultAccessGrant
    from vault.security_summary import _approvals
    a = _approvals(None)
    now = timezone.now()
    observed = (f'{n(a["active_grants"], "active reveal grant")}; {n(a["active_checkouts"], "open checkout")}, '
                f'{a["overdue_checkouts"]} overdue.')
    details = names(f'{who} until {day(ends)}' for who, ends in VaultAccessGrant.objects.filter(
        revoked_at__isnull=True, starts__lte=now, ends__gt=now).order_by('ends').values_list('user__username', 'ends'))
    if a['overdue_checkouts']:
        return attention(observed, 'A credential was not checked in on time and may still be in use.',
                         scope=n(a['overdue_checkouts'], 'checkout'), details=details)
    return ok(observed, 'Grants end on their own.', details=details)


def reveal_approvals():
    from vault.approvals import PENDING_TTL
    from vault.models import VaultRevealRequest
    now = timezone.now()
    pending = VaultRevealRequest.objects.filter(status='pending')
    late = pending.filter(requested_at__lt=now - PENDING_TTL).count()
    recent = VaultRevealRequest.objects.filter(requested_at__gte=now - RECENT)
    unused = recent.filter(revealed_at__isnull=True).filter(
        Q(status='expired') | Q(status='approved', expires_at__lte=now)).count()
    emergency = recent.filter(is_break_glass=True).count()
    observed = (f'{n(pending.count(), "pending request")}, {late} past the time limit. In the last 30 days: '
                f'{unused} expired unused, {emergency} emergency self-approvals.')
    if late or emergency:
        return attention(observed, 'Emergency self-approvals need a second look, and old requests a decision.')
    return ok(observed)


def protected_changes():
    from accounts.models import AzureADLinkRequest
    from tech_access.models import ProtectedChange
    now = timezone.now()
    pending = ProtectedChange.objects.filter(status=ProtectedChange.PENDING)
    expired = pending.filter(expires_at__lte=now).count()
    waiting = pending.count() - expired
    links = AzureADLinkRequest.objects.filter(status='pending').count()
    observed = (f'{waiting} waiting for a second administrator, {expired} expired without a decision, '
                f'{n(links, "Microsoft account link")} waiting.')
    if waiting or expired or links:
        return attention(observed, 'Someone asked for wider access and nobody has decided.')
    return ok(observed)


def vault_incidents():
    from vault.models_security import (
        VaultLockdown,
        VaultSecurityIncident,
        VaultSuspension,
    )
    now = timezone.now()
    serious = VaultSecurityIncident.objects.filter(status=VaultSecurityIncident.STATUS_OPEN,
                                                   severity__in=('high', 'critical')).count()
    suspended = VaultSuspension.objects.filter(lifted_at__isnull=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)).count()
    locked = VaultLockdown.objects.filter(recovered_at__isnull=True).count()
    observed = (f'{n(serious, "open serious incident")}, {n(suspended, "suspended account")}, '
                f'{n(locked, "active lockdown")}.')
    if serious:
        return critical(observed, 'Unusual vault access was detected and nobody has acknowledged it.')
    if suspended or locked:
        return attention(observed, 'Vault access is restricted until an administrator decides.')
    return ok(observed)


def access_rules():
    from vault.models import Password, VaultAccessRule
    if not Password._base_manager.exists():
        return not_applicable('The vault is empty.')
    rules = VaultAccessRule.objects.filter(is_active=True).count()
    gated = Password._base_manager.filter(requires_reveal_approval=True).count()
    observed = f'{n(rules, "active access rule")}; {n(gated, "entry", "entries")} need approval before a reveal.'
    if rules or gated:
        return ok(observed)
    return attention(observed, 'Every reveal depends on the role permission alone.')
