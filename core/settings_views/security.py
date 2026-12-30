"""Security dashboard, security features, vault import and vault visibility pages.

core.settings_views.security: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required, user_passes_test
from django.utils import timezone
from ..models import SystemSetting
from datetime import timedelta
from .common import _every_minutes, is_superuser


@login_required
@user_passes_test(is_superuser)
def security_dashboard(request):
    """Security dashboard showing overview of all security features."""
    from core.models import SnykScan

    # Get Snyk scan statistics
    total_scans = SnykScan.objects.count()
    recent_scans = SnykScan.objects.filter(
        started_at__gte=timezone.now() - timedelta(days=7)
    ).count()

    latest_scan = SnykScan.objects.filter(status='completed').first()

    # Get vulnerability statistics
    if latest_scan:
        total_vulnerabilities = latest_scan.total_vulnerabilities
        critical_vulns = latest_scan.critical_count
        high_vulns = latest_scan.high_count
        medium_vulns = latest_scan.medium_count
        low_vulns = latest_scan.low_count
    else:
        total_vulnerabilities = 0
        critical_vulns = 0
        high_vulns = 0
        medium_vulns = 0
        low_vulns = 0

    # Get scan history for chart (last 30 days)
    scan_history = SnykScan.objects.filter(
        status='completed',
        started_at__gte=timezone.now() - timedelta(days=30)
    ).order_by('-started_at')[:10]

    # Calculate trend
    if scan_history.count() >= 2:
        latest_total = scan_history[0].total_vulnerabilities
        previous_total = scan_history[1].total_vulnerabilities

        if previous_total > 0:
            trend_percent = ((latest_total - previous_total) / previous_total) * 100
        else:
            trend_percent = 0

        trend_direction = 'up' if trend_percent > 0 else 'down' if trend_percent < 0 else 'stable'
    else:
        trend_percent = 0
        trend_direction = 'stable'

    # Get Snyk settings
    settings = SystemSetting.get_settings()

    context = {
        'total_scans': total_scans,
        'recent_scans': recent_scans,
        'latest_scan': latest_scan,
        'total_vulnerabilities': total_vulnerabilities,
        'critical_vulns': critical_vulns,
        'high_vulns': high_vulns,
        'medium_vulns': medium_vulns,
        'low_vulns': low_vulns,
        'scan_history': scan_history,
        'trend_percent': abs(trend_percent),
        'trend_direction': trend_direction,
        'snyk_enabled': settings.snyk_enabled,
        'snyk_configured': bool(settings.snyk_api_token),
        'snyk_frequency': settings.get_snyk_scan_frequency_display(),
        # Stored by the daily snyk_cli_update_check task / Settings -> Snyk.
        'snyk_cli_update_available': settings.snyk_cli_update_available,
        'snyk_cli_installed_version': settings.snyk_cli_installed_version,
        'snyk_cli_latest_version': settings.snyk_cli_latest_version,
    }

    # Get automated security scan task
    from core.models import ScheduledTask as CoreScheduledTask
    CoreScheduledTask.get_or_create_defaults()
    try:
        auto_scan_task = CoreScheduledTask.objects.get(task_type='security_scan')
    except CoreScheduledTask.DoesNotExist:
        auto_scan_task = None
    context['auto_scan_task'] = auto_scan_task
    context['auto_scan_every'] = _every_minutes(auto_scan_task.interval_minutes) if auto_scan_task else ''

    # Unified system warnings (OS pkg / Python deps / app version / SSL / domains)
    from core.system_warnings import collect_system_warnings, severity_summary, worst_severity
    sys_warnings = collect_system_warnings(min_severity='info')
    context['system_warnings'] = sys_warnings
    context['system_warnings_summary'] = severity_summary(sys_warnings)
    context['system_warnings_worst'] = worst_severity(sys_warnings)

    # Latest Python dep scan (for the right-column tile)
    from core.models import PythonPackageScan
    context['python_scan'] = PythonPackageScan.objects.first()

    return render(request, 'core/security_dashboard.html', context)


@login_required
@user_passes_test(is_superuser)
def vault_import(request):
    """
    Vault import page - wrapper for Bitwarden import in admin section.
    Delegates to vault.views.bitwarden_import.
    """
    from vault.views import bitwarden_import
    return bitwarden_import(request)


@login_required
def security_features(request):
    """What each safeguard protects, its default, and its effective state at
    one customer (?org=<id>, else the current organization). Superusers only:
    the effective state names members, rules and environment overrides."""
    from django.core.exceptions import PermissionDenied
    from core.middleware import get_request_organization
    from core.models import Organization
    from core.security_features import grouped, effective_states, STATUS_LABELS
    if not request.user.is_superuser:
        raise PermissionDenied
    orgs = Organization.objects.filter(is_active=True).order_by('name')
    org = None
    raw = request.GET.get('org', '')
    if raw.isdigit():
        org = orgs.filter(pk=int(raw)).first()
    if org is None:
        org = get_request_organization(request) or orgs.first()
    features = effective_states(org) if org else None
    return render(request, 'core/security_features.html', {
        'organizations': orgs,
        'selected_org': org,
        'groups': grouped(features) if features else grouped(),
        'status_labels': STATUS_LABELS,
    })


def vault_visibility_changes():
    """MSP staff whose vault reach narrowed in v3.17.653: staff without a
    global role used to see every customer's vault titles; now only the
    customers their memberships grant `vault_view` in. Read-only — nothing
    here grants or removes access."""
    from django.contrib.auth.models import User
    from accounts.permission_utils import orgs_with_perm
    from core.models import Organization
    from django.db.models import Count
    from vault.models import Password
    active = dict(Organization.objects.filter(is_active=True).values_list('pk', 'name'))
    counts = dict(Password.objects.filter(is_personal=False, organization_id__in=active)
                  .values('organization_id').annotate(n=Count('id')).values_list('organization_id', 'n'))
    rows = []
    staff = (User.objects.filter(is_active=True, is_superuser=False, profile__user_type='staff',
                                 profile__global_role_template__isnull=True)
             .select_related('profile').order_by('username'))
    for u in staff:
        keeps = orgs_with_perm(u, 'vault_view') or set()
        lost = sorted((pk for pk in active if pk not in keeps), key=lambda pk: active[pk].lower())
        if not lost:
            continue
        rows.append({
            'user': u,
            'keeps': sorted(active[pk] for pk in keeps if pk in active),
            'lost': [active[pk] for pk in lost],
            'entries_lost': sum(counts.get(pk, 0) for pk in lost),
        })
    return rows


@login_required
def vault_visibility_report(request):
    """Admin → Security → Vault Visibility. Superusers only."""
    from django.core.exceptions import PermissionDenied
    if not request.user.is_superuser:
        raise PermissionDenied
    from core.models import Organization
    return render(request, 'core/vault_visibility.html', {
        'rows': vault_visibility_changes(),
        'customer_count': Organization.objects.filter(is_active=True).count(),
    })
