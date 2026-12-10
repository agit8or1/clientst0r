"""
Real-time update progress tracking.
Uses file-based storage to persist across service restarts.
"""
import json
import time
import os
import tempfile
from pathlib import Path
from django.conf import settings

# Cap on retained log lines. Every write rewrites the whole file.
MAX_LOG_LINES = 400

# The parts of the pre-upgrade backup, in order, as the progress view names
# them (v3.17.667). A large install spends minutes here; without these the
# step looked stuck.
BACKUP_PHASES = (
    ('database', 'Copying the database'),
    ('media', 'Archiving uploaded files'),
    ('verify', 'Verifying (test restore)'),
)


def progress_dir() -> Path:
    """The private directory holding update progress files (created 0700)."""
    path = Path(getattr(settings, 'UPDATE_PROGRESS_DIR', None)
                or Path(settings.BASE_DIR) / 'var' / 'run')
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _own_regular_file(path: Path) -> bool:
    """True when ``path`` is a regular file (not a link) owned by this process's user."""
    import stat
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()


class UpdateProgress:
    """Track and report update progress using file-based storage."""

    def __init__(self, update_id='current'):
        self.update_id = update_id
        # A private (0700) directory owned by the app, which persists across
        # gunicorn restarts. It used to be a fixed name in the shared /tmp,
        # where another local account could create the file first and feed
        # the update page whatever it liked.
        self.progress_file = progress_dir() / f'update_progress_{update_id}.json'
        # Releases before 117.14 wrote here; still read while an update that
        # an older release started is running, but only our own file.
        self.legacy_file = Path(f'/tmp/clientst0r_update_progress_{update_id}.json')

    def start(self, total_steps=5):
        """Initialize progress tracking."""
        self.set_progress({
            'status': 'running',
            'current_step': '',
            'steps_completed': [],
            'total_steps': total_steps,
            'logs': [],
            'started_at': time.time()
        })

    def set_progress(self, data):
        """Write progress atomically.

        `open(path, 'w')` truncates immediately and then streams the JSON out
        in buffered chunks. The last thing an update does is reload gunicorn,
        which kills this process — and if that lands mid-write, the file on
        disk is one 8KB buffer flush with no closing brace. The update has
        succeeded and the progress file says nothing parseable about it.

        Writing to a temporary file in the same directory and renaming over
        the target makes the swap atomic: a reader sees either the whole old
        file or the whole new one, never half of either.
        """
        data = self._trim_logs(data)
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(
                dir=str(self.progress_file.parent),
                prefix=f'.{self.progress_file.name}.', suffix='.tmp')
            with os.fdopen(fd, 'w') as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.progress_file)
            tmp_path = None
        except Exception:
            # Progress reporting is cosmetic; never let it break an update.
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @staticmethod
    def _trim_logs(data, keep=MAX_LOG_LINES):
        """Keep the log list bounded.

        It was unbounded, and every line rewrites the whole file, so a long
        update did O(n^2) work and produced a file large enough that a
        partial write was likely rather than unlucky.
        """
        logs = data.get('logs')
        if isinstance(logs, list) and len(logs) > keep:
            dropped = len(logs) - keep
            data = dict(data)
            data['logs'] = ([{
                'message': f'... {dropped} earlier line(s) trimmed ...',
                'level': 'info',
                'timestamp': time.time(),
            }] + logs[-keep:])
        return data

    def get_progress(self):
        """Get current progress.

        A file that exists but will not parse is reported as `unknown`, not
        `idle`. They are different situations and the front-end has to be able
        to tell them apart: `idle` means no update is running, which is what
        left the progress bar sitting on its last step forever when a
        truncated file was read as "nothing happening".
        """
        source = self.progress_file
        if not source.exists():
            if not _own_regular_file(self.legacy_file):
                return self._idle()
            source = self.legacy_file
        try:
            with open(source, 'r') as f:
                return json.load(f)
        except (ValueError, OSError):
            state = self._idle()
            state['status'] = 'unknown'
            state['error'] = ('The progress file could not be read. The update '
                              'itself may well have finished — check the '
                              'version on this page.')
            return state

    @staticmethod
    def _idle():
        return {
            'status': 'idle',
            'current_step': '',
            'steps_completed': [],
            'total_steps': 5,
            'logs': []
        }

    def add_log(self, message, level='info'):
        """Add a log message."""
        progress = self.get_progress()
        progress['logs'].append({
            'message': message,
            'level': level,
            'timestamp': time.time()
        })
        self.set_progress(progress)

    def step_start(self, step_name):
        """Mark a step as starting (single file write)."""
        progress = self.get_progress()
        progress['current_step'] = step_name
        progress['logs'].append({
            'message': f'Starting: {step_name}',
            'level': 'info',
            'timestamp': time.time()
        })
        self.set_progress(progress)

    def step_complete(self, step_name):
        """Mark a step as complete (single file write)."""
        progress = self.get_progress()
        if step_name not in progress.get('steps_completed', []):
            progress['steps_completed'].append(step_name)
        progress['current_step'] = ''
        progress['logs'].append({
            'message': f'Completed: {step_name}',
            'level': 'success',
            'timestamp': time.time()
        })
        self.set_progress(progress)

    def process_log_line(self, message, step_triggers=None):
        """Add a log line and optionally update step state in a single file write.

        step_triggers: list of (marker_substring, 'start'|'complete', step_name)
        """
        progress = self.get_progress()
        progress['logs'].append({
            'message': message,
            'level': 'info',
            'timestamp': time.time()
        })
        if step_triggers:
            for marker, action, step_name in step_triggers:
                if marker in message:
                    if action == 'start':
                        progress['current_step'] = step_name
                    else:
                        if step_name not in progress.get('steps_completed', []):
                            progress.setdefault('steps_completed', []).append(step_name)
                        progress['current_step'] = ''
                    break
        self.set_progress(progress)

    def backup_begin(self, estimate):
        """The backup step starts: record the expected durations per part
        (seconds, from core.upgrade.snapshot.estimate)."""
        progress = self.get_progress()
        progress['backup'] = {
            'started_at': time.time(),
            'estimate': {k: estimate.get(k) for k in ('database', 'media', 'verify', 'total')},
            'estimate_seconds': estimate.get('total'),
            'basis': estimate.get('basis', ''),
            'phases': [{'key': k, 'label': label} for k, label in BACKUP_PHASES],
            'phase': '', 'phase_label': '', 'phase_index': 0, 'phase_started_at': None,
            'done': {},
        }
        self.set_progress(progress)

    def backup_phase(self, key):
        """One part of the backup starts (database / media / verify)."""
        labels = dict(BACKUP_PHASES)
        if key not in labels:
            return
        progress = self.get_progress()
        b = progress.get('backup')
        if not isinstance(b, dict):
            return
        now = time.time()
        if b.get('phase') and b.get('phase_started_at'):
            b.setdefault('done', {})[b['phase']] = round(now - b['phase_started_at'], 1)
        keys = [k for k, _ in BACKUP_PHASES]
        b.update(phase=key, phase_label=labels[key], phase_index=keys.index(key) + 1,
                 phase_started_at=now)
        self.set_progress(progress)

    def backup_end(self):
        progress = self.get_progress()
        b = progress.get('backup')
        if isinstance(b, dict):
            now = time.time()
            if b.get('phase') and b.get('phase_started_at'):
                b.setdefault('done', {})[b['phase']] = round(now - b['phase_started_at'], 1)
            b.update(phase='', phase_label='', finished_at=now)
            self.set_progress(progress)

    def finish(self, success=True, error=None):
        """Mark update as finished."""
        progress = self.get_progress()
        progress['status'] = 'completed' if success else 'failed'
        progress['current_step'] = ''
        progress['finished_at'] = time.time()
        if error:
            progress['error'] = error
            self.add_log(f"Error: {error}", 'error')
        else:
            self.add_log("Update completed successfully!", 'success')
        self.set_progress(progress)

    def clear(self):
        """Clear progress data."""
        try:
            if self.progress_file.exists():
                self.progress_file.unlink()
        except Exception:
            pass
