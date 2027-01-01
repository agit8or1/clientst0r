"""Delayed, waiting, approval-gated and retried workflow steps (roadmap 91.6 / 91.7).

A rule's branch runs top to bottom when it fires. Three step types stop it
and keep the rest for later, as one WorkflowPendingAction row:

  {"type": "delay", "duration": "2 business hours",
   "cancel_if_reply_from": "vendor", "only_if": {...}}
      the rest runs once the time has passed (business hours on the ticket's
      SLA calendar, psa.workflow_timing), unless by then the party named in
      ``cancel_if_reply_from`` has posted a public reply, or ``only_if`` no
      longer holds;
  {"type": "wait_until", "condition": {...}, "timeout": "3 days",
   "on_timeout": "cancel" | "continue"}
      the rest runs as soon as the condition holds (checked every tick); at
      the timeout it is cancelled (default) or runs anyway;
  {"type": "require_approval", "reason": "..."}
      the rest runs only after someone holding psa_manage_workflow_rules at
      the ticket's customer approves it; a rejection cancels it.

A transient failure of a step (an e-mail that could not be stored: the
engine's TRANSIENT_ERRORS) keeps that step and the rest as a "retry" row, run
again after the webhook outbox's backoff (1 minute, 5 minutes, 15 minutes,
...), at most PSA_WORKFLOW_RETRY_ATTEMPTS attempts in all (default 3). Every
attempt is a WorkflowRuleRun with its attempt number; after the last one the
row is "failed" and shown so on the rule page.

Running a row (``process_one``), from psa_sla_workflow_tick (every 5 minutes):

* Claimed by a conditional UPDATE (state pending and due, or running with an
  expired lease) that sets a lease and a token: two workers, or the tick and a
  person approving at the same moment, never both run it; a worker that dies
  leaves the lease to expire and the next tick takes the row over.
* Before running, everything is checked again: the rule is still active and
  still applies to the ticket's customer, the customer has not switched the
  rule off (91.8), the ticket is not closed, and the step's own conditions.
  Otherwise the row is cancelled and the reason recorded.
* Each step commits together with the row's progress counter (under the
  token), so a worker that dies between steps never repeats a finished one,
  and a worker that lost its lease cannot commit anything.
* Rows are unique per (firing, step number): repeating a continuation after a
  crash cannot store a second wait for the same step.

Limits: steps run up to one tick (5 minutes) after they are due. An e-mail
step stores its message in the delivery outbox together with its progress, so
running it again stores no second one; the outbox sends and retries it
(psa.workflow_mail says what that does not promise). The rest of the branch runs as the version stored with the row
(the definition when the rule fired); switching the rule off cancels it.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import workflow_runs, workflow_timing

logger = logging.getLogger('psa.workflow_pending')

LEASE = timedelta(minutes=5)
RECHECK = timedelta(minutes=5)
DEFAULT_WAIT_TIMEOUT = '3 days'
DEFAULT_RETRY_ATTEMPTS = 3
KEEP_CLOSED = timedelta(days=30)


class LeaseLost(RuntimeError):
    """Another worker took the row over; this one must not commit."""


def _model():
    from .models import WorkflowPendingAction
    return WorkflowPendingAction


def retry_attempts() -> int:
    try:
        n = int(getattr(settings, 'PSA_WORKFLOW_RETRY_ATTEMPTS', DEFAULT_RETRY_ATTEMPTS))
    except (TypeError, ValueError):
        n = DEFAULT_RETRY_ATTEMPTS
    return max(1, min(9, n))


def backoff(attempts: int) -> timedelta:
    from core.webhook_outbox import backoff as _outbox_backoff
    return _outbox_backoff(attempts)


# --- storing -----------------------------------------------------------------------

def _store(ticket, ctx, **fields):
    """Create the row for (ctx.run_key, step_index), or return the one a
    previous, interrupted run of the same continuation stored."""
    M = _model()
    try:
        with transaction.atomic():
            return M.objects.create(
                rule_id=ctx.rule.pk, rule_version_id=ctx.version_id, ticket=ticket,
                organization_id=ticket.organization_id, trigger=(ctx.trigger or '')[:30],
                branch=ctx.branch_name or 'then', run_key=ctx.run_key, **fields)
    except IntegrityError:
        return M.objects.get(run_key=ctx.run_key, step_index=fields['step_index'])


def _pause_fields(ticket, action, now):
    """(kind, state, due_at, deadline_at, description) for a wait step.
    Raises ValueError for bad settings (the rule then stops with an error)."""
    M = _model()
    atype = action.get('type')
    if atype == 'delay':
        duration = workflow_timing.parse_duration(action.get('duration') or action)
        due = workflow_timing.add(ticket, now, duration)
        return M.KIND_DELAY, M.STATE_PENDING, due, None, f'waits {duration} (until {due:%Y-%m-%d %H:%M} UTC)'
    if atype == 'wait_until':
        cond = action.get('condition')
        if not isinstance(cond, dict) or not cond:
            raise ValueError('wait_until requires a "condition"')
        timeout = workflow_timing.parse_duration(action.get('timeout') or DEFAULT_WAIT_TIMEOUT)
        deadline = workflow_timing.add(ticket, now, timeout)
        return M.KIND_WAIT, M.STATE_PENDING, now, deadline, f'waits for its condition (at most {timeout})'
    return M.KIND_APPROVAL, M.STATE_APPROVAL, now, None, 'waits for approval'


def pause(ticket, action, rest, index, ctx):
    """Store the steps after the wait step at `index` and stop the branch."""
    from . import workflow_engine as eng
    entry = workflow_runs.action_started(action, len(eng._chain()))
    now = timezone.now()
    try:
        kind, state, due, deadline, text = _pause_fields(ticket, action, now)
    except ValueError as exc:
        workflow_runs.action_done(entry, 'error', exc)
        raise
    _store(ticket, ctx, kind=kind, state=state, step_index=index, resume_index=index + 1,
           step=dict(action), actions=list(rest), due_at=due, deadline_at=deadline, wait_started_at=now)
    workflow_runs.action_done(entry, 'waiting', text)
    ctx.outcome = 'waiting'
    ctx.message = f'Step {index + 1} {text}; {len(rest)} step(s) after it are scheduled.'


def retry_later(ticket, rest, index, ctx, exc):
    """A transient failure of the step at `index`: keep it and the rest for
    another attempt. When the failing step is the one this pending row is
    retrying, the row itself is re-armed by process_one."""
    M = _model()
    if ctx.pending is not None and ctx.pending.kind == M.KIND_RETRY and ctx.pending.step_index == index:
        ctx.retry_error = exc
        return
    now = timezone.now()
    limit = retry_attempts()
    give_up = limit <= 1
    _store(ticket, ctx, kind=M.KIND_RETRY, step_index=index, resume_index=index,
           step={'type': 'retry', 'of': str((rest[0] or {}).get('type', ''))[:40]}, actions=list(rest),
           state=M.STATE_FAILED if give_up else M.STATE_PENDING, due_at=now + backoff(1),
           attempts=1, max_attempts=limit, last_error=str(exc)[:1000],
           attempt_log=[{'at': now.isoformat(), 'attempt': 1, 'error': str(exc)[:300]}],
           finished_at=now if give_up else None)
    ctx.outcome = 'error' if give_up else 'retrying'
    ctx.message = (f'Step {index + 1} failed ({exc}); ' +
                   ('no retries allowed.' if give_up else f'attempt 2 of {limit} at {now + backoff(1):%H:%M} UTC.'))


# --- running -----------------------------------------------------------------------

def _claim(pk, now) -> str:
    M = _model()
    token = uuid.uuid4().hex
    claimed = M.objects.filter(pk=pk).filter(
        Q(state=M.STATE_PENDING, due_at__lte=now) | Q(state=M.STATE_RUNNING, lease_until__lt=now),
    ).update(state=M.STATE_RUNNING, lease_until=now + LEASE, lease_owner=token)
    return token if claimed == 1 else ''


def _update(row, token, **fields) -> bool:
    return _model().objects.filter(pk=row.pk, lease_owner=token).update(**fields) == 1


def _close(row, token, state, message='', outcome=None):
    M = _model()
    fields = {'state': state, 'lease_until': None, 'lease_owner': '', 'finished_at': timezone.now()}
    if state in (M.STATE_CANCELLED, M.STATE_FAILED):
        fields['last_error'] = str(message)[:1000]
    if not _update(row, token, **fields):
        return ''
    if outcome:
        workflow_runs.record_event(row, outcome, message)
    return state


def _overridden_off(row) -> bool:
    from .models import WorkflowRuleOverride
    return WorkflowRuleOverride.objects.filter(rule_id=row.rule_id, organization_id=row.ticket.organization_id,
                                               is_disabled=True).exists()


def _rule_reason(row) -> str:
    rule, ticket = row.rule, row.ticket
    if not rule.is_active:
        return 'cancelled: the rule was switched off'
    if rule.organization_id not in (None, ticket.organization_id) or row.organization_id != ticket.organization_id:
        return "cancelled: the rule no longer applies to this ticket's customer"
    if rule.organization_id is None and _overridden_off(row):
        return 'cancelled: the rule is switched off for this customer'
    return ''


def _delay_reason(row) -> str:
    from .workflow_engine import matches
    step = row.step or {}
    party = step.get('cancel_if_reply_from')
    if party and workflow_timing.replied_since(row.ticket, party, row.wait_started_at):
        return f'cancelled: {workflow_timing.PARTY_LABELS.get(party, party)} replied while it waited'
    if step.get('only_if') and not matches(row.ticket, step['only_if']):
        return 'cancelled: its condition no longer holds'
    return ''


def cancel_reason(row) -> str:
    """Why the row must not run now ('' when it may)."""
    reason = _rule_reason(row)
    if reason:
        return reason
    if workflow_timing.ticket_is_closed(row.ticket):
        return 'cancelled: the ticket is closed'
    return _delay_reason(row) if row.kind == row.KIND_DELAY else ''


def _wait_verdict(row, now):
    """For a wait_until row: 'go', 'wait', or a cancel reason."""
    from .workflow_engine import matches
    step = row.step or {}
    if matches(row.ticket, step.get('condition') or {}):
        return 'go'
    if row.deadline_at and row.deadline_at <= now:
        if (step.get('on_timeout') or 'cancel') == 'continue':
            return 'go'
        return 'cancelled: its condition did not hold before the timeout'
    return 'wait'


def process_one(pk) -> str:
    """Claim and run one due row. Returns its state afterwards ('' when it
    was not due or another worker holds it)."""
    M = _model()
    now = timezone.now()
    token = _claim(pk, now)
    if not token:
        return ''
    row = M.objects.select_related('rule', 'ticket', 'ticket__status', 'ticket__organization').get(pk=pk)
    reason = cancel_reason(row)
    if reason:
        return _close(row, token, M.STATE_CANCELLED, reason, outcome='cancelled')
    if row.kind == M.KIND_WAIT:
        verdict = _wait_verdict(row, now)
        if verdict == 'wait':
            _update(row, token, state=M.STATE_PENDING, due_at=now + RECHECK, lease_until=None, lease_owner='')
            return M.STATE_PENDING
        if verdict != 'go':
            return _close(row, token, M.STATE_CANCELLED, verdict, outcome='cancelled')
    return _continue(row, token)


def _continue(row, token):
    from . import workflow_engine as eng
    M = _model()

    def mark(position):
        if not _update(row, token, progress=position + 1, lease_until=timezone.now() + LEASE):
            raise LeaseLost(f'pending step {row.pk}: taken over by another worker')

    eng.start_event()
    attempt = row.attempts + 1 if row.kind == M.KIND_RETRY else 0
    ctx = eng.RunContext(row.rule, row.trigger, row.branch, run_key=row.run_key, version_id=row.rule_version_id,
                         pending=row, attempt=attempt, on_done=mark)
    run = workflow_runs.begin(row.rule, row.ticket, row.trigger, row.actions[row.progress:], eng._chain(),
                              row.branch, ctx=ctx)
    try:
        skipped = eng.run_branch(row.rule, row.ticket, row.actions, ctx, base_index=row.resume_index,
                                 start=row.progress)
    except LeaseLost as exc:
        workflow_runs.finish(run, error=exc)
        return ''
    except Exception as exc:  # noqa: BLE001 - a definite failure: the rest is not run, recorded
        workflow_runs.finish(run, error=exc)
        logger.warning('workflow pending step %s failed: %s', row.pk, exc)
        return _close(row, token, M.STATE_FAILED, str(exc))
    if ctx.retry_error is not None:
        return _retry_self(row, token, ctx, run, attempt)
    workflow_runs.finish(run)
    return _close(row, token, M.STATE_DONE, '; '.join(skipped))


def _retry_self(row, token, ctx, run, attempt):
    M = _model()
    now = timezone.now()
    exc = ctx.retry_error
    log = list(row.attempt_log or []) + [{'at': now.isoformat(), 'attempt': attempt, 'error': str(exc)[:300]}]
    if attempt >= row.max_attempts:
        ctx.outcome, ctx.message = 'error', f'Gave up after {attempt} attempts: {exc}'
        workflow_runs.finish(run)
        _update(row, token, attempts=attempt, attempt_log=log[-20:])
        return _close(row, token, M.STATE_FAILED, ctx.message)
    due = now + backoff(attempt)
    ctx.outcome = 'retrying'
    ctx.message = f'Attempt {attempt} of {row.max_attempts} failed ({exc}); next at {due:%Y-%m-%d %H:%M} UTC.'
    workflow_runs.finish(run)
    _update(row, token, attempts=attempt, attempt_log=log[-20:], last_error=str(exc)[:1000], due_at=due,
            state=M.STATE_PENDING, lease_until=None, lease_owner='')
    return M.STATE_PENDING


def tick(limit=200, budget_seconds=40) -> dict:
    """Run due rows (oldest first) within a time budget, then prune."""
    M = _model()
    now = timezone.now()
    started = time.monotonic()
    due = list(M.objects.filter(
        Q(state=M.STATE_PENDING, due_at__lte=now) | Q(state=M.STATE_RUNNING, lease_until__lt=now),
    ).order_by('due_at', 'pk').values_list('pk', flat=True)[:limit])
    counts = {'due': len(due), 'done': 0, 'pending': 0, 'cancelled': 0, 'failed': 0}
    for pk in due:
        if time.monotonic() - started > budget_seconds:
            break
        try:
            state = process_one(pk)
        except Exception:
            logger.exception('workflow pending step %s raised', pk)
            continue
        if state in counts:
            counts[state] += 1
    counts['pruned'] = prune(now)
    return counts


def prune(now=None) -> int:
    M = _model()
    now = now or timezone.now()
    n, _ = M.objects.filter(state__in=[M.STATE_DONE, M.STATE_CANCELLED, M.STATE_FAILED],
                            finished_at__lt=now - KEEP_CLOSED).delete()
    return n


# --- people (psa.workflow_pending_views) -----------------------------------------------

def cancel(row, user, note='') -> bool:
    """Cancel a waiting row (not one that is running right now)."""
    M = _model()
    done = M.objects.filter(pk=row.pk, state__in=[M.STATE_PENDING, M.STATE_APPROVAL]).update(
        state=M.STATE_CANCELLED, finished_at=timezone.now(), decided_by=user, decided_at=timezone.now(),
        decision_note=note[:500], last_error=f'cancelled by {user.get_username()}'[:1000])
    if done:
        row.refresh_from_db()
        workflow_runs.record_event(row, 'cancelled', f'Cancelled by {user.get_username()}' +
                                   (f': {note}' if note else ''), actor_id=user.pk)
    return bool(done)


def resume(row, user) -> bool:
    """Put a cancelled or failed row back. It is checked again before it runs;
    an approval step goes back to awaiting approval, never straight to running."""
    M = _model()
    now = timezone.now()
    state = M.STATE_APPROVAL if row.kind == M.KIND_APPROVAL else M.STATE_PENDING
    fields = {'state': state, 'finished_at': None, 'last_error': '', 'due_at': max(now, row.due_at),
              'decided_by': user, 'decided_at': now}
    if row.kind == M.KIND_RETRY:
        fields['max_attempts'] = row.attempts + retry_attempts()
    if row.kind == M.KIND_WAIT and row.deadline_at and row.deadline_at <= now:
        fields['deadline_at'] = workflow_timing.add(row.ticket, now, workflow_timing.parse_duration(
            (row.step or {}).get('timeout') or DEFAULT_WAIT_TIMEOUT))
    return bool(M.objects.filter(pk=row.pk, state__in=[M.STATE_CANCELLED, M.STATE_FAILED]).update(**fields))


def decide(pk, user, approve: bool, note=''):
    """Approve or reject a row awaiting approval, once (row locked). Returns
    the row, or None when it was not awaiting approval."""
    M = _model()
    with transaction.atomic():
        row = M.objects.select_for_update().filter(pk=pk, state=M.STATE_APPROVAL).first()
        if row is None:
            return None
        row.state = M.STATE_PENDING if approve else M.STATE_CANCELLED
        row.due_at = timezone.now()
        row.decided_by, row.decided_at, row.decision_note = user, timezone.now(), note[:500]
        if not approve:
            row.finished_at = timezone.now()
            row.last_error = f'rejected by {user.get_username()}'
        row.save(update_fields=['state', 'due_at', 'decided_by', 'decided_at', 'decision_note', 'finished_at',
                                'last_error', 'updated_at'])
    if not approve:
        workflow_runs.record_event(row, 'cancelled', f'Rejected by {user.get_username()}' +
                                   (f': {note}' if note else ''), actor_id=user.pk)
    return row
