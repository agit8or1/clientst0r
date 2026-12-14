"""
Admin Settings Views
Superuser-only views for managing system configuration.
"""
from core.error_responses import public_error
from core.ai_models import (
    CLAUDE_MODEL_IDS, CURRENT_CLAUDE_MODELS, PREVIOUS_CLAUDE_MODELS, is_valid_claude_model,
)
from django.shortcuts import render, redirect, get_object_or_404
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.db import connection
from django.conf import settings as django_settings
from django.utils import timezone
from .models import SystemSetting, ScheduledTask, Organization
import platform
import sys
import os
import shutil
import psutil
import django
import logging
import re
from datetime import timedelta
from core.client_ip import get_client_ip


_HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def _is_hex_color(value: str) -> bool:
    """Validate before storing — the value is interpolated into a style
    attribute, and `<input type=color>` is trivially bypassed by a hand-rolled
    POST."""
    return bool(value and _HEX_COLOR_RE.match(value))


logger = logging.getLogger('core')


def get_project_home():
    """Get the project home directory dynamically (works for any user)."""
    # Use Django's BASE_DIR which is the project root
    return str(django_settings.BASE_DIR)


def get_user_home():
    """Get the current user's home directory."""
    return os.path.expanduser('~')


def is_superuser(user):
    """Check if user is a superuser."""
    return user.is_superuser


def _every_minutes(minutes):
    """'every day', 'every 6 hours', 'every 90 minutes' for a task interval."""
    minutes = int(minutes or 0)
    for size, unit in ((1440, 'day'), (60, 'hour')):
        if minutes >= size and minutes % size == 0:
            n = minutes // size
            return f'every {unit}' if n == 1 else f'every {n} {unit}s'
    return 'every minute' if minutes == 1 else f'every {minutes} minutes'


@login_required
@user_passes_test(is_superuser)
def security_dashboard(request):
    """Security dashboard showing overview of all security features."""
    from core.models import SnykScan
    from django.db.models import Count, Q, Sum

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
def settings_general(request):
    """General system settings."""
    from pathlib import Path
    from django.conf import settings as django_settings

    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        # Site identity and logo (shared with the Setup Assistant).
        # The customer portal host name moved to Settings → Customer portal
        # (core.portal_settings_views); this form no longer reads it.
        apply_identity_post(settings, request.POST, request.FILES)
        settings.custom_logo_height = int(request.POST.get('custom_logo_height', 30))

        # App background policy (v3.17.527). Only the fields belonging to the
        # chosen policy are read: switching to 'colour' and back should not
        # quietly discard the uploaded image, so each mode's settings persist
        # while another mode is active.
        policy = request.POST.get('background_policy', settings.background_policy)
        if policy in dict(SystemSetting.BACKGROUND_POLICIES):
            settings.background_policy = policy

        if 'background_image' in request.FILES:
            settings.background_image = request.FILES['background_image']
        elif request.POST.get('clear_background_image') == 'on':
            settings.background_image = None

        style = request.POST.get('background_color_style')
        if style in dict(SystemSetting.BACKGROUND_COLOR_STYLES):
            settings.background_color_style = style

        color = (request.POST.get('background_color') or '').strip()
        if _is_hex_color(color):
            settings.background_color = color

        preset = request.POST.get('background_preset')
        if preset in dict(SystemSetting.BACKGROUND_PRESET_CHOICES):
            settings.background_preset = preset

        # UI/UX Settings
        settings.stay_on_page_after_org_switch = request.POST.get('stay_on_page_after_org_switch') == 'on'

        # CRM is switched on Modules → Feature Toggles with the other modules.

        # Issue #57: Map Settings
        settings.map_default_zoom = int(request.POST.get('map_default_zoom', 4))
        # Note: map_dragging_enabled removed from settings UI - use per-map toggle instead
        # Field remains in model for backwards compatibility, defaults to True

        settings.updated_by = request.user
        settings.save()

        messages.success(request, 'General settings updated successfully.')
        return redirect('core:settings_general')

    # Timezone choices
    import pytz
    timezone_choices = [(tz, tz) for tz in pytz.common_timezones]

    return render(request, 'core/settings_general.html', {
        'settings': settings,
        'timezone_choices': timezone_choices,
        'current_tab': 'general',
    })


def apply_identity_post(settings, post, files):
    """Site name, address, time zone, company name and logo from `post` /
    `files` onto `settings` (not saved). Shared by Settings → General and the
    Setup Assistant (core.setup_assistant_steps), so both write the same
    fields the same way."""
    settings.site_name = post.get('site_name', settings.site_name)
    settings.site_url = post.get('site_url', settings.site_url)
    settings.default_timezone = post.get('default_timezone', settings.default_timezone)
    settings.custom_company_name = post.get('custom_company_name', '').strip()
    if files and 'custom_logo' in files:
        settings.custom_logo = files['custom_logo']
    elif post.get('clear_logo') == 'on':
        settings.custom_logo = None


def apply_security_post(settings, post, keys=None):
    """Copy the Security form's fields from `post` onto `settings` (not
    saved). Fields set by environment variables are never changed. Returns
    the key of the first invalid number (nothing is copied after it), else
    None. Shared with the Setup Assistant; `keys` limits it to some of
    security_policy.ITEMS."""
    from core import security_policy
    for key, item in security_policy.ITEMS.items():
        if keys is not None and key not in keys:
            continue
        if security_policy.is_env_locked(key):
            continue  # env wins; keep the saved value untouched
        if isinstance(item.default, bool):
            setattr(settings, key, post.get(key) == 'on')
            continue
        raw = post.get(key)
        if raw in (None, ''):
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return key
        setattr(settings, key, max(item.minimum, min(item.maximum, value)))
    return None


SMTP_FIELDS = ('smtp_enabled', 'smtp_host', 'smtp_port', 'smtp_username', 'smtp_password',
               'smtp_use_tls', 'smtp_use_ssl', 'smtp_from_email', 'smtp_from_name')
SMTP_SECRET_FIELDS = frozenset({'smtp_password'})

NOTIFICATION_FLAGS = ('notify_on_user_created', 'notify_on_ssl_expiry', 'notify_on_domain_expiry',
                      'notify_on_password_expiry')
NOTIFICATION_DAYS = ('ssl_expiry_warning_days', 'domain_expiry_warning_days', 'password_expiry_warning_days')


def apply_smtp_post(settings, post):
    """Copy the SMTP server fields from `post` onto `settings` (not saved).
    A blank password keeps the saved one; the field encrypts on save.
    Returns an error message, or None. Shared with the Setup Assistant."""
    from .credential_destination import REENTER_MESSAGE, destination_changes, secrets_to_reenter
    host = (post.get('smtp_host', settings.smtp_host) or '').strip()
    try:
        port = int(post.get('smtp_port', settings.smtp_port))
    except (TypeError, ValueError):
        return 'Enter the SMTP port as a number, for example 587.'
    if not 1 <= port <= 65535:
        return 'The SMTP port must be between 1 and 65535.'
    smtp_password = (post.get('smtp_password', '') or '').strip()
    # 51.149: the stored password is only sent to the server it was saved
    # for; a new host or port needs it entered again. Checked before any
    # field is changed, so a refusal leaves the settings as they were.
    moved = destination_changes({'smtp_host': settings.smtp_host, 'smtp_port': str(settings.smtp_port)},
                                {'smtp_host': host, 'smtp_port': str(port)})
    if secrets_to_reenter(moved, {'smtp_password': smtp_password},
                          {'smtp_password': bool(settings.smtp_password)}):
        return 'SMTP password: ' + REENTER_MESSAGE
    settings.smtp_destination_changes = moved   # for the caller's audit entry
    settings.smtp_enabled = post.get('smtp_enabled') == 'on'
    settings.smtp_host = host
    settings.smtp_port = port
    settings.smtp_username = post.get('smtp_username', settings.smtp_username)

    if smtp_password:
        from vault.encryption import get_master_key, EncryptionError
        try:
            # The field encrypts on save; check the key now so a bad key
            # gives this message rather than a 500 from save().
            get_master_key()
            settings.smtp_password = smtp_password
        except EncryptionError:
            return ('Could not save SMTP password: your APP_MASTER_KEY is invalid or missing. '
                    'Run the fix script: ./scripts/fix_gunicorn_env.sh — or regenerate the key: '
                    'python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"')

    settings.smtp_use_tls = post.get('smtp_use_tls') == 'on'
    settings.smtp_use_ssl = post.get('smtp_use_ssl') == 'on'
    settings.smtp_from_email = post.get('smtp_from_email', settings.smtp_from_email)
    settings.smtp_from_name = post.get('smtp_from_name', settings.smtp_from_name)
    return None


def apply_notification_post(settings, post):
    """The e-mail notification switches and warning periods (not saved).
    Shared by Settings → SMTP / Email and the Setup Assistant."""
    for flag in NOTIFICATION_FLAGS:
        setattr(settings, flag, post.get(flag) == 'on')
    for field in NOTIFICATION_DAYS:
        setattr(settings, field, int(post.get(field, getattr(settings, field))))


@login_required
@user_passes_test(is_superuser)
def settings_security(request):
    """Security and authentication settings.

    Values saved here take effect through core.security_policy. A field whose
    environment variable is set is an operator override: it is shown
    read-only with the effective value, and a POST never changes it.
    """
    from core import security_policy

    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        bad = apply_security_post(settings, request.POST)
        if bad:
            messages.error(request, f'Invalid value for {bad.replace("_", " ")}.')
            return redirect('core:settings_security')

        settings.updated_by = request.user
        settings.save()
        security_policy.invalidate()

        messages.success(request, 'Security settings updated successfully.')
        return redirect('core:settings_security')

    return render(request, 'core/settings_security.html', {
        'settings': settings,
        'policy': security_policy.describe(),
        'current_tab': 'security',
    })


@login_required
@user_passes_test(is_superuser)
def settings_features(request):
    """Feature toggles - enable/disable major system features."""
    settings = SystemSetting.get_settings()

    from . import modules as _modules
    switches = _feature_toggle_rows(settings)

    if request.method == 'POST':
        # Every module switch on the page (core.modules: switchable here, not
        # OPTIONAL AI, which keeps its own opt-in). An unticked box is off.
        # PSA on: every client is auto-enabled UNLESS they have an active
        # external PSA connection — handled lazily in
        # psa.feature_flags.is_psa_enabled_for_client(). No cascade needed.
        changed = {}
        for _group, rows in switches:
            for row in rows:
                field = row['module'].field
                want = request.POST.get(field) == 'on'
                before = bool(getattr(settings, field))
                if want != before:
                    changed[field] = {'from': before, 'to': want}
                setattr(settings, field, want)

        settings.updated_by = request.user
        settings.save()

        if changed:
            from audit.models import AuditLog
            from .client_ip import get_client_ip
            AuditLog.log(
                user=request.user, action='update',
                object_type='core.SystemSetting', object_id=settings.pk,
                object_repr='Feature toggles',
                description='Changed module switches: ' + ', '.join(sorted(changed)),
                ip_address=get_client_ip(request), path=request.path,
                extra_data={'changed_fields': changed},
            )
        messages.success(request, 'Feature toggles updated successfully.')
        # Modules that need one just turned off keep their own switch but stop
        # working; say which (Settings → Optional modules has the full map).
        stopped = [
            dep.label
            for m in _modules.MODULES if m.field and not getattr(settings, m.field)
            for dep in _modules.dependents_on(m, settings)
        ]
        if stopped:
            messages.warning(
                request,
                'Still switched on but not working until what they need is on again: '
                + ', '.join(dict.fromkeys(stopped)) + '. See Settings → Optional modules.')
        return redirect('core:settings_features')

    return render(request, 'core/settings_features.html', {
        'settings': settings,
        'switch_groups': switches,
        'current_tab': 'features',
    })


def _feature_toggle_rows(settings):
    """The Feature Toggles form: every module switch
    (core.feature_gates.MODULE_SWITCHES), grouped as on Optional modules.
    OPTIONAL AI, the portal switches (Settings → Customer portal) and
    behaviour settings such as CSAT emails or asset warnings are left to
    their own pages."""
    from . import modules as _modules
    from .feature_gates import MODULE_SWITCHES
    groups = []
    for group, rows in _modules.describe(settings):
        keep = [r for r in rows if r['switchable'] and r['module'].field in MODULE_SWITCHES]
        if keep:
            groups.append((group, keep))
    return groups


@login_required
@user_passes_test(is_superuser)
def settings_smtp(request):
    """SMTP and email notification settings."""
    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        # Update SMTP settings (shared with the Setup Assistant)
        error = apply_smtp_post(settings, request.POST)
        if error:
            messages.error(request, error)
            return redirect('core:settings_smtp')

        # Notification settings
        apply_notification_post(settings, request.POST)

        settings.updated_by = request.user
        settings.save()
        from .credential_destination import audit_destination_change
        audit_destination_change(request, settings, getattr(settings, 'smtp_destination_changes', None),
                                 'core.SystemSetting', organization=None)

        messages.success(request, 'SMTP settings updated successfully.')
        return redirect('core:settings_smtp')

    return render(request, 'core/settings_smtp.html', {
        'settings': settings,
        'current_tab': 'smtp',
    })


