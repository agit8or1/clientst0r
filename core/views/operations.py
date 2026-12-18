"""Service restarts (forced and the emergency webhook) and bug reports.

core.views.operations: moved verbatim from core/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django_ratelimit.decorators import ratelimit
from audit.models import AuditLog
from django.views.decorators.csrf import csrf_exempt as _csrf_exempt
from .common import is_superuser, logger


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def force_restart_services(request):
    """
    Force restart all services and clear cache.
    Use this when Update Now completes but version doesn't change.
    This is a bootstrap fix for when old buggy UpdateService is running.
    """
    import subprocess
    import logging

    logger = logging.getLogger('core.views')

    try:
        # Clear Django cache first
        cache.delete('system_update_check')
        logger.info("Cleared Django cache")

        # Detect which gunicorn service exists
        service_names = ['clientst0r-gunicorn.service']
        gunicorn_service = None

        for service in service_names:
            result = subprocess.run(
                ['systemctl', 'list-unit-files', service],
                capture_output=True,
                text=True
            )
            if service in result.stdout:
                gunicorn_service = service
                logger.info(f"Found service: {gunicorn_service}")
                break

        if not gunicorn_service:
            return JsonResponse({
                'success': False,
                'error': 'No gunicorn service found'
            }, status=500)

        # Stop service
        subprocess.run(['sudo', 'systemctl', 'stop', gunicorn_service], check=False)
        logger.info(f"Stopped {gunicorn_service}")

        # Kill any lingering processes
        subprocess.run(['sudo', 'pkill', '-9', '-f', 'gunicorn'], check=False)
        logger.info("Killed lingering gunicorn processes")

        # Wait a moment
        import time
        time.sleep(2)

        # Clear Python bytecode cache
        import os
        import shutil
        from django.conf import settings

        for root, dirs, files in os.walk(settings.BASE_DIR):
            if 'venv' in root or 'node_modules' in root:
                continue
            if '__pycache__' in dirs:
                cache_dir = os.path.join(root, '__pycache__')
                shutil.rmtree(cache_dir, ignore_errors=True)

        logger.info("Cleared Python bytecode cache")

        # Start service
        subprocess.run(['sudo', 'systemctl', 'start', gunicorn_service], check=True)
        logger.info(f"Started {gunicorn_service}")

        # Wait for service to start
        time.sleep(3)

        # Check if service is running
        result = subprocess.run(
            ['sudo', 'systemctl', 'is-active', gunicorn_service],
            capture_output=True,
            text=True
        )

        if result.stdout.strip() == 'active':
            messages.success(request, 'Services restarted successfully! Refresh page to see new version.')
            return JsonResponse({
                'success': True,
                'message': 'Services restarted successfully'
            })
        else:
            return JsonResponse({
                'success': False,
                'error': 'Service failed to start'
            }, status=500)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'Force restart failed', log=logger)
        }, status=500)


def _emergency_restart_rate_key(group, request):
    from core.client_ip import get_client_ip
    return get_client_ip(request) or 'unknown'


@_csrf_exempt
@require_http_methods(['POST'])
@ratelimit(key=_emergency_restart_rate_key, rate='10/h', method='POST', block=False)
def emergency_restart_webhook(request):
    """
    Emergency restart webhook - no login, authenticated by a shared secret.
    Lets an operator force-heal a stuck server remotely.

    Disabled (404) unless EMERGENCY_RESTART_SECRET is set in the environment.

    Signed form (v3.17.717, preferred): headers `X-Emergency-Timestamp: <unix
    seconds>` and `X-Emergency-Signature: <hex HMAC-SHA256(secret,
    "<timestamp>.<path>")>`. The secret never travels, the call is valid for
    five minutes and once only. Set EMERGENCY_RESTART_REQUIRE_SIGNED=true to
    refuse the plain form.

    Plain form: header `X-Emergency-Secret: <secret>` (or form field
    `secret`). Never in the query string, which ends up in access logs.
    """
    from django.http import Http404
    from django.utils.crypto import constant_time_compare
    import subprocess

    expected_secret = getattr(settings, 'EMERGENCY_RESTART_SECRET', '')
    if not expected_secret:
        raise Http404()

    if getattr(request, 'limited', False):
        return JsonResponse({'error': 'Too many attempts'}, status=429)

    signature = request.headers.get('X-Emergency-Signature') or ''
    if signature or getattr(settings, 'EMERGENCY_RESTART_REQUIRE_SIGNED', False):
        import hashlib
        import hmac as _hmac
        from api_access import webhook_guard as _wg
        try:
            ts = _wg.parse_timestamp(request.headers.get('X-Emergency-Timestamp'))
        except _wg.Refused:
            ts = None
        material = f'{ts}.{request.path}'.encode()
        expected = _hmac.new(expected_secret.encode(), material, hashlib.sha256).hexdigest()
        if ts is None or not signature or not _hmac.compare_digest(expected, signature.strip().lower()):
            return JsonResponse({'error': 'Invalid or expired signature'}, status=403)
        if not _wg.claim('emergency_restart', material, True):
            return JsonResponse({'error': 'This signed call was already used'}, status=409)
    else:
        provided_secret = (request.headers.get('X-Emergency-Secret')
                           or request.POST.get('secret') or '')
        if not provided_secret or not constant_time_compare(provided_secret, expected_secret):
            return JsonResponse({'error': 'Invalid secret'}, status=403)

    # Run auto-heal command
    try:
        result = subprocess.run(
            ['python', 'manage.py', 'auto_heal_version'],
            cwd=settings.BASE_DIR,
            capture_output=True,
            text=True,
            timeout=60
        )
    except Exception as e:
        logger.error(f"Emergency restart failed: {e}")
        return JsonResponse({'success': False}, status=500)

    if result.returncode != 0:
        logger.error(f"Emergency restart: auto_heal_version exited {result.returncode}: {result.stderr[-2000:]}")
    # Command output stays in the server log; the caller only learns the outcome.
    return JsonResponse({'success': result.returncode == 0})


@login_required
@ratelimit(key='user', rate='10/h', method='POST', block=False)
def report_bug(request):
    """
    Bug reporting endpoint - generates pre-filled GitHub issue URL.
    Users submit with their own GitHub account.
    Rate limited to 10 reports per user per hour.
    """
    from django.http import JsonResponse
    from ..github_api import format_bug_report_body, generate_github_issue_url
    import sys
    import platform
    from config.version import VERSION

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        }, status=405)

    # Check if rate limited
    if getattr(request, 'limited', False):
        logger.warning(f"Bug report rate limit exceeded for user {request.user.username}")
        AuditLog.objects.create(
            user=request.user,
            action='bug_report_rate_limited',
            object_type='bug_report',
            description=f'User exceeded rate limit (10 reports per hour)'
        )
        return JsonResponse({
            'success': False,
            'message': 'Rate limit exceeded. You can only submit 10 bug reports per hour. Please wait before submitting another report.'
        }, status=429)

    # Get form data
    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    steps_to_reproduce = request.POST.get('steps_to_reproduce', '').strip()

    # Validate required fields
    if not title or not description:
        return JsonResponse({
            'success': False,
            'message': 'Title and description are required'
        }, status=400)




    
    # Collect system information
    system_info = {
        'version': VERSION,
        'django_version': f"{'.'.join(map(str, __import__('django').VERSION[:3]))}",
        'python_version': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        'browser': request.META.get('HTTP_USER_AGENT', 'Unknown'),
        'os': platform.platform(),
        'timestamp': timezone.now().strftime('%Y-%m-%d %H:%M:%S UTC')
    }

    # Collect reporter information
    reporter_info = {
        'username': request.user.username,
        'email': request.user.email if request.user.email else None,
        'organization': request.current_organization.name if hasattr(request, 'current_organization') and request.current_organization else None
    }

    # Support payload boundary (151.15): the report leaves the install (a
    # pre-filled GitHub issue URL), so credential-shaped text is redacted and
    # vault data (ciphertext, vault fields) refuses the report. Nothing is
    # looked up in the vault.
    from psa_ai.services.secret_scrub import scrub_patterns
    from vault.ai_boundary import VaultBoundaryViolation, check_outbound
    title = scrub_patterns(title)
    description = scrub_patterns(description)
    steps_to_reproduce = scrub_patterns(steps_to_reproduce)
    try:
        check_outbound(title, description, steps_to_reproduce, where='bug_report')
    except VaultBoundaryViolation as e:
        return JsonResponse({'success': False, 'message': e.message}, status=400)

    # Format issue body
    issue_body = format_bug_report_body(
        description=description,
        steps_to_reproduce=steps_to_reproduce,
        system_info=system_info,
        reporter_info=reporter_info
    )

    # Generate pre-filled GitHub issue URL
    try:
        github_url = generate_github_issue_url(
            title=title,
            body=issue_body,
            labels=['bug', 'user-reported']
        )

        # Log bug report initiation
        AuditLog.objects.create(
            user=request.user,
            action='bug_report_initiated',
            object_type='bug_report',
            description=f'Bug report URL generated: {title}'
        )
        logger.info(f"Bug report URL generated for {request.user.username}: {title}")

        return JsonResponse({
            'success': True,
            'message': 'Opening GitHub to submit your bug report...',
            'github_url': github_url
        })

    except Exception as e:
        logger.error(f"Unexpected error in report_bug: {e}")
        import traceback
        logger.error(traceback.format_exc())
        AuditLog.objects.create(
            user=request.user,
            action='bug_report_error',
            object_type='bug_report',
            description=f'Unexpected error: {str(e)}'
        )
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'An unexpected error occurred', log=logger)
        }, status=500)
