"""Audit subsystem health: write failures are never silent (roadmap 117.10).

When an audit entry cannot be written:

* the failure goes to the application log at CRITICAL (operation and error
  class only, never the entry's content);
* this process counts it, and the next audit entry that does get written is
  followed by an `audit_write_failed` entry recording how many were lost,
  for which operations and when, so the gap is visible in the audit log
  itself once the database accepts writes again;
* the superusers are e-mailed, at most once per ALERT_INTERVAL per process
  (sent in the background, so a slow mail server never holds a request);
* Settings shows a system warning while such entries are recent
  (`system_warnings`, collected by core.system_warnings).

Sensitive operations never reach this path silently: audit.guard.require_audit
refuses the operation instead (and still reports the failure here).
"""
from __future__ import annotations

import logging
import threading
from collections import Counter
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger('audit')

FAILURE_ACTION = 'audit_write_failed'
ALERT_INTERVAL = timedelta(minutes=30)
WARNING_WINDOW = timedelta(hours=24)

_lock = threading.Lock()
_state = {'count': 0, 'required': 0, 'first_at': None, 'last_at': None, 'error': '', 'operations': Counter()}
_alerted_at = [None]
_flushing = threading.local()


def _describe(exc) -> str:
    from .redaction import redact_text
    text = f'{exc.__class__.__name__}: {exc}' if exc is not None else 'unknown error'
    return redact_text(text)[:200]


def note_failure(exc, operation='', required=False):
    """Record one failed audit write. Never raises."""
    try:
        now = timezone.now()
        with _lock:
            _state['count'] += 1
            if required:
                _state['required'] += 1
            _state['first_at'] = _state['first_at'] or now
            _state['last_at'] = now
            _state['error'] = _describe(exc)
            _state['operations'][(operation or 'unspecified')[:60]] += 1
        logger.critical('Audit log write failed (operation=%s, %s): %s', operation or 'unspecified',
                        'operation refused' if required else 'operation continued', _describe(exc))
        _maybe_alert(operation, required, exc)
    except Exception:  # pragma: no cover - reporting must never break the caller
        pass


def pending():
    with _lock:
        return _state['count']


def _take():
    with _lock:
        if not _state['count']:
            return None
        snap = dict(_state, operations=dict(_state['operations']))
        _state.update(count=0, required=0, first_at=None, last_at=None, error='', operations=Counter())
        return snap


def _restore(snap):
    with _lock:
        _state['count'] += snap['count']
        _state['required'] += snap['required']
        _state['first_at'] = min(filter(None, (_state['first_at'], snap['first_at'])), default=None)
        _state['last_at'] = max(filter(None, (_state['last_at'], snap['last_at'])), default=None)
        _state['error'] = _state['error'] or snap['error']
        _state['operations'].update(snap['operations'])


def after_successful_write():
    """Called by AuditLog.save after a row is stored: write down any failures
    this process saw since its last successful write."""
    if not _state['count'] or getattr(_flushing, 'active', False):
        return
    snap = _take()
    if snap is None:
        return
    _flushing.active = True
    try:
        from .models import AuditLog
        AuditLog.objects.create(
            action=FAILURE_ACTION, object_type='audit_log', success=False,
            description=(f'{snap["count"]} audit entr{"y" if snap["count"] == 1 else "ies"} could not be '
                         f'written between {snap["first_at"]:%Y-%m-%d %H:%M:%S} and '
                         f'{snap["last_at"]:%Y-%m-%d %H:%M:%S} UTC; {snap["required"]} sensitive '
                         'operation(s) were refused because of it.'),
            extra_data={'event': FAILURE_ACTION, 'failed_writes': snap['count'],
                        'refused_operations': snap['required'], 'operations': snap['operations'],
                        'first_failure_at': snap['first_at'].isoformat(),
                        'last_failure_at': snap['last_at'].isoformat(), 'last_error': snap['error']})
    except Exception:
        _restore(snap)
    finally:
        _flushing.active = False


def _maybe_alert(operation, required, exc):
    now = timezone.now()
    with _lock:
        last = _alerted_at[0]
        if last is not None and now - last < ALERT_INTERVAL:
            return
        _alerted_at[0] = now
    subject = 'Audit log writes are failing'
    body = (f'Clientst0r could not write an audit log entry at {now:%Y-%m-%d %H:%M:%S} UTC '
            f'(operation: {operation or "unspecified"}; {_describe(exc)}).\n\n'
            + ('Sensitive operations (credential reveals, permission and key changes, deletions, exports) '
               'are refused until audit entries can be written again. ' if required else
               'Ordinary reads continue, but are not being recorded. ')
            + 'Check the database (disk space, locks, permissions) and the application log.\n\n'
              'You will not get another of these e-mails from this server process for 30 minutes.')

    def run(own_thread=True):
        try:
            from core.superuser_alerts import email_superusers
            email_superusers(subject, body, log_prefix='audit_health')
        except Exception:
            logger.exception('Audit degradation alert e-mail failed')
        finally:
            # Only the alert thread's own connection is closed; when run inline (tests)
            # the connection belongs to the caller and must stay open.
            if own_thread:
                try:
                    from django.db import connection
                    connection.close()
                except Exception:  # pragma: no cover
                    pass

    from django.conf import settings
    if getattr(settings, 'AUDIT_ALERT_SYNC', False):  # tests
        run(own_thread=False)
    else:
        threading.Thread(target=run, name='audit-health-alert', daemon=True).start()


def reset_for_tests():
    with _lock:
        _state.update(count=0, required=0, first_at=None, last_at=None, error='', operations=Counter())
        _alerted_at[0] = None


def system_warnings():
    """System warnings for Settings: recent audit write failures."""
    from .models import AuditLog
    since = timezone.now() - WARNING_WINDOW
    rows = list(AuditLog.objects.filter(action=FAILURE_ACTION, timestamp__gte=since)
                .order_by('-timestamp').values('timestamp', 'extra_data')[:50])
    unflushed = pending()
    if not rows and not unflushed:
        return []
    lost = sum(int((r['extra_data'] or {}).get('failed_writes') or 0) for r in rows) + unflushed
    refused = sum(int((r['extra_data'] or {}).get('refused_operations') or 0) for r in rows)
    latest = rows[0]['timestamp'] if rows else timezone.now()
    from django.urls import NoReverseMatch, reverse
    try:
        url = reverse('audit:audit_log_list') + f'?action={FAILURE_ACTION}'
    except NoReverseMatch:  # pragma: no cover
        url = ''
    return [{
        'id': f'audit_write_failed:{latest:%Y%m%d}',
        'severity': 'critical' if refused else 'high',
        'category': 'audit_chain',
        'title': f'{lost} audit log entr{"y" if lost == 1 else "ies"} could not be written in the last 24 hours',
        'detail': (f'{refused} sensitive operation(s) were refused because they could not be recorded. '
                   'Check the database (disk space, locks, permissions) and the application log.')[:300],
        'action_url': url,
        'action_label': 'Open audit log',
        'source_date': latest,
    }]