@login_required
@user_passes_test(is_superuser)
@require_POST
def test_smtp_email(request):
    """
    Send a test email to verify SMTP configuration (Issue #58).
    """
    from django.core.mail import send_mail
    from django.core.mail import get_connection
    from django.core.mail.backends.smtp import EmailBackend

    test_email = request.POST.get('test_email', '').strip()

    # The Setup Assistant's mail step posts here too and comes back to
    # itself; only that page is accepted as a return address.
    def back():
        from django.urls import reverse
        from .safe_redirect import safe_post_next
        target = safe_post_next(request, '')
        if target and target.startswith(reverse('core:setup_assistant')):
            return redirect(target)
        return redirect('core:settings_smtp')

    if not test_email:
        messages.error(request, 'Please provide an email address for the test.')
        return back()

    # Get SMTP settings
    settings = SystemSetting.get_settings()

    if not settings.smtp_enabled:
        messages.error(request, 'SMTP is not enabled. Please enable and configure SMTP settings first.')
        return back()

    # EncryptedTextField: the attribute is already the plaintext.
    smtp_password = settings.smtp_password or ''

    try:
        # Configure email backend
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=smtp_password,
            use_tls=settings.smtp_use_tls,
            use_ssl=settings.smtp_use_ssl,
            timeout=10,
        )

        # Send test email
        subject = 'Clientst0r SMTP Test Email'
        message = f"""This is a test email from Clientst0r.

Your SMTP configuration is working correctly!

Configuration Details:
- SMTP Host: {settings.smtp_host}
- SMTP Port: {settings.smtp_port}
- Use TLS: {'Yes' if settings.smtp_use_tls else 'No'}
- Use SSL: {'Yes' if settings.smtp_use_ssl else 'No'}
- From Address: {settings.smtp_from_email}
- From Name: {settings.smtp_from_name}

This email was sent at: {timezone.now().strftime('%Y-%m-%d %H:%M:%S')} UTC

---
Clientst0r - IT Documentation Platform
"""

        from_email = f'{settings.smtp_from_name} <{settings.smtp_from_email}>' if settings.smtp_from_name else settings.smtp_from_email

        send_mail(
            subject=subject,
            message=message,
            from_email=from_email,
            recipient_list=[test_email],
            connection=connection,
            fail_silently=False,
        )

        messages.success(request, f'Test email sent successfully to {test_email}. Please check your inbox.')
        logger.info(f"Test email sent to {test_email} by {request.user.username}")

    except Exception as e:
        logger.error(f"Failed to send test email: {e}")
        messages.error(request, f'Failed to send test email: {str(e)}')

    return back()


@login_required
@user_passes_test(is_superuser)
def settings_scheduler(request):
    """Task scheduler settings - manage scheduled tasks."""
    # Ensure default tasks exist
    ScheduledTask.get_or_create_defaults()

    tasks = ScheduledTask.objects.all()

    if request.method == 'POST':
        # Update task schedules. An interval that is not a whole number from 1
        # to 10080 (one week) keeps the task's current interval and is reported
        # instead of failing the whole save.
        bad = []
        for task in tasks:
            enabled = request.POST.get(f'task_{task.id}_enabled') == 'on'
            raw = request.POST.get(f'task_{task.id}_interval', '')
            try:
                interval = int(str(raw).strip())
                if not 1 <= interval <= 10080:
                    raise ValueError(raw)
            except (TypeError, ValueError):
                bad.append(task.get_task_type_display())
                interval = task.interval_minutes

            if interval != task.interval_minutes:
                # A shorter interval must not wait out the old, longer one.
                task.interval_minutes = interval
                task.calculate_next_run()
            task.enabled = enabled
            task.save()

        if bad:
            messages.warning(
                request,
                'Interval must be a whole number of minutes from 1 to 10080; left unchanged for: '
                + ', '.join(bad) + '.')
        messages.success(request, 'Scheduler settings updated successfully.')
        return redirect('core:settings_scheduler')

    # Honest scheduler status: the timer is outside the web app, so the only
    # evidence it runs is that tasks have started recently.
    from django.db.models import Max
    last_activity = ScheduledTask.objects.aggregate(m=Max('last_run_at'))['m']
    scheduler_active = bool(last_activity and
                            timezone.now() - last_activity <= timedelta(minutes=15))

    return render(request, 'core/settings_scheduler.html', {
        'tasks': tasks,
        'scheduler_last_activity': last_activity,
        'scheduler_active': scheduler_active,
        'current_tab': 'scheduler',
    })


@login_required
@user_passes_test(is_superuser)
@require_POST
def toggle_security_scan(request):
    """Enable or disable the automated security scan scheduler task."""
    from core.models import ScheduledTask as CoreScheduledTask
    from django.http import JsonResponse

    CoreScheduledTask.get_or_create_defaults()
    try:
        task = CoreScheduledTask.objects.get(task_type='security_scan')
    except CoreScheduledTask.DoesNotExist:
        return JsonResponse({'error': 'Task not found'}, status=404)

    task.enabled = not task.enabled
    task.save()
    return JsonResponse({
        'enabled': task.enabled,
        'next_run_at': task.next_run_at.isoformat() if task.next_run_at else None,
    })


@login_required
@user_passes_test(is_superuser)
def settings_directory(request):
    """Directory services settings - LDAP and Azure AD."""
    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        # LDAP Settings
        refusal, ldap_moved = _ldap_destination_refusal(settings, request.POST)
        if refusal:
            messages.error(request, refusal + ' Nothing was saved.')
            return redirect('core:settings_directory')
        _apply_ldap_post(settings, request.POST)
        ldap_errors, ldap_warnings = [], []
        if settings.ldap_enabled:
            from accounts.ldap_backend import (
                LDAP_AVAILABLE, LDAP_MISSING_MESSAGE, config_from_settings,
            )
            ldap_errors, ldap_warnings = config_from_settings(settings).validate()
            if not LDAP_AVAILABLE:
                ldap_errors.insert(0, LDAP_MISSING_MESSAGE)
            if ldap_errors:
                # Keep what was typed, but never switch on a broken config.
                settings.ldap_enabled = False

        # Azure AD Settings
        settings.azure_ad_enabled = request.POST.get('azure_ad_enabled') == 'on'
        settings.azure_ad_tenant_id = request.POST.get('azure_ad_tenant_id', settings.azure_ad_tenant_id)
        settings.azure_ad_client_id = request.POST.get('azure_ad_client_id', settings.azure_ad_client_id)

        # Only update client secret if provided
        azure_secret = request.POST.get('azure_ad_client_secret', '').strip()
        if azure_secret:
            # EncryptedTextField encrypts on save.
            settings.azure_ad_client_secret = azure_secret

        settings.azure_ad_redirect_uri = request.POST.get('azure_ad_redirect_uri', settings.azure_ad_redirect_uri)
        settings.azure_ad_auto_create_users = request.POST.get('azure_ad_auto_create_users') == 'on'
        if 'azure_ad_allowed_tenant_ids' in request.POST:
            from accounts.azure_auth import GUID_RE
            import re as _re
            raw = [t for t in _re.split(r'[\s,;]+', request.POST.get('azure_ad_allowed_tenant_ids', '').strip().lower()) if t]
            bad = [t for t in raw if not GUID_RE.match(t)]
            if bad:
                messages.warning(request, 'Ignored allowed tenants that are not tenant ID GUIDs: '
                                          + ', '.join(t[:40] for t in bad[:5]))
            settings.azure_ad_allowed_tenant_ids = '\n'.join(dict.fromkeys(t for t in raw if GUID_RE.match(t)))
        settings.azure_ad_sync_groups = request.POST.get('azure_ad_sync_groups') == 'on'

        settings.updated_by = request.user
        settings.save()
        from .credential_destination import audit_destination_change
        audit_destination_change(request, settings, ldap_moved, 'core.SystemSetting', organization=None)

        if ldap_errors:
            messages.error(request, 'Settings saved, but LDAP sign-in was left OFF: '
                                    + ' '.join(ldap_errors))
        else:
            messages.success(request, 'Directory services settings updated successfully.')
        for warning in ldap_warnings:
            messages.warning(request, 'LDAP: ' + warning)
        return redirect('core:settings_directory')

    from accounts.ldap_backend import LDAP_AVAILABLE, LDAP_MISSING_MESSAGE
    return render(request, 'core/settings_directory.html', {
        'settings': settings,
        'current_tab': 'directory',
        'ldap_available': LDAP_AVAILABLE,
        'ldap_missing_message': LDAP_MISSING_MESSAGE,
        'ldap_group_type_choices': SystemSetting._meta.get_field('ldap_group_type').choices,
    })


_LDAP_TEXT_FIELDS = (
    'ldap_server_uri', 'ldap_bind_dn', 'ldap_user_search_base', 'ldap_user_search_filter',
    'ldap_require_group', 'ldap_staff_group', 'ldap_ca_cert_file', 'ldap_attr_username',
    'ldap_attr_email', 'ldap_attr_first_name', 'ldap_attr_last_name', 'ldap_group_type',
)


def _ldap_server_set(value):
    return {u.strip().rstrip('/').lower() for u in (value or '').replace(',', ' ').split() if u.strip()}


def _ldap_destination_refusal(settings, post):
    """51.149: the stored bind password is only sent to the directory server
    it was saved for. Returns (error or None, changes)."""
    from .credential_destination import REENTER_MESSAGE, destination_changes, secrets_to_reenter
    after = {'ldap_server_uri': post.get('ldap_server_uri', '').strip()} if 'ldap_server_uri' in post else {}
    moved = destination_changes({'ldap_server_uri': settings.ldap_server_uri}, after)
    if post.get('ldap_clear_bind_password') == 'on':
        return None, moved   # nothing stored is reused
    # The field holds a list of servers. Removing or reordering saved servers sends the
    # password nowhere new; only a server that is not already saved needs it re-entered.
    if moved and _ldap_server_set(after.get('ldap_server_uri', '')) <= _ldap_server_set(settings.ldap_server_uri):
        return None, moved
    if secrets_to_reenter(moved, {'ldap_bind_password': post.get('ldap_bind_password', '')},
                          {'ldap_bind_password': bool(settings.ldap_bind_password)}):
        return 'LDAP bind password: ' + REENTER_MESSAGE, moved
    return None, moved


def _apply_ldap_post(settings, post):
    """Copy the LDAP form fields onto a SystemSetting instance (not saved).
    Callers check _ldap_destination_refusal() first."""
    settings.ldap_enabled = post.get('ldap_enabled') == 'on'
    for name in _LDAP_TEXT_FIELDS:
        if name in post:
            setattr(settings, name, post.get(name, '').strip())
    settings.ldap_start_tls = post.get('ldap_start_tls') == 'on'
    settings.ldap_verify_cert = post.get('ldap_verify_cert') == 'on'
    # Only replace the bind password when a new one is typed; an explicit
    # "clear" checkbox removes it (anonymous bind).
    if post.get('ldap_clear_bind_password') == 'on':
        settings.ldap_bind_password = ''
    else:
        ldap_password = post.get('ldap_bind_password', '').strip()
        if ldap_password:
            # EncryptedTextField encrypts on save.
            settings.ldap_bind_password = ldap_password


@login_required
@user_passes_test(is_superuser)
@require_POST
def settings_directory_ldap_test(request):
    """
    Test the LDAP settings currently in the form (falling back to the saved
    bind password when the field is blank): connect, bind, optionally look up
    a user. Never returns the bind password and never asks for a user password.
    """
    from django.http import JsonResponse
    from accounts.ldap_backend import config_from_settings, check_ldap_connection
    saved = SystemSetting.get_settings()
    # Work on an unsaved copy so testing never changes stored settings.
    draft = SystemSetting.objects.get(pk=saved.pk)
    # Never a typed server with the saved bind password (51.149).
    refusal, _moved = _ldap_destination_refusal(draft, request.POST)
    _apply_ldap_post(draft, request.POST)
    cfg = config_from_settings(draft)
    if refusal:
        # No connection is made. Settings that are wrong anyway are listed as well.
        errors, warnings = cfg.validate()
        message = refusal + ((' Also fix these settings: ' + ' '.join(errors)) if errors else '')
        return JsonResponse({'ok': False, 'message': message, 'steps': [], 'warnings': warnings})
    result = check_ldap_connection(cfg, username=request.POST.get('test_username', ''))
    try:
        from audit.models import AuditLog
        AuditLog.objects.create(
            user=request.user, username=request.user.username, action='update',
            description='LDAP connection test: ' + ('succeeded' if result['ok'] else 'failed'),
            ip_address=get_client_ip(request),
        )
    except Exception:
        pass
    return JsonResponse(result)


