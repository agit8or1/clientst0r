"""System updates: status, channel, upgrade backups and rehearsal, review, checks, repair and apply, progress APIs.

core.views.updates: moved verbatim from core/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from config.version import get_version
from ..updater import UpdateService
from .. import root_helper
from audit.models import AuditLog
from .common import _json_superuser_required, is_superuser, logger


def _parse_iso(value):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _update_status_line(state, rows, installed, upgrade_state=None):
    """One honest sentence about updates. Never "up to date" from a failed or
    incomplete check, and never as if no other releases existed. While an
    upgrade runs it is the only status: nothing is "available" then."""
    if upgrade_state and upgrade_state.get('state') == 'running':
        from core.upgrade import journal as upgrade_journal
        j = upgrade_state.get('journal') or {}
        t = j.get('target') or {}
        p = upgrade_journal.progress(j)
        to = _describe_target(state, t)['label'] if t else 'a new version'
        num = f"stage {p['number']} of {p['total']}: " if p['number'] else ''
        return 'running', f"Updating to {to} \u2014 {num}{p['label']}."
    if state.get('error') and not state.get('stale'):
        return 'error', f"Could not check for updates: {state['error']}"
    if state.get('never_checked'):
        return 'stale', ('Not checked yet. Clientst0r checks GitHub every 15 minutes in the background; '
                         'press Check for updates now to check immediately.')
    target = state.get('target')
    from core.upgrade.channels import CHANNEL_LABELS, LEGACY_CHANNELS
    ch = state.get('channel') or 'stable'
    channel_label = CHANNEL_LABELS.get(LEGACY_CHANNELS.get(ch, ch), CHANNEL_LABELS['stable'])
    if target:
        line = (f"Update available on your {channel_label} channel: "
                f"{_describe_target(state, target)['label']}")
        tone = 'update'
    else:
        inst = state.get('installed') or {}
        here = ''
        if inst.get('version') or inst.get('sha'):
            here = _describe_target(state, {'kind': 'preview', 'ref': 'main', 'sha': inst.get('sha'),
                                            'version': inst.get('version')})
            here = (f"v{inst['version']}" if here['is_release'] or not inst.get('sha')
                    else here['short'])
        line = (f"Up to date \u2014 {here}. " if here else '') + \
            'No newer updates on your selected channel.'
        tone = 'ok'
    if state.get('error') and state.get('stale'):
        return 'stale', f"{line} The latest check failed: {state['error']}"
    if state.get('stale'):
        return 'stale', (f"{line} This is from the last check, more than an hour ago: the scheduled update check "
                         'may not be running (Administration → Automation → Task Scheduler).')

    return tone, line


def _describe_target(state, t):
    """core.upgrade.catalog.describe_build for a {kind, ref, sha, version}."""
    from core.upgrade.catalog import describe_build
    t = t or {}
    return describe_build(state or {}, t.get('kind'), t.get('ref'), t.get('sha'), t.get('version') or '')


@login_required
@user_passes_test(is_superuser)
def system_updates(request):
    """Settings -> Updates: what is installed, every version discovered on
    GitHub (official releases and testing builds), the channel policy, restore
    points and pre-upgrade backups. Superusers only."""
    updater = UpdateService()

    # The scheduler's update check keeps the GitHub answer fresh; rendering
    # this page never waits for GitHub ("Check for updates now" does).
    update_info = updater.check_for_updates(fetch=False)
    state = update_info.get('channels') or {}
    from core.upgrade import channels as upgrade_channels
    # Old answer: the page asks update_refresh_api after rendering.
    refresh_due = upgrade_channels.refresh_due()

    git_status = updater.get_git_status()
    sudo_configured = updater._check_passwordless_sudo()

    recent_updates = AuditLog.objects.filter(
        action__in=['system_update', 'system_update_failed', 'update_check']
    ).order_by('-timestamp')[:10]

    current_version = get_version()
    current_changelog = updater.get_changelog_for_version(current_version)

    from core.upgrade import catalog as upgrade_catalog
    from core.upgrade import journal as upgrade_journal, retention as upgrade_retention
    upgrade_state = upgrade_journal.assess()
    repair_target = _repair_candidate(state, upgrade_state)
    try:
        backups = upgrade_retention.summary()
    except Exception:
        logger.exception('could not list the upgrade backups')
        backups = {'backups': [], 'total_human': '?', 'free_human': 'unknown', 'policy': None,
                   'env_keep': upgrade_retention.env_keep(), 'would_remove': 0}
    recent_backups = backups['backups']

    # Every discovered version, whatever the channel. None when GitHub has
    # never been reached: the page then says so instead of showing empty
    # categories.
    discovered = state.get('releases') is not None or bool(state.get('preview'))
    try:
        rows = upgrade_catalog.build(state, upgrade_state=upgrade_state) if state else []
    except Exception:
        logger.exception('could not build the version list')
        rows = []
    installed = upgrade_catalog.installed_summary(state, rows) if state else {
        'type': 'unknown', 'type_label': 'Unknown', 'ahead_of_stable': False}
    status_tone, status_line = _update_status_line(update_info.get('channels') or update_info, rows,
                                                   installed, upgrade_state)
    upgrade_running = upgrade_state['state'] == 'running'
    upgrade_progress = None
    upgrade_to = upgrade_from = None
    j = upgrade_state.get('journal') or {}
    if upgrade_state['state'] in ('running', 'interrupted', 'failed') and j:
        from core.upgrade import journal as _j
        upgrade_progress = _j.progress(j) if upgrade_running else None
        if j.get('target'):
            upgrade_to = _describe_target(state, j['target'])
        if j.get('prev_sha') or j.get('prev_version'):
            upgrade_from = _describe_target(state, {'kind': 'preview', 'ref': 'main',
                                                    'sha': j.get('prev_sha'),
                                                    'version': j.get('prev_version')})
    target_desc = _describe_target(state, update_info.get('target')) if update_info.get('target') else None
    try:
        restore_points = upgrade_catalog.restore_points(backups if backups.get('policy') else None)
    except Exception:
        logger.exception('could not list restore points')
        restore_points = []
    latest_dev = next((r for r in rows if r['type'] == 'development'), None)
    latest_testing = next((r for r in rows if r.get('group') == 'testing'), None)
    latest_testing_desc = (_describe_target(state, latest_testing) if latest_testing else None)

    from core.models import SystemPackageScan
    last_package_scan = SystemPackageScan.objects.order_by('-scan_date').first()

    from core.upgrade.channels import CHANNEL_LABELS
    return render(request, 'core/system_updates.html', {
        'version': current_version,
        'update_info': update_info,
        'git_status': git_status,
        'sudo_configured': sudo_configured,
        'recent_updates': recent_updates,
        'current_changelog': current_changelog,
        'last_package_scan': last_package_scan,
        'root_helper_needed': root_helper.needs_bootstrap(),
        'root_helper_command': root_helper.bootstrap_command(),
        'channels': state,
        'channel_label': CHANNEL_LABELS.get(state.get('channel') or 'stable', CHANNEL_LABELS['stable']),
        'official_count': sum(1 for r in rows if r.get('group') == 'official'),
        'testing_count': sum(1 for r in rows if r.get('group') == 'testing'),
        'latest_testing': latest_testing,
        'latest_testing_desc': latest_testing_desc,
        'upgrade_running': upgrade_running,
        'upgrade_progress': upgrade_progress,
        'upgrade_to': upgrade_to,
        'upgrade_from': upgrade_from,
        'target_desc': target_desc,
        'unpublished_tag': (state.get('discovery') or {}).get('unpublished_tag'),
        'last_checked': (state.get('checked_at') or (update_info or {}).get('checked_at') or 'never'),
        'last_checked_dt': _parse_iso(state.get('checked_at') or (update_info or {}).get('checked_at')),
        'newer_count': sum(1 for r in rows if r.get('relation') == 'newer'),
        'check_error': state.get('error') or (update_info or {}).get('error') or '',
        'versions': rows,
        'versions_discovered': discovered,
        'discovery': state.get('discovery') or {},
        'installed_summary': installed,
        'latest_dev': latest_dev,
        'status_line': status_line,
        'status_tone': status_tone,
        'restore_points': restore_points,
        'eligible_restore_points': [r for r in restore_points if r['eligible']],
        'upgrade_state': upgrade_state,
        'repair_target': repair_target,
        'recent_backups': recent_backups,
        'backups': backups,
        'cleanup_blocked': (upgrade_state['state'] in ('running', 'unreadable')
                            or upgrade_state['needs_recovery']),
        'backup_dir': str(upgrade_journal.backup_root()),
        'rehearsal': _rehearsal_for_page(update_info.get('target')),
        'auto_rehearse': _auto_rehearse_setting(),
        'refresh_due': refresh_due and not upgrade_running,
    })


def _auto_rehearse_setting():
    from core.models import SystemSetting
    return bool(getattr(SystemSetting.get_settings_for_request(), 'upgrade_auto_rehearse', False))


def _rehearsal_for_page(target):
    """The stored rehearsal (51.153) when it is for the version on offer,
    or the running one."""
    try:
        from core.upgrade import rehearsal
        data = rehearsal.current()
        if not data:
            return None
        if data.get('status') != 'running' and (not target or
                                                 (data.get('target') or {}).get('sha') != target.get('sha')):
            return None
        return rehearsal.summary(data)
    except Exception:
        logger.exception('could not read the upgrade rehearsal')
        return None


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def set_update_channel(request):
    """Choose the release channel: which version is recommended, what the
    badge and the nightly timer act on. Saving it never installs anything and
    never hides a version."""
    from core.models import SystemSetting
    from core.upgrade import channels
    channel = request.POST.get('channel', '')
    if channel not in channels.CHANNELS:
        messages.error(request, 'Unknown release channel.')
        return redirect('core:system_updates')
    s = SystemSetting.get_settings()
    if s.update_channel != channel:
        SystemSetting.objects.filter(pk=1).update(update_channel=channel)
        SystemSetting.forget_request_copy()
        AuditLog.objects.create(
            user=request.user, username=request.user.username, action='update',
            object_type='system_setting', object_repr='Release channel',
            description=f'Release channel set to {channel}')
    messages.success(request, {
        'stable': 'Following Official release: signed published releases are recommended.',
        'preview': 'Following Preview / testing: the newest commit on main (unreleased, '
                   'unsigned, pinned by commit) is recommended.',
    }[channel] + ' Nothing was installed; every version stays listed under Available Versions.')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def upgrade_backup_settings(request):
    """Retention for pre-upgrade backups: how many to keep, and how old."""
    from core.models import SystemSetting
    errors = []

    def number(field, label, minimum, maximum):
        raw = (request.POST.get(field) or '').strip()
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            errors.append(f'{label} must be a whole number.')
            return None
        if not minimum <= value <= maximum:
            errors.append(f'{label} must be between {minimum} and {maximum}.')
            return None
        return value

    keep = number('keep', 'Backups to keep', 1, 100)
    max_age = number('max_age_days', 'Maximum age', 1, 3650)
    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect('core:system_updates')
    s = SystemSetting.get_settings()
    before = (s.upgrade_backups_keep, s.upgrade_backups_max_age_days)
    if before != (keep, max_age):
        SystemSetting.objects.filter(pk=1).update(upgrade_backups_keep=keep,
                                                  upgrade_backups_max_age_days=max_age)
        SystemSetting.forget_request_copy()
        AuditLog.objects.create(
            user=request.user, username=request.user.username, action='update',
            object_type='system_setting', object_repr='Upgrade backup retention',
            description=(f"Upgrade backup retention: keep {keep or 'default'}, "
                         f"max age {f'{max_age} days' if max_age else 'none'}"),
            extra_data={'before': {'keep': before[0], 'max_age_days': before[1]},
                        'after': {'keep': keep, 'max_age_days': max_age}})
    messages.success(request, 'Backup retention saved. It is applied by every upgrade, by the daily '
                     'cleanup, and by "Clean up now".')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='20/h', method='POST', block=True)
def upgrade_rehearse(request):
    """Rehearse an update's migrations on a copy of this database (51.153).
    Same permission as Apply. It runs as its own background process
    (`manage.py upgrade_rehearse`); nothing live changes. Only a version the
    page offers can be rehearsed."""
    from core.upgrade import catalog as upgrade_catalog
    from core.upgrade import journal as upgrade_journal, rehearsal
    from core.upgrade.revision import RevisionError, Target
    try:
        target = Target(str(request.POST.get('kind', '')), str(request.POST.get('ref', '')),
                        str(request.POST.get('sha', ''))).validate()
    except RevisionError:
        messages.error(request, 'That is not a valid revision. Reload the page.')
        return redirect('core:system_updates')
    info = UpdateService().check_for_updates(fetch=False)
    offered = info.get('target') or {}
    if (offered.get('kind'), offered.get('ref'), offered.get('sha')) == (target.kind, target.ref, target.sha):
        target.version = offered.get('version') or ''
    else:
        try:
            rows = upgrade_catalog.build(info.get('channels') or {}, check_compat=False)
        except Exception:
            rows = []
        row = upgrade_catalog.find(rows, target.kind, target.ref, target.sha)
        if row is None:
            messages.error(request, f'{target.ref} @ {target.sha[:12]} is not among the versions '
                           'offered now. Check for updates and try again.')
            return redirect('core:system_updates')
        target.version = row.get('version') or ''
    if upgrade_journal.assess()['state'] == 'running':
        messages.error(request, 'An upgrade is running; rehearse after it has finished.')
        return redirect('core:system_updates')
    try:
        rehearsal.start_background(target, user=request.user)
    except rehearsal.RehearsalRefused as e:
        messages.info(request, str(e))
        return redirect('core:system_updates')
    except Exception as e:
        messages.error(request, public_error(e, 'could not start the upgrade rehearsal', log=logger))
        return redirect('core:system_updates')
    AuditLog.objects.create(
        action='update_rehearsal', user=request.user, username=request.user.username,
        description=f'Upgrade rehearsal of {target.ref} @ {target.sha[:12]} started by '
                    f'{request.user.username}',
        extra_data={'target': target.as_dict()})
    messages.success(request, f'Rehearsing {target.ref} on a copy of the database. It runs in the '
                     'background and does not change anything live; reload this page in a few '
                     'minutes for the expected downtime.')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def upgrade_rehearsal_settings(request):
    """Rehearse automatically when the scheduled check finds an update (off by default)."""
    from core.models import SystemSetting
    enabled = request.POST.get('auto_rehearse') == 'on'
    s = SystemSetting.get_settings()
    if s.upgrade_auto_rehearse != enabled:
        SystemSetting.objects.filter(pk=1).update(upgrade_auto_rehearse=enabled)
        SystemSetting.forget_request_copy()
        AuditLog.objects.create(
            user=request.user, username=request.user.username, action='update',
            object_type='system_setting', object_repr='Upgrade rehearsal',
            description=f"Automatic upgrade rehearsal {'on' if enabled else 'off'}",
            extra_data={'before': not enabled, 'after': enabled})
    messages.success(request, 'Saved: new updates are ' + ('rehearsed automatically on a copy of the '
                     'database.' if enabled else 'rehearsed only when you click Rehearse.'))
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='30/h', method='POST', block=True)
def upgrade_backups_prune(request):
    """"Clean up now": apply the retention rules immediately."""
    from core.upgrade import retention
    try:
        removed = retention.prune(trigger='web', user=request.user)
    except retention.RetentionRefused as e:
        messages.error(request, str(e))
        return redirect('core:system_updates')
    if removed:
        messages.success(request, f'Removed {len(removed)} old backup(s).')
    else:
        messages.info(request, 'Nothing to remove: every backup is within the retention rules.')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='60/h', method='POST', block=True)
def upgrade_backup_delete(request):
    """Remove one pre-upgrade backup, named by its directory name."""
    from core.upgrade import retention
    name = request.POST.get('name', '')
    try:
        path = retention.delete(name, user=request.user, trigger='web')
    except retention.RetentionRefused as e:
        messages.error(request, str(e))
        return redirect('core:system_updates')
    messages.success(request, f'Removed the backup {path.rsplit("/", 1)[-1]}.')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='20/h', method='POST', block=True)
def upgrade_preflight_api(request):
    """Run the preflight checks Apply runs first and return them as JSON."""
    from core.upgrade import preflight
    from core.upgrade.revision import RevisionError, Target, fetch, head_sha
    target = None
    t = (UpdateService().check_for_updates().get('target'))
    if t:
        target = Target(t['kind'], t['ref'], t['sha'], t.get('version') or '')
        try:
            fetch(target)   # needed to list the migrations / requirements it brings
        except RevisionError as e:
            return JsonResponse({'checks': [{'name': 'target revision', 'status': 'fail',
                                             'detail': str(e), 'hint': ''}], 'ok': False})
        except Exception as e:
            logger.warning('preflight could not fetch %s: %s', t.get('ref'), e)
    checks = preflight.run(target, installed_sha=head_sha())
    return JsonResponse({'checks': [c.as_dict() for c in checks],
                         'ok': not preflight.failed(checks),
                         'target': t})


def _reviewed_target(request):
    """The (kind, ref, sha) the page sent, validated, or (None, error)."""
    import json as _json
    from core.upgrade.revision import RevisionError, Target
    try:
        body = _json.loads(request.body or b'{}')
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return Target(str(body.get('kind', '')), str(body.get('ref', '')),
                      str(body.get('sha', ''))).validate(), body, None
    except RevisionError:
        # Input validation: say what is wrong without echoing exception text.
        return None, body, 'the kind, ref or sha sent is not a valid revision'


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='40/h', method='POST', block=True)
def upgrade_review_api(request):
    """Review one version before installing it: what it changes (from -> to,
    upgrade / older version / outside the channel), its notes, and every check
    Apply will run first: the revision is fetched and pinned, a release or
    pre-release tag's signature is verified, an older version is checked
    against the database's migrations, and the preflight checks run. Nothing
    is installed and the channel is not changed."""
    from core.upgrade import catalog as upgrade_catalog
    from core.upgrade import journal as upgrade_journal, preflight
    from core.upgrade.revision import RevisionError, fetch, head_sha, verify_release_tag, version_at
    target, body, err = _reviewed_target(request)
    if target is None:
        return JsonResponse({'ok': False, 'message': f'No version was selected ({err}).'}, status=400)
    info = UpdateService().check_for_updates()
    state = info.get('channels') or {}
    assessment = upgrade_journal.assess()
    rows = upgrade_catalog.build(state, upgrade_state=assessment, check_compat=False)
    row = upgrade_catalog.find(rows, target.kind, target.ref, target.sha)
    if row is None:
        return JsonResponse({'ok': False, 'message':
                             f'{target.ref} @ {target.sha[:12]} is not among the versions discovered '
                             'on GitHub (it may have moved). Reload the page.'}, status=404)
    inst = state.get('installed') or {}
    out = {
        'target': {'kind': row['kind'], 'ref': row['ref'], 'sha': row['sha'], 'version': row['version'],
                   'type': row['type'], 'type_label': row['type_label']},
        'from': {'version': inst.get('version') or get_version(), 'sha': inst.get('sha') or ''},
        'relation': row['relation'], 'in_channel': row['in_channel'], 'recommended': row['recommended'],
        'channel': state.get('channel') or 'stable', 'notes': row['notes'], 'url': row['url'],
        'commits': row['commits'], 'signature': row['signature'], 'name': row['name'],
        'date': row['date'], 'date_kind': row['date_kind'], 'checks': [], 'ok': False,
    }
    checks = out['checks']

    def add(name, status, detail, hint=''):
        checks.append({'name': name, 'status': status, 'detail': detail, 'hint': hint})

    if not row['installable']:
        add('eligibility', 'fail', row['reason'])
        return JsonResponse(out)
    try:
        fetch(target)
        add('revision', 'ok', f'fetched {target.ref}; the commit is {target.sha[:12]} as reviewed')
    except RevisionError as e:
        add('revision', 'fail', str(e))
        return JsonResponse(out)
    except Exception as e:
        add('revision', 'fail', f'could not fetch it: {e}')
        return JsonResponse(out)
    if target.kind in ('release', 'prerelease'):
        try:
            add('signature', 'ok', 'tag signed by a trusted release key: ' + verify_release_tag(target))
        except RevisionError as e:
            add('signature', 'fail', str(e))
    else:
        add('signature', 'warn', 'development build: not a release and not signed; pinned to this '
                                 'exact commit')
    try:
        out['target']['version'] = version_at(target.sha) or row['version']
    except RevisionError:
        pass
    if row['relation'] == 'older':
        state_, detail, _ = upgrade_catalog.downgrade_compatibility(target.sha)
        add('compatibility', 'ok' if state_ == 'safe' else 'fail', detail,
            '' if state_ == 'safe' else 'Use a restore point (Rollback) instead.')
    for c in preflight.run(target, installed_sha=head_sha()):
        checks.append(c.as_dict())
    out['ok'] = not any(c['status'] == 'fail' for c in checks)
    return JsonResponse(out)


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
@ratelimit(key='user', rate='5/h', method='POST', block=True)
def root_helper_install(request):
    """One-time install of the root helper, using the operator's sudo password.

    v3.17.597. After this the app runs root actions only through the helper,
    and the helper keeps itself and the root-owned config it manages current
    from signed releases, so this never needs doing again. The password is
    passed to sudo on stdin and not stored or logged.
    """
    if root_helper.is_installed():
        messages.info(request, 'The root helper is already installed.')
        return redirect('core:system_updates')
    password = request.POST.get('sudo_password', '')
    if not password:
        messages.error(request, 'Enter the sudo password for the server account that runs Clientst0r.')
        return redirect('core:system_updates')

    ok, _ = root_helper.bootstrap_with_password(password)
    AuditLog.objects.create(
        user=request.user, username=request.user.username,
        action='system_update' if ok else 'system_update_failed',
        object_type='root_helper', object_repr='Root helper install',
        description='Installed the root helper' if ok else 'Root helper install failed',
    )
    if ok:
        messages.success(request, 'Root helper installed. Old unsafe sudo rules on this server have been disabled.')
    else:
        # Privileged process output must stay out of logs and flash messages.
        logger.error('Root helper install failed.')
        messages.error(request, 'Root helper install failed. Check the password and try again.')
    return redirect('core:system_updates')


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["GET", "POST"])
def check_updates_now(request):
    """
    Force check for updates (bypass cache).
    Staff-only access.

    Only the page's POST checks. A GET lands here when a sign-in sends the
    browser back to this address (the session ran out before "Check now" was
    clicked) or the address is reloaded; it goes to the Updates page instead
    of an error, without checking.
    """
    if request.method != 'POST':
        return redirect('core:system_updates')
    updater = UpdateService()
    update_info = updater.check_for_updates(force_refresh=True)

    # Log the check (best-effort — older DB schemas may not have extra_data column yet)
    try:
        AuditLog.objects.create(
            action='update_check',
            description=f'Manual update check by {request.user.username}',
            user=request.user,
            username=request.user.username,
            extra_data={k: v for k, v in update_info.items() if k != 'channels'}
        )
    except Exception:
        # Likely the legacy schema without `extra_data`. Try the slim row;
        # if THAT fails too, log it — silently swallowing the second failure
        # makes real DB issues invisible during update checks.
        try:
            AuditLog.objects.create(
                action='update_check',
                description=f'Manual update check by {request.user.username}',
                user=request.user,
                username=request.user.username,
            )
        except Exception:
            logger.exception('Failed to write update_check audit log')

    if update_info.get('error'):
        messages.error(request, f"Failed to check for updates: {update_info['error']}"
                       + (' Showing the last successful check.' if update_info.get('stale') else ''))
    elif _upgrade_running():
        messages.info(request, 'An upgrade is in progress. Its progress is shown below; '
                      'nothing else can be installed until it finishes.')
    elif update_info['update_available']:
        d = _describe_target(update_info.get('channels') or {}, update_info['target'])
        messages.success(request, f"Update available: {d['label']}")
    else:
        messages.info(request, 'No newer updates on your selected channel. Every discovered version '
                      'is listed under Available Versions.')

    return redirect('core:system_updates')


def _upgrade_running():
    try:
        from core.upgrade import journal as upgrade_journal
        return upgrade_journal.assess()['state'] == 'running'
    except Exception:
        return False


def _repair_candidate(state, upgrade_state):
    """A newer build that can finish an unfinished upgrade: what the channel
    offers now, else the newest testing build. None when nothing needs
    recovery or nothing newer than the stuck revision is offered. Whether it
    contains the stuck revision is checked here when the commit is already
    local, and always again when the repair runs (core.upgrade.apply)."""
    if not state or not upgrade_state.get('needs_recovery'):
        return None
    stuck = ((upgrade_state.get('journal') or {}).get('target') or {})
    if not stuck.get('sha'):
        return None
    cands = []
    t = state.get('target')
    if t and t.get('sha'):
        cands.append({'kind': t['kind'], 'ref': t['ref'], 'sha': t['sha'],
                      'version': t.get('version') or ''})
    p = state.get('preview')
    if p and p.get('sha'):
        cands.append({'kind': 'preview', 'ref': 'main', 'sha': p['sha'],
                      'version': p.get('version') or ''})
    from core.upgrade.revision import git
    for c in cands:
        if c['sha'] == stuck['sha']:
            continue
        try:
            if git('cat-file', '-e', f"{c['sha']}^{{commit}}", timeout=10).returncode == 0:
                if git('merge-base', '--is-ancestor', stuck['sha'], c['sha'],
                       timeout=10).returncode != 0:
                    continue
                c['contains_checked'] = True
        except Exception:
            logger.exception('could not check the repair candidate')
        return c
    return None


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def repair_update(request):
    """Finish an unfinished upgrade from the browser: "resume" re-runs the
    revision it stopped on; "repair" finishes it with a newer build that
    contains that revision (the fix when the stuck revision itself is
    broken). Both reuse the verified pre-upgrade backup."""
    import json as _json
    import threading
    from core.updater import UpdateService
    from core.update_progress import UpdateProgress
    from core.upgrade import apply as upgrade_apply
    from core.upgrade import journal as upgrade_journal
    try:
        body = _json.loads(request.body or b'{}')
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    mode = body.get('mode')
    if mode not in ('resume', 'repair'):
        return JsonResponse({'status': 'error', 'message': 'Unknown repair action.'}, status=400)
    assessment = upgrade_journal.assess()
    if assessment['state'] == 'running':
        return JsonResponse({'status': 'error', 'message': assessment['message']}, status=409)
    if not assessment['needs_recovery']:
        return JsonResponse({'status': 'error', 'message': 'There is no unfinished upgrade to repair.'},
                            status=409)
    stuck = (assessment.get('journal') or {}).get('target') or {}
    if body.get('stuck_sha') != stuck.get('sha'):
        return JsonResponse({'status': 'error', 'message': 'The unfinished upgrade has changed since '
                             'the page was loaded. Reload the page.'}, status=409)
    retarget = None
    if mode == 'repair':
        reviewed, _, err = _reviewed_target(request)
        if reviewed is None:
            return JsonResponse({'status': 'error', 'message':
                                 f'No reviewed revision was sent ({err}). Reload the page.'}, status=400)
        updater = UpdateService()
        info = updater.check_for_updates(force_refresh=True)
        if info.get('error'):
            return JsonResponse({'status': 'error', 'message':
                                 'Could not confirm with GitHub what is offered right now '
                                 f"({info['error']}), so nothing was started."}, status=503)
        cand = _repair_candidate(info.get('channels') or {}, assessment)
        if not cand or (cand['kind'], cand['ref'], cand['sha']) != (reviewed.kind, reviewed.ref, reviewed.sha):
            return JsonResponse({'status': 'error', 'message':
                                 f'{reviewed.ref} @ {reviewed.sha[:12]} is no longer the build offered '
                                 'for the repair. Reload the page.'}, status=409)
        reviewed.version = cand.get('version') or ''
        retarget = reviewed
    else:
        updater = UpdateService()

    progress = UpdateProgress()
    progress.start(total_steps=upgrade_apply.TOTAL_STEPS)
    user = request.user

    def run():
        try:
            updater.perform_update(user=user, progress_tracker=progress, resume=True,
                                   retarget=retarget,
                                   allow_preview=bool(retarget and retarget.kind == 'preview'),
                                   allow_prerelease=bool(retarget and retarget.kind == 'prerelease'))
        except Exception as e:
            logger.error(f'Upgrade repair failed: {e}')
            progress.finish(success=False, error=str(e))

    threading.Thread(target=run, daemon=True).start()
    try:
        AuditLog.objects.create(
            action='system_update', user=user, username=user.username,
            description=(f"Unfinished upgrade to {stuck.get('ref')} @ {(stuck.get('sha') or '')[:12]}: "
                         + (f'repair with {retarget.ref} @ {retarget.sha[:12]}' if retarget else 'resume')
                         + f' triggered by {user.username}'),
            extra_data={'mode': mode, 'stuck': stuck, 'target': retarget.as_dict() if retarget else None})
    except Exception:
        logger.exception('Failed to write the repair audit log')
    return JsonResponse({'status': 'started'})


@login_required
@user_passes_test(is_superuser)
@require_http_methods(["POST"])
def apply_update(request):
    """
    Start system update using UpdateService with proper progress tracking.
    """
    try:
        from core.updater import UpdateService
        from core.update_progress import UpdateProgress
        from core.upgrade import apply as upgrade_apply
        from core.upgrade import journal as upgrade_journal
        import threading

        # The page shows a specific revision; Apply must install exactly that
        # one. The browser sends back what it showed, and it has to be what
        # this server discovers now -- otherwise the admin reviewed something
        # else, and nothing is started.
        reviewed, body, err = _reviewed_target(request)
        if reviewed is None:
            return JsonResponse({'status': 'error', 'message':
                                 f'No reviewed revision was sent ({err}). Reload the page.'}, status=400)
        updater = UpdateService()
        # Ask GitHub now rather than trusting any stored answer: the page may
        # be minutes old. If GitHub cannot be asked, refuse rather than
        # install from a stale answer.
        info = updater.check_for_updates(force_refresh=True)
        if info.get('error'):
            return JsonResponse({'status': 'error', 'message':
                                 'Could not confirm with GitHub what this channel offers right now '
                                 f"({info['error']}), so nothing was started. Try again in a few "
                                 'minutes.'}, status=503)
        assessment = upgrade_journal.assess()
        if assessment['state'] == 'running' or assessment['needs_recovery']:
            return JsonResponse({'status': 'error', 'message': assessment['message']}, status=409)
        current = (info.get('target') or {})
        flags = {}
        selection = 'recommended'
        if (current.get('kind'), current.get('ref'), current.get('sha')) == \
                (reviewed.kind, reviewed.ref, reviewed.sha):
            reviewed.version = current.get('version') or ''
        elif body.get('recommended'):
            # "Update now" on the channel's recommendation, which has moved
            # on since the page loaded: show the new one for review.
            return JsonResponse({'status': 'error', 'reason': 'target_changed',
                                 'target': current or None, 'message':
                                 'What this channel offers has changed since the page was loaded '
                                 f"(now: {current.get('ref') or 'nothing'} "
                                 f"{(current.get('sha') or '')[:12]}). Reload the page and review it "
                                 'again.'}, status=409)
        else:
            # A version the admin picked from Available Versions, inside or
            # outside the channel: it must be one discovery offers now and
            # eligible; out-of-channel and older ones need their own
            # confirmation. The configured channel is not changed.
            from core.upgrade import catalog as upgrade_catalog
            state = info.get('channels') or {}
            rows = upgrade_catalog.build(state, upgrade_state=assessment, check_compat=False)
            row = upgrade_catalog.find(rows, reviewed.kind, reviewed.ref, reviewed.sha)
            if row is None:
                dev = next((r for r in rows if r['type'] == 'development'), None)
                if current:
                    # What was reviewed is gone (re-tagged, or main moved):
                    # show what the channel recommends now, for review.
                    return JsonResponse({'status': 'error', 'reason': 'target_changed',
                                         'target': current, 'message':
                                         f'{reviewed.ref} @ {reviewed.sha[:12]} is no longer offered '
                                         f"(now recommended: {current.get('ref')} "
                                         f"{(current.get('sha') or '')[:12]}). Review it again."},
                                        status=409)
                if reviewed.kind == 'preview' and dev:
                    return JsonResponse({'status': 'error', 'reason': 'target_changed',
                                         'target': {'kind': 'preview', 'ref': 'main', 'sha': dev['sha'],
                                                    'version': dev['version']},
                                         'message': 'main has moved since the page was loaded (now '
                                                    f"{dev['sha'][:12]}). Review the new build."},
                                        status=409)
                return JsonResponse({'status': 'error', 'reason': 'not_offered', 'message':
                                     f'{reviewed.ref} @ {reviewed.sha[:12]} is not among the versions '
                                     'GitHub offers now, so nothing was started. Reload the page.'},
                                    status=409)
            if not row['installable']:
                return JsonResponse({'status': 'error', 'reason': 'not_installable',
                                     'message': f"{row['ref']} cannot be installed: {row['reason']}"},
                                    status=409)
            if not row['in_channel'] and not body.get('confirm_out_of_channel'):
                return JsonResponse({'status': 'error', 'reason': 'confirm_required', 'message':
                                     f"{row['ref']} is outside the {info.get('channel')} channel; "
                                     'confirm installing it.'}, status=400)
            if row['relation'] == 'older' and not body.get('confirm_downgrade'):
                return JsonResponse({'status': 'error', 'reason': 'confirm_required', 'message':
                                     f"{row['ref']} is older than the installed version; confirm "
                                     'installing an older version.'}, status=400)
            reviewed.version = row['version']
            flags = {'allow_preview': reviewed.kind == 'preview' and not row['in_channel'],
                     'allow_prerelease': reviewed.kind == 'prerelease' and not row['in_channel'],
                     'allow_downgrade': row['relation'] == 'older'}
            selection = 'older version' if row['relation'] == 'older' else (
                'outside the channel' if not row['in_channel'] else 'selected')

        # Initialize progress tracker
        progress = UpdateProgress()
        progress.start(total_steps=upgrade_apply.TOTAL_STEPS)

        def run_update():
            try:
                updater.perform_update(user=request.user, progress_tracker=progress,
                                       target=reviewed, **flags)
            except Exception as e:
                logger.error(f"Update failed: {e}")
                progress.finish(success=False, error=str(e))

        update_thread = threading.Thread(target=run_update)
        update_thread.daemon = True
        update_thread.start()

        # Log the action (best-effort)
        try:
            AuditLog.objects.create(
                action='system_update',
                description=(f'Update to {reviewed.ref} @ {reviewed.sha[:12]} ({selection}) '
                             f'triggered by {request.user.username}'),
                user=request.user,
                username=request.user.username,
                extra_data={'target': reviewed.as_dict(), 'selection': selection, **flags},
            )
        except Exception:
            pass

        return JsonResponse({
            'status': 'started',
            'message': 'Update in progress...'
        })

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': public_error(e, 'apply_update failed', log=logger)
        }, status=500)


@_json_superuser_required
def update_status_api(request):
    """
    API endpoint for checking update status (for AJAX polling).
    Staff-only access.
    """
    update_info = UpdateService().check_for_updates(fetch=False)   # polled: never GitHub
    out = {k: v for k, v in update_info.items() if k != 'channels'}
    out['upgrade_running'] = _upgrade_running()
    if update_info.get('target'):
        out['target_label'] = _describe_target(update_info.get('channels') or {},
                                               update_info['target'])['label']
    return JsonResponse(out)


@_json_superuser_required
@require_http_methods(["POST"])
@ratelimit(key='user', rate='60/h', method='POST', block=True)
def update_refresh_api(request):
    """The Updates page's background check. It asks GitHub only when the
    stored answer is older than channels.PAGE_REFRESH_AFTER (or predates the
    last upgrade), so every open page together costs GitHub at most one
    check per few minutes; otherwise it returns the stored answer. Never
    while an upgrade runs. The page renders first and never waits for this."""
    from core.upgrade import channels
    running = _upgrade_running()
    due = not running and channels.refresh_due()
    update_info = UpdateService().check_for_updates(force_refresh=True) if due \
        else UpdateService().check_for_updates(fetch=False)
    out = {k: v for k, v in update_info.items() if k != 'channels'}
    out['upgrade_running'] = running
    out['refreshed'] = due
    if update_info.get('target'):
        out['target_label'] = _describe_target(update_info.get('channels') or {},
                                               update_info['target'])['label']
    return JsonResponse(out)


@_json_superuser_required
def update_progress_api(request):
    """
    API endpoint for checking update progress (for AJAX polling).
    Staff-only access.
    """
    import time as _time
    from core.update_progress import UpdateProgress
    progress = UpdateProgress().get_progress()
    # The page measures elapsed time against the server's clock, not the
    # browser's (they need not agree).
    progress['now'] = _time.time()
    return JsonResponse(progress)


@login_required
@user_passes_test(is_superuser)
def version_diagnostic(request):
    """
    Diagnostic endpoint to debug version mismatch issues.
    Shows: file content vs Python import vs worker reports
    """
    import subprocess
    import os
    from django.conf import settings

    diagnostics = {}

    # 1. Read version.py file directly
    version_file = os.path.join(settings.BASE_DIR, 'config', 'version.py')
    try:
        with open(version_file, 'r') as f:
            content = f.read()
            for line in content.split('\n'):
                if line.strip().startswith('VERSION ='):
                    diagnostics['file_content'] = line.strip()
                    break
    except Exception as e:
        diagnostics['file_content'] = public_error(e, 'Error reading file', log=logger)

    # 2. Python import (current process)
    try:
        from config.version import VERSION
        diagnostics['python_import'] = f"VERSION = '{VERSION}'"
    except Exception as e:
        diagnostics['python_import'] = public_error(e, 'Error importing', log=logger)

    # 3. Force reload and check again
    try:
        import importlib
        import config.version
        importlib.reload(config.version)
        diagnostics['python_reload'] = f"VERSION = '{config.version.VERSION}'"
    except Exception as e:
        diagnostics['python_reload'] = public_error(e, 'Error reloading', log=logger)

    # 4. UpdateService reports
    try:
        updater = UpdateService()
        diagnostics['update_service'] = f"VERSION = '{updater.current_version}'"
    except Exception as e:
        diagnostics['update_service'] = public_error(e, 'Error', log=logger)

    # 5. Git info
    try:
        result = subprocess.run(['git', 'log', '-1', '--oneline'],
                               capture_output=True, text=True, cwd=settings.BASE_DIR)
        diagnostics['git_commit'] = result.stdout.strip()
    except Exception as e:
        diagnostics['git_commit'] = public_error(e, 'Error', log=logger)

    # 6. Check for .pyc files
    try:
        pyc_path = os.path.join(settings.BASE_DIR, 'config', '__pycache__', 'version.cpython-312.pyc')
        if os.path.exists(pyc_path):
            import time
            mtime = os.path.getmtime(pyc_path)
            diagnostics['pyc_file'] = f"Exists (modified: {time.ctime(mtime)})"
        else:
            diagnostics['pyc_file'] = "Not found"
    except Exception as e:
        diagnostics['pyc_file'] = public_error(e, 'Error', log=logger)

    return JsonResponse(diagnostics, json_dumps_params={'indent': 2})
