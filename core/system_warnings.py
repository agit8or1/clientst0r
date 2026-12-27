"""
System warnings aggregator — produces a unified, severity-ranked list of
admin-actionable issues across:
- OS package security updates (SystemPackageScan)
- Python dependency vulnerabilities (PythonPackageScan / pip-audit)
- App version behind GitHub release (config.version)
- Expiring/expired SSL certificates (monitoring.WebsiteMonitor)
- Expiring/expired domains/licenses/warranties (monitoring.Expiration)

Each warning is a dict:
{
    'id':            stable string for de-duplication / digest tracking,
    'severity':      'critical' | 'high' | 'medium' | 'low' | 'info',
    'category':      short tag (e.g. 'os_package', 'python_dep', 'app_version'),
    'title':         one-line headline (no secrets, safe to email),
    'detail':        one-line detail (counts, dates, etc.),
    'action_url':    relative URL to dig in,
    'action_label':  text for the action button,
    'source_date':   datetime of the underlying signal (or None),
}

Severity rank: lower is more severe.
"""
from __future__ import annotations

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone


SEVERITY_RANK = {
    'critical': 0,
    'high': 1,
    'medium': 2,
    'low': 3,
    'info': 4,
}


def _safe_reverse(name):
    """Reverse a URL name; return '' if it doesn't resolve so the aggregator
    keeps working when an optional URL is unwired."""
    try:
        return reverse(name)
    except Exception:
        return ''


def collect_system_warnings(min_severity='low'):
    """
    Build the full list of warnings, sorted most-severe first.
    `min_severity`: drop anything below this rank ('critical' < 'high' < ...).
    """
    threshold = SEVERITY_RANK.get(min_severity, SEVERITY_RANK['low'])
    warnings = []

    warnings.extend(_warnings_from_os_packages())
    warnings.extend(_warnings_from_python_packages())
    warnings.extend(_warnings_from_app_version())
    warnings.extend(_warnings_from_root_helper())
    warnings.extend(_warnings_from_ssl_expiry())
    warnings.extend(_warnings_from_domain_expiry())
    warnings.extend(_warnings_from_api_access())
    warnings.extend(_warnings_from_legacy_api_keys())
    warnings.extend(_warnings_from_default_password())
    warnings.extend(_warnings_from_audit_chain())
    warnings.extend(_warnings_from_audit_chain_key())
    warnings.extend(_warnings_from_audit_shipping())
    warnings.extend(_warnings_from_audit_writes())
    warnings.extend(_warnings_from_offhost_backup())
    warnings.extend(_warnings_from_prepaid_balances())
    warnings.extend(_warnings_from_recurring_billing())
    warnings.extend(_warnings_from_connect())
    warnings.extend(_warnings_from_monitoring_sources())
    warnings.extend(_warnings_from_integration_sync())
    warnings.extend(_warnings_from_break_glass())
    warnings.extend(_warnings_from_azure_links())
    warnings.extend(_warnings_from_vault_keystore())
    warnings.extend(_warnings_from_vault_envelope())
    warnings.extend(_warnings_from_vault_rotation_jobs())
    warnings.extend(_warnings_from_vault_api_read_scope())
    warnings.extend(_warnings_from_vault_security())
    warnings.extend(_warnings_from_delivery_outbox())

    # Filter by min severity, then sort.
    filtered = [w for w in warnings if SEVERITY_RANK.get(w['severity'], 9) <= threshold]
    filtered.sort(key=lambda w: (SEVERITY_RANK.get(w['severity'], 9), w.get('source_date') or timezone.now()))
    return filtered


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def _warnings_from_os_packages():
    from core.models import SystemPackageScan
    out = []
    latest = SystemPackageScan.objects.first()
    if not latest:
        return out
    if latest.security_updates > 0:
        # >= 5 security updates we treat as high; >= 20 critical (matches
        # the existing security_status thresholds on the model).
        if latest.security_updates >= 20:
            sev = 'critical'
        elif latest.security_updates >= 5:
            sev = 'high'
        else:
            sev = 'medium'
        out.append({
            'id': f'os_pkg:{latest.pk}',
            'severity': sev,
            'category': 'os_package',
            'title': f'{latest.security_updates} OS security update{"s" if latest.security_updates != 1 else ""} pending',
            'detail': f'Detected via {latest.package_manager}. {latest.upgradeable_packages} total upgradeable.',
            'action_url': _safe_reverse('core:package_scanner_dashboard'),
            'action_label': 'Review OS updates',
            'source_date': latest.scan_date,
        })
    return out


