"""The upgrade pipeline behind Settings -> Updates -> Apply and
`manage.py upgrade_apply`.

    1. the reviewed target (kind, ref, full sha) is checked against origin:
       if the ref moved since the admin looked, nothing happens
    2. fetch it; prove the fetched commit is the reviewed sha; for a release,
       verify the tag's SSH signature against the trusted signers file
    3. preflight checks (core.upgrade.preflight); any failure stops here
    4. take a pre-upgrade snapshot (database + uploads + keys) and verify it
       by restoring it into a scratch database; no verified backup, no upgrade
    5. run deploy/update_instructions.sh *as it exists in the reviewed
       revision* (extracted with `git show <sha>:...`, not the copy installed
       now, and not whatever `main` holds when the script is downloaded),
       pinned to the sha through CLIENTST0R_TARGET_SHA

Every stage is written to the journal (core.upgrade.journal) so an
interrupted upgrade is noticed and can be resumed (`--resume`) or rolled
back with `manage.py upgrade_restore`.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from contextlib import contextmanager

from django.conf import settings

from . import journal, preflight, snapshot
from .revision import RevisionError, Target, check_remote_unchanged, extract_to_private_file, \
    fetch, head_sha, is_git_install, verify_preview_commit, verify_release_tag, version_at

logger = logging.getLogger('core')

PRE_STEPS = ('Verify Revision', 'Preflight Checks', 'Verified Backup')
SCRIPT_STEPS = ('Git Pull', 'Install Dependencies', 'Run Migrations', 'Collect Static Files',
                'Restart Service')
TOTAL_STEPS = len(PRE_STEPS) + len(SCRIPT_STEPS)

# Markers the update script prints -> progress steps the UI shows.
STEP_TRIGGERS = [
    ('Step 1/5: Fetching', 'start', 'Git Pull'),
    ('Step 1/5: Code updated', 'complete', 'Git Pull'),
    ('Step 2/5: Installing', 'start', 'Install Dependencies'),
    ('Step 2/5: Core dependencies', 'complete', 'Install Dependencies'),
    ('Step 3/5: Running database', 'start', 'Run Migrations'),
    ('Step 3/5: Migrations completed', 'complete', 'Run Migrations'),
    ('Step 4/5: Collecting static', 'start', 'Collect Static Files'),
    ('Step 4/5: Static files collected', 'complete', 'Collect Static Files'),
    ('Step 5/5: Scheduling', 'start', 'Restart Service'),
    ('Step 5/5: Marked progress', 'complete', 'Restart Service'),
    ('Step 5/5: Graceful reload', 'complete', 'Restart Service'),
    ('Update complete!', 'complete', 'Restart Service'),
]


class ApplyRefused(Exception):
    """Stopped before anything on disk changed."""


class ApplyFailed(Exception):
    """Stopped after code (and maybe the database) changed; see the journal."""


def _progress_file():
    from core.update_progress import UpdateProgress
    return UpdateProgress().progress_file


@contextmanager
def _exclusive(auto=False, say=None):
    """The per-host flock, then (59.18) the database lock every host shares.
    The flock alone decides on a single-host install when the database lock
    cannot be read (core.upgrade.coordination.cluster_lock)."""
    from . import coordination
    try:
        with journal.upgrade_lock():
            with coordination.cluster_lock(auto=auto, say=say):
                yield
    except journal.LockHeld as e:
        raise ApplyRefused(str(e))
    except coordination.Refused as e:
        raise ApplyRefused(str(e))


def _service_name():
    try:
        from core.updater import UpdateService
        return UpdateService()._detect_gunicorn_service_name() or ''
    except Exception:
        return ''


class _Reporter:
    def __init__(self, emit, progress):
        self.emit, self.progress, self.lines = emit, progress, []
        self.began = False   # set once this run owns the journal entry

    def __call__(self, line, level='info'):
        self.lines.append(line)
        logger.info('upgrade: %s', line)
        if self.emit:
            self.emit(line)
        if self.progress:
            self.progress.process_log_line(line, STEP_TRIGGERS)

    def start(self, step):
        if self.progress:
            self.progress.step_start(step)

    def done(self, step):
        if self.progress:
            self.progress.step_complete(step)

    def _progress(self, method, *args):
        if self.progress and hasattr(self.progress, method):
            try:
                getattr(self.progress, method)(*args)
            except Exception:
                logger.exception('progress update failed')   # cosmetic; never fails a run

    def backup_begin(self, est):
        """est: snapshot.estimate(), or None when the sizes could not be
        measured (the view then shows the parts and elapsed time only)."""
        self.estimate = est
        if not est:
            self._progress('backup_begin', {})
            return
        self(f"Pre-upgrade backup: database {preflight._human(est['database_bytes'])}, uploads "
             f"{preflight._human(est['media_bytes'])}; expected to take about "
             f"{snapshot.format_duration(est['total'])} ({est['basis']}).")
        self._progress('backup_begin', est)

    def backup_phase(self, key):
        from core.update_progress import BACKUP_PHASES
        label = dict(BACKUP_PHASES).get(key)
        if not label:
            return
        expected = (getattr(self, 'estimate', None) or {}).get(key)
        self(f'Backup: {label}' + (f' (about {snapshot.format_duration(expected)})...'
                                   if expected else '...'))
        self._progress('backup_phase', key)

    def backup_end(self):
        self._progress('backup_end')


def run(target: Target | None, *, user=None, progress=None, emit=None, resume=False,
        deps_check=True, allow_preview=False, allow_prerelease=False, allow_downgrade=False,
        env_extra=None, retarget: Target | None = None, auto=False) -> dict:
    """Run the pipeline. Returns {success, refused, error, output, backup}.
    Never raises for an ordinary failure: the result and the journal say
    what happened.

    allow_preview / allow_prerelease: the admin explicitly chose a build
    outside the configured channel (the channel setting is not changed).
    allow_downgrade: the admin explicitly chose an older version; it is
    installed only if the database has no migration that version lacks.
    retarget (with resume): finish the unfinished upgrade with this newer
    revision instead of the one it stopped on -- the repair when the stuck
    revision itself is broken. It must contain the stuck revision (git
    ancestry), so every migration the stuck run may have applied is part of
    it; the original pre-upgrade backup and "from" version are kept.
    auto: the unattended nightly run (`upgrade_apply --auto`); refused on an
    install set up for several application hosts (59.18)."""
    say = _Reporter(emit, progress)
    result = {'success': False, 'refused': False, 'error': None, 'output': say.lines,
              'backup': None, 'target': target.as_dict() if target else None}
    try:
        with _exclusive(auto=auto, say=say):
            try:
                _run(target, say, result, user=user, resume=resume or retarget is not None,
                     retarget=retarget, deps_check=deps_check,
                     allow_preview=allow_preview, allow_prerelease=allow_prerelease,
                     allow_downgrade=allow_downgrade, env_extra=env_extra or {})
            finally:
                # Every run that started, whatever its outcome, leaves the
                # backup directory within the retention rules (the journal's
                # backup is kept). A run refused before it began -- e.g.
                # because the last upgrade needs recovery -- touches nothing.
                if say.began:
                    _groom(say, user, 'after the upgrade run')
    except ApplyRefused as e:
        result.update(refused=True, error=str(e))
        say(f'REFUSED: {e}')
    except ApplyFailed as e:
        result['error'] = str(e)
        say(f'ERROR: {e}')
    except Exception as e:  # unexpected: record it, never leave the journal "running"
        logger.exception('upgrade pipeline crashed')
        result['error'] = f'{e.__class__.__name__}: {e}'
        say(f'ERROR: {result["error"]}')
        data = journal.read()
        if data and data.get('status') == 'running':
            idx = journal.stage_index(data)
            journal.finish('failed' if idx >= journal.CODE_TOUCHED_FROM else 'aborted',
                           error=result['error'])
    if progress:
        progress.finish(success=result['success'], error=result['error'])
    _audit(user, result)
    return result


def _run(target, say, result, *, user, resume, deps_check, allow_preview, env_extra,
         allow_prerelease=False, allow_downgrade=False, retarget=None):
    if not is_git_install():
        raise ApplyRefused('This install is not a git checkout (Docker?). Upgrade a Docker install '
                           'by pulling the new image; see docs/UPGRADE_AND_RECOVERY.md.')
    assessment = journal.assess()
    prev = None
    if resume:
        prev = assessment.get('journal') or {}
        if assessment['state'] == 'running':
            raise ApplyRefused(assessment['message'])
        if not prev or not prev.get('target'):
            raise ApplyRefused('There is no unfinished upgrade to resume.')
        target = Target(**prev['target'])
        if retarget is not None:
            target = _check_retarget(prev, target, retarget, say)
        else:
            say(f"Resuming the upgrade to {target.ref} @ {target.sha[:12]} "
                f"(stopped at stage {prev.get('stage')}).")
    else:
        if assessment['state'] == 'running' or assessment['needs_recovery']:
            raise ApplyRefused(assessment['message'])
        if target is None:
            raise ApplyRefused('No target: nothing newer to install on this channel.')
    target.validate()
    result['target'] = target.as_dict()
    # Resuming finishes the revision someone already chose to install, even if
    # the channel setting has changed since.
    plain_resume = resume and retarget is None
    if target.kind == 'preview' and not allow_preview and not plain_resume:
        from .channels import CHANNEL_LABELS, current_channel
        ch = current_channel()
        if ch != 'preview':
            raise ApplyRefused(f'This instance follows the {CHANNEL_LABELS.get(ch, ch)} channel. '
                               'Select the testing build under Available Versions and '
                               'confirm it, or switch to Preview / testing, to install '
                               'unreleased commits from main.')
    # A published GitHub pre-release is a testing build: same rule as main,
    # and its tag signature is still verified below like an official release.
    if target.kind == 'prerelease' and not (allow_prerelease or allow_preview) and not plain_resume:
        from .channels import CHANNEL_LABELS, current_channel
        ch = current_channel()
        if ch != 'preview':
            raise ApplyRefused(f'This instance follows the {CHANNEL_LABELS.get(ch, ch)} channel. '
                               'Select the testing build under Available Versions and confirm '
                               'it, or switch to Preview / testing, to install it.')

    from config.version import VERSION as installed_version
    installed_sha = (prev or {}).get('prev_sha') if resume else head_sha()
    installed_ver = (prev or {}).get('prev_version') if resume else installed_version
    if resume:
        extra = {}
        if retarget is not None:
            extra = {'target': target.as_dict(),
                     'retargeted_from': [*(prev.get('retargeted_from') or []), prev['target']]}
        journal.write({**prev, 'status': 'running', 'pid': os.getpid(), 'script_pid': None,
                       'resumed': (prev.get('resumed') or 0) + 1, **extra})
    else:
        journal.begin(target=target.as_dict(), prev_sha=installed_sha, prev_version=installed_ver,
                      user=getattr(user, 'username', None) or 'system')
    say.began = True

    # 1-2: the reviewed revision, exactly
    say.start('Verify Revision')
    say(f'Target: {target.kind} {target.ref} @ {target.sha}')
    try:
        from .revision import git
        have_it = git('cat-file', '-e', f'{target.sha}^{{commit}}').returncode == 0
        if resume and have_it:
            # Resuming the same reviewed sha: origin may have moved on since,
            # which is fine -- what matters is the commit we already fetched.
            say(f'Using the already-fetched commit {target.sha[:12]}')
        else:
            check_remote_unchanged(target)
            say(f'origin still has {target.ref} at {target.sha[:12]}')
            fetch(target)
            say(f'Fetched {target.sha[:12]}; the commit matches the reviewed revision')
        if target.kind in ('release', 'prerelease'):
            msg = verify_release_tag(target)
            say(f"{'Release' if target.kind == 'release' else 'Testing build'} tag signature "
                f'verified: {msg}')
        else:
            # 117.56: refused here when signed preview builds are required.
            signed, sig_msg = verify_preview_commit(target)
            if signed:
                say(f'Preview build: commit signature verified ({sig_msg}); pinned by sha (not a release)')
            else:
                say(f'Preview build: unsigned commit on main ({sig_msg}), pinned by sha (not a release)')
        target_version = version_at(target.sha)
    except RevisionError as e:
        journal.finish('aborted', error=str(e))
        raise ApplyRefused(str(e))
    from packaging import version as pv
    try:
        older = pv.parse(target_version) < pv.parse(installed_ver or '0')
    except pv.InvalidVersion:
        older = False
    if older and not resume:
        if not allow_downgrade:
            journal.finish('aborted', error='downgrade')
            raise ApplyRefused(f'{target.ref} is v{target_version}, older than the installed '
                               f'v{installed_ver}. Downgrades are not supported (migrations only go '
                               'forward); restore a backup instead.')
        # Explicitly chosen: only when the database has nothing that version
        # lacks (no reverse migration is ever run), and only with an update
        # script that installs the pinned sha.
        from .catalog import downgrade_compatibility
        state, detail, _ = downgrade_compatibility(target.sha)
        if state != 'safe':
            journal.finish('aborted', error=f'downgrade not compatible: {detail}')
            raise ApplyRefused(f'{target.ref} (v{target_version}) cannot be installed over '
                               f'v{installed_ver}: {detail}')
        say(f'Installing an older version (v{installed_ver} -> v{target_version}): {detail}')
    journal.stage('revision_verified', target_version=target_version)
    say.done('Verify Revision')

    # Free the space for this run's backup before the disk check: retention
    # with the new backup counted, never below one verified backup.
    if not resume:
        _groom(say, user, 'before the pre-upgrade backup', reserve=1)

    # 3: preflight
    say.start('Preflight Checks')
    # The journal was assessed before this run began (and, on resume, the
    # unfinished entry is the point); by now it describes this very run, so
    # the "previous upgrade" check is not run here at all.
    checks = preflight.run(target, installed_sha=installed_sha, deps=deps_check, journal_check=False)
    checks = [c for c in checks if c.name != 'previous upgrade']   # backstop
    for c in checks:
        say(f'  [{c.status.upper():4}] {c.name}: {c.detail}' + (f' -- {c.hint}' if c.hint and c.status != 'ok' else ''))
    bad = preflight.failed(checks)
    if bad:
        journal.finish('aborted', error='preflight failed: ' + ', '.join(c.name for c in bad),
                       preflight=[c.as_dict() for c in checks])
        raise ApplyRefused('Preflight checks failed: ' + '; '.join(f'{c.name}: {c.detail}' for c in bad))
    journal.stage('preflight_ok', preflight=[c.as_dict() for c in checks])
    say.done('Preflight Checks')

    # 4: verified backup
    say.start('Verified Backup')
    backup = (prev or {}).get('backup') if resume else None
    if backup:
        ok, detail = snapshot.is_verified(backup)
        if not ok:
            raise ApplyFailed(f'The pre-upgrade backup {backup} is no longer intact ({detail}); '
                              'not resuming. See docs/UPGRADE_AND_RECOVERY.md.')
        say(f'Reusing the pre-upgrade backup {backup} ({detail})')
    else:
        try:
            try:
                say.backup_begin(snapshot.estimate(*preflight.measure_sizes()))
            except Exception:
                logger.exception('could not estimate the backup duration')
                say.backup_begin(None)
            snap = snapshot.create(reason=f'before upgrade to {target.ref}', target=target.as_dict(),
                                   out=say, phase=say.backup_phase)
            say.backup_phase('verify')
            report = snapshot.verify(snap, out=say)
            say.backup_end()
            took = _took(snap)
            if took:
                say(f'Backup took {snapshot.format_duration(took)}.')
        except Exception as e:
            journal.finish('aborted', error=f'backup failed: {e}')
            raise ApplyRefused(f'Could not take a verified backup, so nothing was changed: {e}')
        if not report['ok']:
            journal.finish('aborted', error='backup verification failed', backup=str(snap))
            raise ApplyRefused(f'The backup {snap} did not verify, so nothing was changed: ' +
                               '; '.join(c['name'] + ': ' + c['detail'] for c in report['checks'] if not c['ok']))
        backup = str(snap)
        journal.stage('backup_verified', backup=backup, backup_level=report['level'])
        say(f"Verified backup ({report['level']}): {backup}")
    result['backup'] = backup
    say.done('Verified Backup')

    # 5: the reviewed revision's own update script
    script = extract_to_private_file(target.sha, 'deploy/update_instructions.sh')
    try:
        if not script.read_text().startswith('#!'):
            raise ApplyFailed('the update script in the target revision is not a shell script')
        env = {**os.environ,
               'CLIENTST0R_BASE_DIR': str(settings.BASE_DIR),
               'CLIENTST0R_SERVICE_NAME': _service_name(),
               'CLIENTST0R_TARGET_SHA': target.sha,
               'CLIENTST0R_TARGET_REF': target.ref,
               'CLIENTST0R_TARGET_KIND': target.kind,
               'CLIENTST0R_PREV_SHA': installed_sha or '',
               'CLIENTST0R_VERIFIED_BACKUP': backup,
               'CLIENTST0R_JOURNAL': str(journal.journal_path()),
               # The progress file the update page reads; the script marks it
               # completed before the reload ends this process.
               'CLIENTST0R_PROGRESS_FILE': str(_progress_file()),
               'CLIENTST0R_PYTHON': sys.executable,
               **env_extra}
        # 59.18: on a multi-host install every other host serves the
        # maintenance page while the update script runs (this host keeps
        # using the file flag around the migration only).
        from . import coordination
        coordination.current().maintenance_on(target_version=target_version, target_ref=target.ref)
        proc = subprocess.Popen(['/bin/bash', str(script)], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1, env=env,
                                cwd=str(settings.BASE_DIR), start_new_session=True)
        data = journal.read() or {}
        journal.write({**data, 'script_pid': proc.pid})
        for line in iter(proc.stdout.readline, ''):
            if line.rstrip():
                _maintenance_marker(line, target, target_version, proc.pid)
                say(line.rstrip())
        proc.wait()
        proc.stdout.close()
    finally:
        # The maintenance page is only up while the migration runs; whatever
        # happened (failure, crash, the script killed), it comes down here.
        _maintenance_off()
        try:
            from . import coordination
            coordination.current().maintenance_off()
        except Exception:
            logger.exception('could not clear the cluster maintenance flag')
        try:
            script.unlink()
        except OSError:
            pass
    data = journal.read() or {}
    if proc.returncode != 0:
        status = data.get('status')
        if status == 'running':
            idx = journal.stage_index(data)
            status = 'failed' if idx >= journal.CODE_TOUCHED_FROM else 'aborted'
            journal.finish(status, error=f'update script exited with {proc.returncode}')
        if status in ('aborted', 'rolled_back'):
            raise ApplyFailed(f'The update stopped at "{data.get("stage")}" and was rolled back '
                              f'({status}); the database was not changed. See the log above.')
        raise ApplyFailed(f'The update failed at "{data.get("stage")}" (exit {proc.returncode}). '
                          f'Pre-upgrade backup: {backup}. Recovery: `manage.py upgrade_status`, '
                          'docs/UPGRADE_AND_RECOVERY.md.')
    if data.get('status') != 'complete':
        journal.stage('complete')
    result['success'] = True
    # 59.18: hosts still on an older release serve the maintenance page
    # (multi-host installs only) instead of old code on the new schema.
    from . import coordination
    coordination.current().installed(target_version)
    # The cached update check describes the build that was installed before:
    # forget it, so every process asks again (channels.resolve also drops an
    # answer fetched before the journal's completion time).
    try:
        from . import channels
        channels.clear_cache()
    except Exception:
        logger.exception('could not clear the update-check cache')


# Lines the update script prints around `manage.py migrate` (see
# deploy/update_instructions.sh, Step 3/5). The maintenance flag
# (core.maintenance, 51.154) is set right before the migration starts and
# removed as soon as it has finished or failed: on SQLite the migration holds
# the write lock, and every write request would otherwise wait 20 s and fail
# with "database is locked". collectstatic and the dependency install do not
# touch the database, so the site stays open for them.
MAINTENANCE_ON = 'Step 3/5: Running database'
MAINTENANCE_OFF = ('Step 3/5: Migrations completed', 'Step 4/5:', 'ERROR: Database migration failed')


def _maintenance_marker(line, target, target_version, script_pid=None):
    try:
        from core import maintenance
        if MAINTENANCE_ON in line:
            maintenance.set_flag(target_version=target_version or getattr(target, 'version', ''),
                                 target_ref=getattr(target, 'ref', ''),
                                 pids=[os.getpid(), script_pid])
        elif any(m in line for m in MAINTENANCE_OFF):
            maintenance.clear_flag()
    except Exception:   # the page is a courtesy; it never stops an upgrade
        logger.exception('could not update the maintenance flag')


def _maintenance_off():
    try:
        from core import maintenance
        maintenance.clear_flag()
    except Exception:
        logger.exception('could not clear the maintenance flag')


def _check_retarget(prev, stuck, new, say):
    """Validate a repair target before the journal is touched: it is fetched
    and pinned like any target, and must contain the stuck revision."""
    from .revision import git
    new.validate()
    if new.sha == stuck.sha:
        raise ApplyRefused('That is the revision the upgrade stopped on; use Resume instead.')
    try:
        check_remote_unchanged(new)
        fetch(new)
    except RevisionError as e:
        raise ApplyRefused(str(e))
    if git('merge-base', '--is-ancestor', stuck.sha, new.sha).returncode != 0:
        raise ApplyRefused(f'{new.ref} @ {new.sha[:12]} does not contain the revision the upgrade '
                           f'stopped on ({stuck.sha[:12]}), so it cannot finish that upgrade. '
                           'Resume it, or restore the verified backup.')
    say(f"Repairing the upgrade to {stuck.ref} @ {stuck.sha[:12]} (stopped at stage "
        f"{prev.get('stage')}): finishing it with {new.ref} @ {new.sha[:12]}, which contains "
        'that revision. The pre-upgrade backup is kept.')
    return new


def _took(snap):
    """Seconds the backup took (creating + verifying), from what it recorded."""
    try:
        import json
        m = snapshot.load_manifest(snap)
        v = json.loads((snap / 'verification.json').read_text())
        return float((m.get('timings') or {}).get('create_seconds') or 0) + \
            float(v.get('duration_seconds') or 0)
    except Exception:
        return 0


def _groom(say, user, when, reserve=0):
    """Apply backup retention inside this run (core.upgrade.retention). Never
    fails the run: a backup that cannot be removed is only reported."""
    from . import retention
    try:
        removed = retention.prune(trigger='upgrade', user=user, out=say, reserve=reserve,
                                  in_run=True)
        if removed:
            say(f'Backup cleanup {when}: removed {len(removed)} old backup(s).')
    except Exception as e:
        logger.exception('upgrade backup cleanup failed')
        say(f'Could not clean up old upgrade backups ({when}): {e}', 'warning')


def _audit(user, result):
    try:
        from audit.models import AuditLog
        tail = '\n'.join(result['output'][-200:])[-50_000:]
        AuditLog.objects.create(
            action='system_update' if result['success'] else 'system_update_failed',
            description=('System upgraded to ' if result['success'] else
                         ('Upgrade refused: ' if result['refused'] else 'Upgrade failed: '))
            + (f"{result['target']['ref']} @ {result['target']['sha'][:12]}"
               if result.get('target') else '') + ('' if result['success'] else f" ({result['error']})"),
            user=user, username=getattr(user, 'username', None) or 'system',
            success=result['success'],
            extra_data={'target': result.get('target'), 'backup': result.get('backup'),
                        'error': result.get('error'), 'output_tail': tail},
        )
    except Exception:
        logger.exception('could not write the upgrade audit entry')
