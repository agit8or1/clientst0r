"""Snyk settings, scans, remediation, CLI management and the application restart.

core.settings_views.snyk: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from core import snyk_schedule
from core.container_images import is_image_reference
from core.error_responses import public_error
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.utils import timezone
from ..models import SystemSetting
from datetime import timedelta
from .common import get_project_home, is_superuser, logger


def _save_snyk_settings(request, settings):
    """Store the posted form, or nothing when the image name is not valid."""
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
    image = request.POST.get('snyk_container_image', '').strip()
    if image and not is_image_reference(image):
        messages.error(request, 'Nothing was saved: enter an image name such as registry.example.com/team/app:1.2.')
        return
    settings.snyk_container_image = image
    settings.snyk_test_iac = request.POST.get('snyk_test_iac') == 'on'

    settings.updated_by = request.user
    settings.save()

    messages.success(request, 'Snyk security settings updated successfully.')
    if settings.snyk_test_container and not image:
        messages.warning(request, 'Snyk Container is ticked, but no image is set. Its scans fail until you enter one.')


@login_required
@user_passes_test(is_superuser)
def settings_snyk(request):
    """Snyk security scanning settings."""
    from ..models import SnykScan

    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        _save_snyk_settings(request, settings)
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
        'automatic_scans_on': snyk_schedule.automatic_scans_on(),
        'next_automatic_scan': snyk_schedule.next_run(settings),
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
    # Fixes are installed on this server, so only a scan of its own dependencies may offer them.
    can_fix = scan.scan_type == 'open_source'
    has_fixable_vulns = can_fix and any(
        vuln.get('fixedIn') or vuln.get('upgradePath')
        for vuln in vulnerabilities
    )

    return render(request, 'core/snyk_scan_detail.html', {
        'scan': scan,
        'vulnerabilities': vulnerabilities,
        'has_fixable_vulns': has_fixable_vulns,
        'can_fix': can_fix,
        'current_tab': 'snyk',
    })


@login_required
@user_passes_test(is_superuser)
def run_snyk_scan(request):
    """Trigger a manual Snyk scan."""
    from django.http import JsonResponse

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

    # 59.19: a queued row, started after commit and picked up by the
    # scheduler if this process stops before or during the scan.
    from core import snyk_queue
    scan = snyk_queue.queue_scan(scan_type, request.user)

    return JsonResponse({
        'success': True,
        'message': 'Scan started successfully',
        'scan_id': scan.scan_id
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
    Trigger a full security scan: the Snyk types ticked on the Snyk page, plus OS package scan.
    The Snyk scans are queued rows (core.snyk_queue) started at once in background
    threads; the OS package scan is a delivery outbox row (core.operator_alerts).
    Returns a JSON envelope with IDs to poll via full_scan_status.
    """
    from django.http import JsonResponse
    import uuid

    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)

    settings = SystemSetting.get_settings()

    # Build list of Snyk scan types to run (only if Snyk is enabled + configured)
    snyk_scan_types = []
    if settings.snyk_enabled and settings.snyk_api_token:
        snyk_scan_types = snyk_schedule.selected_types(settings)

    pkg_scan_id = f'pkg-{uuid.uuid4().hex[:8]}'

    # ── Snyk scans: queued rows (59.19), started after commit, picked up by
    # the scheduler if this process stops before or during a scan ──────────────
    from core import snyk_queue
    scan_ids = {st: snyk_queue.queue_scan(st, request.user, prefix=f'full-{st}').scan_id
                for st in snyk_scan_types}

    # ── OS package scan: a delivery outbox row (59.23), run after commit on the
    # background worker or by the scheduler if this process stops first ─────
    from core.operator_alerts import queue_package_scan
    queue_package_scan()

    return JsonResponse({
        'success': True,
        'snyk_scan_ids': scan_ids,      # {scan_type: scan_id}
        'pkg_scan_id': pkg_scan_id,
        'snyk_enabled': bool(settings.snyk_enabled and settings.snyk_api_token),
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
    dependency scans (never from an image, whose packages are not this
    server's). The remediation views install only a version a scan reported
    as the fix for that package, never one the request names on its own."""
    from ..models import SnykScan
    index = {}
    for data in SnykScan.objects.filter(status='completed', scan_type='open_source').order_by('-started_at') \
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


def _remediation_input_error(package, version):
    """Use the same whole-string checks for form fields and bulk JSON values."""
    import re

    token = r'[A-Za-z0-9][A-Za-z0-9_.-]*'
    if not isinstance(package, str) or not re.fullmatch(token, package):
        return 'Invalid package name'
    if not isinstance(version, str) or not re.fullmatch(token, version):
        return 'Invalid version format'
    return None


def _reported_requirement(index, package, version):
    """Build pip's argument only from an exact match in completed scans."""
    import re

    if not isinstance(package, str) or not isinstance(version, str):
        return None
    wanted = package.lower()
    for name, fixes in index.items():
        if name != wanted or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]*', name):
            continue
        for fixed in fixes:
            if fixed == version and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', fixed):
                return f'{name}=={fixed}'
    return None


@login_required
@user_passes_test(is_superuser)
def apply_snyk_remediation(request):
    """Apply Snyk vulnerability remediation by upgrading a package."""
    from django.http import JsonResponse
    import subprocess
    import os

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

    error = _remediation_input_error(package, version)
    if error:
        return JsonResponse({'success': False, 'message': error})

    requirement = _reported_requirement(snyk_fix_index(), package, version)
    if requirement is None:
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
        cmd = [pip_path, 'install', '--', requirement]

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

        error = _remediation_input_error(package, version)
        if error:
            results.append({'success': False, 'package': package, 'message': error})
            continue

        requirement = _reported_requirement(fix_index, package, version)
        if requirement is None:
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
            cmd = [pip_path, 'install', '--', requirement]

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