def _warnings_from_python_packages():
    from core.models import PythonPackageScan
    out = []
    latest = PythonPackageScan.objects.first()
    if not latest:
        return out
    if not latest.scan_succeeded:
        out.append({
            'id': f'py_pkg_scan_failed:{latest.pk}',
            'severity': 'medium',
            'category': 'python_dep',
            'title': 'Python dependency scan failed',
            'detail': (latest.scan_error or 'unknown error')[:200],
            'action_url': _safe_reverse('core:python_scanner_dashboard'),
            'action_label': 'View scanner',
            'source_date': latest.scan_date,
        })
        return out
    if latest.total_vulnerabilities == 0:
        return out

    # Map worst severity present → warning severity.
    if latest.critical_count > 0:
        sev = 'critical'
    elif latest.high_count > 0:
        sev = 'high'
    elif latest.medium_count > 0:
        sev = 'medium'
    else:
        # low_count or unknown_count only
        sev = 'low'

    pieces = []
    if latest.critical_count: pieces.append(f'{latest.critical_count} critical')
    if latest.high_count:     pieces.append(f'{latest.high_count} high')
    if latest.medium_count:   pieces.append(f'{latest.medium_count} medium')
    if latest.low_count:      pieces.append(f'{latest.low_count} low')
    if latest.unknown_count:  pieces.append(f'{latest.unknown_count} unrated')

    out.append({
        'id': f'py_pkg:{latest.pk}',
        'severity': sev,
        'category': 'python_dep',
        'title': f'{latest.total_vulnerabilities} Python dependency '
                 f'vulnerabilit{"ies" if latest.total_vulnerabilities != 1 else "y"} '
                 f'across {latest.vulnerable_packages} package{"s" if latest.vulnerable_packages != 1 else ""}',
        'detail': ', '.join(pieces) or 'see scanner for breakdown',
        'action_url': _safe_reverse('core:python_scanner_dashboard'),
        'action_label': 'Review Python deps',
        'source_date': latest.scan_date,
    })
    return out


def _warnings_from_root_helper():
    """v3.17.597: a native install without the root helper still has the old
    passwordless sudo rules, some of which can be used to gain root."""
    try:
        from core import root_helper
        needed = root_helper.needs_bootstrap()
    except Exception:
        return []
    if not needed:
        return []
    return [{
        'id': 'root_helper:missing',
        'severity': 'high',
        'category': 'security',
        'title': 'One-time security setup needed: install the root helper',
        'detail': 'Older passwordless sudo rules on this server can be used to gain root. '
                  'Install the root helper from Settings → Updates.',
        'action_url': _safe_reverse('core:system_updates'),
        'action_label': 'Open Updates',
        'source_date': timezone.now(),
    }]


def _warnings_from_app_version():
    """If a newer app version is available, surface it as 'info' (low priority,
    but admins should know). Reuses the existing UpdateService check.
    """
    out = []
    try:
        from core.updater import UpdateService
    except Exception:
        return out

    try:
        svc = UpdateService()
        info = svc.check_for_updates(fetch=False)   # stored answer; the scheduler refreshes it
    except Exception:
        return out

    if not info or not info.get('update_available'):
        return out
    try:
        from core.upgrade.journal import is_running
        if is_running():
            return out     # the upgrade is installing it right now
    except Exception:
        pass

    current = info.get('current_version', '?')
    latest = info.get('latest_version', '?')
    out.append({
        'id': f'app_version:{latest}',
        'severity': 'info',
        'category': 'app_version',
        'title': f'Clientst0r update available: {current} → {latest}',
        'detail': 'Apply via Settings → Updates.',
        'action_url': _safe_reverse('core:system_updates'),
        'action_label': 'Open Updates',
        'source_date': timezone.now(),
    })
    return out


def _warnings_from_prepaid_balances():
    """Active agreements whose prepaid hours are at or under their
    low-balance threshold (Phase 101.2; psa.billing.ledger)."""
    try:
        from psa.billing.ledger import low_balance_warnings
        return low_balance_warnings()
    except Exception:
        return []


