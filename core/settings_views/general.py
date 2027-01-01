"""General, security, features, SMTP and scheduler settings (and the apply_* helpers the Setup Assistant shares).

core.settings_views.general: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.utils import timezone
from ..models import SystemSetting, ScheduledTask
from datetime import timedelta
from .common import _is_hex_color, is_superuser, logger


@login_required
@user_passes_test(is_superuser)
def settings_general(request):
    """General system settings."""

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
    from ..credential_destination import REENTER_MESSAGE, destination_changes, secrets_to_reenter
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
    from core import ai_config, security_policy

    from .ai import save_breach_check_key

    if request.method == 'POST' and request.POST.get('action') == 'save_breach_key':
        save_breach_check_key(request)
        return redirect('core:settings_security')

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
        'breach_key_set': bool(ai_config.stored('HIBP_API_KEY')),
        'current_tab': 'security',
    })


@login_required
@user_passes_test(is_superuser)
def settings_features(request):
    """Feature toggles - enable/disable major system features."""
    settings = SystemSetting.get_settings()

    from .. import modules as _modules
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
            from ..client_ip import get_client_ip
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
    from .. import modules as _modules
    from ..feature_gates import MODULE_SWITCHES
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
        from ..credential_destination import audit_destination_change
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

    test_email = request.POST.get('test_email', '').strip()

    # The Setup Assistant's mail step posts here too and comes back to
    # itself; only that page is accepted as a return address.
    def back():
        from django.urls import reverse
        from ..safe_redirect import safe_post_next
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