@login_required
@user_passes_test(is_superuser)
def system_status(request):
    """System status and health check page."""
    from config.version import get_full_version
    from core.models import ScheduledTask

    # System information
    system_info = {
        'os': platform.system(),
        'os_version': platform.release(),
        'platform': platform.platform(),
        'python_version': sys.version.split()[0],
        'django_version': django.get_version(),
        'clientst0r_version': get_full_version(),
        'hostname': platform.node(),
    }

    # Database information
    db_info = {'connected': False, 'engine': 'unknown', 'version': 'unknown', 'size_mb': 0}
    try:
        db_engine = connection.settings_dict['ENGINE']
        db_info['engine'] = db_engine.split('.')[-1]

        # Test connection with simple query
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            # If we got here without exception, connection works
            db_info['connected'] = True

            # Get database version based on engine
            if 'mysql' in db_engine:
                cursor.execute("SELECT VERSION()")
                db_info['version'] = cursor.fetchone()[0]

                # Get database size for MySQL
                cursor.execute("SELECT SUM(data_length + index_length) / 1024 / 1024 AS size_mb FROM information_schema.tables WHERE table_schema = DATABASE()")
                size_result = cursor.fetchone()
                db_info['size_mb'] = round(size_result[0], 2) if size_result[0] else 0
            elif 'postgresql' in db_engine:
                cursor.execute("SELECT version()")
                db_info['version'] = cursor.fetchone()[0].split(',')[0]

                # Get database size for PostgreSQL
                cursor.execute("SELECT pg_database_size(current_database()) / 1024.0 / 1024.0")
                db_info['size_mb'] = round(cursor.fetchone()[0], 2)
            elif 'sqlite' in db_engine:
                cursor.execute("SELECT sqlite_version()")
                db_info['version'] = f"SQLite {cursor.fetchone()[0]}"

                # Get database size for SQLite
                db_path = connection.settings_dict['NAME']
                if os.path.exists(db_path):
                    db_info['size_mb'] = round(os.path.getsize(db_path) / 1024 / 1024, 2)
                else:
                    db_info['size_mb'] = 0
            else:
                db_info['version'] = 'Unknown'
                db_info['size_mb'] = 0
    except Exception as e:
        db_info['connected'] = False
        db_info['error'] = str(e)

    # Debug logging
    logger.info(f"DATABASE STATUS CHECK: connected={db_info.get('connected')}, type={type(db_info.get('connected'))}, dict={db_info}")

    # Disk space
    disk_usage = {}
    try:
        usage = shutil.disk_usage('/')
        disk_usage['total_gb'] = round(usage.total / (1024**3), 2)
        disk_usage['used_gb'] = round(usage.used / (1024**3), 2)
        disk_usage['free_gb'] = round(usage.free / (1024**3), 2)
        disk_usage['percent'] = round((usage.used / usage.total) * 100, 1)
    except Exception as e:
        disk_usage['error'] = str(e)

    # Memory information
    memory_info = {}
    try:
        mem = psutil.virtual_memory()
        memory_info['total_gb'] = round(mem.total / (1024**3), 2)
        memory_info['available_gb'] = round(mem.available / (1024**3), 2)
        memory_info['used_gb'] = round(mem.used / (1024**3), 2)
        memory_info['percent'] = mem.percent
    except Exception as e:
        memory_info['error'] = str(e)

    # CPU information
    cpu_info = {}
    try:
        cpu_info['count'] = psutil.cpu_count()
        cpu_info['percent'] = psutil.cpu_percent(interval=1)
        load_avg = os.getloadavg() if hasattr(os, 'getloadavg') else (0, 0, 0)
        cpu_info['load_1'] = round(load_avg[0], 2)
        cpu_info['load_5'] = round(load_avg[1], 2)
        cpu_info['load_15'] = round(load_avg[2], 2)
    except Exception as e:
        cpu_info['error'] = str(e)

    # Upload directory status
    upload_info = {}
    try:
        upload_root = getattr(django_settings, 'UPLOAD_ROOT', '/var/lib/itdocs/uploads')
        if os.path.exists(upload_root):
            usage = shutil.disk_usage(upload_root)
            upload_info['path'] = upload_root
            upload_info['exists'] = True
            upload_info['writable'] = os.access(upload_root, os.W_OK)
            upload_info['size_mb'] = round(sum(f.stat().st_size for f in os.scandir(upload_root) if f.is_file()) / (1024**2), 2)
        else:
            upload_info['exists'] = False
            upload_info['path'] = upload_root
    except Exception as e:
        upload_info['error'] = str(e)

    # Scheduled tasks status: the state comes from each task's recorded
    # runs (core.component_health.task_state), never from "enabled".
    from core import component_health
    now = timezone.now()
    tasks_status = []
    for task in ScheduledTask.objects.all():
        state, detail = component_health.task_state(task, now)
        label, tone = component_health.STATE_LABELS[state]
        tasks_status.append({
            'name': task.get_task_type_display(),
            'enabled': task.enabled,
            'last_run': task.last_run_at,
            'next_run': task.next_run_at,
            'status': task.last_status,
            'state': state,
            'state_label': label,
            'state_tone': tone,
            'state_detail': detail,
        })

    # Components: a state only from evidence (a check made now or a recorded
    # result inside its freshness window); see core.component_health.
    components = component_health.collect(db_info, now)

    # Calculate projected capacity
    capacity = {}
    try:
        from core.models import Organization
        from django.contrib.auth import get_user_model
        from vault.models import Password
        from assets.models import Asset
        from docs.models import Document

        User = get_user_model()

        # Current usage counts
        capacity['organizations'] = Organization.objects.count()
        capacity['users'] = User.objects.count()
        capacity['passwords'] = Password.objects.count()
        capacity['assets'] = Asset.objects.count()
        capacity['documents'] = Document.objects.count()

        # Resource-based capacity estimates
        # These are conservative estimates based on typical usage patterns

        # Memory-based capacity (assume 50MB per active user session)
        if memory_info.get('available_gb'):
            capacity['estimated_concurrent_users'] = int(memory_info['available_gb'] * 1024 / 50)
        else:
            capacity['estimated_concurrent_users'] = 0

        # Database size-based capacity (warn at 80% of typical limits)
        if db_info.get('size_mb'):
            db_size_gb = db_info['size_mb'] / 1024
            # SQLite: warn at 140GB (max 2TB theoretical)
            # MySQL/PostgreSQL: warn at 800GB (typical deployment)
            if 'sqlite' in db_info.get('engine', ''):
                max_recommended_gb = 140
            else:
                max_recommended_gb = 800

            capacity['db_size_gb'] = round(db_size_gb, 2)
            capacity['db_max_recommended_gb'] = max_recommended_gb
            capacity['db_percent_used'] = round((db_size_gb / max_recommended_gb) * 100, 1)
        else:
            capacity['db_size_gb'] = 0
            capacity['db_percent_used'] = 0

        # CPU-based capacity (estimate users per core)
        if cpu_info.get('count'):
            # Assume 10 concurrent users per CPU core at normal load
            users_per_core = 10
            capacity['estimated_users_per_core'] = users_per_core
            capacity['max_recommended_users'] = cpu_info['count'] * users_per_core

        # Disk space-based capacity
        if disk_usage.get('free_gb'):
            # Estimate file uploads: average 100MB per organization
            capacity['estimated_orgs_disk_capacity'] = int(disk_usage['free_gb'] * 1024 / 100)

        # Overall capacity score (0-100)
        # Weight different factors
        scores = []

        # CPU score (load average vs cores)
        if cpu_info.get('load_5') is not None and cpu_info.get('count'):
            cpu_score = max(0, 100 - (cpu_info['load_5'] / cpu_info['count'] * 50))
            scores.append(('cpu', cpu_score))

        # Memory score
        if memory_info.get('percent') is not None:
            memory_score = 100 - memory_info['percent']
            scores.append(('memory', memory_score))

        # Disk score
        if disk_usage.get('percent') is not None:
            disk_score = 100 - disk_usage['percent']
            scores.append(('disk', disk_score))

        # Database score
        if capacity.get('db_percent_used') is not None:
            db_score = 100 - capacity['db_percent_used']
            scores.append(('database', db_score))

        # Calculate weighted average
        if scores:
            total_score = sum(score for _, score in scores)
            capacity['overall_score'] = round(total_score / len(scores), 1)
            capacity['score_breakdown'] = scores

            # Capacity status
            if capacity['overall_score'] >= 70:
                capacity['status'] = 'healthy'
                capacity['status_text'] = 'System has ample capacity'
            elif capacity['overall_score'] >= 50:
                capacity['status'] = 'moderate'
                capacity['status_text'] = 'System capacity is adequate'
            elif capacity['overall_score'] >= 30:
                capacity['status'] = 'limited'
                capacity['status_text'] = 'System capacity is limited'
            else:
                capacity['status'] = 'critical'
                capacity['status_text'] = 'System capacity is critical'
        else:
            capacity['overall_score'] = 0
            capacity['status'] = 'unknown'
            capacity['status_text'] = 'Unable to calculate capacity'

    except Exception as e:
        capacity['error'] = str(e)

    # Final debug log before rendering
    logger.info(f"RENDERING TEMPLATE: db_info['connected']={db_info.get('connected')}")

    # Force boolean conversion and add as separate variable for template debugging
    db_connected = bool(db_info.get('connected', False))
    logger.info(f"DB CONNECTED BOOL: {db_connected}, type={type(db_connected)}")

    return render(request, 'core/system_status.html', {
        'system_info': system_info,
        'db_info': db_info,
        'db_connected': db_connected,  # Add explicit boolean
        'disk_usage': disk_usage,
        'memory_info': memory_info,
        'cpu_info': cpu_info,
        'upload_info': upload_info,
        'tasks_status': tasks_status,
        'components': components,
        'capacity': capacity,
        'current_tab': 'system_status',
    })


# Bounds for Maintenance → Clean Up Audit Logs (entries older than N days).
AUDIT_PURGE_MIN_DAYS = 30
AUDIT_PURGE_MAX_DAYS = 3650


@login_required
@user_passes_test(is_superuser)
def maintenance(request):
    """System maintenance page - database cleanup, cache management, etc."""
    from audit.models import AuditLog
    from core.models import Organization
    from django.contrib.auth.models import User
    from django.contrib.sessions.models import Session

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'clear_expired_sessions':
            # Clear expired sessions
            Session.objects.filter(expire_date__lt=timezone.now()).delete()
            messages.success(request, 'Expired sessions cleared successfully.')

        elif action == 'cleanup_audit_logs':
            # Clean up audit logs older than specified days. The age comes
            # from the POST, so it is bounded here, not just by the form's
            # choices: 0 or a negative number would erase the whole trail
            # (v3.17.660).
            try:
                days = int(request.POST.get('days', 90))
            except (TypeError, ValueError):
                days = None
            if days is None or not AUDIT_PURGE_MIN_DAYS <= days <= AUDIT_PURGE_MAX_DAYS:
                messages.error(request, f'Audit logs can only be cleaned up when older than '
                                        f'{AUDIT_PURGE_MIN_DAYS} to {AUDIT_PURGE_MAX_DAYS} days. Nothing was deleted.')
                return redirect('core:maintenance')
            # Deleting audit entries is a protected change (94.2): this only
            # requests it. A different approver re-authenticates and approves
            # it under Settings -> Security -> Technician Access, and the
            # clean-up then runs through the tamper-evident chain (SR-07):
            # archived first, only the start of the chain, never while the
            # chain does not verify.
            from tech_access import services as access_services
            try:
                change = access_services.propose_audit_prune(request.user, days, request)
            except ValueError as e:
                messages.error(request, str(e))
                return redirect('core:maintenance')
            messages.warning(request, f'Clean-up request #{change.pk} created; nothing is deleted yet. Confirm it '
                                      'with your password under Settings → Security → Technician Access, then a '
                                      'different administrator approves it there.')

        elif action == 'optimize_database':
            # Optimize database tables
            try:
                db_vendor = connection.vendor
                with connection.cursor() as cursor:
                    # Get table names based on database type
                    if db_vendor in ('mysql', 'mariadb'):
                        cursor.execute("SHOW TABLES")
                        tables = [row[0] for row in cursor.fetchall()]
                        # Optimize each table with validation
                        for table in tables:
                            # FIX: Validate table name is alphanumeric + underscore only
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"OPTIMIZE TABLE {quoted_table}")
                        messages.success(request, f'Optimized {len(tables)} database tables successfully.')
                    elif db_vendor == 'sqlite':
                        # SQLite uses VACUUM for optimization
                        cursor.execute("VACUUM")
                        messages.success(request, 'Database optimized successfully (VACUUM completed).')
                    elif db_vendor == 'postgresql':
                        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                        tables = [row[0] for row in cursor.fetchall()]
                        # PostgreSQL VACUUM with validation
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"VACUUM {quoted_table}")
                        messages.success(request, f'Optimized {len(tables)} database tables successfully.')
                    else:
                        messages.warning(request, f'Database optimization not supported for {db_vendor}.')
            except Exception as e:
                messages.error(request, f'Database optimization failed: {e}')

        elif action == 'vacuum_database':
            # Analyze tables for query optimization
            try:
                db_vendor = connection.vendor
                with connection.cursor() as cursor:
                    # Get table names and analyze based on database type
                    if db_vendor in ('mysql', 'mariadb'):
                        cursor.execute("SHOW TABLES")
                        tables = [row[0] for row in cursor.fetchall()]
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE TABLE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    elif db_vendor == 'sqlite':
                        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                        tables = [row[0] for row in cursor.fetchall()]
                        # SQLite ANALYZE with validation
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    elif db_vendor == 'postgresql':
                        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                        tables = [row[0] for row in cursor.fetchall()]
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    else:
                        messages.warning(request, f'Database analysis not supported for {db_vendor}.')
            except Exception as e:
                messages.error(request, f'Database analysis failed: {e}')

        return redirect('core:maintenance')

    # Gather statistics
    stats = {
        'total_users': User.objects.count(),
        'active_users': User.objects.filter(is_active=True).count(),
        'total_orgs': Organization.objects.count(),
        'active_orgs': Organization.objects.filter(is_active=True).count(),
        'audit_logs_count': AuditLog.objects.count(),
        'audit_logs_30d': AuditLog.objects.filter(timestamp__gte=timezone.now() - timedelta(days=30)).count(),
        'audit_logs_90d': AuditLog.objects.filter(timestamp__gte=timezone.now() - timedelta(days=90)).count(),
        'audit_logs_older_90d': AuditLog.objects.filter(timestamp__lt=timezone.now() - timedelta(days=90)).count(),
        'active_sessions': Session.objects.filter(expire_date__gte=timezone.now()).count(),
        'expired_sessions': Session.objects.filter(expire_date__lt=timezone.now()).count(),
    }

    # Database table sizes
    table_sizes = []
    try:
        db_engine = connection.settings_dict['ENGINE']

        if 'mysql' in db_engine:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT table_name,
                           ROUND((data_length + index_length) / 1024 / 1024, 2) AS size_mb,
                           table_rows
                    FROM information_schema.tables
                    WHERE table_schema = DATABASE()
                    ORDER BY (data_length + index_length) DESC
                    LIMIT 20
                """)
                for row in cursor.fetchall():
                    table_sizes.append({
                        'name': row[0],
                        'size_mb': row[1],
                        'rows': row[2],
                    })
        elif 'postgresql' in db_engine:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT tablename,
                           ROUND(pg_total_relation_size(schemaname||'.'||tablename) / 1024.0 / 1024.0, 2) AS size_mb,
                           NULL as rows
                    FROM pg_tables
                    WHERE schemaname = 'public'
                    ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
                    LIMIT 20
                """)
                for row in cursor.fetchall():
                    table_sizes.append({
                        'name': row[0],
                        'size_mb': row[1],
                        'rows': row[2],
                    })
        elif 'sqlite' in db_engine:
            # For SQLite, get list of tables and their row counts
            with connection.cursor() as cursor:
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                tables = cursor.fetchall()

                for table_row in tables:
                    table_name = table_row[0]
                    # Skip SQLite system tables
                    if table_name.startswith('sqlite_'):
                        continue

                    try:
                        # FIX: Use quote_name for SQL injection protection
                        quoted_table = connection.ops.quote_name(table_name)
                        cursor.execute(f"SELECT COUNT(*) FROM {quoted_table}")
                        row_count = cursor.fetchone()[0]
                        table_sizes.append({
                            'name': table_name,
                            'size_mb': None,  # SQLite doesn't provide per-table sizes easily
                            'rows': row_count,
                        })
                    except Exception:
                        continue

                # Sort by row count
                table_sizes.sort(key=lambda x: x['rows'] or 0, reverse=True)
                table_sizes = table_sizes[:20]
    except Exception as e:
        messages.warning(request, f'Could not fetch table sizes: {e}')

    from tech_access.services import pending_audit_prune
    return render(request, 'core/maintenance.html', {
        'pending_audit_prune': pending_audit_prune(),
        'stats': stats,
        'table_sizes': table_sizes,
        'current_tab': 'maintenance',
    })


