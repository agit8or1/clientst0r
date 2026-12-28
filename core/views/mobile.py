"""Mobile app builds and downloads, browser extension download.

core.views.mobile: moved verbatim from core/views.py (roadmap 153.71).
"""
import html as _html

from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.conf import settings
from django.templatetags.static import static
from config.version import get_version
from audit.models import AuditLog
from .common import BOOTSTRAP_CSS, _superuser_test, logger


@login_required
@user_passes_test(_superuser_test)
def mobile_app_build_progress(request, app_type):
    """
    JSON progress endpoint for the live build status page (v3.17.431).
    Counts `> Task :` lines in the build log to compute a percentage
    against an empirical total (~588 for this app on first build).
    Polled every ~1.5s by the building page's JS so the user sees
    smooth progress instead of a 5-second-meta-refresh stutter.
    """
    import os
    import json as _json
    import re as _re
    import time as _time
    from django.conf import settings as dj_settings
    from django.http import JsonResponse

    if app_type not in ('android', 'ios'):
        return JsonResponse({'error': 'invalid app_type'}, status=400)

    builds_dir = os.path.join(dj_settings.BASE_DIR, 'mobile-app', 'builds')
    status_path = os.path.join(builds_dir, f'{app_type}_build_status.json')
    log_path = os.path.join(builds_dir, f'{app_type}_build.log')
    apk_path = os.path.join(
        builds_dir, 'clientst0r.apk' if app_type == 'android' else 'clientst0r.ipa'
    )

    state = {'status': 'idle', 'message': '', 'started_at': None}
    if os.path.exists(status_path):
        try:
            with open(status_path) as fh:
                sd = _json.load(fh)
            state['status'] = sd.get('status', 'idle')
            state['message'] = sd.get('message', '')
            state['started_at'] = sd.get('timestamp')
        except (OSError, ValueError):
            pass

    # APK already exists → done.
    if os.path.exists(apk_path):
        state['status'] = 'complete'

    tasks_seen = 0
    last_task = ''
    log_tail_lines = []
    if os.path.exists(log_path):
        try:
            with open(log_path) as fh:
                raw = fh.read()
            lines = [ln for ln in raw.split('\n') if ln.strip()]
            for ln in lines:
                if _re.match(r'^>\s+Task\s+:', ln):
                    tasks_seen += 1
                    last_task = ln
            log_tail_lines = lines[-30:]
        except OSError:
            pass

    # Empirical total task count from the v3.17.427 successful build.
    # If we ever see more, bump expected_total to that.
    expected_total = max(588, tasks_seen)
    pct = 0
    if state['status'] == 'complete':
        pct = 100
    elif tasks_seen > 0:
        pct = min(99, int((tasks_seen / expected_total) * 100))

    elapsed = 0
    if state.get('started_at'):
        try:
            elapsed = max(0, int(_time.time() - float(state['started_at'])))
        except (TypeError, ValueError):
            elapsed = 0

    return JsonResponse({
        'status': state['status'],
        'message': state['message'],
        'tasks_seen': tasks_seen,
        'tasks_total_est': expected_total,
        'percent': pct,
        'current_task': last_task,
        'elapsed_s': elapsed,
        'log_tail': log_tail_lines,
    })


@login_required
@user_passes_test(_superuser_test)
def mobile_apps_admin(request):
    """
    Admin landing page for mobile-app sideload distribution.
    Lists Android APK + iOS IPA download status with sideload
    instructions for each platform. Linked from the Admin nav
    dropdown so superusers / staff can hand the apps to techs
    in the field without going through Apple/Google stores.

    POST ?action=rebuild&platform=android — wipes the cached
    binary + status files so the next click on Build/Download
    triggers a fresh compile from the current `mobile/` source
    tree (added v3.17.397 because the cached Feb-2026 APK kept
    being re-served instead of rebuilt).
    """
    import os
    import json
    import datetime as _dt
    from django.conf import settings as dj_settings

    builds_dir = os.path.join(dj_settings.BASE_DIR, 'mobile-app', 'builds')
    os.makedirs(builds_dir, exist_ok=True)

    if request.method == 'POST' and request.POST.get('action') == 'rebuild':
        platform = request.POST.get('platform', '').strip()
        if platform in ('android', 'ios'):
            removed = []
            for fname in (
                f'clientst0r.{"apk" if platform == "android" else "ipa"}',
                f'{platform}_build_status.json',
                f'{platform}_build.log',
            ):
                fpath = os.path.join(builds_dir, fname)
                if os.path.exists(fpath):
                    try:
                        os.remove(fpath)
                        removed.append(fname)
                    except OSError:
                        pass
            AuditLog.objects.create(
                user=request.user,
                action='mobile_app_rebuild_requested',
                object_type='mobile_app',
                description=f'Wiped cached {platform} build artifacts: {", ".join(removed) or "nothing — already clean"}',
            )
            messages.success(
                request,
                f'Cleared cached {platform} build. Click "Build & download {platform.upper()}" to start a fresh build from the latest source.',
            )
        return redirect('core:mobile_apps_admin')

    def _build_state(app_type, filename):
        binary_path = os.path.join(builds_dir, filename)
        status_path = os.path.join(builds_dir, f'{app_type}_build_status.json')
        state = {
            'available': os.path.exists(binary_path),
            'size_mb': None,
            'mtime': None,
            'status': 'idle',
            'message': '',
        }
        if state['available']:
            try:
                st = os.stat(binary_path)
                state['size_mb'] = round(st.st_size / (1024 * 1024), 1)
                state['mtime'] = _dt.datetime.fromtimestamp(
                    st.st_mtime, tz=_dt.timezone.utc,
                )
            except OSError:
                pass
        if os.path.exists(status_path):
            try:
                with open(status_path, 'r') as fh:
                    sd = json.load(fh)
                state['status'] = sd.get('status', 'idle')
                state['message'] = sd.get('message', '')
            except (OSError, ValueError):
                pass
        return state

    return render(request, 'core/mobile_apps_admin.html', {
        'android': _build_state('android', 'clientst0r.apk'),
        'ios': _build_state('ios', 'clientst0r.ipa'),
        'has_new_codebase': os.path.isdir(
            os.path.join(dj_settings.BASE_DIR, 'mobile')
        ),
    })