def _warnings_from_recurring_billing():
    """Open recurring billing issues: invoices not generated, agreements
    behind or waiting on a signature, failed pushes (Phase 102.6;
    psa.billing.recurring)."""
    try:
        from psa.billing.recurring import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_default_password():
    """A superuser still signing in with the installer's password (Phase
    96.1). core.readiness remembers the answer per password, so this costs a
    hash only after a password changed."""
    try:
        from core.readiness import superusers_with_default_password
        users = superusers_with_default_password()
    except Exception:
        return []
    if not users:
        return []
    names = ', '.join(u.get_username() for u in users)
    return [{
        'id': 'default_admin_password',
        'severity': 'high',
        'category': 'default_password',
        'title': 'An account still has the former published installer password',
        'detail': (f'Sign-in with that password is refused, so these accounts cannot sign in until it is reset: {names}. '
                   'On the server run: python manage.py changepassword <username>'),
        'action_url': _safe_reverse('accounts:password_change'),
        'action_label': 'Change password',
        'source_date': timezone.now(),
    }]


def _warnings_from_audit_chain():
    """The audit log failed its tamper check (audit.chain, SR-07)."""
    try:
        from audit.models import AuditChainState
        state = AuditChainState.objects.filter(pk=1).first()
    except Exception:
        return []
    if not state or state.verify_ok is not False:
        return []
    first = (state.verify_detail or '').split('\n')[0]
    return [{
        'id': f'audit_chain_broken:{state.verified_at:%Y%m%d}' if state.verified_at else 'audit_chain_broken',
        'severity': 'critical',
        'category': 'audit_chain',
        'title': 'The audit log failed its tamper check',
        'detail': first[:300],
        'action_url': _safe_reverse('audit:integrity') or _safe_reverse('audit:audit_log_list'),
        'action_label': 'Audit integrity',
        'source_date': state.verified_at,
    }]


def _warnings_from_audit_chain_key():
    """The audit chain key is unavailable or the chain has not been verified
    for two days (151.8, audit.chain.system_warnings)."""
    try:
        from audit.chain import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_audit_shipping():
    """An enabled external audit copy (94.1) has fallen behind."""
    try:
        from audit.shipping import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_audit_writes():
    """Audit entries could not be written recently (audit.health, 117.10)."""
    try:
        from audit.health import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_offhost_backup():
    """Off-host backups (Phase 94.3, SR-17) are switched on but have not
    succeeded recently, cannot run, or the newest archive failed restore
    verification. Silent while the feature is off (readiness covers that)."""
    try:
        from core.offhost_backup.service import health
        h = health()
    except Exception:
        return []
    state = h.get('state')
    titles = {
        'verify_failed': ('high', 'The newest off-host backup failed restore verification'),
        'stale': ('high', 'No successful off-host backup recently'),
        'not_ready': ('high', 'Off-host backups are switched on but cannot run'),
        'unverified': ('medium', 'Off-host backups have not passed a restore verification recently'),
    }
    if state not in titles:
        return []
    severity, title = titles[state]
    since = h.get('since')
    return [{
        'id': f'offhost_backup_{state}:{since:%Y%m%d}' if since else f'offhost_backup_{state}',
        'severity': severity,
        'category': 'offhost_backup',
        'title': title,
        'detail': (h.get('detail') or '')[:300],
        'action_url': _safe_reverse('core:offhost_backup'),
        'action_label': 'Open off-host backups',
        'source_date': since,
    }]


def _warnings_from_ssl_expiry():
    """Surface SSL certs expiring within the configured warning window."""
    out = []
    try:
        from monitoring.models import WebsiteMonitor
        from core.models import SystemSetting
    except Exception:
        return out

    try:
        settings = SystemSetting.get_settings()
    except Exception:
        return out

    if not getattr(settings, 'notify_on_ssl_expiry', False):
        return out

    now = timezone.now()
    warning_days = int(getattr(settings, 'ssl_expiry_warning_days', 30) or 30)
    threshold = now + timedelta(days=warning_days)

    qs = WebsiteMonitor.objects.filter(
        ssl_enabled=True,
        ssl_expires_at__isnull=False,
        ssl_expires_at__lte=threshold,
    )
    expired = qs.filter(ssl_expires_at__lt=now).count()
    expiring = qs.filter(ssl_expires_at__gte=now).count()

    if expired:
        out.append({
            'id': 'ssl_expired',
            'severity': 'high',
            'category': 'ssl',
            'title': f'{expired} SSL certificate{"s" if expired != 1 else ""} expired',
            'detail': 'Renew immediately — services may be unreachable.',
            'action_url': '/monitoring/',
            'action_label': 'Open Monitoring',
            'source_date': now,
        })
    if expiring:
        out.append({
            'id': 'ssl_expiring',
            'severity': 'medium' if expiring > 1 else 'low',
            'category': 'ssl',
            'title': f'{expiring} SSL certificate{"s" if expiring != 1 else ""} expiring within {warning_days} days',
            'detail': 'Plan renewal before expiry.',
            'action_url': '/monitoring/',
            'action_label': 'Open Monitoring',
            'source_date': now,
        })
    return out


