"""Run the checks, keep the last result, and apply exceptions.

The result is one ``core.ReadinessResult`` row (key ``security_center``), so
the page shows a stored answer instead of measuring on every view. It is made
again when it is older than ``MAX_AGE`` or the installed version changed, and
on request. No result is kept in the per-process cache."""
from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from config.version import VERSION

from .base import ATTENTION, CRITICAL, NOT_APPLICABLE, OK, STATES, UNKNOWN, Finding
from .catalog import AREAS, BY_ID, CHECKS

logger = logging.getLogger('core')

KEY = 'security_center'
MAX_AGE = timedelta(hours=24)
MAX_EXCEPTION_DAYS = 180
REASON_MIN = 10
REASON_MAX = 500
COVERABLE = (ATTENTION, UNKNOWN)
STATE_ORDER = (CRITICAL, ATTENTION, UNKNOWN, OK, NOT_APPLICABLE)


def run_one(check):
    """One check's stored form. A check that raises, or answers with something
    that is not a known state, is unknown."""
    try:
        with transaction.atomic():
            found = check.run()
        if not isinstance(found, Finding) or found.state not in STATES:
            raise TypeError('not a finding')
    except Exception as exc:
        # The class only: a message may hold a host, path or value.
        logger.warning('security center: check %s failed (%s)', check.id, type(exc).__name__)
        found = Finding(UNKNOWN, 'The check could not run.', f'It stopped with {type(exc).__name__}. This is not a pass.')
    return {'state': found.state, 'observed': found.observed, 'reason': found.reason,
            'scope': found.scope or check.scope, 'details': list(found.details),
            'checked_at': timezone.now().isoformat()}


def _store(results, commit):
    from core.models import ReadinessResult
    ReadinessResult.objects.update_or_create(
        key=KEY, defaults={'data': {'version': VERSION, 'commit': commit, 'results': results}})


def run_all():
    from core.upgrade.snapshot import current_revision
    results = {c.id: run_one(c) for c in CHECKS}
    data = {'version': VERSION, 'commit': current_revision() or '', 'results': results}
    _store(results, data['commit'])
    return data


def run_check(check_id):
    """Check one item again; the others keep their result and time."""
    data = current()
    data['results'][check_id] = run_one(BY_ID[check_id])
    _store(data['results'], data['commit'])
    return data


def _usable(data, now):
    """The stored result covers every check, belongs to the running version, and none of it is too old."""
    results = data.get('results') or {}
    if data.get('version') != VERSION or set(results) != set(BY_ID):
        return False
    times = [parse_datetime(r.get('checked_at') or '') for r in results.values()]
    return all(t is not None and now - t < MAX_AGE for t in times)


def current():
    """The stored result while it is usable, else a new one."""
    from core.models import ReadinessResult
    row = ReadinessResult.objects.filter(key=KEY).only('data').first()
    if row is not None and isinstance(row.data, dict) and _usable(row.data, timezone.now()):
        return row.data
    return run_all()


# --- exceptions --------------------------------------------------------------

def exceptions():
    """Every exception, newest first, with the accounts its status depends on."""
    from core.models import SecurityCheckException
    return list(SecurityCheckException.objects.select_related('owner'))


def eligible_owners():
    return get_user_model().objects.filter(is_superuser=True, is_active=True).order_by('username')


def _exception_error(check_id, reason, owner, days):
    if check_id not in BY_ID:
        return 'Unknown check.'
    state = current()['results'][check_id]['state']
    if state == CRITICAL:
        return 'A critical result cannot be covered by an exception. Fix it instead.'
    if state not in COVERABLE:
        return 'This item does not need an exception.'
    if len(reason) < REASON_MIN:
        return f'Give a reason of at least {REASON_MIN} characters.'
    if len(reason) > REASON_MAX:
        return f'Keep the reason under {REASON_MAX} characters.'
    if owner is None:
        return 'Choose an active administrator as the owner.'
    if not 1 <= days <= MAX_EXCEPTION_DAYS:
        return f'Choose an end between 1 and {MAX_EXCEPTION_DAYS} days from now.'
    return ''


def _whole(value):
    text = str(value or '')
    return int(text) if text.isascii() and text.isdigit() and len(text) < 10 else 0


def add_exception(check_id, *, reason, owner_id, days, by):
    """(exception, '') or (None, error). A new exception replaces the open one of the same check."""
    from core.models import SecurityCheckException
    reason, days = ' '.join((reason or '').split()), _whole(days)
    owner = eligible_owners().filter(pk=_whole(owner_id)).first()
    error = _exception_error(check_id, reason, owner, days)
    if error:
        return None, error
    result, now = current()['results'][check_id], timezone.now()
    with transaction.atomic():
        SecurityCheckException.objects.filter(check_id=check_id, ended_at__isnull=True, expires_at__gt=now).update(
            ended_at=now, ended_by=by, ended_by_name=by.get_username())
        row = SecurityCheckException.objects.create(
            check_id=check_id, reason=reason, owner=owner, owner_name=owner.get_username(),
            state_at_start=result['state'], observed_at_start=result['observed'][:600], created_by=by,
            created_by_name=by.get_username(), expires_at=now + timedelta(days=days))
    return row, ''


def end_exception(row, by):
    """End an open exception now. False when it had ended already."""
    from core.models import SecurityCheckException
    now = timezone.now()
    return bool(SecurityCheckException.objects.filter(pk=row.pk, ended_at__isnull=True, expires_at__gt=now).update(
        ended_at=now, ended_by=by, ended_by_name=by.get_username()))


# --- the view of it all ------------------------------------------------------

def _row(check, result, exception):
    label, tone, _meaning = STATES[result['state']]
    covered = exception if result['state'] in COVERABLE else None
    return {'check': check, 'id': check.id, 'result': result, 'state': result['state'], 'state_label': label,
            'tone': tone, 'checked_at': parse_datetime(result['checked_at']), 'exception': covered,
            'coverable': result['state'] in COVERABLE,
            'open': result['state'] in (CRITICAL, *COVERABLE) and covered is None}


def _active_by_check(history):
    now = timezone.now()
    return {e.check_id: e for e in reversed(history) if e.status(now) == 'active'}


def _totals(rows):
    states = Counter(r['state'] for r in rows)
    return {'counts': {s: states[s] for s in STATE_ORDER},
            'open': sum(r['open'] and r['state'] != UNKNOWN for r in rows),
            'covered': sum(r['exception'] is not None for r in rows)}


def overview():
    """Everything the page, the report and the export are built from."""
    data, history = current(), exceptions()
    active = _active_by_check(history)
    rows = [_row(c, data['results'][c.id], active.get(c.id)) for c in CHECKS]
    return {'version': data['version'], 'commit': data['commit'], 'rows': rows, 'history': history, **_totals(rows),
            'checked_at': min(r['checked_at'] for r in rows),
            'areas': [(key, label, [r for r in rows if r['check'].area == key]) for key, label in AREAS]}