@login_required
def download_mobile_app(request, app_type):
    """
    Serve mobile app downloads or auto-build if not available.
    Automatically triggers build process when apps don't exist.
    """
    import os
    import json
    import subprocess
    import time
    from django.conf import settings
    from django.http import FileResponse, Http404, HttpResponse

    # CSP nonce for the inline <script> blocks in the hand-built pages below.
    _nonce = getattr(request, '_csp_nonce', None)
    csp_nonce = str(_nonce) if _nonce is not None else ''

    # Define mobile app paths
    MOBILE_APP_DIR = os.path.join(settings.BASE_DIR, 'mobile-app', 'builds')
    os.makedirs(MOBILE_APP_DIR, exist_ok=True)

    if app_type == 'android':
        apk_path = os.path.join(MOBILE_APP_DIR, 'clientst0r.apk')
        status_file = os.path.join(MOBILE_APP_DIR, 'android_build_status.json')

        # v3.17.429 — single-button rebuild. ?rebuild=1 wipes the cached
        # APK + status + log so the rest of this view's flow falls through
        # to a fresh build kickoff. Replaces the separate POST /core/mobile-apps/
        # `action=rebuild` round-trip that the user had to do before.
        if request.GET.get('rebuild') == '1':
            for fpath in (apk_path, status_file,
                          os.path.join(MOBILE_APP_DIR, 'android_build.log')):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
            AuditLog.objects.create(
                user=request.user,
                action='mobile_app_rebuild_requested',
                object_type='mobile_app',
                description='Wiped cached android build artifacts via single-button rebuild',
            )
            # Fall through — APK is gone, no status file, will trigger build.

        # Check if APK exists
        if os.path.exists(apk_path):
            # Serve the APK file
            response = FileResponse(
                open(apk_path, 'rb'),
                content_type='application/vnd.android.package-archive'
            )
            response['Content-Disposition'] = 'attachment; filename="Clientst0r.apk"'

            # Log download
            AuditLog.objects.create(
                user=request.user,
                action='mobile_app_download',
                object_type='mobile_app',
                description=f'Downloaded Android APK'
            )

            return response

        # Check if build is in progress
        if os.path.exists(status_file):
            with open(status_file, 'r') as f:
                status_data = json.load(f)

            # v3.17.423 — stale-status detection. If neither status file
            # nor log file has been touched in 5+ minutes while marked
            # as "building", the build process died (gunicorn restart,
            # OOM, etc.) — flip to 'failed' so the user can retry.
            log_file = os.path.join(MOBILE_APP_DIR, f'{app_type}_build.log')
            try:
                last_status = os.path.getmtime(status_file)
                last_log = (
                    os.path.getmtime(log_file)
                    if os.path.exists(log_file) else 0
                )
                quiet_secs = time.time() - max(last_status, last_log)
                if (status_data.get('status') == 'building'
                        and quiet_secs > 300):
                    minutes = int(quiet_secs / 60)
                    status_data['status'] = 'failed'
                    status_data['message'] = (
                        f'Build process appears to have died (no log activity '
                        f'for {minutes} min). Most likely cause: gunicorn was '
                        'restarted while the build was running. Click Retry '
                        'to start a fresh build.'
                    )
                    with open(status_file, 'w') as f:
                        json.dump(status_data, f)
            except OSError:
                pass

            if status_data['status'] == 'building':
                # Read build log for real-time progress
                log_file = os.path.join(MOBILE_APP_DIR, f'{app_type}_build.log')
                build_log = ''
                if os.path.exists(log_file):
                    with open(log_file, 'r') as f:
                        build_log = f.read()
                        # v3.17.427 — widened filter. Previously stripped all
                        # `> Task :` lines (Gradle's actual progress) so the
                        # page looked frozen even while Gradle ran for
                        # minutes. Now keep almost everything and drop only
                        # npm-warn noise.
                        log_lines = []
                        for line in build_log.split('\n'):
                            stripped = line.strip()
                            if not stripped:
                                continue
                            low = stripped.lower()
                            if low.startswith('npm warn') or low.startswith('warning:'):
                                continue
                            log_lines.append(line)
                        # Show the last 60 lines so the page conveys ongoing
                        # work — gradle emits many `> Task :` lines.
                        build_log = '\n'.join(log_lines[-60:]) if len(log_lines) > 60 else '\n'.join(log_lines)
                        if not build_log.strip():
                            build_log = 'Build in progress…'

                # Build in progress - show status page with live log
                # v3.17.431 — replaced the 5-second meta-refresh with JS that
                # polls /core/mobile-apps/build-progress/android/ every 1.5s
                # and updates the progress bar + log live. Bar is driven by
                # `> Task :` line count vs an empirical total (~588 for this
                # app), so the percentage is real, not a striped-only animation.
                progress_url = '/core/mobile-apps/build-progress/android/'
                return HttpResponse(f"""
                    <!DOCTYPE html>
                    <html>
                    <head>
                        <title>Building Android App - Clientst0r</title>
                        <meta charset="UTF-8">
                        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                        <meta http-equiv="Pragma" content="no-cache">
                        <meta http-equiv="Expires" content="0">
                        <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                        <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                            body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                            .container {{ max-width: 1200px; margin: 30px auto; padding: 20px; }}
                            .spinner {{ border: 5px solid #30363d; border-top: 5px solid #58a6ff; box-shadow: 0 0 10px rgba(88, 166, 255, 0.3); border-radius: 50%; width: 40px; height: 40px; animation: spin 1s linear infinite; display: inline-block; vertical-align: middle; margin-right: 15px; }}
                            @keyframes spin {{ 0% {{ transform: rotate(0deg); }} 100% {{ transform: rotate(360deg); }} }}
                            .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; margin-bottom: 20px; }}
                            h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                            p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                            strong {{ color: #ffffff; }}
                            .text-muted {{ color: #8b949e !important; }}
                            h1 {{ color: #58a6ff; }}
                            .log-container {{ background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 18px; max-height: 480px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 12.5px; line-height: 1.45; color: #c9d1d9; white-space: pre-wrap; word-break: break-word; }}
                            .progress-bar-container {{ width: 100%; height: 18px; background: #30363d; border-radius: 6px; overflow: hidden; margin: 20px 0 8px; position: relative; }}
                            .progress-bar {{ height: 100%; background: linear-gradient(90deg, #2ea043, #3fb950); transition: width 0.5s ease; }}
                            .progress-bar.indeterminate {{ background: linear-gradient(90deg, #58a6ff, #79c0ff, #58a6ff); background-size: 200% 100%; animation: progressSlide 2s linear infinite; }}
                            @keyframes progressSlide {{ 0% {{ background-position: 100% 0; }} 100% {{ background-position: -100% 0; }} }}
                            .progress-meta {{ display: flex; justify-content: space-between; font-size: 0.9rem; color: #8b949e; }}
                            .current-task {{ font-family: 'Courier New', monospace; font-size: 0.85rem; color: #79c0ff; padding: 8px 12px; background: rgba(88,166,255,0.08); border-left: 3px solid #58a6ff; border-radius: 3px; word-break: break-all; }}
                        </style>
                    </head>
                    <body>
                        <div class="container">
                            <div class="card">
                                <div class="bs-1 status-header">
                                    <div class="spinner"></div>
                                    <h1 class="bs-2">Building Android App…</h1>
                                </div>
                                <p class="lead text-center" id="status-msg"><strong>Status:</strong> <span id="status-text">{_html.escape(str(status_data['message']))}</span></p>

                                <div class="progress-bar-container">
                                    <div id="progress-bar" class="bs-3 progress-bar indeterminate"></div>
                                </div>
                                <div class="progress-meta">
                                    <span><strong id="progress-pct">0%</strong> · <span id="task-count">0</span> tasks</span>
                                    <span>Elapsed: <strong id="elapsed-time" class="bs-4">0m 00s</strong></span>
                                </div>

                                <div id="current-task-row" class="bs-6" hidden>
                                    <p class="bs-5 text-muted">Current task:</p>
                                    <div id="current-task" class="current-task">—</div>
                                </div>

                                <p class="bs-6 text-center text-muted"><small>Auto-updates every 1.5s • You can close this tab</small></p>
                            </div>

                            <div class="card">
                                <h3 class="bs-7">📝 Build Progress Log</h3>
                                <div id="log-container" class="log-container">{_html.escape(build_log) if build_log else 'Waiting for build to start…'}</div>
                                <p class="bs-8 text-muted text-center"><small>Live tail · <a href="/core/mobile-apps/" class="bs-9">View Mobile Apps page</a></small></p>
                            </div>
                        </div>

                        <script nonce="{csp_nonce}">
                            (function() {{
                                var progressUrl = '{progress_url}';
                                var pollInterval = 1500;
                                var startedAt = null;

                                function fmtElapsed(seconds) {{
                                    var s = Math.max(0, Math.floor(seconds || 0));
                                    var m = Math.floor(s / 60);
                                    var ss = s % 60;
                                    return m + 'm ' + (ss < 10 ? '0' : '') + ss + 's';
                                }}

                                function poll() {{
                                    fetch(progressUrl + '?_=' + Date.now(), {{cache: 'no-store'}})
                                        .then(function(r) {{ return r.ok ? r.json() : null; }})
                                        .then(function(d) {{
                                            if (!d) {{ setTimeout(poll, pollInterval); return; }}
                                            // Status text
                                            var st = document.getElementById('status-text');
                                            if (st) st.textContent = d.message || ('Tasks: ' + d.tasks_seen);
                                            // Bar
                                            var bar = document.getElementById('progress-bar');
                                            var pctEl = document.getElementById('progress-pct');
                                            var taskEl = document.getElementById('task-count');
                                            if (bar) {{
                                                bar.style.width = (d.percent || 0) + '%';
                                                if (d.percent && d.percent > 0) {{
                                                    bar.classList.remove('indeterminate');
                                                }}
                                            }}
                                            if (pctEl) pctEl.textContent = (d.percent || 0) + '%';
                                            if (taskEl) taskEl.textContent = d.tasks_seen + ' / ~' + d.tasks_total_est;
                                            // Elapsed
                                            var el = document.getElementById('elapsed-time');
                                            if (el) el.textContent = fmtElapsed(d.elapsed_s);
                                            // Current task
                                            var ctRow = document.getElementById('current-task-row');
                                            var ct = document.getElementById('current-task');
                                            if (ct && d.current_task) {{
                                                ct.textContent = d.current_task;
                                                if (ctRow) ctRow.hidden = false;
                                            }}
                                            // Log tail
                                            if (d.log_tail && d.log_tail.length) {{
                                                var lc = document.getElementById('log-container');
                                                if (lc) {{
                                                    lc.textContent = d.log_tail.join('\\n');
                                                    lc.scrollTop = lc.scrollHeight;
                                                }}
                                            }}
                                            // State transitions
                                            if (d.status === 'complete') {{
                                                window.location.href = '/core/download-mobile-app/android/';
                                                return;
                                            }} else if (d.status === 'failed') {{
                                                window.location.reload();
                                                return;
                                            }}
                                            setTimeout(poll, pollInterval);
                                        }})
                                        .catch(function() {{ setTimeout(poll, pollInterval); }});
                                }}
                                poll();
                            }})();
                        </script>
                    </body>
                    </html>
                """, content_type='text/html; charset=utf-8')

            elif status_data['status'] == 'complete':
                # Build complete but file not downloaded yet
                return HttpResponse(f"""
                    <!DOCTYPE html>
                    <html>
                    <head>
                        <title>Android App Build Complete - Clientst0r</title>
                        <meta charset="UTF-8">
                        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                        <meta http-equiv="Pragma" content="no-cache">
                        <meta http-equiv="Expires" content="0">
                        <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                        <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                            body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                            .container {{ max-width: 800px; margin: 50px auto; padding: 40px; }}
                            .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; }}
                            h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                            p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                            strong {{ color: #ffffff; }}
                            .text-muted {{ color: #8b949e !important; }}
                            h1 {{ color: #3fb950; }}
                            code {{ background: #30363d; padding: 2px 6px; border-radius: 3px; color: #ffa657; }}
                        </style>
                    </head>
                    <body>
                        <div class="container">
                            <div class="card">
                                <h1>&#x2705; Android App Build Complete!</h1>
                                <p class="lead">{_html.escape(str(status_data['message']))}</p>
                                <hr>
                                <h5>Next Steps:</h5>
                                <ol class="text-start">
                                    <li>Download the APK from the URL above</li>
                                    <li>Place it at: <code>~/clientst0r/mobile-app/builds/clientst0r.apk</code></li>
                                    <li>Refresh this page to download</li>
                                </ol>
                                <hr>
                                <a href="#" onclick="history.back(); return false;" class="btn btn-secondary">&larr; Go Back</a>
                                <a href="#" onclick="location.reload(); return false;" class="btn btn-primary">Refresh Page</a>
                            </div>
                        </div>
                    </body>
                    </html>
                """, content_type='text/html; charset=utf-8')

            elif status_data['status'] == 'failed':
                # v3.17.429 — Show the actual failure with build log so the
                # user can see WHY it failed. Previously we deleted the
                # status file and rendered a generic "Not Created Yet" page,
                # which discarded the error. The page no longer auto-refreshes
                # so the error stays put until the user explicitly retries.
                if request.GET.get('retry') == '1':
                    # Clear status and trigger new build
                    try:
                        os.remove(status_file)
                    except OSError:
                        pass
                    # Fall through to trigger build below
                else:
                    # Read the build log so we can show what actually failed.
                    log_file = os.path.join(MOBILE_APP_DIR, f'{app_type}_build.log')
                    fail_log = ''
                    if os.path.exists(log_file):
                        try:
                            with open(log_file, 'r') as f:
                                raw = f.read()
                            lines = [ln for ln in raw.split('\n') if ln.strip()]
                            fail_log = '\n'.join(lines[-80:])
                        except OSError:
                            fail_log = '(could not read build log)'
                    else:
                        fail_log = '(no build log on disk)'

                    err_msg = status_data.get('message') or 'Build failed.'
                    # Escape HTML in the log so error markers show as text
                    safe_log = _html.escape(fail_log)
                    safe_msg = _html.escape(err_msg)
                    return HttpResponse(f"""
                        <!DOCTYPE html>
                        <html>
                        <head>
                            <title>Android Build Failed - Clientst0r</title>
                            <meta charset="UTF-8">
                            <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                            <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                            <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                                body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                                .container {{ max-width: 1100px; margin: 30px auto; padding: 20px; }}
                                .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 25px; margin-bottom: 20px; }}
                                .card.danger {{ border-color: #da3633; }}
                                h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                                h1 {{ color: #f85149; margin-top: 0; }}
                                p, .lead {{ color: #c9d1d9; }}
                                .text-muted {{ color: #8b949e !important; }}
                                .btn-retry {{ background: #238636; border: 1px solid #2ea043; color: white; padding: 10px 24px; font-size: 16px; border-radius: 6px; text-decoration: none; display: inline-block; margin-right: 10px; }}
                                .btn-retry:hover {{ background: #2ea043; color: white; }}
                                .btn-secondary {{ background: #30363d; border: 1px solid #484f58; color: white; padding: 10px 24px; font-size: 16px; border-radius: 6px; text-decoration: none; display: inline-block; margin-right: 10px; }}
                                .btn-secondary:hover {{ background: #484f58; color: white; }}
                                .log-container {{ background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 18px; max-height: 520px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 12.5px; line-height: 1.45; color: #c9d1d9; white-space: pre-wrap; word-break: break-word; }}
                                .err-msg {{ background: #2d1010; border-left: 4px solid #f85149; padding: 12px 16px; margin: 15px 0; border-radius: 4px; color: #ffa198; }}
                            </style>
                            <script nonce="{csp_nonce}">
                                // Auto-scroll log to bottom on load
                                window.addEventListener('load', function() {{
                                    var c = document.getElementById('log-container');
                                    if (c) c.scrollTop = c.scrollHeight;
                                }});
                            </script>
                        </head>
                        <body>
                            <div class="container">
                                <div class="card danger">
                                    <h1>❌ Android Build Failed</h1>
                                    <div class="err-msg"><strong>Error:</strong> {safe_msg}</div>
                                    <p class="bs-10 text-muted">The build log is below. Read the last lines for the actual cause — usually a Gradle, NDK, or expo-modules error.</p>
                                    <div class="bs-11">
                                        <a href="?retry=1" class="btn-retry">🔁 Retry build</a>
                                        <a href="/core/mobile-apps/" class="btn-secondary">← Back to Mobile Apps</a>
                                    </div>
                                </div>

                                <div class="card">
                                    <h3 class="bs-12">📝 Build Log (last 80 non-blank lines)</h3>
                                    <div id="log-container" class="log-container">{safe_log if safe_log else '(empty)'}</div>
                                </div>
                            </div>
                        </body>
                        </html>
                    """, content_type='text/html; charset=utf-8')

        # v3.17.423 — detach the build into its own process group / session
        # so it survives a gunicorn restart. Previously the daemon-thread +
        # subprocess.run setup made the build a child of the gunicorn worker;
        # any subsequent `systemctl reload clientst0r-gunicorn.service` would
        # SIGTERM the worker's process tree and kill the gradle build mid-
        # flight, leaving the status file stuck on "building" forever.
        #
        # Use start_new_session=True (Python wrapper around setsid()) so the
        # subprocess becomes its own session leader, detached from the gunicorn
        # worker's controlling terminal + process group.
        venv_python = os.path.join(settings.BASE_DIR, 'venv', 'bin', 'python')
        try:
            from core import detached   # kept until it exits (117.130)
            detached.spawn(
                [venv_python, 'manage.py', 'build_mobile_app', 'android'],
                cwd=settings.BASE_DIR,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except Exception as exc:
            logger.error(f'Failed to launch detached build: {exc}')

        # Log build initiation
        AuditLog.objects.create(
            user=request.user,
            action='mobile_app_build_started',
            object_type='mobile_app',
            description=f'Started Android APK build'
        )

        # Return building status page with log viewer
        current_time = time.time()
        return HttpResponse(f"""
            <!DOCTYPE html>
            <html>
            <head>
                <title>Building Android App - Clientst0r</title>
                <meta charset="UTF-8">
                <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                <meta http-equiv="Pragma" content="no-cache">
                <meta http-equiv="Expires" content="0">
                <meta http-equiv="refresh" content="5">
                <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                    body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                    .container {{ max-width: 1200px; margin: 30px auto; padding: 20px; }}
                    .spinner {{ border: 5px solid #30363d; border-top: 5px solid #58a6ff; box-shadow: 0 0 10px rgba(88, 166, 255, 0.3); border-radius: 50%; width: 40px; height: 40px; animation: spin 1s linear infinite; display: inline-block; vertical-align: middle; margin-right: 15px; }}
                    @keyframes spin {{ 0% {{ transform: rotate(0deg); }} 100% {{ transform: rotate(360deg); }} }}
                    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; margin-bottom: 20px; }}
                    h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                    p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                    strong {{ color: #ffffff; }}
                    .text-muted {{ color: #8b949e !important; }}
                    h1 {{ color: #58a6ff; }}
                    .log-container {{ background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 20px; max-height: 500px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 13px; line-height: 1.5; color: #c9d1d9; }}
                    .log-container::-webkit-scrollbar {{ width: 10px; }}
                    .log-container::-webkit-scrollbar-track {{ background: #161b22; }}
                    .log-container::-webkit-scrollbar-thumb {{ background: #30363d; border-radius: 5px; }}
                    .status-header {{ display: flex; align-items: center; justify-content: center; margin-bottom: 20px; }}
                    .progress-bar-container {{ width: 100%; height: 8px; background: #30363d; border-radius: 4px; overflow: hidden; margin: 20px 0; }}
                    .progress-bar {{ height: 100%; background: linear-gradient(90deg, #58a6ff, #79c0ff, #58a6ff); background-size: 200% 100%; animation: progressSlide 2s linear infinite; }}
                    @keyframes progressSlide {{ 0% {{ background-position: 100% 0; }} 100% {{ background-position: -100% 0; }} }}
                </style>
                <script nonce="{csp_nonce}">
                    window.onload = function() {{
                        var logContainer = document.getElementById('log-container');
                        if (logContainer) {{
                            logContainer.scrollTop = logContainer.scrollHeight;
                        }}

                        // Show elapsed time with live updates
                        var startTime = {current_time} * 1000;
                        console.log('Build start time:', new Date(startTime));
                        console.log('Current time:', new Date());

                        function updateElapsedTime() {{
                            var elapsed = Math.floor((Date.now() - startTime) / 1000);
                            if (elapsed < 0) elapsed = 0;
                            var minutes = Math.floor(elapsed / 60);
                            var seconds = elapsed % 60;
                            var elapsedText = minutes + 'm ' + (seconds < 10 ? '0' : '') + seconds + 's';
                            var elapsedElement = document.getElementById('elapsed-time');
                            if (elapsedElement) {{
                                elapsedElement.textContent = elapsedText;
                                elapsedElement.style.color = '#58a6ff';  // Ensure visibility
                            }}
                        }}

                        // Start immediately and update every second
                        updateElapsedTime();
                        setInterval(updateElapsedTime, 1000);

                        // Also show page refresh countdown
                        var refreshIn = 5;
                        setInterval(function() {{
                            refreshIn--;
                            if (refreshIn <= 0) refreshIn = 5;
                            var refreshElement = document.getElementById('refresh-countdown');
                            if (refreshElement) refreshElement.textContent = refreshIn;
                        }}, 1000);
                    }};
                </script>
            </head>
            <body>
                <div class="container">
                    <div class="card">
                        <div class="status-header">
                            <div class="spinner"></div>
                            <h1 class="bs-2">Building Android App...</h1>
                        </div>
                        <p class="lead text-center"><strong>Status:</strong> Build started! Initializing...</p>
                        <div class="progress-bar-container">
                            <div class="progress-bar"></div>
                        </div>
                        <p class="text-center"><strong>Elapsed Time:</strong> <span id="elapsed-time" class="bs-13">Calculating...</span></p>
                        <p class="text-center text-muted"><small>Page refreshes in <span id="refresh-countdown">5</span> seconds • You can close this tab</small></p>
                    </div>

                    <div class="card">
                        <h3 class="bs-7">&#x1F4DD; Build Progress Log</h3>
                        <div id="log-container" class="log-container">
                            <pre class="bs-14">Build initializing... Log will appear shortly.</pre>
                        </div>
                        <p class="bs-8 text-muted text-center"><small>Real-time build output will display here</small></p>
                    </div>
                </div>
            </body>
            </html>
        """, content_type='text/html; charset=utf-8')

    elif app_type == 'ios':
        ipa_path = os.path.join(MOBILE_APP_DIR, 'clientst0r.ipa')
        status_file = os.path.join(MOBILE_APP_DIR, 'ios_build_status.json')

        # Check if IPA exists
        if os.path.exists(ipa_path):
            # Serve the IPA file
            response = FileResponse(
                open(ipa_path, 'rb'),
                content_type='application/octet-stream'
            )
            response['Content-Disposition'] = 'attachment; filename="Clientst0r.ipa"'

            # Log download
            AuditLog.objects.create(
                user=request.user,
                action='mobile_app_download',
                object_type='mobile_app',
                description=f'Downloaded iOS IPA'
            )

            return response

        # Check if build is in progress
        if os.path.exists(status_file):
            with open(status_file, 'r') as f:
                status_data = json.load(f)

            if status_data['status'] == 'building':
                # Read build log for real-time progress
                log_file = os.path.join(MOBILE_APP_DIR, f'{app_type}_build.log')
                build_log = ''
                if os.path.exists(log_file):
                    with open(log_file, 'r') as f:
                        build_log = f.read()
                        # v3.17.427 — widened filter. Previously stripped all
                        # `> Task :` lines (Gradle's actual progress) so the
                        # page looked frozen even while Gradle ran for
                        # minutes. Now keep almost everything and drop only
                        # npm-warn noise.
                        log_lines = []
                        for line in build_log.split('\n'):
                            stripped = line.strip()
                            if not stripped:
                                continue
                            low = stripped.lower()
                            if low.startswith('npm warn') or low.startswith('warning:'):
                                continue
                            log_lines.append(line)
                        # Show the last 60 lines so the page conveys ongoing
                        # work — gradle emits many `> Task :` lines.
                        build_log = '\n'.join(log_lines[-60:]) if len(log_lines) > 60 else '\n'.join(log_lines)
                        if not build_log.strip():
                            build_log = 'Build in progress…'

                return HttpResponse(f"""
                    <!DOCTYPE html>
                    <html>
                    <head>
                        <title>Building iOS App - Clientst0r</title>
                        <meta charset="UTF-8">
                        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                        <meta http-equiv="Pragma" content="no-cache">
                        <meta http-equiv="Expires" content="0">
                        <meta http-equiv="refresh" content="5">
                        <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                        <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                            body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                            .container {{ max-width: 1200px; margin: 30px auto; padding: 20px; }}
                            .spinner {{ border: 5px solid #30363d; border-top: 5px solid #58a6ff; box-shadow: 0 0 10px rgba(88, 166, 255, 0.3); border-radius: 50%; width: 40px; height: 40px; animation: spin 1s linear infinite; display: inline-block; vertical-align: middle; margin-right: 15px; }}
                            @keyframes spin {{ 0% {{ transform: rotate(0deg); }} 100% {{ transform: rotate(360deg); }} }}
                            .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; margin-bottom: 20px; }}
                            h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                            p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                            strong {{ color: #ffffff; }}
                            .text-muted {{ color: #8b949e !important; }}
                            h1 {{ color: #58a6ff; }}
                            .log-container {{ background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 20px; max-height: 500px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 13px; line-height: 1.5; color: #c9d1d9; }}
                            .log-container::-webkit-scrollbar {{ width: 10px; }}
                            .log-container::-webkit-scrollbar-track {{ background: #161b22; }}
                            .log-container::-webkit-scrollbar-thumb {{ background: #30363d; border-radius: 5px; }}
                            .status-header {{ display: flex; align-items: center; justify-content: center; margin-bottom: 20px; }}
                            .progress-bar-container {{ width: 100%; height: 8px; background: #30363d; border-radius: 4px; overflow: hidden; margin: 20px 0; }}
                            .progress-bar {{ height: 100%; background: linear-gradient(90deg, #58a6ff, #79c0ff, #58a6ff); background-size: 200% 100%; animation: progressSlide 2s linear infinite; }}
                            @keyframes progressSlide {{ 0% {{ background-position: 100% 0; }} 100% {{ background-position: -100% 0; }} }}
                        </style>
                        <script nonce="{csp_nonce}">
                            // Auto-scroll to bottom of log
                            window.onload = function() {{
                                var logContainer = document.getElementById('log-container');
                                if (logContainer) {{
                                    logContainer.scrollTop = logContainer.scrollHeight;
                                }}
                            }};
                        </script>
                    </head>
                    <body>
                        <div class="container">
                            <div class="card">
                                <div class="status-header">
                                    <div class="spinner"></div>
                                    <h1 class="bs-2">Building iOS App...</h1>
                                </div>
                                <p class="lead text-center"><strong>Status:</strong> {_html.escape(str(status_data['message']))}</p>
                                <div class="progress-bar-container">
                                    <div class="progress-bar"></div>
                                </div>
                                <p class="text-center"><strong>Elapsed Time:</strong> <span id="elapsed-time" class="bs-13">Calculating...</span></p>
                                <p class="text-center text-muted"><small>Page refreshes in <span id="refresh-countdown">5</span> seconds • You can close this tab</small></p>
                            </div>

                            <div class="card">
                                <h3 class="bs-7">&#x1F4DD; Build Progress Log</h3>
                                <div id="log-container" class="log-container">
                                    <pre class="bs-14">{_html.escape(build_log) if build_log else 'Waiting for build to start...'}</pre>
                                </div>
                                <p class="bs-8 text-muted text-center"><small>Showing last 60 lines of build output. <a href="/core/mobile-apps/" class="bs-9">View Mobile Apps page</a></small></p>
                            </div>
                        </div>
                    </body>
                    </html>
                """, content_type='text/html; charset=utf-8')

            elif status_data['status'] == 'complete':
                return HttpResponse(f"""
                    <!DOCTYPE html>
                    <html>
                    <head>
                        <title>iOS App Build Complete - Clientst0r</title>
                        <meta charset="UTF-8">
                        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                        <meta http-equiv="Pragma" content="no-cache">
                        <meta http-equiv="Expires" content="0">
                        <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                        <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                            body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                            .container {{ max-width: 800px; margin: 50px auto; padding: 40px; }}
                            .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; }}
                            h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                            p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                            strong {{ color: #ffffff; }}
                            .text-muted {{ color: #8b949e !important; }}
                            h1 {{ color: #3fb950; }}
                            code {{ background: #30363d; padding: 2px 6px; border-radius: 3px; color: #ffa657; }}
                        </style>
                    </head>
                    <body>
                        <div class="container">
                            <div class="card">
                                <h1>&#x2705; iOS App Build Complete!</h1>
                                <p class="lead">{_html.escape(str(status_data['message']))}</p>
                                <hr>
                                <h5>Next Steps:</h5>
                                <ol class="text-start">
                                    <li>Download the IPA from the URL above</li>
                                    <li>Place it at: <code>~/clientst0r/mobile-app/builds/clientst0r.ipa</code></li>
                                    <li>Refresh this page to download</li>
                                </ol>
                                <p class="alert alert-warning">IPA files require TestFlight, enterprise distribution, or App Store for installation.</p>
                                <hr>
                                <a href="#" onclick="history.back(); return false;" class="btn btn-secondary">&larr; Go Back</a>
                                <a href="#" onclick="location.reload(); return false;" class="btn btn-primary">Refresh Page</a>
                            </div>
                        </div>
                    </body>
                    </html>
                """, content_type='text/html; charset=utf-8')

            elif status_data['status'] == 'failed':
                # Delete failed status file so we show clean state
                try:
                    os.remove(status_file)
                except Exception:
                    pass

                # Show friendly "not created yet" page instead of error
                return HttpResponse(f"""
                    <!DOCTYPE html>
                    <html>
                    <head>
                        <title>iOS App - Clientst0r</title>
                        <meta charset="UTF-8">
                        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                        <meta http-equiv="Pragma" content="no-cache">
                        <meta http-equiv="Expires" content="0">
                        <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                        <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                            body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                            .container {{ max-width: 800px; margin: 50px auto; padding: 40px; text-align: center; }}
                            .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 40px; }}
                            h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                            p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                            strong {{ color: #ffffff; }}
                            .text-muted {{ color: #8b949e !important; }}
                            h1 {{ color: #58a6ff; margin-bottom: 20px; }}
                            .info-icon {{ font-size: 64px; margin-bottom: 20px; }}
                            .btn-build {{ background: #238636; border: 1px solid #2ea043; color: white; padding: 12px 32px; font-size: 16px; border-radius: 6px; text-decoration: none; display: inline-block; margin-top: 20px; }}
                            .btn-build:hover {{ background: #2ea043; color: white; }}
                            .btn-secondary {{ background: #30363d; border: 1px solid #484f58; color: white; padding: 12px 32px; font-size: 16px; border-radius: 6px; text-decoration: none; display: inline-block; margin-top: 20px; margin-left: 10px; }}
                            .btn-secondary:hover {{ background: #484f58; color: white; }}
                        </style>
                    </head>
                    <body>
                        <div class="container">
                            <div class="card">
                                <div class="info-icon">📱</div>
                                <h1>iOS App Not Available</h1>
                                <p class="lead">iOS app builds are not currently supported.</p>
                                <p class="text-muted">Building iOS apps requires a macOS system with Xcode. Consider using the Android app or web interface instead.</p>
                                <div class="mt-4">
                                    <a href="#" onclick="history.back(); return false;" class="btn-secondary">Go Back</a>
                                </div>
                            </div>
                        </div>
                    </body>
                    </html>
                """, content_type='text/html; charset=utf-8')

        # No IPA and no build in progress - show friendly message
        # iOS builds require macOS with Xcode, so we don't support them
        return HttpResponse(f"""
            <!DOCTYPE html>
            <html>
            <head>
                <title>iOS App - Clientst0r</title>
                <meta charset="UTF-8">
                <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                <meta http-equiv="Pragma" content="no-cache">
                <meta http-equiv="Expires" content="0">
                <link href="{static(BOOTSTRAP_CSS)}" rel="stylesheet">
                <style nonce="{csp_nonce}">
                            .bs-1 {{ display:flex;align-items:center;justify-content:center; }} .bs-2 {{ margin: 0; }} .bs-3 {{ width: 0%; }} .bs-4 {{ color:#58a6ff; }} .bs-5 {{ margin-bottom:6px;font-size:.85rem; }} .bs-6 {{ margin-top:15px; }} .bs-7 {{ margin-bottom: 15px; }} .bs-8 {{ margin-top: 15px;margin-bottom: 0; }} .bs-9 {{ color: #58a6ff; }} .bs-10 {{ margin-bottom: 0; }} .bs-11 {{ margin-top: 18px; }} .bs-12 {{ margin-top: 0; }} .bs-13 {{ color: #58a6ff;font-size: 1.2em; }} .bs-14 {{ margin: 0;color: #c9d1d9; }}

                    body {{ background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
                    .container {{ max-width: 800px; margin: 50px auto; padding: 40px; text-align: center; }}
                    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 40px; }}
                    h1, h2, h3, h4, h5 {{ color: #ffffff !important; }}
                    p, .lead {{ color: #ffffff !important; font-size: 1.1rem; }}
                    strong {{ color: #ffffff; }}
                    .text-muted {{ color: #8b949e !important; }}
                    h1 {{ color: #58a6ff; margin-bottom: 20px; }}
                    .info-icon {{ font-size: 64px; margin-bottom: 20px; }}
                    .btn-secondary {{ background: #30363d; border: 1px solid #484f58; color: white; padding: 12px 32px; font-size: 16px; border-radius: 6px; text-decoration: none; display: inline-block; margin-top: 20px; }}
                    .btn-secondary:hover {{ background: #484f58; color: white; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="card">
                        <div class="info-icon">📱</div>
                        <h1>iOS App Not Available</h1>
                        <p class="lead">iOS app builds are not currently supported.</p>
                        <p class="text-muted">Building iOS apps requires a macOS system with Xcode installed. This Linux server cannot build iOS apps.</p>
                        <p class="text-muted">Consider using the Android app or accessing Clientst0r through your web browser instead.</p>
                        <div class="mt-4">
                            <a href="#" onclick="history.back(); return false;" class="btn-secondary">Go Back</a>
                        </div>
                    </div>
                </div>
            </body>
            </html>
        """, content_type='text/html; charset=utf-8')

        AuditLog.objects.create(
            user=request.user,
            action='mobile_app_build_started',
            object_type='mobile_app',
            description=f'Started iOS IPA build'
        )

        return HttpResponse("""
            <!DOCTYPE html>
            <html>
            <head>
                <title>Building iOS App - Clientst0r</title>
                <meta charset="UTF-8">
                <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
                <meta http-equiv="Pragma" content="no-cache">
                <meta http-equiv="Expires" content="0">
                <meta http-equiv="refresh" content="5">
                <link href="__BOOTSTRAP_CSS__" rel="stylesheet">
                <style nonce="__CSP_NONCE__">
                    .bs-1 { display:flex;align-items:center;justify-content:center; } .bs-2 { margin: 0; } .bs-3 { width: 0%; } .bs-4 { color:#58a6ff; } .bs-5 { margin-bottom:6px;font-size:.85rem; } .bs-6 { margin-top:15px; } .bs-7 { margin-bottom: 15px; } .bs-8 { margin-top: 15px;margin-bottom: 0; } .bs-9 { color: #58a6ff; } .bs-10 { margin-bottom: 0; } .bs-11 { margin-top: 18px; } .bs-12 { margin-top: 0; } .bs-13 { color: #58a6ff;font-size: 1.2em; } .bs-14 { margin: 0;color: #c9d1d9; }

                    body { background: #0d1117; color: #ffffff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
                    .container { max-width: 1200px; margin: 30px auto; padding: 20px; }
                    .spinner { border: 5px solid #30363d; border-top: 5px solid #58a6ff; box-shadow: 0 0 10px rgba(88, 166, 255, 0.3); border-radius: 50%; width: 40px; height: 40px; animation: spin 1s linear infinite; display: inline-block; vertical-align: middle; margin-right: 15px; }
                    @keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
                    .card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 30px; margin-bottom: 20px; }
                    h1, h2, h3, h4, h5 { color: #ffffff !important; }
                    p, .lead { color: #ffffff !important; font-size: 1.1rem; }
                    strong { color: #ffffff; }
                    .text-muted { color: #8b949e !important; }
                    h1 { color: #58a6ff; }
                    .log-container { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 20px; max-height: 500px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 13px; line-height: 1.5; color: #c9d1d9; }
                    .log-container::-webkit-scrollbar { width: 10px; }
                    .log-container::-webkit-scrollbar-track { background: #161b22; }
                    .log-container::-webkit-scrollbar-thumb { background: #30363d; border-radius: 5px; }
                    .status-header { display: flex; align-items: center; justify-content: center; margin-bottom: 20px; }
                </style>
                <script nonce="__CSP_NONCE__">
                    window.onload = function() {{
                        var logContainer = document.getElementById('log-container');
                        if (logContainer) {{
                            logContainer.scrollTop = logContainer.scrollHeight;
                        }}

                        // Show elapsed time with live updates
                        var startTime = {status_data.get('timestamp', time.time())} * 1000;
                        console.log('Build start time:', new Date(startTime));
                        console.log('Current time:', new Date());

                        function updateElapsedTime() {{
                            var elapsed = Math.floor((Date.now() - startTime) / 1000);
                            if (elapsed < 0) elapsed = 0;
                            var minutes = Math.floor(elapsed / 60);
                            var seconds = elapsed % 60;
                            var elapsedText = minutes + 'm ' + (seconds < 10 ? '0' : '') + seconds + 's';
                            var elapsedElement = document.getElementById('elapsed-time');
                            if (elapsedElement) {{
                                elapsedElement.textContent = elapsedText;
                                elapsedElement.style.color = '#58a6ff';  // Ensure visibility
                            }}
                        }}

                        // Start immediately and update every second
                        updateElapsedTime();
                        setInterval(updateElapsedTime, 1000);

                        // Also show page refresh countdown
                        var refreshIn = 5;
                        setInterval(function() {{
                            refreshIn--;
                            if (refreshIn <= 0) refreshIn = 5;
                            var refreshElement = document.getElementById('refresh-countdown');
                            if (refreshElement) refreshElement.textContent = refreshIn;
                        }}, 1000);
                    }};
                </script>
            </head>
            <body>
                <div class="container">
                    <div class="card">
                        <div class="status-header">
                            <div class="spinner"></div>
                            <h1 class="bs-2">Building iOS App...</h1>
                        </div>
                        <p class="lead text-center"><strong>Status:</strong> Build started! Initializing...</p>
                        <p class="text-center text-muted"><small>Page refreshes every 5 seconds. You can close this tab and come back later.</small></p>
                    </div>

                    <div class="card">
                        <h3 class="bs-7">&#x1F4DD; Build Progress Log</h3>
                        <div id="log-container" class="log-container">
                            <pre class="bs-14">Build initializing... Log will appear shortly.</pre>
                        </div>
                        <p class="bs-8 text-muted text-center"><small>Real-time build output will display here</small></p>
                    </div>
                </div>
            </body>
            </html>
        """.replace('__CSP_NONCE__', csp_nonce).replace('__BOOTSTRAP_CSS__', static(BOOTSTRAP_CSS)), content_type='text/html; charset=utf-8')

    else:
        raise Http404("Invalid app type")


@login_required
def download_browser_extension(request):
    """
    Serve the browser extension as a ZIP download with install instructions.
    """
    import os
    import zipfile
    import io
    from django.http import FileResponse

    ext_dir = os.path.join(settings.BASE_DIR, 'clientst0r-extension')

    if request.GET.get('download') == '1' and os.path.isdir(ext_dir):
        # Stream a ZIP of the extension directory
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(ext_dir):
                # Skip __pycache__ and hidden dirs
                dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
                for filename in files:
                    filepath = os.path.join(root, filename)
                    arcname = os.path.relpath(filepath, os.path.dirname(ext_dir))
                    zf.write(filepath, arcname)
        buf.seek(0)
        response = FileResponse(buf, content_type='application/zip')
        response['Content-Disposition'] = 'attachment; filename="clientst0r-extension.zip"'
        return response

    # Show install instructions page
    ext_exists = os.path.isdir(ext_dir)
    return render(request, 'core/browser_extension.html', {
        'ext_exists': ext_exists,
        'version': get_version(),
    })