# Secret fields on Settings → AI & LLM: form field -> .env variable. Their
# saved values are never sent back to the browser: the page shows "A key is
# set", an empty submission keeps the saved key, and clear_<field> removes it.
AI_SECRET_FIELDS = {
    'anthropic_api_key': 'ANTHROPIC_API_KEY',
    'moonshot_api_key': 'MOONSHOT_API_KEY',
    'minimax_api_key': 'MINIMAX_API_KEY',
    'minimax_coding_api_key': 'MINIMAX_CODING_API_KEY',
    'openai_api_key': 'OPENAI_API_KEY',
    'google_maps_api_key': 'GOOGLE_MAPS_API_KEY',
    'regrid_api_key': 'REGRID_API_KEY',
    'attom_api_key': 'ATTOM_API_KEY',
}

# Provider name used by the page's Test buttons -> .env variable of its key.
_LLM_PROVIDER_KEY_ENV = {
    'anthropic': 'ANTHROPIC_API_KEY',
    'moonshot': 'MOONSHOT_API_KEY',
    'minimax': 'MINIMAX_API_KEY',
    'minimax_coding': 'MINIMAX_CODING_API_KEY',
    'openai': 'OPENAI_API_KEY',
}


def _ai_env_path():
    from django.conf import settings as django_settings
    return django_settings.BASE_DIR / '.env'


def _read_ai_env():
    """KEY=value pairs from the app's .env file (empty when there is none)."""
    env_path = _ai_env_path()
    env_values = {}
    if env_path.exists():
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if '=' in line and not line.startswith('#'):
                    key, value = line.split('=', 1)
                    env_values[key] = value
    return env_values


def _saved_ai_key(env_name):
    """The key saved in .env, for a Test button pressed with the field left
    blank (the page never holds the saved key itself)."""
    if not env_name:
        return ''
    return _read_ai_env().get(env_name, '')


def _env_line_value(value) -> str:
    """A value that stays on its own .env line (no CR, LF or NUL)."""
    return str(value or '').replace('\r', '').replace('\n', '').replace('\x00', '')


def _write_env_lines(env_path, lines):
    """Write .env; a file created here gets mode 0600."""
    import os
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.writelines(lines)


def _submitted_ai_secret(request, field, current):
    """New value of a secret field: cleared, replaced, or kept as saved."""
    if request.POST.get(f'clear_{field}'):
        return ''
    # A line break would start a new line in .env: drop any.
    submitted = request.POST.get(field, '').replace('\r', '').replace('\n', '').strip()
    return submitted or current


def _ai_updates(request, env_values, fields):
    """The .env values to write for the submitted fields among ``fields``.

    Only a field present in the POST (or a secret's clear_ box) is written; a
    field that is not on the submitted screen keeps its saved value (113.15:
    every provider has its own screen, so one screen never resets another
    provider's key or model).
    """
    from .settings_provider_screens import AI, AI_ENV_FIELDS

    def current(field):
        env_name, default = AI_ENV_FIELDS[field]
        return env_values.get(env_name, default)

    updates = {}
    for field in fields:
        env_name, _default = AI_ENV_FIELDS[field]
        if field in AI_SECRET_FIELDS:
            if field in request.POST or request.POST.get(f'clear_{field}'):
                updates[env_name] = _submitted_ai_secret(request, field, current(field))
            continue
        if field not in request.POST:
            continue
        value = request.POST.get(field, '')
        if field == 'llm_provider':
            value = value.strip()
            if AI.get(value) is None:
                messages.error(request, 'Unknown LLM provider; the active provider was kept.')
                continue
        elif field == 'claude_model':
            value = value.strip()
            if not is_valid_claude_model(value):
                # Unknown or malformed (it is written into .env): keep what was saved.
                continue
        elif field == 'ollama_base_url':
            value = value.strip()
            if value:
                # Same outbound policy the Ollama calls use (117.94); a refused
                # address keeps what was saved.
                from docs.services.llm_providers import validate_ollama_url
                from core.safe_http import UnsafeURLError
                try:
                    validate_ollama_url(value)
                except UnsafeURLError:
                    messages.warning(request, 'That Ollama address is not allowed; the saved address was kept.')
                    continue
        elif field in ('minimax_group_id', 'ollama_model'):
            value = value.strip()
        updates[env_name] = value
    return updates


def _write_ai_env(request, updates):
    """Write ``updates`` into .env and reload the application."""
    import os

    env_path = _ai_env_path()
    lines = []
    if env_path.exists():
        with open(env_path, 'r') as f:
            lines = f.readlines()

    for key, value in updates.items():
        # One line per setting: a line break or NUL in any submitted value
        # (model names, URLs and IDs too, not only the secrets) would
        # start another .env line.
        value = _env_line_value(value)
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(f'{key}='):
                lines[i] = f'{key}={value}\n'
                found = True
                break
        if not found:
            lines.append(f'{key}={value}\n')

    # Write back to .env (create parent directory if needed). A new file
    # holds API keys, so it is created readable by this account only; an
    # existing file keeps the permissions it has.
    env_path.parent.mkdir(parents=True, exist_ok=True)
    _write_env_lines(env_path, lines)

    # Automatically reload Gunicorn to apply changes (using HUP signal)
    try:
        import subprocess
        import signal

        result = subprocess.run(['ps', 'aux'], capture_output=True, text=True, timeout=5)
        gunicorn_pid = None
        for line in result.stdout.split('\n'):
            if 'gunicorn' in line and 'master' in line:
                parts = line.split()
                if len(parts) > 1:
                    gunicorn_pid = int(parts[1])
                    break

        if gunicorn_pid:
            # Send HUP signal to reload workers (doesn't require sudo)
            os.kill(gunicorn_pid, signal.SIGHUP)
            messages.success(request, 'AI settings updated successfully. Application reloaded automatically.')
        else:
            messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                      'Please refresh the page if needed.')

    except PermissionError:
        # If we don't have permission to send signal, try systemctl restart with sudo
        try:
            result = subprocess.run(
                # v3.17.518: needs the .service suffix — sudoers matches
                # arguments literally, so the bare unit name could never
                # match a scoped NOPASSWD rule.
                ['sudo', 'systemctl', 'restart', 'clientst0r-gunicorn.service'],
                capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                messages.success(request, 'AI settings updated successfully. Application restarted automatically.')
            else:
                messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                          'Please refresh the page if needed.')
        except Exception:
            messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                      'Please refresh the page if needed.')

    except Exception:
        messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                  'Please refresh the page if needed.')


def _ai_page_context(env_values):
    """What both AI pages show: whether each key is set (never the key) and the saved models."""
    from .settings_provider_screens import AI, AI_ENV_FIELDS

    def cur(field):
        env_name, default = AI_ENV_FIELDS[field]
        return env_values.get(env_name, default)

    key_set = {field: bool(env_values.get(env_name, '').strip())
               for field, env_name in AI_SECRET_FIELDS.items()}
    active = cur('llm_provider')
    tiles = []
    for spec in AI.available:
        configured = all(key_set.get(f) if f in AI_SECRET_FIELDS else bool(str(cur(f)).strip())
                         for f in spec.required)
        tiles.append({'spec': spec, 'url': AI.new_url_for(spec), 'configured': configured,
                      'active': spec.key == active, 'status': ''})
    current_claude_model = cur('claude_model')
    return {
        'category': AI,
        'setting_tiles': tiles,
        'llm_providers': AI.available,
        'current_llm_provider': active,
        'key_set': key_set,
        'current_claude_model': current_claude_model,
        'current_claude_models': CURRENT_CLAUDE_MODELS,
        'previous_claude_models': PREVIOUS_CLAUDE_MODELS,
        'claude_model_listed': current_claude_model in CLAUDE_MODEL_IDS,
        'current_moonshot_model': cur('moonshot_model'),
        'current_minimax_group_id': cur('minimax_group_id'),
        'current_minimax_model': cur('minimax_model'),
        'current_minimax_coding_model': cur('minimax_coding_model'),
        'current_openai_model': cur('openai_model'),
        'current_ollama_url': cur('ollama_base_url'),
        'current_ollama_model': cur('ollama_model'),
        'current_tab': 'ai',
    }


@login_required
@user_passes_test(is_superuser)
def settings_ai(request):
    """AI and LLM settings: the active provider, a tile per LLM provider and
    the mapping / property-data keys. Each provider's key and model are on its
    own screen (settings_ai_provider, 113.15)."""
    from .settings_provider_screens import AI_ENV_FIELDS

    env_values = _read_ai_env()
    if request.method == 'POST':
        # Every known field is accepted here (older forms and scripts post
        # the whole set); only the submitted ones are written.
        updates = _ai_updates(request, env_values, tuple(AI_ENV_FIELDS))
        if updates:
            _write_ai_env(request, updates)
        return redirect('core:settings_ai')

    return render(request, 'core/settings_ai.html', _ai_page_context(env_values))


@login_required
@user_passes_test(is_superuser)
def settings_ai_provider(request, provider):
    """One LLM provider's screen: only its key, model and help (113.15)."""
    from django.http import Http404
    from .settings_provider_screens import AI, AI_ENV_FIELDS

    spec = AI.get(provider)
    if spec is None:
        raise Http404('Unknown LLM provider')
    env_values = _read_ai_env()
    if request.method == 'POST':
        updates = _ai_updates(request, env_values, spec.fields)
        make_active = request.POST.get('make_active') == 'on'
        if make_active:
            # A provider becomes active only with what it needs to answer.
            merged = {f: updates.get(AI_ENV_FIELDS[f][0], env_values.get(AI_ENV_FIELDS[f][0], ''))
                      for f in spec.required}
            missing = [spec.labels.get(f, f) for f, v in merged.items() if not str(v).strip()]
            if missing:
                messages.error(request, f'{spec.label} was not made the active provider: '
                                        f'{", ".join(missing)} missing.')
            else:
                updates['LLM_PROVIDER'] = spec.key
        if updates:
            _write_ai_env(request, updates)
        return redirect('core:settings_ai_provider', provider=spec.slug)

    ctx = _ai_page_context(env_values)
    ctx.update(AI.screen_context(spec, heading=spec.label))
    return render(request, 'core/settings_ai.html', ctx)