def _warnings_from_domain_expiry():
    out = []
    try:
        from monitoring.models import Expiration
        from core.models import SystemSetting
    except Exception:
        return out

    try:
        settings = SystemSetting.get_settings()
    except Exception:
        return out

    if not getattr(settings, 'notify_on_domain_expiry', False):
        return out

    now = timezone.now()
    warning_days = int(getattr(settings, 'domain_expiry_warning_days', 30) or 30)
    threshold = now + timedelta(days=warning_days)

    qs = Expiration.objects.filter(
        expiration_type='domain',
        expires_at__isnull=False,
        expires_at__lte=threshold,
    )
    expired = qs.filter(expires_at__lt=now).count()
    expiring = qs.filter(expires_at__gte=now).count()

    if expired:
        out.append({
            'id': 'domain_expired',
            'severity': 'high',
            'category': 'domain',
            'title': f'{expired} domain{"s" if expired != 1 else ""} expired',
            'detail': 'Renew immediately — sites may go offline.',
            'action_url': '/monitoring/',
            'action_label': 'Open Monitoring',
            'source_date': now,
        })
    if expiring:
        out.append({
            'id': 'domain_expiring',
            'severity': 'medium' if expiring > 1 else 'low',
            'category': 'domain',
            'title': f'{expiring} domain{"s" if expiring != 1 else ""} expiring within {warning_days} days',
            'detail': 'Plan renewal before expiry.',
            'action_url': '/monitoring/',
            'action_label': 'Open Monitoring',
            'source_date': now,
        })
    return out


def severity_summary(warnings):
    """Return a {severity: count} dict for the supplied warnings list."""
    counts = {s: 0 for s in SEVERITY_RANK}
    for w in warnings:
        counts[w['severity']] = counts.get(w['severity'], 0) + 1
    return counts


def worst_severity(warnings):
    """Return the most severe severity in `warnings`, or None."""
    best = None
    for w in warnings:
        rank = SEVERITY_RANK.get(w['severity'], 9)
        if best is None or rank < best[0]:
            best = (rank, w['severity'])
    return best[1] if best else None


def _warnings_from_connect():
    """Connected applications that are Security Blocked, Offline or
    Degraded (Agit8or Connect; silent while Connect is off)."""
    try:
        from connect.alerts import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_monitoring_sources():
    """Critical monitoring sources that failed persistently or went stale
    (monitoring health contract, roadmap 82.10)."""
    try:
        from events.source_health_store import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_integration_sync():
    """Integrations whose latest sync failed (roadmap 63.21), linking the
    Integration health page."""
    try:
        from integrations.health_overview import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_break_glass():
    """Unacknowledged uses of a break-glass account (roadmap 111.4)."""
    try:
        from accounts.break_glass import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_azure_links():
    """Microsoft links made by e-mail match and not reviewed yet (117.171)."""
    try:
        from accounts.azure_link_review import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_legacy_api_keys():
    """Unrestricted API keys overdue for review, or about to be (or being)
    refused by the retirement policy (roadmap 51.92)."""
    try:
        from api.legacy_keys import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_api_access():
    """Sources refused repeatedly by API Access Control (v3.17.717)."""
    try:
        from api_access.alerts import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_vault_keystore():
    """Vault root key file unusable (bad permissions, missing referenced key)
    or without a verified recovery kit (roadmap 151.3). Silent in legacy mode."""
    try:
        from vault.keystore import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_vault_envelope():
    """Refused legacy-format values in envelope-encrypted vault records
    (roadmap 151.6): possible ciphertext substitution in the database."""
    try:
        from vault.crypto.envelope import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_vault_rotation_jobs():
    """Vault key rotation jobs that failed or stopped advancing (roadmap 151.10)."""
    try:
        from vault.crypto.jobs import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_vault_api_read_scope():
    """API keys with read-only vault access that can no longer reveal
    secrets (roadmap 151.5)."""
    try:
        from vault.channel_access import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_vault_security():
    """Open high / critical vault security incidents and active disclosure
    suspensions (roadmap 151.13)."""
    try:
        from vault.detection import system_warnings
        return system_warnings()
    except Exception:
        return []


def _warnings_from_delivery_outbox():
    """Webhook, push or vault notifications that gave up after retries (59.19)."""
    try:
        from core.delivery_outbox import system_warnings
        return system_warnings()
    except Exception:
        return []
