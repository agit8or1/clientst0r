"""Before an import writes or a rollback deletes: a verified recent backup and
an explicit confirmation.

The backup check reuses the backups the application already verifies:

* a pre-upgrade snapshot (``manage.py upgrade_backup``) whose restore
  verification passed (``core.upgrade.snapshot.is_verified``) and that was
  taken within the allowed age, or
* the off-host backup, when its last successful run and its last passed
  restore verification are both within the allowed age.

Allowed age: ``IMPORT_BACKUP_MAX_AGE_HOURS`` (default 24).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

CONFIRM_WORDS = {'apply': 'APPLY', 'rollback': 'ROLL BACK'}


def max_age():
    return timedelta(hours=float(getattr(settings, 'IMPORT_BACKUP_MAX_AGE_HOURS', 24)))


def _parse(value):
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value)
    try:
        dt = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return dt if timezone.is_aware(dt) else timezone.make_aware(dt)


def recent_verified_backup(now=None):
    """{'ok': bool, 'source': ..., 'taken_at': ..., 'detail': ...}."""
    now = now or timezone.now()
    limit = max_age()
    hours = int(limit.total_seconds() // 3600)
    problems = []
    try:
        from core.upgrade import snapshot
        for snap in snapshot.list_snapshots(quick=True):
            taken = _parse(snap.get('created_at'))
            if taken is None or now - taken > limit:
                continue
            if snap.get('verified'):
                return {'ok': True, 'source': 'snapshot', 'taken_at': taken, 'path': snap.get('path'),
                        'detail': f"verified backup taken {taken:%Y-%m-%d %H:%M} ({snap.get('detail')})"}
            problems.append(f"backup taken {taken:%Y-%m-%d %H:%M} is not verified ({snap.get('detail')})")
    except Exception as exc:  # noqa: BLE001 - an unreadable backup folder is "no backup", not a crash
        problems.append(f'backups could not be listed ({type(exc).__name__})')
    try:
        from core.models import OffhostBackupConfig
        cfg = OffhostBackupConfig.objects.filter(pk=1).first()
        if cfg is not None and cfg.enabled and cfg.last_success_at and cfg.last_verified_ok_at:
            if now - cfg.last_success_at <= limit and now - cfg.last_verified_ok_at <= limit:
                return {'ok': True, 'source': 'offhost', 'taken_at': cfg.last_success_at, 'path': '',
                        'detail': (f'off-host backup {cfg.last_success_at:%Y-%m-%d %H:%M}, restore verified '
                                   f'{cfg.last_verified_ok_at:%Y-%m-%d %H:%M}')}
    except Exception:  # noqa: BLE001
        pass
    detail = (f'No verified backup from the last {hours} hours. Take one with '
              '"python manage.py upgrade_backup --reason pre-import" (it is verified by restoring it into '
              'a scratch database), or run the off-host backup and its restore check, then try again.')
    if problems:
        detail += ' Found: ' + '; '.join(problems[:3]) + '.'
    return {'ok': False, 'source': '', 'taken_at': None, 'path': '', 'detail': detail}


def check(action, post):
    """(ok, message, backup) for a confirmed destructive step. ``post`` is the
    request.POST of the confirmation form."""
    word = CONFIRM_WORDS[action]
    if (post.get('confirm_text') or '').strip().upper() != word:
        return False, f'Type {word} to confirm.', None
    if post.get('confirm_backup') != '1':
        return False, 'Confirm that a verified backup exists.', None
    backup = recent_verified_backup()
    if not backup['ok']:
        return False, backup['detail'], backup
    return True, '', backup