@login_required
@user_passes_test(is_superuser)
@require_POST
def test_llm_connection(request):
    """Test LLM provider API connection."""
    from django.http import JsonResponse
    from docs.services.llm_providers import get_llm_provider
    import json

    try:
        data = json.loads(request.body)
        provider_name = data.get('provider', '').strip().lower()
        if not str(data.get('api_key') or '').strip():
            # The page never holds the saved key: test the saved one.
            data['api_key'] = _saved_ai_key(_LLM_PROVIDER_KEY_ENV.get(provider_name))

        if not provider_name:
            return JsonResponse({
                'success': False,
                'error': 'Provider name is required'
            }, status=400)

        # Build provider kwargs based on provider type
        provider_kwargs = {}

        if provider_name == 'anthropic':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'claude-sonnet-4-5-20250929')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'Anthropic API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'moonshot':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'moonshot-v1-8k')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'Moonshot API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'minimax':
            api_key = data.get('api_key', '').strip()
            group_id = data.get('group_id', '').strip()
            model = data.get('model', 'abab6.5-chat')
            if not api_key or not group_id:
                return JsonResponse({
                    'success': False,
                    'error': 'MiniMax requires both API key and Group ID'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'group_id': group_id, 'model': model}

        elif provider_name == 'minimax_coding':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'MiniMax-M2.5')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'MiniMax Coding API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'openai':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'gpt-4o')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'OpenAI API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'ollama':
            base_url = data.get('base_url', 'http://localhost:11434').strip()
            model = data.get('model', 'llama3.2').strip()
            provider_kwargs = {'base_url': base_url, 'model': model}

        else:
            return JsonResponse({
                'success': False,
                'error': f'Unknown provider: {provider_name}'
            }, status=400)

        # Get provider instance
        provider = get_llm_provider(provider_name, **provider_kwargs)
        if not provider:
            return JsonResponse({
                'success': False,
                'error': f'Failed to initialize provider: {provider_name}'
            }, status=500)

        # Test connection
        result = provider.test_connection()
        return JsonResponse(result)

    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'error': 'Invalid JSON in request body'
        }, status=400)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'LLM connection test failed', log=logger)
        }, status=500)


@login_required
@user_passes_test(is_superuser)
def settings_snyk(request):
    """Snyk security scanning settings."""
    from .models import SnykScan
    from django.db.models import Sum, Count, Q

    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        # Snyk Settings
        settings.snyk_enabled = request.POST.get('snyk_enabled') == 'on'

        # Only update API token if provided
        snyk_token = request.POST.get('snyk_api_token', '').strip()
        if snyk_token:
            settings.snyk_api_token = snyk_token

        settings.snyk_org_id = request.POST.get('snyk_org_id', '').strip()
        settings.snyk_severity_threshold = request.POST.get('snyk_severity_threshold', 'high')
        settings.snyk_scan_frequency = request.POST.get('snyk_scan_frequency', 'daily')

        # Snyk Product Selection
        settings.snyk_test_open_source = request.POST.get('snyk_test_open_source') == 'on'
        settings.snyk_test_code = request.POST.get('snyk_test_code') == 'on'
        settings.snyk_test_container = request.POST.get('snyk_test_container') == 'on'
        settings.snyk_test_iac = request.POST.get('snyk_test_iac') == 'on'

        settings.updated_by = request.user
        settings.save()

        messages.success(request, 'Snyk security settings updated successfully.')
        return redirect('core:settings_snyk')

    # Check if API token is configured
    has_token = bool(settings.snyk_api_token)

    # Get latest scan and vulnerability statistics (fast query)
    latest_scan = SnykScan.objects.filter(
        status__in=['completed', 'failed', 'timeout']
    ).order_by('-started_at').first()

    vuln_stats = {
        'total': 0,
        'critical': 0,
        'high': 0,
        'medium': 0,
        'low': 0,
        'last_scan': None,
        'duration': 0,
        'status': 'Never Run',
        'trend': 'Stable'
    }

    if latest_scan:
        vuln_stats['total'] = latest_scan.total_vulnerabilities or 0
        vuln_stats['critical'] = latest_scan.critical_count or 0
        vuln_stats['high'] = latest_scan.high_count or 0
        vuln_stats['medium'] = latest_scan.medium_count or 0
        vuln_stats['low'] = latest_scan.low_count or 0
        vuln_stats['last_scan'] = latest_scan.started_at
        vuln_stats['status'] = latest_scan.status.title()

        # Calculate duration
        if latest_scan.duration_seconds:
            vuln_stats['duration'] = latest_scan.duration_seconds
        elif latest_scan.started_at and latest_scan.completed_at:
            duration = (latest_scan.completed_at - latest_scan.started_at).total_seconds()
            vuln_stats['duration'] = int(duration)

        # Calculate trend vs previous scan
        previous_scan = SnykScan.objects.filter(
            status='completed',
            started_at__lt=latest_scan.started_at
        ).order_by('-started_at').first()

        if previous_scan:
            prev_total = previous_scan.total_vulnerabilities or 0
            curr_total = latest_scan.total_vulnerabilities or 0
            if curr_total < prev_total:
                vuln_stats['trend'] = 'Improving'
            elif curr_total > prev_total:
                vuln_stats['trend'] = 'Worsening'
            else:
                vuln_stats['trend'] = 'Stable'

    return render(request, 'core/settings_snyk.html', {
        'settings': settings,
        'current_tab': 'snyk',
        'has_token': has_token,
        'vuln_stats': vuln_stats,
        'snyk_cli_update_available': settings.snyk_cli_update_available,
    })


@login_required
@user_passes_test(is_superuser)
@require_POST
def check_snyk_version(request):
    """Run a fresh Snyk CLI version check, store it, and return it as JSON.

    The same check runs daily from the scheduler (core.snyk_cli); the settings
    page shows the stored result on load, so this is only the "check now"
    button.
    """
    from django.http import JsonResponse
    from core import snyk_cli

    settings = SystemSetting.get_settings()
    result = snyk_cli.check_versions(settings=settings)
    checked_at = result['checked_at']
    return JsonResponse({
        'success': True,
        'current_version': result['installed_version'],
        'latest_version': result['latest_version'] or settings.snyk_cli_latest_version or None,
        'update_available': settings.snyk_cli_update_available,
        'snyk_path': result['snyk_path'],
        'npm_path': result['npm_path'],
        'checked_at': timezone.localtime(checked_at).strftime('%Y-%m-%d %H:%M') if checked_at else None,
        'error': result['error'],
    })


@login_required
@user_passes_test(is_superuser)
@require_POST
def upgrade_snyk_cli(request):
    """Install the Snyk CLI version the last check found.

    Installs `snyk@<version>` for exactly the version shown on the page (never
    `@latest`), after checking it is a plain MAJOR.MINOR.PATCH string. Nothing
    installs automatically; this is the only upgrade path.
    """
    from django.http import JsonResponse
    import subprocess
    from core import snyk_cli

    settings = SystemSetting.get_settings()
    target = settings.snyk_cli_latest_version
    if not target:
        return JsonResponse({
            'success': False,
            'message': 'No Snyk CLI version to install yet. Click "Check for Updates" first.',
        })
    if not snyk_cli.is_valid_version(target):
        return JsonResponse({
            'success': False,
            'message': 'The stored Snyk CLI version is not a valid version number. '
                       'Click "Check for Updates" again.',
        }, status=400)

    try:
        npm_path = snyk_cli.find_command('npm')
        if not npm_path:
            return JsonResponse({
                'success': False,
                'message': 'npm command not found. Please ensure Node.js and npm are installed.'
            })

        result = subprocess.run(
            [npm_path, 'install', '-g', f'snyk@{target}'],
            capture_output=True,
            text=True,
            timeout=120,  # 2 minute timeout
            env=snyk_cli.command_env(npm_path),
        )

        if result.returncode == 0:
            # Refresh the stored versions so the page and the daily alert see
            # the new install.
            check = snyk_cli.check_versions(settings=settings)
            return JsonResponse({
                'success': True,
                'message': 'Snyk CLI upgraded successfully',
                'new_version': check['installed_version'] or target,
                'output': result.stdout + result.stderr
            })
        return JsonResponse({
            'success': False,
            'message': 'Failed to upgrade Snyk CLI',
            'output': result.stdout + result.stderr
        })

    except subprocess.TimeoutExpired:
        return JsonResponse({
            'success': False,
            'message': 'Upgrade timed out after 2 minutes'
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'The operation failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
@require_POST
def install_nodejs_npm(request):
    """Install Node.js, npm, and Snyk CLI via nvm in one step."""
    from django.http import JsonResponse
    import subprocess
    import os

    try:
        # Set up environment with system paths for utilities (curl, tar, gzip, etc.)
        env = os.environ.copy()
        system_paths = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
        env['PATH'] = system_paths
        env['HOME'] = get_project_home()

        # Check if nvm is installed
        nvm_dir = f'{get_project_home()}/.nvm'

        if not os.path.exists(nvm_dir):
            # Install nvm first
            install_nvm_script = """
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.39.7/install.sh | /bin/bash
"""
            result = subprocess.run(
                ['/bin/bash', '-c', install_nvm_script],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=get_project_home(),
                env=env
            )

            if result.returncode != 0:
                return JsonResponse({
                    'success': False,
                    'message': 'Failed to install nvm',
                    'output': result.stdout + result.stderr
                })

        # Install Node.js LTS via nvm AND Snyk CLI in one go
        install_script = """
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"
nvm install --lts
nvm use --lts
npm install -g npm@latest
npm install -g snyk
"""

        result = subprocess.run(
            ['/bin/bash', '-c', install_script],
            capture_output=True,
            text=True,
            timeout=300,  # 5 minutes
            cwd=get_project_home(),
            env=env
        )

        if result.returncode == 0:
            return JsonResponse({
                'success': True,
                'message': 'Node.js, npm, and Snyk CLI installed successfully',
                'output': result.stdout + result.stderr
            })
        else:
            return JsonResponse({
                'success': False,
                'message': 'Failed to install Node.js and Snyk CLI',
                'output': result.stdout + result.stderr
            })

    except subprocess.TimeoutExpired:
        return JsonResponse({
            'success': False,
            'message': 'Installation timed out after 5 minutes'
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'The operation failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def test_snyk_connection(request):
    """Test Snyk API connection."""
    import requests
    from django.http import JsonResponse

    settings = SystemSetting.get_settings()

    if not settings.snyk_api_token:
        return JsonResponse({
            'success': False,
            'message': 'No Snyk API token configured'
        })

    try:
        # Test the Snyk API with the v1 user endpoint
        headers = {
            'Authorization': f'token {settings.snyk_api_token}',
        }

        response = requests.get(
            'https://api.snyk.io/v1/user/me',
            headers=headers,
            timeout=10
        )

        if response.status_code == 200:
            data = response.json()
            return JsonResponse({
                'success': True,
                'message': 'Connection successful!',
                'user': data.get('username', 'Unknown')
            })
        elif response.status_code == 401:
            return JsonResponse({
                'success': False,
                'message': 'Invalid API token - authentication failed'
            })
        else:
            return JsonResponse({
                'success': False,
                'message': f'API returned error: {response.status_code}'
            })

    except requests.exceptions.Timeout:
        return JsonResponse({
            'success': False,
            'message': 'Connection timeout - unable to reach Snyk API'
        })
    except requests.exceptions.RequestException as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Could not reach the Snyk API', log=logger)
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Unexpected error', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def snyk_scans(request):
    """List all Snyk scans."""
    from core.models import SnykScan
    
    scans = SnykScan.objects.all()[:50]  # Latest 50 scans
    
    # Get latest scan for dashboard
    latest_scan = scans.first() if scans else None
    
    return render(request, 'core/snyk_scans.html', {
        'scans': scans,
        'latest_scan': latest_scan,
        'current_tab': 'snyk',
    })


@login_required
@user_passes_test(is_superuser)
def snyk_scan_detail(request, scan_id):
    """View details of a specific Snyk scan."""
    from core.models import SnykScan
    from django.shortcuts import get_object_or_404

    scan = get_object_or_404(SnykScan, id=scan_id)

    # Parse vulnerabilities for display
    vulnerabilities = scan.vulnerabilities.get('vulnerabilities', [])

    # Check if there are any fixable vulnerabilities
    has_fixable_vulns = any(
        vuln.get('fixedIn') or vuln.get('upgradePath')
        for vuln in vulnerabilities
    )

    return render(request, 'core/snyk_scan_detail.html', {
        'scan': scan,
        'vulnerabilities': vulnerabilities,
        'has_fixable_vulns': has_fixable_vulns,
        'current_tab': 'snyk',
    })


@login_required
@user_passes_test(is_superuser)
def run_snyk_scan(request):
    """Trigger a manual Snyk scan."""
    from django.http import JsonResponse
    from django.core.management import call_command
    import threading
    import uuid

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    settings = SystemSetting.get_settings()

    if not settings.snyk_enabled:
        return JsonResponse({
            'success': False,
            'message': 'Snyk scanning is not enabled'
        })

    if not settings.snyk_api_token:
        return JsonResponse({
            'success': False,
            'message': 'Snyk API token is not configured'
        })

    # Get scan type from query parameter (default to open_source)
    scan_type = request.GET.get('scan_type', 'open_source')

    # Validate scan type
    valid_scan_types = ['open_source', 'code', 'container', 'iac']
    if scan_type not in valid_scan_types:
        return JsonResponse({
            'success': False,
            'message': f'Invalid scan type: {scan_type}'
        })

    # Generate scan ID
    scan_id = f"manual-{uuid.uuid4().hex[:8]}"

    # Run scan in background thread
    def run_scan():
        try:
            call_command('run_snyk_scan', scan_id=scan_id, user_id=request.user.id, scan_type=scan_type)
        except Exception as e:
            print(f"Scan error: {e}")

    thread = threading.Thread(target=run_scan)
    thread.daemon = True
    thread.start()
    
    return JsonResponse({
        'success': True,
        'message': 'Scan started successfully',
        'scan_id': scan_id
    })


@login_required
@user_passes_test(is_superuser)
def snyk_scan_status(request, scan_id):
    """Get status of a running scan."""
    from django.http import JsonResponse
    from core.models import SnykScan
    
    try:
        scan = SnykScan.objects.get(scan_id=scan_id)
        return JsonResponse({
            'success': True,
            'status': scan.status,
            'total_vulnerabilities': scan.total_vulnerabilities,
            'critical_count': scan.critical_count,
            'high_count': scan.high_count,
            'medium_count': scan.medium_count,
            'low_count': scan.low_count,
            'completed': scan.status in ['completed', 'failed', 'cancelled', 'timeout'],
            'error_message': scan.error_message if scan.status in ['failed', 'timeout'] else None,
        })
    except SnykScan.DoesNotExist:
        return JsonResponse({
            'success': False,
            'message': 'Scan not found'
        })


@login_required
@user_passes_test(is_superuser)
def run_full_scan(request):
    """
    Trigger a full security scan: Snyk open_source + code + iac, plus OS package scan.
    All four run concurrently in background threads.
    Returns a JSON envelope with IDs to poll via full_scan_status.
    """
    from django.http import JsonResponse
    from django.core.management import call_command
    import threading
    import uuid
    import io

    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)

    settings = SystemSetting.get_settings()

    # Build list of Snyk scan types to run (only if Snyk is enabled + configured)
    snyk_scan_types = []
    if settings.snyk_enabled and settings.snyk_api_token:
        snyk_scan_types = ['open_source', 'code', 'iac']

    # Generate IDs
    scan_ids = {st: f'full-{st}-{uuid.uuid4().hex[:8]}' for st in snyk_scan_types}
    pkg_scan_id = f'pkg-{uuid.uuid4().hex[:8]}'

    # ── Snyk scans ────────────────────────────────────────────────────────────
    def run_snyk(scan_type, sid):
        try:
            call_command('run_snyk_scan', scan_id=sid,
                         user_id=request.user.id, scan_type=scan_type)
        except Exception as e:
            logger.error(f'[full_scan] Snyk {scan_type} failed: {e}')

    for st, sid in scan_ids.items():
        t = threading.Thread(target=run_snyk, args=(st, sid), daemon=True)
        t.start()

    # ── OS package scan ────────────────────────────────────────────────────────
    def run_pkg():
        try:
            out = io.StringIO()
            call_command('scan_system_packages', save=True, stdout=out)
        except Exception as e:
            logger.error(f'[full_scan] OS package scan failed: {e}')

    threading.Thread(target=run_pkg, daemon=True).start()

    return JsonResponse({
        'success': True,
        'snyk_scan_ids': scan_ids,      # {scan_type: scan_id}
        'pkg_scan_id': pkg_scan_id,
        'snyk_enabled': bool(snyk_scan_types),
    })


@login_required
@user_passes_test(is_superuser)
def full_scan_status(request):
    """
    Poll status of a full scan in progress.
    Accepts: snyk_ids=<comma-separated scan_ids>
    Returns per-scan status + latest OS package scan result.
    """
    from django.http import JsonResponse
    from core.models import SnykScan, SystemPackageScan

    scan_id_param = request.GET.get('snyk_ids', '')
    scan_ids = [s.strip() for s in scan_id_param.split(',') if s.strip()]

    snyk_results = []
    all_done = True

    for sid in scan_ids:
        try:
            scan = SnykScan.objects.get(scan_id=sid)
            done = scan.status in ('completed', 'failed', 'cancelled', 'timeout')
            if not done:
                all_done = False
            snyk_results.append({
                'scan_id': sid,
                'scan_type': scan.scan_type,
                'status': scan.status,
                'done': done,
                'total_vulnerabilities': scan.total_vulnerabilities,
                'critical_count': scan.critical_count,
                'high_count': scan.high_count,
                'medium_count': scan.medium_count,
                'low_count': scan.low_count,
                'error_message': scan.error_message if scan.status in ('failed', 'timeout') else None,
                'detail_url': f'/core/settings/snyk/scans/{scan.id}/' if done and scan.status == 'completed' else None,
            })
        except SnykScan.DoesNotExist:
            all_done = False
            snyk_results.append({
                'scan_id': sid,
                'status': 'pending',
                'done': False,
            })

    # Latest OS package scan
    latest_pkg = SystemPackageScan.objects.order_by('-scan_date').first()
    pkg_data = None
    if latest_pkg:
        pkg_data = {
            'scan_date': latest_pkg.scan_date.isoformat() if latest_pkg.scan_date else None,
            'security_updates': latest_pkg.security_updates,
            'upgradeable_packages': latest_pkg.upgradeable_packages,
            'total_packages': latest_pkg.total_packages,
        }

    return JsonResponse({
        'snyk_results': snyk_results,
        'pkg_data': pkg_data,
        'all_done': all_done,
    })


def _pip_upgrade_refusal(package, version):
    """Why a remediation install of ``package==version`` is refused, or None.

    Remediation upgrades a package this installation already has; it never
    adds a new package from the index and never downgrades one (117.14)."""
    from importlib import metadata
    from packaging.version import InvalidVersion, Version
    try:
        installed = metadata.version(package)
    except metadata.PackageNotFoundError:
        return f'{package} is not installed here; remediation only upgrades installed packages.'
    try:
        if Version(version) <= Version(installed):
            return f'{package} {version} is not newer than the installed {installed}.'
    except InvalidVersion:
        return 'Invalid version format'
    return None


def snyk_fix_index(recent=5):
    """{package name (lower case): {fix versions}} from the latest completed
    Snyk scans. The remediation views install only a version a scan reported
    as the fix for that package, never one the request names on its own."""
    from .models import SnykScan
    index = {}
    for data in SnykScan.objects.filter(status='completed').order_by('-started_at') \
            .values_list('vulnerabilities', flat=True)[:recent]:
        vulns = data.get('vulnerabilities', []) if isinstance(data, dict) else []
        for vuln in vulns:
            if not isinstance(vuln, dict):
                continue
            name = str(vuln.get('moduleName') or vuln.get('packageName') or '').lower()
            fixed = vuln.get('fixedIn') or []
            if name and isinstance(fixed, list):
                index.setdefault(name, set()).update(str(v) for v in fixed)
    return index


@login_required
@user_passes_test(is_superuser)
def apply_snyk_remediation(request):
    """Apply Snyk vulnerability remediation by upgrading a package."""
    from django.http import JsonResponse
    import subprocess
    import os
    import re

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    package = request.POST.get('package')
    version = request.POST.get('version')

    if not package or not version:
        return JsonResponse({
            'success': False,
            'message': 'Package and version are required'
        })

    # Validate package name (prevent command / option injection: no leading '-')
    if not re.match(r'^[A-Za-z0-9][A-Za-z0-9_.\-]*$', package):
        return JsonResponse({
            'success': False,
            'message': 'Invalid package name'
        })

    # Validate version (prevent command injection)
    if not re.match(r'^[A-Za-z0-9][A-Za-z0-9_.\-]*$', version):
        return JsonResponse({
            'success': False,
            'message': 'Invalid version format'
        })

    if version not in snyk_fix_index().get(package.lower(), set()):
        return JsonResponse({
            'success': False,
            'message': f'{version} is not a fix version reported for {package} by a recent Snyk scan.'
        })
    refusal = _pip_upgrade_refusal(package, version)
    if refusal:
        return JsonResponse({'success': False, 'message': refusal})

    try:
        # Get virtualenv path
        venv_path = f'{get_project_home()}/venv'
        pip_path = os.path.join(venv_path, 'bin', 'pip')

        if not os.path.exists(pip_path):
            return JsonResponse({
                'success': False,
                'message': 'Virtual environment not found'
            })

        # Run pip install with specific version
        cmd = [pip_path, 'install', f'{package}=={version}']

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,  # 2 minute timeout
            cwd=get_project_home()
        )

        # Check if successful
        if result.returncode == 0:
            return JsonResponse({
                'success': True,
                'message': f'Successfully upgraded {package} to version {version}',
                'output': result.stdout + result.stderr
            })
        else:
            return JsonResponse({
                'success': False,
                'message': f'Failed to upgrade {package}',
                'output': result.stdout + result.stderr
            })

    except subprocess.TimeoutExpired:
        return JsonResponse({
            'success': False,
            'message': 'Upgrade timed out after 2 minutes'
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'The operation failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
@require_POST
def fix_all_snyk_vulnerabilities(request):
    """Apply fixes for all fixable Snyk vulnerabilities in batch."""
    from django.http import JsonResponse
    import subprocess
    import os
    import re
    import json

    vulnerabilities_json = request.POST.get('vulnerabilities')

    if not vulnerabilities_json:
        return JsonResponse({
            'success': False,
            'message': 'No vulnerabilities provided'
        })

    try:
        vulnerabilities = json.loads(vulnerabilities_json)
    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'message': 'Invalid vulnerabilities data'
        })

    if not vulnerabilities or not isinstance(vulnerabilities, list):
        return JsonResponse({
            'success': False,
            'message': 'Vulnerabilities must be a non-empty list'
        })

    # Get virtualenv path
    venv_path = f'{get_project_home()}/venv'
    pip_path = os.path.join(venv_path, 'bin', 'pip')

    if not os.path.exists(pip_path):
        return JsonResponse({
            'success': False,
            'message': 'Virtual environment not found'
        })

    results = []
    fix_index = snyk_fix_index()

    for vuln in vulnerabilities:
        if not isinstance(vuln, dict):
            continue
        package = vuln.get('package')
        version = vuln.get('version')

        if not package or not version:
            results.append({
                'success': False,
                'package': package or 'Unknown',
                'message': 'Missing package or version'
            })
            continue

        # Validate package name (prevent command / option injection: no leading '-')
        if not re.match(r'^[A-Za-z0-9][A-Za-z0-9_.\-]*$', package):
            results.append({
                'success': False,
                'package': package,
                'message': 'Invalid package name'
            })
            continue

        # Validate version (prevent command injection)
        if not re.match(r'^[A-Za-z0-9][A-Za-z0-9_.\-]*$', version):
            results.append({
                'success': False,
                'package': package,
                'message': 'Invalid version format'
            })
            continue

        if version not in fix_index.get(package.lower(), set()):
            results.append({
                'success': False,
                'package': package,
                'message': 'Not a fix version reported by a recent Snyk scan'
            })
            continue
        refusal = _pip_upgrade_refusal(package, version)
        if refusal:
            results.append({'success': False, 'package': package, 'message': refusal})
            continue

        try:
            # Run pip install with specific version
            cmd = [pip_path, 'install', f'{package}=={version}']

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,  # 1 minute per package
                cwd=get_project_home()
            )

            # Check if successful
            if result.returncode == 0:
                results.append({
                    'success': True,
                    'package': package,
                    'message': f'Upgraded to {version}'
                })
            else:
                results.append({
                    'success': False,
                    'package': package,
                    'message': f'Failed: {result.stderr[:200]}'
                })

        except subprocess.TimeoutExpired:
            results.append({
                'success': False,
                'package': package,
                'message': 'Upgrade timed out'
            })
        except Exception as e:
            results.append({
                'success': False,
                'package': package,
                'message': public_error(e, f'Upgrade of {package} failed', log=logger)
            })

    # Count successes
    success_count = sum(1 for r in results if r['success'])

    return JsonResponse({
        'success': True,
        'message': f'Processed {len(vulnerabilities)} vulnerabilities',
        'results': results,
        'success_count': success_count,
        'total_count': len(vulnerabilities)
    })


@login_required
@user_passes_test(is_superuser)
def cancel_snyk_scan(request, scan_id):
    """Cancel a running Snyk scan."""
    from django.http import JsonResponse
    from core.models import SnykScan

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    try:
        scan = SnykScan.objects.get(scan_id=scan_id)

        if scan.status not in ['pending', 'running']:
            return JsonResponse({
                'success': False,
                'message': f'Cannot cancel scan in {scan.status} state'
            })

        # Mark scan as cancelled
        scan.cancel_requested = True
        scan.status = 'cancelled'
        scan.completed_at = timezone.now()
        scan.error_message = 'Scan cancelled by user'

        if scan.started_at:
            duration = (timezone.now() - scan.started_at).total_seconds()
            scan.duration_seconds = int(duration)

        scan.save()

        return JsonResponse({
            'success': True,
            'message': 'Scan cancelled successfully'
        })

    except SnykScan.DoesNotExist:
        return JsonResponse({
            'success': False,
            'message': 'Scan not found'
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'The operation failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def restart_application(request):
    """Restart the Gunicorn application service."""
    from django.http import JsonResponse
    import subprocess

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    try:
        # Restart Gunicorn service using sudo (full path)
        result = subprocess.run(
            ['/usr/bin/sudo', '/bin/systemctl', 'restart', 'clientst0r-gunicorn.service'],
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode == 0:
            return JsonResponse({
                'success': True,
                'message': 'Application is restarting. Please refresh the page in a few seconds.'
            })
        else:
            return JsonResponse({
                'success': False,
                'message': f'Failed to restart application: {result.stderr}'
            })

    except subprocess.TimeoutExpired:
        return JsonResponse({
            'success': False,
            'message': 'Restart command timed out'
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'The operation failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def cleanup_old_snyk_scans(request):
    """Cleanup old Snyk scans, keeping only the last 30."""
    from django.http import JsonResponse
    from core.models import SnykScan

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    try:
        # First, clean up stuck scans (mark as timeout)
        stuck_count = SnykScan.cleanup_stuck_scans(timeout_hours=2)

        # Delete scans older than 30 days
        cutoff = timezone.now() - timedelta(days=30)
        old_deleted = SnykScan.objects.filter(started_at__lt=cutoff).delete()
        old_deleted_count = old_deleted[0]

        # Also enforce a max of 30 scans by count (keep the newest)
        all_scans = SnykScan.objects.all().order_by('-completed_at', '-started_at')
        total_count = all_scans.count()
        count_deleted_count = 0
        if total_count > 30:
            scans_to_keep = list(all_scans[:30].values_list('id', flat=True))
            count_deleted = SnykScan.objects.exclude(id__in=scans_to_keep).delete()
            count_deleted_count = count_deleted[0]

        deleted_count = old_deleted_count + count_deleted_count
        remaining_count = SnykScan.objects.count()

        if deleted_count == 0 and stuck_count == 0:
            message = f'No cleanup needed. All {remaining_count} scan(s) are within the last 30 days.'
        else:
            parts = []
            if deleted_count > 0:
                parts.append(f'deleted {deleted_count} old scan(s)')
            if stuck_count > 0:
                parts.append(f'marked {stuck_count} stuck scan(s) as timed out')
            message = f'Cleanup complete: {", ".join(parts)}.'

        return JsonResponse({
            'success': True,
            'message': message,
            'deleted_count': deleted_count,
            'stuck_count': stuck_count,
            'remaining_count': remaining_count
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Cleanup failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
@ensure_csrf_cookie
def settings_kb_import(request):
    """Knowledge Base article import settings and management."""
    from docs.models import Document, DocumentCategory
    from django.core.management import call_command
    from io import StringIO

    # Get current statistics
    total_articles = Document.objects.count()
    global_articles = Document.objects.filter(organization__isnull=True).count()
    categories = DocumentCategory.objects.all().order_by('name')

    # Get category statistics
    category_stats = []
    for category in categories:
        count = Document.objects.filter(
            category=category,
            organization__isnull=True
        ).count()
        category_stats.append({
            'name': category.name,
            'count': count
        })

    context = {
        'current_tab': 'kb_import',
        'total_articles': total_articles,
        'global_articles': global_articles,
        'category_stats': category_stats,
        'categories_count': categories.count(),
    }

    return render(request, 'core/settings_kb_import.html', context)


@require_POST
@login_required
@user_passes_test(is_superuser)
def import_kb_articles(request):
    """Import KB articles from seed command."""
    from django.http import JsonResponse
    from django.core.management import call_command
    from io import StringIO
    import time

    source = request.POST.get('source', 'local')  # 'local' or 'github'
    delete_existing = request.POST.get('delete_existing') == 'true'

    try:
        # Capture command output
        out = StringIO()

        # Start time tracking
        start_time = time.time()

        if source == 'github':
            # Import from GitHub (which internally calls seed_professional_kb)
            call_command('fetch_kb_from_github', delete=delete_existing, stdout=out)
        else:
            # Import locally generated professional articles
            call_command('seed_professional_kb', stdout=out)

        # Calculate duration
        duration = time.time() - start_time

        # Get updated statistics
        from docs.models import Document
        total_articles = Document.objects.count()
        global_articles = Document.objects.filter(organization__isnull=True).count()

        return JsonResponse({
            'success': True,
            'message': f'Successfully imported KB articles from {source}',
            'output': out.getvalue(),
            'duration': round(duration, 2),
            'total_articles': total_articles,
            'global_articles': global_articles,
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Import failed', log=logger)
        })


@require_POST
@login_required
@user_passes_test(is_superuser)
def delete_global_kb_articles(request):
    """Delete all global KB articles."""
    from django.http import JsonResponse
    from docs.models import Document

    try:
        # Delete only global articles (not organization-specific ones)
        deleted_count, _ = Document.objects.filter(organization__isnull=True).delete()

        return JsonResponse({
            'success': True,
            'message': f'Deleted {deleted_count} global KB articles',
            'deleted_count': deleted_count
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Delete failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def settings_data_export(request):
    """Data export settings and options."""
    from django.db.models import Count
    from assets.models import Asset, Contact
    from docs.models import Document
    from vault.models import Password

    # These counts head a page whose button exports exactly these rows, so
    # they follow the same scope the export does: the selected organization
    # and its descendants, or the whole install in global view.
    from core.middleware import get_request_organization

    org = get_request_organization(request)

    def _count(model):
        return (model.objects.count() if org is None
                else model.objects.for_organization(org).count())

    stats = {
        'assets': _count(Asset),
        'contacts': _count(Contact),
        'documents': _count(Document),
        'passwords': _count(Password),
    }

    context = {
        'current_tab': 'data_export',
        'stats': stats,
        'export_organization': org,
    }

    return render(request, 'core/settings_data_export.html', context)


@login_required
@user_passes_test(is_superuser)
@audited_export('data_export')
def export_data(request):
    """Export data in specified format."""
    from django.http import JsonResponse, HttpResponse
    import json

    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Invalid request method'})

    export_format = request.POST.get('format', 'json')  # 'json', 'hudu', 'itglue'
    export_type = request.POST.get('type', 'all')  # 'all', 'assets', 'contacts', 'docs', 'passwords'

    # `_format_for_hudu` / `_format_for_itglue` map assets, documents and
    # contacts; neither maps passwords. Asking for passwords in one of those
    # formats produced a successful download containing no passwords at all,
    # with nothing to say so. Refuse instead of returning silence.
    if export_type == 'passwords' and export_format in ('hudu', 'itglue'):
        return JsonResponse({
            'success': False,
            'message': (
                f'The {export_format} format does not carry passwords. Export '
                'passwords as JSON, or export another data type in this format.'
            ),
        }, status=400)

    from core.middleware import get_request_organization

    org = get_request_organization(request)

    def _scoped(model):
        """Everything, or this organization and its descendants.

        The export used to read `Model.objects.all()` regardless of the
        organization selected in the switcher, so a superuser exporting while
        looking at one client silently got every client in the install.
        """
        return model.objects.all() if org is None else model.objects.for_organization(org)

    try:
        # Build export data based on type
        export_data = {}

        if export_type in ['all', 'assets']:
            from assets.models import Asset
            assets = _scoped(Asset).select_related('equipment_model', 'primary_contact')
            export_data['assets'] = [_serialize_asset(asset, export_format) for asset in assets]

        if export_type in ['all', 'contacts']:
            from assets.models import Contact
            contacts = _scoped(Contact)
            export_data['contacts'] = [_serialize_contact(contact, export_format) for contact in contacts]

        if export_type in ['all', 'documents']:
            from docs.models import Document
            documents = _scoped(Document)
            export_data['documents'] = [_serialize_document(doc, export_format) for doc in documents]

        # Note: Passwords require special handling for security
        if export_type == 'passwords':
            from vault.models import Password
            # Personal (My Vault) entries belong to their owner, not the
            # install: never part of an administrator export (51.147).
            passwords = _scoped(Password).filter(is_personal=False)
            # 151.9: each entry goes through the vault policy as an export
            # (lockdown, the classification's export allowance, MFA);
            # refused entries are left out and listed by id and reason.
            exportable, refused_export = _exportable_passwords(request, passwords)
            export_data['passwords'] = [_serialize_password(pwd, export_format) for pwd in exportable]
            if refused_export:
                export_data['passwords_refused'] = refused_export

        # Format the export based on target system
        if export_format == 'hudu':
            formatted_data = _format_for_hudu(export_data)
        elif export_format == 'itglue':
            formatted_data = _format_for_itglue(export_data)
        else:
            formatted_data = export_data
            if 'passwords' in export_data:
                # The values are this install's ciphertext. Nothing else can
                # read them, which is worth stating in the file rather than
                # leaving whoever receives it to discover it.
                formatted_data = {
                    'export_info': {
                        'source': 'Clientst0r',
                        'format': 'json',
                        'organization': org.name if org else 'all organizations',
                        'passwords_note': (
                            'password_encrypted values are ciphertext readable only '
                            'by the Clientst0r install that produced them. They '
                            'cannot be imported into another system.'
                        ),
                    },
                    **export_data,
                }

        # Generate filename
        timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
        filename = f'clientst0r_export_{export_type}_{timestamp}.json'

        # Return as downloadable file
        response = HttpResponse(
            json.dumps(formatted_data, indent=2, default=str),
            content_type='application/json'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        return response

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Export failed', log=logger)
        })


def _serialize_asset(asset, format_type):
    """Serialize asset to dictionary."""
    data = {
        'id': asset.id,
        'name': asset.name,
        'asset_type': asset.asset_type,
        'manufacturer': asset.manufacturer,
        'model': asset.model,
        'serial_number': asset.serial_number,
        'asset_tag': asset.asset_tag,
        'hostname': asset.hostname,
        'ip_address': asset.ip_address,
        'mac_address': asset.mac_address,
        # `Asset` has neither a `location` nor a `status` field — reading
        # them raised AttributeError on the first asset, so the export has
        # never produced anything but {"success": false} for the Assets and
        # All types. Status lives in `custom_fields`, the way
        # `assets.views.asset_list` filters it; there is no location field at
        # all, so the key is dropped rather than invented.
        'status': (asset.custom_fields or {}).get('status', ''),
        'purchase_date': asset.purchase_date,
        'warranty_expiry': asset.warranty_expiry,
        'notes': asset.notes,
        'custom_fields': asset.custom_fields,
    }

    if asset.equipment_model:
        data['equipment_model'] = asset.equipment_model.model_name
        data['equipment_vendor'] = asset.equipment_model.vendor.name

    return data




def _serialize_contact(contact, format_type):
    """Serialize contact to dictionary."""
    return {
        'id': contact.id,
        'first_name': contact.first_name,
        'last_name': contact.last_name,
        'email': contact.email,
        'phone': contact.phone,
        'title': contact.title,
        'notes': contact.notes,
    }


def _serialize_document(doc, format_type):
    """Serialize document to dictionary."""
    return {
        'id': doc.id,
        'title': doc.title,
        'content': doc.body,
        'category': doc.category.name if doc.category else None,
        'tags': [tag.name for tag in doc.tags.all()],
        'is_global': doc.organization is None,
        'created_at': doc.created_at,
        'updated_at': doc.updated_at,
    }


def _exportable_passwords(request, passwords):
    """(entries the vault policy lets `request.user` export, {code: [ids]}
    of the refused ones). Each refusal is audited (rate-limited)."""
    from vault.policy import AccessRequest, audit_denial, decide
    allowed, refused = [], {}
    for pwd in passwords:
        access = AccessRequest(user=request.user, request=request, channel='export', action='export',
                               credential=pwd)
        decision = decide(access)
        if decision.allowed:
            allowed.append(pwd)
            continue
        refused.setdefault(decision.code, []).append(pwd.pk)
        audit_denial(access, decision)
    return allowed, refused


def _serialize_password(pwd, format_type):
    """Serialize password to dictionary (encrypted value only)."""
    return {
        'id': pwd.id,
        'title': pwd.title,
        'username': pwd.username,
        'url': pwd.url,
        'password_type': pwd.password_type,
        'notes': pwd.notes,
        # Ciphertext only — never the decrypted value. The field is
        # `encrypted_password`; this read `password_encrypted`, which does not
        # exist, so the passwords export raised on its first row.
        'password_encrypted': pwd.encrypted_password,
        # Secure notes are treated like the password: ciphertext only.
        'secure_notes_encrypted': pwd.encrypted_notes,
    }


def _format_for_hudu(data):
    """Format data for Hudu API compatibility."""
    # Hudu API structure
    formatted = {
        'export_info': {
            'source': 'Clientst0r',
            'format': 'hudu',
            'version': '1.0',
        },
        'data': {}
    }

    # Map to Hudu structure
    if 'assets' in data:
        formatted['data']['assets'] = [
            {
                'asset_type': asset['asset_type'],
                'name': asset['name'],
                'serial_number': asset.get('serial_number', ''),
                'asset_tag': asset.get('asset_tag', ''),
                'manufacturer': asset.get('manufacturer', ''),
                'model': asset.get('model', ''),
                'notes': asset.get('notes', ''),
                'fields': asset.get('custom_fields', {}),
            }
            for asset in data['assets']
        ]

    if 'documents' in data:
        formatted['data']['kb_articles'] = [
            {
                'name': doc['title'],
                'content': doc['content'],
                'category': doc.get('category', ''),
            }
            for doc in data['documents']
        ]

    return formatted


def _format_for_itglue(data):
    """Format data for IT Glue API compatibility."""
    # IT Glue API structure
    formatted = {
        'export_info': {
            'source': 'Clientst0r',
            'format': 'itglue',
            'version': '1.0',
        },
        'data': {
            'type': 'export',
            'attributes': {}
        }
    }

    # Map to IT Glue structure
    if 'assets' in data:
        formatted['data']['attributes']['configurations'] = [
            {
                'type': 'configurations',
                'attributes': {
                    'name': asset['name'],
                    'configuration_type_name': asset['asset_type'],
                    'manufacturer_name': asset.get('manufacturer', ''),
                    'model_name': asset.get('model', ''),
                    'serial_number': asset.get('serial_number', ''),
                    'asset_tag': asset.get('asset_tag', ''),
                    'notes': asset.get('notes', ''),
                }
            }
            for asset in data['assets']
        ]

    if 'contacts' in data:
        formatted['data']['attributes']['contacts'] = [
            {
                'type': 'contacts',
                'attributes': {
                    'first_name': contact['first_name'],
                    'last_name': contact['last_name'],
                    'contact_emails': [{'value': contact['email']}] if contact.get('email') else [],
                    'contact_phones': [{'value': contact['phone']}] if contact.get('phone') else [],
                    'title': contact.get('title', ''),
                    'notes': contact.get('notes', ''),
                }
            }
            for contact in data['contacts']
        ]

    return formatted


@login_required
@user_passes_test(is_superuser)
def import_demo_data(request):
    """Import Acme Corporation demo data - automatically creates 'Acme Corporation' org."""
    from django.http import JsonResponse
    from django.core.management import call_command
    from accounts.models import Membership
    import io
    from contextlib import redirect_stdout, redirect_stderr

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    # Wrap entire function in try/except to ensure we always return JSON
    try:
        logger.info(f"Demo data import requested by user: {request.user.username}")

        # Create APP_MASTER_KEY only when none is configured. A configured key
        # is never replaced (117.19): replacing it made every secret already
        # encrypted under it unreadable. No key material is logged.
        from pathlib import Path
        from django.conf import settings
        from vault.master_key_setup import MasterKeySetupError, ensure_master_key
        try:
            ensure_master_key(Path(settings.BASE_DIR) / '.env')
        except MasterKeySetupError as e:
            return JsonResponse({'success': False, 'message': f'✗ {e}'})
        except OSError as e:
            return JsonResponse({
                'success': False,
                'message': public_error(e, '✗ Failed to auto-generate APP_MASTER_KEY', log=logger)
                + '\n\nPlease check file permissions on .env file.'
            })

        # Validate that encryption actually works before proceeding
        logger.info("Validating encryption functionality...")
        try:
            from vault.encryption_v2 import encrypt_v2, decrypt_v2
            test_data = "test-encryption-validation-12345"
            encrypted = encrypt_v2(test_data)
            decrypted = decrypt_v2(encrypted)
            if decrypted != test_data:
                raise ValueError("Decrypted data doesn't match original")
            logger.info("✓ Encryption validation passed")
        except Exception as e:
            logger.error(f"Encryption validation failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return JsonResponse({
                'success': False,
                'message': public_error(e, '✗ Encryption validation failed', log=logger) + '\n\nThe APP_MASTER_KEY may be invalid.',
            })

        # Get or create Acme Corporation organization
        organization, created = Organization.objects.get_or_create(
            name='Acme Corporation',
            defaults={
                'description': 'Demo company with sample data for testing and demonstration',
                'is_active': True,
            }
        )

        if created:
            logger.info(f"Created new 'Acme Corporation' organization (ID: {organization.id})")
        else:
            logger.info(f"Using existing 'Acme Corporation' organization (ID: {organization.id})")

        # Add current user to the organization if not already a member
        membership_created = False
        if not Membership.objects.filter(
            user=request.user,
            organization=organization
        ).exists():
            Membership.objects.create(
                user=request.user,
                organization=organization,
                role='admin'
            )
            membership_created = True
            logger.info(f"Added user {request.user.username} as admin to Acme Corporation")
        else:
            logger.info(f"User {request.user.username} already member of Acme Corporation")

        # Run import synchronously (it's fast enough) for better error handling and feedback
        logger.info(f"Starting demo data import for organization ID {organization.id}")
        try:
            # Capture stdout and stderr from management command
            stdout_buffer = io.StringIO()
            stderr_buffer = io.StringIO()

            with redirect_stdout(stdout_buffer), redirect_stderr(stderr_buffer):
                call_command(
                    'import_demo_data',
                    organization=str(organization.id),
                    user=request.user.username,
                    force=True  # Always force when importing from web UI
                )

            logger.info(f"✓ Demo data import completed successfully for organization ID {organization.id}")

            # Update session to automatically switch to Acme Corporation
            request.session['current_organization_id'] = organization.id
            request.session.modified = True

            action = 'created' if created else 'using existing'
            membership_msg = ' Added you as admin to the organization.' if membership_created else ''

            return JsonResponse({
                'success': True,
                'message': f'✓ Demo data imported successfully! {action.capitalize()} "Acme Corporation" organization.{membership_msg} Automatically switched to Acme Corporation - refresh the page to see: equipment catalog (22+ vendors), 5 documents, 3 diagrams, 10 assets, 5 passwords, and 5 workflows.',
                'organization_id': organization.id,
                'organization_name': organization.name,
                'auto_switched': True
            })

        except Exception as e:
            logger.error(f"✗ Demo data import FAILED for organization ID {organization.id}: {e}")
            import traceback
            logger.error(traceback.format_exc())

            return JsonResponse({
                'success': False,
                'message': public_error(e, 'Demo data import failed', log=logger),
            })

    except Exception as e:
        # Catch-all exception handler for any unhandled errors
        logger.error(f"✗ CRITICAL ERROR in demo data import: {e}")
        import traceback
        logger.error(traceback.format_exc())

        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Critical error during demo data import', log=logger),
        })


# The providers core/sms.py can send through (its provider_map).
SMS_SENDING_PROVIDERS = ('twilio', 'plivo', 'vonage', 'telnyx')

_E164 = re.compile(r'^\+[0-9]{1,15}$')


def _sms_set_token(request, settings_obj, token):
    """Store a new SMS token; False (with a message) when it cannot be encrypted."""
    from vault.encryption import get_master_key, EncryptionError
    try:
        get_master_key()  # the field encrypts on save
    except EncryptionError:
        messages.error(
            request,
            'Could not save SMS auth token: your APP_MASTER_KEY is invalid or missing. '
            'Run: python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())" '
            'and update APP_MASTER_KEY in your .env file.'
        )
        return False
    settings_obj.sms_auth_token = token
    return True


def _sms_page_context(settings_obj):
    from .settings_provider_screens import SMS
    active = settings_obj.sms_provider
    tiles = []
    for spec in SMS.available:
        is_active = spec.key == active
        configured = is_active and bool(settings_obj.sms_auth_token) and bool(settings_obj.sms_from_number) and (
            'sms_account_sid' not in spec.required or bool(settings_obj.sms_account_sid))
        tiles.append({'spec': spec, 'url': SMS.new_url_for(spec), 'active': is_active,
                      'configured': configured, 'status': ''})
    return {
        'settings': settings_obj,
        'category': SMS,
        'setting_tiles': tiles,
        'sms_unsupported': active not in SMS_SENDING_PROVIDERS,
        'token_set': bool(settings_obj.sms_auth_token),
        'current_tab': 'sms',
    }


@login_required
@user_passes_test(is_superuser)
def settings_sms(request):
    """SMS overview: the on/off switch and a tile per provider; each
    provider's credentials are on its own screen (settings_sms_provider, 113.15)."""
    settings_obj = SystemSetting.get_settings()

    if request.method == 'POST':
        settings_obj.sms_enabled = request.POST.get('sms_enabled') == 'on'
        # Older forms and scripts post the provider and credentials here too:
        # a field that is not posted keeps its stored value.
        provider = request.POST.get('sms_provider', settings_obj.sms_provider)
        if provider not in SMS_SENDING_PROVIDERS:
            # Sinch and AWS SNS are listed in the model but core/sms.py cannot
            # send through them: saving one would make every send fail with
            # "SMS is not configured or enabled".
            messages.error(request, 'That SMS provider is not supported for sending. '
                                    'Choose Twilio, Plivo, Vonage or Telnyx.')
            return redirect('core:settings_sms')
        settings_obj.sms_provider = provider
        settings_obj.sms_account_sid = request.POST.get('sms_account_sid', settings_obj.sms_account_sid)
        settings_obj.sms_from_number = request.POST.get('sms_from_number', settings_obj.sms_from_number)

        # Only update auth token if provided
        sms_auth_token = request.POST.get('sms_auth_token', '').strip()
        if sms_auth_token and not _sms_set_token(request, settings_obj, sms_auth_token):
            return redirect('core:settings_sms')

        settings_obj.updated_by = request.user
        settings_obj.save()

        messages.success(request, 'SMS settings updated successfully.')
        return redirect('core:settings_sms')

    return render(request, 'core/settings_sms.html', _sms_page_context(settings_obj))


@login_required
@user_passes_test(is_superuser)
def settings_sms_provider(request, provider):
    """One SMS provider's screen: only its fields and help (113.15).

    Saving makes this provider the sending provider. Fields it does not use
    (Telnyx has no account SID) keep their stored values. When the provider
    changes, the stored token belonged to the previous provider, so a new one
    is required.
    """
    from django.http import Http404
    from .settings_provider_screens import SMS

    spec = SMS.get(provider)
    if spec is None or spec.key not in SMS_SENDING_PROVIDERS:
        raise Http404('Unknown SMS provider')
    settings_obj = SystemSetting.get_settings()
    switching = settings_obj.sms_provider != spec.key

    if request.method == 'POST':
        data = {f: (request.POST.get(f) or '').strip() for f in spec.fields}
        # Every required field must be filled in; a blank token keeps the
        # stored one only while the provider stays the same.
        check = dict(data)
        if not switching and settings_obj.sms_auth_token and not check.get('sms_auth_token'):
            check['sms_auth_token'] = 'stored'
        missing = SMS.missing_required(spec, check, creating=True)
        if missing:
            messages.error(request, f'{spec.label} was not saved: {", ".join(missing)} required.')
            return redirect('core:settings_sms_provider', provider=spec.slug)
        number = data.get('sms_from_number', '')
        if number and not _E164.match(number):
            messages.error(request, 'The from phone number must be in E.164 format, for example +15551234567.')
            return redirect('core:settings_sms_provider', provider=spec.slug)
        if data.get('sms_auth_token') and not _sms_set_token(request, settings_obj, data['sms_auth_token']):
            return redirect('core:settings_sms_provider', provider=spec.slug)
        if 'sms_account_sid' in spec.fields:
            settings_obj.sms_account_sid = data['sms_account_sid']
        if 'sms_from_number' in spec.fields:
            settings_obj.sms_from_number = number
        settings_obj.sms_provider = spec.key
        settings_obj.updated_by = request.user
        settings_obj.save()
        messages.success(request, f'{spec.label} saved; SMS is sent through {spec.label}.')
        return redirect('core:settings_sms_provider', provider=spec.slug)

    ctx = _sms_page_context(settings_obj)
    ctx.update(SMS.screen_context(spec, heading=spec.label, switching=switching,
                                  active_label=dict(SystemSetting._meta.get_field('sms_provider').choices)
                                  .get(settings_obj.sms_provider, settings_obj.sms_provider)))
    return render(request, 'core/settings_sms.html', ctx)


@login_required
@user_passes_test(is_superuser)
def vault_import(request):
    """
    Vault import page - wrapper for Bitwarden import in admin section.
    Delegates to vault.views.bitwarden_import.
    """
    from vault.views import bitwarden_import
    return bitwarden_import(request)


# ============================================================================
# API Key Validation Endpoints
# ============================================================================

@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_anthropic_key(request):
    """Validate Anthropic API key via AJAX."""
    from django.http import JsonResponse
    from .services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = (data.get('api_key') or '').strip() or _saved_ai_key('ANTHROPIC_API_KEY')

        success, message, details = APIKeyValidator.validate_anthropic(api_key)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Anthropic key: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_google_maps_key(request):
    """Validate Google Maps API key via AJAX."""
    from django.http import JsonResponse
    from .services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = (data.get('api_key') or '').strip() or _saved_ai_key('GOOGLE_MAPS_API_KEY')

        success, message, details = APIKeyValidator.validate_google_maps(api_key)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Google Maps key: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_twilio_credentials(request):
    """Validate Twilio credentials via AJAX."""
    from django.http import JsonResponse
    from .services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        account_sid = data.get('account_sid', '')
        auth_token = data.get('auth_token', '')

        success, message, details = APIKeyValidator.validate_twilio(account_sid, auth_token)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Twilio credentials: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_vonage_credentials(request):
    """Validate Vonage credentials via AJAX."""
    from django.http import JsonResponse
    from .services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = data.get('api_key', '')
        api_secret = data.get('api_secret', '')

        success, message, details = APIKeyValidator.validate_vonage(api_key, api_secret)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Vonage credentials: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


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
